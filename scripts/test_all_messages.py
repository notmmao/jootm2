#!/usr/bin/env python3
"""全 46 种 WebSocket 消息的 handler 覆盖测试（离线，零第三方依赖）。

目的：防止「消息类型注册了、handler 从没被执行过」这类假完成。
构造一个带真实 gamedata 的临时世界与两个在线角色，逐条直接调用每个
handler，捕获任何异常，并核对关键消息的响应类型。

用法：
    python scripts/test_all_messages.py
    python scripts/test_all_messages.py --live 8081   # 追加真实 WS 链路冒烟
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from pyserver.config import load  # noqa: E402
from pyserver.db import Database  # noqa: E402
from pyserver.service import ALL_TYPES, MIGRATED_TYPES, PENDING_TYPES  # noqa: E402
from pyserver.service import GameService  # noqa: E402
from pyserver.world import Monster, Player  # noqa: E402
from smoke_ws import WS  # noqa: E402


class FakeSession:
    def __init__(self):
        self.messages: list[dict] = []
        self.account_id = 0
        self.player_name = ""
        self.closed = False

    def send_json(self, obj: dict) -> None:
        self.messages.append(obj)

    def send_text(self, text: str) -> None:
        self.messages.append(json.loads(text))

    def close(self) -> None:
        self.closed = True

    def drain(self) -> list[str]:
        out = [m.get("type", "?") for m in self.messages]
        self.messages.clear()
        return out


def build_world():
    cfg = load()
    db_path = ROOT / "data" / "jootm2-allmsg-test.db"
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(db_path) + suffix)
        if p.exists():
            p.unlink()
    db = Database(db_path)
    db.seed_game_data(cfg.mud2_dir)
    service = GameService(cfg, db)
    return cfg, db, db_path, service


def prepare(service: GameService):
    """登录两个角色，返回一个会话、玩家、同伴、怪物、NPC 与装备/消耗品索引。"""
    s1, s2 = FakeSession(), FakeSession()
    tag = str(int(time.time()) % 100000)
    for sess, name in ((s1, "A" + tag), (s2, "B" + tag)):
        for msg in ({"type": "register", "username": name, "password": "test12345"},
                    {"type": "login", "username": name, "password": "test12345"},
                    {"type": "createCharacter", "name": name, "sex": 0,
                     "hair": 1, "job": 0},
                    {"type": "enterGame", "name": name},
                    {"type": "noticeOk", "name": name}):
            service.on_message(sess, json.dumps(msg, ensure_ascii=False))
    p = service.find_by_session(s1)
    mate = service.find_by_session(s2)
    assert p is not None and mate is not None, "登录链路失败"

    w = service.world
    # 保证同伴在同一地图且能互相找到（交易面对面口径：正前方相邻 1 格互指）
    mate.x, mate.y = p.x + 1, p.y
    p.dir, mate.dir = 2, 6
    monster = next((a for a in w.actors.values()
                    if isinstance(a, Monster) and a.alive), None)
    if monster is not None:
        monster.x, monster.y = p.x + 1, p.y + 1
    npc = next((n for n in w.npcs.values() if n.map is p.map), None)
    if npc is None:
        npc = next(iter(w.npcs.values()))
        npc.map = p.map
    npc.x, npc.y = p.x, p.y

    equip = next((t for t in w.item_templates.values()
                  if t.stdMode == 5 and t.weight < 20), None)
    consumable = next((t for t in w.item_templates.values()
                       if 0 <= t.stdMode <= 2 and (t.acMin > 0 or t.macMin > 0)), None)
    equip_inst = w.new_item_instance(equip) if equip is not None else None
    consumable_inst = w.new_item_instance(consumable) if consumable is not None else None
    if equip_inst is not None:
        p.bag.append(equip_inst)
    if consumable_inst is not None:
        p.bag.append(consumable_inst)
    p.gold = 100000
    p.mp = p.max_mp = 9999
    p.hp = p.max_hp = 9999
    # 学会全部技能以覆盖 castMagic 的所有分支
    for mid in w.magic_templates:
        p.skills[mid] = {"level": 0, "train": 0, "key": 0}
    # 护身符 / 毒药粉夹具：原版 6（施毒术）要毒药粉、13~19 要护身符，而且只认
    # **已装备**的 U_ARMRINGL(5) / U_BUJUK(9) 槽（Magic.pas:81-144 CheckAmulet）。
    # 不给夹具，这些分支只会走到「没有护身符。」就返回，等于没测到伤害/时长。
    from pyserver.util import U_ARMRINGL, U_BUJUK
    amulet = next((t for t in w.item_templates.values()
                   if t.stdMode == 25 and t.shape == 5), None)
    if amulet is not None:
        p.equipment[U_ARMRINGL] = w.new_item_instance(amulet, 5000)
    powder = next((t for t in w.item_templates.values()
                   if t.stdMode == 25 and t.shape <= 2), None)
    if powder is not None:
        p.equipment[U_BUJUK] = w.new_item_instance(powder, 5000)

    equip_mi = int(equip_inst["makeIndex"]) if equip_inst is not None else 0
    consumable_mi = (int(consumable_inst["makeIndex"])
                     if consumable_inst is not None else equip_mi)
    return s1, s2, p, mate, monster, npc, equip_mi, consumable_mi


def messages_for(p, mate, monster, npc, equip_mi, consumable_mi) -> dict[str, dict]:
    tid = monster.id if monster is not None else -1
    npc_id = npc.id if npc is not None else -1
    return {
        "ping": {"type": "ping"},
        "register": {"type": "register", "username": "x", "password": "y"},
        "login": {"type": "login", "username": "x", "password": "y"},
        "listCharacters": {"type": "listCharacters"},
        "createCharacter": {"type": "createCharacter", "name": "ZZZ", "job": 1},
        "deleteCharacter": {"type": "deleteCharacter", "name": "ZZZ"},
        "enterGame": {"type": "enterGame", "name": p.name},
        "noticeOk": {"type": "noticeOk", "name": p.name},
        "move": {"type": "move", "dir": 2},
        "say": {"type": "say", "text": "全消息覆盖测试"},
        "attack": {"type": "attack", "targetId": tid},
        "dirAttack": {"type": "dirAttack", "dir": 2},
        "castMagic": {"type": "castMagic", "magicId": 2, "targetX": p.x,
                      "targetY": p.y, "targetId": -1},
        "magicKeyChange": {"type": "magicKeyChange", "magicId": 2, "key": 1},
        "pickup": {"type": "pickup", "itemId": -1},
        "useItem": {"type": "useItem", "makeIndex": consumable_mi},
        "takeOnItem": {"type": "takeOnItem", "makeIndex": equip_mi, "slot": 1},
        "takeOffItem": {"type": "takeOffItem", "slot": 1, "makeIndex": equip_mi},
        "quickSlot": {"type": "quickSlot", "slot": 0, "makeIndex": consumable_mi},
        "drop": {"type": "drop", "makeIndex": equip_mi},
        "dropGold": {"type": "dropGold", "gold": 1},
        "moveItem": {"type": "moveItem", "makeIndex": equip_mi,
                     "targetIndex": consumable_mi},
        "npcTalk": {"type": "npcTalk", "npcId": npc_id},
        "npcSelect": {"type": "npcSelect", "npcId": npc_id, "value": "@main"},
        "buyItem": {"type": "buyItem", "npcId": npc_id, "index": 0, "count": 1},
        "sellItem": {"type": "sellItem", "npcId": npc_id, "makeIndex": -1},
        "querySellPrice": {"type": "querySellPrice", "npcId": npc_id, "makeIndex": -1},
        "queryRepairCost": {"type": "queryRepairCost", "npcId": npc_id,
                            "makeIndex": -1, "mode": "repair"},
        "repairItem": {"type": "repairItem", "npcId": npc_id,
                       "makeIndex": -1, "mode": "repair"},
        "createGuild": {"type": "createGuild", "name": "测试行会"},
        "joinGuild": {"type": "joinGuild", "name": "测试行会"},
        "guildInfo": {"type": "guildInfo"},
        "guildChat": {"type": "guildChat", "text": "行会频道"},
        "siege": {"type": "siege"},
        "guildWar": {"type": "guildWar", "name": "不存在"},
        "guildAlly": {"type": "guildAlly", "name": "不存在"},
        "leaveGuild": {"type": "leaveGuild"},
        "partyInvite": {"type": "partyInvite", "name": mate.name},
        "partyAccept": {"type": "partyAccept"},
        "partyReject": {"type": "partyReject"},
        "partyInfo": {"type": "partyInfo"},
        "partyChat": {"type": "partyChat", "text": "队伍频道"},
        "partyLeave": {"type": "partyLeave"},
        "storageOpen": {"type": "storageOpen"},
        "storageStore": {"type": "storageStore", "makeIndex": equip_mi},
        "storageTake": {"type": "storageTake", "makeIndex": equip_mi},
        "tradeRequest": {"type": "tradeRequest", "name": mate.name},
        "tradeAccept": {"type": "tradeAccept"},
        "tradeAddItem": {"type": "tradeAddItem", "makeIndex": consumable_mi},
        "tradeAddGold": {"type": "tradeAddGold", "amount": 10},
        "tradeSetGold": {"type": "tradeSetGold", "amount": 0},
        "tradeRemoveItem": {"type": "tradeRemoveItem", "makeIndex": consumable_mi},
        "tradeReject": {"type": "tradeReject"},
        "tradeConfirm": {"type": "tradeConfirm"},
        "tradeCancel": {"type": "tradeCancel"},
        "butch": {"type": "butch", "actorId": -1, "x": p.x, "y": p.y, "dir": 0},
        # GM 大地图看人 / 在线列表传送（p 非 GM 时服务端按负例拒绝，不抛异常）
        "gmMapPlayers": {"type": "gmMapPlayers"},
        "gmTeleportTo": {"type": "gmTeleportTo", "name": mate.name},
        "autopilot": {"type": "autopilot", "action": "status"},
        "backToSelect": {"type": "backToSelect"},
        "logout": {"type": "logout"},
    }


def check(name: str, cond: bool, results: list[tuple[str, bool]]) -> None:
    results.append((name, bool(cond)))


def run_success_paths() -> int:
    """用独立世界验证关键功能真的生效（不只是没抛异常）。"""
    cfg, db, db_path, service = build_world()
    results: list[tuple[str, bool]] = []
    try:
        s1, s2, p, mate, monster, npc, eq_mi, con_mi = prepare(service)
        w = service.world
        h = service._handlers
        p.level = 50
        p.recompute(w)
        p.hp = 1

        # 穿戴 / 卸下
        s1.messages.clear()
        h["takeOnItem"](s1, {"type": "takeOnItem", "makeIndex": eq_mi, "slot": 1})
        check("穿戴武器进入 U_WEAPON 槽", p.equipment[1] is not None, results)
        check("穿戴后下发 bagUpdate",
              any(m.get("type") == "bagUpdate" for m in s1.messages), results)
        s1.messages.clear()
        h["takeOffItem"](s1, {"type": "takeOffItem", "slot": 1, "makeIndex": eq_mi})
        check("卸下后槽位清空且物品回背包",
              p.equipment[1] is None and p.bag_item(eq_mi) is not None, results)

        # 消耗品
        s1.messages.clear()
        h["useItem"](s1, {"type": "useItem", "makeIndex": con_mi})
        check("消耗品使用后离开背包", p.bag_item(con_mi) is None, results)
        # 原版药水不即时回血：AC 写入回血池 m_nIncHealth，由 regen tick 慢慢消耗
        check("消耗品写入回血池", p.inc_health > 0, results)

        # 技能书：原版 TPlayObject.ReadBook 加入 m_MagicList 后立刻 SendAddMagic
        # （SM_ADDMAGIC），本项目对应 stats.skills 全量快照——缺这条消息就会出现
        # 「书用掉了、技能栏没技能、重登才看到」。
        book_t, book_mt = None, None
        for t in w.item_templates.values():
            if t.stdMode != 4:
                continue
            mt = next((m for m in w.magic_templates.values() if m.name == t.name), None)
            if mt is None or (mt.job not in (99, p.job)):
                continue
            if p.level < (mt.needLevel[0] if mt.needLevel else 0):
                continue
            book_t, book_mt = t, mt
            break
        if book_t is not None:
            p.skills.pop(book_mt.magId, None)      # 先遗忘，制造「未学」状态
            book_inst = w.new_item_instance(book_t)
            p.bag.append(book_inst)
            book_mi = int(book_inst["makeIndex"])
            s1.messages.clear()
            h["useItem"](s1, {"type": "useItem", "makeIndex": book_mi})
            check("技能书学习后进入技能列表", book_mt.magId in p.skills, results)
            check("技能书学习后书本离开背包", p.bag_item(book_mi) is None, results)
            check("技能书学习后下发 stats.skills（原版 SM_ADDMAGIC）",
                  any(m.get("type") == "stats"
                      and str(book_mt.magId) in (m.get("skills") or {})
                      for m in s1.messages), results)
        else:
            check("找到可学的技能书模板", False, results)

        # 被动技能修炼（原版 ObjBase.pas:22283-22312）：基本剑术每次物理命中
        # +Random(3)+1 点；攻杀剑术只在 bo21（攻杀/烈火发动）那一击加点。
        if monster is not None:
            monster.x, monster.y = p.x + 1, p.y
            monster.hp = monster.max_hp = 999999
            monster.template.speed = 1        # 敏捷 1 → 近战必中，排除随机 miss 干扰
            p.skills[3] = {"level": 0, "train": 0, "key": 0}
            p.skills[7] = {"level": 0, "train": 0, "key": 0}
            p.fire_hit_on = False
            p.power_hit_count, p.power_hit_point = 1, 0   # 下一击必发动攻杀
            s1.messages.clear()
            h["attack"](s1, {"type": "attack", "targetId": monster.id})
            check("基本剑术命中后累积修炼点",
                  p.skills[3]["train"] in (1, 2, 3), results)
            check("攻杀剑术在攻杀发动时累积修炼点",
                  p.skills[7]["train"] in (1, 2, 3), results)

            t7_before = p.skills[7]["train"]
            p.power_hit_count, p.power_hit_point = 99, -1  # 本次不发动攻杀
            s1.messages.clear()
            h["attack"](s1, {"type": "attack", "targetId": monster.id})
            check("未发动攻杀时不加攻杀修炼点",
                  p.skills[7]["train"] == t7_before, results)

            # 练满点数 → 升级 + 下发 skills（原版 CheckMagicLevelup）
            t3 = w.magic_templates[3]
            p.skills[3] = {"level": 1, "train": t3.maxTrain[1] - 1, "key": 0}
            p.power_hit_count, p.power_hit_point = 99, -1
            s1.messages.clear()
            h["attack"](s1, {"type": "attack", "targetId": monster.id})
            check("修炼点到位后技能升级", p.skills[3]["level"] == 2, results)
            check("技能升级后下发 stats.skills",
                  any(m.get("type") == "stats"
                      and (m.get("skills") or {}).get("3", {}).get("level") == 2
                      for m in s1.messages), results)

            # TrainLevel 门槛：人物等级低于 needLevel[0] 时命中不加点（基本剑术 7 级）
            saved_lv = p.level
            p.level = 1
            p.skills[3] = {"level": 0, "train": 0, "key": 0}
            p.power_hit_count, p.power_hit_point = 99, -1
            h["attack"](s1, {"type": "attack", "targetId": monster.id})
            check("人物等级不足 TrainLevel 时不加点",
                  p.skills[3]["train"] == 0, results)
            p.level = saved_lv

        # 快捷键：原版 ClientChangeMagicKey 不校验技能类型，被动技能也能绑键
        s1.messages.clear()
        h["magicKeyChange"](s1, {"type": "magicKeyChange", "magicId": 7, "key": 3})
        check("被动技能（攻杀）可以设置快捷键", p.skills[7]["key"] == 3, results)
        check("设置快捷键后下发 skills",
              any(m.get("type") == "stats" and "skills" in m for m in s1.messages),
              results)
        h["magicKeyChange"](s1, {"type": "magicKeyChange", "magicId": 7, "key": 0})

        # 丢弃 → 走上落点格 → 拾取（玩家丢弃走 GetDropPosition 半径 1 散射，
        # 脚下格被自己占，物品必落邻格；拾取要求站在物品格上，ObjBase.pas:1696）
        s1.messages.clear()
        h["drop"](s1, {"type": "drop", "makeIndex": eq_mi})
        ground = [g for g in w.ground_items.values() if g.item is not None]
        check("丢弃生成地面物品", len(ground) > 0, results)
        if ground:
            gi = ground[0]
            check("丢弃不落脚下格（原版散射，2026-11-30 对齐）",
                  (gi.x, gi.y) != (p.x, p.y)
                  and max(abs(gi.x - p.x), abs(gi.y - p.y)) == 1, results)
            old_x, old_y = p.x, p.y
            p.x, p.y = gi.x, gi.y      # 走上落点格
            s1.messages.clear()
            h["pickup"](s1, {"type": "pickup", "itemId": gi.id})
            check("拾取后物品回背包且地面项消失",
                  gi.id not in w.ground_items and p.bag_item(eq_mi) is not None, results)
            p.x, p.y = old_x, old_y    # 归位：后续交易/组队段依赖 p↔mate 的相对站位

        # 购买：原版 TMerchant.ClientBuyItem 只在 m_GoodsList（[goods] 货单）
        # 里找商品，货单外的 StdItems 模板一律不能买。
        buy_npc = next((n for n in w.npcs.values() if w.goods(n)), None)
        if buy_npc is not None:
            buy_goods = w.goods(buy_npc)
            target = min(buy_goods, key=lambda g: g["price"])
            p.gold = max(p.gold, target["price"] + 100)
            gold_before, bag_before = p.gold, len(p.bag)
            h["buyItem"](s1, {"type": "buyItem", "npcId": buy_npc.id,
                              "index": target["index"], "count": 1})
            check("购买货单内商品扣金币并生成物品",
                  p.gold < gold_before and len(p.bag) > bag_before, results)
            outside = next((i for i in w.item_templates
                            if all(g["index"] != i for g in buy_goods)), None)
            if outside is not None:
                g0 = p.gold
                h["buyItem"](s1, {"type": "buyItem", "npcId": buy_npc.id,
                                  "index": outside, "count": 1})
                check("货单外物品不可购买", p.gold == g0, results)

        # NPC 对话
        s1.messages.clear()
        h["npcTalk"](s1, {"type": "npcTalk", "npcId": npc.id})
        check("NPC 脚本返回 npcSay",
              any(m.get("type") == "npcSay" for m in s1.messages), results)

        # 商店价格：M2 [goods] 第二列是库存，价格应为 StdItems.Price × 脚本头 % 倍率，
        # 不能像 Java 版那样把库存 10 当单价（用户反馈「所有商店都是 10 块钱」）。
        merchant = next((n for n in w.npcs.values() if w.goods(n)), None)
        if merchant is not None:
            merchant.x, merchant.y = p.x, p.y
            s1.messages.clear()
            h["npcSelect"](s1, {"type": "npcSelect", "npcId": merchant.id, "value": "@buy"})
            say = next((m for m in s1.messages if m.get("type") == "npcSay"), None)
            goods = (say or {}).get("goods") or []
            prices = [g["price"] for g in goods]
            check("商店返回多种价格，不再是清一色 10",
                  len(goods) > 0 and len(set(prices)) > 1 and max(prices) > 100,
                  results)
            if goods:
                t0 = w.item_templates.get(goods[0]["index"])
                from pyserver.util import delphi_round
                rate = merchant.script.price_rate or 100
                want = max(1, delphi_round(delphi_round(t0.price * 1.1) / 100 * rate))
                check("首个商品价格 = Round(Round(Price*1.1)/100*%倍率)",
                      t0 is not None and goods[0]["price"] == want,
                      results)

        # 行会 / 组队 / 仓库
        h["createGuild"](s1, {"type": "createGuild", "name": "验收行会"})
        check("创建行会成功", w.guild_of(p.name) is not None, results)
        h["partyInvite"](s1, {"type": "partyInvite", "name": mate.name})
        h["partyAccept"](s2, {"type": "partyAccept"})   # 原版邀请须对方确认
        check("组队成功", w.party_of(p.id) is not None and w.party_of(mate.id) is not None,
              results)
        h["storageStore"](s1, {"type": "storageStore", "makeIndex": eq_mi})
        stored = len(p.storage) > 0
        h["storageTake"](s1, {"type": "storageTake", "makeIndex": eq_mi})
        check("仓库存/取闭环", stored and len(p.storage) == 0, results)

        # 交易完整闭环（双方 session 都参与）
        h["tradeRequest"](s1, {"type": "tradeRequest", "name": mate.name})
        h["tradeAccept"](s2, {"type": "tradeAccept"})
        check("交易会话建立", p.id in w.trades, results)
        if p.id in w.trades:
            s1.messages.clear()
            s2.messages.clear()
            h["tradeAddItem"](s1, {"type": "tradeAddItem", "makeIndex": con_mi})
            h["tradeConfirm"](s2, {"type": "tradeConfirm"})
            h["tradeConfirm"](s1, {"type": "tradeConfirm"})
            check("双方确认后交易完成",
                  any(m.get("text") == "交易完成。" for m in s1.messages), results)
            check("交易结束后会话清理", p.id not in w.trades, results)

        # 战斗：反复攻击直到命中
        if monster is not None:
            hp0 = monster.hp
            for _ in range(30):
                if monster.hp < hp0 or not monster.alive:
                    break
                monster.x, monster.y = p.x + 1, p.y
                h["attack"](s1, {"type": "attack", "targetId": monster.id})
            check("普通攻击造成伤害", monster.hp < hp0 or not monster.alive, results)

        # 施法：消耗 MP 且广播 spellCast
        p.mp = 9999
        p.skill_cooldown.clear()
        s1.messages.clear()
        h["castMagic"](s1, {"type": "castMagic", "magicId": 2,
                            "targetX": p.x, "targetY": p.y, "targetId": -1})
        check("施法广播 spellCast",
              any(m.get("type") == "spellCast" for m in s1.messages), results)
        check("施法消耗 MP", p.mp < 9999, results)

        # 掉落位置：原版 GetDropPosition 从半径 1 起环形扩散找空格
        pos = w.scatter_pos(p.map, p.x, p.y)
        check("掉落从尸体周围一圈开始扩散（不再全图随机撒 ±3）",
              pos is not None and max(abs(pos[0] - p.x), abs(pos[1] - p.y)) <= 3,
              results)

        # 动物尸体 / 挖肉：原版 SM_DEATH 保留 actor、CM_BUTCH 带 actor id、
        # 动物死亡不 ScatterBagItems（ObjBase.pas:20983）
        animal = next((a for a in w.actors.values()
                       if isinstance(a, Monster) and a.alive and w.butchable(a)
                       and w.butch_skeleton(a)), None)
        if animal is not None:
            animal.map = p.map
            p.map.actors[animal.id] = animal
            animal.x, animal.y = p.x + 1, p.y
            before = len(w.ground_items)
            w.kill_monster(animal, int(time.time() * 1000))
            check("可挖肉动物死后保留尸体、不掉物品",
                  animal.corpse_until > 0
                  and animal.brief_json().get("corpse") is True
                  and len(w.ground_items) == before, results)
            check("尸体仍下发给视野内玩家（原版保留 actor）",
                  animal.id in {a.id for a in w._sight_actors(p.map, p.x, p.y)},
                  results)
            check("战斗目标筛选不含尸体",
                  animal.id not in {a.id for a in w.nearby(p.map, p.x, p.y)},
                  results)
            s1.messages.clear()
            # 原版挖肉是随机次数（BodyLeathery 鸡 50 / 鹿狼 150，每次扣
            # Random(16)+5 → 5~20），且两次之间要隔 600ms（ObjBase.pas:17465）。
            # 鹿最多要 30 刀，这里按 40 次循环，每次把 last_butch_at 归零绕开真实等待。
            for _ in range(40):
                p.last_butch_at = 0
                h["butch"](s1, {"type": "butch", "actorId": animal.id,
                                "x": animal.x, "y": animal.y})
                if animal.skeleton:
                    break
            got_meat = False
            meat_dura = None
            for it in p.bag:
                t = w.item_templates.get(int(it.get("index", 0)))
                if t is not None and t.name in ("肉", "鸡肉"):
                    got_meat = True
                    meat_dura = int(it.get("durability", -1))
            check("Alt+左键挖够次数得到肉（原版 TakeBagItems）",
                  animal.skeleton and got_meat, results)
            # 第 16 轮：肉品质 = m_nMeatQuality 写进肉耐久（ApplyMeatQuality），
            # 出生按 UsrEngn.pas:1835-1864 初始化（鸡 3000~6500 / 鹿狼 8000~16000），
            # 受击/中毒/挖肉都会降低。
            check(f"肉耐久 = 尸体肉品质（ApplyMeatQuality，dura={meat_dura} "
                  f"quality={animal.meat_quality}）",
                  meat_dura is not None and 0 <= meat_dura <= 16000
                  and meat_dura == animal.meat_quality, results)
            check("挖肉后尸体变骷髅但保留（原版 RM_SKELETON 不删 actor）",
                  animal.skeleton and animal.id in w.actors, results)
            check("挖肉后下发 bagUpdate",
                  any(m.get("type") == "bagUpdate" for m in s1.messages), results)

        # race ≥ 80（毒蜘蛛/蝎子/食人花/洞蛆）：原版 ObjBase.pas:17485 的骷髅分支
        # 只在 race ∈ [50,80) 走，这些怪挖空只清尸体背包、尸体原样保留。
        bug = next((a for a in w.actors.values()
                    if isinstance(a, Monster) and a.alive and w.butchable(a)
                    and not w.butch_skeleton(a)), None)
        if bug is not None:
            bug.map = p.map
            p.map.actors[bug.id] = bug
            bug.x, bug.y = p.x + 1, p.y
            w.kill_monster(bug, int(time.time() * 1000))
            for _ in range(20):
                p.last_butch_at = 0
                h["butch"](s1, {"type": "butch", "actorId": bug.id,
                                "x": bug.x, "y": bug.y})
                if bug.bag_looted:
                    break
            check(f"race≥80（{bug.name}/{bug.race}）挖空后不变骷髅",
                  bug.bag_looted and not bug.skeleton, results)
            check("race≥80 挖空后尸体仍保留可再挖（不删 actor）",
                  bug.id in w.actors and bug.corpse_until > 0, results)

        # 第 16 轮：挖矿（原版 PileStones ObjBase.pas:21881 + MakeMine:24351）。
        # 需要 MINE 标志地图 + 鹤嘴锄（Shape 19）+ 前方不可走格。
        w.map_flags[p.map.name] = ["MINE"]
        real_map = p.map

        class _MineMapShim:
            """把当前地图伪装成「四面石壁」的矿区（GameMap 是 slots，不能改方法）。"""

            def __init__(self, src):
                self.name, self.actors = src.name, src.actors
                self.width, self.height = src.width, src.height

            def inside(self, x, y):
                return True

            def can_walk(self, x, y):
                return False

            def occupied(self, x, y):
                return False

        p.map = _MineMapShim(real_map)
        pick = w.item_template_by_name("鹤嘴锄")
        if pick is not None:
            import random as _random
            from pyserver.util import U_WEAPON, random_mine_dura
            it = w.new_item_instance(pick, pick.duraMax)
            p.equipment[U_WEAPON] = it
            p.bag.clear()   # 原版背包满挖不到矿（MakeMine:24364 Exit），先清包
            bag_before = len(p.bag)
            dura_before = int(it.get("durability", 0))
            from pyserver.util import direction_delta
            _dx, _dy = direction_delta(2)
            _key = (p.map.name, p.x + _dx, p.y + _dy)
            _saw_decrement = False
            _random.seed(20261113)
            for _ in range(400):
                # 矿点存量每锄 -1（不管命中），这里持续补满保证 400 锄全部有效
                if _key in w.mine_state:
                    _saw_decrement = _saw_decrement or w.mine_state[_key][0] < 999
                    w.mine_state[_key][0] = 999
                h["dirAttack"](s1, {"type": "dirAttack", "dir": 2})
            ore_names = ("金矿", "银矿", "铁矿", "铜矿", "黑铁矿石")
            got_ore = [x for x in p.bag[bag_before:]
                       if w.item_templates.get(int(x.get("index", 0))) is not None
                       and w.item_templates[int(x.get("index", 0))].name in ore_names]
            check(f"挖矿 400 锄能挖到矿石（命中率 1/4 × 出矿率 1/12，"
                  f"ore={[w.item_templates[int(g['index'])].name for g in got_ore]}）",
                  len(got_ore) > 0, results)
            if got_ore:
                d = int(got_ore[0].get("durability", 0))
                check(f"矿石耐久（纯度）在原版 RandomDrua 区间 3000~23000（dura={d}）",
                      3000 <= d <= 23000, results)
            check("挖矿磨损鹤嘴锄（DoDamageWeapon Random(15)+5）",
                  int(it.get("durability", 0)) < dura_before, results)
            check("矿点存量被消耗（TStoneMineEvent m_nMineCount 每锄 -1）",
                  _saw_decrement, results)
            # 原版对齐：重击动画标记 + DIG 命中标记 + 脚下 ET_PILESTONES 事件
            swings = [m for m in s1.messages if m.get("type") == "attack"
                      and m.get("attackerId") == p.id and m.get("heavyHit")]
            check(f"挖矿广播 SM_HEAVYHIT（heavyHit，n={len(swings)}）",
                  len(swings) >= 400, results)
            check("命中时带 DIG 标记（ClMain.pas:3830 碎石飞溅）",
                  any(m.get("dig") for m in swings), results)
            piles = [m for m in s1.messages if m.get("type") == "pileStones"
                     and m.get("x") == p.x and m.get("y") == p.y]
            levels = [m.get("level") for m in piles]
            check(f"脚下碎石堆 ET_PILESTONES 下发（事件 {len(piles)} 次）",
                  len(piles) > 0, results)
            check(f"碎石堆等级 1..5 单调递增（levels={levels[:3]}…{levels[-3:]}）",
                  bool(levels) and all(1 <= lv <= 5 for lv in levels)
                  and all(b >= a for a, b in zip(levels, levels[1:])), results)
            # 矿点挖空 10 分钟后补矿（AddStoneMine Random(80)）
            key = next(iter(w.mine_state))
            w.mine_state[key] = [0, int(time.time() * 1000) - 601_000]
            h["dirAttack"](s1, {"type": "dirAttack", "dir": 2})
            check(f"挖空矿点 10 分钟后补矿（AddStoneMine，count={w.mine_state[key][0]}）",
                  w.mine_state[key][1] > int(time.time() * 1000) - 1_000, results)
            del w.map_flags[p.map.name]
            p.map = real_map   # 还原真实地图

        # 第 19 轮：传送两段特效（原版 SpaceMove：HIDE 250 / SHOW 260，
        # 瞬息移动技能专用 2 号 1590/1600；过门 EnterAnotherMap 无特效）
        # 1) GM @移动（原版 CmdUserMoveXY 等）→ variant=0 两段
        s1.messages.clear()
        gm_map = w.get_or_load_map(w.default_map.name)
        tx, ty = p.x, p.y
        for dx, dy in ((1, 0), (0, 1), (1, 1), (-1, 0), (0, -1)):
            if gm_map.can_walk(p.x + dx, p.y + dy) and not gm_map.occupied(p.x + dx, p.y + dy):
                tx, ty = p.x + dx, p.y + dy
                break
        service._gm_command(p, f"移动 {tx} {ty}")
        seq = [m.get("type") for m in s1.messages]
        check("GM @移动下发 spaceMoveHide（SM_SPACEMOVE_HIDE）",
              "spaceMoveHide" in seq, results)
        check("GM @移动下发 spaceMoveShow（SM_SPACEMOVE_SHOW）",
              "spaceMoveShow" in seq, results)
        check("GM @移动消息顺序 hide→changeMap→show（对移动者本人）",
              seq.index("spaceMoveHide") < seq.index("changeMap") < seq.index("spaceMoveShow")
              if all(t in seq for t in ("spaceMoveHide", "changeMap", "spaceMoveShow"))
              else False, results)
        hide_msg = next((m for m in s1.messages if m.get("type") == "spaceMoveHide"), {})
        check("hide 带 variant=0（非瞬息移动走 1 号特效 250/260）",
              hide_msg.get("variant") == 0, results)

        # 2) 瞬息移动（magicId 21）→ variant=1 两段（HIDE2 1590 / SHOW2 1600）
        #    原版 Random(11) < lv*2+4，3 级也只有 10/11，会掷空；重试到成功一次
        #    为止（失败的施法只放 magicFire，不发任何 spaceMove* 消息）。
        p.skills[21] = {"level": 3}
        p.mp = 9999
        s1.messages.clear()
        # 观察者侧抓取：broadcast_entity_add 走 broadcast_around，本人不在
        # 「附近玩家」之列，只能拦函数看它到底给周围发了什么。
        bcasts: list[dict] = []
        orig_broadcast = w.broadcast_around

        def spy_broadcast(gm, msg, x, y, *a, **kw):
            bcasts.append(dict(msg))
            return orig_broadcast(gm, msg, x, y, *a, **kw)

        w.broadcast_around = spy_broadcast
        tele_pos = None
        try:
            for _ in range(40):
                p.skill_cooldown.clear()
                h["castMagic"](s1, {"type": "castMagic", "magicId": 21,
                                    "targetX": p.x, "targetY": p.y, "targetId": -1})
                if bcasts and any(m.get("type") == "spaceMoveShow" for m in bcasts):
                    tele_pos = (p.map.name, p.x, p.y)
                    break
        finally:
            w.broadcast_around = orig_broadcast
        seq = [m.get("type") for m in s1.messages]
        tele = [m for m in s1.messages if m.get("type") in ("spaceMoveHide", "spaceMoveShow")]
        check("瞬息移动下发两段特效（原版 Magic.pas:959 FIRE2 + SpaceMove nInt=1）",
              len(tele) == 2, results)
        check("瞬息移动特效 variant=1（1590/1600，非卷轴 250/260）",
              all(m.get("variant") == 1 for m in tele), results)
        # 第 23 轮（#7 瞬息移动后本人镜头/坐标不更新）：本人必须收到 changeMap
        # 快照——前端 PlayScene._viewX 只在 changeMap 里重置（PlayScene.mjs:2932），
        # 漏发就表现为「人过去了镜头还留在原地」。口径同 GM @移动（service.py:919-923）。
        check("瞬息移动本人收到 changeMap 快照（镜头重定位的唯一来源）",
              "changeMap" in seq, results)
        check("瞬息移动本人消息顺序 spaceMoveHide→changeMap→spaceMoveShow",
              "changeMap" in seq
              and seq.index("spaceMoveHide") < seq.index("changeMap") < seq.index("spaceMoveShow"),
              results)
        cm = next((m for m in s1.messages if m.get("type") == "changeMap"), {})
        cm_pl = cm.get("player") or {}
        check(f"changeMap 自带新坐标且与本人实际位置一致（{cm_pl.get('x')},{cm_pl.get('y')} "
              f"vs {tele_pos}）",
              bool(tele_pos) and cm_pl.get("x") == tele_pos[1]
              and cm_pl.get("y") == tele_pos[2]
              and (cm.get("map") or {}).get("name") == tele_pos[0], results)
        check("瞬息移动向周围补发 entityAdd（新位置让人重新看见我）",
              any(m.get("type") == "entityAdd"
                  and (m.get("entity") or {}).get("id") == p.id
                  and (m.get("entity") or {}).get("x") == p.x
                  and (m.get("entity") or {}).get("y") == p.y for m in bcasts), results)
        check("瞬息移动消息顺序：entityAdd 在 spaceMoveShow 之前（space_move docstring）",
              any(m.get("type") == "entityAdd" for m in bcasts)
              and max(i for i, m in enumerate(bcasts) if m.get("type") == "entityAdd")
              < max(i for i, m in enumerate(bcasts) if m.get("type") == "spaceMoveShow"),
              results)

        # 3) 过门不带特效（原版 EnterAnotherMap ObjBase.pas:20266 只有 RM_CHANGEMAP）
        import inspect
        move_src = inspect.getsource(type(service)._move)
        check("过门路径不带传送特效（原版 EnterAnotherMap 无特效）",
              "spaceMove" not in move_src, results)

        # 第 24 轮（#10 召唤骷髅可无限召唤）+ 共池还原（2026-12-01 拍板）：
        #   ① TBaseObject.Run 每轮把「已死/已消失/已易主」的宝宝从 m_SlaveList
        #      剔除（ObjBase.pas:4011-4018）；
        #   ② MakeSlave 只在 m_SlaveList.Count < nMaxMob 时放行
        #      （ObjBase.pas:7159-7185），nMaxMob 骷髅取 g_Config.nSkeletonCount、
        #      神兽取 g_Config.nDragonCount，官方默认都是 1（M2Share.pas:2062/2066）；
        #   ③ m_SlaveList 是**共用单池**：骷髅/神兽/诱惑怪全进同一列表
        #      （诱惑成功也 Add，Magic.pas:853）→ 池里有任何奴隶就召不出新的。
        # 旧实现只看 summon_ids 列表头（Player.summon_id 属性），头一
        # 只是死骷髅就永远放行 → 活宝宝无限堆积；本服曾定制「骷髅/神兽各算
        # 各的、诱惑 lv+2」，已还原原版口径。
        from pyserver.util import U_ARMRINGL as _U_AL, now_ms as _now
        p.summon_ids.clear()

        def alive_slaves(nm: str) -> list:
            return [a for a in w.actors.values()
                    if isinstance(a, Monster) and a.alive and a.name == nm
                    and a.master_id == p.id]

        def cast_skill(mid: int, times: int) -> None:
            for _ in range(times):
                p.skill_cooldown.pop(mid, None)
                p.mp = 9999
                h["castMagic"](s1, {"type": "castMagic", "magicId": mid,
                                    "targetX": p.x, "targetY": p.y, "targetId": -1})

        p.skills[17] = {"level": 3, "train": 0, "key": 0}
        p.skills[30] = {"level": 3, "train": 0, "key": 0}
        if p.equipment[_U_AL] is None:      # 前面的分支可能已把符耗尽，补夹具
            at = next((t for t in w.item_templates.values()
                       if t.stdMode == 25 and t.shape == 5), None)
            p.equipment[_U_AL] = w.new_item_instance(at, 5000)
        cast_skill(17, 3)   # 正前方格被占时造不出（MakeSlave 的 GetFrontPosition）
        check("召唤骷髅首次造出 1 只", len(alive_slaves("变异骷髅")) == 1, results)
        pet = alive_slaves("变异骷髅")[0] if alive_slaves("变异骷髅") else None
        # 火炬 ObjBase.pas:5991-5992 MakeSlave：SlaveExpLevel := slevel。
        # 3 级技能召唤物起手就是 3 级（2026-12-07 还原，改前从 0 起）。
        check("召唤骷髅起手经验等级=技能等级3（ObjBase.pas:5992）"
              f"（实际={getattr(pet, 'slave_exp_level', None)}）",
              pet is not None and pet.slave_exp_level == 3, results)
        am_dura1 = int(p.equipment[_U_AL].get("durability", 0))
        cast_skill(17, 6)      # 宝宝存活期间连点（修复前这里会多出一堆）
        check(f"宝宝存活时不再造新（连点 6 次后场上存活={len(alive_slaves('变异骷髅'))}）",
              len(alive_slaves("变异骷髅")) == 1, results)
        check("召唤被拒仍照扣护身符耐久（先扣后判，Magic.pas:428-429/540-541）",
              int(p.equipment[_U_AL].get("durability", 0)) < am_dura1, results)
        if pet is not None:
            # 怪物战斗死亡只置 alive=False 留尸体，remove_summon 不被调用
            pet.alive = False
            pet.hp = 0
        cast_skill(17, 1)
        check("宝宝战死后死 id 被剔出 summon_ids（同 ObjBase.pas:4011-4018 口径）",
              pet is None or pet.id not in p.summon_ids, results)
        check("战死后允许重新召唤，场上仍只有 1 只活宝宝",
              len(alive_slaves("变异骷髅")) == 1, results)
        cast_skill(17, 4)
        check("反复施法不再堆积（修复前每次施法都放行）",
              len(alive_slaves("变异骷髅")) == 1, results)
        # 共用单池（2026-12-01 还原原版）：骷髅已占池名额 → 神兽召不出
        # （nMaxMob=1 且 Count 已满，ObjBase.pas:7165）；池内无神兽时
        # RecallSlave 也找不到对象，仅失败（Magic.pas:1378-1381）。
        cast_skill(30, 3)
        check("骷髅占池时召不出神兽（共用单池）",
              len(alive_slaves("神兽")) == 0, results)
        # 清池后首召出神兽；再召走 RecallSlave（从列表尾找神兽/神兽1 挪到面前）
        for a in alive_slaves("变异骷髅"):
            w.remove_summon(a)
        p.summon_ids.clear()
        cast_skill(30, 3)
        check("清池后召唤神兽成功造出 1 只",
              len(alive_slaves("神兽")) == 1, results)
        dragon = alive_slaves("神兽")[0] if alive_slaves("神兽") else None
        if dragon is not None:          # 先支开，才能看出召回有没有真的挪位置
            dragon.x, dragon.y = p.x + 4, p.y + 4
        dx, dy = (dragon.x, dragon.y) if dragon is not None else (-1, -1)
        cast_skill(30, 1)
        check(f"神兽存活时再召唤走召回而不是造新（存活={len(alive_slaves('神兽'))}）",
              len(alive_slaves("神兽")) == 1, results)
        if dragon is not None:
            check(f"召回把神兽挪到主人面前（{dx},{dy} → {dragon.x},{dragon.y}）",
                  (dragon.x, dragon.y) != (dx, dy), results)
        for a in alive_slaves("变异骷髅") + alive_slaves("神兽"):
            w.remove_summon(a)
        p.summon_ids.clear()
        # 诱惑容量 = 原版 nMagTammingCount 固定 5，不随技能等级变化
        # （M2Share.pas:2084；判定原文 Magic.pas:812
        # `BaseObject.m_SlaveList.Count < g_Config.nMagTammingCount`）。
        # 本服旧定制 lv+2 已还原。用 monkeypatch 让 _tamming 的随机掷点全部
        # 通过，断言只针对容量边界（pool=4 时 lv0 仍放行 = 固定 5 的证据）。
        def tame_target(max_lv):
            cands = [a for a in w.actors.values()
                     if isinstance(a, Monster) and a.alive and a.master_id < 0
                     and a.level <= max_lv
                     and (a.template.undead if a.template else 0) != 1]
            return min(cands, key=lambda a: a.max_hp) if cands else None

        import random as _rnd
        tgt = tame_target(p.level - 11)     # 保证掷点后 p.level > tgt.level+10
        # 拿现存怪当已诱惑的宝宝占 4 个名额（只动 master_id）
        pool = [a for a in w.actors.values()
                if isinstance(a, Monster) and a.alive and a.master_id < 0
                and a is not tgt][:4]
        if tgt is None or len(pool) < 4:
            check("诱惑容量回归（环境怪不足，跳过）", True, results)
        else:
            _orig_rr, _orig_ri = _rnd.randrange, _rnd.randint
            tgt2 = None
            try:
                _rnd.randrange = lambda n=0: 0
                _rnd.randint = lambda a, b: a
                for a in pool:
                    a.master_id = p.id
                    p.summon_ids.append(a.id)
                # 池 4 只 + lv=0：旧定制上限 lv+2=2 会拒绝，原版固定 5 放行
                service._tamming(p, tgt, 0, _now())
                check("lv=0 池内 4 只仍能诱惑第 5 只（原版上限固定 5，非 lv+2）",
                      tgt.master_id == p.id and len(p.summon_ids) == 5, results)
                # 池满 5：任何技能等级都拒绝（nMagTammingCount=5 即上限）
                tgt2 = tame_target(p.level - 11)
                if tgt2 is not None:
                    service._tamming(p, tgt2, 3, _now())
                    check(f"诱惑满员（5）后再诱惑不收新（目标 master_id={tgt2.master_id}）",
                          len(p.summon_ids) == 5 and tgt2.master_id < 0, results)
                else:
                    check("诱惑满员拒绝（环境怪不足，跳过）", True, results)
                # 共用单池：池被诱惑怪占满 → 骷髅召不出（同召唤分支的池检查）
                cast_skill(17, 1)
                check("诱惑怪占满池后召不出骷髅（共用单池）",
                      len(alive_slaves("变异骷髅")) == 0, results)
            finally:
                _rnd.randrange, _rnd.randint = _orig_rr, _orig_ri
            for a in [w.actor(i) for i in list(p.summon_ids)] + [tgt, tgt2]:
                if a is not None:
                    a.master_id = -1
            p.summon_ids.clear()
        # 本套件是串行确定性设计：全局随机流自 seed(20261113) 段起逐段顺次
        # 消费。本轮改动（共池还原）改变了召唤/诱惑段的掷点次数与路径，为使
        # 后续分段（Bot 还手、大刀守卫、弓箭守卫 tick 链路）不受本段消费数
        # 影响，这里沿用套件既有的 20261113 重新播种固定其随机流（2026-12-01）。
        _rnd.seed(20261113)


        # 返回人物选择：保留登录态与连接，不能像 logout 那样断开
        s1.messages.clear()
        h["backToSelect"](s1, {"type": "backToSelect"})
        types = [m.get("type") for m in s1.messages]
        check("返回角色选择下发结果 + 角色列表且不断线",
              "backToSelectResult" in types and "characterList" in types
              and not s1.closed, results)
        cl = next((m for m in s1.messages if m.get("type") == "characterList"), {})
        chars = cl.get("characters") or []
        check("角色列表附带上次地图坐标（供选角界面预载纹理）",
              bool(chars) and all(set(("map", "x", "y")) <= set(c) for c in chars),
              results)

        # 第 13 轮 25：死亡存档（HP<=0）重登，落点/HP 全沿用原版
        # UsrEngn.pas:576-600（回出生点 ±2、HP:=14，无无敌）。满血+10s 无敌
        # 因影响全局已于 2026-12-08 撤销；攻城活动改用「活动期临时复活点」
        # （world.event_revive_points），下一个用例单独验证。
        rec = service.db.find_character(p.name)
        if rec is not None:
            rec = dict(rec)
            rec["hp"] = 0
            service.db.update_character(rec)
            s3 = FakeSession()
            for m in ({"type": "login", "username": p.name, "password": "test12345"},
                      {"type": "enterGame", "name": p.name},
                      {"type": "noticeOk", "name": p.name}):
                service.on_message(s3, json.dumps(m, ensure_ascii=False))
            p3 = service.find_by_session(s3)
            check("死亡存档重登：回出生点 + HP=14（原版 UsrEngn，无全局无敌）",
                  p3 is not None and p3.hp == 14 and not p3.dead
                  and p3.map.name == p3.home_map, results)
            # 测试隔离：重登出的角色留在世界里会干扰后面的守卫索敌/Bot 还手
            # 用例（多测试共用同一 world），用完即移出。
            w.remove_player(p3) if hasattr(w, "remove_player") else w.players_by_name.pop(p3.name, None)

        # 第 25 轮 25b：活动期临时复活点（2026-12-08 用户拍板，替代全局无敌）。
        # 死亡重登新建 Player 对象，标记必须存在 GameWorld 才能跨重登生效；
        # 活动结束清除后立即回原版 home。非活动期该表为空 = 零全局影响。
        check("非活动期无复活点覆盖（零全局影响）",
              not w.event_revive_points, results)
        w.set_event_revive(p.name, "0", 289, 618)
        check("活动复活点登记按角色名存在 GameWorld",
              w.event_revive_point(p.name) == ("0", 289, 618), results)
        if rec is not None:
            rec = dict(rec)
            rec["hp"] = 0
            rec["home_map"], rec["home_x"], rec["home_y"] = "0", 334, 266
            service.db.update_character(rec)
            s4 = FakeSession()
            for m in ({"type": "login", "username": p.name, "password": "test12345"},
                      {"type": "enterGame", "name": p.name},
                      {"type": "noticeOk", "name": p.name}):
                service.on_message(s4, json.dumps(m, ensure_ascii=False))
            p4 = service.find_by_session(s4)
            # 复活落点取 (289,618)±2，绝不在原版 home (334,266) 附近；HP 仍 14。
            check("活动期死亡重登：复活到活动点而非 home，HP=14",
                  p4 is not None and p4.hp == 14 and p4.map.name == "0"
                  and max(abs(p4.x - 289), abs(p4.y - 618)) <= 2, results)
            w.remove_player(p4) if hasattr(w, "remove_player") else w.players_by_name.pop(p4.name, None)
        check("清除后复活点覆盖消失（活动结束恢复原版）",
              w.clear_all_event_revives() == 1 and not w.event_revive_points
              and w.event_revive_point(p.name) is None, results)

        # 第 20 轮：TDigOutZombi（race 95）出土特效（ObjMon.pas:1193-1260）
        # （前面 backToSelect 已把 p 移出世界，这里重新注册回来）
        w.add_player(p)
        from types import SimpleNamespace
        from pyserver.util import now_ms
        zom = Monster(id=w.new_id(), name="僵尸2", x=p.x + 2, y=p.y,
                      hp=155, max_hp=155, level=30, race=95,
                      template=SimpleNamespace(name="僵尸2", race=95, appr=50,
                                               walkSpeed=800, attackSpeed=1000),
                      spawn_x=p.x + 2, spawn_y=p.y)
        zom.hidden = True
        w.add_actor(zom, p.map)
        try:
            s1.messages.clear()
            w._monster_ai(zom, now_ms())
            # 出土判定：3×3 内的活玩家触发 ComeOut
            dig = next((m for m in s1.messages if m.get("type") == "digUp"), None)
            check("钻地僵尸 3 格内玩家触发 digUp 广播",
                  dig is not None and not zom.hidden and dig.get("entity", {}).get("id") == zom.id,
                  results)
            check("出土后 1 秒内不移动（原版 m_dwWalkTick := +1000）",
                  zom.next_move_at > 0, results)
            s1.messages.clear()
            w._monster_ai(zom, now_ms() + 2000)
            check("出土后走普通 AI（不再重复 digUp）",
                  not any(m.get("type") == "digUp" for m in s1.messages), results)
        finally:
            w.remove_actor(zom.id)

        # 第 21 轮：TZilKinZombi（race 96）复活僵尸（ObjMon.pas:1263-1313）
        zil = Monster(id=w.new_id(), name="僵尸3", x=p.x + 2, y=p.y,
                      hp=400, max_hp=400, level=30, race=96,
                      template=SimpleNamespace(name="僵尸3", race=96, appr=51,
                                               walkSpeed=800, attackSpeed=1000),
                      spawn_x=p.x + 2, spawn_y=p.y)
        zil.exp = 200
        zil.zil_revives = 2          # 直接指定剩余复活次数（跳过 1/3 随机）
        w.add_actor(zil, p.map)
        try:
            s1.messages.clear()
            now = now_ms()
            w.kill_monster(zil, now)
            # Die：count>0 → 记复活时间（4~23 秒后）并 Dec
            check("复活僵尸死亡安排 revive_at（4~23 秒窗口）且 zil_revives 2→1",
                  zil.zil_revive_at > now and zil.zil_revives == 1
                  and not zil.alive and zil.pending_respawn, results)
            check("复活窗口未到不广播 alive",
                  not any(m.get("type") == "alive" for m in s1.messages), results)
            check("重生点被顺延到复活窗口之后（避免原地复活与补刷重复）",
                  zil.respawn_at >= zil.zil_revive_at, results)
            s1.messages.clear()
            w._tick_zilkin_revive(now + 1_000)
            check("复活窗口未到（1 秒 < 最短 4 秒）不复活",
                  not zil.alive
                  and not any(m.get("type") == "alive" for m in s1.messages),
                  results)
            w._tick_zilkin_revive(now + 30_000)
            alive = next((m for m in s1.messages if m.get("type") == "alive"), None)
            check("窗口到达且附近有玩家 → 原地复活广播 alive",
                  alive is not None and zil.alive
                  and alive.get("entity", {}).get("id") == zil.id, results)
            check("复活时 MaxHP/经验减半（MaxHP shr 1 / FightExp div 2）",
                  zil.max_hp == 200 and zil.exp == 100 and zil.hp == 200, results)
            check("复活后不再安排重生补刷（pending/respawn 清零）",
                  not zil.pending_respawn and zil.respawn_at == 0
                  and zil.zil_revive_at == 0, results)
            # 第二次死亡：revives=1 → 还能再复活一次
            s1.messages.clear()
            now2 = now_ms()
            w.kill_monster(zil, now2)
            check("第二次死亡 zil_revives 1→0，仍安排复活",
                  zil.zil_revive_at > now2 and zil.zil_revives == 0, results)
            s1.messages.clear()
            w._tick_zilkin_revive(now2 + 30_000)
            check("第二次复活成功", zil.alive and zil.max_hp == 100, results)
            # 第三次死亡：Die 里 count=0 不设时间（无条件 Dec → -1），彻底死亡
            s1.messages.clear()
            now3 = now_ms()
            w.kill_monster(zil, now3)
            check("复活次数耗尽：死亡后 revive_at=0（不安排复活）、zil_revives=-1",
                  zil.zil_revive_at == 0 and zil.zil_revives == -1
                  and not zil.alive, results)
            s1.messages.clear()
            w._tick_zilkin_revive(now3 + 60_000)
            check("耗尽后永不复活", not zil.alive
                  and not any(m.get("type") == "alive" for m in s1.messages), results)
            # 观察者条件：m_VisibleActors.Count > 0。这里临时清空 world.players()
            # （测试环境里可能有其他重登玩家在场，用距离判定不可靠）。
            zil2 = Monster(id=w.new_id(), name="僵尸30", x=zil.x + 1, y=zil.y,
                           hp=100, max_hp=100, level=30, race=96,
                           template=zil.template,
                           spawn_x=zil.x + 1, spawn_y=zil.y)
            zil2.zil_revives = 1
            w.add_actor(zil2, zil.map)
            real_players = w.players
            try:
                w.players = lambda: []
                w.kill_monster(zil2, now_ms())
                s1.messages.clear()
                w._tick_zilkin_revive(now_ms() + 30_000)
                check("附近无活玩家不复活（m_VisibleActors.Count = 0）",
                      not zil2.alive
                      and not any(m.get("type") == "alive" for m in s1.messages),
                      results)
                # 有观察者则复活正常发生
                w.players = real_players
                s1.messages.clear()
                w._tick_zilkin_revive(now_ms() + 30_000)
                check("观察者回到视野内后下一轮复活照常",
                      zil2.alive
                      and any(m.get("type") == "alive" for m in s1.messages),
                      results)
            finally:
                w.players = real_players
                w.remove_actor(zil2.id)
        finally:
            w.remove_actor(zil.id)

        # 第 22 轮：经验惩罚（CalcGetExp）+ 组队加成/按等级分配 + 大刀守卫
        from pyserver.util import calc_get_exp, RED_NAME_PK_POINT
        check("经验惩罚：玩家等级 < 怪等级+10 全额",
              calc_get_exp(20, 15, 100) == 100, results)
        check("经验惩罚：玩家 30 杀 10 级怪（超 10 级）扣 10/15 → 33",
              calc_get_exp(30, 10, 100) == 33, results)
        check("经验惩罚：扣到 ≤0 保底 1",
              calc_get_exp(80, 10, 3) == 1, results)
        # 单人杀怪走 _grant_exp：全额套惩罚
        victim = Monster(id=w.new_id(), name="骷髅", x=p.x + 1, y=p.y,
                         hp=10, max_hp=10, level=10, race=86,
                         template=SimpleNamespace(name="骷髅", race=86, appr=8,
                                                  walkSpeed=800, attackSpeed=1000,
                                                  level=10, exp=100, ac=0, dc=1, maxDc=2),
                         spawn_x=p.x + 1, spawn_y=p.y)
        victim.hp = 0
        w.add_actor(victim, p.map)
        try:
            lv0, exp0 = p.level, p.exp
            service._grant_exp(p, victim)
            # 击杀经验还要乘统一倍率（config/game_rates.json），期望值同源计算
            want = w.kill_exp("骷髅", calc_get_exp(p.level, 10, 100))
            check("单人击杀经验带等级惩罚（原版 CalcGetExp）",
                  p.exp == exp0 + want, results)
        finally:
            w.remove_actor(victim.id)
        # 实例经验（原版 m_dwFightExp）：出生从模板写入实例，杀怪结算读实例值。
        # race 96 复活僵尸每复活一次 ``m_dwFightExp div 2``（ObjMon.pas:1305），
        # 读模板值会让复活过的僵尸仍按原始经验给——这里覆盖这个回归。
        fresh = Monster(name="经验测试", hp=1, max_hp=1,
                        template=SimpleNamespace(exp=77))
        check("怪物出生即把模板 Exp 写入实例（m_dwFightExp）",
              fresh.exp == 77, results)
        zilx = Monster(id=w.new_id(), name="僵尸4", x=p.x + 1, y=p.y,
                       hp=400, max_hp=400, level=10, race=96,
                       template=SimpleNamespace(name="僵尸4", race=96, appr=51,
                                                walkSpeed=800, attackSpeed=1000,
                                                level=10, exp=200, ac=0, dc=1, maxDc=2),
                       spawn_x=p.x + 1, spawn_y=p.y)
        zilx.max_hp //= 2            # 模拟一次复活后的状态
        zilx.exp //= 2
        zilx.hp = 0
        w.add_actor(zilx, p.map)
        try:
            lv, e0 = p.level, p.exp
            service._grant_exp(p, zilx)
            want = w.kill_exp("僵尸4", calc_get_exp(lv, 10, 100))
            check("复活僵尸击杀经验取实例值（200→100，非模板 200）",
                  zilx.exp == 100 and p.exp - e0 == want, results)
        finally:
            w.remove_actor(zilx.id)
        # 组队：2 人同图 ≤12 格，经验 ×1.3 后按等级比例分（ObjBase.pas:15564/15594）
        mate = Player(id=w.new_id(), name="队友", x=p.x + 2, y=p.y,
                      hp=50, max_hp=50, map=p.map)
        w.add_player(mate)
        try:
            old = {a.id: (a.level, a.exp) for a in (p, mate)}
            w.create_party(p.id, mate.id)
            victim2 = Monster(id=w.new_id(), name="骷髅", x=p.x + 1, y=p.y,
                              hp=10, max_hp=10, level=10, race=86,
                              template=victim.template,
                              spawn_x=p.x + 1, spawn_y=p.y)
            w.add_actor(victim2, p.map)
            try:
                service._grant_exp(p, victim2)
                # 组队期望动态计算：先 CalcGetExp 惩罚 × 统一倍率，再 ×1.3、按等级比例分
                exp_after = w.kill_exp("骷髅", calc_get_exp(p.level, 10, 100))
                total = round(exp_after * 1.3)
                check("组队 2 人：总经验 ×1.3 后按等级比例分配（非平分）",
                      p.exp - old[p.id][1] == round(total / (p.level + mate.level) * p.level)
                      and mate.exp - old[mate.id][1] == round(total / (p.level + mate.level) * mate.level),
                      results)
            finally:
                w.remove_actor(victim2.id)
                w.leave_party(p.id)
        finally:
            w.remove_player(mate)

        # 大刀守卫：主动攻击视野内怪物（ObjGuard.pas:87-126，race>=RC_MONSTER 80）。
        # 测试图上还有别的怪（原版语义 = 锁定扫描到的第一只），所以要挑一块
        # 距所有已有怪 >10 格的空地摆放，保证锁定目标就是测试造的怪。
        spot = None
        for dx in range(15, 90):
            x0 = p.x + dx
            if x0 >= p.map.width - 2:
                break
            if all(max(abs(a.x - x0), abs(a.y - p.y)) > 10
                   for a in p.map.actors.values() if a is not p):
                spot = x0
                break
        if spot is None:
            spot = p.x + 15
        guard = Monster(id=w.new_id(), name="卫士", x=spot + 6, y=p.y,
                        hp=500, max_hp=500, level=40, race=11,
                        template=SimpleNamespace(name="卫士", race=11, appr=12,
                                                 walkSpeed=800, attackSpeed=1000,
                                                 level=40, dc=20, maxDc=40,
                                                 hit=30, speed=15),
                        spawn_x=spot + 6, spawn_y=p.y)
        mob = Monster(id=w.new_id(), name="骷髅", x=guard.x + 1, y=guard.y,
                      hp=30, max_hp=30, level=10, race=86,
                      template=victim.template, spawn_x=guard.x + 1, spawn_y=guard.y)
        gx, gy = guard.x, guard.y
        w.add_actor(guard, p.map)
        w.add_actor(mob, p.map)
        try:
            w._monster_ai(guard, now_ms())
            check("大刀守卫主动攻击视野内怪物（不移动）",
                  mob.hp < mob.max_hp and (guard.x, guard.y) == (gx, gy), results)
            # 打玩家召唤物（race>=80 的有主对象，m_boAttackPet=True 照打）
            # 守卫每次按 actors 插入顺序锁定「扫描到的第一只」（ObjGuard.pas:87-126），
            # 上一段的骷髅还在场就会被一直锁着打，先清场保证目标是召唤物。
            w.remove_actor(mob.id)
            slave = Monster(id=w.new_id(), name="骷髅宝宝", x=guard.x + 1, y=guard.y + 1,
                            hp=30, max_hp=30, level=10, race=100,
                            template=victim.template, master_id=p.id,
                            spawn_x=guard.x + 1, spawn_y=guard.y + 1)
            w.add_actor(slave, p.map)
            try:
                w._monster_ai(guard, now_ms() + 1500)
                check("大刀守卫攻击玩家召唤物（m_boAttackPet=True）",
                      slave.hp < slave.max_hp, results)
            finally:
                w.remove_actor(slave.id)
            # 红名玩家被锁定攻击（PKLevel = PkPoint div 100 >= 2）
            p.pk_point = RED_NAME_PK_POINT
            p.hp = 100
            p.x, p.y = guard.x + 1, guard.y   # 原版守卫站桩，近战 _Attack 1 格内才命中
            try:
                w._monster_ai(guard, now_ms() + 3000)
                check("大刀守卫攻击深红名玩家（PKLevel>=2，近战 1 格）",
                      p.hp < 100, results)
            finally:
                p.pk_point = 0
                p.x, p.y = gx, gy - 1
            # race 12 宠物卫士不打有主的召唤物（m_boAttackPet=False，ObjGuard.pas:130-136）
            guard12 = Monster(id=w.new_id(), name="卫士1", x=p.x + 6, y=p.y + 6,
                              hp=500, max_hp=500, level=40, race=12,
                              template=SimpleNamespace(name="卫士1", race=12, appr=12,
                                                       walkSpeed=800, attackSpeed=1000,
                                                       level=40, dc=20, maxDc=40),
                              spawn_x=p.x + 6, spawn_y=p.y + 6)
            w.add_actor(guard12, p.map)
            slave2 = Monster(id=w.new_id(), name="骷髅宝宝", x=guard12.x + 1, y=guard12.y,
                             hp=30, max_hp=30, level=10, race=100,
                             template=victim.template, master_id=p.id,
                             spawn_x=guard12.x + 1, spawn_y=guard12.y)
            w.add_actor(slave2, p.map)
            try:
                w._monster_ai(guard12, now_ms() + 4500)
                check("宠物卫士(race12)不打有主召唤物（m_boAttackPet=False）",
                      slave2.hp == slave2.max_hp, results)
            finally:
                w.remove_actor(slave2.id)
                w.remove_actor(guard12.id)
        finally:
            w.remove_actor(mob.id)
            w.remove_actor(guard.id)

        # 空图休眠：无人在线的图怪物 AI 冻结（第 20 轮性能优化）
        far_map = next((m for m in w.maps.values()
                        if all(pl.map is not m for pl in w.players())
                        and any(isinstance(a, Monster) and a.alive
                                for a in m.actors.values())), None)
        if far_map is not None:
            far_mon = next(a for a in far_map.actors.values()
                           if isinstance(a, Monster) and a.alive)
            x0, y0 = far_mon.x, far_mon.y
            w.tick(now_ms())
            check("无人地图怪物 AI 冻结（空图休眠）",
                  (far_mon.x, far_mon.y) == (x0, y0), results)

        # 仓库：@storage/@getback 标签 → storageOpen/storageList；存取闭环
        # （原版 ObjNpc.pas:1560-1566 + SM_SENDUSERSTORAGEITEM/SM_SAVEITEMLIST）
        wh = next((n for n in w.npcs.values()
                   if n.script is not None and n.script.section("storage")), None)
        if wh is not None:
            wh.map = p.map
            wh.x, wh.y = p.x + 1, p.y
            item = w.new_item_instance(next(t for t in w.item_templates.values()
                                            if 0 <= t.stdMode <= 2))
            item["durability"] = 2000
            item["durabilityMax"] = 3000
            p.bag.append(item)
            mi = int(item["makeIndex"])
            try:
                s1.messages.clear()
                service.on_message(s1, json.dumps(
                    {"type": "npcSelect", "npcId": wh.id, "value": "@storage"}))
                check("@storage → storageOpen（原版 SM_SENDUSERSTORAGEITEM）",
                      any(m.get("type") == "storageOpen"
                          and m.get("npcId") == wh.id for m in s1.messages),
                      results)
                s1.messages.clear()
                service.on_message(s1, json.dumps(
                    {"type": "storageStore", "npcId": wh.id, "makeIndex": mi}))
                stored = any(int(it.get("makeIndex", 0)) == mi for it in p.storage)
                check("storageStore → 物品入仓（容量口径 39）",
                      stored and not p.bag_item(mi), results)
                s1.messages.clear()
                service.on_message(s1, json.dumps(
                    {"type": "npcSelect", "npcId": wh.id, "value": "@getback"}))
                lst = next((m for m in s1.messages if m.get("type") == "storageList"), None)
                check("@getback → storageList 含刚存的物品（SM_SAVEITEMLIST）",
                      lst is not None
                      and any(int(i.get("makeIndex", 0)) == mi for i in lst.get("items", [])),
                      results)
                s1.messages.clear()
                service.on_message(s1, json.dumps(
                    {"type": "storageTake", "npcId": wh.id, "makeIndex": mi}))
                check("storageTake → 物品回背包 + 列表刷新（DelStorageItem）",
                      p.bag_item(mi) is not None and not p.storage
                      and any(m.get("type") == "storageList" for m in s1.messages),
                      results)
            finally:
                if p.bag_item(mi) is None:
                    p.bag.append(item)
                p.storage.clear()
        else:
            check("仓库流程（环境无仓库 NPC，跳过）", True, results)

        # 玛法领路人新手补助：脚本 #ACT give 金币 后必须下发 bagUpdate（金币+背包），
        # 否则服务端发了奖励、客户端却看不到（原版 ActionOfGiveItem 给金 GoldChanged
        # ObjNpc.pas:9001 / 给物 SendAddItem :9028；Java/Python 旧实现都漏了同步）。
        guide = next((n for n in w.npcs.values() if n.name == "玛法领路人"), None)
        if guide is not None and guide.script is not None:
            guide.map = p.map
            guide.x, guide.y = p.x + 1, p.y
            old_gold, old_level = p.gold, p.level
            old_flag = p.quest_params.get(1)
            p.level, p.gold = 3, 0
            p.quest_params.pop(1, None)   # 清一次性标记 [001]
            try:
                s1.messages.clear()
                service.on_message(s1, json.dumps(
                    {"type": "npcTalk", "npcId": guide.id}))
                talk = next((m for m in s1.messages if m.get("type") == "npcSay"), None)
                check("玛法领路人 3 级主对话含 @next1 领取入口",
                      talk is not None and "@next1" in talk.get("text", ""), results)
                s1.messages.clear()
                service.on_message(s1, json.dumps(
                    {"type": "npcSelect", "npcId": guide.id, "value": "@next1"}))
                bag = next((m for m in s1.messages if m.get("type") == "bagUpdate"), None)
                check("玛法领路人 @next1 给 5000 金（服务端到账）", p.gold == 5000, results)
                check("玛法领路人领取后下发 bagUpdate 同步金币（客户端可见）",
                      bag is not None and bag.get("gold") == 5000, results)
                check("玛法领路人一次性标记 [001] 置位", p.quest_params.get(1) == 1, results)
            finally:
                p.gold, p.level = old_gold, old_level
                if old_flag is None:
                    p.quest_params.pop(1, None)
                else:
                    p.quest_params[1] = old_flag
        else:
            check("玛法领路人补助同步（环境无该 NPC，跳过）", True, results)

        # 挖空变骨架：brief_json 必须带 skeleton（否则重进地图尸体「变回」未挖帧）
        sk = Monster(id=w.new_id(), name="鸡", x=p.x + 3, y=p.y,
                     hp=1, max_hp=1, level=5, race=51,
                     template=victim.template, spawn_x=p.x + 3, spawn_y=p.y)
        w.add_actor(sk, p.map)
        try:
            sk.alive = False
            sk.corpse_until = now_ms() + 60_000
            sk.skeleton = True
            check("brief_json 下发 skeleton=True（重进地图恢复骨架帧）",
                  sk.brief_json().get("skeleton") is True, results)
            sk.skeleton = False
            check("未挖尸体 brief_json skeleton=False",
                  sk.brief_json().get("skeleton") is False, results)
        finally:
            w.remove_actor(sk.id)
    finally:
        db.close()
        for suffix in ("", "-wal", "-shm"):
            q = Path(str(db_path) + suffix)
            if q.exists():
                q.unlink()

    print("\n=== 成功路径断言 ===")
    for name, ok in results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
    failed = sum(1 for _, ok in results if not ok)
    print(f"  小计: {len(results) - failed} PASS / {failed} FAIL")
    return failed


def run_offline() -> int:
    cfg, db, db_path, service = build_world()
    failed = 0
    try:
        s1, s2, p, mate, monster, npc, eq_mi, con_mi = prepare(service)
        msgs = messages_for(p, mate, monster, npc, eq_mi, con_mi)
        missing = ALL_TYPES - set(msgs)
        if missing:
            print(f"FAIL 测试消息未覆盖: {sorted(missing)}")
            failed += 1
        print(f"消息类型: {len(ALL_TYPES)}  registered={len(service._handlers)} "
              f"pending={len(PENDING_TYPES)}")

        # logout / backToSelect 放最后，否则会话被清空导致后续 handler 空跑
        order = [t for t in msgs if t not in ("logout", "backToSelect")] \
            + ["backToSelect", "logout"]
        print("\n=== 逐条 handler 调用 ===")
        for t in order:
            s1.messages.clear()
            try:
                service._handlers[t](s1, msgs[t])
                types = [m.get("type", "?") for m in s1.messages]
                status = "OK"
            except Exception as e:  # noqa: BLE001
                types, status = [], f"FAIL {type(e).__name__}: {e}"
                failed += 1
            print(f"  {t:20s} {status:4s} -> {','.join(types) or '-'}")

        # 所有技能分支再跑一遍（castMagic 的 33 个 magicId）
        print("\n=== castMagic 全部技能分支 ===")
        mid_list = sorted(service.world.magic_templates)
        for mid in mid_list:
            s1.messages.clear()
            p.mp = 9999
            p.skill_cooldown.clear()
            try:
                service._handlers["castMagic"](s1, {
                    "type": "castMagic", "magicId": mid,
                    "targetX": p.x, "targetY": p.y,
                    "targetId": monster.id if monster is not None else -1})
            except Exception as e:  # noqa: BLE001
                print(f"  magicId={mid:<3d} FAIL {type(e).__name__}: {e}")
                failed += 1
        print(f"  共 {len(mid_list)} 个技能分支，异常 {failed} 处")
    finally:
        db.close()
        for suffix in ("", "-wal", "-shm"):
            q = Path(str(db_path) + suffix)
            if q.exists():
                q.unlink()
    print(f"\n结论: {'全部 handler 可执行' if failed == 0 else f'{failed} 处异常'}")
    return 0 if failed == 0 else 1


def run_bots() -> int:
    """AI Bot 回归（用户 2026-11-30）：挨打反击（怪/玩家两路）、复活补装、
    暴躁老哥生成（35 级/光头/重盔罗刹）。"""
    cfg, db, db_path, service = build_world()
    results: list[tuple[str, bool]] = []

    def ck(name: str, cond, detail: str = "") -> None:
        check(name + ("" if cond or not detail else f"  [{detail}]"), bool(cond), results)

    try:
        from pyserver.util import U_DRESS, U_WEAPON
        from pyserver.world import Monster as _M
        s1, s2, p, mate, monster, npc, eq_mi, con_mi = prepare(service)
        service.bots.rebuild()
        w = service.world
        bots = {b.p.name: b for b in service.bots.all()}
        ck("bots.json 全部 Bot 生成", len(bots) >= 4, results)

        lg = bots.get("暴躁老哥")
        ck("暴躁老哥=35级/光头(hair=0)",
              lg is not None and lg.p.level == 35 and lg.p.hair == 0, results)
        ck("暴躁老哥穿上重盔甲+罗刹（不掉光身）",
              lg is not None and lg.p.equipment[U_DRESS] is not None
              and lg.p.equipment[U_WEAPON] is not None
              and lg.p.equipment[U_WEAPON].get("name") == "罗刹", results)
        ck("暴躁老哥按配置学会攻杀剑术(7)",
              lg is not None and 7 in lg.p.skills, results)

        bot = bots.get("热血战魂")
        assert bot is not None
        bp = bot.p
        # ---- 被怪打 → 还手 ----
        t = w.monster_templates.get("僵尸1")
        assert t is not None, "缺少 僵尸1 模板"
        spot = w._free_near(bp.map, bp.x + 1, bp.y, 2)
        z = w._spawn_monster(bp.map, t, spot[0], spot[1], respawn_interval_ms=-1)
        z.target_id = bp.id
        bp.hp = max(1, bp.hp - 10)          # 模拟受击（HP 差判据）
        now = int(time.time() * 1000)
        bot.tick(now)
        ck("被怪打还手：Bot 锁定攻击它的僵尸",
              bp.target_id == z.id, f"target_id={bp.target_id} z={z.id}")
        # 反击节拍受 attack_interval_ms 限制，隔满一拍再打
        from pyserver.autopilot import attack_interval_ms
        bot.tick(now + attack_interval_ms(bp.level) + 50)
        ck("反击真的落到怪身上（伤害或记仇）", z.hp < z.max_hp or z.target_id == bp.id,
              f"z.hp={z.hp}/{z.max_hp}")

        # ---- 被玩家打 → 还手（且不越追击圈） ----
        bp.target_id = -1
        mate.target_id = bp.id
        mate.x, mate.y = bp.x + 1, bp.y
        bp.hp = max(1, bp.hp - 10)
        now += 10_000
        bot.tick(now)
        ck("被玩家打还手：Bot 锁定攻击它的真人",
              bp.target_id == mate.id, f"target_id={bp.target_id} mate={mate.id}")

        # ---- 复活补装 ----
        bp.equipment[U_WEAPON] = None
        bp.equipment[U_DRESS] = None
        service.bots.revive(bp)
        ck("死亡复活后自动补回武器/衣服",
              bp.equipment[U_WEAPON] is not None
              and bp.equipment[U_DRESS] is not None,
              f"w={bp.equipment[U_WEAPON]} d={bp.equipment[U_DRESS]}")
        ck("复活满状态", bp.hp == bp.max_hp and not bp.dead,
              f"hp={bp.hp}/{bp.max_hp}")
        # 补装幂等：装备齐全时不应再往背包塞重复武器
        bag_before = len(bp.bag)
        service.bots.revive(bp)
        ck("装备齐全时复活不重复发装备", len(bp.bag) == bag_before,
              f"{bag_before} → {len(bp.bag)}")
    except Exception as e:
        import traceback
        traceback.print_exc()
        check(f"run_bots 异常: {type(e).__name__}: {e}", False, results)
    finally:
        db.close()
        for suffix in ("", "-wal", "-shm"):
            q = Path(str(db_path) + suffix)
            if q.exists():
                q.unlink()
    print("\n=== AI Bot 回归 ===")
    for name, ok, *detail in results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}"
              + (f"  {detail[0]}" if detail else ""))
    failed = sum(1 for _, ok in results if not ok)
    print(f"  Bot 回归小计: {len(results) - failed} PASS / {failed} FAIL")
    return failed


def run_guard_summon() -> int:
    """弓箭守卫 vs 召唤物（任务 #13，2026-11-30 对照 Delphi 原版源码）。

    TGuardUnit.IsProperTarget 非城堡分支（ObjMon2.pas:875-881）逐条：
    ① m_LastHiter=对象（召唤物打过守卫）→ 打；
    ② 对象当前目标 race=112（RC_ARCHERGUARD，Common/Grobal2.pas:1106）→ 打；
    ③ PKLevel>=2 → 召唤物永不成立（杀人的 PK 点记到主人头上，
       ObjBase.pas:20894-20899）；④ 原版**没有** m_Master 排除项，但静止
        Passive 骷髅三条都不满足 → 守卫不会主动攻击召唤物（本服原状即正确），
       被打/被锁定后必须还击（本服此前扫描分支整体排除召唤物，是缺口）。
    """
    cfg, db, db_path, service = build_world()
    results: list[tuple[str, bool]] = []

    def ck(name: str, cond, detail: str = "") -> None:
        check(name + ("" if cond or not detail else f"  [{detail}]"), bool(cond), results)

    try:
        s1, s2, p, mate, monster, npc, eq_mi, con_mi = prepare(service)
        w = service.world
        gm = p.map
        t_guard = w.monster_templates.get("弓箭手")
        ck("模板 弓箭手 存在且 race=112",
           t_guard is not None and t_guard.race == 112,
           f"race={getattr(t_guard, 'race', None)}")
        t_sk = w.monster_templates.get("骷髅") or w.monster_templates.get("变异骷髅")
        ck("存在骷髅类召唤物模板", t_sk is not None)
        spot = w._free_near(gm, p.x + 2, p.y, 3)
        guard = w._spawn_monster(gm, t_guard, spot[0], spot[1], allow_elite=False)
        guard.hp = guard.max_hp = 100000      # 探针期间守卫不被骷髅打死
        skel = w.spawn_summon(p, t_sk.name)
        ck("召唤出骷髅", skel is not None)
        if skel is None:
            raise RuntimeError("无骷髅，跳过后续断言")
        sspot = w._free_near(gm, guard.x + 1, guard.y, 2)
        gm.reposition(skel, sspot[0], sspot[1])
        now = int(time.time() * 1000)

        def scan() -> object:
            guard.next_scan_at = 0
            guard.target_id = -1
            return w._resolve_target(guard, now)

        guard.last_hiter_id = -1
        skel.target_id = -1
        r_a = scan()
        ck("静止骷髅不被守卫主动攻击（原版一致，ObjMon2.pas:875-878）",
           r_a is not skel, f"resolved={getattr(r_a, 'id', None)}")
        skel.target_id = guard.id
        r_b = scan()
        ck("骷髅锁定守卫 → 守卫选它为目标（ObjMon2.pas:876 race=112）",
           r_b is skel, f"resolved={getattr(r_b, 'id', None)}")
        skel.target_id = -1
        guard.last_hiter_id = skel.id
        r_c = scan()
        ck("骷髅打过守卫 → 守卫选它为目标（ObjMon2.pas:875 m_LastHiter）",
           r_c is skel, f"resolved={getattr(r_c, 'id', None)}")

        # ---- 真实 tick：骷髅主动咬守卫，守卫必须射还（含伤害数字）----
        guard.last_hiter_id = -1
        guard.target_id = -1
        skel.target_id = -1
        skel.hp = skel.max_hp
        s1.messages.clear()
        s2.messages.clear()
        hp0 = skel.hp
        for _ in range(120):
            now += 100
            w.tick(now)
        fly = [m for m in s1.messages + s2.messages
               if m.get("type") == "flyAxe" and m.get("attackerId") == guard.id
               and m.get("targetId") == skel.id]
        ck("tick 链路：守卫对咬它的骷髅射出飞矢", len(fly) >= 1, f"flyAxe={len(fly)}")
        ck("tick 链路：骷髅被守卫打掉血（伤害生效）",
           skel.hp < hp0 or not skel.alive,
           f"hp {hp0}->{skel.hp} alive={skel.alive}")
    except Exception as e:
        import traceback
        traceback.print_exc()
        check(f"run_guard_summon 异常: {type(e).__name__}: {e}", False, results)
    finally:
        db.close()
        for suffix in ("", "-wal", "-shm"):
            q = Path(str(db_path) + suffix)
            if q.exists():
                q.unlink()
    print("\n=== 弓箭守卫 vs 召唤物（任务 #13）===")
    for name, ok, *detail in results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}"
              + (f"  {detail[0]}" if detail else ""))
    failed = sum(1 for _, ok in results if not ok)
    print(f"  守卫-召唤物小计: {len(results) - failed} PASS / {failed} FAIL")
    return failed


def run_magic_pvp() -> int:
    """攻击魔法对玩家开伤害（用户 2026-12-01 拍板「还原原版」）。

    原版取证：DoSpell 的闸门只有 IsProperTarget + MagCanHitTarget +
    Random(10) >= m_nAntiMagic（Magic.pas:281-283/408-409/437-440），
    **没有 race 闸门**；结算 RM_DELAYMAGIC / RM_MAGSTRUCK（ObjBase.pas:4500-4526、
    4565-4581）走 GetMagStruckDamage → StruckDamage → DamageHealth，玩家与怪
    同一条路，区别只有：玩家不吃 ÷1.2 减伤（:4577-4578 只对 RaceServer >=
    RC_ANIMAL 折算）、
    没有近战那条 max(1,…) 保底（:22446 _MAX(0, dmg - MAC)）、打人不算熟练度
    （:293/:415/:444 boTrain 同样要求 RaceServer >= RC_ANIMAL）。
    """
    cfg, db, db_path, service = build_world()
    results: list[tuple[str, bool]] = []

    def ck(name: str, cond, detail: str = "") -> None:
        check(name + ("" if cond or not detail else f"  [{detail}]"), bool(cond), results)

    try:
        from pyserver.util import PK_POINT_PER_KILL, now_ms
        s1, s2, p, mate, monster, npc, eq_mi, con_mi = prepare(service)
        w = service.world
        # 消掉随机项：施法者 MC 固定、受害者魔躲=0（必中）/魔防=0（必掉血）
        p.combat["mcMin"] = p.combat["mcMax"] = 60
        p.combat["scMin"] = p.combat["scMax"] = 60
        p.luck = 0
        p.attack_mode = 1                      # 全体攻击（本服默认）
        mate.combat["antiMagic"] = 0
        mate.combat["macMin"] = mate.combat["macMax"] = 0
        mate.shield_until = 0
        mate.hp = mate.max_hp = 4000
        mate.x, mate.y = p.x + 1, p.y
        p.dir = 2

        def cast(mid: int, target, **kw) -> None:
            p.skill_cooldown.pop(mid, None)
            p.mp = 9999
            msg = {"type": "castMagic", "magicId": mid, "targetId": target.id,
                   "targetX": target.x, "targetY": target.y}
            msg.update(kw)
            service._cast_magic(s1, msg)
            # §232 留案①还原：1/5/11 弹道 600ms、13 火符 1200ms 入队结算
            # （Magic.pas:292/414/443）。本段测「命中/闸门/记仇」语义不测
            # 时序，施法后立即把队列推进到超过最大飞行延迟再断言。
            service._tick_pending_player_magic(int(time.time() * 1000) + 1300)

        def struck(target) -> list[dict]:
            return [m for m in s2.messages if m.get("type") == "attack"
                    and m.get("targetId") == target.id and m.get("damage", 0) > 0]

        def reset():
            s1.messages.clear()
            s2.messages.clear()

        # ---- 1 火球术 ----
        reset()
        hp0 = mate.hp
        p.target_id = -1
        cast(1, mate)
        dmg1 = hp0 - mate.hp
        ck("火球术打玩家掉血（原版 Magic.pas:281-292 无 race 闸门）",
           dmg1 > 0, f"dmg={dmg1} hp={mate.hp}")
        ck("火球命中后广播带伤害数字与 magicId",
           any(m.get("magicId") == 1 and m.get("damage", 0) > 0 for m in struck(mate)),
           f"msgs={[(m.get('magicId'), m.get('damage')) for m in struck(mate)]}")
        ck("施法者 target_id 记为玩家目标（ObjBase.pas:4576 SetTargetCreat）",
           p.target_id == mate.id, f"target_id={p.target_id}")
        ck("受害者记仇后果链：断回血 + 攻击者置灰名（近战同一套 wear_struck）",
           mate.health_tick == 0 and p.illegal_attack_until > now_ms(),
           f"health_tick={mate.health_tick} gray={p.illegal_attack_until}")
        ck("打玩家不加技能熟练度（Magic.pas:293 boTrain 要求 RC_ANIMAL）",
           p.skills[1]["train"] == 0, f"train={p.skills[1]['train']}")

        # ---- 11 雷电术 ----
        reset()
        hp0 = mate.hp
        cast(11, mate)
        ck("雷电术打玩家掉血", hp0 - mate.hp > 0, f"dmg={hp0 - mate.hp}")

        # ---- 13 灵魂火符（道士 SC 公式）----
        reset()
        hp0 = mate.hp
        cast(13, mate)
        ck("灵魂火符打玩家掉血（走 SC，无不死系加成）",
           hp0 - mate.hp > 0, f"dmg={hp0 - mate.hp}")

        # ---- 33 冰咆哮（范围）----
        reset()
        hp0 = mate.hp
        cast(33, mate)
        ck("冰咆哮扫到玩家（MagBigExplosion Magic.pas:1182 逐个 IsProperTarget）",
           hp0 - mate.hp > 0, f"dmg={hp0 - mate.hp}")

        # ---- 22 火墙（world 侧 tick 结算）----
        reset()
        hp0 = mate.hp
        cast(22, mate)
        now = int(time.time() * 1000) + 4000
        w.tick(now)
        ck("火墙烧到玩家（Event.pas:255 IsProperTarget 无 race 闸门）",
           mate.hp < hp0, f"dmg={hp0 - mate.hp} walls={len(w.combat_state['fire_walls'])}")

        # ---- 魔防吸满 = 0 伤害：原版没有近战那条 max(1,…) ----
        reset()
        mate.combat["macMin"] = mate.combat["macMax"] = 9000
        hp0 = mate.hp
        for _ in range(5):
            cast(1, mate)
        ck("魔防足够高时魔法对玩家可 0 伤害（ObjBase.pas:22446 无保底）",
           mate.hp == hp0, f"dmg={hp0 - mate.hp}")
        mate.combat["macMin"] = mate.combat["macMax"] = 0

        # ---- 闸门 ----
        reset()
        hp0 = mate.hp
        p.attack_mode = 0                      # 和平模式（原版 HAM_PEACE）
        cast(1, mate)
        ck("和平模式下魔法打不了玩家（ObjBase.pas:21395-21399）",
           mate.hp == hp0, f"dmg={hp0 - mate.hp}")
        ck("和平模式拒绝有提示（与近战同文案）",
           any("和平模式" in m.get("text", "") for m in s1.messages),
           f"msgs={[m.get('text') for m in s1.messages][:4]}")
        p.attack_mode = 1

        reset()
        hp0 = mate.hp
        w.create_party(p.id, mate.id)
        cast(1, mate)
        ck("同队玩家不被攻击魔法选中（ObjBase.pas:21445-21447 HAM_GROUP）",
           mate.hp == hp0, f"dmg={hp0 - mate.hp}")
        w.leave_party(p.id)
        w.leave_party(mate.id)

        reset()
        hp0 = mate.hp
        pk0, lv0 = p.pk_point, p.level
        p.pk_point = 300                       # 红名
        p.level = 30
        mate.pk_point = 0
        mate.level = 5                         # 低级白名
        cast(1, mate)
        ck("高级红名魔法打不了低级白名（IsProtectTarget :21308-21315）",
           mate.hp == hp0, f"dmg={hp0 - mate.hp}")
        p.pk_point, p.level = pk0, lv0
        mate.level = 30

        # ---- 辅助魔法对玩家不受影响（回归护栏）----
        reset()
        mate.hp = 100
        cast(2, mate)                          # 治愈术
        ck("治愈术仍能加玩家血（本次改动不碰辅助系）",
           mate.hp > 100 or mate.inc_healing > 0,
           f"hp={mate.hp} inc={mate.inc_healing}")
        reset()
        hp0 = mate.hp
        cast(20, mate)                         # 诱惑之光：仍只认怪
        ck("诱惑之光对玩家仍无效（仍限 Monster）", mate.hp == hp0,
           f"dmg={hp0 - mate.hp}")

        # ---- 打敌方宝宝：受害者侧 last_hiter 记仇仍生效（Monster 路径不变）----
        reset()
        pet_name = ("骷髅" if "骷髅" in w.monster_templates
                    else "变异骷髅" if "变异骷髅" in w.monster_templates else None)
        pet = w.spawn_summon(mate, pet_name) if pet_name else None
        ck("存在可当目标的敌方宝宝", pet is not None)
        if pet is not None:
            pspot = w._free_near(mate.map, mate.x + 1, mate.y, 2)
            pet.x, pet.y = pspot[0], pspot[1]
            pet.max_hp = pet.hp = 4000
            cast(11, pet)
            ck("魔法打敌方宝宝照旧记仇（last_hiter/target_id = 施法者）",
               pet.last_hiter_id == p.id and pet.target_id == p.id,
               f"last_hiter={pet.last_hiter_id} target={pet.target_id}")

        # ---- 6 施毒术 vs 玩家（还原原版：Magic.pas:357 闸门只有 IsProperTarget）----
        from pyserver.util import POISON_INTERVAL_MS, U_BUJUK
        powders = {}
        for tt in w.item_templates.values():
            if tt.stdMode == 25 and tt.shape in (1, 2):
                powders.setdefault(tt.shape, tt)
        ck("毒药粉夹具存在（Shape=1 绿毒 / Shape=2 红毒）",
           set(powders) == {1, 2}, f"shapes={sorted(powders)}")

        def equip_powder(shape: int) -> bool:
            tt = powders.get(shape)
            if tt is None:
                return False
            p.equipment[U_BUJUK] = w.new_item_instance(tt, 5000)
            return True

        if equip_powder(1):
            reset()
            mate.poison_ticks = mate.poison_damage = 0
            mate.last_poison_at = 0
            mate.health_tick = 5000
            mate.spell_tick = 5000
            mate.hp = mate.max_hp = 4000
            p.target_id = -1
            train0 = p.skills[6]["train"]
            cast(6, mate)
            ck("施毒术（绿毒）能给玩家上毒状态（Magic.pas:368 POISON_DECHEALTH）",
               mate.poison_ticks > 0 and mate.poison_damage > 0,
               f"ticks={mate.poison_ticks} dmg={mate.poison_damage}")
            ck("施毒术对玩家也 SetTargetCreat（Magic.pas:378）",
               p.target_id == mate.id, f"target_id={p.target_id}")
            ck("施毒术打玩家也涨熟练度（Magic.pas:375 RC_PLAYOBJECT 或 RC_ANIMAL）",
               p.skills[6]["train"] > train0, f"train={p.skills[6]['train']}")
            ck("中毒玩家收到原版提示（ObjBase.pas:22752-22753 / M2Share.pas:2972）",
               any("你中毒了" in (m.get("text") or "") for m in s2.messages),
               f"texts={[m.get('text') for m in s2.messages][:3]}")
            hp0 = mate.hp
            w._apply_poison(mate, now_ms() + POISON_INTERVAL_MS + 10)
            ck("绿毒每跳对玩家掉血（ObjBase.pas:4255-4261，2500ms/跳）",
               mate.hp < hp0, f"hp {hp0} → {mate.hp}")
            # 玩家毒状态必须能在 world.tick 里自己跑起来（活服的真实路径）
            cast(6, mate)
            ticks_seen = []
            tnow = now_ms() + POISON_INTERVAL_MS + 20
            for _ in range(6):
                tnow += POISON_INTERVAL_MS + 20      # 合成时钟推进，才能连着跳
                w.tick(tnow)
                ticks_seen += [m.get("poisonDamage") for m in s2.messages
                               if m.get("type") == "stats" and m.get("id") == mate.id
                               and m.get("poisonDamage")]
            ck("world.tick 驱动玩家绿毒跳（活服同一路径下发 poisonDamage）",
               len(ticks_seen) >= 2, f"ticks={ticks_seen}")
            ck("绿毒每跳清零玩家回血/回蓝计时（ObjBase.pas:4262-4263）",
               mate.health_tick == 0 and mate.spell_tick == 0,
               f"health_tick={mate.health_tick} spell_tick={mate.spell_tick}")
            # 毒人 = 动手（RM_POISON 双方玩家 → SetPKFlag/SetLastHiter :4607-4611）
            reset()
            mate.poison_ticks = mate.poison_damage = 0
            mate.poison_hiter_id = -1
            p.illegal_attack_until = 0
            p.pk_point = 0
            cast(6, mate)
            ck("施毒术毒玩家给施法者置灰名（SetPKFlag 等价，受害者可正当防卫）",
               p.illegal_attack_until > now_ms(), f"gray={p.illegal_attack_until}")
            ck("下毒者被记进 poison_hiter_id", mate.poison_hiter_id == p.id,
               f"hiter={mate.poison_hiter_id}")
            mate.hp = 3
            tnow = now_ms() + POISON_INTERVAL_MS + 10
            for _ in range(5):
                w._apply_poison(mate, tnow)
                tnow += POISON_INTERVAL_MS + 10
            ck("被毒死的玩家把 PK 点算给下毒者（_apply_poison → kill_player）",
               p.pk_point >= PK_POINT_PER_KILL, f"pk={p.pk_point} hp={mate.hp}")
            mate.dead = False
            mate.alive = True
            mate.hp = mate.max_hp = 4000
            p.pk_point = 0
            p.illegal_attack_until = 0
            # 红毒：状态挂上 + StruckDamage 的 ×1.2（ObjBase.pas:22472-22475）
            equip_powder(2)
            reset()
            mate.poison_armor_until = 0
            mate.hp = mate.max_hp = 9000
            d_plain = service._direct_magic(p, mate, 400, 33, now_ms())
            mate.poison_armor_until = now_ms() + 30_000
            mate.hp = mate.max_hp = 9000
            d_red = service._direct_magic(p, mate, 400, 33, now_ms())
            ck("红毒对玩家挂上状态（POISON_DAMAGEARMOR）",
               mate.poison_armor_until > now_ms())
            ck("红毒放大玩家所受魔法伤害 ×1.2（ObjBase.pas:22472-22475）",
               d_plain > 0 and d_red > d_plain, f"{d_plain} → {d_red}")
            equip_powder(1)
            # 闸门：和平模式 / 同队都不能毒人
            reset()
            p.attack_mode = 0
            mate.poison_ticks = mate.poison_damage = 0
            cast(6, mate)
            ck("和平模式下不能毒玩家（同近战/其他魔法同一份闸门）",
               mate.poison_ticks == 0
               and any("和平模式" in (m.get("text") or "") for m in s1.messages),
               f"ticks={mate.poison_ticks} texts={[m.get('text') for m in s1.messages][:3]}")
            p.attack_mode = 1
            reset()
            party = w.create_party(p.id, mate.id)
            mate.poison_ticks = mate.poison_damage = 0
            cast(6, mate)
            ck("同队队友不能被施毒术（ObjBase.pas:21441-21450 HAM_GROUP）",
               mate.poison_ticks == 0
               and any("队友" in (m.get("text") or "") for m in s1.messages),
               f"ticks={mate.poison_ticks} party={len(party.member_ids)}")
            w.leave_party(p.id)
            w.leave_party(mate.id)
            # PvE 不回归：毒怪照旧
            # 2026-12-03：守卫系(race112)现被前端/服务端排除为法术目标
            # （用户「不要攻击弓箭手」定制），此靶怪须临时改成非守卫 race，
            # 否则测的是「守卫能否被毒」，与本用例意图（PvE 毒链路不回归）无关。
            reset()
            monster.race = 83   # 稻草人 race（非 GUARD_RACES）
            monster.poison_ticks = monster.poison_damage = 0
            monster.x, monster.y = p.x + 1, p.y
            monster.alive = True
            cast(6, monster)
            ck("施毒术毒怪不回归（PvE 路径未变）",
               monster.poison_ticks > 0 and monster.poison_damage > 0,
               f"ticks={monster.poison_ticks}")

        # ---- 23/33 的范围魔法：施法者记目标（Magic.pas:1183）----
        reset()
        mate.hp = mate.max_hp = 4000
        mate.poison_armor_until = 0
        mate.x, mate.y = p.x + 1, p.y
        monster.x, monster.y = p.x + 1, p.y + 1
        monster.alive = True
        monster.hp = monster.max_hp = 4000
        monster.target_id = monster.last_hiter_id = -1
        p.target_id = -1
        cast(33, mate)
        ck("冰咆哮后施法者 target_id = 圈内目标（Magic.pas:1183，BaseObject=施法者）",
           p.target_id in (mate.id, monster.id), f"target_id={p.target_id}")
        ck("范围魔法打怪仍让怪转火施法者（RM_MAGSTRUCK→SetLastHiter 不回归）",
           monster.last_hiter_id == p.id and monster.target_id == p.id,
           f"last_hiter={monster.last_hiter_id} target={monster.target_id}")
        reset()
        p.target_id = -1
        cast(24, mate)
        ck("地狱雷光不改施法者 target_id（Magic.pas:1209 SetTargetCreat 被注释）",
           p.target_id == -1, f"target_id={p.target_id}")

        # ---- 击杀走死亡链路 ----
        reset()
        mate.hp = 5
        p.pk_point = 0
        cast(11, mate)
        ck("雷电补刀打死玩家 → 死亡链路（kill_player）",
           mate.dead and not mate.alive, f"hp={mate.hp} dead={mate.dead}")
        ck("魔法击杀同样 +PK 点（近战同一结算）",
           p.pk_point >= PK_POINT_PER_KILL, f"pk_point={p.pk_point}")
        ck("死亡广播到旁观会话",
           any(m.get("type") == "death" and m.get("id") == mate.id
               for m in s1.messages + s2.messages))
    except Exception as e:
        import traceback
        traceback.print_exc()
        check(f"run_magic_pvp 异常: {type(e).__name__}: {e}", False, results)
    finally:
        db.close()
        for suffix in ("", "-wal", "-shm"):
            q = Path(str(db_path) + suffix)
            if q.exists():
                q.unlink()
    print("\n=== 攻击魔法 vs 玩家（还原原版魔法 PvP）===")
    for name, ok, *detail in results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}"
              + (f"  {detail[0]}" if detail else ""))
    failed = sum(1 for _, ok in results if not ok)
    print(f"  魔法 PvP 小计: {len(results) - failed} PASS / {failed} FAIL")
    return failed


def run_live(port: int) -> int:
    try:
        ws = WS("127.0.0.1", port, "/ws", timeout=0.5)
    except (OSError, RuntimeError) as e:
        print(f"连接 127.0.0.1:{port} 失败: {e}")
        return 2
    try:
        ws.send({"type": "ping"})
        got = ws.drain(4)
        ok = any(m.get("type") == "pong" for m in got)
        print(f"实时 WS ping→pong: {'PASS' if ok else 'FAIL'}")
        return 0 if ok else 1
    finally:
        ws.close()


def main() -> int:
    ap = argparse.ArgumentParser(description="全消息 handler 覆盖测试")
    ap.add_argument("--live", type=int, metavar="PORT", help="追加真实 WS 冒烟")
    a = ap.parse_args()
    failed = (run_offline() + run_success_paths() + run_bots()
              + run_guard_summon() + run_magic_pvp())
    code = 0 if failed == 0 else 1
    if a.live and code == 0:
        code = run_live(a.live)
    return code


if __name__ == "__main__":
    sys.exit(main())
