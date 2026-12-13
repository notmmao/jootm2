#!/usr/bin/env python3
"""浏览器端 E2E：怪物对玩家的伤害飘字显示红色（需求 #19，用户 2026-12-13）。

判定规则（PlayScene._attackHit + stats.poisonDamage 两处）：
  攻击者实体 type==='monster' 且 目标===self  → color '#ff5050'（与 MISS 同红色体系）
  自己中毒掉血（stats.poisonDamage，服务端只发本人）→ '#ff5050'
  其余不动：我打怪（物理白 / 魔法蓝由 magicId 兜底）、PK（别人打我）、MISS、回血绿。

两层验证：
  1) 进程内确定性断言：直接调 sc.onMessage('attack'/'stats') 造 10 种组合，
     经 _spawnDamageNumber 包装记录 color 实参（走真实 _attackHit 延迟链路）。
  2) 真实服务端战斗：GM @刷怪 森林雪人/多钩猫 贴身 + 我主动砍怪，采 ~30s 飘字，
     断言真实「怪→我」全红、「我→怪」全默认。

    D:/Python39/python.exe scripts/test_damage_color_ui.py
"""
from __future__ import annotations

import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
PY310 = r"D:/Python310/python.exe"
PORT = 8095
DB = ROOT / "data" / "tmp" / "_t19.db"
SLOG = ROOT / "data" / "tmp" / "_t19_server.log"
SHOT_DIR = ROOT / "data" / "shots" / "damage-color"
RED = "#ff5050"

P = F = 0


def check(name, cond, detail=""):
    global P, F
    ok = bool(cond)
    P, F = P + ok, F + (not ok)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  · {detail}" if detail else ""))


def port_free(port):
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def wait_ready(base, proc, limit=40):
    end = time.time() + limit
    while time.time() < end:
        if proc.poll() is not None:
            raise RuntimeError("服务端提前退出，见 " + str(SLOG))
        try:
            urllib.request.urlopen(base + "/api/status", timeout=2).read()
            return
        except Exception:
            time.sleep(0.2)
    raise RuntimeError("服务端启动超时，见 " + str(SLOG))


# 在页面装三层记录器：_spawnDamageNumber 记 color，_attackHit / onMessage 补归属上下文。
INSTALL_HOOK = r"""() => {
    const sc = window.__sceneManager.current;
    window.__dmgCalls = [];
    window.__synth = false;

    const origSpawn = sc._spawnDamageNumber.bind(sc);
    sc._spawnDamageNumber = (x, y, damage, magicId, color) => {
        window.__dmgCalls.push({
            damage: String(damage), magicId: magicId ?? null,
            color: color === undefined ? null : color,   // null = 调用方没传色（走默认）
            at: Date.now(), synth: window.__synth,
        });
        return origSpawn(x, y, damage, magicId, color);
    };

    const origHit = sc._attackHit.bind(sc);
    sc._attackHit = (msg) => {
        const start = window.__dmgCalls.length;
        const a = sc.entities.get(msg.attackerId);
        const ctx = {
            via: 'attackHit',
            attackerType: a ? a.type : null,      // null = 攻击者实体已不在 map（兜底路径）
            targetIsSelf: !!sc.self && msg.targetId === sc.self.id,
        };
        const r = origHit(msg);
        for (let i = start; i < window.__dmgCalls.length; i++) Object.assign(window.__dmgCalls[i], ctx);
        return r;
    };

    const origOnMsg = sc.onMessage.bind(sc);
    sc.onMessage = (type, msg) => {
        const start = window.__dmgCalls.length;
        const tag = (type === 'stats' && msg.poisonDamage > 0) ? 'poison'
                  : (type === 'stats' && msg.healed > 0) ? 'healed' : null;
        const r = origOnMsg(type, msg);
        if (tag) {
            const ctx = {
                via: tag,
                attackerType: null,
                targetIsSelf: !!sc.self && msg.id === sc.self.id,
            };
            for (let i = start; i < window.__dmgCalls.length; i++) Object.assign(window.__dmgCalls[i], ctx);
        }
        return r;
    };
    window.__dmgReady = true;
}"""


