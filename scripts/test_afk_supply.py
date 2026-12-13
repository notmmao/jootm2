#!/usr/bin/env python3
"""离线修炼补给闭环专项回归（docs/OFFLINE-AFK-PLAN.md §3.4 v2）。

覆盖：
    门邻接表求解（合成图 + 真实 MapInfo 门数据）
    → 满包触发补给状态机
    → 卖肉金币到账
    → 买药到账（数量按剩余修炼时长粗估）
    → 回到锚点
    → 真实过门（0 ↔ 0102 门点往返）
    → 金币不足连续 2 次补给失败熔断
    → 无可达补给点熔断
    → afk.supplyEnabled=0 回退 v1 行为（在线托管语义不变）

用法（务必用 3.10）：
    D:/Python310/python.exe scripts/test_afk_supply.py
"""
from __future__ import annotations

import dataclasses
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver.afk import (SUPPLY_BUY, SUPPLY_GOTO_ANCHOR, SUPPLY_GOTO_TOWN,  # noqa: E402
                          SUPPLY_RETRY_MS, SUPPLY_SELL, OfflinePilot,
                          NullSession, PACK_CONTENTS, _pick_potion_grade,
                          amulet_sheets, count_packed_potions, count_potions,
                          potion_keep, potion_pack_target, supply_gate_route)
from pyserver.autopilot import PRESETS  # noqa: E402
from pyserver.config import load  # noqa: E402
from pyserver.db import Database  # noqa: E402
from pyserver.service import GameService  # noqa: E402
from pyserver.world import BAG_SIZE, Monster  # noqa: E402
from pyserver.world_extra import GroundItem  # noqa: E402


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


def make_service():
    cfg = load()
    # 日志隔离：补给测试不该往仓库的 data/afk-logs 里堆文件
    cfg = dataclasses.replace(cfg,
                              afk_log_dir=Path(tempfile.mkdtemp()) / "afk-logs")
    db_path = Path(tempfile.mkdtemp()) / "afk-supply-test.db"
    db = Database(db_path)
    db.seed_game_data(cfg.mud2_dir)
    return cfg, db, db_path, GameService(cfg, db)


def login(srv, session, name, job=0):
    for msg in ({"type": "register", "username": name, "password": "test12345"},
                {"type": "login", "username": name, "password": "test12345"},
                {"type": "createCharacter", "name": name, "sex": 0,
                 "hair": 1, "job": job},
                {"type": "enterGame", "name": name},
                {"type": "noticeOk", "name": name}):
        srv.on_message(session, json.dumps(msg, ensure_ascii=False))
    p = srv.find_by_session(session)
    assert p is not None, "登录链路失败"
    return p


def clear_threats(srv, p):
    """清掉当前图的怪与地面物品，保证补给路线不被战斗/占格打断。"""
    w = srv.world
    for a in list(p.map.actors.values()):
        if isinstance(a, Monster):
            p.map.remove(a.id)
            w.actors.pop(a.id, None)
    for gid in [g for g, gi in w.ground_items.items() if gi.map is p.map]:
        del w.ground_items[gid]


def place(srv, p, x, y, mapname=None):
    """把角色放到 mapname 图的 (x,y)（含邻居搜索，找到可站格为止）。"""
    w = srv.world
    gm = w.get_or_load_map(mapname or (p.map.name if p.map else "0"))
    if gm is None:
        return False
    for dx in (0, 1, -1, 2, -2):
        for dy in (0, 1, -1, 2, -2):
            nx, ny = x + dx, y + dy
            if gm.inside(nx, ny) and gm.can_walk(nx, ny) \
                    and not gm.occupied(nx, ny):
                return w.change_map(p, gm.name, nx, ny) is not None
    return False


def make_offline(srv, p, minutes=60):
    """绕过 promote 的地图门禁（测试锚点在比奇城内），直接构造离线代理。"""
    p.session = NullSession(1, "test")
    p.session.player_name = p.name
    p.afk_offline = True
    pilot = OfflinePilot(srv.afk, p.id, preset="balanced", started_at=1000,
                         exp_start=p.exp, level_start=p.level,
                         max_exp_start=p.max_exp, gold_start=p.gold,
                         last_exp=p.exp, last_bag=len(p.bag),
                         last_gold=p.gold, last_progress_at=1000)
    pilot.remaining = minutes
    srv.afk._pilots[p.id] = pilot
    return pilot


def drive(pilot, now: int, ticks: int, step: int = 100,
          stop_when=None, player=None) -> int:
    """虚拟时钟驱动 pilot.tick；stop_when() 返回 True 提前收工。

    ``player`` 传入时每 tick 清掉换图短锁（map_change_at 是真实时钟，
    测试虚拟时钟跑得远快于真实 350ms，不清会永久卡在门点）。
    """
    for _ in range(ticks):
        now += step
        pilot.tick(now)
        if player is not None:
            player.map_change_at = 0
        if not pilot.active:
            break
        if stop_when is not None and stop_when():
            break
    return now


