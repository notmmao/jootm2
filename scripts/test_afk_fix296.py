#!/usr/bin/env python3
"""离线挂机 2026-12-10 复盘修复专项回归（docs/AFK-FIX-PLAN-20261210.md §296）。

覆盖本轮新增/改动的行为，每条都对应线上三角色复盘里的一条现象：

    P0-2 猎场忠诚   —— 人在计划猎场外（死亡复活/重启 resume）→ 传回猎场怪堆
    P1-3 追击震荡   —— 粘追同一目标；2 分钟无实质逼近 → 拉黑；连续 3 次 → 换区漫游
    P1-5 进图即开打 —— 赶路途中被怪盯上就还手（有窗口上界，不把补给拖成清怪）
    P2-8 稀有保货   —— 货架买不到的装备存仓库；仓满/无仓库 → 保留不卖不丢
    P1-4 法师续航   —— 蓝 keep 36 / 买药封顶 36（断言在 test_afk_supply.py）

用法（务必用 3.10）：
    D:/Python310/python.exe scripts/test_afk_fix296.py
"""
from __future__ import annotations

import dataclasses
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver.afk import (CHASE_BAN_MS, CHASE_FAIL_ROAM, CHASE_GAP_MS,  # noqa: E402
                          CHASE_MAX_CELLS, CHASE_STALL_MS, ROAM_DIST_MAX, ROAM_DIST_MIN,
                          STORAGE_CAP, SUPPLY_GOTO_ANCHOR,
                          SUPPLY_MAINT_RETURN, SUPPLY_MAINT_TRAVEL,
                          NullSession, OfflinePilot, goods_shelf_idx,
                          is_equip_tpl, is_rare_equip, warehouse_npc_on_map)
from pyserver.autopilot import PRESETS, route_for  # noqa: E402
from pyserver.config import load  # noqa: E402
from pyserver.db import Database  # noqa: E402
from pyserver.service import GameService  # noqa: E402
from pyserver.world import Monster  # noqa: E402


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
    cfg = dataclasses.replace(cfg,
                              afk_log_dir=Path(tempfile.mkdtemp()) / "afk-logs")
    db_path = Path(tempfile.mkdtemp()) / "afk-fix296-test.db"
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
    w = srv.world
    for a in list(p.map.actors.values()):
        if isinstance(a, Monster):
            p.map.remove(a.id)
            w.actors.pop(a.id, None)
    for gid in [g for g, gi in w.ground_items.items() if gi.map is p.map]:
        del w.ground_items[gid]


def place(srv, p, x, y, mapname=None):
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


def place_free(srv, p, mapname):
    """在该图上随便找一个可站的空格把角色放过去（子图入口常被 NPC/门占着）。"""
    w = srv.world
    gm = w.get_or_load_map(mapname)
    if gm is None:
        return False
    for y in range(2, min(gm.height, 60)):
        for x in range(2, min(gm.width, 60)):
            if gm.inside(x, y) and gm.can_walk(x, y) and not gm.occupied(x, y):
                return w.change_map(p, gm.name, x, y) is not None
    return False


def make_offline(srv, p, minutes=60):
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


def spawn(srv, p, dx, dy, name="稻草人", hp=50):
    w = srv.world
    t = w.monster_templates.get(name) or next(iter(w.monster_templates.values()))
    m = Monster(id=w.new_id(), name=t.name, x=p.x + dx, y=p.y + dy,
                hp=hp, max_hp=max(hp, t.hp), level=t.level, exp=t.exp,
                race=t.race, race_img=t.raceImg, appr=t.appr, template=t,
                spawn_x=p.x + dx, spawn_y=p.y + dy, spawn_map=p.map)
    w.add_actor(m, p.map)
    return m


def bag_item(w, mi, tpl):
    return {"makeIndex": mi, "index": int(tpl.index), "durability": 100,
            "durabilityMax": 100, "stdMode": int(tpl.stdMode), "shape": 0,
            "name": tpl.name}


