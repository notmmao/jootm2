#!/usr/bin/env python3
"""浏览器端验证挖矿原版对齐（Playwright，Python 3.9；服务端 3.10）。

验证点：
- SM_HEAVYHIT 用 HA.ActHeavyHit(264 起) 而不是普通挥砍(200 起)；
- DIG 命中在重击第 5 帧生成 Effect.wil 碎石飞溅（digFrag）；
- ET_PILESTONES 地面事件按 EventParam 1..5 取 Effect.wil 64+i，
  同格再命中只升级不重复建，5 分钟后过期。

用法：D:/Python39/python.exe scripts/test_mining_fx.py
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
DB = ROOT / "data" / "_tmp_mining_fx.db"
P = F = 0


def check(name, cond, detail=""):
    global P, F
    ok = bool(cond)
    P += ok
    F += not ok
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))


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

            frames = page.evaluate("""async () => {
                const A = await import('/actor/actorData.mjs');
                const act = (seg, dir) => {
                    const s = seg, i = s.start + dir * (s.frame + s.skip);
                    return [i, i + s.frame - 1];
                };
                return {normal: act(A.HA.hit, 0), heavy: act(A.HA.heavyHit, 0),
                        dir4: act(A.HA.heavyHit, 4)};
            }""")
            check("HA.heavyHit = Actor.pas 的 264 起 6 帧", frames["heavy"] == [264, 269], str(frames))
            check("重击与普通攻击是不同动画段", frames["normal"] != frames["heavy"], str(frames))
            check("重击按方向取段（dir4 = 264+4*8）", frames["dir4"] == [296, 301], str(frames))

            injected = page.evaluate("""() => {
                const sc = window.__sceneManager.current;
                const me = sc.self;
                const ent = {id: 999991, type: 'player', name: '矿工',
                             x: me.x + 1, y: me.y, dir: 2, hp: 10, maxHp: 10};
                sc.entities.set(ent.id, ent);
                sc.onMessage('attack', {type: 'attack', attackerId: ent.id,
                                        targetId: 0, damage: 0, dir: 2,
                                        heavyHit: true, dig: true,
                                        x: ent.x, y: ent.y});
                return {action: ent._action, pending: ent._pendingAct?.action || ''};
            }""")
            check("挖矿广播走 heavyHit 动作",
                  injected["action"] == "heavyHit" or injected["pending"] == "heavyHit",
                  str(injected))
            page.wait_for_timeout(650)
            dig = page.evaluate("() => window.__sceneManager.current.effects.filter(f => f.kind === 'digFrag').length")
            check("DIG 命中生成一次性碎石飞溅", dig >= 1, f"digFrag={dig}")

            pile = page.evaluate("""() => {
                const sc = window.__sceneManager.current;
                const x = sc.self.x, y = sc.self.y;
                sc.onMessage('pileStones', {type: 'pileStones', x, y, level: 2});
                sc.onMessage('pileStones', {type: 'pileStones', x, y, level: 4});
                const list = sc.effects.filter(f => f.kind === 'pileStones' && f.x === x && f.y === y);
                return {count: list.length, level: list[0]?.level};
            }""")
            check("同格碎石堆只建一个事件", pile["count"] == 1, str(pile))
            check("再次命中只升级 EventParam", pile["level"] == 4, str(pile))
            page.wait_for_timeout(500)
            # 渲染循环在无头页里不一定推进，直接调用地面事件绘制分支验证帧号
            drawn = page.evaluate("""() => {
                const sc = window.__sceneManager.current;
                const ev = sc.effects.find(f => f.kind === 'pileStones');
                const calls = [], orig = sc._fxTexture;
                sc._fxTexture = (def, frame) => {
                    calls.push([def.lib, def.base, frame]);
                    return {canvas: {}, px: 0, py: 0};
                };
                sc._drawGroundEvent({drawImage() {}}, ev, 10, 20);
                sc._fxTexture = orig;
                return calls;
            }""")
            check("碎石堆按 Effect.wil 64+(EventParam-1) 画在地面层",
                  drawn == [["effect", 64, 3]], str(drawn))
            check("无前端脚本异常", not errors, "; ".join(errors[:3]))
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
    print(f"\n结果: {P} PASS / {F} FAIL")
    return 1 if F else 0


if __name__ == "__main__":
    sys.exit(main())
