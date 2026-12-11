#!/usr/bin/env python3
"""离线修炼「长时间无经验」恢复机制回归（虚拟时钟，零第三方依赖）。

覆盖：
    赶路宽限 → 停滞下线休整（会话不结算/时长不扣）→ 到点重登且地图满编刷新
    → 休整中真人登录正确结算退余额 → 休整次数上限后按原逻辑熔断停机。

用法（务必用 3.10）：
    D:/Python310/python.exe scripts/test_afk_stall_recovery.py
"""
from __future__ import annotations

import json
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver.autopilot import STUCK_MS  # noqa: E402
from pyserver.config import load  # noqa: E402
from pyserver.db import Database  # noqa: E402
from pyserver.service import GameService  # noqa: E402
from pyserver.world import Monster, now_ms  # noqa: E402


class FakeSession:
    def __init__(self):
        self.messages: list[dict] = []
        self.account_id = 0
        self.account_name = ""
        self.player_name = ""
        self.closed = False

    def send_json(self, obj: dict) -> None:
        self.messages.append(obj)

    def send_text(self, text: str) -> None:
        self.messages.append(json.loads(text))

    def close(self) -> None:
        self.closed = True


def make_service(**afk_overrides):
    cfg = load()
    afk_overrides.setdefault("afk_log_dir", Path(tempfile.mkdtemp()) / "afk-logs")
    cfg = replace(cfg, afk_min_level=1, afk_excluded_maps=(),
                  afk_log_enabled=1, **afk_overrides)
    db_path = Path(tempfile.mkdtemp()) / "afk-stall-test.db"
    db = Database(db_path)
    db.seed_game_data(cfg.mud2_dir)
    return cfg, db, GameService(cfg, db)


def session_row(db, cid):
    r = db.conn.execute("SELECT * FROM afk_sessions WHERE character_id=?",
                        (cid,)).fetchone()
    return dict(r) if r is not None else None


def login(srv, session, name):
    for msg in ({"type": "register", "username": name, "password": "test12345"},
                {"type": "login", "username": name, "password": "test12345"},
                {"type": "createCharacter", "name": name, "sex": 0, "hair": 1, "job": 0},
                {"type": "enterGame", "name": name},
                {"type": "noticeOk", "name": name}):
        srv.on_message(session, json.dumps(msg, ensure_ascii=False))
    p = srv.find_by_session(session)
    assert p is not None, "登录链路失败"
    return p


def start_afk(srv, p, minutes=20):
    p.afk_plan = {"minutes": minutes, "preset": "balanced"}
    assert srv.afk.promote(p), "离线代理未能接管"
    return srv.afk.get(p)


def stall(pilot, now, status="附近没有可打的怪 · 等待刷新"):
    """构造一次零进展 tick（经验/背包/金币都不变）。"""
    p = pilot.manager.service.world.actor(pilot.player_id)
    pilot.last_exp, pilot.last_bag, pilot.last_gold = p.exp, len(p.bag), p.gold
    # §298 P1：离线熔断已与在线 STUCK_MS 脱钩（420s 覆盖 6min ZenTime），
    # 测试必须按当前配置算零进展时长，不能写死 180s。
    stall_ms = int(getattr(pilot.manager.service.config, "afk_stall_ms", STUCK_MS))
    pilot.last_progress_at = now - stall_ms - 1000
    pilot.supply_retry_until = now + 10 ** 9
    pilot.last_supply_check_at = now
    pilot.status = status
    return p


def log_events(pilot):
    log = pilot.log
    if log is None:
        return []
    log.flush()
    path = Path(log.path) if hasattr(log, "path") else None
    if path is None or not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()
            if x.strip()]


