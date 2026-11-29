#!/usr/bin/env python3
"""在线托管自动解困回归（Python 3.10）。

覆盖两层兜底：
  1. 物理卡死（地图/坐标非法）→ 复用 GM @解卡 落点，托管身份通知并落库；
  2. 长时间零进展 → 优先随机卷/逃脱卷脱身，有次数、间隔与配置开关约束。

用法：D:/Python310/python.exe scripts/test_autopilot_rescue.py
"""
from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from pyserver.autopilot import (ESCAPE_INTERVAL_MS, ESCAPE_MAX_TRIES,  # noqa: E402
                                ESCAPE_STALL_MS)
from pyserver.world import now_ms  # noqa: E402
from test_autopilot import FakeSession, clear_monsters, login, make_service  # noqa: E402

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
        real_is_stuck = srv._is_stuck

        print("\n[1] 物理卡死 → 走 GM 同款落点自动传送，且托管不停止")
        s = FakeSession()
        p = login(srv, s, "RescueProbe")
        clear_monsters(srv, p)
        srv.autopilot.enable(p, "safe", now=now_ms())
        pilot = srv.autopilot.get(p)
        pilot.last_rescue_check_at = 0
        pilot.last_rescue_at = 0
        pilot.path.append(123)
        pilot.unreachable[999] = now_ms() + 10000
        srv._is_stuck = lambda map_name, x, y: "测试卡死"
        try:
            srv.autopilot.tick(now_ms())
        finally:
            srv._is_stuck = real_is_stuck
        check("物理解困已触发", pilot.last_rescue_at > 0,
              f"last_rescue_at={pilot.last_rescue_at}")
        check("落点可走", p.map is not None and p.map.can_walk(p.x, p.y),
              f"{p.map.name if p.map else '?'}({p.x},{p.y})")
        check("旧地图寻路/黑名单已清空",
              not pilot.path and not pilot.unreachable and pilot.target_id == 0)
        check("托管仍开启", pilot.active and srv.autopilot.get(p) is pilot)
        check("状态提示为自动解困", pilot.status.startswith("自动解困"), pilot.status)
        notices = [str(m) for m in s.messages if "你已被解救" in str(m)]
        check("通知使用 [托管] 而非冒称 GM",
              any("[托管]" in m for m in notices) and not any("[GM]" in m for m in notices),
              str(notices[:2]))

        print("\n[2] 未卡死不误传送")
        s2 = FakeSession()
        p2 = login(srv, s2, "NoStuckProbe")
        clear_monsters(srv, p2)
        srv.autopilot.enable(p2, "safe", now=now_ms())
        pilot2 = srv.autopilot.get(p2)
        pilot2.last_rescue_check_at = 0
        pilot2.last_rescue_at = 0
        srv._is_stuck = lambda map_name, x, y: None
        try:
            srv.autopilot.tick(now_ms())
        finally:
            srv._is_stuck = real_is_stuck
        check("正常位置不触发传送", pilot2.last_rescue_at == 0 and pilot2.active)

        print("\n[3] 长时间零进展 → 随机卷脱身，不烧回城卷")
        s3 = FakeSession()
        p3 = login(srv, s3, "EscapeProbe")
        clear_monsters(srv, p3)
        scroll_t = w.item_template_by_name("随机传送卷")
        town_t = w.item_template_by_name("回城卷")
        check("卷轴模板齐备", scroll_t is not None and town_t is not None
              and scroll_t.stdMode == 3 and scroll_t.shape == 2)
        p3.bag.clear()
        scroll = w.new_item_instance(scroll_t)
        town_scroll = w.new_item_instance(town_t)
        p3.bag.extend((scroll, town_scroll))
        srv.autopilot.enable(p3, "safe", now=now_ms())
        pilot3 = srv.autopilot.get(p3)
        pilot3.last_rescue_check_at = 0
        pilot3.last_escape_at = 0
        pilot3.escape_tries = 0
        t0 = now_ms()
        pilot3.last_progress_at = t0 - ESCAPE_STALL_MS - 1000
        pilot3.last_exp = p3.exp
        pilot3.last_bag = len(p3.bag)
        pilot3.last_gold = p3.gold
        srv._is_stuck = lambda map_name, x, y: None
        try:
            srv.autopilot.tick(t0)
        finally:
            srv._is_stuck = real_is_stuck
        check("随机卷已消耗", all(i is not scroll for i in p3.bag))
        check("回城卷未被误用", any(i is town_scroll for i in p3.bag))
        check("脱身次数/冷却已记账",
              pilot3.escape_tries == 1 and pilot3.last_escape_at > 0,
              f"tries={pilot3.escape_tries}")
        check("脱身后熔断窗口顺延", pilot3.last_progress_at >= t0)
        check("托管仍开启", pilot3.active)

        print("\n[4] 间隔 / 次数上限 / 配置关闭 → 不连烧卷轴")
        p3.bag.append(w.new_item_instance(scroll_t))
        called: list[dict] = []
        on = SimpleNamespace(
            config=replace(cfg, autopilot_rescue=1, autopilot_escape_scroll=1),
            _is_stuck=lambda map_name, x, y: None,
            _rescue_dest=srv._rescue_dest,
            _rescue_online=srv._rescue_online,
            _use_item=lambda sess, msg: called.append(msg))
        pilot3.last_rescue_check_at = 0
        pilot3.last_progress_at = t0 - ESCAPE_STALL_MS - 1000
        check("脱身间隔内不重复用卷",
              not pilot3._auto_rescue_if_stuck(on, w, p3, t0 + 1000) and not called)
        pilot3.escape_tries = ESCAPE_MAX_TRIES
        pilot3.last_rescue_check_at = 0
        pilot3.last_progress_at = t0 - ESCAPE_STALL_MS - 1000
        check("最多用 ESCAPE_MAX_TRIES 张",
              not pilot3._auto_rescue_if_stuck(
                  on, w, p3, t0 + ESCAPE_INTERVAL_MS + 1000) and not called)
        pilot3.escape_tries = 0
        pilot3.last_rescue_check_at = 0
        pilot3.last_progress_at = t0 - ESCAPE_STALL_MS - 1000
        off = SimpleNamespace(
            config=replace(cfg, autopilot_rescue=1, autopilot_escape_scroll=0),
            _is_stuck=lambda map_name, x, y: None,
            _rescue_dest=srv._rescue_dest,
            _rescue_online=srv._rescue_online,
            _use_item=lambda sess, msg: called.append(msg))
        check("autopilot.escapeScroll=0 关闭用卷",
              not pilot3._auto_rescue_if_stuck(
                  off, w, p3, t0 + ESCAPE_INTERVAL_MS + 1000) and not called)
        disabled = SimpleNamespace(
            config=replace(cfg, autopilot_rescue=0, autopilot_escape_scroll=1),
            _is_stuck=lambda map_name, x, y: "测试卡死",
            _rescue_dest=srv._rescue_dest,
            _rescue_online=lambda *a, **k: (_ for _ in ()).throw(
                AssertionError("不该传送")),
            _use_item=lambda sess, msg: called.append(msg))
        check("autopilot.rescue=0 总开关关闭",
              not pilot3._auto_rescue_if_stuck(
                  disabled, w, p3, t0 + ESCAPE_INTERVAL_MS + 1000) and not called)
    finally:
        db.close()
    print(f"\n结果: {P} PASS / {F} FAIL")
    return 1 if F else 0


if __name__ == "__main__":
    sys.exit(main())
