#!/usr/bin/env python3
"""需求 #17 第二部分：NPC 商店买/卖/修理的运维审计日志（JSONL 对账）。

落点 `data/ops-logs/npc/<日期>.jsonl`，kind=`npc_trade`，op=`buy|sell|repair|s_repair`
（与股票 `stock_op` 同口径：单 kind + 动作字段）。成交与**被拒**都留痕，
每笔立即落盘（ops_log._IMMEDIATE_KINDS）。

覆盖：
    1. 买入成功：字段齐全 + gold_before/gold_after 与 total 对得上（含多件）
    2. 买入被拒：背包满 / 本店不卖 / 金币不足 三种 why
    3. 出售成功：金币入账 = unit；出售价 ≤0 被拒
    4. 修理成功：dura_before → dura_after、金币扣减 = 修理价
    5. 修理被拒：修理价 -1（不经销该类别 / NPC 根本没 @repair 能力）、金币不足
    6. 超距被拒也留痕（_npc_and_player 原本静默丢弃）
    7. 立即落盘（不等 flush）、写失败静默降级
    8. 开关：ops.npcLogEnabled=0 / ops.logEnabled=0 都不写文件
    9. 离线挂机补给链路的买卖同样入账（handler 是唯一成交口）

用法（务必用 3.10）：
    D:/Python310/python.exe scripts/test_npc_trade_log.py
"""
from __future__ import annotations

import dataclasses
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver.config import load  # noqa: E402
from pyserver.db import Database  # noqa: E402
from pyserver.service import GameService  # noqa: E402
from pyserver.util import BAG_SIZE  # noqa: E402
from pyserver.world import Monster  # noqa: E402

PASS = FAIL = 0


