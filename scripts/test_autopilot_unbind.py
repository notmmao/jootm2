#!/usr/bin/env python3
"""在线托管自动解捆药水回归（Python 3.10）。

离线补给会在缺药时拆 StdMode31 捆包；在线托管原来没有，导致背包里攥着
金创药(大)包却因为「没散药」触发危险停机。这里验证两端判据一致。

用户 2026-11-30 #12：解捆触发改为**按类型枯竭**——同类散装药为 0 且
hp/mp 确有缺口才拆该类的捆（法师攥着散装红药也能拆蓝捆）；「同类散药
没喝完不拆」的保守本意保留。在线 _maybe_unbind 与离线 _supply_maintain
共用 afk.unbind_need / unbind_candidate(need=...)。

用法：D:/Python310/python.exe scripts/test_autopilot_unbind.py
"""
from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from test_autopilot import FakeSession, clear_monsters, login, make_service  # noqa: E402
from pyserver.afk import OfflinePilot, count_potions, unbind_candidate, unbind_need  # noqa: E402
from pyserver.autopilot import PRESETS  # noqa: E402
from pyserver.world import BAG_SIZE, now_ms  # noqa: E402

P = F = 0


def check(name, cond, detail=""):
    global P, F
    ok = bool(cond)
    P += ok
    F += not ok
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))


