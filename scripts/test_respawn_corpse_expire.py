#!/usr/bin/env python3
"""§298 P0 回归：尸体 3 分钟 MakeGhost 不丢 MonGen 补刷（D601 6min / D001 8min）。

根因：死亡怪与尸体是同一个 actor；旧 ``_expire_corpses`` 在尸体到期时清掉
``pending_respawn/respawn_at``，而它又先于 ``_respawn_dead`` 执行 → 补刷时刻
永远等不到，怪死后永不再生。修法：尸体只做 MakeGhost，把欠补刷的怪转入
``_ghost_respawns``，由 ``_respawn_dead`` 到点兑现。

    python scripts/test_respawn_corpse_expire.py

退出码：0 全通过 / 1 有失败。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from pyserver.world import Monster, now_ms  # noqa: E402
from pyserver.world_extra import CORPSE_MS  # noqa: E402
import test_tick_systems as tts  # noqa: E402

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASS if cond else FAIL).append(name)
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"  {detail}" if detail else ""))


def make_monster(w, p, *, interval: int, race: int | None = None,
                 master_id: int = -1, dx: int = 3):
    """在玩家旁造一只真实模板怪，可选指定 race / 主人。"""
    tpl = next((t for t in w.monster_templates.values()
                if int(t.race) not in (51, 52, 53)
                and (race is None or int(t.race) == race)), None)
    if tpl is None:
        return None, None
    m = Monster(id=w.new_id(), name=tpl.name, x=p.x + dx, y=p.y, dir=4,
                hp=tpl.hp, max_hp=tpl.hp, level=tpl.level, race=tpl.race,
                template=tpl, spawn_x=p.x + dx, spawn_y=p.y, spawn_map=p.map,
                respawn_interval_ms=interval, master_id=master_id)
    w.add_actor(m, p.map)
    return m, tpl


def alive_at(w, m) -> list[Monster]:
    """同一出生点、同图的活怪（新补刷体应恰好一只）。"""
    return [a for a in w.actors.values()
            if isinstance(a, Monster) and a.alive
            and a.spawn_x == m.spawn_x and a.spawn_y == m.spawn_y
            and a.map is m.spawn_map]


def main() -> int:
    print("=" * 64)
    print("§298 P0 回归：尸体过期不丢 MonGen 补刷")
    print("=" * 64)
    w, p, _sess = tts.build()
    sent: list[dict] = []
    orig = w.broadcast_around
    w.broadcast_around = lambda mp, o, x, y, r=12: sent.append(o)
    try:
        # --- 1) kill@0：D601 ZenTime 6min = 360000ms ---
        print("\n[1] kill@0 → pending=True、respawn_at=+360s")
        m, tpl = make_monster(w, p, interval=360_000)
        if m is None:
            check("有可用非动物怪模板", False)
            return 1
        t0 = now_ms()
        w.kill_monster(m, t0)
        check("死亡后 pending_respawn=True", m.pending_respawn is True)
        check("respawn_at = kill + 360000ms", m.respawn_at - t0 == 360_000,
              f"delta={m.respawn_at - t0}ms")
        check("corpse_until = kill + CORPSE_MS(180000)",
              m.corpse_until - t0 == CORPSE_MS, f"delta={m.corpse_until - t0}ms")
        check("尸体此时仍在 actors 里", m.id in w.actors)

        # --- 2) @3min：MakeGhost，但容器保留补刷任务 ---
        print("\n[2] @3min 尸体从 map/actors/视野移除，容器保留 pending")
        respawn_at = m.respawn_at
        sent.clear()
        w._expire_corpses(t0 + CORPSE_MS + 1)
        check("尸体已从 actors 移除", m.id not in w.actors)
        check("尸体已从 map.actors 移除", m.id not in p.map.actors)
        check("广播 entityRemove（客户端视野移除）",
              any(o.get("type") == "entityRemove" and o.get("id") == m.id
                  for o in sent))
        check("corpse_until 归零", m.corpse_until == 0)
        check("转入 _ghost_respawns 容器", w._ghost_respawns.get(m.id) is m)
        check("容器内 pending_respawn 仍为 True", m.pending_respawn is True)
        check("respawn_at 未被改写", m.respawn_at == respawn_at,
              f"{m.respawn_at} vs {respawn_at}")

        # --- 3) @6min 前一拍不应补刷 ---
        print("\n[3] @6min 前不补刷，到点补刷一次且只一次")
        before = len(alive_at(w, m))
        w._respawn_dead(t0 + 360_000 - 1)
        check("respawn_at 前无新怪", len(alive_at(w, m)) == before)
        check("respawn_at 前容器仍在", m.id in w._ghost_respawns)

        # --- 4) @6min：补刷新怪，容器清空，数量守恒 ---
        sent.clear()
        w._respawn_dead(t0 + 360_000 + 1)
        fresh = alive_at(w, m)
        check("到点新建 1 只同类活怪（数量守恒）", len(fresh) == 1,
              f"alive={len(fresh)}")
        check("新怪是新 id（不复用尸体 id）", bool(fresh) and fresh[0].id != m.id)
        check("新怪同类同模板", bool(fresh) and fresh[0].template is tpl)
        check("新怪继承 respawn_interval_ms=360000",
              bool(fresh) and fresh[0].respawn_interval_ms == 360_000)
        check("容器条目已清理", m.id not in w._ghost_respawns)
        check("旧尸体 pending_respawn 已复位", m.pending_respawn is False)
        check("补刷广播 entityAdd",
              any(o.get("type") == "entityAdd" for o in sent))

        w._respawn_dead(t0 + 360_000 + 2)
        check("同刻再 tick 不重复刷怪", len(alive_at(w, m)) == 1,
              f"alive={len(alive_at(w, m))}")

        # --- 5) 短重生（15s < 3min）走原路径，不进容器 ---
        print("\n[4] 短重生（15s）与带主人怪的既有语义")
        s, _ = make_monster(w, p, interval=15_000, dx=5)
        if s is not None:
            ts = now_ms()
            w.kill_monster(s, ts)
            w._respawn_dead(ts + 15_001)
            check("15s 短重生照常新建活怪",
                  any(a.id != s.id for a in alive_at(w, s)))
            check("短重生尸体仍在 actors（等 3min MakeGhost）", s.id in w.actors)
            sent.clear()
            w._expire_corpses(ts + CORPSE_MS + 1)
            check("短重生尸体到期移除且不进容器",
                  s.id not in w.actors and s.id not in w._ghost_respawns)

        pet, _ = make_monster(w, p, interval=360_000, master_id=p.id, dx=7)
        if pet is not None:
            tp = now_ms()
            w.kill_monster(pet, tp)
            w._expire_corpses(tp + CORPSE_MS + 1)
            check("带主人怪不进待重生容器（不被野怪化重生）",
                  pet.id not in w._ghost_respawns)
            w._respawn_dead(tp + 360_000 + 1)
            check("带主人怪到点不补刷野怪", not alive_at(w, pet))

        # --- 6) race96：尸体 MakeGhost 后不再原地复活，但 MonGen 补刷照常 ---
        print("\n[5] race96 复活僵尸：ghost 后不复活，补刷照常")
        z, _ = make_monster(w, p, interval=360_000, race=96, dx=9)
        if z is None:
            print("  SKIP  无 race96 模板，跳过（不记 FAIL）")
        else:
            tz = now_ms()
            w.kill_monster(z, tz)
            w._expire_corpses(tz + CORPSE_MS + 1)
            check("race96 尸体 ghost 后 corpse_until=0", z.corpse_until == 0)
            check("race96 进容器等待 MonGen 补刷", z.id in w._ghost_respawns)
            w._tick_zilkin_revive(tz + CORPSE_MS + 2)
            check("race96 ghost 后不再原地复活", z.alive is False)
            w._respawn_dead(tz + 360_000 + 1)
            check("race96 MonGen 补刷照常（数量守恒）",
                  len(alive_at(w, z)) == 1 and z.id not in w._ghost_respawns,
                  f"alive={len(alive_at(w, z))}")

        # --- 7) 清图路径同步清容器，不留 leaks ---
        print("\n[6] clear_map_monsters 同步清待重生容器")
        c, _ = make_monster(w, p, interval=360_000, dx=11)
        if c is not None:
            tc = now_ms()
            w.kill_monster(c, tc)
            w._expire_corpses(tc + CORPSE_MS + 1)
            check("清图前容器有条目", c.id in w._ghost_respawns)
            w.clear_map_monsters(p.map.name)
            check("清图后容器条目同步清掉", c.id not in w._ghost_respawns)
            w._respawn_dead(tc + 360_000 + 1)
            check("清图后到点不凭空补怪", not alive_at(w, c))
    finally:
        w.broadcast_around = orig

    print("\n" + "=" * 64)
    print(f"结果: {len(PASS)} PASS / {len(FAIL)} FAIL")
    if FAIL:
        for name in FAIL:
            print(f"  FAILED: {name}")
    print("=" * 64)
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
