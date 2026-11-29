#!/usr/bin/env python3
"""在线托管自动解捆药水回归（Python 3.10）。

离线补给会在缺药时拆 StdMode31 捆包；在线托管原来没有，导致背包里攥着
金创药(大)包却因为「没散药」触发危险停机。这里验证两端判据一致。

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
        bundle_t = w.item_template_by_name("金创药(大)包")
        pot_t = w.item_template_by_name("强效金创药")
        check("测试物品模板齐备", bundle_t is not None and pot_t is not None)

        print("\n[1] 缺药 + 有捆包 → 在线托管自动拆成 6 瓶散药")
        p.bag.clear()
        bundle = w.new_item_instance(bundle_t)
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
        p.bag.append(w.new_item_instance(bundle_t))
        pilot.last_unbind_at = 0
        called = []
        shim = SimpleNamespace(config=replace(cfg, autopilot_unbind=1),
                               _use_item=lambda s, m: called.append(m))
        check("满药不触发解捆",
              not pilot._maybe_unbind(shim, w, p, now_ms()) and not called,
              f"called={called}")

        print("\n[2b] 低于保留线但仍有散药 → 不拆（用户 2026-11-29 保守口径）")
        # 战士红保留线 20；只留 1 瓶散药旧逻辑会判「缺药」拆捆，
        # 新逻辑只要有可喝散药就先喝，1 格换 6 格会爆包。
        p.bag.clear()
        p.bag.append(w.new_item_instance(pot_t))
        p.bag.append(w.new_item_instance(bundle_t))
        pilot.last_unbind_at = 0
        called.clear()
        check("剩 1 瓶散药也不拆捆",
              not pilot._maybe_unbind(shim, w, p, now_ms()) and not called,
              f"called={called}")
        # 双回药（太阳水）也算可喝的散药
        dual_t = w.item_template_by_name("强效太阳水")
        if dual_t is not None:
            p.bag.clear()
            p.bag.append(w.new_item_instance(dual_t))
            p.bag.append(w.new_item_instance(bundle_t))
            pilot.last_unbind_at = 0
            called.clear()
            check("只有双回药也不拆捆",
                  not pilot._maybe_unbind(shim, w, p, now_ms()) and not called,
                  f"called={called}")

        print("\n[3] 满包 / 配置关闭 → 不拆")
        p.bag.clear()
        for _ in range(BAG_SIZE - 1):
            p.bag.append(w.new_item_instance(pot_t))
        p.bag.append(w.new_item_instance(bundle_t))
        pilot.last_unbind_at = 0
        check("满包不触发解捆（1 格换 6 格会失败）",
              not pilot._maybe_unbind(shim, w, p, now_ms()) and not called)
        p.bag.clear()
        p.bag.append(w.new_item_instance(bundle_t))
        pilot.last_unbind_at = 0
        off = SimpleNamespace(config=replace(cfg, autopilot_unbind=0),
                              _use_item=lambda s, m: called.append(m))
        check("autopilot.unbind=0 关闭",
              not pilot._maybe_unbind(off, w, p, now_ms()) and not called)

        print("\n[4] 节流：3 秒内不重复拆同一批")
        p.bag.clear()
        p.bag.append(w.new_item_instance(bundle_t))
        pilot.last_unbind_at = 0
        on = SimpleNamespace(config=replace(cfg, autopilot_unbind=1),
                             _use_item=lambda s, m: called.append(m))
        now = now_ms()
        check("首次触发", pilot._maybe_unbind(on, w, p, now) and len(called) == 1)
        check("节流内不重复", not pilot._maybe_unbind(on, w, p, now + 1000)
              and len(called) == 1)
    finally:
        db.close()
    print(f"\n结果: {P} PASS / {F} FAIL")
    return 1 if F else 0


if __name__ == "__main__":
    sys.exit(main())
