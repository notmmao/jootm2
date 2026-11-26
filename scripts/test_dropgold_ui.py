#!/usr/bin/env python3
"""丢金币 UI 链路 Playwright 回归：进游戏 → 点金币 → 点画面 → 弹窗 → 输入 → 点确定 → 断言落地。

    D:/Python39/python.exe scripts/test_dropgold_ui.py
"""
from __future__ import annotations

import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "_dgui.db"
PY310 = r"D:/Python310/python.exe"
P = F = 0
results = []


def check(name, cond, detail=""):
    global P, F
    ok = bool(cond)
    P += ok
    F += not ok
    results.append((name, ok))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def main() -> int:
    for f in (DB, Path(str(DB) + "-wal"), Path(str(DB) + "-shm")):
        if f.exists():
            f.unlink()
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [PY310, "-m", "pyserver", "--host", "127.0.0.1", "--port", str(port),
         "--db", str(DB), "--no-bots", "--no-resource-index"],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        for _ in range(300):
            if proc.poll() is not None:
                raise RuntimeError("server died")
            try:
                urllib.request.urlopen(base + "/api/status", timeout=1)
                break
            except Exception:
                time.sleep(0.2)
        # WS 前置注册
        sys.path.insert(0, str(ROOT / "scripts"))
        from smoke_ws import WS
        pre = WS("127.0.0.1", port, "/ws", timeout=1.0)
        for m in ({"type": "register", "username": "player", "password": "e2e1234"},
                  {"type": "login", "username": "player", "password": "e2e1234"},
                  {"type": "listCharacters"},
                  {"type": "createCharacter", "name": "DGBot", "sex": 0, "hair": 1, "job": 0}):
            pre.send(m)
            pre.drain(16)
        pre.close()

        from playwright.sync_api import sync_playwright
        errors = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_context(viewport={"width": 1280, "height": 800}).new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_function(
                "window.__conn && window.__conn.connected === true", timeout=30000)
            page.fill("input[type=text]", "player")
            page.fill("input[type=password]", "e2e1234")
            page.press("input[type=password]", "Enter")
            page.wait_for_function(
                "window.__sceneManager.current && window.__sceneManager.current.constructor.name === 'SelectCharScene'",
                timeout=25000)
            page.evaluate("() => window.__conn.send('listCharacters')")
            page.wait_for_timeout(300)
            page.evaluate("() => window.__conn.send('enterGame', {name:'DGBot'})")
            page.wait_for_function(
                "window.__sceneManager.current && window.__sceneManager.current.constructor.name === 'NoticeScene'",
                timeout=15000)
            page.evaluate("() => window.__conn.send('noticeOk', {name:'DGBot'})")
            page.wait_for_function(
                "window.__sceneManager.current && window.__sceneManager.current.self && Array.isArray(window.__sceneManager.current.self.items)",
                timeout=15000)
            page.wait_for_timeout(2000)

            # GM 刷钱
            page.evaluate("() => window.__conn.send('say', {text:'@金 10000'})")
            page.wait_for_timeout(800)
            gold0 = page.evaluate("() => window.__sceneManager.current.self?.gold")
            check("GM 刷钱后 self.gold 已同步", (gold0 or 0) >= 10000, str(gold0))

            # hook conn.send 记录 dropGold 出帧
            page.evaluate("""() => {
                window.__sent = [];
                const c = window.__conn, orig = c.send.bind(c);
                c.send = (t, p) => { window.__sent.push([t, p]); return orig(t, p); };
            }""")

            # 1) 打开背包（若未显示）
            opened = page.evaluate("""() => {
                const s = window.__sceneManager.current;
                if (s.bagPanel && s.bagPanel.style.display !== 'none') return true;
                // 模拟按 B 或调用 toggle
                if (s._toggleBag) { s._toggleBag(); return true; }
                return false;
            }""")
            page.wait_for_timeout(500)

            # 2) 点金币（goldEl）
            clicked = page.evaluate("""() => {
                const s = window.__sceneManager.current;
                if (!s.goldEl) return 'no goldEl';
                s.goldEl.click();
                return s._goldPicked ? 'picked' : 'not-picked';
            }""")
            check("点金币进入拿起态", clicked == "picked", clicked)

            # 3) 点游戏画面 → 应弹「你想放下多少金币?」
            pre_click = page.evaluate("""() => {
                const s = window.__sceneManager.current;
                const hit = document.elementFromPoint(640, 400);
                return {goldPicked: s._goldPicked, scene: s.constructor.name,
                        hit: hit && hit.tagName, pickedItem: !!s.pickedItem};
            }""")
            print("  [debug] 点画面前:", pre_click)
            page.mouse.click(640, 400)
            page.wait_for_timeout(600)
            dlg = page.evaluate("""() => {
                const t = document.body.innerText || '';
                return t.includes('你想放下多少金币');
            }""")
            print("  [debug] 点画面后 goldPicked:",
                  page.evaluate("() => window.__sceneManager.current._goldPicked"))
            check("点画面弹出丢金币对话框", dlg)

            # 4) 在输入框敲数字（真实鼠标点击聚焦 + 键盘输入）
            box = page.evaluate("""() => {
                for (const i of document.querySelectorAll('input')) {
                    const r = i.getBoundingClientRect();
                    if (r.width > 0) return {x: r.x + r.width/2, y: r.y + r.height/2};
                }
                return null;
            }""")
            if box:
                page.mouse.click(box["x"], box["y"])
                page.keyboard.type("500")
                val = page.evaluate("""() => {
                    for (const i of document.querySelectorAll('input')) {
                        const r = i.getBoundingClientRect();
                        if (r.width > 0) return i.value;
                    }
                    return null;
                }""")
                check("对话框输入框可键入数字", val == "500", repr(val))
            else:
                check("对话框输入框存在", False, "找不到输入框")

            # 5) 真实鼠标点「确定」按钮（遮罩内 left:248px top:114px 的 div，
            #    style 经浏览器归一化，用 computedStyle 匹配）
            sent_before = page.evaluate("() => window.__sent.length")
            btn = page.evaluate("""() => {
                for (const el of document.querySelectorAll('div')) {
                    const cs = getComputedStyle(el);
                    if (cs.left === '248px' && cs.top === '114px' && cs.cursor === 'pointer') {
                        const r = el.getBoundingClientRect();
                        if (r.width > 0) return {x: r.x + r.width/2, y: r.y + r.height/2};
                    }
                }
                return null;
            }""")
            check("确定按钮可定位", bool(btn), str(btn))
            if btn:
                page.mouse.click(btn["x"], btn["y"])
            page.wait_for_timeout(800)
            sent = page.evaluate("() => window.__sent.slice(%d)" % sent_before)
            types = [s[0] for s in sent]
            check("点确定发出 dropGold", "dropGold" in types,
                  f"出帧: {types}")
            dg = next((s[1] for s in sent if s[0] == "dropGold"), None)
            check("dropGold 载荷数量正确", dg and dg.get("gold") == 500, str(dg))

            # 6) 服务端回执：金币减少 + 系统消息 + 地面金币
            page.wait_for_timeout(1200)
            gold1 = page.evaluate("() => window.__sceneManager.current.self?.gold")
            check("服务端扣减金币", (gold0 or 0) - (gold1 or 0) == 500,
                  f"{gold0}→{gold1}")
            sysmsg = page.evaluate("""() => {
                const s = window.__sceneManager.current;
                const log = (s._sysLog || []).join('|') + '|' + (document.body.innerText || '');
                return log.includes('丢弃了 500');
            }""")
            check("系统消息「丢弃了 500 金币」", sysmsg)
            ground = page.evaluate("""() => {
                const s = window.__sceneManager.current;
                let n = 0;
                if (s.groundItems) { for (const g of (s.groundItems.values?.() || s.groundItems)) { if (g && (g.gold || g.isGold)) n++; } }
                return n;
            }""")
            check("地面出现金币堆", ground > 0, f"n={ground}")

            # 7) 边界：丢弃超过身上金币应被拒（火炬口径 0<amount<=Gold）
            page.evaluate("() => window.__conn.send('say', {text:'@金 20000'})")
            page.wait_for_timeout(600)
            g2 = page.evaluate("() => window.__sceneManager.current.self?.gold")
            page.evaluate("""() => {
                const s = window.__sceneManager.current;
                s.goldEl.click();
                s._showDropGoldDialog();
            }""")
            page.wait_for_timeout(400)
            page.evaluate("""() => {
                for (const i of document.querySelectorAll('input')) {
                    const r = i.getBoundingClientRect();
                    if (r.width > 0) { i.value = '99999999'; }
                }
            }""")
            before2 = page.evaluate("() => window.__sent.length")
            btn2 = page.evaluate("""() => {
                for (const el of document.querySelectorAll('div')) {
                    const cs = getComputedStyle(el);
                    if (cs.left === '248px' && cs.top === '114px' && cs.cursor === 'pointer') {
                        const r = el.getBoundingClientRect();
                        if (r.width > 0) return {x: r.x + r.width/2, y: r.y + r.height/2};
                    }
                }
                return null;
            }""")
            check("超额场景确定按钮可定位", bool(btn2))
            if btn2:
                page.mouse.click(btn2["x"], btn2["y"])
            page.wait_for_timeout(900)
            sent2 = page.evaluate("() => window.__sent.slice(%d)" % before2)
            gold3 = page.evaluate("() => window.__sceneManager.current.self?.gold")
            check("超额丢弃：请求发出但金币未减", 
                  any(s[0] == "dropGold" for s in sent2) and gold3 == g2,
                  f"{g2}→{gold3}")
            reject_msg = page.evaluate("""() => (document.body.innerText || '').includes('无法丢弃这么多金币')""")
            check("超额丢弃有拒绝提示", reject_msg)

            if errors:
                check("页面 JS 无报错", False, "; ".join(errors)[:200])
            else:
                check("页面 JS 无报错", True)
            browser.close()
    finally:
        proc.kill()
        try:
            proc.wait(timeout=5)
        except Exception:
            pass
        for f in (DB, Path(str(DB) + "-wal"), Path(str(DB) + "-shm")):
            if f.exists():
                try:
                    f.unlink()
                except Exception:
                    pass
    failed = [r for r in results if not r[1]]
    print(f"\n{'='*50}\n共 {len(results)} 项，失败 {len(failed)} 项")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
