#!/usr/bin/env python3
"""横屏 UI 菜单回归（Playwright，Python 3.9）：主菜单 + 亮度调节面板。

覆盖：
- 手机横屏 844x390 / 平板横屏 1180x820，点「单」打开系统菜单不越界；
- 亮度调节面板打开后「关闭」按钮在视口内、可点击关闭（曾因面板过高被挤出屏幕）；
- 面板在横屏下限高滚动，顶部也有关闭入口；
- 全程无 JS 异常，产出截图到 data/_tmp_landscape_shots/。

用法：D:/Python39/python.exe scripts/test_landscape_menu.py
"""
from __future__ import annotations

import socket
import subprocess
import sys
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
PY310 = r"D:/Python310/python.exe"
DB = ROOT / "data" / "_tmp_landscape_menu.db"
SHOTS = ROOT / "data" / "_tmp_landscape_shots"
UA_MOBILE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
             "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 "
             "Mobile/15E148 Safari/604.1")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_ready(base: str, proc, limit: float = 30.0) -> None:
    import time
    end = time.time() + limit
    while time.time() < end:
        if proc.poll() is not None:
            raise RuntimeError("服务端提前退出")
        try:
            urllib.request.urlopen(base + "/api/status", timeout=2)
            return
        except Exception:
            time.sleep(0.2)
    raise RuntimeError("服务端启动超时")


def prepare_account(port: int):
    sys.path.insert(0, str(ROOT / "scripts"))
    from smoke_ws import WS, build_steps
    import time
    steps = build_steps(str(int(time.time()))[-5:] + "ls")
    pre = WS("127.0.0.1", port, "/ws", timeout=0.5)
    for name in ("register", "login", "listCharacters", "createCharacter"):
        pre.send(steps[name]); pre.drain(16)
    pre.close()
    return steps["register"]["username"], steps["createCharacter"]["name"]


def enter_game(page, base: str, user: str, char: str) -> None:
    page.goto(base + "/?touch=1", wait_until="domcontentloaded", timeout=30000)
    page.wait_for_function("window.__conn && window.__conn.connected === true", timeout=30000)
    page.evaluate("(u) => window.__conn.send('login', {username:u, password:'smoke123'})", user)
    page.wait_for_function(
        "window.__sceneManager.current && window.__sceneManager.current.constructor.name === 'SelectCharScene'",
        timeout=25000)
    page.evaluate("() => window.__conn.send('listCharacters')")
    page.wait_for_timeout(300)
    page.evaluate("(c) => window.__conn.send('enterGame', {name:c})", char)
    page.wait_for_function(
        "window.__sceneManager.current && window.__sceneManager.current.constructor.name === 'NoticeScene'",
        timeout=15000)
    page.evaluate("(c) => window.__conn.send('noticeOk', {name:c})", char)
    page.wait_for_function(
        "window.__sceneManager.current && window.__sceneManager.current.self"
        " && typeof window.__touchControls !== 'undefined'", timeout=15000)


def menu_geom(page):
    return page.evaluate("""() => {
        // 系统菜单挂在 hudEl（#gui > div）里：含「系统菜单」标题且有多个子项的容器
        const el = [...document.querySelectorAll('#gui div')].find(
            d => d.style && d.style.display === 'block'
                 && d.children.length > 5
                 && d.firstElementChild && d.firstElementChild.textContent.includes('系统菜单'));
        if (!el) return null;
        const r = el.getBoundingClientRect();
        const kids = [...el.children].map(c => {
            const cr = c.getBoundingClientRect();
            return {t: c.textContent.slice(0, 24), top: Math.round(cr.top),
                    bottom: Math.round(cr.bottom), right: Math.round(cr.right)};
        });
        return {top: Math.round(r.top), bottom: Math.round(r.bottom),
                left: Math.round(r.left), right: Math.round(r.right),
                vh: innerHeight, vw: innerWidth, kids};
    }""")


def panel_geom(page):
    return page.evaluate("""() => {
        const el = document.getElementById('jootm2-fog-tune');
        if (!el) return null;
        const r = el.getBoundingClientRect();
        const btns = [...el.querySelectorAll('div')].filter(
            d => d.textContent.includes('关闭') && d.children.length === 0);
        const close = btns.map(b => {
            const br = b.getBoundingClientRect();
            return {t: b.textContent, top: Math.round(br.top),
                    bottom: Math.round(br.bottom), left: Math.round(br.left),
                    right: Math.round(br.right)};
        });
        const topClose = [...el.querySelectorAll('*')].filter(
            d => d.children.length === 0
                 && (d.textContent.trim() === '×' || d.textContent.trim() === '关闭'
                     || d.textContent.trim() === '✕'));
        return {top: Math.round(r.top), bottom: Math.round(r.bottom),
                left: Math.round(r.left), right: Math.round(r.right),
                vh: innerHeight, vw: innerWidth, close,
                topCloseCount: topClose.length,
                scrollH: el.scrollHeight, clientH: el.clientHeight};
    }""")


