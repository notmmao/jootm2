"""离线交易所（需求 #20，docs/EXCHANGE-PLAN-20261213.md）。

网页后台服务类，与 :mod:`stock` / :mod:`afk_dash` 同层：只做 HTTP 可消费的
取数与操作，复用 dash 的 token + charId 鉴权（路由在 service.handle_admin）。

口径（用户 2026-12-13 拍板 + PM 补全，全部按方案执行）：
* 货款直进卖家角色金币，无中间钱包；
* 角色必须完全离线且未跑离线挂机 / 在线托管才能上架 / 下架 / 买入；
* 上架永久直到售出或下架；每角色默认 10 格，账号 override 优先；
* 卖家实收 ``floor(price*0.95)``（整数运算 ``price*95//100``），
  手续费 ``price - credited``，两数之和恒等于成交价；
* 上架 = 物品移出背包 / 仓库存 exchange_listings（UserItem JSON blob）；
  下架 = 仓库优先、仓库满退背包、都满拒绝；
* 买入全程单事务：扣买家 gold → 标 sold → 卖家入账 → 物品进买家仓库
  （允许 > 39 格，超限期间其他存仓入口只取不存）；
* 防自购；每笔操作（含被拒）一条 ``exchange_op`` JSONL 立即落盘。

本模块不引入第三方包，也不持有后台线程；所有写操作都在 asyncio 单循环内
同步完成，等于 Java 的 synchronized(world.lock)。
"""
from __future__ import annotations

import json
from typing import Any

from .ops_log import OpsLog
from .templates import dumps
from .util import now_ms
from .world import BAG_SIZE

STORAGE_CAP = 39           # 原版仓库上限（ObjBase.pas:24720 m_StorageItemList.Count < 39）
FEE_NUM = 95               # 卖家实收 95%，平台 5%
FEE_DEN = 100

# stdMode → 展示类别（取自 gamedata/mud2/DB/StdItems.csv 实际取值，
# 只用于列表归类展示，不参与任何结算）。
_STD_TYPE: dict[int, str] = {
    5: "武器", 6: "武器",
    10: "衣服", 11: "衣服",
    15: "头盔",
    19: "项链", 20: "项链", 21: "项链",
    22: "戒指", 23: "戒指",
    24: "手镯", 26: "手镯",
    4: "书", 41: "书",
    0: "药品", 1: "药品", 3: "药品", 25: "药品", 31: "药品", 40: "药品",
    42: "矿石", 43: "矿石", 44: "矿石",
    30: "其他", 36: "其他", 45: "其他", 46: "其他", 47: "其他", 50: "其他",
}

# 实例极品词条字段（UserItem 的 add*，非空才展示）
_ADD_KEYS = ("addDcMin", "addDcMax", "addMcMin", "addMcMax", "addScMin",
             "addScMax", "addAcMin", "addAcMax", "addMacMin", "addMacMax")


def credited_for(price: int) -> tuple[int, int]:
    """卖家到账 / 平台手续费。整数恒等：credited + fee == price。"""
    credited = (int(price) * FEE_NUM) // FEE_DEN
    return credited, int(price) - credited