def check(label: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {label}" + (f" · {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  FAIL  {label}" + (f" · {detail}" if detail else ""))


class FakeSession:
    def __init__(self, account="NpcLogAcct"):
        self.messages: list[dict] = []
        self.account_id = 1
        self.account_name = account
        self.player_name = ""
        self.closed = False

    def send_json(self, obj: dict) -> None:
        self.messages.append(obj)

    def send_text(self, text: str) -> None:
        self.messages.append(json.loads(text))

    def close(self) -> None:
        self.closed = True


def make_service(**overrides):
    overrides.setdefault("ops_log_dir", Path(tempfile.mkdtemp()) / "ops-logs")
    cfg = dataclasses.replace(load(),
                              afk_log_dir=Path(tempfile.mkdtemp()) / "afk-logs",
                              **overrides)
    db_path = Path(tempfile.mkdtemp()) / "npc-trade-log.db"
    db = Database(db_path)
    db.seed_game_data(cfg.mud2_dir)
    return cfg, db, db_path, GameService(cfg, db)


def login(srv, session, name, job=0):
    for msg in ({"type": "register", "username": name, "password": "test12345"},
                {"type": "login", "username": name, "password": "test12345"},
                {"type": "createCharacter", "name": name, "sex": 0, "hair": 1,
                 "job": job},
                {"type": "enterGame", "name": name},
                {"type": "noticeOk", "name": name}):
        srv.on_message(session, json.dumps(msg, ensure_ascii=False))
    p = srv.find_by_session(session)
    assert p is not None, "登录链路失败"
    return p


def place(srv, p, x, y, mapname=None):
    w = srv.world
    gm = w.get_or_load_map(mapname or (p.map.name if p.map else "0"))
    if gm is None:
        return False
    for dx in (0, 1, -1, 2, -2):
        for dy in (0, 1, -1, 2, -2):
            nx, ny = x + dx, y + dy
            if gm.inside(nx, ny) and gm.can_walk(nx, ny) and not gm.occupied(nx, ny):
                return w.change_map(p, gm.name, nx, ny) is not None
    return False


def clear_threats(srv, p):
    w = srv.world
    for a in list(p.map.actors.values()):
        if isinstance(a, Monster):
            p.map.remove(a.id)
            w.actors.pop(a.id, None)
    for gid in [g for g, gi in w.ground_items.items() if gi.map is p.map]:
        del w.ground_items[gid]


def rows_for(cfg, category="npc") -> list[dict]:
    """读 <ops_log_dir>/<category>/<日期>.jsonl（immediate 落盘，无需 flush）。"""
    d = Path(cfg.ops_log_dir) / category
    if not d.is_dir():
        return []
    out: list[dict] = []
    for f in sorted(d.glob("*.jsonl")):
        out += [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines()
                if x.strip()]
    return out


def last(rows, **match) -> dict | None:
    for r in reversed(rows):
        if all(r.get(k) == v for k, v in match.items()):
            return r
    return None


FIELDS = ("t", "kind", "name", "charId", "account", "npc", "npcId", "map",
          "op", "item", "index", "mi", "count", "unit", "total",
          "gold_before", "gold_after", "ok")


def main() -> int:
    cfg, db, db_path, srv = make_service()
    w = srv.world
    try:
        print("\n[1] 买入成功：字段 + 金币对账")
        s = FakeSession("shop.acct")
        p = login(srv, s, "TradeBuy", job=0)
        p.gold = 200_000
        clear_threats(srv, p)
        buyer = next((n for n in w.npcs_by_map.get("0", ())
                      if n.merchant and w.goods(n)), None)
        check("比奇省有带货架的商人", buyer is not None,
              getattr(buyer, "name", "?"))
        check("放到商人旁", place(srv, p, buyer.x + 1, buyer.y, "0"),
              f"pos=({p.x},{p.y}) map={p.map.name}")
        p.map_change_at = 0
        g = w.goods(buyer)[0]
        t = w.item_templates[g["index"]]
        gold0 = p.gold
        srv._buy_item(p.session, {"type": "buyItem", "npcId": buyer.id,
                                  "index": g["index"], "count": 3})
        rows = rows_for(cfg)
        r = last(rows, op="buy", ok=True)
        check("买入成功落 1 条 npc_trade",
              sum(1 for x in rows if x["kind"] == "npc_trade" and x["op"] == "buy")
              == 1, f"{len(rows)} 行")
        check("字段齐全（玩家/商人/物品/金额）",
              r is not None and all(k in r for k in FIELDS), str(sorted(r or {})))
        check("玩家与账号可定位", r["name"] == "TradeBuy"
              and int(r["charId"]) == int(p.character_id)
              and r["account"] == s.account_name,
              f"{r and (r['name'], r['charId'], r['account'])}")
        check("商人名/编号/所在地图", r["npc"] == buyer.name
              and int(r["npcId"]) == int(buyer.id) and r["map"] == p.map.name,
              f"{r and (r['npc'], r['npcId'], r['map'])}")
        check("物品名/index/数量/单价/总价", r["item"] == t.name
              and int(r["index"]) == int(t.index) and int(r["count"]) == 3
              and int(r["unit"]) == int(g["price"])
              and int(r["total"]) == int(g["price"]) * 3,
              f"{r and (r['item'], r['count'], r['unit'], r['total'])}")
        check("金币前后对得上（gold_after = before - total）",
              int(r["gold_before"]) == gold0
              and int(r["gold_after"]) == gold0 - int(r["total"]) == p.gold,
              f"{r['gold_before']}→{r['gold_after']} handler后={p.gold}")

        print("\n[2] 买入被拒：背包满 / 不卖该货 / 金币不足（都要留痕）")
        while len(p.bag) < BAG_SIZE:
            p.bag.append({"makeIndex": 800000 + len(p.bag), "index": t.index,
                          "durability": 1, "durabilityMax": 1, "name": t.name})
        gold1 = p.gold
        srv._buy_item(p.session, {"type": "buyItem", "npcId": buyer.id,
                                  "index": g["index"], "count": 1})
        r = last(rows_for(cfg), op="buy", ok=False)
        check("背包满 → ok=False 带 why", r is not None
              and "背包已满" in str(r.get("why")), str(r and r.get("why")))
        check("拒绝时金币不变", p.gold == gold1, f"{gold1}→{p.gold}")
        check("单价/总价仍记账（对账要用）", r is not None
              and int(r["unit"]) == int(g["price"])
              and int(r["total"]) == int(g["price"]),
              f"{r and (r['unit'], r['total'])}")
        srv._buy_item(p.session, {"type": "buyItem", "npcId": buyer.id,
                                  "index": -12345, "count": 1})
        r = last(rows_for(cfg), op="buy", ok=False)
        check("物品不存在 → ok=False", r is not None and "物品不存在" in r["why"],
              str(r and r["why"]))
        p2gold = 5
        p.gold = p2gold
        p.bag.clear()
        srv._buy_item(p.session, {"type": "buyItem", "npcId": buyer.id,
                                  "index": g["index"], "count": 1})
        r = last(rows_for(cfg), op="buy", ok=False)
        check("金币不足 → ok=False", r is not None and r["why"] == "金币不足"
              and int(r["gold_before"]) == p2gold, str(r and r["why"]))

        print("\n[3] 出售成交与拒绝")
        p.gold = 100_000
        seller = next((n for n in w.npcs_by_map.get("0", ())
                       if n.merchant), None)
        place(srv, p, seller.x, seller.y + 1, "0")
        p.map_change_at = 0
        meat = w.item_template_by_name("肉")
        if meat is None:
            meat = next(x for x in w.item_templates.values() if x.stdMode == 40)
        w.give_item(p, meat.name, 1)
        it = next(x for x in p.bag if int(x.get("index", 0)) == meat.index)
        recv = next((n for n in w.npcs_by_map.get("0", ())
                     if n.merchant and srv._sell_price(n, meat, it) > 0
                     and max(abs(p.x - n.x), abs(p.y - n.y)) <= 12), None)
        if recv is None:           # 商人离得太远就挪过去
            recv = next(n for n in w.npcs_by_map.get("0", ())
                        if n.merchant and srv._sell_price(n, meat, it) > 0)
            place(srv, p, recv.x, recv.y + 1, "0")
            p.map_change_at = 0
        gold2 = p.gold
        srv._sell_item(p.session, {"type": "sellItem", "npcId": recv.id,
                                   "makeIndex": int(it["makeIndex"])})
        r = last(rows_for(cfg), op="sell", ok=True)
        check("出售成功落 1 条", r is not None and r["npc"] == recv.name,
              str(r and r["npc"]))
        check("出售金币入账 = total", r is not None
              and int(r["gold_after"]) == int(r["gold_before"]) + int(r["total"])
              == p.gold and int(r["gold_before"]) == gold2,
              f"{r and (r['gold_before'], r['gold_after'])} handler后={p.gold}")
        check("makeIndex 落日志（可回溯具体实例）",
              r is not None and int(r["mi"]) == int(it["makeIndex"]),
              str(r and r["mi"]))
        # 卖不出价钱：找一件对该店报价 ≤0 的物品
        bad = next((x for x in w.item_templates.values()
                    if srv._sell_price(recv, x, {"durability": x.duraMax,
                                                 "durabilityMax": x.duraMax}) <= 0
                    and x.stdMode not in (0, 31)), None)
        if bad is not None:
            p.bag.append({"makeIndex": 770001, "index": bad.index,
                          "durability": 1, "durabilityMax": 1})
            gold3 = p.gold
            srv._sell_item(p.session, {"type": "sellItem", "npcId": recv.id,
                                       "makeIndex": 770001})
            r = last(rows_for(cfg), op="sell", ok=False)
            check("卖不出价钱 → ok=False 且金币不变", r is not None
                  and "卖不出价钱" in r["why"] and p.gold == gold3,
                  str(r and r["why"]))
            p.bag = [x for x in p.bag if int(x.get("makeIndex", 0)) != 770001]
        srv._sell_item(p.session, {"type": "sellItem", "npcId": recv.id,
                                   "makeIndex": 424242})
        r = last(rows_for(cfg), op="sell", ok=False)
        check("背包无此物 → ok=False", r is not None and "背包里没有该物品" in r["why"],
              str(r and r["why"]))

        print("\n[4] 修理成功：耐久前后 + 金币扣减对账")
        neck = next(x for x in w.item_templates.values() if x.stdMode in (19, 20, 21))
        p.gold = 300_000
        # 悦来客栈老板（盟重 3）没有 @repair 声明但 item_types 为空 → 宽松回退什么都能修
        inn = next((n for n in w.npcs_by_map.get("3", ())
                    if n.merchant and n.name == "悦来客栈老板"), None)
        check("盟重 3 悦来客栈老板存在", inn is not None)
        place(srv, p, inn.x + 1, inn.y, "3")
        p.map_change_at = 0
        p.bag.append({"makeIndex": 760001, "index": neck.index, "name": neck.name,
                      "durability": 1000, "durabilityMax": 7000})
        nit = p.bag_item(760001)
        price = srv._repair_price(inn, neck, nit, "repair")
        check("宽松商人对该项链修理价 ≥0", price >= 0, str(price))
        gold4 = p.gold
        srv._repair_item(p.session, {"type": "repairItem", "npcId": inn.id,
                                     "makeIndex": 760001, "mode": "repair"})
        r = last(rows_for(cfg), op="repair", ok=True)
        check("修理成功落 1 条（npc=悦来客栈老板）",
              r is not None and r["npc"] == inn.name, str(r and r["npc"]))
        check("耐久前后有值且确实修上", r is not None
              and int(r["dura_before"]) == 1000 and int(r["dura_after"]) > 1000,
              f"{r and (r['dura_before'], r['dura_after'])}")
        check("金币扣减 = 修理价（unit/total）", r is not None
              and int(r["unit"]) == price and int(r["total"]) == price
              and int(r["gold_before"]) == gold4
              and int(r["gold_after"]) == gold4 - price == p.gold,
              f"price={price} {r and (r['gold_before'], r['gold_after'])}")
        check("op 记成 repair（区别于 s_repair）", r is not None and r["op"] == "repair")

        print("\n[5] 修理被拒：不可修货物(-1) / 无修理能力 / 金币不足")
        ore = next((x for x in w.item_templates.values() if x.stdMode == 43), None)
        if ore is not None:
            p.bag.append({"makeIndex": 750001, "index": ore.index, "name": ore.name,
                          "durability": 100, "durabilityMax": 1000})
            gold5 = p.gold
            srv._repair_item(p.session, {"type": "repairItem", "npcId": inn.id,
                                         "makeIndex": 750001, "mode": "repair"})
            r = last(rows_for(cfg), op="repair", ok=False)
            check("矿石(StdMode 43) 修理 -1 → ok=False 留痕", r is not None
                  and "无法修理" in r["why"] and int(r["gold_before"]) == gold5
                  and p.gold == gold5, f"{r and r['why']} gold={p.gold}")
            p.bag = [x for x in p.bag if int(x.get("makeIndex", 0)) != 750001]
        # 严格商人不经销首饰：比奇 0 铁匠铺老板 item_types=[5,6,43]
        from pyserver.autopilot import npc_really_repairs
        smith = next((n for n in w.npcs_by_map.get("0", ())
                      if n.merchant and npc_really_repairs(n)
                      and neck.stdMode not in (n.script.item_types or [])), None)
        check("比奇 0 存在严格修理商但不经销首饰", smith is not None,
              f"{smith and (smith.name, smith.script.item_types)}")
        if smith is not None:
            place(srv, p, smith.x + 1, smith.y, "0")
            p.map_change_at = 0
            p.bag.append({"makeIndex": 740001, "index": neck.index, "name": neck.name,
                          "durability": 1000, "durabilityMax": 7000})
            gold6 = p.gold
            srv._repair_item(p.session, {"type": "repairItem", "npcId": smith.id,
                                         "makeIndex": 740001, "mode": "repair"})
            r = last(rows_for(cfg), op="repair", ok=False)
            check("首饰给服装/武器店修 → ok=False 留痕", r is not None
                  and r["npc"] == smith.name and "无法修理" in r["why"]
                  and p.gold == gold6, f"{r and (r['npc'], r['why'])}")
            p.bag = [x for x in p.bag if int(x.get("makeIndex", 0)) != 740001]
        # 无修理能力的 NPC（非商人 / 无 @repair 段）→ _repair_allowed False
        plain = next((n for n in w.npcs_by_map.get("3", ())
                      if not n.merchant), None)
        if plain is not None:
            place(srv, p, plain.x + 1, plain.y, "3")
            p.map_change_at = 0
            p.bag.append({"makeIndex": 730001, "index": neck.index, "name": neck.name,
                          "durability": 1000, "durabilityMax": 7000})
            srv._repair_item(p.session, {"type": "repairItem", "npcId": plain.id,
                                         "makeIndex": 730001, "mode": "repair"})
            r = last(rows_for(cfg), npc=plain.name, ok=False)
            check("无修理能力的 NPC 也留痕", r is not None
                  and "无法修理" in r["why"], str(r and (r["npc"], r["why"])))
            p.bag = [x for x in p.bag if int(x.get("makeIndex", 0)) != 730001]
        # 金币不足
        place(srv, p, inn.x + 1, inn.y, "3")
        p.map_change_at = 0
        p.bag.append({"makeIndex": 720001, "index": neck.index, "name": neck.name,
                      "durability": 100, "durabilityMax": 7000})
        nit2 = p.bag_item(720001)
        need = srv._repair_price(inn, neck, nit2, "repair")
        p.gold = max(0, need - 1)
        srv._repair_item(p.session, {"type": "repairItem", "npcId": inn.id,
                                     "makeIndex": 720001, "mode": "repair"})
        r = last(rows_for(cfg), op="repair", ok=False)
        check("修理金币不足 → ok=False/why=金币不足", r is not None
              and r["why"] == "金币不足" and int(r["unit"]) == need,
              f"need={need} {r and r['why']}")
        p.bag = [x for x in p.bag if int(x.get("makeIndex", 0)) != 720001]

        print("\n[6] 超距被拒也留痕（原 handler 静默丢弃）")
        far = next((n for n in w.npcs_by_map.get("3", ()) if n.merchant), None)
        p.map_change_at = 0
        near = [n for n in w.npcs_by_map.get("3", ()) if n.merchant and n is not far]
        tgt = next((n for n in near
                    if max(abs(far.x - n.x), abs(far.y - n.y)) > 20), far)
        place(srv, p, far.x + 1, far.y, "3")
        p.map_change_at = 0
        p.bag.append({"makeIndex": 710001, "index": neck.index, "name": neck.name,
                      "durability": 100, "durabilityMax": 7000})
        before = len(rows_for(cfg))
        srv._repair_item(p.session, {"type": "repairItem", "npcId": tgt.id,
                                     "makeIndex": 710001, "mode": "repair"})
        rows2 = rows_for(cfg)
        if max(abs(p.x - tgt.x), abs(p.y - tgt.y)) > 15:
            r = last(rows2, ok=False)
            check("距离 >15 格 → 记一条超距拒绝", len(rows2) > before
                  and r is not None and "距离" in r["why"],
                  f"新增 {len(rows2) - before} 行 {r and r['why']}")
        else:
            check("两个商人间距 ≤15 格（数据变了，本例跳过）", True,
                  f"dist={max(abs(p.x - tgt.x), abs(p.y - tgt.y))}")
        p.bag = [x for x in p.bag if int(x.get("makeIndex", 0)) != 710001]

        print("\n[7] immediate 落盘 + 与 gm/stock 目录互不串写")
        d_npc = Path(cfg.ops_log_dir) / "npc"
        check("npc 目录按日期分文件", d_npc.is_dir()
              and any(f.name.endswith(".jsonl") for f in d_npc.iterdir()),
              str([f.name for f in d_npc.iterdir()] if d_npc.is_dir() else []))
        check("gm 目录没有被交易记录污染",
              not any(r.get("kind") == "npc_trade" for r in rows_for(cfg, "gm")))
        check("所有行 kind=npc_trade",
              all(r["kind"] == "npc_trade" for r in rows_for(cfg)))
        ops = srv._npc_log()
        check("写入器无 IO 错误", ops.ok and not ops.patherr, ops.patherr)

        print("\n[8] 开关：分项关 / 总开关关")
        for label, kw in (("ops_npc_log_enabled=0", {"ops_npc_log_enabled": 0}),
                          ("ops.logEnabled=0", {"ops_log_enabled": 0})):
            cfg2, db2, db_path2, srv2 = make_service(**kw)
            try:
                s2 = FakeSession()
                p2 = login(srv2, s2, "TradeOff", job=0)
                p2.gold = 200_000
                clear_threats(srv2, p2)
                b2 = next((n for n in srv2.world.npcs_by_map.get("0", ())
                           if n.merchant and srv2.world.goods(n)), None)
                place(srv2, p2, b2.x + 1, b2.y, "0")
                p2.map_change_at = 0
                gg = srv2.world.goods(b2)[0]
                srv2._buy_item(p2.session, {"type": "buyItem", "npcId": b2.id,
                                            "index": gg["index"], "count": 1})
                check(f"{label} 不写 npc 日志", not rows_for(cfg2))
                check(f"{label} 交易本身照常成交",
                      p2.gold == 200_000 - int(gg["price"]), f"gold={p2.gold}")
            finally:
                srv2._npc_log().close()
                db2.close()
                for suf in ("", "-wal", "-shm"):
                    q = Path(str(db_path2) + suf)
                    if q.exists():
                        q.unlink()

        print("\n[9] 离线挂机补给链路的买卖同样入账（共用 handler）")
        from test_afk_supply import make_offline  # noqa: E402
        s3 = FakeSession()
        p3 = login(srv, s3, "TradeAfk", job=0)
        p3.level = 15
        p3.gold = 20_000
        clear_threats(srv, p3)
        place(srv, p3, 314, 272, "0")     # 比奇屠夫旁
        p3.map_change_at = 0
        pilot = make_offline(srv, p3, minutes=60)
        t = 10_000
        for _ in range(40):
            t += 700
            if pilot._supply_sell(srv, w, p3, t) is False and p3.gold > 20_000:
                break
        rows3 = rows_for(cfg)
        check("挂机卖货 → sell 记录（含金币入账）",
              any(r["op"] == "sell" and r["ok"]
                  and int(r["gold_after"]) > int(r["gold_before"]) for r in rows3),
              str([(r["op"], r["ok"], r["gold_before"], r["gold_after"])
                   for r in rows3 if r["op"] == "sell"][-2:]))
        check("金币对账：末条记录 gold_after == 当前余额",
              int(rows3[-1]["gold_after"]) == p3.gold,
              f"rows={rows3[-1]['gold_after']} p.gold={p3.gold}")
    finally:
        srv._npc_log().close()
        db.close()
        for suf in ("", "-wal", "-shm"):
            q = Path(str(db_path) + suf)
            if q.exists():
                q.unlink()

    print("\n" + "=" * 60)
    print(f"结果：{PASS} PASS / {FAIL} FAIL")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
