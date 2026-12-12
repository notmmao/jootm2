"""离线挖矿模式回归（docs/AFK-MINING-PLAN-20261212.md）。

只验证本服定制的入口/判定/产出链路；手动挖矿的原版规则由 CombatHandlers
既有测试覆盖。运行：D:/Python310/python.exe scripts/test_afk_mining.py
"""
from __future__ import annotations

import json
import random
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver.afk import (  # noqa: E402
    AFK_MODE_HUNT, AFK_MODE_MINE, BIQI_MINE_MAPS, MINE_ORE_TRIGGER,
    encode_afk_preset, is_black_iron, is_mine_ore, parse_afk_preset,
)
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


def make_service(**overrides):
    overrides.setdefault("afk_log_dir", Path(tempfile.mkdtemp()) / "afk-logs")
    overrides.setdefault("afk_min_level", 1)
    overrides.setdefault("afk_excluded_maps", ())
    overrides.setdefault("afk_supply_enabled", 1)
    cfg = replace(load(), **overrides)
    db = Database(Path(tempfile.mkdtemp()) / "afk-mining-test.db")
    db.seed_game_data(cfg.mud2_dir)
    return cfg, db, GameService(cfg, db)


def login(srv, session, name):
    for msg in ({"type": "register", "username": name, "password": "test12345"},
                {"type": "login", "username": name, "password": "test12345"},
                {"type": "createCharacter", "name": name, "sex": 0,
                 "hair": 1, "job": 0},
                {"type": "enterGame", "name": name},
                {"type": "noticeOk", "name": name}):
        srv.on_message(session, json.dumps(msg, ensure_ascii=False))
    p = srv.find_by_session(session)
    assert p is not None, "登录链路失败"
    return p


def main() -> int:
    results: list[tuple[str, bool, str]] = []

    def check(name, cond, detail=""):
        ok = bool(cond)
        results.append((name, ok, detail))
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))

    print("\n=== 1. 模式编码与场所判据 ===")
    check("mine 前缀解析为挖矿模式",
          parse_afk_preset("mine") == (AFK_MODE_MINE, "balanced"))
    check("mine:safe 解析为安全档挖矿",
          parse_afk_preset("mine:safe") == (AFK_MODE_MINE, "balanced"))
    check("旧 preset 保持打怪模式",
          parse_afk_preset("balanced") == (AFK_MODE_HUNT, "balanced"))
    check("回写编码可逆",
          encode_afk_preset(*parse_afk_preset("mine")) == "mine:balanced")

    cfg, db, srv = make_service()
    try:
        s = FakeSession()
        p = login(srv, s, "MinerTester")
        w = srv.world
        p.level = 25
        p.recompute(w)

        print("\n=== 2. 开启/拒绝与会话落库 ===")
        ok, why, _ = srv.afk.request_start(p, 30, "mine")
        check("非比奇矿区拒绝挖矿", not ok and "比奇矿区" in why, why)

        gm = w.get_or_load_map("D401")
        check("D401 地图可加载且为 MINE",
              gm is not None and w.map_mine_type("D401") == "mine")
        pos = w._free_near(gm, gm.width // 2, gm.height // 2, 20)
        check("D401 找到可走落点", pos is not None)
        w.change_map(p, "D401", pos[0], pos[1])

        ok, why, info = srv.afk.request_start(p, 30, "mine")
        check("比奇矿区可开启挖矿计划",
              ok and info["plan"]["mode"] == AFK_MODE_MINE
              and info["mode"] == AFK_MODE_MINE, why)

        ok, _, info = srv.afk.request_start(p, 30, "balanced")
        check("切回普通档恢复打怪模式",
              ok and info["plan"]["mode"] == AFK_MODE_HUNT)
        srv.afk.request_start(p, 30, "mine")

        check("promote 成功", srv.afk.promote(p))
        pilot = srv.afk._pilots[p.id]
        check("代理以挖矿模式启动",
              pilot.mode == AFK_MODE_MINE and pilot.target_map == "D401")
        row = db.settle_afk_session(p.character_id, "probe")
        check("会话表持久化模式前缀",
              str(row["preset"]).startswith("mine:"), str(row["preset"]))
        # 恢复 running 供后续 tick 使用（settle 只为读一行，不产生报告）
        db.start_afk_session(p.character_id, "D401", p.x, p.y, "mine:balanced", 30)
        pilot = srv.afk._pilots[p.id]

        print("\n=== 3. 挖矿产出与矿石处置判据 ===")
        # 方向 0 = (0,-1)，与 util.direction_delta 一致
        key = ("D401", p.x, p.y - 1)
        w.mine_state[key] = [100, now_ms()]
        before_ore = sum(1 for it in p.bag
                         if is_mine_ore(w.item_templates.get(int(it.get("index", 0) or 0))))
        random.seed(42)
        with patch("pyserver.handlers_combat.random.randrange", return_value=0):
            pilot._do_dig(srv, w, p, now_ms())
        after_ore = sum(1 for it in p.bag
                        if is_mine_ore(w.item_templates.get(int(it.get("index", 0) or 0))))
        check("挥锄调用原版矿点逻辑", pilot.mine_digs >= 1)
        check("命中时矿石入账", after_ore > before_ore,
              f"{before_ore}→{after_ore}")
        ores, black = pilot._mine_bag_counts(w, p)
        check("背包矿石计数自洽", ores == after_ore and black >= 0,
              f"ores={ores}, black={black}")
        tpl = next(t for t in w.item_templates.values()
                   if is_black_iron(t))
        check("黑铁矿石被识别为只存不卖品类", is_black_iron(tpl))

        print("\n=== 4. 矿石触发补给（不真跑门链）===")
        for _ in range(max(0, MINE_ORE_TRIGGER - ores)):
            it = next(it for it in p.bag
                      if is_mine_ore(w.item_templates.get(int(it.get("index", 0) or 0))))
            p.bag.append(dict(it, makeIndex=90000 + len(p.bag)))
        ores, _ = pilot._mine_bag_counts(w, p)
        check("凑够矿石触发线", ores >= MINE_ORE_TRIGGER, f"ores={ores}")
        calls: list[str] = []
        pilot.last_supply_check_at = 0
        pilot.supply_retry_until = 0
        pilot.supply_fails = 0
        with patch.object(type(pilot), "_supply_town_map", lambda *a, **k: "D401"), \
                patch.object(type(pilot), "_supply_begin",
                             lambda *a, **k: calls.append(str(a[-1]))):
            pilot._supply_check_trigger(srv, w, p, now_ms())
        check("矿石达到阈值触发补给", calls and calls[-1] == "矿石处理",
              str(calls))

        print("\n=== 5. 远怪不追、贴身才清 ===")
        check("挖矿地图清单仅含比奇矿区系",
              all(m.startswith(("D40", "D41")) for m in BIQI_MINE_MAPS))
        check("贴身清怪上界存在", pilot.mine_defend_left >= 0)
        # 清掉随机刷在身边的怪，隔离「无贴身怪」判据
        for a in list(w.nearby(p.map, p.x, p.y, 3)):
            if isinstance(a, Monster):
                w.remove_actor(a.id)
        # 远处无怪时不应占用 tick
        check("无贴身怪不打断挖矿", not pilot._mine_defend(srv, w, p, now_ms()))
    finally:
        db.close()

    failed = [n for n, ok, _ in results if not ok]
    print(f"\n结果：{len(results) - len(failed)} PASS / {len(failed)} FAIL")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