def parse_price(value: Any) -> int | None:
    """价格必须是正整数（bool / 小数 / 非数字串一律拒绝）。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, str):
        s = value.strip()
        if s.isdigit():
            n = int(s)
            return n if n > 0 else None
    return None


def _fresh_make_index(bag: list[dict], storage: list[dict]) -> int:
    """退回 / 入仓时分配新的实例号，避开背包仓库现有 makeIndex（方案 §六）。"""
    used = [int(x.get("makeIndex", 0) or 0) for x in bag + storage]
    return max(used, default=0) + 1


def _type_of(index: int) -> str:
    return _STD_TYPE.get(int(index), "其他")


def _attrs(world: Any, it: dict, index: int) -> tuple[dict, list[str]]:
    """返回 (结构化属性, 中文展示词条)。模板 min-max + 实例 add* 极品词条。"""
    t = world.item_templates.get(int(index))
    stats: dict[str, list[int]] = {}
    if t is not None:
        stats = {
            "dc": [int(t.dcMin), int(t.dcMax)],
            "mc": [int(t.mcMin), int(t.mcMax)],
            "sc": [int(t.scMin), int(t.scMax)],
            "ac": [int(t.acMin), int(t.acMax)],
            "mac": [int(t.macMin), int(t.macMax)],
        }
    adds = {k: int(it.get(k, 0) or 0) for k in _ADD_KEYS}
    labels = (("攻击", "dc"), ("魔法", "mc"), ("道术", "sc"),
              ("防御", "ac"), ("魔防", "mac"))
    parts: list[str] = []
    for label, key in labels:
        base = stats.get(key, [0, 0])
        # 实例极品字段名是 addDcMin/addDcMax（key.capitalize() → Dc）。
        lo = base[0] + adds.get("add" + key.capitalize() + "Min", 0)
        hi = base[1] + adds.get("add" + key.capitalize() + "Max", 0)
        if lo or hi:
            parts.append(f"{label} {lo}-{hi}")
    for key in ("lucky", "accurate", "agility", "atkSpd"):
        v = int(it.get(key, 0) or 0)
        if v:
            parts.append(f"{key} {v:+d}")
    return {"stats": stats, "add": adds}, parts


class ExchangeService:
    """交易所后台服务（无状态，每次请求构造/复用同一实例均可）。"""

    def __init__(self, service: Any):
        self.service = service
        self.db = service.db
        cfg = getattr(service, "config", None)
        self.audit = OpsLog(
            getattr(cfg, "ops_log_dir", None) or self.db.path.parent / "ops-logs",
            "exchange",
            enabled=bool(getattr(cfg, "ops_exchange_log_enabled", 1)))

    # ---- 公共取数 -------------------------------------------------------

    def _char(self, account, cid: int) -> dict | None:
        try:
            cid = int(cid)
        except (TypeError, ValueError):
            return None
        return next((c for c in self.db.list_characters(account.id)
                     if c["id"] == cid), None)

    def _max_slots(self, account, cid: int) -> int:
        row = self.db.conn.execute(
            "SELECT exchange_max_slots FROM dash_accounts WHERE account_id=?",
            (account.id,)).fetchone()
        if row is not None and row[0] is not None:
            return max(1, int(row[0]))
        return max(1, int(getattr(self.service.config, "exchange_max_slots", 10)))

    def _offline(self, rec: dict) -> bool:
        """角色必须完全离线：world 里存在真人 / AFK NullSession / 在线托管
        代理都算占用，一律拒绝（拍板口径 2）。"""
        return self.service.world.player(rec["name"]) is None

    def _count_on(self, cid: int) -> int:
        return int(self.db.conn.execute(
            "SELECT COUNT(*) FROM exchange_listings WHERE seller_cid=? "
            "AND status='on'", (cid,)).fetchone()[0])

    def _listing_view(self, row, viewer_cid: int) -> dict:
        it = json.loads(row["item_blob"] or "{}")
        index = int(row["item_index"] or 0)
        t = self.service.world.item_templates.get(index)
        detail, parts = _attrs(self.service.world, it, index)
        return {
            "id": int(row["id"]),
            "listingId": int(row["id"]),
            "itemIndex": index,
            "makeIndex": int(it.get("makeIndex", 0) or 0),
            "name": getattr(t, "name", "?"),
            "type": _type_of(int(getattr(t, "stdMode", 0) or 0)),
            "looks": int(getattr(t, "looks", 0) or 0),
            "attrs": parts,
            "stats": detail["stats"],
            "add": detail["add"],
            "dura": int(it.get("durability", 0) or 0),
            "duraMax": int(it.get("durabilityMax", 0) or 0),
            "price": int(row["price"]),
            "sellerName": row["seller_name"],
            "listedAt": int(row["listed_at"]),
            "mine": int(row["seller_cid"]) == int(viewer_cid),
        }

    def state(self, account, cid: int, query: dict[str, str] | None = None) -> dict:
        """GET /api/dash/exchange/list：市场列表 + 我的在售 + 上限状态。"""
        rec = self._char(account, cid)
        if rec is None:
            return {"ok": False, "error": "角色不存在或不属于该账号。"}
        q = query or {}
        where, args = ["status='on'"], []
        kw = str(q.get("q") or "").strip()
        if kw:
            where.append("seller_name LIKE ?")
            args.append("%" + kw + "%")
        typ = str(q.get("type") or "").strip()
        rows = self.db.conn.execute(
            "SELECT * FROM exchange_listings WHERE " + " AND ".join(where) +
            " ORDER BY id", tuple(args)).fetchall()
        views = [self._listing_view(r, rec["id"]) for r in rows]
        if typ and typ != "全部":
            views = [v for v in views if v["type"] == typ]
        sort = str(q.get("sort") or "timeDesc")
        if sort == "priceAsc":
            views.sort(key=lambda v: (v["price"], v["id"]))
        elif sort == "priceDesc":
            views.sort(key=lambda v: (-v["price"], v["id"]))
        elif sort == "timeAsc":
            views.sort(key=lambda v: v["id"])
        else:
            views.sort(key=lambda v: -v["id"])
        try:
            page = max(1, int(q.get("page", 1)))
            size = min(100, max(1, int(q.get("pageSize", 20))))
        except (TypeError, ValueError):
            page, size = 1, 20
        total = len(views)
        mine = [v for v in views if v["mine"]]
        storage = list(rec.get("storage") or [])
        return {
            "ok": True, "charId": rec["id"], "charName": rec["name"],
            "gold": int(rec.get("gold", 0) or 0),
            "feeRate": FEE_NUM / FEE_DEN,
            "maxSlots": self._max_slots(account, rec["id"]),
            "myCount": self._count_on(rec["id"]),
            "canList": self._count_on(rec["id"]) < self._max_slots(account, rec["id"]),
            "storageCount": len(storage), "storageCap": STORAGE_CAP,
            "storageOverLimit": len(storage) > STORAGE_CAP,
            "listings": views[(page - 1) * size: page * size],
            "mine": mine, "total": total, "page": page, "pageSize": size,
            "types": sorted({v["type"] for v in views}),
        }

    # ---- 统一操作入口（含被拒审计）--------------------------------------

    def list_item(self, account, cid, data: dict) -> dict:
        return self._run("list", account, cid, data)

    def delist(self, account, cid, data: dict) -> dict:
        return self._run("delist", account, cid, data)

    def buy(self, account, cid, data: dict) -> dict:
        return self._run("buy", account, cid, data)

    def _run(self, action: str, account, cid, data: dict) -> dict:
        rec = self._char(account, cid)
        gold_before = int(rec.get("gold", 0) or 0) if rec else None
        seller_before = None
        res = self._impl(action, rec, data)
        if action == "buy" and res.get("sellerCid"):
            row = self.db.conn.execute(
                "SELECT gold FROM characters WHERE id=?",
                (res["sellerCid"],)).fetchone()
            # 成交失败时该字段是拒绝上下文，DB 仍是原值；取当前值即可。
            seller_before = res.get("sellerGoldBefore")
            if seller_before is None:
                seller_before = int(row["gold"]) if row else None
        self._audit(action, rec, data, res, gold_before, seller_before)
        return res

    def _impl(self, action: str, rec: dict | None, data: dict) -> dict:
        if rec is None:
            return {"ok": False, "error": "角色不存在或不属于该账号。"}
        if not self._offline(rec):
            return {"ok": False,
                    "error": "角色当前在线或正在离线修炼 / 托管，不能操作交易所。"}
        if action == "list":
            return self._list(rec, data)
        if action == "delist":
            return self._delist(rec, data)
        if action == "buy":
            return self._buy(rec, data)
        return {"ok": False, "error": f"未知操作：{action}"}

    # ---- 上架 -----------------------------------------------------------

    def _list(self, rec: dict, data: dict) -> dict:
        price = parse_price(data.get("price"))
        if price is None:
            return {"ok": False, "error": "价格必须是正整数。"}
        source = str(data.get("from") or data.get("source") or "")
        if source not in ("bag", "storage"):
            return {"ok": False, "error": "物品来源必须是背包或仓库。"}
        try:
            mi = int(data.get("makeIndex", 0))
        except (TypeError, ValueError):
            return {"ok": False, "error": "物品实例号无效。"}
        if mi <= 0:
            return {"ok": False, "error": "物品实例号无效。"}
        key = "items" if source == "bag" else "storage"
        items = list(rec.get(key) or [])
        it = next((x for x in items if int(x.get("makeIndex", 0)) == mi), None)
        if it is None:
            return {"ok": False, "error": "该物品已不在" +
                    ("背包" if source == "bag" else "仓库") + "。"}
        if source == "bag" and int(it.get("slot", -1)) >= 0:
            return {"ok": False, "error": "身上穿戴中的物品不可上架。"}
        max_slots = self._max_slots(self._acct_of(rec), rec["id"])
        if self._count_on(rec["id"]) >= max_slots:
            return {"ok": False,
                    "error": f"在售已达上限 {max_slots} 格，请先下架再上架。"}
        items.remove(it)
        ts = now_ms()
        conn = self.db.conn
        with conn:
            conn.execute(
                "UPDATE characters SET items=?, storage=? WHERE id=?",
                (dumps(items) if source == "bag" else dumps(rec.get("items") or []),
                 dumps(items) if source == "storage" else dumps(rec.get("storage") or []),
                 rec["id"]))
            cur = conn.execute(
                "INSERT INTO exchange_listings(seller_cid,seller_name,item_blob,"
                "item_index,price,status,listed_at) VALUES(?,?,?,?,?,'on',?)",
                (rec["id"], rec["name"], dumps(it),
                 int(it.get("index", 0) or 0), price, ts))
        return {"ok": True, "listingId": int(cur.lastrowid), "price": price,
                "listedAt": ts, "name": self._snapshot_name(it),
                "myCount": self._count_on(rec["id"]), "maxSlots": max_slots}

    def _acct_of(self, rec: dict):
        """_list 内部复用账号对象：直接从 DB 查（避免依赖 route 传入）。"""
        row = self.db.conn.execute(
            "SELECT id FROM accounts WHERE id=?", (rec["account_id"],)).fetchone()
        return type("A", (), {"id": int(row[0])})() if row else type(
            "A", (), {"id": 0})()

    # ---- 下架 -----------------------------------------------------------

    def _delist(self, rec: dict, data: dict) -> dict:
        try:
            lid = int(data.get("listingId", 0))
        except (TypeError, ValueError):
            return {"ok": False, "error": "商品编号无效。"}
        row = self.db.conn.execute(
            "SELECT * FROM exchange_listings WHERE id=? AND seller_cid=? "
            "AND status='on'", (lid, rec["id"])).fetchone()
        if row is None:
            return {"ok": False, "error": "该在售商品不存在或不属于你。"}
        it = json.loads(row["item_blob"] or "{}")
        bag = list(rec.get("items") or [])
        storage = list(rec.get("storage") or [])
        if len(storage) < STORAGE_CAP:
            dest = "storage"
            storage.append(it)
        elif len(bag) < BAG_SIZE:
            dest = "bag"
            bag.append(it)
        else:
            return {"ok": False, "error": "仓库和背包都已满，无法下架（物品仍在交易所）。"}
        it["makeIndex"] = _fresh_make_index(
            bag[:-1] if dest == "bag" else bag,
            storage[:-1] if dest == "storage" else storage)
        if dest == "bag":
            bag[-1] = it
        else:
            storage[-1] = it
        with self.db.conn:
            self.db.conn.execute(
                "UPDATE characters SET items=?, storage=? WHERE id=?",
                (dumps(bag), dumps(storage), rec["id"]))
            self.db.conn.execute(
                "UPDATE exchange_listings SET status='delisted' WHERE id=?", (lid,))
        return {"ok": True, "listingId": lid, "dest": dest,
                "name": self._snapshot_name(it), "makeIndex": it["makeIndex"],
                "myCount": self._count_on(rec["id"])}

    # ---- 买入（单事务）---------------------------------------------------

    def _buy(self, rec: dict, data: dict) -> dict:
        try:
            lid = int(data.get("listingId", 0))
        except (TypeError, ValueError):
            return {"ok": False, "error": "商品编号无效。"}
        row = self.db.conn.execute(
            "SELECT * FROM exchange_listings WHERE id=? AND status='on'",
            (lid,)).fetchone()
        if row is None:
            return {"ok": False, "error": "该商品已下架或不存在。"}
        seller_cid = int(row["seller_cid"])
        if seller_cid == int(rec["id"]):
            return {"ok": False, "error": "不能购买自己上架的物品。",
                    "sellerCid": seller_cid}
        price = int(row["price"])
        buyer_gold = int(rec.get("gold", 0) or 0)
        if buyer_gold < price:
            return {"ok": False, "error": "金币不足，无法购买。",
                    "sellerCid": seller_cid, "price": price}
        seller_row = self.db.conn.execute(
            "SELECT gold FROM characters WHERE id=?", (seller_cid,)).fetchone()
        if seller_row is None:
            return {"ok": False, "error": "卖家角色不存在。",
                    "sellerCid": seller_cid}
        seller_before = int(seller_row["gold"])
        credited, fee = credited_for(price)
        it = json.loads(row["item_blob"] or "{}")
        bag = list(rec.get("items") or [])
        storage = list(rec.get("storage") or [])
        it["makeIndex"] = _fresh_make_index(bag, storage)
        storage.append(it)              # 允许突破 39 格上限
        ts = now_ms()
        conn = self.db.conn
        with conn:
            cur = conn.execute(
                "UPDATE exchange_listings SET status='sold', sold_at=?, buyer_cid=?, "
                "buyer_name=?, fee=?, credited=? WHERE id=? AND status='on'",
                (ts, rec["id"], rec["name"], fee, credited, lid))
            if cur.rowcount != 1:
                return {"ok": False, "error": "商品已被他人买走。",
                        "sellerCid": seller_cid}
            conn.execute("UPDATE characters SET gold=gold-? WHERE id=?",
                         (price, rec["id"]))
            conn.execute("UPDATE characters SET gold=gold+? WHERE id=?",
                         (credited, seller_cid))
            conn.execute("UPDATE characters SET storage=? WHERE id=?",
                         (dumps(storage), rec["id"]))
        # 操作只要求买家离线；卖家可能在挂单后重新登录。DB 是事实源，
        # 在线卖家还要同步内存 gold，否则下次 persist 会把到账覆盖掉
        # （与 stock.py 的 exchange/withdraw 同惯例）。
        seller_live = next((q for q in self.service.world.players()
                            if q.character_id == seller_cid), None)
        if seller_live is not None:
            seller_live.gold = seller_before + credited
        return {"ok": True, "listingId": lid, "price": price,
                "fee": fee, "credited": credited,
                "buyerGold": buyer_gold - price,
                "sellerCid": seller_cid, "sellerGoldBefore": seller_before,
                "sellerGoldAfter": seller_before + credited,
                "storageCount": len(storage),
                "storageOverLimit": len(storage) > STORAGE_CAP,
                "name": self._snapshot_name(it), "makeIndex": it["makeIndex"]}

    # ---- 审计 -----------------------------------------------------------

    def _snapshot_name(self, it: dict) -> str:
        t = self.service.world.item_templates.get(int(it.get("index", 0) or 0))
        return str(getattr(t, "name", "?"))

    def _audit(self, action, rec, data, res, gold_before, seller_before) -> None:
        try:
            seller_cid = res.get("sellerCid")
            seller_after = res.get("sellerGoldAfter")
            if seller_cid is not None and seller_after is None:
                row = self.db.conn.execute(
                    "SELECT gold FROM characters WHERE id=?", (seller_cid,)).fetchone()
                seller_after = int(row["gold"]) if row else None
            it = None
            if action == "list" and res.get("ok"):
                row = self.db.conn.execute(
                    "SELECT item_blob,price FROM exchange_listings WHERE id=?",
                    (res.get("listingId"),)).fetchone()
                if row:
                    it = json.loads(row["item_blob"])
                    price = int(row["price"])
                else:
                    price = None
            else:
                price = parse_price(data.get("price"))
            snapshot = {}
            if it:
                snapshot = {"name": self._snapshot_name(it),
                            "index": int(it.get("index", 0) or 0),
                            "makeIndex": int(it.get("makeIndex", 0) or 0),
                            "dura": int(it.get("durability", 0) or 0),
                            "duraMax": int(it.get("durabilityMax", 0) or 0)}
                snapshot.update({k: int(it.get(k, 0) or 0)
                                 for k in _ADD_KEYS if int(it.get(k, 0) or 0)})
            self.audit.event(
                "exchange_op",
                action=action, ok=bool(res.get("ok")),
                charId=rec["id"] if rec else None,
                charName=rec["name"] if rec else "",
                sellerCid=seller_cid,
                listingId=res.get("listingId") or data.get("listingId"),
                item=snapshot,
                price=price,
                fee=res.get("fee"), credited=res.get("credited"),
                buyerDebit=price if action == "buy" and res.get("ok") else None,
                goldBefore=gold_before, goldAfter=res.get("buyerGold", gold_before),
                sellerGoldBefore=seller_before, sellerGoldAfter=seller_after,
                note=res.get("error") or res.get("reason") or "")
        except Exception:
            pass     # 审计失败绝不影响交易回执
