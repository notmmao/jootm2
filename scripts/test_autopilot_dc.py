#!/usr/bin/env python3
"""托管动态 DC 线回归（2026-11-29，务必用 3.10 跑）。

覆盖 docs/AUTOPILOT_DYNAMIC_DC_PLAN.md：
    三职业 × 等级的选怪表、药水加成、safe/efficient 档、配置覆盖、
    离线代理保留拾取视野减半、_nearest_monster 与 _choose_target 同口径。

用法：
    D:/Python310/python.exe scripts/test_autopilot_dc.py
"""
from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_autopilot import (FakeSession, clear_monsters, login, make_service,  # noqa: E402
                            spawn)
from pyserver.autopilot import (AutoPilot, PRESETS, dynamic_dc_cap,  # noqa: E402
                                route_for)
from pyserver.afk import OfflinePilot  # noqa: E402
from pyserver.world import now_ms  # noqa: E402


def main() -> int:
    results: list[tuple[str, bool, str]] = []

    def check(name, cond, detail=""):
        ok = bool(cond)
        results.append((name, ok, detail))
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))

    cfg, db, db_path, srv = make_service()
    w = srv.world
    try:
        p = login(srv, FakeSession(), "DcCapTest")
        potion_index = next(
            (i for i, t in w.item_templates.items() if t.stdMode == 0 and t.acMin > 0),
            None)
        check("测试服存在回血药模板", potion_index is not None,
              f"index={potion_index}")

        def setup(level: int, job: int, potion: bool = False):
            clear_monsters(srv, p)
            p.level, p.job = level, job
            p.recompute(w)
            p.hp = p.max_hp
            p.bag = [{"index": potion_index}] if potion and potion_index else []
            pilot = AutoPilot(srv.autopilot, p.id, preset="balanced")
            return pilot, pilot.adjust_cfg(PRESETS["balanced"])

        def pick(name: str, pilot, cfgx: dict, level: int):
            clear_monsters(srv, p)
            m = spawn(srv, p, 4, 0, hp=200, name=name)
            tgt = pilot._choose_target(w, p, cfgx, route_for(level), now_ms())
            return m, tgt

        print("\n=== 1. 三职业动态阈值与野猪选怪 ===")
        # 战士 Lv20 HP224 / 装备 AC12：cap≈25.4，黑野猪 DC20 解禁（旧硬线 18 挡住）
        warrior, cw = setup(20, 0)
        check("Lv20 战士 cap 解禁黑野猪", cw["dc_cap"] >= 20,
              f"cap={cw['dc_cap']:.1f} hp={p.max_hp}")
        boar, tgt = pick("黑野猪", warrior, cw, 20)
        check("Lv20 战士选中黑野猪", tgt is not None and tgt.id == boar.id)

        # 法师 Lv20 HP77：无药 cap≈18.4，黑猪挡住、红猪 DC18 仍可打（不回归）
        mage, cm = setup(20, 1)
        check("Lv20 法师 cap 低于黑野猪", cm["dc_cap"] < 20,
              f"cap={cm['dc_cap']:.1f} hp={p.max_hp}")
        _, blocked = pick("黑野猪", mage, cm, 20)
        check("Lv20 法师不选黑野猪", blocked is None)
        _, red = pick("红野猪", mage, cm, 20)
        check("Lv20 法师仍打红野猪", red is not None)

        # 带药 +2 才敢越级：cap≈20.4，黑野猪解禁
        mage_pot, cmp_ = setup(20, 1, potion=True)
        check("带药提升法师 DC 容忍线", cmp_["dc_cap"] > cm["dc_cap"],
              f"no={cm['dc_cap']:.1f} potion={cmp_['dc_cap']:.1f}")
        _, pot_tgt = pick("黑野猪", mage_pot, cmp_, 20)
        check("带药法师可选黑野猪", pot_tgt is not None)

        # 道士 Lv30 HP239：cap≈22.8，黑猪可打
        tao, ct = setup(30, 2)
        check("Lv30 道士 cap 高于黑野猪", ct["dc_cap"] >= 20,
              f"cap={ct['dc_cap']:.1f}")
        _, tao_tgt = pick("黑野猪", tao, ct, 30)
        check("Lv30 道士选中黑野猪", tao_tgt is not None)

        print("\n=== 2. 高 DC 怪 / BOSS 保护 ===")
        # Lv30 战士带药 cap≈31.6（封顶 32）：白野猪 DC30 可打，BOSS 按名单排除
        war30, cw30 = setup(30, 0, potion=True)
        check("Lv30 战士 cap 覆盖白野猪但封顶", 30 <= cw30["dc_cap"] <= 32,
              f"cap={cw30['dc_cap']:.1f}")
        _, white = pick("白野猪", war30, cw30, 30)
        check("Lv30 战士能打白野猪", white is not None)
        _, boss = pick("沃玛教主", war30, cw30, 30)
        check("BOSS 仍被名单排除", boss is None)

        print("\n=== 3. 档位与配置覆盖 ===")
        setup(20, 1)                 # 统一回 Lv20 法师，档位横向可比
        mage_s = AutoPilot(srv.autopilot, p.id, preset="safe")
        cs = mage_s.adjust_cfg(PRESETS["safe"])
        check("安全档法师 cap 低于红野猪", cs["dc_cap"] < 18,
              f"cap={cs['dc_cap']:.1f}")
        # 三档已收敛：用 server.properties 系数覆盖验证「容忍线可上调」，
        # 不再依赖已删除的 efficient 档。
        tuning_high = {"balanced": {"base": 22, "hp_ref": 150, "hp_factor": 0.055,
                                    "ac_factor": 0.3, "potion_bonus": 3,
                                    "lo": 22, "hi": 42}}
        shim_high = SimpleNamespace(config=replace(cfg, autopilot_dc_tuning=tuning_high),
                                    world=w)
        ce = dynamic_dc_cap(p, "balanced", shim_high, w)
        check("配置覆盖可上调 DC 容忍线", ce > cm["dc_cap"],
              f"balanced={cm['dc_cap']:.1f} tuned={ce:.1f}")

        tuning = {"balanced": {"base": 18, "hpFactor": 0, "acFactor": 0,
                               "potionBonus": 0, "hi": 18}}
        shim = SimpleNamespace(config=replace(cfg, autopilot_dc_tuning=tuning),
                               world=w)
        tuned_cap = dynamic_dc_cap(p, "balanced", shim, w)
        check("配置覆盖压回旧硬线", tuned_cap == 18, f"cap={tuned_cap}")
        check("坏配置回退代码默认",
              dynamic_dc_cap(p, "balanced", srv, w) > 18,
              f"cap={dynamic_dc_cap(p, 'balanced', srv, w):.1f}")

        print("\n=== 4. 离线代理与兜底索敌同口径 ===")
        _, cw30 = setup(30, 0)
        off = OfflinePilot(srv.autopilot, p.id, preset="balanced")
        co = off.adjust_cfg(PRESETS["balanced"])
        check("离线保留 DC 线", co["dc_cap"] == cw30["dc_cap"],
              f"offline={co['dc_cap']:.1f}")
        check("离线拾取视野仍减半",
              co["loot_sight"] == max(1, int(PRESETS["balanced"]["loot_sight"] * 0.5)),
              f"loot={co['loot_sight']}")
        boar, _ = pick("黑野猪", war30, cw30, 30)
        near = war30._nearest_monster(w, p, cw30, now_ms(), route_for(30))
        check("兜底索敌与选怪同 cap", near is not None and near.id == boar.id)
    finally:
        db.close()
        for suffix in ("", "-wal", "-shm"):
            q = Path(str(db_path) + suffix)
            if q.exists():
                q.unlink()

    passed = sum(1 for _, ok, _ in results if ok)
    failed = len(results) - passed
    print(f"\n结论: {passed} PASS / {failed} FAIL")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