def main() -> int:
    assert port_free(PORT), f"端口 {PORT} 已被占用"
    for p in DB.parent.glob(DB.name + "*"):
        p.unlink()
    SLOG.parent.mkdir(parents=True, exist_ok=True)
    base = f"http://127.0.0.1:{PORT}"
    proc = subprocess.Popen(
        [PY310, "-m", "pyserver", "--host", "127.0.0.1", "--port", str(PORT),
         "--db", str(DB), "--no-resource-index", "--no-bots"],
        cwd=str(ROOT), stdout=open(SLOG, "wb"), stderr=subprocess.STDOUT)
    try:
        wait_ready(base, proc)
        sys.path.insert(0, str(ROOT / "scripts"))
        from smoke_ws import WS
        tag = str(int(time.time()))[-5:]
        char = "Dmg" + tag
        # config.GM_ACCOUNTS 含 "player" → 该账号 is_gm，可用 @刷怪/@满
        pre = WS("127.0.0.1", PORT, "/ws", timeout=0.5)
        for payload in (
            {"type": "register", "username": "player", "password": "smoke123"},
            {"type": "login", "username": "player", "password": "smoke123"},
            {"type": "listCharacters"},
            {"type": "createCharacter", "name": char, "sex": 0, "hair": 1, "job": 0},
        ):
            pre.send(payload)
            pre.drain(16)
        pre.close()

        errors: list[str] = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_function("window.__conn && window.__conn.connected === true", timeout=30000)
            page.evaluate("() => window.__conn.send('login', {username:'player', password:'smoke123'})")
            page.wait_for_function("window.__sceneManager.current && window.__sceneManager.current.constructor.name === 'SelectCharScene'", timeout=25000)
            page.evaluate("() => window.__conn.send('listCharacters')")
            page.wait_for_timeout(300)
            page.evaluate("(c) => window.__conn.send('enterGame', {name:c})", char)
            page.wait_for_function("window.__sceneManager.current && window.__sceneManager.current.constructor.name === 'NoticeScene'", timeout=15000)
            page.evaluate("(c) => window.__conn.send('noticeOk', {name:c})", char)
            page.wait_for_function("window.__sceneManager.current && window.__sceneManager.current.self && Array.isArray(window.__sceneManager.current.self.items)", timeout=15000)
            check("进游戏（PlayScene 就绪）", page.evaluate(
                "() => window.__sceneManager.current.constructor.name === 'PlayScene'"))
            page.evaluate(INSTALL_HOOK)
            check("hook 安装成功", page.evaluate("() => !!window.__dmgReady"))
            # 无头环境 boot-layer 载入遮罩默认半透明深色盖住 canvas，导致实战截图全黑
            # （与 test_gm_map_teleport_ui.py 同款处理）。
            page.add_style_tag(content="#boot-layer{display:none !important}")

            # GM 提级：1 级裸装命中太低，30s 采不到「我→怪」伤害样本（改前基线实测 0 条）
            page.evaluate("() => window.__conn.send('say', {text:'@等级 30'})")
            page.wait_for_timeout(400)
            # 刷贴身怪：森林雪人 race83（DC7-10 能破低防）+ 多钩猫 race81
            page.evaluate("() => window.__conn.send('say', {text:'@刷怪 森林雪人 2'})")
            page.wait_for_timeout(500)
            page.evaluate("() => window.__conn.send('say', {text:'@刷怪 多钩猫 2'})")
            page.wait_for_function(
                "() => [...window.__sceneManager.current.entities.values()]"
                ".filter(e => e.type === 'monster' && e.masterId === undefined && !e.corpse).length >= 2",
                timeout=15000)
            mon_id = page.evaluate(
                "() => { const m = [...window.__sceneManager.current.entities.values()]"
                ".find(e => e.type === 'monster' && e.masterId === undefined && !e.corpse);"
                "return m ? m.id : null; }")
            self_id = page.evaluate("() => window.__sceneManager.current.self.id")
            check("刷怪进视野（拿到 monsterId）", mon_id is not None, f"monId={mon_id} selfId={self_id}")

            # ---- 1) 进程内确定性断言（synth=true）----
            def synth(pred_js, label, want):
                got = page.evaluate(
                    """([pjs]) => { const f = new Function('c', 'return (' + pjs + ')');
                        const hit = window.__dmgCalls.filter(c => c.synth && f(c));
                        return hit.length ? hit[hit.length - 1].color : '<无记录>'; }""",
                    [pred_js])
                check(label, got == want, f"color={got} 期望={want}")

            page.evaluate("() => { window.__synth = true; }")

            def attack(attacker, target, damage=None, magic_id=None, miss=False):
                page.evaluate(
                    """([a, t, d, m, miss]) => {
                        const msg = {attackerId: a, targetId: t, dir: 2, x: 0, y: 0};
                        if (miss) msg.miss = true; else msg.damage = d;
                        if (m) msg.magicId = m;
                        window.__sceneManager.current.onMessage('attack', msg);
                    }""", [attacker, target, damage, magic_id, miss])

            attack(mon_id, self_id, 12)                  # 怪→我 物理
            attack(mon_id, self_id, 15, 3)               # 怪→我 魔法
            attack(self_id, self_id, 9)                  # 玩家→我（PK）
            attack(self_id, mon_id, 7)                   # 我→怪 物理
            attack(self_id, mon_id, 15, 3)               # 我→怪 魔法
            attack(999999, self_id, 8)                   # 攻击者实体已消失（兜底）
            attack(self_id, mon_id, None, None, True)    # 我打怪 MISS
            page.evaluate("""([sid, mid]) => {
                window.__sceneManager.current.onMessage('stats', {id: sid, poisonDamage: 7});
                window.__sceneManager.current.onMessage('stats', {id: mid, poisonDamage: 4});
                window.__sceneManager.current.onMessage('stats', {id: sid, healed: 20});
            }""", [self_id, mon_id])
            page.wait_for_timeout(900)   # HIT_FRAME_MS=170 延迟 + 余量

            M2S = "c.via=='attackHit' && c.attackerType=='monster' && c.targetIsSelf"
            synth(f"{M2S} && c.damage=='12'", "[改点] 怪→我 物理伤害 = 红", RED)
            synth(f"{M2S} && c.damage=='15' && c.magicId==3", "[改点] 怪→我 魔法伤害 = 红（覆盖魔法蓝）", RED)
            synth("c.via=='attackHit' && c.attackerType=='player' && c.targetIsSelf && c.damage=='9'",
                  "[不变] 玩家→我 PK 伤害 = 默认（不传色）", None)
            synth("c.via=='attackHit' && c.attackerType=='player' && !c.targetIsSelf && c.damage=='7'",
                  "[不变] 我→怪 物理伤害 = 默认（白）", None)
            synth("c.via=='attackHit' && c.attackerType=='player' && !c.targetIsSelf && c.damage=='15'",
                  "[不变] 我→怪 魔法伤害 = 默认（蓝由 magicId 兜底）", None)
            synth("c.via=='attackHit' && c.attackerType===null && c.targetIsSelf && c.damage=='8'",
                  "[兜底] 攻击者实体查不到 → 不改色", None)
            synth("c.synth && c.damage=='MISS'", "[不变] MISS 仍红", RED)
            synth("c.via=='poison' && c.targetIsSelf", "[改点] 我中毒掉血 = 红", RED)
            synth("c.via=='poison' && !c.targetIsSelf", "[不变] 怪中毒飘字仍紫", "#b45ce0")
            synth("c.via=='healed'", "[不变] 回血仍绿", "#4be04b")
            page.evaluate("() => { window.__synth = false; window.__dmgCalls.length = 0; }")

            # ---- 2) 真实服务端战斗 ----
            t0 = int(time.time() * 1000)
            last_regen = last_atk = last_shot = 0.0
            shots = 0
            end = time.time() + 30
            while time.time() < end:
                now = time.time()
                if now - last_regen > 8:      # @满 保命，避免角色被打死中断采样
                    page.evaluate("() => window.__conn.send('say', {text:'@满'})")
                    last_regen = now
                alive_m = page.evaluate(
                    "() => [...window.__sceneManager.current.entities.values()]"
                    ".filter(e => e.type === 'monster' && e.masterId === undefined"
                    " && !e.corpse && (e.hp === undefined || e.hp > 0)).length")
                if alive_m < 2:               # 怪被打死就补刷，保证双向样本
                    page.evaluate("() => window.__conn.send('say', {text:'@刷怪 森林雪人 2'})")
                    page.wait_for_timeout(600)
                if now - last_atk > 0.7:      # 我主动砍最近怪 → 制造「我→怪」伤害
                    last_atk = now
                    page.evaluate("""() => {
                        const sc = window.__sceneManager.current, s = sc.self;
                        if (!s) return;
                        let best = null, bd = 9;
                        for (const e of sc.entities.values()) {
                            if (e.type !== 'monster' || e.masterId !== undefined
                                || e.corpse || (e.hp !== undefined && e.hp <= 0)) continue;
                            const d = Math.max(Math.abs(e.x - s.x), Math.abs(e.y - s.y));
                            if (d <= 1 && d < bd) { bd = d; best = e; }
                        }
                        if (best) sc.conn.send('attack', {targetId: best.id});
                    }""")
                # 出现真实「怪→我」伤害后截图 2 张（间隔 ~2.5s，等下一刀）
                if shots < 2 and now - last_shot > 1.0:
                    live = page.evaluate(
                        """([t0]) => {
                            const sc = window.__sceneManager.current;
                            // 渲染层当前在屏的飘字（800ms 淡出窗口内）
                            const vis = sc.damageNumbers.map(d => ({t: d.text, c: d.color}));
                            const hasRedSelf = vis.some(d => d.c === '#ff5050' && d.t !== 'MISS')
                                && window.__dmgCalls.some(c => !c.synth && c.at >= t0
                                    && c.via === 'attackHit' && c.attackerType === 'monster'
                                    && c.targetIsSelf && c.damage !== 'MISS');
                            return {hasRedSelf, vis};
                        }""", [t0])
                    if live.get("hasRedSelf"):
                        last_shot = now
                        shots += 1
                        SHOT_DIR.mkdir(parents=True, exist_ok=True)
                        fp = SHOT_DIR / f"{shots:02d}_monster_vs_self.png"
                        page.screenshot(path=str(fp))
                        print(f"  [shot] {fp} · 在屏飘字={live['vis']}")
                time.sleep(0.25)

            calls = page.evaluate(
                """([t0]) => window.__dmgCalls.filter(c => !c.synth && c.at >= t0)
                    .map(c => ({d: c.damage, color: c.color, via: c.via || null,
                                atk: c.attackerType === undefined ? null : c.attackerType,
                                self: !!c.targetIsSelf}))""", [t0])
            print(f"  [real] 30s 实战飘字 {len(calls)} 条（前 30）:")
            for c in calls[:30]:
                print("     ", c)
            m2s = [c for c in calls if c.get("via") == "attackHit"
                   and c.get("atk") == "monster" and c.get("self") and c["d"] != "MISS"]
            s2m = [c for c in calls if c.get("via") == "attackHit"
                   and c.get("atk") == "player" and not c.get("self") and c["d"] != "MISS"]
            check("[真实] 服务端怪→我 有伤害飘字", len(m2s) > 0, f"{len(m2s)} 条")
            check("[真实] 怪→我 全部红色",
                  bool(m2s) and all(c["color"] == RED for c in m2s),
                  f"{sum(1 for c in m2s if c['color'] == RED)}/{len(m2s)}")
            check("[真实] 我→怪 有伤害飘字", len(s2m) > 0, f"{len(s2m)} 条")
            check("[真实] 我→怪 全部未传色（保持原白/蓝）",
                  bool(s2m) and all(c["color"] is None for c in s2m),
                  f"{sum(1 for c in s2m if c['color'] is None)}/{len(s2m)}")
            SHOT_DIR.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(SHOT_DIR / "03_final.png"))
            print(f"  [shot] {SHOT_DIR / '03_final.png'}")
            check("无页面 JS 异常", not errors, "; ".join(errors[:3]))
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=6)
        except subprocess.TimeoutExpired:
            proc.kill()
        for p in DB.parent.glob(DB.name + "*"):
            p.unlink(missing_ok=True)

    print(f"\n结论: {P} PASS / {F} FAIL")
    return 0 if F == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
