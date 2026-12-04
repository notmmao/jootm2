#!/usr/bin/env python3
"""浏览器端回归（Playwright，Python 3.9）：2026-12-04 两项 UI 调整。

1. 其他玩家未选中也显示名字与血条（原版风格口径不变）；
2. 左侧血球/魔法球数字默认开，系统菜单可开关并即时生效。

    D:/Python39/python.exe scripts/test_hud_prefs_ui.py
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
DB = ROOT / "data" / "_tmp_hud_prefs_ui.db"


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
            page = browser.new_page(viewport={"width": 1280, "height": 800})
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

            # ---- 1. 血球数字默认开 ----
            check("血球数字默认开启",
                  page.evaluate("() => window.__sceneManager.current._hudMode.showVitalNumbers === true"))

            # 系统菜单里应有开关按钮，点击后即时生效并持久化
            page.evaluate("() => window.__sceneManager.current._buildSystemMenu()")
            labels = page.evaluate("""() => Array.from(window.__sceneManager.current._sysMenu.children)
                .map(e => e.textContent).filter(Boolean)""")
            check("系统菜单含血球数字开关（默认显示「开」）",
                  any("血球数字：开" in s for s in labels), str(labels[-12:]))

            def click_vital_btn():
                return page.evaluate("""() => {
                    const menu = window.__sceneManager.current._sysMenu;
                    const btn = Array.from(menu.children).find(e => e.textContent.includes('血球数字'));
                    if (!btn) return null;
                    btn.click();
                    return btn.textContent;
                }""")

            after_off = click_vital_btn()
            check("点击后按钮文字变为「关（原版）」", after_off is not None and "关（原版）" in after_off, str(after_off))
            check("点击后内存状态关闭",
                  page.evaluate("() => window.__sceneManager.current._hudMode.showVitalNumbers === false"))
            check("点击后 localStorage 写入 0",
                  page.evaluate("() => localStorage.getItem('jootm2.showVitalNumbers') === '0'"))
            after_on = click_vital_btn()
            check("再点恢复开启", after_on is not None and "：开" in after_on, str(after_on))
            check("恢复后 localStorage=1",
                  page.evaluate("() => localStorage.getItem('jootm2.showVitalNumbers') === '1'"))

            # ---- 2. 其他玩家未选中也显示名字和血条 ----
            drawn = page.evaluate("""() => {
                const scene = window.__sceneManager.current;
                const texts = [], rects = [];
                const ctx = {
                    set font(v) {}, set textAlign(v) {}, set textBaseline(v) {},
                    set fillStyle(v) { this._fill = v; }, get fillStyle() { return this._fill; },
                    set strokeStyle(v) {}, set lineWidth(v) {},
                    fillText(t) { texts.push(t); }, strokeText(t) { texts.push(t); },
                    fillRect(x, y, w, h) { rects.push(h); }, strokeRect() {},
                    measureText(t) { return { width: t.length * 6 }; },
                    drawImage() {},
                };
                scene.mapActor._drawHeadHud(ctx, {
                    name: '路过的法师', type: 'player', hp: 30, maxHp: 50,
                    isSelf: false, isFocus: false,
                }, 200, 300);
                return { texts, rects };
            }""")
            check("浏览器内其他玩家未选中仍画名字",
                  "路过的法师" in drawn["texts"], str(drawn["texts"]))
            check("浏览器内其他玩家未选中仍画血条",
                  6 in drawn["rects"], str(drawn["rects"]))
            check("浏览器内其他玩家血条带数字",
                  "30/50" in drawn["texts"], str(drawn["texts"]))

            check("页面无 JS 报错", not errors, "; ".join(errors[:3]))
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        for p in DB.parent.glob(DB.name + "*"):
            p.unlink()

    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\n结果: {passed} PASS / {len(results) - passed} FAIL")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
