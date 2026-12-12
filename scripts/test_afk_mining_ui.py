"""离线挖矿模式浏览器级 E2E（Playwright，Python 3.9）。

真起临时服，打开 afk.html 高级功能：模式下拉 / 请求 payload / 回执 / 整页截图。
    D:/Python39/python.exe scripts/test_afk_mining_ui.py --shots data/shots/afk-mining
"""
from __future__ import annotations

import json
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
PY310 = r"D:/Python310/python.exe"
SHOTS = ROOT / "data" / "shots" / "afk-mining"
if "--shots" in sys.argv:
    i = sys.argv.index("--shots")
    if i + 1 < len(sys.argv) and not sys.argv[i + 1].startswith("--"):
        SHOTS = Path(sys.argv[i + 1])
P = F = 0
SHOT_N = 0


def check(name, cond, detail=""):
    global P, F
    ok = bool(cond)
    P, F = P + ok, F + (not ok)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))


def shot(page, tag):
    global SHOT_N
    SHOT_N += 1
    SHOTS.mkdir(parents=True, exist_ok=True)
    p = SHOTS / f"{SHOT_N:02d}_{tag}.png"
    page.screenshot(path=str(p), full_page=True)
    print(f"  [shot] {p}")


def pick_port():
    for port in range(8091, 8100):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    raise RuntimeError("8091~8099 全占用")


def wait_ready(base, proc, limit=40):
    end = time.time() + limit
    while time.time() < end:
        if proc.poll() is not None:
            raise RuntimeError("服务端提前退出")
        try:
            urllib.request.urlopen(base + "/api/status", timeout=2).read()
            return
        except Exception:
            time.sleep(0.2)
    raise RuntimeError("启动超时")


def main():
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "scripts"))
    from smoke_ws import WS, build_steps
    from pyserver import auth_token

    tmp = ROOT / "data" / "tmp" / "_t_afkmining"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    port = pick_port()
    base = "http://127.0.0.1:%d" % port
    proc = subprocess.Popen(
        [PY310, "-m", "pyserver", "--host", "127.0.0.1", "--port", str(port),
         "--db", str(tmp / "test.db"), "--no-resource-index"],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    ws_list = []
    try:
        wait_ready(base, proc)
        steps = build_steps(str(int(time.time()))[-6:])
        steps["register"]["username"] = "player"   # 内置 GM 账号 → 高级功能可见
        steps["login"]["username"] = "player"
        char = "叶奈法"
        steps["createCharacter"]["name"] = char
        ws = WS("127.0.0.1", port, "/ws", timeout=1.0)
        ws_list.append(ws)
        for n in ("register", "login", "listCharacters", "createCharacter"):
            ws.send(steps[n]); ws.drain(16)
        conn = sqlite3.connect(str(tmp / "test.db"))
        acc = conn.execute("SELECT id FROM accounts WHERE username='player'").fetchone()
        cid = conn.execute(
            "SELECT id FROM characters WHERE account_id=? AND name=?",
            (acc[0], char)).fetchone()[0]
        with conn:
            conn.execute("UPDATE characters SET level=30 WHERE id=?", (cid,))
        conn.close()
        token = auth_token.issue(acc[0], "player")

        errors, payloads, dialogs = [], [], []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("dialog", lambda d: (dialogs.append(d.message), d.accept()))

            def on_request(req):
                if req.url.endswith("/api/dash/adv/action") and req.method == "POST":
                    try:
                        payloads.append(json.loads(req.post_data or "{}"))
                    except ValueError:
                        pass
            page.on("request", on_request)

            page.goto(base + "/afk.html", wait_until="domcontentloaded", timeout=30000)
            page.fill("#token", token)
            page.click("#authBtn")
            page.wait_for_selector("#dashboard:not(.hidden)", timeout=15000)
            page.wait_for_selector("#advModeSel", timeout=15000)

            print("\n[1] 模式入口")
            opts = page.locator("#advModeSel option").all_text_contents()
            check("高级功能有打怪/挖矿两模式",
                  any("打怪" in x for x in opts) and any("挖矿" in x for x in opts),
                  str(opts))
            shot(page, "01_mode_selector")

            print("\n[2] 选择挖矿并启动")
            page.select_option("#advMapSel", "D401")
            page.select_option("#advModeSel", "mine")
            page.select_option("#advMinSel", "30")
            shot(page, "02_mine_selected")
            page.click("#advStart")
            page.wait_for_function(
                "() => document.querySelector('#advMsg').textContent.includes('挖矿模式')",
                timeout=15000)
            check("启动请求携带 mode=mine",
                  any(p.get("action") == "remoteStart" and p.get("mode") == "mine"
                      and p.get("mapId") == "D401" for p in payloads),
                  str(payloads[-1:] if payloads else []))
            check("回执标注挖矿模式",
                  "挖矿模式" in page.inner_text("#advMsg"), page.inner_text("#advMsg"))
            check("确认文案区分挖矿", any("挖矿" in x for x in dialogs),
                  str(dialogs[-1:] if dialogs else []))
            shot(page, "03_mine_started")
            check("全程无 JS 异常", not errors, "; ".join(errors)[:200])
            browser.close()
    finally:
        for w in ws_list:
            try:
                w.close()
            except Exception:
                pass
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n结果: {P} PASS / {F} FAIL；截图 {SHOTS}")
    return 1 if F else 0


if __name__ == "__main__":
    raise SystemExit(main())
