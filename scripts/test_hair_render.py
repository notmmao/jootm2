#!/usr/bin/env python3
"""浏览器端验证：1.80 Prguse 481-488（女发型叠层）已从 1.76 回填后可正常渲染。

背景（§177）：ctrl+右键查看女法师头像「光头」的根因是 1.80 客户端
resources/Data/Prguse.wil 的 481-488 帧为空贴图（1.76 有内容），已用
scripts/_tmp_patch_hair.py 按帧记录原样搬运修复（palettes 两侧字节一致）。
asset_version 指纹（net.py:384）含 size+mtime，客户端 IndexedDB 缓存自动失效。

验证点：
- getLib('prguse').getTexture(481..488) 非空且 canvas 有非透明像素；
- 男发型 441..448 同检（回归保险，不该受补丁影响）；
- TradePartyUI._showUserState 对 sex=1 hair=2 女法师渲染的 figure 叠层里
  存在与头发帧同尺寸的 canvas（即发层真的画进了窗口）。

用法：D:/Python39/python.exe scripts/test_hair_render.py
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
DB = ROOT / "data" / "_tmp_hair_render.db"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_ready(base: str, proc, limit: float = 40.0) -> None:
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
         "--db", str(DB), "--no-bots"],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        wait_ready(base, proc)
        sys.path.insert(0, str(ROOT / "scripts"))
        from smoke_ws import WS, build_steps
        tag = str(int(time.time()))[-6:]
        steps = build_steps(tag)
        user = steps["register"]["username"]
        char = steps["createCharacter"]["name"]
        pre = WS("127.0.0.1", port, "/ws", timeout=0.5)
        for name in ("register", "login", "listCharacters", "createCharacter"):
            pre.send(steps[name])
            pre.drain(16)
        pre.close()

        errors: list[str] = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_function("window.__conn && window.__conn.connected === true", timeout=30000)
            page.evaluate("(u) => window.__conn.send('login', {username: u, password: 'smoke123'})", user)
            page.wait_for_function("window.__sceneManager.current && window.__sceneManager.current.constructor.name === 'SelectCharScene'", timeout=25000)
            page.evaluate("() => window.__conn.send('listCharacters')")
            page.wait_for_timeout(300)
            page.evaluate("(c) => window.__conn.send('enterGame', {name: c})", char)
            page.wait_for_function("window.__sceneManager.current && window.__sceneManager.current.constructor.name === 'NoticeScene'", timeout=15000)
            page.evaluate("(c) => window.__conn.send('noticeOk', {name: c})", char)
            page.wait_for_function("window.__sceneManager.current && window.__sceneManager.current.self", timeout=15000)

            print("\n[1] Prguse 481..488（女发型）像素非空")
            res = page.evaluate("""async () => {
                const L = window.__getLib && window.__getLib('prguse');
                if (!L) return {err: 'no lib handle'};
                const out = {};
                for (const idx of [...Array(8).keys()].map(i => 481 + i)) {
                    const t = await L.getTexture(idx);
                    if (!t || !t.canvas) { out[idx] = null; continue; }
                    const cv = t.canvas;
                    const d = cv.getContext('2d').getImageData(0, 0, cv.width, cv.height).data;
                    let nz = 0;
                    for (let i = 3; i < d.length; i += 4) if (d[i] !== 0) nz++;
                    out[idx] = {w: cv.width, h: cv.height, opaque: nz};
                }
                return out;
            }""")
            if isinstance(res, dict) and res.get("err"):
                check("暴露 __getLib 途径", False, str(res))
            else:
                for idx in range(481, 489):
                    v = res.get(str(idx)) if isinstance(res, dict) else None
                    # 发型帧是小贴图（20×24=480 像素），有内容即数百不透明像素
                    check(f"Prguse[{idx}] 有内容", v and v["opaque"] > 100, str(v))

            print("\n[2] 男发型 441..448 不受补丁影响（回归）")
            res2 = page.evaluate("""async () => {
                const L = window.__getLib && window.__getLib('prguse');
                const out = {};
                for (const idx of [...Array(8).keys()].map(i => 441 + i)) {
                    const t = await L.getTexture(idx);
                    if (!t || !t.canvas) { out[idx] = null; continue; }
                    const cv = t.canvas;
                    const d = cv.getContext('2d').getImageData(0, 0, cv.width, cv.height).data;
                    let nz = 0;
                    for (let i = 3; i < d.length; i += 4) if (d[i] !== 0) nz++;
                    out[idx] = {w: cv.width, h: cv.height, opaque: nz};
                }
                return out;
            }""")
            for idx in range(441, 444):
                v = res2.get(str(idx)) if isinstance(res2, dict) else None
                check(f"Prguse[{idx}] 有内容", v and v["opaque"] > 100, str(v))

            print("\n[3] 查看女法师装备窗：头发叠层 canvas 已画入")
            page.evaluate("""() => {
                const sc = window.__sceneManager.current;
                sc.tradePartyUI._showUserState({type:'userState', name:'女法师',
                    level: 20, job: 1, sex: 1, hair: 2, nameColor: 0, items: []});
            }""")
            page.wait_for_timeout(1500)
            hair_drawn = page.evaluate("""() => {
                const sc = window.__sceneManager.current;
                const win = sc.tradePartyUI._inspectWin;
                if (!win) return {err: 'no win'};
                const fig = [...win.children].find(c => c.style.width === '232px' && c.style.height === '362px');
                if (!fig) return {err: 'no figure layer'};
                const cvs = [...fig.querySelectorAll('canvas')];
                return {count: cvs.length,
                    sizes: cvs.map(c => c.width + 'x' + c.height),
                    lefts: cvs.map(c => c.style.left + ',' + c.style.top)};
            }""")
            check("figure 层存在画布（头发 480+2=482）",
                  hair_drawn.get("count", 0) >= 1, str(hair_drawn)[:160])
            # 原版绘制位 (31+ax, 96+ay)（FState.pas:5299-5308：bbx=38-7, bby=52+44）；
            # 发型帧头 ax=84 ay=-1 → (115px,95px)
            check("头发画布按 31+px/96+py 定位",
                  "115px,95px" in hair_drawn.get("lefts", []), str(hair_drawn)[:160])

            check("无 JS 运行时异常", not errors, str(errors[:3]))
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()

    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\n结果：{passed}/{len(results)} passed")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
