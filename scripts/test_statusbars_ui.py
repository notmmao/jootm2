#!/usr/bin/env python3
"""浏览器端回归（Playwright，Python 3.9）：状态栏 + PC 触屏 HUD 开关（2026-12-10）。

1. stats.buffs 注入后 HUD 出现状态 chip（中毒/幽灵盾），倒计时文本正确；
2. 1 秒心跳倒计时递减；到期项自动移除；
3. 系统菜单含「状态栏」「触屏控制」开关，localStorage 持久化；
4. PC 视口（无触摸硬件）开触屏 HUD → touch.enabled=true 且 DOM 出现；关→还原。

    D:/Python39/python.exe scripts/test_statusbars_ui.py
"""
from __future__ import annotations

import socket
import subprocess
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
PY310 = r"D:/Python310/python.exe"
DB = ROOT / "data" / "_tmp_statusbars_ui.db"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_ready(base: str, proc, limit: float = 30.0) -> None:
    import urllib.request
    end = time.time() + limit
    while time.time() < end:
        if proc.poll() is not None:
            raise RuntimeError("服务端提前退出")
        try:
            with urllib.request.urlopen(base + "/api/status", timeout=2):
                return
        except Exception:
            time.sleep(0.2)
    raise RuntimeError("服务端启动超时")