def main() -> int:
    results: list[tuple[str, bool, str]] = []

    def check(name, cond, detail=""):
        ok = bool(cond)
        results.append((name, ok, detail))
        print(f"  {'PASS' if ok else 'FAIL'}  {name}"
              + (f" · {detail}" if detail else ""))

    cfg, db, db_path, srv = make_service()
    w = srv.world
    try:
        # ---------------------------------------------------------- P0-2
        print("\n=== P0-2 猎场忠诚（不在计划猎场 → 传回怪堆）===")
        s = FakeSession()
        p = login(srv, s, "Fix296Loyal", job=0)
        p.level = 20
        pilot = make_offline(srv, p)
        place(srv, p, 300, 300, "0")
        clear_threats(srv, p)
        p.hp = p.max_hp = max(200, p.max_hp)
        now = 200_000

        pilot.target_map = ""
        pilot._relocate_off_hunting_ground(srv, w, p, now)
        check("target_map 为空 → 认当前图为猎场", pilot.target_map == "0",
              pilot.target_map)

        pilot.target_map = "3"                     # 计划猎场=盟重省，人在比奇
        pilot.relocate_try_at = 0
        used = pilot._relocate_off_hunting_ground(srv, w, p, now)
        check("人在猎场外 → 本 tick 占用并传送", used is True)
        check("已传回猎场图", p.map.name == "3", p.map.name)
        check("锚点同步到猎场", pilot.anchor_map == "3", pilot.anchor_map)
        check("落地在怪堆旁（图上有怪）",
              any(isinstance(a, Monster) and a.alive for a in p.map.actors.values()))

        # 冷却内不重复传
        place(srv, p, 300, 300, "0")
        pilot.relocate_try_at = now
        check("10 秒冷却内不重复传送",
              pilot._relocate_off_hunting_ground(srv, w, p, now + 1000) is False)
        check("冷却后仍漂在猎场外 → 再次传送",
              pilot._relocate_off_hunting_ground(srv, w, p, now + 20_000) is True
              and p.map.name == "3", p.map.name)

        # 血量不足半不传送（死亡复活 HP=max_hp//10）
        place(srv, p, 300, 300, "0")
        p.hp = max(1, p.max_hp // 10)
        pilot.relocate_try_at = 0
        check("血量 <50% 不传送（交给补给链先回血）",
              pilot._relocate_off_hunting_ground(srv, w, p, now + 40_000) is False
              and p.map.name == "0", p.map.name)
        p.hp = p.max_hp

        # 补给状态不抢方向盘
        place(srv, p, 300, 300, "0")
        pilot.supply_state = SUPPLY_GOTO_ANCHOR
        pilot.relocate_try_at = 0
        pilot.tick(now + 60_000)
        check("补给状态中不触发回迁（状态机自己走门链）", p.map.name == "0",
              p.map.name)
        pilot.supply_state = ""

        # ---------------------------------------------------------- P1-3
        print("\n=== P1-3 追击震荡（粘追 / 无望拉黑 / 换区漫游）===")
        place(srv, p, 300, 300, "0")
        clear_threats(srv, p)
        cfg_p = pilot.adjust_cfg(PRESETS[pilot.preset])
        route = route_for(p.level)
        t0 = 500_000
        pilot.chase_target_id = pilot.chase_since = pilot.chase_seen_at = 0
        pilot.chase_fails = pilot.chase_fails_at = 0
        pilot.roam_until = 0

        # §298 P1：远追上界 30 格，A 必须在界内（40 格那只由下面的专项断言覆盖）
        far_a = spawn(srv, p, 28, 0)
        far_b = spawn(srv, p, 0, 20)          # 比 A 近一半
        got = pilot._nearest_monster(w, p, cfg_p, t0, route)
        check("首次远追选中最近的一只", got is not None and got.id == far_b.id,
              getattr(got, "name", "None"))
        t1 = t0 + 1000
        got2 = pilot._nearest_monster(w, p, cfg_p, t1, route)
        check("粘追：更近的怪出现也不换人",
              got2 is not None and got2.id == pilot.chase_target_id,
              f"{getattr(got2, 'id', None)} vs {pilot.chase_target_id}")

        # 每拍都进远追链路（真实运行每 100ms 一次），持续 CHASE_STALL_MS
        # 仍没拉近 → 判无望。⚠️ 不能一次跳 2 分钟：中断超过 CHASE_GAP_MS 会
        # 被当成「刚打完怪」，观察窗作废重选（那正是防误拉黑的设计）。
        t2, got3 = t1, got2
        while t2 - t1 < CHASE_STALL_MS + 1000:
            t2 += 1000
            got3 = pilot._nearest_monster(w, p, cfg_p, t2, route)
            if got3 is None:
                break
        check("无实质逼近 → 放弃该目标", got3 is None)
        check("该怪被拉黑 CHASE_BAN_MS",
              pilot.unreachable.get(far_b.id, 0) >= t2 + CHASE_BAN_MS - 1,
              str(pilot.unreachable.get(far_b.id, 0) - t2))
        check("记了一次追击失败", pilot.chase_fails == 1, str(pilot.chase_fails))

        # 下一拍重选：被拉黑的怪不再入选
        t3 = t2 + 1000
        got4 = pilot._nearest_monster(w, p, cfg_p, t3, route)
        check("拉黑后重选另一只",
              got4 is not None and got4.id == far_a.id,
              f"{getattr(got4, 'id', None)}")

        # 连续失败达上限 → 换区漫游
        pilot.chase_fails = CHASE_FAIL_ROAM - 1
        pilot.chase_fails_at = t3
        t4, got5 = t3, got4
        while t4 - t3 < CHASE_STALL_MS + 1000:
            t4 += 1000
            got5 = pilot._nearest_monster(w, p, cfg_p, t4, route)
            if got5 is None:
                break
        check("连续无望达上限 → 开启漫游换区", pilot.roam_until > t4,
              str(pilot.roam_until - t4))
        rd = max(abs(pilot.roam_x - p.x), abs(pilot.roam_y - p.y))
        check("漫游点落在 45~70 格环带附近",
              ROAM_DIST_MIN - 4 <= rd <= ROAM_DIST_MAX + 4, str(rd))

        # 漫游中视野内出现可打怪 → 立刻收工
        near = spawn(srv, p, 1, 0)
        check("视野内有怪 → 漫游让位给战斗",
              pilot._roam_tick(srv, w, p, cfg_p, t4 + 100) is False
              and pilot.roam_until == 0)
        p.map.remove(near.id)
        w.actors.pop(near.id, None)

        # 漫游无怪 → 自己走
        pilot.roam_until = t4 + 100_000
        pilot.roam_x, pilot.roam_y = p.x + 30, p.y
        check("漫游无怪 → 本 tick 由漫游占用", pilot._roam_tick(srv, w, p, cfg_p,
                                                                t4 + 200) is True)

        # §298 P1：6~8 分钟重生空窗里「最近怪」可能在半张图外，远追 >30 格
        # 不再一路拔河（线上 chase_ban dist=151），直接换区等补刷。
        clear_threats(srv, p)
        pilot.chase_target_id = 0
        pilot.roam_until = 0
        spawn(srv, p, CHASE_MAX_CELLS + 30, 0)
        t_far = t4 + 100_000
        got_far = pilot._nearest_monster(w, p, cfg_p, t_far, route)
        check("§298 P1 超过30格不追、直接换区",
              got_far is None and pilot.chase_target_id == 0
              and pilot.roam_until > t_far,
              f"got={getattr(got_far, 'id', None)} roam={pilot.roam_until - t_far}")

        # ---------------------------------------------------------- P1-5
        print("\n=== P1-5 赶路被围殴 → 还手（有窗口上界）===")
        place(srv, p, 300, 300, "0")
        clear_threats(srv, p)
        pilot.supply_state = SUPPLY_GOTO_ANCHOR
        pilot.supply_leg_try = 0
        pilot.supply_defend_until = 0
        pilot.supply_defend_windows = 0
        t5 = 900_000
        check("没被盯上 → 不打断赶路",
              pilot._defend_under_attack(srv, w, p, t5) is False)
        attacker = spawn(srv, p, 1, 0)
        attacker.target_id = p.id
        check("被怪锁定 → 开窗还手",
              pilot._defend_under_attack(srv, w, p, t5 + 100) is True)
        check("窗口计数 +1", pilot.supply_defend_windows == 1,
              str(pilot.supply_defend_windows))
        pilot.supply_defend_windows = 3
        pilot.supply_defend_until = 0
        check("窗口用尽 → 不再为还手停步（防打不死的怪无限清）",
              pilot._defend_under_attack(srv, w, p, t5 + 200_000) is False)
        p.map.remove(attacker.id)
        w.actors.pop(attacker.id, None)
        pilot.supply_state = ""

        # ---------------------------------------------------------- P2-8
        print("\n=== P2-8 稀有装备保货（存仓库 / 仓满保留）===")
        shelf = goods_shelf_idx(w)
        rare_tpl = next((t for t in w.item_templates.values()
                         if is_equip_tpl(t) and int(t.index) not in shelf), None)
        shelf_tpl = next((t for t in w.item_templates.values()
                          if is_equip_tpl(t) and int(t.index) in shelf), None)
        junk_tpl = next((t for t in w.item_templates.values()
                         if int(t.stdMode) == 42), None)
        check("找到稀有装备模板", rare_tpl is not None,
              getattr(rare_tpl, "name", ""))
        check("货架有售的装备 → 不算稀有",
              shelf_tpl is not None and is_rare_equip(w, shelf_tpl) is False,
              getattr(shelf_tpl, "name", ""))
        check("stdMode 42 材料 → 永远不算稀有（照卖）",
              junk_tpl is not None and is_rare_equip(w, junk_tpl) is False,
              getattr(junk_tpl, "name", ""))

        npc = warehouse_npc_on_map(w, "0", 301, 257)
        check("比奇有仓库 NPC 且取最近", npc is not None, getattr(npc, "name", ""))
        far_npc = warehouse_npc_on_map(w, "0", 600, 600)
        check("仓库按距离选（不是列表第一个）",
              far_npc is not None and far_npc is not npc,
              f"{getattr(far_npc, 'name', '')} vs {getattr(npc, 'name', '')}")

        place(srv, p, npc.x + 1, npc.y + 1, "0")
        clear_threats(srv, p)
        pilot.supply_state = "sell"
        pilot.supply_last_act_at = 0
        pilot.supply_store_skipped.clear()
        pilot.supply_store_block_until = 0
        p.bag.clear()
        p.storage.clear()
        it = bag_item(w, 9001, rare_tpl)
        p.bag.append(it)
        t6 = 1_200_000
        pilot._supply_store(srv, w, p, t6)
        check("稀有装备已存进仓库", any(int(x.get("makeIndex", 0)) == 9001
                                        for x in p.storage), str(len(p.storage)))
        check("背包里已移除", p.bag_item(9001) is None)

        # 仓满 → 保留不卖不丢
        p.bag.clear()
        p.storage.clear()
        for i in range(STORAGE_CAP):
            p.storage.append({"makeIndex": 7000 + i, "index": 1})
        it2 = bag_item(w, 9002, rare_tpl)
        p.bag.append(it2)
        pilot.supply_store_skipped.clear()
        pilot.supply_store_block_until = 0
        pilot.supply_last_act_at = 0
        used = pilot._supply_store(srv, w, p, t6 + 10_000)
        check("仓满 → 不存（保留）", used is False)
        check("稀有货仍在背包", p.bag_item(9002) is not None)
        check("标记本轮不再重试", 9002 in pilot.supply_store_skipped)
        check("存货进入冷却（防每轮白跑）",
              pilot.supply_store_block_until > t6 + 10_000)

        # 卖货链路不得把稀有货当杂物卖掉（仓满 + 冷却中 = 只能保留）
        pilot.anchor_map = "3"            # 专程进城口径（人在比奇 ≠ 锚点图）
        pilot.supply_gear_trip = False
        pilot.supply_unsellable.clear()
        pilot.maint_stage = ""
        pilot._supply_sell(srv, w, p, t6 + 20_000)
        check("卖货链路不碰稀有装备", p.bag_item(9002) is not None,
              str([x.get("name") for x in p.bag]))
        check("稀有货不进 unsellable（否则会被当垃圾丢）",
              9002 not in pilot.supply_unsellable)
        pilot.supply_state = ""

        # ---------------------------------------------------------- P2-7
        print("\n=== P2-7 跨门修理（本图修不了 → 进门去子图）===")
        place(srv, p, 300, 300, "0")
        clear_threats(srv, p)
        pilot.maint_crossed = False
        pilot.maint_dest = ""
        pilot.maint_stage = ""
        pilot.supply_state = "sell"
        t7 = 1_500_000

        jewel_tpl = next((t for t in w.item_templates.values()
                          if int(t.stdMode) in (19, 20, 21, 22, 23, 24, 26)), None)
        weapon_tpl = next((t for t in w.item_templates.values()
                           if int(t.stdMode) == 5), None)
        check("找到首饰/武器模板", jewel_tpl is not None and weapon_tpl is not None,
              f"{getattr(jewel_tpl, 'name', '')}/{getattr(weapon_tpl, 'name', '')}")
        jewel = bag_item(w, 9101, jewel_tpl)
        jewel["durability"] = 1
        weapon = bag_item(w, 9102, weapon_tpl)
        weapon["durability"] = 1

        check("比奇本图修不了首饰（严格商人不经营 19~26）",
              pilot._map_can_repair(srv, w, p, jewel, jewel_tpl) is False)
        check("比奇本图能修武器 → 不该跨门",
              pilot._map_can_repair(srv, w, p, weapon, weapon_tpl) is True)
        check("武器不触发跨门",
              pilot._try_cross_repair(srv, w, p, weapon, weapon_tpl, t7) is False)

        used = pilot._try_cross_repair(srv, w, p, jewel, jewel_tpl, t7)
        check("首饰触发跨门修理", used is True)
        check("切到 maint_travel 状态",
              pilot.supply_state == SUPPLY_MAINT_TRAVEL, pilot.supply_state)
        check("目标子图在 2 段门内且真实存在",
              pilot.maint_dest and pilot.maint_dest != "0"
              and w.get_or_load_map(pilot.maint_dest) is not None,
              pilot.maint_dest)
        check("本轮只跨一次门",
              pilot._try_cross_repair(srv, w, p, jewel, jewel_tpl, t7 + 100) is False)

        # soft 跨图走不通 → 不判整轮补给失败
        fails_before = pilot.supply_fails
        ok = pilot._supply_cross_map(srv, w, p, t7 + 200, "不存在的图999", soft=True)
        check("soft 跨图走不通 → 返回 False 且标记放弃",
              ok is False and pilot.supply_cross_gave_up is True)
        check("不累计补给失败（不会因此停挂）",
              pilot.supply_fails == fails_before, str(pilot.supply_fails))
        pilot._abandon_cross_repair(srv, w, p, t7 + 300, "测试")
        check("放弃跨门 → 回补给城 + gear 长冷却",
              pilot.supply_state == SUPPLY_MAINT_RETURN
              and pilot.gear_retry_until > t7 + 300, pilot.supply_state)

        # 修完人在子图 → 不许直接 BUY（子图零货源）
        moved = place_free(srv, p, "0105")
        check("已站进子图 0105", moved and p.map.name == "0105", p.map.name)
        pilot.supply_state = "sell"
        pilot.supply_town_frozen = "0"
        pilot.maint_crossed = True
        p.bag.clear()
        pilot.supply_unsellable.clear()
        pilot.supply_repaired.clear()
        pilot._supply_sell(srv, w, p, t7 + 1000)
        check("子图里修完 → 先回补给城再买药",
              pilot.supply_state == SUPPLY_MAINT_RETURN, pilot.supply_state)
        pilot.supply_state = ""

        # ---------------------------------------------------------- §297
        print("\n=== §297 回猎场图即结束补给（不再精确回锚点坐标）===")
        place(srv, p, 300, 300, "0")
        clear_threats(srv, p)
        pilot.supply_state = SUPPLY_GOTO_ANCHOR
        pilot.anchor_map = "0"
        pilot.anchor_x, pilot.anchor_y = 8, 6      # 故意设成远处坐标
        pilot.supply_since = t7 + 1000
        pilot.supply_route = []
        pilot.supply_leg_try = 0
        pilot._supply_tick_frame(srv, w, p, cfg_p, t7 + 1100)
        # §298 P2：仍不走向远处锚点坐标，但门点/原地离怪 >25 格时会换到
        # 怪堆中心——位置上不再要求「原地不动」。
        check("同图：到图即结束，不走向远处锚点坐标",
              pilot.supply_state == "" and (p.x, p.y) != (8, 6),
              f"state={pilot.supply_state} pos=({p.x},{p.y})")

        # §298 P2 专项：门点离最近活怪超过 25 格 → 进图立刻挪到怪堆中心
        clear_threats(srv, p)
        place(srv, p, 300, 300, "0")
        for dx, dy in ((0, 0), (2, 0), (0, 2), (2, 2)):
            spawn(srv, p, 40 + dx, 40 + dy)
        old = (p.x, p.y)
        pilot._supply_land_in_hunting_ground(w, p, t7 + 2000)
        near_dist = min(max(abs(a.x - p.x), abs(a.y - p.y))
                        for a in p.map.actors.values()
                        if isinstance(a, Monster) and a.alive and a.master_id < 0)
        check("§298 P2 落点远离怪堆 → 传送到怪堆中心",
              (p.x, p.y) != old and near_dist <= 25,
              f"{old} → ({p.x},{p.y}) nearest={near_dist}")

        moved = place_free(srv, p, "0102")
        check("已站进 0102", moved and p.map.name == "0102", p.map.name)
        pilot.supply_state = SUPPLY_GOTO_ANCHOR
        pilot.anchor_map = "0102"
        pilot.anchor_x, pilot.anchor_y = 8, 6
        pilot.supply_since = t7 + 2000
        pilot.supply_route = []
        pilot._supply_tick_frame(srv, w, p, cfg_p, t7 + 2100)
        check("跨图落点即结束（不要求精确到 8,6）",
              pilot.supply_state == "" and p.map.name == "0102",
              f"state={pilot.supply_state} pos=({p.x},{p.y})")
        pilot.supply_state = ""

    finally:
        try:
            db.close()
        except Exception:
            pass

    bad = [r for r in results if not r[1]]
    print("\n" + "=" * 60)
    print(f"结果: {len(results) - len(bad)} PASS / {len(bad)} FAIL")
    for name, _ok, detail in bad:
        print(f"  FAIL {name} · {detail}")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