def main() -> int:
    results: list[tuple[str, bool, str]] = []

    def check(name, cond, detail=""):
        ok = bool(cond)
        results.append((name, ok, detail))
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))

    cfg, db, db_path, srv = make_service()
    w = srv.world
    try:
        print("\n=== 1. 门邻接表求解（合成图）===")

        class G:
            def __init__(self, src, sx, sy, dst):
                self.src_map, self.src_x, self.src_y, self.dst_map = src, sx, sy, dst

        gates = {
            "A": [G("A", 1, 1, "B")],
            "B": [G("B", 2, 2, "C"), G("B", 5, 5, "D")],
            "C": [G("C", 3, 3, "A")],
        }
        r = supply_gate_route(gates, "A", "C")
        check("两段门按序求解", r == [("A", 1, 1, "B"), ("B", 2, 2, "C")], str(r))
        r = supply_gate_route(gates, "A", "D")
        check("多出口选到正确分支", r == [("A", 1, 1, "B"), ("B", 5, 5, "D")], str(r))
        check("同图返回空路线", supply_gate_route(gates, "A", "A") == [])
        check("无出口图返回 None", supply_gate_route(gates, "D", "A") is None)

        print("\n=== 2. 真实 MapInfo 门链路 ===")
        r = supply_gate_route(w.gates_by_src, "3", "0")
        check("矿区→比奇 两段门可达",
              r is not None and len(r) == 2 and r[0][0] == "3" and r[-1][3] == "0",
              str(r))
        check("比奇↔肉店(0102) 双向门",
              supply_gate_route(w.gates_by_src, "0", "0102") is not None
              and supply_gate_route(w.gates_by_src, "0102", "0") is not None)

        print("\n=== 3. 买药量估算与货源 ===")
        s = FakeSession()
        p = login(srv, s, "SupplyProbe", job=1)     # 法师
        p.level = 15
        pilot_probe = OfflinePilot(srv.afk, p.id, preset="balanced")
        pilot_probe.remaining = 60
        check("60 分钟 → 12 瓶", pilot_probe._supply_potion_target() == 12)
        pilot_probe.remaining = 0
        check("零时长下限 4 瓶", pilot_probe._supply_potion_target() == 4,
              str(pilot_probe._supply_potion_target()))
        pilot_probe.remaining = 600
        # 2026-12-10 叶奈法复盘（P1-4）：封顶 24→36，否则法师蓝 keep 提到 36
        # 后长会话仍只买 24 瓶，续航提升落空。
        check("长时长上限 36 瓶", pilot_probe._supply_potion_target() == 36,
              str(pilot_probe._supply_potion_target()))
        pilot_probe.remaining = 60
        clear_threats(srv, p)
        place(srv, p, 320, 280)
        hp_offers = pilot_probe._supply_potion_offers(srv, w, p, want_mp=False)
        mp_offers = pilot_probe._supply_potion_offers(srv, w, p, want_mp=True)
        check("比奇城有血药货源", any(o[2].name.startswith("金创药") for o in hp_offers),
              str([o[2].name for o in hp_offers][:3]))
        check("比奇城有蓝药货源（法师用）",
              any(o[2].name.startswith("魔法药") for o in mp_offers),
              str([o[2].name for o in mp_offers][:3]))

        # ---- 3b. 买药选档：按 maxHP/maxMP 40% 选最小够用档（用户 2026-12-03）----
        # 真实模板恢复量：红 20/50/90/180，蓝 30/80/150/250；
        # 双回药（太阳水 30/40、强效太阳水 50/80、万年雪霜 100/100）不参与。
        print("\n=== 3b. 买药选档（max_stat × 40%，整数判据 rec×5 ≥ stat×2）===")

        def potion_offer(name, npc_id=1, px=0, py=0, price=None):
            t = w.item_template_by_name(name)
            assert t is not None, f"缺药水模板 {name}"
            g = {"index": t.index, "price": price if price is not None else t.price}
            return (SimpleNamespace(id=npc_id, x=px, y=py, name=f"商人{npc_id}"), g, t)

        BLUE = ["魔法药(小量)", "魔法药(中量)", "强效魔法药", "超强魔法药"]
        blue_offers = [potion_offer(n, npc_id=i + 1) for i, n in enumerate(BLUE)]

        def grade_name(offers, stat):
            idx = _pick_potion_grade(offers, stat)
            return next(o[2].name for o in offers if int(o[1]["index"]) == idx)

        check("目标恰好 30（max=75）→ 小蓝", grade_name(blue_offers, 75) == "魔法药(小量)")
        check("目标略超 30（max=76）→ 中蓝", grade_name(blue_offers, 76) == "魔法药(中量)")
        check("目标恰好 80（max=200）→ 中蓝", grade_name(blue_offers, 200) == "魔法药(中量)")
        check("目标超 80（max=201）→ 强效蓝", grade_name(blue_offers, 201) == "强效魔法药")
        check("目标超 150（max=376）→ 最强档超强蓝",
              grade_name(blue_offers, 376) == "超强魔法药")
        check("最强缺货 → 回退最强可用（只到强效 150）",
              grade_name(blue_offers[:3], 376) == "强效魔法药")
        check("只剩小蓝 → 回退小蓝",
              grade_name(blue_offers[:1], 376) == "魔法药(小量)")
        check("22 级法师 maxMP=323 → 强效魔法药（不选中蓝）",
              grade_name(blue_offers, 323) == "强效魔法药",
              f"idx={_pick_potion_grade(blue_offers, 323)}")
        check("红药同理按 maxHP 选档（max=200 → 强效金创 90）",
              grade_name([potion_offer(n, npc_id=i + 1) for i, n in
                          enumerate(["金创药(小量)", "金创药(中量)", "强效金创药",
                                     "超强金创药"])], 200) == "强效金创药")
        dual_only = [potion_offer("太阳水"), potion_offer("强效太阳水")]
        check("只有双回药 → 不参与档位（返回 None）",
              _pick_potion_grade(dual_only, 323) is None)
        check("双回药混在候选里也被排除（蓝按纯蓝选）",
              grade_name(blue_offers + dual_only, 323) == "强效魔法药")
        # 2026-12-10 叶奈法复盘（P1-4）：法师蓝 keep 18→36（6 个大包只占 6 格，
        # 续航翻倍，单趟进城间隔从 12~20 分钟拉到 30+ 分钟）。
        # 2026-12-11 用户拍板「战士道士也要提高续航」：战红 20→36、战蓝 6→12，
        # 道红 10→12、道蓝 10→36；买药一律优先药包（1 格=6 瓶）。
        check("三职业保留线：战(36,12) 法(6,36) 道(12,36)",
              potion_keep(0) == (36, 12) and potion_keep(1) == (6, 36)
              and potion_keep(2) == (12, 36))
        # 缓存商人只能在同档货源里挑，不会把选好的档串回缓存店的低档货
        cached_small = potion_offer("魔法药(小量)", npc_id=7, px=0, py=0)
        other_strong = potion_offer("强效魔法药", npc_id=8, px=50, py=50)
        pilot_probe.supply_npc_id = 7          # 锁定在只卖小蓝的商人
        picked = pilot_probe._supply_pick_offer(
            w, p, [o for o in blue_offers + [cached_small, other_strong]
                   if int(o[1]["index"]) == w.item_template_by_name("强效魔法药").index])
        check("缓存商人只卖小蓝 → 不串档，仍选别店的强效蓝",
              picked[0].id == 8, f"npc={picked[0].id}")
        # 同档多店：价低优先（价格相同再比距离）
        shop_a = potion_offer("强效魔法药", npc_id=9, px=3, py=3, price=600)
        shop_b = potion_offer("强效魔法药", npc_id=10, px=30, py=30, price=540)
        picked = pilot_probe._supply_pick_offer(w, p, [shop_a, shop_b])
        check("同档多店价低者胜", picked[0].id == 10, f"npc={picked[0].id}")
        shop_b2 = potion_offer("强效魔法药", npc_id=11, px=1, py=1, price=540)
        picked = pilot_probe._supply_pick_offer(w, p, [shop_a, shop_b2])
        check("同价取更近的店", picked[0].id == 11, f"npc={picked[0].id}")
        pilot_probe.supply_npc_id = 0

        # ---- 3c. 优先买药包 + 负重预算（用户 2026-12-03）----
        print("\n=== 3c. 药包优先与负重预算 ===")

        def pack_offer(name, npc_id=1, px=0, py=0):
            t = w.item_template_by_name(name)
            u = potion_pack_target(w, t)
            g = {"index": t.index, "price": t.price}
            return (SimpleNamespace(id=npc_id, x=px, y=py, name=f"商人{npc_id}"),
                    g, t, u)

        def fake_player(room):
            return SimpleNamespace(x=0, y=0, max_weight=room,
                                   bag_weight=lambda ww: 0,
                                   max_hp=200, max_mp=323)

        # §298 P3：预算按玩家金币限购，这里用金币充足的探针隔离「药包优先
        # /负重回退」的既有断言，低金币规则另起小节验证。
        probe_p = fake_player(10 ** 6)

        big_pack = pack_offer("魔法药(大)包", npc_id=20)
        strong_blue = potion_offer("强效魔法药", npc_id=21)
        check("药包内容识别：魔法药(大)包 → 强效魔法药 ×6",
              potion_pack_target(w, w.item_template_by_name("魔法药(大)包")).name
              == "强效魔法药" and PACK_CONTENTS == 6)
        # §297 用户拍板：续航优先——缺口再小也买包（1 格换 6 瓶），
        # 旧口径「缺口 <6 买散药」让燕赤霞带 5 瓶散蓝、2~3 分钟又回城。
        off, units, _ = pilot_probe._plan_potion_purchase(
            w, probe_p,[strong_blue], [big_pack], 323, 1)
        check("缺口 1 瓶：仍优先药包（不为省零头牺牲续航）",
              off[1]["index"] == big_pack[1]["index"] and units == 1,
              (off[1]["index"], units))
        # 缺口 12 瓶 → 同档药包 ×2
        off, units, _ = pilot_probe._plan_potion_purchase(
            w, probe_p,[strong_blue], [big_pack], 323, 12)
        check("缺口 12 瓶：优先同档药包 ×2",
              off[1]["index"] == big_pack[1]["index"] and units == 2,
              (off[1]["index"], units))
        # 无药包货源才回退散药
        off, units, _ = pilot_probe._plan_potion_purchase(
            w, probe_p,[strong_blue], [], 323, 1)
        check("无药包货源时回退散药",
              off[1]["index"] == strong_blue[1]["index"] and units == 1,
              (off[1]["index"], units))
        # 只有药包（无散药）且缺口 1 → 仍买包
        off, units, _ = pilot_probe._plan_potion_purchase(
            w, probe_p,[], [big_pack], 323, 1)
        check("无散药时缺口 1 也买包",
              off[1]["index"] == big_pack[1]["index"] and units == 1,
              (off[1]["index"], units))
        # 负重：大包重 20、强效散药重 3
        off, units, _ = pilot_probe._plan_potion_purchase(
            w, fake_player(19), [strong_blue], [big_pack], 323, 12)
        check("负重只剩 19：包放不下 → 回退散药",
              off[1]["index"] == strong_blue[1]["index"] and units == 12,
              (off[1]["index"], units))
        off, units, _ = pilot_probe._plan_potion_purchase(
            w, fake_player(20), [strong_blue], [big_pack], 323, 12)
        check("负重 20 恰好放下一包 → 仍优先包",
              off[1]["index"] == big_pack[1]["index"] and units == 2,
              (off[1]["index"], units))
        off, units, why = pilot_probe._plan_potion_purchase(
            w, fake_player(0), [strong_blue], [big_pack], 323, 12)
        check("负重为 0 → 明确报负重不足",
              off is None and "负重" in why, (off, why))

        # ---- 3c2. §298 P3 药费止血：降档 / 预算 / 包价回退 ----
        print("\n=== 3c2. 低金币降档与单次预算（§298 P3）===")
        mid_blue = potion_offer("魔法药(中量)", npc_id=22)
        low_p = fake_player(10 ** 6)
        low_p.gold = 7000
        off, units, why = pilot_probe._plan_potion_purchase(
            w, low_p, [strong_blue, mid_blue], [big_pack], 323, 12)
        check("金币<8000 → 强效降中量",
              off is not None and off[1]["index"] == mid_blue[1]["index"],
              (int(off[1]["index"]) if off else None, why))
        poor_p = fake_player(10 ** 6)
        poor_p.gold = 6000
        cheap_mid = (mid_blue[0],
                     {"index": mid_blue[1]["index"], "price": 500}, mid_blue[2])
        off, units, why = pilot_probe._plan_potion_purchase(
            w, poor_p, [cheap_mid], [big_pack], 323, 12)
        check("预算不够包价 → 回退散药",
              off is not None and off[1]["index"] == mid_blue[1]["index"]
              and units >= 1,
              (int(off[1]["index"]) if off else None, units, why))
        rich_p = fake_player(10 ** 6)
        rich_p.gold = 20_000
        off, units, why = pilot_probe._plan_potion_purchase(
            w, rich_p, [strong_blue], [big_pack], 323, 12)
        cost = units * int(off[1]["price"]) if off else -1
        check("单次药费≤金币30% 且买后留 5000",
              0 < cost <= 6000 and 20_000 - cost >= 5000,
              f"cost={cost} units={units} why={why}")
        p.gold = 3000
        pilot_probe.supply_last_act_at = 0
        near_npc = SimpleNamespace(id=9999, x=p.x, y=p.y, name="测试商人")
        poor_pack = (near_npc,
                     {"index": big_pack[1]["index"],
                      "price": int(big_pack[1]["price"])}, big_pack[2])
        pilot_probe._supply_buy_once(srv, w, p, 3_000_000, poor_pack, 1)
        check("金币不足文案按包计价（不再写 /瓶）",
              "金币/包" in pilot_probe.status, pilot_probe.status)

        # ---- 3d. 只带药包：触发按折算计；缺散药时自动拆包 ----
        print("\n=== 3d. 只带药包：触发折算 + 缺散药自动拆包 ===")
        sU = FakeSession()
        pU = login(srv, sU, "PackOnly", job=1)
        pU.level = 22
        pU.max_mp = 323
        pU.max_hp = 200
        pU.hp = 200
        pU.mp = 0
        pU.bag.clear()
        assert w.give_item(pU, "金创药(大)包", 1)     # 折算 6 红
        assert w.give_item(pU, "魔法药(大)包", 3)     # 折算 18 蓝
        pilotU = make_offline(srv, pU, minutes=60)
        pilotU.last_supply_check_at = 0
        ret = pilotU._supply_check_trigger(srv, w, pU, 10**9)
        check("只带药包（红 6/蓝 18 折算）不误触发缺药回城",
              ret is False and pilotU.supply_state == "",
              f"ret={ret} state={pilotU.supply_state}")
        # MP 未满且无散蓝 → 自动拆一包，得到 6 瓶散蓝
        pilotU.last_unbind_at = 0
        ok = pilotU._maybe_unbind(srv, w, pU, 10**9 + 10)
        loose_mp = count_potions(w, pU)[1]
        check("缺散蓝自动拆包 → 散蓝 +6", bool(ok) and loose_mp >= 6,
              f"ok={ok} loose_mp={loose_mp}")

        # ---- 3e. 补给帧内拆包（2026-12-09 测试1 D601 复盘 §280）----
        # 事故链：买回「金创药(大)包」散药见底 → goto_anchor 血线危险，
        # 但 _supply_tick_frame 原来不跑 _maybe_unbind → 抱着 6×N 瓶血渴死。
        # 修复 = 补给帧每拍先拆包再判生存，此用例锁死该行为。
        print("\n=== 3e. 补给状态帧内自动拆包 ===")
        sV = FakeSession()
        pV = login(srv, sV, "PackDie", job=0)
        pV.level = 22
        pV.max_hp = 200
        pV.hp = 30                       # 血线危险区（<retreat_hp）
        pV.bag.clear()
        assert w.give_item(pV, "金创药(大)包", 1)   # 只有包，无散红
        pilotV = make_offline(srv, pV, minutes=60)
        pilotV.supply_state = SUPPLY_GOTO_ANCHOR
        pilotV.supply_since = 10**9
        pilotV.last_unbind_at = 0
        pilotV._supply_tick_frame(srv, w, pV, pilotV.adjust_cfg(PRESETS["balanced"]),
                                  10**9 + 5)
        loose_hp_V = count_potions(w, pV)[0]
        check("补给帧缺散红 → 本拍自动拆包（散红 +6）", loose_hp_V >= 6,
              f"loose_hp={loose_hp_V} state={pilotV.supply_state}")

        # ---- 3f. 补给途中血线危险 + 有卷 → 喝卷保命（§280）----
        # 拆包救不了的场景（无包可拆）原来只刷状态硬扛，测试1 就是这么
        # 14/375 血回锚点被追死的。断言：用卷 + 落 emergency_scroll 日志。
        print("\n=== 3f. 补给途中血线危险喝卷保命 ===")
        sW = FakeSession()
        pW = login(srv, sW, "ScrollDie", job=0)
        pW.level = 22
        pW.max_hp = 200
        pW.hp = 30
        pW.bag.clear()
        assert w.give_item(pW, "回城卷", 1)
        pilotW = make_offline(srv, pW, minutes=60)
        pilotW.supply_state = SUPPLY_GOTO_ANCHOR
        pilotW.supply_since = 10**9
        pilotW.last_unbind_at = 0
        evsW = []
        _orig_W = pilotW.manager._log_event
        pilotW.manager._log_event = lambda pl, pp, kind, **f: (
            evsW.append((kind, f)), _orig_W(pl, pp, kind, **f))[1]
        # 先验 home 优先：把人挪到 D601（无商人图，本地补给不成立），
        # home=3 且有门链 D601↔3 → town 应为 3（而不是 fallback 比奇 0）
        pW.home_map = "3"
        check("挪到 D601", place(srv, pW, 202, 179, "D601"), f"map={pW.map.name}")
        town_W = pilotW._supply_town_map(srv, w, pW)
        check("跨图补给优先 home_map（回城卷落点=home，town≠home 卷不可用）",
              town_W == "3", f"town={town_W}")
        check("挪回比奇", place(srv, pW, 324, 291, "0"), f"map={pW.map.name}")
        pW.home_map = "0"      # 还原：本用例走默认比奇（新号 home=0）
        pilotW._supply_tick_frame(srv, w, pW,
                                  pilotW.adjust_cfg(PRESETS["balanced"]),
                                  10**9 + 5)
        used = any(k == "emergency_scroll" for k, _ in evsW)
        scrolls_left = pilotW._town_scroll_items(w, pW)
        check("无药可喝有回城卷 → 喝卷保命并落日志",
              used and len(scrolls_left) == 0 and pilotW.supply_scroll_used,
              f"used={used} left={len(scrolls_left)}")
        pilotW._supply_tick_frame(srv, w, pW,
                                  pilotW.adjust_cfg(PRESETS["balanced"]),
                                  10**9 + 15)
        check("本轮只用一次卷（supply_scroll_used 防连发）",
              sum(1 for k, _ in evsW if k == "emergency_scroll") == 1,
              str([k for k, _ in evsW]))
        pilotW.manager._log_event = _orig_W

        print("\n=== 4. 满包触发补给：卖肉到账 → 买药到账 → 回锚点 ===")
        s2 = FakeSession()
        p2 = login(srv, s2, "SupplyA", job=0)
        p2.level = 15
        p2.hp = p2.max_hp = max(200, p2.max_hp)   # 选档目标 80 → 强效金创(90)
        p2.gold = 20000   # 2026-12-03 起按档选药，强效比小贵（540/瓶），金币备足
        clear_threats(srv, p2)
        check("放到屠夫(313,271)旁", place(srv, p2, 314, 272), f"pos=({p2.x},{p2.y})")
        meat_t = w.item_template_by_name("肉")
        check("存在肉模板（StdMode 40）", meat_t is not None and meat_t.stdMode == 40)
        fill = BAG_SIZE - 2 - len(p2.bag)
        assert w.give_item(p2, "肉", fill)
        check("背包已填到触发线", len(p2.bag) >= BAG_SIZE - 4,
              f"bag={len(p2.bag)}")
        pilot = make_offline(srv, p2, minutes=60)
        # 捕获 AFK 事件，验证买药明细落日志（2026-12-03 用户要求）
        afk_events = []
        _orig_log_event = pilot.manager._log_event

        def _cap_log_event(pl, pp, kind, **fields):
            afk_events.append((kind, fields))
            return _orig_log_event(pl, pp, kind, **fields)

        pilot.manager._log_event = _cap_log_event
        supply_started = [False]

        def supply_round_done():
            if pilot.supply_state:
                supply_started[0] = True
            return supply_started[0] and pilot.supply_state == ""

        now = drive(pilot, 20_000, 2000, stop_when=supply_round_done)
        seen_supply = bool(pilot.anchor_map)
        check("满包触发补给状态机", seen_supply,
              f"anchor={pilot.anchor_map} state={pilot.supply_state}")
        check("补给完成回到待机", pilot.active and pilot.supply_state == "",
              f"active={pilot.active} state={pilot.supply_state} reason={pilot.reason}")
        hp_loose, _ = count_potions(w, p2)
        hp_packed, _ = count_packed_potions(w, p2)
        check("买药到账（散药+药包折算 ≥4 瓶血药）", hp_loose + hp_packed >= 4,
              f"loose={hp_loose} packed={hp_packed}")
        strong = w.item_template_by_name("强效金创药")
        big_hp_pack = w.item_template_by_name("金创药(大)包")
        check("按档买到强效金创药或其药包（不买小瓶）",
              any(int(it.get("index", 0)) in {strong.index, big_hp_pack.index}
                  for it in p2.bag),
              str([it.get("name") for it in p2.bag][:6]))
        check("肉已卖空",
              not any(t is not None and t.stdMode == 40
                      for it in p2.bag
                      for t in [w.item_templates.get(int(it.get("index", 0)))]),
              f"bag={len(p2.bag)}")
        # 语义变化（2026-12-03 选档）：强效药单价高于卖肉收入，金币净减是
        # 预期行为——这里只断言肉卖出 + 药款真实扣了账 + 没触发金币熔断。
        check("肉卖出且有买药支出（金币 < 起始 20000）",
              0 < p2.gold < 20000, f"gold 20000 → {p2.gold}")
        check("回到猎场图即结束补给（§297：不要求精确锚点坐标）",
              p2.map.name == pilot.anchor_map,
              f"map={p2.map.name} target={pilot.anchor_map} "
              f"pos=({p2.x},{p2.y}) anchor=({pilot.anchor_x},{pilot.anchor_y})")
        check("无补给失败计数", pilot.supply_fails == 0)
        pb = [(k, f) for k, f in afk_events if k == "potion_buy"]
        check("补给日志记录买药明细（potion_buy：包名/数量/折算恢复量）",
              any(f.get("item") == "金创药(大)包" and f.get("pack") is True
                  and f.get("contents") == "强效金创药"
                  and int(f.get("n", 0)) > 0 and int(f.get("price", 0)) > 0
                  and int(f.get("recover", 0)) == 90 and f.get("resource") == "hp"
                  for k, f in pb),
              str([(f.get("item"), f.get("n"), f.get("price")) for k, f in pb][:3]))
        check("买药日志记录金币扣减前后",
              any(int(f.get("goldBefore", 0)) > int(f.get("gold", 0)) for k, f in pb),
              str([(f.get("goldBefore"), f.get("gold")) for k, f in pb][:3]))
        pilot.manager._log_event = _orig_log_event

        print("\n=== 5. 真实过门：进 0102 即结束补给（不再走精确坐标）===")
        # 用同一代理直接驱动 GOTO_ANCHOR：目标图设为 0102；落点不必是 (8,6)
        # §298 P0 修好后怪按 ZenTime 补刷，本节只验「进图即收工」，先把人
        # 放到门附近、清掉拦路怪，不让远路/清怪把虚拟时钟耗光造成抖动。
        # MapInfo.txt:53 0(308,264) → 0102；放在门旁 2 格，避免长途跋涉
        check("放到 0→0102 门旁", place(srv, p2, 306, 262),
              f"map={p2.map.name if p2.map else ''} pos=({p2.x},{p2.y})")
        clear_threats(srv, p2)
        pilot.supply_state = SUPPLY_GOTO_ANCHOR
        pilot.supply_since = now
        pilot.anchor_map = "0102"
        pilot.anchor_x, pilot.anchor_y = 8, 6
        # §298 P0 修好后怪物按 ZenTime 正常补刷，门点附近偶有拦路怪要清，
        # 30s 虚拟窗口不够走到门（原 300 ticks）；放宽到 90s 避免测试抖动。
        now = drive(pilot, now, 900, player=p2,
                    stop_when=lambda: p2.map.name == "0102"
                    and pilot.supply_state == "")
        check("踩门 0→0102 换图成功", p2.map.name == "0102",
              f"map={p2.map.name} pos=({p2.x},{p2.y})")
        check("进图即结束补给（不再精确走到 8,6）",
              pilot.supply_state == "" and pilot.active
              and p2.map.name == "0102",
              f"state={pilot.supply_state} pos=({p2.x},{p2.y})")
        # 再驱动 GOTO_TOWN：从 0102 经回程门回比奇
        pilot.supply_state = SUPPLY_GOTO_TOWN
        pilot.supply_since = now
        now = drive(pilot, now, 300, player=p2,
                    stop_when=lambda: p2.map.name == "0"
                    and pilot.supply_state == SUPPLY_SELL)
        check("踩回程门 0102→0 回到比奇", p2.map.name == "0",
              f"map={p2.map.name} pos=({p2.x},{p2.y})")
        check("回到比奇后进入卖货状态", pilot.supply_state == SUPPLY_SELL,
              f"state={pilot.supply_state}")
        pilot.supply_state = ""                     # 手动收工，别让它继续卖

        print("\n=== 6. 金币不足：补给失败转冷却，继续挂机不停机 ===")
        s3 = FakeSession()
        p3 = login(srv, s3, "SupplyB", job=0)
        p3.level = 15
        p3.hp = p3.max_hp = max(200, p3.max_hp)
        p3.gold = 0
        p3.bag.clear()                              # 无货可卖、无药可喝
        clear_threats(srv, p3)
        check("p3 放到屠夫旁", place(srv, p3, 314, 272), f"pos=({p3.x},{p3.y})")
        pilot3 = make_offline(srv, p3, minutes=60)
        now = drive(pilot3, 20_000, 3000, stop_when=lambda: pilot3.supply_fails > 0)
        check("金币不足 → 补给失败但不停挂", pilot3.active and pilot3.supply_fails >= 1,
              f"active={pilot3.active} fails={pilot3.supply_fails}")
        check("状态写明金币不足", "金币不足" in pilot3.status, pilot3.status)
        check("进入重试冷却（不立即重试）",
              pilot3.supply_retry_until > now and pilot3.supply_state == "",
              f"retry+{(pilot3.supply_retry_until - now) / 1000:.0f}s")

        print("\n=== 7. 无可达补给点：长冷却继续打怪，不直接熔断 ===")
        s4 = FakeSession()
        p4 = login(srv, s4, "SupplyC", job=0)
        p4.level = 15
        p4.hp = p4.max_hp = max(200, p4.max_hp)
        p4.gold = 1000
        clear_threats(srv, p4)
        check("p4 放到矿区门点附近",
              place(srv, p4, 274, 750, mapname="3"), f"map={p4.map.name} pos=({p4.x},{p4.y})")
        assert w.give_item(p4, "肉", BAG_SIZE - 1 - len(p4.bag))
        saved_gates = w.gates_by_src
        saved_npcs = w.npcs_by_map.get("3", [])
        w.gates_by_src = {}
        w.npcs_by_map["3"] = []      # 本地也无商人 → 才是真「无可达补给点」
        try:
            pilot4 = make_offline(srv, p4, minutes=60)
            now = drive(pilot4, 20_000, 600,
                        stop_when=lambda: pilot4.supply_retry_until > 0)
            check("链路不通不停挂", pilot4.active, pilot4.reason)
            check("状态写明无可达补给点", "无可达补给点" in pilot4.status,
                  pilot4.status)
            check("转 30 分钟长冷却",
                  pilot4.supply_retry_until - now >= 29 * 60_000,
                  f"retry+{(pilot4.supply_retry_until - now) / 60000:.0f}m")
        finally:
            w.gates_by_src = saved_gates
            w.npcs_by_map["3"] = saved_npcs

        print("\n=== 7b. 本地优先补给：图3有药店/屠夫，无门链路也能就地补 ===")
        s4b = FakeSession()
        p4b = login(srv, s4b, "SupplyLocal", job=0)
        p4b.level = 15
        p4b.hp = p4b.max_hp = max(200, p4b.max_hp)
        p4b.gold = 1000
        clear_threats(srv, p4b)
        check("p4b 放到矿区药店旁",
              place(srv, p4b, 361, 340, mapname="3"),
              f"map={p4b.map.name} pos=({p4b.x},{p4b.y})")
        assert w.give_item(p4b, "肉", BAG_SIZE - 1 - len(p4b.bag))
        w.gates_by_src = {}          # 故意切断跨图链路：只能靠本地
        try:
            pilot4b = make_offline(srv, p4b, minutes=60)
            drive(pilot4b, 20_000, 600,
                  stop_when=lambda: pilot4b.supply_state == SUPPLY_GOTO_ANCHOR
                  or not pilot4b.active)
            check("无门链路仍进入补给（本地补）",
                  pilot4b.supply_state in (SUPPLY_SELL, SUPPLY_BUY,
                                           SUPPLY_GOTO_ANCHOR),
                  f"state={pilot4b.supply_state} reason={pilot4b.reason}")
            check("本地补给没有切断外挂", pilot4b.active, pilot4b.reason)
            check("目标地图锁定为本地图3", pilot4b.anchor_map == "3",
                  pilot4b.anchor_map)
        finally:
            w.gates_by_src = saved_gates

        print("\n=== 8. afk.supplyEnabled=0 回退 v1（背包满停机）===")
        s5 = FakeSession()
        p5 = login(srv, s5, "SupplyD", job=0)
        p5.level = 15
        p5.hp = p5.max_hp = max(200, p5.max_hp)
        p5.gold = 1000
        clear_threats(srv, p5)
        check("p5 放到屠夫旁", place(srv, p5, 314, 272), f"pos=({p5.x},{p5.y})")
        assert w.give_item(p5, "肉", BAG_SIZE - len(p5.bag))   # 填满到 BAG_SIZE
        saved_cfg = srv.config
        srv.config = dataclasses.replace(cfg, afk_supply_enabled=0)
        try:
            pilot5 = make_offline(srv, p5, minutes=60)
            now = drive(pilot5, 20_000, 100)
            check("关闭补给后背包满走 v1 停机", not pilot5.active, pilot5.reason)
            check("停机原因为背包满（非补给）", "背包已满" in pilot5.reason,
                  pilot5.reason)
        finally:
            srv.config = saved_cfg

        print("\n=== 9. 跨图补给回城：回城卷优先 + 每趟补买（用户 2026-11-29）===")
        w = srv.world
        # 10a. 无药商图 + home=补给城 → GOTO_TOWN 喝卷瞬移，不走门链
        sA = FakeSession()
        pA = login(srv, sA, "ScrollTown", job=0)
        pA.level = 20
        pA.hp = pA.max_hp = max(300, pA.max_hp)
        pA.gold = 8000
        pA.bag.clear()
        pA.home_map = "0"          # 回家点=比奇（补给城 fallback 同为 "0"）
        saved_npc3 = w.npcs_by_map.get("3", [])
        w.npcs_by_map["3"] = []    # 矿区清商人 → 必须跨图回城
        try:
            check("pA 放到矿区 3", place(srv, pA, 503, 483, mapname="3"),
                  pA.map.name if pA.map else "?")
            clear_threats(srv, pA)
            pA.map_change_at = 0
            check("发 1 张回城卷", w.give_item(pA, "回城卷", 1))
            pilotA = make_offline(srv, pA, minutes=60)
            pilotA._supply_begin(srv, w, pA, 2000, "测试·跨图")
            check("初始状态 goto_town", pilotA.supply_state == SUPPLY_GOTO_TOWN)
            drive(pilotA, 2100, 30, step=100,
                  stop_when=lambda: pA.map is not None and pA.map.name == "0",
                  player=pA)
            check("喝卷瞬移回比奇（非沿门链走路）", pA.map.name == "0",
                  f"map={pA.map.name} pos=({pA.x},{pA.y}) state={pilotA.supply_state}")
            check("本轮 scroll_used 置位", pilotA.supply_scroll_used)
            check("卷轴已消耗", not any(
                (t := w.item_templates.get(int(it.get("index", 0)))) is not None
                and t.stdMode == 3 and t.shape == 3 for it in pA.bag))
        finally:
            w.npcs_by_map["3"] = saved_npc3

        # 10b. 进城补给趟 → BUY 阶段先补买回城卷（比奇杂货铺老板 378,298 有货）
        sB = FakeSession()
        pB = login(srv, sB, "ScrollBuy", job=0)
        pB.level = 20
        pB.hp = pB.max_hp = max(300, pB.max_hp)
        pB.gold = 8000
        clear_threats(srv, pB)
        check("pB 放比奇杂货铺旁", place(srv, pB, 378, 298), f"pos=({pB.x},{pB.y})")
        pB.map_change_at = 0
        pB.bag.clear()
        assert w.give_item(pB, "肉", BAG_SIZE - 3)
        pilotB = make_offline(srv, pB, minutes=60)
        pilotB._supply_begin(srv, w, pB, 3000, "测试·买卷")
        pilotB.anchor_map = "3"        # 伪装跨图锚点（begin 已按当前图覆写）
        pilotB.supply_state = SUPPLY_BUY
        pilotB.supply_since = 3000

        def has_scroll():
            return any((t := w.item_templates.get(int(it.get("index", 0)))) is not None
                       and t.stdMode == 3 and t.shape == 3 for it in pB.bag)

        now = drive(pilotB, 3000, 400, step=100, stop_when=has_scroll, player=pB)
        check("进城一趟后背包补到回城卷", has_scroll(),
              f"state={pilotB.supply_state} bag={len(pB.bag)}")
        # 就地补给（锚点=当前图）不为补卷绕路：直接放行
        pilotB.supply_scroll_bought = False
        pilotB.anchor_map = pB.map.name
        ret = pilotB._supply_buy_town_scroll(srv, w, pB, now + 1000)
        check("就地补给跳过买卷", ret is False and pilotB.supply_scroll_bought)

        print("\n=== 10. 濒死有回城卷：离线代理卷回城 + 进入补给闭环 ===")
        cfg9, db9, db_path9, srv9 = make_service()
        try:
            s9 = FakeSession()
            p9 = login(srv9, s9, "DangerRecall")
            clear_threats(srv9, p9)
            p9.bag.clear()                 # 清掉自带药水，制造「无药濒死」
            p9.hp, p9.max_hp = 10, 300
            p9.map_change_at = 0
            srv9.world.give_item(p9, "回城卷", 1)
            anchor = p9.map.name
            pilot9 = make_offline(srv9, p9)
            pilot9.tick(1000)
            check("濒死进入补给状态", pilot9.supply_state == SUPPLY_GOTO_TOWN,
                  pilot9.supply_state)
            check("回城卷已消耗", not any(it.get("name") == "回城卷" for it in p9.bag))
            check("锚点仍记原地图", pilot9.anchor_map == anchor,
                  f"{anchor} → {pilot9.anchor_map}")
        finally:
            db9.close()
            for suffix in ("", "-wal", "-shm"):
                q9 = Path(str(db_path9) + suffix)
                if q9.exists():
                    q9.unlink()

        print("\n=== 11. 离线补给卖货：多余回城卷卖到剩 4 张（与补券下限互不混淆）===")
        w = srv.world
        sC = FakeSession()
        pC = login(srv, sC, "ScrollSell", job=0)
        pC.level = 20
        pC.hp = pC.max_hp = max(300, pC.max_hp)
        pC.gold = 5000
        clear_threats(srv, pC)
        check("pC 放比奇杂货铺旁", place(srv, pC, 378, 298), f"pos=({pC.x},{pC.y})")
        pC.map_change_at = 0
        pC.bag.clear()
        for _ in range(6):
            assert w.give_item(pC, "回城卷", 1)
        for _ in range(2):
            assert w.give_item(pC, "随机传送卷", 1)   # 其它卷轴绝不能卖

        def scroll_count(name="回城卷"):
            return sum(1 for it in pC.bag if it.get("name") == name)

        pilotC = make_offline(srv, pC, minutes=60)
        pilotC._supply_begin(srv, w, pC, 5000, "测试·卖多余回城卷")
        pilotC.supply_state = SUPPLY_SELL
        pilotC.supply_since = 5000
        t = 5000
        for _ in range(20):
            t += 700
            pilotC._supply_sell(srv, w, pC, t)
            if pilotC.supply_state == SUPPLY_BUY:
                break
        check("6 张回城卷卖到剩 4 张", scroll_count() == 4, f"n={scroll_count()}")
        check("随机传送卷 2 张一张未动", scroll_count("随机传送卷") == 2)
        check("金币有进账", pC.gold > 5000, f"gold={pC.gold}")
        # 保留线内（4≥补券目标 2）→ 补券流程不该再买，证明两条规则独立
        pilotC.supply_scroll_bought = False
        pilotC.anchor_map = "3"     # 伪装跨图补给，逼它真的去检查补券
        ret = pilotC._supply_buy_town_scroll(srv, w, pC, t + 700)
        check("4 张回城卷 ≥ 补券目标 2 → 不触发买券", ret is False
              and pilotC.supply_scroll_bought and scroll_count() == 4,
              f"ret={ret} n={scroll_count()}")

        print("\n=== 12. 道士进城补护身符（战士不买，够用不买）===")
        sD = FakeSession()
        pD = login(srv, sD, "AmuletBuy", job=2)
        pD.level = 20
        pD.hp = pD.max_hp = max(300, pD.max_hp)
        pD.gold = 8000
        clear_threats(srv, pD)
        check("pD 放比奇杂货铺旁", place(srv, pD, 378, 298), f"pos=({pD.x},{pD.y})")
        pD.map_change_at = 0
        pD.bag.clear()
        pilotD = make_offline(srv, pD, minutes=60)
        pilotD._supply_begin(srv, w, pD, 6000, "测试·补护身符")
        pilotD.anchor_map = "3"     # 伪装跨图，绕开「就地补给不买卷」短路
        tick_t = 6000
        for _ in range(20):
            tick_t += 700
            if pilotD._supply_buy_amulet(srv, w, pD, tick_t):
                continue
            if amulet_sheets(w, pD) // 100 >= 6:
                break
        check("道士进城买到护身符", amulet_sheets(w, pD) // 100 >= 6,
              f"sheets={amulet_sheets(w, pD)} bag={len(pD.bag)}")
        check("默认补齐到 6 张（够长挂一轮）",
              amulet_sheets(w, pD) == 600
              and sum(1 for it in pD.bag if (
                  (t := w.item_templates.get(int(it.get("index", 0)))) is not None
                  and t.stdMode == 25 and t.shape == 5)) == 6,
              f"sheets={amulet_sheets(w, pD)}")
        check("买符不把整轮补给判失败", pilotD.supply_fails == 0)
        # 已有满耐久一张（100 片）→ 绝不再买
        pilotD.supply_amulet_bought = False
        gold_before = pD.gold
        ret = pilotD._supply_buy_amulet(srv, w, pD, tick_t + 700)
        check("护身符够用时不重复买", ret is False
              and pilotD.supply_amulet_bought and pD.gold == gold_before,
              f"gold {gold_before}→{pD.gold}")
        # 战士不买符
        sE = FakeSession()
        pE = login(srv, sE, "AmuletSkip", job=0)
        clear_threats(srv, pE)
        check("pE 放比奇杂货铺旁", place(srv, pE, 378, 298), f"pos=({pE.x},{pE.y})")
        pE.bag.clear()
        pilotE = make_offline(srv, pE, minutes=60)
        pilotE._supply_begin(srv, w, pE, 7000, "测试·战士不买符")
        ret = pilotE._supply_buy_amulet(srv, w, pE, 7000)
        check("战士跳过护身符采购", ret is False
              and pilotE.supply_amulet_bought and amulet_sheets(w, pE) == 0)

        # --------- 13. §225 破魂死角：锚点图=补给城图时的装备长途轮 ---------
        print("\n=== 13. 装备低持久就地补给升格全图预算（§225 破魂复盘修复）===")
        from pyserver.afk import SUPPLY_SELL_MAX_DIST, SUPPLY_TOWN_MAX_DIST
        from pyserver.util import U_WEAPON
        sG = FakeSession()
        pG = login(srv, sG, "GearTrip", job=0)
        pG.gold = 200000
        clear_threats(srv, pG)
        # 比奇省南端（测试1 实际死角同源场景）：离商人聚落远超 40 格
        check("pG 放比奇省南端", place(srv, pG, 320, 480), f"pos=({pG.x},{pG.y})")
        wtpl = next((t for t in w.item_templates.values()
                     if t.stdMode in (5, 6)), None)
        check("存在武器模板", wtpl is not None)
        if wtpl is not None:
            pG.equipment[U_WEAPON] = {"makeIndex": 950001, "index": wtpl.index,
                                      "durability": 2000, "durabilityMax": 10000}
            pilotG = make_offline(srv, pG, minutes=60)
            pilotG.anchor_map = pG.map.name      # 锚点图 == 当前图（就地模式）
            check("未升格时预算仍 40 格（旧死角）",
                  pilotG._supply_npc_max_dist(pG) == SUPPLY_SELL_MAX_DIST)
            pilotG._supply_begin(srv, w, pG, 9000, "背包已满")
            check("武器低于 50% 修理线 → 本轮 supply_gear_trip 置位",
                  pilotG.supply_gear_trip is True)
            check("gear_trip 预算升格全图",
                  pilotG._supply_npc_max_dist(pG) == SUPPLY_TOWN_MAX_DIST)
            dura0 = int(pG.equipment[U_WEAPON].get("durability", 0) or 0)
            drive(pilotG, 9000, 6000, step=200, player=pG,
                  stop_when=lambda: not pilotG.active
                  or pilotG.supply_state == "")
            wpn_now = pG.equipment[U_WEAPON]
            check("整轮补给走完（状态清空，未卡死）",
                  pilotG.supply_state == "",
                  f"state={pilotG.supply_state!r} pos=({pG.x},{pG.y})")
            if wpn_now is None:
                check("武器没被打爆清槽", False)
            else:
                check("长途走到商人把武器真修上了（dura 上升）",
                      int(wpn_now.get("durability", 0) or 0) > dura0,
                      f"dura {dura0}→{wpn_now.get('durability')}")
            check("修成 → 不给 gear 长冷却（下轮照常就地）",
                  pilotG.gear_retry_until == 0, str(pilotG.gear_retry_until))
            # 满耐久武器 → 不升格（回归旧的低成本就地轮）
            pG.equipment[U_WEAPON] = {"makeIndex": 950002, "index": wtpl.index,
                                      "durability": 10000, "durabilityMax": 10000}
            pilotG.supply_gear_trip = False
            check("满耐久不升格，保持 40 格预算",
                  pilotG._supply_npc_max_dist(pG) == SUPPLY_SELL_MAX_DIST)
            # 长途轮失败 → gear 长冷却防每 3 分钟重演白跑
            pG.equipment[U_WEAPON] = {"makeIndex": 950003, "index": wtpl.index,
                                      "durability": 2000, "durabilityMax": 10000}
            pilotG.supply_gear_trip = True
            pilotG.supply_state = SUPPLY_SELL
            pilotG._supply_fail(srv, w, pG, 99000, "测试·超时")
            check("长途轮失败 → gear_retry_until 长冷却",
                  pilotG.gear_retry_until > 99000, str(pilotG.gear_retry_until))

        # --------- 14. 需求 #17：挂机修理纳入首饰（项链/手镯）+ 触发/跨门口径 ---------
        print("\n=== 14. 盟重3 进城顺路修首饰（#17：项链/手镯脱下→修理→穿回）===")
        from pyserver.util import U_ARMRINGL, U_NECKLACE

        class PatchablePilot(OfflinePilot):
            """非 slots 子类：允许实例级打桩（make_offline 造的是 slots 实例，
            属性只读，桩只能打在子类实例上——与 test_afk_maintain 的 TestPilot 同理）。"""

        def patchable_pilot(srv_, p_, minutes=60):
            pl = PatchablePilot(srv_.afk, p_.id, preset="balanced",
                                started_at=1000, exp_start=p_.exp,
                                level_start=p_.level, max_exp_start=p_.max_exp,
                                gold_start=p_.gold, last_exp=p_.exp,
                                last_bag=len(p_.bag), last_gold=p_.gold,
                                last_progress_at=1000)
            pl.remaining = minutes
            p_.session = NullSession(1, "test")
            p_.session.player_name = p_.name
            p_.afk_offline = True
            srv_.afk._pilots[p_.id] = pl
            return pl

        neck_t = next((t for t in w.item_templates.values() if t.stdMode == 20), None)
        br_t = next((t for t in w.item_templates.values() if t.stdMode == 26), None)
        if wtpl is None:      # §13 的武器模板兜底（本节 14b/14c 需要身上武器）
            wtpl = next((t for t in w.item_templates.values()
                         if t.stdMode in (5, 6)), None)
        check("存在项链(stdMode 20)/手镯(stdMode 26)模板",
              neck_t is not None and br_t is not None)
        sN = FakeSession()
        pN = login(srv, sN, "NeckRepair", job=0)
        pN.gold = 200000
        pN.level = 25        # 穿回走 takeOnItem 全量校验，1 级戴不上 needLevel 首饰
        clear_threats(srv, pN)
        # 盟重省悦来客栈老板 (305,373)：无严格 @repair 声明、item_types 为空
        # → _supply_repair_npc 宽松回退后什么都能修（线上取证 2026-12-13）
        check("pN 放盟重3 悦来客栈旁", place(srv, pN, 307, 373, "3"),
              f"map={pN.map.name} pos=({pN.x},{pN.y})")
        pN.bag.clear()
        pN.equipment[0] = None
        pN.equipment[U_WEAPON] = None
        pN.equipment[U_NECKLACE] = {"makeIndex": 970001, "index": neck_t.index,
                                    "durability": 2000, "durabilityMax": 7000,
                                    "name": neck_t.name}
        pN.equipment[U_ARMRINGL] = {"makeIndex": 970002, "index": br_t.index,
                                    "durability": 1500, "durabilityMax": 8000,
                                    "name": br_t.name}
        pilotN = patchable_pilot(srv, pN, minutes=60)
        pilotN.anchor_map = "D711"       # 人在补给城、锚点在猎场 = 专程进城轮
        pilotN.supply_state = SUPPLY_SELL
        evN = []
        _orig_N = pilotN.manager._log_event
        pilotN.manager._log_event = lambda pl, pp, kind, **f: (
            evN.append((kind, f)), _orig_N(pl, pp, kind, **f))[1]
        tN = 200_000
        for _ in range(60):
            tN += 700
            if not pilotN._supply_maintain_equipped(srv, w, pN, tN):
                break
        reps = [f for k, f in evN if k == "repair"]
        check("项链被扫进维护候选并修成（改前基线：0 事件、dura 2000 不动）",
              any(f.get("item") == neck_t.name and f.get("ok") is True
                  and int(f.get("duraAfter", 0)) > int(f.get("duraBefore", 0))
                  for f in reps),
              str([(f.get("item"), f.get("ok"), f.get("duraBefore"),
                    f.get("duraAfter")) for f in reps]))
        check("手镯同样纳入（悦来客栈宽松商人一次修成两件）",
              any(f.get("item") == br_t.name and f.get("ok") is True
                  for f in reps),
              str([f.get("item") for f in reps]))
        check("修的是身上件（where=equipped）且商人=悦来客栈老板",
              all(f.get("where") == "equipped" for f in reps)
              and all(f.get("npc") == "悦来客栈老板" for f in reps),
              str([(f.get("where"), f.get("npc")) for f in reps]))
        check("修完穿回身上、背包无残留",
              pN.equipment[U_NECKLACE] is not None
              and pN.equipment[U_ARMRINGL] is not None
              and not any(int(it.get("makeIndex", 0)) in (970001, 970002)
                          for it in pN.bag),
              f"neck={'有' if pN.equipment[U_NECKLACE] else '无'} "
              f"bag={[it.get('name') for it in pN.bag]}")
        check("流程状态已复位", pilotN.maint_stage == "" and pilotN.maint_slot == -1)

        # ---- 14b. 触发口径不变：首饰低耐久不单独触发专程进城 ----
        sT = FakeSession()
        pT = login(srv, sT, "NeckNoTrip", job=0)
        pT.gold = 200000
        clear_threats(srv, pT)
        check("pT 放盟重3", place(srv, pT, 307, 373, "3"), pT.map.name)
        pT.equipment[0] = None
        pT.equipment[U_WEAPON] = None
        pT.equipment[U_NECKLACE] = {"makeIndex": 970011, "index": neck_t.index,
                                    "durability": 1000, "durabilityMax": 7000,
                                    "name": neck_t.name}
        pilotT = make_offline(srv, pT, minutes=60)
        check("项链 14%（低于进城线 25%）不触发「装备耐久过低」专程补给",
              pilotT._gear_needs_supply(w, pT) is False)
        check("也不触发「腾格子」判定 _equipment_needs_repair",
              pilotT._equipment_needs_repair(w, pT) is False)
        check("进城顺路仍会修它（执行口径含首饰）",
              pilotT._supply_maintain_equipped(srv, w, pT, 300_000) is True
              or pilotT.maint_stage != ""
              or pT.equipment[U_NECKLACE] is None,
              f"stage={pilotT.maint_stage!r} "
              f"neck_on_body={pT.equipment[U_NECKLACE] is not None}")
        # 武器 20% 仍触发（旧行为回归）
        pT.equipment[U_WEAPON] = {"makeIndex": 970012, "index": wtpl.index,
                                  "durability": 1400, "durabilityMax": 7000,
                                  "name": wtpl.name}
        check("武器 20% 仍触发专程补给（旧行为不变）",
              pilotT._gear_needs_supply(w, pT) is True)

        # ---- 14c. 跨门口径：首饰不跨门远征，武器照常跨 ----
        sCk = FakeSession()
        pCk = login(srv, sCk, "NeckNoCross", job=0)
        pCk.gold = 200000
        clear_threats(srv, pCk)
        check("pCk 放盟重3", place(srv, pCk, 307, 373, "3"), pCk.map.name)
        pCk.equipment[0] = None
        pCk.equipment[U_WEAPON] = None
        pCk.equipment[U_NECKLACE] = {"makeIndex": 970021, "index": neck_t.index,
                                     "durability": 1000, "durabilityMax": 7000,
                                     "name": neck_t.name}
        pilotCk = patchable_pilot(srv, pCk)
        # 强制「本图没有能修它的商人」场景（正常盟重3 不成立，桩造）
        pilotCk._supply_repair_npc = lambda *a, **k: None
        pilotCk._map_can_repair = lambda *a, **k: False
        pilotCk._repair_submap_for = lambda *a, **k: "0154"
        pilotCk.set_status = lambda *a, **k: None
        acted = pilotCk._supply_maintain_equipped(srv, w, pCk, 400_000)
        check("首饰件本图无商人 → 不跨门（state 不进 maint_travel）",
              acted is False and pilotCk.supply_state != "maint_travel"
              and not pilotCk.maint_crossed
              and pCk.equipment[U_NECKLACE] is not None,
              f"state={pilotCk.supply_state!r} crossed={pilotCk.maint_crossed}")
        pW2 = login(srv, FakeSession(), "WpnCross", job=0)
        pW2.gold = 200000
        clear_threats(srv, pW2)
        place(srv, pW2, 307, 373, "3")
        pW2.equipment[0] = None
        pW2.equipment[U_NECKLACE] = None
        pW2.equipment[U_WEAPON] = {"makeIndex": 970022, "index": wtpl.index,
                                   "durability": 1000, "durabilityMax": 7000,
                                   "name": wtpl.name}
        pilotW2 = patchable_pilot(srv, pW2)
        pilotW2._supply_repair_npc = lambda *a, **k: None
        pilotW2._map_can_repair = lambda *a, **k: False
        pilotW2._repair_submap_for = lambda *a, **k: "0151"
        pilotW2.set_status = lambda *a, **k: None
        acted = pilotW2._supply_maintain_equipped(srv, w, pW2, 400_000)
        check("武器件本图无商人 → 仍跨门（§296 P2-7 行为不变）",
              acted is True and pilotW2.supply_state == "maint_travel"
              and pilotW2.maint_dest == "0151",
              f"state={pilotW2.supply_state!r} dest={pilotW2.maint_dest!r}")

        # ---- 14d. 就地补给距离口径（#17 第二个缺口：预算 40 格够不到客栈）----
        from pyserver.afk import SUPPLY_REPAIR_NPC_MAX_DIST
        sL = FakeSession()
        pL = login(srv, sL, "NeckLocal", job=0)
        pL.level = 25
        pL.gold = 200000
        clear_threats(srv, pL)
        # 盟重猎场聚落（屠夫 355,329 / 药店老板 361,335）：距悦来客栈 52 格
        check("pL 放盟重3 屠夫旁", place(srv, pL, 357, 330, "3"),
              f"pos=({pL.x},{pL.y})")
        pL.bag.clear()
        pL.equipment[0] = None
        pL.equipment[U_WEAPON] = None
        pL.equipment[U_ARMRINGL] = {"makeIndex": 970031, "index": br_t.index,
                                    "durability": 1500, "durabilityMax": 8000,
                                    "name": br_t.name}
        pilotL = patchable_pilot(srv, pL)
        pilotL.anchor_map = "3"           # 就地补给（不打猎场远征）
        pilotL.supply_state = SUPPLY_SELL
        inn3 = next((n for n in w.npcs_by_map.get("3", ())
                     if n.name == "悦来客栈老板"), None)
        dist_inn = max(abs(pL.x - inn3.x), abs(pL.y - inn3.y))
        check("就地预算 40 格 < 客栈距离（旧缺口成立）",
              pilotL._supply_npc_max_dist(pL) == SUPPLY_SELL_MAX_DIST
              and pilotL._supply_npc_max_dist(pL) < dist_inn,
              f"预算={pilotL._supply_npc_max_dist(pL)} 距离={dist_inn}")
        rn = pilotL._supply_repair_npc(srv, w, pL, pL.equipment[U_ARMRINGL], br_t)
        check("修理商预算 ≥120 格 → 仍找得到悦来客栈老板（手镯）",
              rn is not None and rn.name == "悦来客栈老板"
              and SUPPLY_REPAIR_NPC_MAX_DIST >= dist_inn,
              f"{getattr(rn, 'name', None)} 距离={dist_inn}")
        evL = []
        _orig_L = pilotL.manager._log_event
        pilotL.manager._log_event = lambda pl, pp, kind, **f: (
            evL.append((kind, f)), _orig_L(pl, pp, kind, **f))[1]
        tL = 600_000
        for _ in range(120):
            tL += 700
            pL.map_change_at = 0     # 换图短锁走真实时钟，虚拟时钟要手动放行
            if not pilotL._supply_maintain_equipped(srv, w, pL, tL):
                break
        repL = [f for k, f in evL if k == "repair"]
        check("就地补给轮内手镯真的修上了（dura 1500→↑）",
              any(f.get("ok") is True and int(f.get("duraAfter", 0)) > 1500
                  for f in repL),
              str([(f.get("item"), f.get("ok"), f.get("duraBefore"),
                    f.get("duraAfter")) for f in repL]))
        check("修完穿回身上", pL.equipment[U_ARMRINGL] is not None
              and int(pL.equipment[U_ARMRINGL]["durability"]) > 1500,
              str(pL.equipment[U_ARMRINGL] and
                  pL.equipment[U_ARMRINGL]["durability"]))
        # 卖货口径不受影响（回归旧行为：40 格外没人收就判「太远」）
        check("卖货距离预算仍 40 格（就地轮未被抬升）",
              pilotL._supply_npc_max_dist(pL) == SUPPLY_SELL_MAX_DIST)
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