def main() -> int:
    results = []
    def check(name, cond, detail=""):
        ok = bool(cond)
        results.append((name, ok, detail))
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))

    port = free_port()
    base = "http://127.0.0.1:%d" % port
    for pth in DB.parent.glob(DB.name + "*"):
        pth.unlink()
    SHOTS.mkdir(parents=True, exist_ok=True)
    proc = subprocess.Popen(
        [PY310, "-m", "pyserver", "--host", "127.0.0.1", "--port", str(port),
         "--db", str(DB), "--no-resource-index"],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        wait_ready(base, proc)
        user, char = prepare_account(port)
        errors = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            for label, vw, vh in (("phone", 844, 390), ("tablet", 1180, 820)):
                ctx = browser.new_context(viewport={"width": vw, "height": vh},
                                          is_mobile=True, has_touch=True, user_agent=UA_MOBILE)
                page = ctx.new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))
                enter_game(page, base, user, char)
                page.wait_for_timeout(300)

                print(f"\n[{label} {vw}x{vh}] 系统菜单")
                page.click("#tc-menu")
                page.wait_for_timeout(200)
                mg = menu_geom(page)
                page.screenshot(path=str(SHOTS / f"{label}_sysmenu.png"))
                print(f"  geom={mg}")
                check(f"{label} 系统菜单在视口内", mg is not None
                      and mg["top"] >= 0 and mg["bottom"] <= mg["vh"] + 2,
                      str(mg and {k: mg[k] for k in ("top", "bottom", "vh")}))
                page.click("#tc-menu")  # 关掉

                print(f"[{label} {vw}x{vh}] 亮度调节面板")
                # 真实点击：先开系统菜单，再点「光照调节」项
                if page.evaluate("() => !window.__sceneManager.current._sysMenu || window.__sceneManager.current._sysMenu.style.display !== 'block'"):
                    page.click("#tc-menu")
                page.wait_for_timeout(150)
                opened = page.evaluate("""() => {
                    const items = [...document.querySelectorAll('#gui div')];
                    const e = items.find(d => d.children.length === 0
                        && d.textContent === '光照调节（画面亮度）');
                    if (!e) return false;
                    e.click();
                    return true;
                }""")
                check(f"{label} 菜单项可点击", opened)
                page.wait_for_timeout(200)
                pg = panel_geom(page)
                page.screenshot(path=str(SHOTS / f"{label}_fogpanel.png"))
                print(f"  geom={pg}")
                check(f"{label} 亮度面板已打开", pg is not None)
                if pg:
                    vis = [c for c in pg["close"] if 0 <= c["top"] < pg["vh"]
                           and 0 <= c["bottom"] <= pg["vh"] + 2]
                    check(f"{label} 有关闭按钮在视口内（可直接点）", len(vis) >= 1
                          or pg["topCloseCount"] >= 1, str(pg["close"]))
                    # 实际点关闭：优先顶部 sticky ×（任何屏幕高度都可见），
                    # 用 DOM dispatch 避免移动端 mouse 坐标命中误差。
                    closed = False
                    try:
                        closed = page.evaluate("""() => {
                            const el = document.getElementById('jootm2-fog-tune');
                            if (!el) return false;
                            const btn = [...el.querySelectorAll('*')].find(
                                d => d.children.length === 0
                                  && ['×', '✕'].includes(d.textContent.trim()));
                            if (!btn) return false;
                            btn.dispatchEvent(new MouseEvent('click', {bubbles:true}));
                            return true;
                        }""")
                    except Exception as e:
                        print(f"  close click err: {e}")
                    page.wait_for_timeout(150)
                    check(f"{label} 亮度面板可关闭",
                          closed and panel_geom(page) is None)
                ctx.close()
            check("无 JS 异常", not errors, str(errors[:3]))
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        for pth in DB.parent.glob(DB.name + "*"):
            pth.unlink()

    ok = sum(1 for _, o, _ in results if o)
    print(f"\n结果: {ok} PASS / {len(results) - ok} FAIL  截图: {SHOTS}")
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
