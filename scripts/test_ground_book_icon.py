#!/usr/bin/env python3
"""地面掉落技能书图标回归（Playwright，Python 3.9 跑）。

技能书 StdMode=4 在 StdItems.csv 里 Looks=0，旧版 `_drawGroundItem` 用
`g.looks > 0` 守卫直接跳过——书掉在地上只有名字没有图标，和此前「仓库
保管栏技能书没图标」是同一类坑。本测试进游戏后直接驱动场景的
`_drawGroundItem`：既要 looks=0 时调 `_drawDropTex(0)`，也要确认
DnItems.WIX 第 0 帧真能解出贴图（原版 PlayScn.pas:1074 就是取
`WDnItem.Images[Looks]`，第 0 帧非空）。

    D:/Python39/python.exe scripts/test_ground_book_icon.py
"""
from __future__ import annotations

import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "_bookicon.db"
PY310 = r"D:/Python310/python.exe"
P = F = 0


def check(name, cond, detail=""):
    global P, F
    ok = bool(cond)
    P += ok
    F += not ok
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
    # 本测试还要验证真实 DnItems 第 0 帧能解包，必须让服务端生成
    # frontend/resources.json（--no-resource-index 会让 getLib 拿不到 URL）。
    index_file = ROOT / "frontend" / "resources.json"
    index_existed = index_file.exists()
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [PY310, "-m", "pyserver", "--host", "127.0.0.1", "--port", str(port),
         "--db", str(DB), "--no-bots"],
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

        sys.path.insert(0, str(ROOT / "scripts"))
        from smoke_ws import WS
        pre = WS("127.0.0.1", port, "/ws", timeout=1.0)
        for m in ({"type": "register", "username": "player", "password": "e2e1234"},
                  {"type": "login", "username": "player", "password": "e2e1234"},
                  {"type": "listCharacters"},
                  {"type": "createCharacter", "name": "BookIconBot", "sex": 0,
                   "hair": 1, "job": 0}):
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
            page.evaluate("() => window.__conn.send('enterGame', {name:'BookIconBot'})")
            page.wait_for_function(
                "window.__sceneManager.current && window.__sceneManager.current.constructor.name === 'NoticeScene'",
                timeout=15000)
            page.evaluate("() => window.__conn.send('noticeOk', {name:'BookIconBot'})")
            page.wait_for_function(
                "window.__sceneManager.current && window.__sceneManager.current.self",
                timeout=15000)

            result = page.evaluate("""async () => {
                const s = window.__sceneManager.current;
                const calls = [];
                const orig = s._drawDropTex;
                s._drawDropTex = (c, looks, x, y) => { calls.push(looks); return true; };
                const ctx = {
                    save(){}, restore(){}, beginPath(){}, arc(){}, fill(){},
                    fillText(){}, drawImage(){}
                };
                s._drawGroundItem(ctx, {id:1, x:0, y:0, gold:0,
                                        name:'基本剑术', looks:0}, 100, 100, 0);
                s._drawGroundItem(ctx, {id:2, x:0, y:0, gold:0,
                                        name:'木剑', looks:12}, 100, 100, 0);
                s._drawGroundItem(ctx, {id:3, x:0, y:0, gold:30,
                                        name:'金币', looks:113}, 100, 100, 0);
                s._drawDropTex = orig;
                // 真实 DnItems 第 0 帧：确认不是「guard 放开了但资源解不出来」。
                // 先直接预热图库（首屏资源索引是异步到的），再让 _drawDropTex
                // 自己走一遍缓存命中路径。
                let realOk = false, diag = {};
                try {
                    const mod = await import('/image/Images.mjs');
                    const lib = mod.getLib('dnitems');
                    diag.lib = !!lib;
                    const t0 = lib && await lib.getTexture(0);
                    diag.tex = t0 ? {w:t0.width, h:t0.height} : null;
                    s._drawDropTex(ctx, 0, 0, 0);          // 首拍只登记异步加载
                    await new Promise(r => setTimeout(r, 50));
                    realOk = !!t0 && s._drawDropTex(ctx, 0, 0, 0);
                } catch (e) { diag.err = String(e); }
                return {calls, realOk, diag};
            }""")
            print("  [debug]", result)
            check("Skills looks=0 走贴图路径", 0 in result["calls"])
            check("普通物品正常画", 12 in result["calls"])
            check("金币钱袋仍按 looks 画", 113 in result["calls"])
            check("DnItems 第 0 帧能解出贴图", result["realOk"])
            check("无前端异常", not errors, ";".join(errors[:3]))
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        for f in (DB, Path(str(DB) + "-wal"), Path(str(DB) + "-shm")):
            if f.exists():
                f.unlink()
        if not index_existed and index_file.exists():
            index_file.unlink()   # 测试临时生成的资源索引，不留在工作区
    print(f"\n结果: {P} PASS / {F} FAIL")
    return 1 if F else 0


if __name__ == "__main__":
    sys.exit(main())
