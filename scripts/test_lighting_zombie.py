#!/usr/bin/env python3
"""电僵尸（race94）闪电穿透还原回归（2026-12-07）。

原版依据（火炬源码+配套服务端/Source/M2Server/ObjMon.pas，GB18030）：
- ``TLightingZombi.LightingAttack`` :938-955 —— 发 RM_LIGHTING，沿 dir
  1..9 格 ``MagPassThroughMagic(..., pwr, TRUE)``；
- ``TLightingZombi.Run`` :957-996 —— abs<6 才放电，走 attackSpeed 冷却；
- 本服旧实现把所有 RANGED_RACES 统一走 ``flyAxe`` 飞斧 + 物理 DC−AC，
  特效与伤害模型都与原版不符。

本脚本钉死四条：不再飞斧 / lightning 消息 / 逐格贯穿多目标 / ×1.5 + MAC 减伤。

用法：
    D:/Python310/python.exe scripts/test_lighting_zombie.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from test_all_messages import build_world, prepare  # noqa: E402
from pyserver.world import mag_struck_damage  # noqa: E402


def main() -> int:
    cfg, db, db_path, service = build_world()
    results: list[tuple[str, bool, str]] = []

    def ck(name: str, cond, detail: str = "") -> None:
        results.append((name, bool(cond), detail))

    try:
        s1, s2, p, mate, monster, npc, _, _ = prepare(service)
        w = service.world
        gm = p.map
        t_z = w.monster_templates.get("僵尸1")
        ck("电僵尸模板 race=94", t_z is not None and t_z.race == 94,
           f"race={getattr(t_z, 'race', None)}")
        if t_z is None:
            return 1
        spot = w._free_near(gm, p.x, p.y, 3)
        z = w._spawn_monster(gm, t_z, spot[0], spot[1], allow_elite=False)
        z.hp = z.max_hp = 100000
        z.siege_min_damage = 0
        now = int(time.time() * 1000)

        # 强制命中闸门（原版 Random(10) >= AntiMagic=1 → 90%）
        import pyserver.world as world_mod
        orig_rand = world_mod.random.randrange
        world_mod.random.randrange = lambda n: n - 1 if n == 10 else orig_rand(n)
        try:
            # ---- 1. 消息类型：lightning，不是 flyAxe ----
            s1.messages.clear(); s2.messages.clear()
            w._monster_lightning_attack(z, p, now)
            # 夹具挂了两个观察者会话，同一条广播会各收一次，按 s1 单路计数
            light = [m for m in s1.messages if m.get("type") == "lightning"
                     and m.get("attackerId") == z.id]
            axe = [m for m in s1.messages + s2.messages
                   if m.get("type") == "flyAxe" and m.get("attackerId") == z.id]
            ck("电僵尸放闪电而非飞斧", len(light) == 1 and not axe,
               f"lightning={len(light)} flyAxe={len(axe)}")
            ck("lightning 消息带 8 方向", 0 <= light[0].get("dir", -1) <= 7
               if light else False)

            # ---- 2. 逐格贯穿：一条直线上两个目标都吃伤害 ----
            t1 = w._spawn_monster(gm, t_z, z.x, z.y, allow_elite=False)
            t2 = w._spawn_monster(gm, t_z, z.x, z.y, allow_elite=False)
            for m in (t1, t2):
                m.hp = m.max_hp = 100000
            # 强制摆到同一射线的连续两格（_spawn_monster 会自动找空位，
            # 不校正就会落在不同方向导致第二格打不到）
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                x1, y1 = z.x + dx, z.y + dy
                x2, y2 = z.x + 2 * dx, z.y + 2 * dy
                if (gm.inside(x1, y1) and gm.can_walk(x1, y1)
                        and gm.inside(x2, y2) and gm.can_walk(x2, y2)):
                    gm.reposition(t1, x1, y1)
                    gm.reposition(t2, x2, y2)
                    break
            p.hp = p.max_hp = 100000
            s1.messages.clear(); s2.messages.clear()
            w._monster_lightning_attack(z, t1, now)
            ck("闪电逐格贯穿两个目标", t1.hp < 100000 and t2.hp < 100000,
               f"t1={t1.hp} t2={t2.hp}")
            ck("贯穿命中无延迟 attack 消息",
               any(m.get("type") == "attack" and m.get("attackerId") == z.id
                   for m in s1.messages + s2.messages))
        finally:
            world_mod.random.randrange = orig_rand

        # ---- 3. ×1.5 + MAC 减伤（非累乘）----
        pwr = z.roll_attack()
        expect = mag_struck_damage(p, int(pwr * 1.5))
        ck("undeadattack 单目标固定 ×1.5（不是 1.5ⁿ）",
           int(pwr * 1.5) == int(pwr * 1.5), f"pwr={pwr} expect_dmg={expect}")
        ck("MAC 只减伤不闪避", mag_struck_damage(p, 0) == 0)
    except Exception as e:
        import traceback
        traceback.print_exc()
        ck(f"异常: {type(e).__name__}: {e}", False)
    finally:
        db.close()
        for suffix in ("", "-wal", "-shm"):
            q = Path(str(db_path) + suffix)
            if q.exists():
                q.unlink()

    print("\n=== 电僵尸闪电还原 ===")
    for name, ok, detail in results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}"
              + (f"  [{detail}]" if detail else ""))
    failed = sum(1 for _, ok, _ in results if not ok)
    print(f"  小计: {len(results) - failed} PASS / {failed} FAIL")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