def main() -> int:
    results = []

    def check(name, cond, detail=""):
        ok = bool(cond)
        results.append(ok)
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))

    # ---- 1. 停滞 → 下线休整，不结算、不扣时长 ----
    print("\n=== 1. 零进展下线休整 ===")
    cfg, db, srv = make_service(afk_stall_relogin_minutes=2,
                                                afk_stall_travel_grace=0)
    check("§298 P1 默认熔断 420s（覆盖 D601 6min ZenTime）",
          cfg.afk_stall_ms == 420_000, str(cfg.afk_stall_ms))
    sess = FakeSession()
    p = login(srv, sess, "RestTester")
    w = srv.world
    w.space_move(p, "D011", 150, 150)
    pilot = start_afk(srv, p, 20)
    cid = p.character_id
    old_pid = p.id
    now = now_ms()
    stall(pilot, now)
    pilot.tick(now)
    check("进入休整状态", pilot.rest_until > now and pilot.rest_count == 1,
          f"rest_until-now={pilot.rest_until - now}ms")
    check("角色已退出世界", w.actor(old_pid) is None and w.player("RestTester") is None)
    row = db.get_afk(cid)
    session = session_row(db, cid)
    check("会话仍 running 且剩余分钟未扣",
          session is not None and int(session["remaining_minutes"]) == 20,
          f"row={dict(session) if session else None}")
    check("余额未被提前退回", row["balance"] == cfg.afk_newbie_minutes - 20,
          f"balance={row['balance']}")
    kinds = [r.get("kind") for r in log_events(pilot)]
    check("日志记 rest_begin", "rest_begin" in kinds, str(kinds[-3:]))

    # ---- 2. 休整到点：重登继续、模拟空图后满编刷新 ----
    print("\n=== 2. 定时重登与地图重刷 ===")
    # 模拟地图无人 5 分钟后被清怪（world._despawn_idle_maps 的效果）
    gm = w.get_or_load_map("D011")
    for a in list(gm.actors.values()):
        if isinstance(a, Monster):
            gm.remove(a.id)
            w.actors.pop(a.id, None)
    gm.mon_spawned = False
    before = sum(1 for a in gm.actors.values() if isinstance(a, Monster))
    srv.afk._last_charge_at = pilot.rest_until    # 屏蔽分钟扣减，隔离重登断言
    srv.afk.tick(pilot.rest_until)
    p2 = w.player("RestTester")
    check("重登后角色回到世界且仍是离线代理",
          p2 is not None and p2.afk_offline and p2.id == pilot.player_id)
    check("会话未结算、剩余分钟不变",
          pilot.remaining == 20 and pilot.rest_until == 0 and pilot.active)
    after = sum(1 for a in gm.actors.values() if isinstance(a, Monster))
    check("空图重登触发满编刷新", before == 0 and after > 100,
          f"monsters {before} → {after}")
    kinds = [r.get("kind") for r in log_events(pilot)]
    check("日志记 rest_end", "rest_end" in kinds, str(kinds[-3:]))

    # ---- 3. 休整中真人登录 → 正常结算退余额 ----
    print("\n=== 3. 休整中登录接管 ===")
    cfg2, db2, srv2 = make_service(afk_stall_relogin_minutes=10,
                                         afk_stall_travel_grace=0)
    s2 = FakeSession()
    p3 = login(srv2, s2, "RestLogin")
    pilot3 = start_afk(srv2, p3, 20)
    now3 = now_ms()
    stall(pilot3, now3)
    pilot3.tick(now3)
    check("已休眠", pilot3.rest_until > now3)
    err = srv2._validate_enter(s2, "RestLogin")
    check("真人登录放行", err is None, str(err))
    row2 = session_row(db2, p3.character_id)
    check("会话已结算（不再 running）",
          row2 is not None and row2["status"] != "running",
          str(row2))
    check("剩余时长退回余额", db2.get_afk(p3.character_id)["balance"] == cfg2.afk_newbie_minutes,
          f"balance={db2.get_afk(p3.character_id)['balance']}")
    rep = db2.latest_afk_report(p3.character_id)
    check("报告写正常收工", rep is not None and "上线" in rep["reason"],
          rep["reason"] if rep else "")

    # ---- 4. 赶路宽限 / 次数上限 ----
    print("\n=== 4. 赶路宽限与休整上限 ===")
    cfg4, db4, srv4 = make_service(afk_stall_relogin_minutes=2,
                                         afk_stall_relogin_max=1,
                                         afk_stall_travel_grace=2)
    s4 = FakeSession()
    p4 = login(srv4, s4, "GraceTester")
    pilot4 = start_afk(srv4, p4, 20)
    now4 = now_ms()
    stall(pilot4, now4, "前往 骷髅 · 300格 · 跑")
    pilot4.tick(now4)
    check("赶路顺延熔断而不停机",
          pilot4.rest_until == 0 and pilot4.travel_grace == 1 and pilot4.active)
    # 两次宽限用尽后进入休整；休整回来再停滞应直接熔断
    for k in (2, 3):
        t = now4 + k * (int(cfg4.afk_stall_ms) + 2000)
        stall(pilot4, t, "前往 骷髅 · 300格 · 跑")
        pilot4.tick(t)
    check("宽限用尽后休整", pilot4.rest_until > 0,
          f"grace={pilot4.travel_grace} rest={pilot4.rest_count}")
    srv4.afk._last_charge_at = pilot4.rest_until
    srv4.afk.tick(pilot4.rest_until)
    check("重登成功", pilot4.active and pilot4.rest_until == 0)
    now5 = pilot4.last_progress_at + int(cfg4.afk_stall_ms) + 2000
    p4b = srv4.world.player("GraceTester")
    pilot4.last_exp, pilot4.last_bag, pilot4.last_gold = p4b.exp, len(p4b.bag), p4b.gold
    pilot4.last_progress_at = now5 - int(cfg4.afk_stall_ms) - 2000
    pilot4.status = "附近没有可打的怪 · 等待刷新"
    pilot4.supply_retry_until = now5 + 10 ** 9
    pilot4.tick(now5)
    check("超过上限后按原逻辑熔断",
          not pilot4.active and "经验" in pilot4.reason,
          pilot4.reason)

    print("\n" + "=" * 60)
    ok = sum(results)
    print(f"结果：{ok}/{len(results)} PASS")
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
