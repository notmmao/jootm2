#!/usr/bin/env python3
"""离线交易所单测（需求 #20，纯 stdlib，D:/Python310/python.exe）。

覆盖 docs/EXCHANGE-PLAN-20261213.md §五 的 13 个验收点：
上架（背包/仓库）、非离线/挂机中拒绝、价格非法、超 10 格、账号 override、
买入原子（金币不足/足额）、95/5 恒等、防自购、下架退仓/退包/都满拒绝、
仓库超限只取不存、卖家离线入账、列表属性字段齐、审计每操作一条含被拒。

临时库/日志一律在 data/tmp/，跑完自清。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver.afk_dash import AfkDash                       # noqa: E402
from pyserver.db import Database                            # noqa: E402
from pyserver.exchange import ExchangeService, credited_for  # noqa: E402
from pyserver.handlers_social import SocialHandlers          # noqa: E402
from pyserver.templates import dumps                         # noqa: E402

P = F = 0


def check(name, cond, detail=""):
    global P, F
    ok = bool(cond)
    P, F = P + ok, F + (not ok)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))


class StubWorld:
    """只提供交易所/仓管需要的 world 接口。"""

    def __init__(self):
        self.item_templates = {
            101: SimpleNamespace(name="测试铁剑", stdMode=5, looks=10,
                                 dcMin=5, dcMax=10, mcMin=0, mcMax=0,
                                 scMin=0, scMax=0, acMin=0, acMax=0,
                                 macMin=0, macMax=0),
            102: SimpleNamespace(name="金创药", stdMode=0, looks=7,
                                 dcMin=0, dcMax=0, mcMin=0, mcMax=0,
                                 scMin=0, scMax=0, acMin=0, acMax=0,
                                 macMin=0, macMax=0),
        }
        self.online_name = None          # 设成角色名 = 在线/挂机中

    def player(self, name):
        if name == self.online_name:
            return getattr(self, "online_player", None) or object()
        return None

    def players(self):
        p = getattr(self, "online_player", None)
        return [p] if p is not None and self.online_name else []

    def send_system(self, p, text):
        self.last_system = text


def make_service(db: Database, log_dir: Path, world: StubWorld | None = None):
    stub = SimpleNamespace()
    stub.db = db
    stub.world = world or StubWorld()
    stub.config = SimpleNamespace(
        ops_log_dir=log_dir, ops_exchange_log_enabled=1,
        exchange_max_slots=10,
        afk_dash_enabled=1, afk_dash_vip_enabled=0, afk_dash_min_level=1,
        afk_dash_maps=(), afk_dash_events_limit=80,
    )
    stub.exchange = ExchangeService(stub)
    stub.afk_dash = AfkDash(stub)
    return stub


def new_char(db: Database, name: str, gold: int = 1000,
             bag: list | None = None, storage: list | None = None,
             level: int = 40):
    acc = db.register(name + "_acct", "pw")
    cid = db.insert_character({
        "account_id": acc.id, "name": name, "sex": 0, "hair": 1, "job": 0,
        "level": level, "exp": 0, "map_name": "0", "x": 1, "y": 1, "dir": 0,
        "hp": 100, "mp": 100, "gold": gold, "home_map": "0", "home_x": 1,
        "home_y": 1, "items": bag or [], "storage": storage or [],
        "skills": "[]", "quick_slots": [], "created_at": int(time.time() * 1000)})
    return cid, acc


def item(mi: int, index: int = 101, **extra) -> dict:
    d = {"makeIndex": mi, "index": index, "slot": -1,
         "durability": 5, "durabilityMax": 10}
    d.update(extra)
    return d


def make_listing(db: Database, seller_cid: int, seller_name: str,
                 it: dict, price: int) -> int:
    cur = db.conn.execute(
        "INSERT INTO exchange_listings(seller_cid,seller_name,item_blob,item_index,"
        "price,status,listed_at) VALUES(?,?,?,?,?,'on',?)",
        (seller_cid, seller_name, dumps(it), it["index"], price,
         int(time.time() * 1000)))
    db.conn.commit()
    return int(cur.lastrowid)


def audit_count(log_dir: Path) -> int:
    base = log_dir / "exchange"
    if not base.exists():
        return 0
    return sum(len(p.read_text(encoding="utf-8").splitlines())
               for p in base.glob("*.jsonl"))


def audit_lines(log_dir: Path) -> list[dict]:
    base = log_dir / "exchange"
    if not base.exists():
        return []
    out = []
    for p in base.glob("*.jsonl"):
        out += [json.loads(line) for line in
                p.read_text(encoding="utf-8").splitlines() if line.strip()]
    return out


def main():
    tmp = ROOT / "data" / "tmp" / ("jootm2_exchange_" + str(int(time.time() * 1000)))
    tmp.mkdir(parents=True, exist_ok=True)
    log_dir = tmp / "ops"
    try:
        db = Database(tmp / "test.db")
        world = StubWorld()
        svc = make_service(db, log_dir, world)
        ex = svc.exchange

        # ---- 1. 95/5 恒等 ----
        print("[1] 手续费 95/5 恒等")
        for price in (100, 1, 3, 7, 999, 10000):
            credited, fee = credited_for(price)
            check(f"price={price}: credited+fee==price 且 credited=floor(95%)",
                  credited + fee == price and credited == price * 95 // 100,
                  f"credited={credited} fee={fee}")
        check("credited_for(100)==(95,5)", credited_for(100) == (95, 5))

        # ---- 2. 上架：背包 + 仓库来源 ----
        print("[2] 上架（背包/仓库来源）")
        seller, sacct = new_char(db, "卖家甲", gold=100,
                                 bag=[item(1), item(2, 102)],
                                 storage=[item(3)])
        a0 = audit_count(log_dir)
        r = ex.list_item(sacct, seller, {"from": "bag", "makeIndex": 1, "price": 100})
        check("背包件上架成功", r.get("ok"), str(r))
        rec = db.find_character_by_id(seller)
        check("上架后背包移除该件", len(rec["items"]) == 1 and
              all(i["makeIndex"] != 1 for i in rec["items"]))
        row = db.conn.execute("SELECT item_blob,price,status FROM exchange_listings "
                              "WHERE id=?", (r["listingId"],)).fetchone()
        check("交易所行保存 UserItem blob / price / status=on",
              json.loads(row["item_blob"])["makeIndex"] == 1 and
              row["price"] == 100 and row["status"] == "on")
        r2 = ex.list_item(sacct, seller, {"from": "storage", "makeIndex": 3, "price": 200})
        check("仓库件上架成功", r2.get("ok"), str(r2))
        rec = db.find_character_by_id(seller)
        check("上架后仓库移除该件", len(rec["storage"]) == 0)
        check("两次上架各一条审计（共2条）", audit_count(log_dir) - a0 == 2,
              f"delta={audit_count(log_dir) - a0}")

        # ---- 3. 价格非法 / 来源非法 ----
        print("[3] 价格非法与穿戴件拒绝")
        a0 = audit_count(log_dir)
        for bad in (0, -1, 1.5, "abc", True):
            r = ex.list_item(sacct, seller,
                             {"from": "bag", "makeIndex": 2, "price": bad})
            check(f"价格 {bad!r} 拒绝", not r.get("ok"), r.get("error", ""))
        rec = db.find_character_by_id(seller)
        rec["items"].append({"makeIndex": 9, "index": 101, "slot": 1})
        db.update_character(rec)
        r = ex.list_item(sacct, seller,
                         {"from": "bag", "makeIndex": 9, "price": 100})
        check("穿戴中物品不可上架", not r.get("ok"), r.get("error", ""))
        check("5 次价格非法 + 1 次穿戴拒绝各一条审计",
              audit_count(log_dir) - a0 == 6, f"delta={audit_count(log_dir) - a0}")

        # ---- 4. 非离线 / 挂机中拒绝 ----
        print("[4] 在线/挂机中拒绝一切操作")
        world.online_name = "卖家甲"
        a0 = audit_count(log_dir)
        r = ex.list_item(sacct, seller,
                         {"from": "bag", "makeIndex": 2, "price": 100})
        check("挂机/在线中上架被拒", not r.get("ok"), r.get("error", ""))
        r = ex.delist(sacct, seller, {"listingId": r2["listingId"]})
        check("挂机/在线中下架被拒", not r.get("ok"), r.get("error", ""))
        r = ex.buy(sacct, seller, {"listingId": r2["listingId"]})
        check("挂机/在线中买入被拒", not r.get("ok"), r.get("error", ""))
        check("3 次拒绝各一条审计", audit_count(log_dir) - a0 == 3)
        world.online_name = None

        # ---- 5. 超 10 格 + 账号 override ----
        print("[5] 10 格上限与账号 override")
        s2, a2 = new_char(db, "卖家乙", gold=100,
                          bag=[item(100 + i) for i in range(12)])
        ok_n = 0
        for i in range(12):
            r = ex.list_item(a2, s2, {"from": "bag", "makeIndex": 100 + i,
                                      "price": 10 + i})
            ok_n += bool(r.get("ok"))
        check("默认上限 10：前 10 件成功、第 11/12 件拒绝",
              ok_n == 10, f"ok={ok_n}")
        s3, a3 = new_char(db, "卖家丙", gold=100,
                          bag=[item(200 + i) for i in range(3)])
        db.conn.execute("INSERT INTO dash_accounts(account_id,exchange_max_slots) "
                        "VALUES(?,2)", (a3.id,))
        db.conn.commit()
        ok3 = sum(bool(ex.list_item(a3, s3, {"from": "bag",
                                            "makeIndex": 200 + i,
                                            "price": 10}).get("ok"))
                  for i in range(3))
        check("账号 override=2 生效（只成功 2 件）", ok3 == 2, f"ok={ok3}")

        # ---- 6. 买入原子 / 95-5 / 防自购 / 卖家离线入账 ----
        print("[6] 买入原子性 / 防自购 / 卖家离线入账")
        buyer, bacct = new_char(db, "买家丁", gold=50, bag=[item(500)])
        lid = make_listing(db, seller, "卖家甲", item(600, 101, addDcMax=2), 100)
        a0 = audit_count(log_dir)
        r = ex.buy(bacct, buyer, {"listingId": lid})
        check("金币不足买入被拒", not r.get("ok"), r.get("error", ""))
        row = db.conn.execute("SELECT status FROM exchange_listings WHERE id=?",
                              (lid,)).fetchone()
        check("金币不足时 listing 仍为 on（原子回滚）", row["status"] == "on")
        # 防自购：卖家买自己的货
        r = ex.buy(sacct, seller, {"listingId": lid})
        check("防自购拒绝", not r.get("ok") and "自己" in r.get("error", ""),
              r.get("error", ""))
        # 补足金币后成功
        brec = db.find_character_by_id(buyer)
        brec["gold"] = 1000
        db.update_character(brec)
        seller_before = db.find_character_by_id(seller)["gold"]
        r = ex.buy(bacct, buyer, {"listingId": lid})
        check("足额买入成功", r.get("ok"), str(r))
        check("手续费恒等：price=100 → fee=5, credited=95",
              r.get("fee") == 5 and r.get("credited") == 95)
        brec = db.find_character_by_id(buyer)
        check("买家金币 -100", brec["gold"] == 900, f"gold={brec['gold']}")
        srec = db.find_character_by_id(seller)
        check("卖家离线 DB 直接入账 +95", srec["gold"] == seller_before + 95,
              f"{seller_before} -> {srec['gold']}")
        check("物品进买家仓库（免 makeIndex 冲突）",
              len(brec["storage"]) == 1 and brec["storage"][0]["makeIndex"] > 500)
        row = db.conn.execute("SELECT status,buyer_cid,fee,credited,sold_at "
                              "FROM exchange_listings WHERE id=?", (lid,)).fetchone()
        check("listing 标 sold 且记账齐",
              row["status"] == "sold" and row["buyer_cid"] == buyer and
              row["fee"] == 5 and row["credited"] == 95 and row["sold_at"] > 0)
        check("金币不足/自购/成交各一条审计（共3条）",
              audit_count(log_dir) - a0 == 3, f"delta={audit_count(log_dir) - a0}")

        # ---- 6b. 卖家挂单后重新登录：在线入账同步 ----
        print("[6b] 卖家在线时的金币同步")
        lid_on = make_listing(db, seller, "卖家甲", item(650), 80)
        s_before = db.find_character_by_id(seller)["gold"]
        world.online_name = "卖家甲"
        world.online_player = SimpleNamespace(character_id=seller, gold=s_before)
        buyer_on, boacct = new_char(db, "买家辛", gold=500)
        r = ex.buy(boacct, buyer_on, {"listingId": lid_on})
        check("卖家在线但买家离线 → 买入仍允许", r.get("ok"), str(r))
        check("在线卖家内存 gold 同步 +76（price=80）",
              world.online_player.gold == s_before + 76,
              f"{s_before} -> {world.online_player.gold}")
        world.online_name = None
        world.online_player = None

        # ---- 7. 列表属性字段齐 ----
        print("[7] 浏览列表属性字段")
        lid2 = make_listing(db, seller, "卖家甲",
                            item(700, 101, addDcMax=2, addAcMax=1), 300)
        st = ex.state(sacct, seller, {"sort": "priceAsc", "q": "卖家甲"})
        check("state ok / 上限状态齐", st.get("ok") and
              st["maxSlots"] == 10 and "canList" in st and
              "feeRate" in st, str(st.get("maxSlots")))
        found = [v for v in st["listings"] if v["id"] == lid2]
        check("列表含该商品", bool(found))
        v = found[0]
        need = {"name", "type", "attrs", "stats", "add", "dura", "duraMax",
                "price", "sellerName", "listedAt", "mine"}
        check("属性字段齐（名/类型/属性/耐久/价格/卖家/上架时间/我的）",
              need.issubset(v.keys()), f"keys={sorted(v.keys())}")
        check("极品词条展示正确（攻击 5-12）",
              any("攻击 5-12" in s for s in v["attrs"]), str(v["attrs"]))
        check("类型按 stdMode=5 归为武器", v["type"] == "武器", v["type"])
        check("自己的商品标 mine", v["mine"] is True)
        st_buyer = ex.state(bacct, buyer, {})
        check("他人看到 mine=False", all(not x["mine"] for x in st_buyer["listings"]))

        # ---- 8. 下架：退仓 / 退包 / 都满拒绝 ----
        print("[8] 下架退仓/退包/都满拒绝")
        s4, a4 = new_char(db, "卖家戊", gold=100,
                          storage=[item(800 + i) for i in range(38)],
                          bag=[item(900 + i) for i in range(45)])
        lid_a = make_listing(db, s4, "卖家戊", item(1000), 100)
        r = ex.delist(a4, s4, {"listingId": lid_a})
        rec4 = db.find_character_by_id(s4)
        check("仓库 38 → 下架退仓（39 格）",
              r.get("ok") and r.get("dest") == "storage" and
              len(rec4["storage"]) == 39, str(r))
        lid_b = make_listing(db, s4, "卖家戊", item(1001), 100)
        r = ex.delist(a4, s4, {"listingId": lid_b})
        rec4 = db.find_character_by_id(s4)
        check("仓库满 39 → 下架退包",
              r.get("ok") and r.get("dest") == "bag" and
              len(rec4["items"]) == 46 and len(rec4["storage"]) == 39, str(r))
        rec4["items"] = [item(2000 + i) for i in range(46)]
        db.update_character(rec4)
        lid_c = make_listing(db, s4, "卖家戊", item(1002), 100)
        r = ex.delist(a4, s4, {"listingId": lid_c})
        check("仓库+背包都满 → 下架拒绝且物品仍在交易所",
              not r.get("ok") and db.conn.execute(
                  "SELECT status FROM exchange_listings WHERE id=?",
                  (lid_c,)).fetchone()["status"] == "on", str(r))

        # ---- 9. 仓库超限只取不能存 ----
        print("[9] 仓库超限（>39）只取不存")
        s5, a5 = new_char(db, "卖家己", gold=100,
                          storage=[item(3000 + i) for i in range(40)],
                          bag=[item(3100)])
        r = svc.afk_dash.storage_put(a5, s5,
                                     [{"source": "bag", "makeIndex": 3100}])
        check("后台存仓入口拒绝（超限）", not r.get("ok") and
              "超限" in r.get("error", ""), r.get("error", ""))
        fake_self = SimpleNamespace(
            world=world, find_by_session=lambda session: fake_p)
        fake_bag = [item(3100)]
        fake_p = SimpleNamespace(
            storage=[item(3000 + i) for i in range(40)], bag=fake_bag,
            bag_item=lambda mi: next((x for x in fake_bag
                                      if x["makeIndex"] == mi), None))
        SocialHandlers._storage_store(fake_self, None, {"makeIndex": 3100})
        check("游戏内存仓 handler 拒绝（超限）",
              "超限" in getattr(world, "last_system", ""),
              getattr(world, "last_system", ""))
        check("拒绝后背包物品未移动", len(fake_p.bag) == 1 and
              len(fake_p.storage) == 40)
        # 超限仓库仍可继续被交易所买入（用例 6 已覆盖常规入仓）
        lid_d = make_listing(db, seller, "卖家甲", item(3200), 50)
        buyer_x, bxacct = new_char(db, "买家庚", gold=100,
                                   storage=[item(3300 + i) for i in range(40)])
        r = ex.buy(bxacct, buyer_x, {"listingId": lid_d})
        check("超限期间交易所买入仍可入仓（40→41 格）",
              r.get("ok") and r.get("storageOverLimit") is True and
              r.get("storageCount") == 41, str(r))

        # ---- 10. 审计内容含被拒与物品快照 ----
        print("[10] 审计每操作一条含被拒")
        lines = audit_lines(log_dir)
        denied = [e for e in lines if not e.get("ok")]
        check("审计总条数 >= 20", len(lines) >= 20, f"n={len(lines)}")
        check("被拒审计非空且 kind=exchange_op",
              len(denied) >= 10 and all(e["kind"] == "exchange_op" for e in lines),
              f"denied={len(denied)}")
        check("被拒条目有 note（拒绝原因）",
              all(e.get("note") for e in denied))
        buys = [e for e in lines if e.get("action") == "buy" and e.get("ok")]
        check("成交审计含 fee/credited/双方金币",
              bool(buys) and all(
                  e.get("fee") is not None and e.get("credited") is not None and
                  e.get("goldBefore") is not None and
                  e.get("sellerGoldAfter") is not None for e in buys),
              f"buys={len(buys)}")
        lists = [e for e in lines if e.get("action") == "list" and e.get("ok")]
        check("上架审计含物品快照（名/index/price/dura/add*）",
              bool(lists) and all(
                  e.get("item", {}).get("name") and
                  e.get("item", {}).get("index") and
                  e.get("price") and
                  "dura" in e.get("item", {}) for e in lists),
              f"lists={len(lists)}")

        db.close()
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n=== test_exchange: PASS {P} / FAIL {F} ===")
    return 1 if F else 0


if __name__ == "__main__":
    raise SystemExit(main())