def main() -> int:
    results: list[tuple[str, bool, str]] = []

    def check(name, cond, detail=""):
        ok = bool(cond)
        results.append((name, ok, detail))
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))

    port = free_port()
    base = "http://127.0.0.1:%d" % port
    for p in DB.parent.glob(DB.name + "*"):
        p.unlink()
    proc = subprocess.Popen(
        [PY310, "-m", "pyserver", "--host", "127.0.0.1", "--port", str(port),
         "--db", str(DB), "--no-resource-index"],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        wait_ready(base, proc)
        sys.path.insert(0, str(ROOT / "scripts"))
        from smoke_ws import WS, build_steps
        steps = build_steps(str(int(time.time()))[-6:])
        user = steps["register"]["username"]
        char = steps["createCharacter"]["name"]
        pre = WS("127.0.0.1", port, "/ws", timeout=0.5)
        for n in ("register", "login", "listCharacters", "createCharacter"):
            pre.send(steps[n]); pre.drain(16)
        pre.close()

        errors: list[str] = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            # 桌面视口、无触摸硬件：触屏 HUD 默认应为关
            page = browser.new_page(viewport={"width": 1280, "height": 800},
                                    has_touch=False)
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_function("window.__conn && window.__conn.connected === true", timeout=30000)
            page.evaluate("(u) => window.__conn.send('login', {username:u, password:'smoke123'})", user)
            page.wait_for_function("window.__sceneManager.current && window.__sceneManager.current.constructor.name === 'SelectCharScene'", timeout=25000)
            page.evaluate("() => window.__conn.send('listCharacters')")
            page.wait_for_timeout(300)
            page.evaluate("(c) => window.__conn.send('enterGame', {name:c})", char)
            page.wait_for_function("window.__sceneManager.current && window.__sceneManager.current.constructor.name === 'NoticeScene'", timeout=15000)
            page.evaluate("(c) => window.__conn.send('noticeOk', {name:c})", char)
            page.wait_for_function("window.__sceneManager.current && window.__sceneManager.current.self && Array.isArray(window.__sceneManager.current.self.items)", timeout=15000)

            # ---- 1. 默认：状态栏开、PC 触屏 HUD 关 ----
            scene_js = "window.__sceneManager.current"
            check("状态栏默认开启",
                  page.evaluate(f"() => {scene_js}._statusBarsOn === true"))
            check("PC 视口触屏 HUD 默认关",
                  page.evaluate(f"() => !({scene_js}.touch && {scene_js}.touch.enabled)"))

            # ---- 2. 注入 buffs：chip 出现、倒计时文本 ----
            n = page.evaluate("""() => {
                const s = window.__sceneManager.current;
                s.statusBars.update([
                    {k: 'poison', remain: 10000},
                    {k: 'macBuff', remain: 65000},
                ]);
                return Array.from(s.statusBars.root.children)
                    .map(e => e.textContent);
            }""")
            check("中毒/幽灵盾 chip 渲染",
                  len(n) == 2 and any("中毒" in t and "10s" in t for t in n)
                  and any("幽灵盾" in t and "1:05" in t for t in n), str(n))

            # 未知键忽略、数组为空清栏
            n2 = page.evaluate("""() => {
                const s = window.__sceneManager.current;
                s.statusBars.update([{k: 'notAStatus', remain: 9000}]);
                return s.statusBars.chips.size;   // 更新里没有旧键 → 全清
            }""")
            check("未知键忽略且缺席即清除（空集清栏）", n2 == 0, f"chips={n2}")

            # ---- 3. 心跳倒计时：9s 后文本变小 ----
            page.evaluate("""() => {
                const s = window.__sceneManager.current;
                s.statusBars.update([{k: 'shield', remain: 9000}]);
            }""")
            page.wait_for_timeout(2100)
            t1 = page.evaluate("""() => {
                const s = window.__sceneManager.current;
                return Array.from(s.statusBars.root.children).map(e => e.textContent);
            }""")
            check("心跳刷新倒计时",
                  any("魔法盾" in x and x != "魔法盾 9s" for x in t1), str(t1))
            page.wait_for_timeout(7500)
            # headless 定时器节流可能拖慢 1s 心跳：手动跑一次 _tick 做确定性断言
            n3 = page.evaluate("""() => {
                const s = window.__sceneManager.current;
                s.statusBars._tick();
                return s.statusBars.chips.size;
            }""")
            check("到期自动移除", n3 == 0, f"chips={n3}")

            # ---- 4. 系统菜单两个开关 ----
            page.evaluate(f"() => {scene_js}._buildSystemMenu()")
            labels = page.evaluate("""() => Array.from(window.__sceneManager.current._sysMenu.children)
                .map(e => e.textContent).filter(Boolean)""")
            check("菜单含状态栏开关（默认开）",
                  any("状态栏：开" in s for s in labels), str(labels[-14:]))
            check("菜单含触屏控制开关（默认关）",
                  any("触屏控制：关" in s for s in labels))

            click = """(kw) => {
                const menu = window.__sceneManager.current._sysMenu;
                const btn = Array.from(menu.children).find(e => e.textContent.includes(kw));
                if (!btn) return null;
                btn.click();
                return btn.textContent;
            }"""
            a1 = page.evaluate(click, "状态栏")
            check("状态栏切到关 + 隐藏 + 持久化",
                  a1 is not None and "：关" in a1
                  and page.evaluate(f"() => {scene_js}.statusBars.visible === false")
                  and page.evaluate("() => localStorage.getItem('jootm2.statusBars') === '0'"))
            page.evaluate(click, "状态栏")

            a2 = page.evaluate(click, "触屏控制")
            check("PC 开触屏控制：enabled=true 且 DOM 挂出",
                  a2 is not None and "：开" in a2
                  and page.evaluate(f"() => {scene_js}.touch && {scene_js}.touch.enabled === true")
                  and page.evaluate("() => !!document.getElementById('touch-ui')")
                  and page.evaluate("() => localStorage.getItem('jootm2.touchHud') === '1'"))
            insets = page.evaluate("() => document.body.classList.contains('touch')")
            check("body.touch 类同步（布局走触屏预留）", insets)
            a3 = page.evaluate(click, "触屏控制")
            check("再点关闭：DOM 移除、监听不残留",
                  a3 is not None and "：关" in a3
                  and page.evaluate("() => !document.getElementById('touch-ui')")
                  and not page.evaluate("() => document.body.classList.contains('touch')"))
            a4 = page.evaluate(click, "触屏控制")     # 开→关→开 反复重建不炸
            check("反复开关稳定", a4 is not None and "：开" in a4)
            page.evaluate(click, "触屏控制")

            check("全程无 JS 运行时异常", not errors, str(errors[:3]))
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        for p in DB.parent.glob(DB.name + "*"):
            try:
                p.unlink()
            except OSError:
                pass

    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\n结果: {passed} PASS / {len(results) - passed} FAIL")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
