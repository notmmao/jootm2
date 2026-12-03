#!/usr/bin/env python3
"""浏览器端视效回归（Playwright，需 Python 3.9）：

1. 雷电术（magicId 11，非 fly）一次施法只创建一次命中特效——历史上
   magicFire 与延迟 attack 的 _attackHit 各 spawn 一次，画面劈两次。
2. 移动插值中途死亡：death 后插值字段被清空、偏移恒 0，尸体不再滑步；
   死后到达的 move 被忽略。
3. 僵尸出土（digUp，MA23 death 段 20 帧×100ms）动画未播完时到达的 move
   只进单槽缓存，动画不被覆盖；到期后衔接最后一条（原版 Actor.pas:1622
   动作未结束不消费下一条消息的最小机制）。
4. 诱惑之光（magicId 20）命中特效跟随目标移动（原版 PlayScn.pas:1459-1466
   绑 TargetActor，magiceff.pas:803-815 每帧读目标坐标含行走偏移）；
   其他定点技能（雷电）不跟随；目标尸体零偏移；无目标回退固定点。

    D:/Python39/python.exe scripts/test_visual_fx.py
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
PY310 = r"D:/Python310/python.exe"
DB = ROOT / "data" / "_tmp_visual_fx.db"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def api(base: str, path: str) -> dict:
    with urllib.request.urlopen(base + path, timeout=2) as r:
        return json.loads(r.read().decode("utf-8"))


def wait_ready(base: str, proc, limit: float = 30.0) -> None:
    end = time.time() + limit
    while time.time() < end:
        if proc.poll() is not None:
            raise RuntimeError("服务端提前退出")
        try:
            api(base, "/api/status")
            return
        except Exception:
            time.sleep(0.2)
    raise RuntimeError("服务端启动超时")


# 注入探针：stub _spawnFx 记录全部特效创建；包装 _drawFx 记录诱惑特效绘制参数。
PROBE_SETUP = """() => {
    const s = window.__sceneManager.current;
    const origSpawn = s._spawnFx.bind(s);
    window.__fxSpawns = [];
    s._spawnFx = (fx) => { window.__fxSpawns.push(fx); origSpawn(fx); };
    const origDraw = s._drawFx.bind(s);
    window.__temptDraws = [];
    s._drawFx = (ctx, def, frame, gx, gy, ox, oy) => {
        if (def && def.lib === 'magic' && def.base === 1570) {
            window.__temptDraws.push({gx, gy, ox, oy});
        }
        origDraw(ctx, def, frame, gx, gy, ox, oy);
    };
    // 诊断：包装 render，捕获每帧异常（渲染循环若被异常打断，后续断言会集体失效）
    const origRender = s.render.bind(s);
    window.__renderFrames = 0;
    window.__renderErrors = [];
    s.render = (ctx) => {
        try {
            origRender(ctx);
            window.__renderFrames++;
        } catch (e) {
            window.__renderErrors.push(String(e && e.stack || e).slice(0, 400));
            try { origRender(ctx); } catch (e2) {}
        }
    };
}"""

# 建探针怪（直接塞 entities，绕过服务端；本测试只验前端消息消费逻辑）。
MK_ENTITY = """(args) => {
    const s = window.__sceneManager.current;
    const e = {id: args.id, type: 'monster', name: 'probe' + args.id,
               x: args.x, y: args.y, dir: 0, raceImg: args.raceImg,
               appr: 3, alive: true};
    s.entities.set(args.id, e);
    return {x: e.x, y: e.y};
}"""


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

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_function(
                "window.__conn && window.__conn.connected === true", timeout=30000)
            page.evaluate("(u) => window.__conn.send('login', {username:u, password:'smoke123'})",
                          user)
            page.wait_for_function(
                "window.__sceneManager.current && "
                "window.__sceneManager.current.constructor.name === 'SelectCharScene'",
                timeout=25000)
            page.evaluate("() => window.__conn.send('listCharacters')")
            page.wait_for_timeout(300)
            page.evaluate("(c) => window.__conn.send('enterGame', {name:c})", char)
            page.wait_for_function(
                "window.__sceneManager.current && "
                "window.__sceneManager.current.constructor.name === 'NoticeScene'",
                timeout=15000)
            page.evaluate("(c) => window.__conn.send('noticeOk', {name:c})", char)
            page.wait_for_function(
                "window.__sceneManager.current && "
                "window.__sceneManager.current.constructor.name === 'PlayScene'",
                timeout=25000)
            page.wait_for_selector("#autoPilotBtn", timeout=25000)
            # render 在地图未加载时提前返回（!mapActor.map），本测试的到期衔接 /
            # 弹道落地 / 诱惑绘制都依赖 render 实体与特效循环，必须先等地图就绪。
            page.wait_for_function(
                "window.__sceneManager.current.mapActor && "
                "window.__sceneManager.current.mapActor.map", timeout=30000)
            page.evaluate(PROBE_SETUP)

            # ---------- [1] 雷电一次施法只创建一次命中特效 ----------
            print("\n=== [1] 雷电术非 fly 命中特效只创建一次 ===")
            page.evaluate("""() => {
                const s = window.__sceneManager.current;
                const self = s.self;
                const mob = {id: 90011, type: 'monster', name: 'thunderProbe',
                             x: self.x + 2, y: self.y, dir: 0, raceImg: 9,
                             appr: 3, alive: true};
                s.entities.set(mob.id, mob);
                s.onMessage('magicFire', {type: 'magicFire', casterId: self.id,
                                          magicId: 11, targetX: mob.x, targetY: mob.y});
                s.onMessage('attack', {type: 'attack', attackerId: self.id,
                                       targetId: mob.id, damage: 5, magicId: 11});
            }""")
            page.wait_for_timeout(500)   # _attackHit 延迟 HIT_FRAME_MS=170ms
            n = page.evaluate(
                "window.__fxSpawns.filter(f => f.kind === 'hit' && f.fx === 'thunder').length")
            check("雷电命中特效创建数 = 1（基线为 2：magicFire + _attackHit 双劈）",
                  n == 1, f"count={n}")

            # 灵魂火符（fly 弹道）仍只在落地炸一次（§233 已修，防回归）
            page.evaluate("""() => {
                const s = window.__sceneManager.current;
                const self = s.self;
                const mob = s.entities.get(90011);
                s.onMessage('magicFire', {type: 'magicFire', casterId: self.id,
                                          magicId: 13, targetX: mob.x, targetY: mob.y});
                s.onMessage('attack', {type: 'attack', attackerId: self.id,
                                       targetId: mob.id, damage: 5, magicId: 13});
            }""")
            page.wait_for_timeout(600)   # fly 55ms/格×2 格 + HIT_FRAME_MS
            n = page.evaluate(
                "window.__fxSpawns.filter(f => f.kind === 'hit' && f.fx === 'boomSoulfu').length")
            check("灵魂火符爆炸仍只 1 次（fly 归弹道落地）", n == 1, f"count={n}")

            # ---------- [2] 移动插值中途死亡 ----------
            print("\n=== [2] 移动插值中途死亡：offset 恒 0、尸体不再滑步 ===")
            page.evaluate("""(args) => {
                const s = window.__sceneManager.current;
                const e = {id: 90022, type: 'monster', name: 'slideProbe',
                           x: args.x, y: args.y, dir: 0, raceImg: 9, appr: 3, alive: true};
                s.entities.set(e.id, e);
                e._action = 'walk';
                e._fromX = args.x + 1; e._fromY = args.y;
                e._moveAt = Date.now(); e._stepDur = 720;
                s.onMessage('death', {type: 'death', id: e.id});
                // 死后到达的 move：必须被忽略
                s.onMessage('move', {type: 'move', id: e.id, x: args.x + 2, y: args.y});
            }""", {"x": 0, "y": 0})
            states = []
            for _ in range(5):
                states.append(page.evaluate("""() => {
                    const e = window.__sceneManager.current.entities.get(90022);
                    if (!e) return {exists: false};
                    const now = Date.now();
                    const t = e._moveAt != null && e._fromX != null
                        ? (now - e._moveAt) / (e._stepDur || 720) : -1;
                    const ox = (t >= 0 && t < 1) ? (e._fromX - e.x) * 48 * (1 - t) : 0;
                    return {exists: true, corpse: !!e._corpse, moveAt: e._moveAt != null,
                            action: e._action, x: e.x, ox};
                }"""))
                page.wait_for_timeout(80)
            check("尸体始终存在", all(s.get("exists") for s in states))
            check("插值字段已被清理（_moveAt 不再置位）",
                  all(not s.get("moveAt") for s in states))
            check("渲染偏移恒 0（连续 5 帧采样）",
                  all(s.get("ox") == 0 for s in states))
            check("死亡后收到的 move 未改坐标（x 保持原格）",
                  all(s.get("x") == 0 for s in states),
                  f"xs={[s.get('x') for s in states]}")
            check("死亡后动作不被 walk 覆盖",
                  all(s.get("action") in ("die", "death") for s in states),
                  f"actions={[s.get('action') for s in states]}")

            # ---------- [3] 僵尸出土未爬完的 move 缓存衔接 ----------
            print("\n=== [3] digUp 期间 move 只缓存、到期衔接最后一条 ===")
            dig = page.evaluate("""() => {
                const s = window.__sceneManager.current;
                const e = {id: 90033, type: 'monster', name: 'digupProbe',
                           x: 5, y: 5, dir: 0, raceImg: 48, appr: 3, alive: true};
                s.onMessage('digUp', {type: 'digUp', entity: e, x: 5, y: 5, dir: 0});
                const ent = s.entities.get(90033);
                return {action: ent._action,
                        untilMs: ent._actionUntil - Date.now()};
            }""")
            check("digUp 动作与到期时刻已登记", dig.get("action") == "digup"
                  and dig.get("untilMs", 0) > 1900, f"{dig}")
            for k in (1, 2, 3):
                page.evaluate(f"""() => {{
                    const s = window.__sceneManager.current;
                    s.onMessage('move', {{type: 'move', id: 90033,
                                         x: 5 + {k}, y: 5}});
                }}""")
                page.wait_for_timeout(50)
            mid = page.evaluate("""() => {
                const e = window.__sceneManager.current.entities.get(90033);
                return {x: e.x, action: e._action, moveAt: e._moveAt != null,
                        pending: e._pendingMove && e._pendingMove.x};
            }""")
            check("出土期间显示坐标不变（x 保持 5）", mid.get("x") == 5, f"{mid}")
            check("出土期间动画不被 move 覆盖（仍是 digup）",
                  mid.get("action") == "digup", f"{mid}")
            check("出土期间不启动插值", not mid.get("moveAt"), f"{mid}")
            check("单槽只存最新一条（pending=8）", mid.get("pending") == 8, f"{mid}")
            page.evaluate("() => { const e = window.__sceneManager.current.entities.get(90033); e._actionUntil = Date.now() - 1; }")
            page.wait_for_timeout(250)   # 等渲染循环消化到期动作
            after = page.evaluate("""() => {
                const e = window.__sceneManager.current.entities.get(90033);
                const s = window.__sceneManager.current;
                return {x: e.x, action: e._action, moveAt: e._moveAt != null,
                        pending: e._pendingMove, until: e._actionUntil,
                        nowDiff: e._actionUntil ? Date.now() - e._actionUntil : null,
                        mapLoaded: !!(s.mapActor && s.mapActor.map),
                        hasSelf: !!s.self, has90033: s.entities.has(90033),
                        frames: window.__renderFrames,
                        errs: (window.__renderErrors || []).slice(0, 2)};
            }""")
            check("到期后衔接最后一条 move（x=8）", after.get("x") == 8, f"{after}")
            check("到期后动作归位并启动插值",
                  after.get("action") in ("walk", "stand") and after.get("moveAt"),
                  f"{after}")
            check("缓存槽已清空", not after.get("pending"), f"{after}")

            # ---------- [4] 诱惑之光特效跟随目标 ----------
            print("\n=== [4] 诱惑之光 magicFire 带 targetId 时特效跟随目标 ===")
            page.evaluate("""() => {
                const s = window.__sceneManager.current;
                const self = s.self;
                const e = {id: 90044, type: 'monster', name: 'temptProbe',
                           x: self.x + 3, y: self.y, dir: 0, raceImg: 9,
                           appr: 3, alive: true};
                s.entities.set(e.id, e);
                s.onMessage('magicFire', {type: 'magicFire', casterId: self.id,
                                          magicId: 20, targetX: e.x, targetY: e.y,
                                          targetId: e.id});
            }""")
            fx0 = page.evaluate("""() => {
                const fx = window.__sceneManager.current.effects.find(
                    f => f.kind === 'hit' && f.magicId === 20);
                return fx ? {x: fx.x, targetId: fx.targetId} : null;
            }""")
            check("诱惑 fx 已创建且带 targetId",
                  fx0 is not None and fx0.get("targetId") == 90044, f"{fx0}")
            page.evaluate("""() => {
                const s = window.__sceneManager.current;
                const e = s.entities.get(90044);
                e._fromX = e.x; e._fromY = e.y;
                e.x = e.x + 3;                       // 模拟目标走出 3 格（带插值）
                e._moveAt = Date.now(); e._stepDur = 720;
                window.__temptDraws.length = 0;
            }""")
            page.wait_for_timeout(200)   # t≈0.28 < 1，插值仍在进行
            d = page.evaluate("""() => {
                const s = window.__sceneManager.current;
                const e = s.entities.get(90044);
                const last = window.__temptDraws[window.__temptDraws.length - 1] || null;
                return last ? {gx: last.gx, gy: last.gy, ox: last.oy != null ? last.oy : 0,
                               entX: e ? e.x : null, ox: last.ox} : null;
            }""")
            check("特效跟随：绘制坐标 == 目标当前 x（含行走插值）",
                  d is not None and d.get("gx") == d.get("entX") and d.get("ox") != 0,
                  f"draw={d}")

            # 目标死亡（尸体）：强制零偏移
            page.evaluate("""() => {
                const s = window.__sceneManager.current;
                const e = s.entities.get(90044);
                e._moveAt = Date.now(); e._fromX = e.x - 1; e._fromY = e.y;
                s.onMessage('death', {type: 'death', id: 90044});
                window.__temptDraws.length = 0;
            }""")
            page.wait_for_timeout(200)
            d2 = page.evaluate(
                "(window.__temptDraws[window.__temptDraws.length - 1] || {}).ox")
            check("目标变尸体后偏移强制 0", d2 == 0, f"ox={d2}")

            # 无 targetId：回退固定点；雷电（其他定点技能）即使带 targetId 也不跟随
            page.evaluate("""() => {
                const s = window.__sceneManager.current;
                const self = s.self;
                const e = {id: 90055, type: 'monster', name: 'noFollowProbe',
                           x: self.x + 1, y: self.y, dir: 0, raceImg: 9,
                           appr: 3, alive: true};
                s.entities.set(e.id, e);
                s.onMessage('magicFire', {type: 'magicFire', casterId: self.id,
                                          magicId: 20, targetX: e.x, targetY: e.y});
                s.onMessage('magicFire', {type: 'magicFire', casterId: self.id,
                                          magicId: 11, targetX: e.x, targetY: e.y,
                                          targetId: e.id});
            }""")
            page.wait_for_timeout(120)
            nf = page.evaluate("""() => {
                const s = window.__sceneManager.current;
                const t = s.effects.find(f => f.kind === 'hit' && f.magicId === 20
                                             && f.targetId == null);
                const th = s.effects.find(f => f.kind === 'hit' && f.magicId === 11);
                const before = {temptX: t && t.x, thunderX: th && th.x};
                const e = s.entities.get(90055);
                e.x += 4;   // 目标移动，雷电 fx 不应跟随
                return before;
            }""")
            page.wait_for_timeout(120)
            af = page.evaluate("""() => {
                const s = window.__sceneManager.current;
                const t = s.effects.find(f => f.kind === 'hit' && f.magicId === 20
                                             && f.targetId == null);
                const th = s.effects.find(f => f.kind === 'hit' && f.magicId === 11);
                return {temptX: t && t.x, thunderX: th && th.x};
            }""")
            check("无 targetId 的诱惑 fx 不跟随（固定点保留）",
                  af.get("temptX") == nf.get("temptX"), f"{nf} -> {af}")
            check("雷电 fx 即使带 targetId 也不跟随（渲染按 magicId===20 闸门）",
                  af.get("thunderX") == nf.get("thunderX"), f"{nf} -> {af}")

            check("全程无页面 JS 异常", not errors, "; ".join(errors[:2]))
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        for p in DB.parent.glob(DB.name + "*"):
            try:
                p.unlink()
            except OSError:
                pass

    passed = sum(1 for _, ok, _ in results if ok)
    failed = len(results) - passed
    print(f"\n结论: {passed} PASS / {failed} FAIL")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