def main() -> int:
    cfg, db, dbp, srv = make_service()
    try:
        w = srv.world
        sess = FakeSession()
        p = login(srv, sess, "UnbindProbe")
        clear_monsters(srv, p)
        p.job = 0
        p.hp = p.max_hp
        p.inc_health = 0
        p.last_use_item_at = 0
        bundle_hp_t = w.item_template_by_name("金创药(大)包")
        bundle_mp_t = w.item_template_by_name("魔法药(大)包")
        pot_t = w.item_template_by_name("强效金创药")
        mana_t = w.item_template_by_name("强效魔法药")
        dual_t = w.item_template_by_name("强效太阳水")
        check("测试物品模板齐备",
              all(t is not None for t in (bundle_hp_t, bundle_mp_t, pot_t,
                                          mana_t, dual_t)))

        print("\n[1] 缺药 + 有捆包 → 在线托管自动拆成 6 瓶散药（红，hp 有缺口）")
        p.bag.clear()
        p.hp = int(p.max_hp * 0.8)         # 有缺口但高于喝药线 0.55，避免同拍喝掉一瓶
        p.mp = p.max_mp
        bundle = w.new_item_instance(bundle_hp_t)
        p.bag.append(bundle)
        srv.autopilot.enable(p, "balanced", now=now_ms())
        pilot = srv.autopilot.get(p)
        pilot._tick_combat(srv, w, p, pilot.adjust_cfg(PRESETS["balanced"]), now_ms())
        names = [w.item_templates.get(int(i.get("index", 0))).name
                 for i in p.bag if w.item_templates.get(int(i.get("index", 0)))]
        check("捆包已消失", all(i is not bundle for i in p.bag))
        check("拆出 6 瓶强效金创药", names.count("强效金创药") == 6, str(names))
        check("解捆已记账节流", pilot.last_unbind_at > 0, str(pilot.last_unbind_at))

        print("\n[2] 药量在保留线内 → 不拆（避免白占格子）")
        p.bag.clear()
        for _ in range(20):
            p.bag.append(w.new_item_instance(pot_t))
        p.bag.append(w.new_item_instance(bundle_hp_t))
        p.hp = int(p.max_hp * 0.8)
        p.mp = p.max_mp
        pilot.last_unbind_at = 0
        called = []
        shim = SimpleNamespace(config=replace(cfg, autopilot_unbind=1),
                               _use_item=lambda s, m: called.append(m))
        check("满药不触发解捆",
              not pilot._maybe_unbind(shim, w, p, now_ms()) and not called,
              f"called={called}")

        print("\n[2b] 同类散药未喝完 → 不拆（用户 2026-11-29 保守口径）")
        # 战士红保留线旧口径按数量；新口径只看「同类散药是否枯竭」：
        # 剩 1 瓶红药就不拆红捆（1 格换 6 格会爆包）。
        p.bag.clear()
        p.bag.append(w.new_item_instance(pot_t))
        p.bag.append(w.new_item_instance(bundle_hp_t))
        pilot.last_unbind_at = 0
        called.clear()
        check("剩 1 瓶同类散药也不拆捆",
              not pilot._maybe_unbind(shim, w, p, now_ms()) and not called,
              f"called={called}")
        # 双回药（太阳水）同时计入红/蓝同类散药（count_potions 口径）
        p.bag.clear()
        p.bag.append(w.new_item_instance(dual_t))
        p.bag.append(w.new_item_instance(bundle_hp_t))
        pilot.last_unbind_at = 0
        called.clear()
        check("只有双回药也不拆捆",
              not pilot._maybe_unbind(shim, w, p, now_ms()) and not called,
              f"called={called}")

        print("\n[3] 满包 / 配置关闭 → 不拆")
        p.bag.clear()
        for _ in range(BAG_SIZE - 1):
            p.bag.append(w.new_item_instance(pot_t))
        p.bag.append(w.new_item_instance(bundle_hp_t))
        pilot.last_unbind_at = 0
        check("满包不触发解捆（1 格换 6 格会失败）",
              not pilot._maybe_unbind(shim, w, p, now_ms()) and not called)
        p.bag.clear()
        p.bag.append(w.new_item_instance(bundle_hp_t))
        pilot.last_unbind_at = 0
        off = SimpleNamespace(config=replace(cfg, autopilot_unbind=0),
                              _use_item=lambda s, m: called.append(m))
        check("autopilot.unbind=0 关闭",
              not pilot._maybe_unbind(off, w, p, now_ms()) and not called)

        print("\n[4] 节流：3 秒内不重复拆同一批")
        p.bag.clear()
        p.bag.append(w.new_item_instance(bundle_hp_t))
        p.hp = int(p.max_hp * 0.8)
        p.mp = p.max_mp
        pilot.last_unbind_at = 0
        on = SimpleNamespace(config=replace(cfg, autopilot_unbind=1),
                             _use_item=lambda s, m: called.append(m))
        called.clear()
        now = now_ms()
        check("首次触发", pilot._maybe_unbind(on, w, p, now) and len(called) == 1)
        check("节流内不重复", not pilot._maybe_unbind(on, w, p, now + 1000)
              and len(called) == 1)

        print("\n[5] #12 法师：散装红药在手、蓝枯竭 → 拆蓝捆")
        p.bag.clear()
        for _ in range(5):
            p.bag.append(w.new_item_instance(pot_t))        # 散装红药 ×5
        p.bag.append(w.new_item_instance(bundle_mp_t))      # 蓝药捆 ×1
        p.job = 1
        p.hp = p.max_hp
        p.mp = 0                                            # 蓝打空
        need5 = unbind_need(w, p)
        check("unbind_need 判出 mp 缺口", need5 == "mp", f"need={need5}")
        cand5 = unbind_candidate(w, p, need=need5)
        check("按类型选中蓝捆",
              cand5 is not None
              and int(cand5.get("index", 0)) == bundle_mp_t.index,
              f"cand={cand5 and w.item_templates[int(cand5['index'])].name}")
        pilot.last_unbind_at = 0
        called.clear()
        hit = pilot._maybe_unbind(on, w, p, now_ms())
        check("在线托管拆的是蓝捆", hit and len(called) == 1, f"called={called}")
        # 真实链路：拆完应出现 6 瓶强效魔法药（不经过 shim）
        p.bag.clear()
        for _ in range(5):
            p.bag.append(w.new_item_instance(pot_t))
        p.bag.append(w.new_item_instance(bundle_mp_t))
        p.mp = 0
        pilot.last_unbind_at = 0
        p.last_use_item_at = 0
        check("真实 useItem 拆出 6 瓶蓝",
              pilot._maybe_unbind(srv, w, p, now_ms() + 5000)
              and count_potions(w, p)[1] == 6,
              f"蓝={count_potions(w, p)[1]}")
        # 对照：散装蓝药还在 → 不拆（保守语义回归）
        p.bag.append(w.new_item_instance(mana_t))
        pilot.last_unbind_at = 0
        called.clear()
        check("还有散装蓝药不拆捆",
              not pilot._maybe_unbind(on, w, p, now_ms() + 9000)
              and not called)
        # 对照：MP 满（资源无缺口）→ 即便没有散蓝也不拆
        p.bag.clear()
        for _ in range(5):
            p.bag.append(w.new_item_instance(pot_t))
        p.bag.append(w.new_item_instance(bundle_mp_t))
        p.mp = p.max_mp
        p.hp = p.max_hp
        check("MP 满时不拆蓝捆", unbind_need(w, p) == "",
              f"need={unbind_need(w, p)}")
        # 对照：只有红捆、法师缺蓝 → 不拆错类型
        p.bag.clear()
        for _ in range(5):
            p.bag.append(w.new_item_instance(pot_t))
        p.bag.append(w.new_item_instance(bundle_hp_t))
        p.mp = 0
        p.hp = p.max_hp
        pilot.last_unbind_at = 0
        called.clear()
        check("缺蓝但只有红捆 → 不拆",
              not pilot._maybe_unbind(on, w, p, now_ms()) and not called,
              f"called={called}")

        print("\n[6] #12 反向：战士散装蓝药在手、红枯竭 → 拆红捆")
        p.bag.clear()
        for _ in range(5):
            p.bag.append(w.new_item_instance(mana_t))
        p.bag.append(w.new_item_instance(bundle_hp_t))
        p.job = 0
        p.hp = int(p.max_hp * 0.6)
        p.mp = p.max_mp
        need6 = unbind_need(w, p)
        check("unbind_need 判出 hp 缺口", need6 == "hp", f"need={need6}")
        cand6 = unbind_candidate(w, p, need=need6)
        check("按类型选中红捆",
              cand6 is not None
              and int(cand6.get("index", 0)) == bundle_hp_t.index)

        print("\n[7] 离线代理（OfflinePilot）同口径")
        op = OfflinePilot(srv.autopilot, p.id, preset="balanced")
        # 场景 7a：法师缺蓝、有散装红 + 蓝捆 → _supply_unbind_candidate 命中蓝捆
        p.job = 1
        p.bag.clear()
        for _ in range(5):
            p.bag.append(w.new_item_instance(pot_t))
        p.bag.append(w.new_item_instance(bundle_mp_t))
        p.mp = 0
        p.hp = p.max_hp
        op.supply_unbound = frozenset()
        got = op._supply_unbind_candidate(w, p)
        check("离线补给链命中蓝捆",
              got is not None and int(got.get("index", 0)) == bundle_mp_t.index,
              f"got={got and w.item_templates[int(got['index'])].name}")
        # 7b：散装蓝还在 → 不选捆
        p.bag.append(w.new_item_instance(mana_t))
        check("离线同类散药在 → 不选捆",
              op._supply_unbind_candidate(w, p) is None)
        # 7c：skip_mi 黑名单仍生效（撤掉散装蓝，捆包按 makeIndex 拉黑）
        p.bag.pop()          # 移除 7b 放入的散装蓝药
        if got is not None:
            op.supply_unbound = frozenset({int(got.get("makeIndex", 0))})
            check("离线 skip_mi 黑名单生效",
                  op._supply_unbind_candidate(w, p) is None)
    finally:
        db.close()
    print(f"\n结果: {P} PASS / {F} FAIL")
    return 1 if F else 0


if __name__ == "__main__":
    sys.exit(main())
