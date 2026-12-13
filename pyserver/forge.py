"""矿石锻造（需求 #21，docs/FORGE-PLAN-20261213.md §一~§七、§九）。

只服务于 afk.html 后台：角色**必须完全离线**（与交易所 #20 同一口径：
在线真人 / 离线修炼 NullSession / 在线托管代理都算占用），直接改 DB 里的
角色物品 JSON，不走游戏内铁匠链路。

拍板规则：
* 五档矿：铜 20%/+3%、铁 35%/+3%、银 50%/+4%、金 70%/+5%、
  黑铁 100%/+5%（黑铁按名称判定，复用 afk.is_black_iron）；
* 成功 `duraMax = min(cap, round(old*(1+gain/100)))`，增量向下取整至少 +1，
  当前 durability 同步加同样的量；失败只耗矿石，装备零损伤；
* 整单预校验：任一装备不存在/不可锻/封顶、或任一矿石不足 → 整单拒绝，
  绝不部分扣料；提交前再读一次 DB 复核（角色在离线期间掉装也能原子回滚）；
* 材料先仓后包；穿戴中（slot>=0）装备可直接锻；
* 每件一条 ``forge_op`` JSONL 立即落盘，含掷点值 / 判定 / 耐久前后 / 拒绝原因。

所有写操作都在 asyncio 单循环内同步完成，等价于 Java 的 synchronized(world.lock)。
不引入第三方包，不建新表。
"""
from __future__ import annotations

import json
import random
from typing import Any, Callable

from .afk import EQUIP_STD_MODES, is_black_iron, is_mine_ore
from .ops_log import OpsLog
from .templates import dumps

# 档位键 → 模板名 / 默认成功率(%) / 默认增量(%)。黑铁档位单独按名称判定，
# 不参与 price 排序（StdItems.csv 里黑铁 price=2000 夹在铁与银之间）。
ORE_NAMES: dict[str, str] = {
    "copper": "铜矿",
    "iron": "铁矿",
    "silver": "银矿",
    "gold": "金矿",
    "blackiron": "黑铁矿石",
}
DEFAULT_RATES: dict[str, int] = {
    "copper": 20, "iron": 35, "silver": 50, "gold": 70, "blackiron": 100,
}
DEFAULT_GAINS: dict[str, int] = {
    "copper": 3, "iron": 3, "silver": 4, "gold": 5, "blackiron": 5,
}
DEFAULT_CAP = 65000
NAME_TO_TIER = {name: tier for tier, name in ORE_NAMES.items()}

# 方案 §四列出的三个来源；worn 是 items 里 slot>=0 的穿戴件。
_LOCS = ("bag", "worn", "storage")


class ForgeConflict(Exception):
    """提交前复核发现物品变化：整单回滚，装备/矿石一律不动。"""


def ore_tier(item_tpl: Any) -> str | None:
    """模板 → 档位键；非矿石模板返回 None。"""
    if not is_mine_ore(item_tpl):
        return None
    if is_black_iron(item_tpl):
        return "blackiron"
    return NAME_TO_TIER.get(str(getattr(item_tpl, "name", "") or "").strip())


def parse_tier(value: Any) -> str | None:
    """前端可传档位键（copper…）或中文矿名。"""
    s = str(value or "").strip()
    if s in DEFAULT_RATES:
        return s
    if s.lower() in DEFAULT_RATES:
        return s.lower()
    return NAME_TO_TIER.get(s)


def upgraded(old: int, gain: int, cap: int) -> tuple[int, int]:
    """返回 (新上限, 增量)。round 后小于 +1 的强制补 1，且硬封顶。"""
    old = max(0, int(old))
    cap = max(1, int(cap))
    new = min(cap, round(old * (1 + max(0, int(gain)) / 100.0)))
    delta = max(1, new - old) if old < cap else 0
    return min(cap, old + delta), delta


class ForgeService:
    """离线锻造后台服务（无状态，单实例复用）。"""

    def __init__(self, service: Any, rng: Callable[[], float] | None = None):
        self.service = service
        self.db = service.db
        cfg = getattr(service, "config", None)
        self.enabled = bool(getattr(cfg, "forge_enabled", 1))
        self.cap = max(1, int(getattr(cfg, "forge_max_dura_cap", DEFAULT_CAP) or DEFAULT_CAP))
        self.rates = dict(DEFAULT_RATES)
        self.gains = dict(DEFAULT_GAINS)
        for tier in DEFAULT_RATES:
            self.rates[tier] = min(100, max(0, int(
                getattr(cfg, "forge_rates", {}).get(tier, DEFAULT_RATES[tier]))))
            self.gains[tier] = max(0, int(
                getattr(cfg, "forge_gains", {}).get(tier, DEFAULT_GAINS[tier])))
        # random.Random(seed) 用于 UI E2E 固定掷点；生产默认系统随机。
        seed = int(getattr(cfg, "forge_seed", 0) or 0)
        self.rng = rng or (random.Random(seed).random if seed > 0 else random.random)
        self.audit = OpsLog(
            getattr(cfg, "ops_log_dir", None) or self.db.path.parent / "ops-logs",
            "forge",
            enabled=bool(getattr(cfg, "ops_forge_log_enabled",
                                 getattr(cfg, "ops_log_enabled", 1))))

    # ---- 公共取数 -------------------------------------------------------

    def _char(self, account, cid: int) -> dict | None:
        try:
            cid = int(cid)
        except (TypeError, ValueError):
            return None
        return next((c for c in self.db.list_characters(account.id)
                     if c["id"] == cid), None)

    def _offline(self, rec: dict) -> bool:
        """world 里存在真人 / AFK NullSession / 在线托管都算占用。"""
        return self.service.world.player(rec["name"]) is None

    def _tpl(self, index: Any):
        return self.service.world.item_templates.get(int(index or 0))

    def _name(self, item: dict) -> str:
        t = self._tpl(item.get("index"))
        return str(getattr(t, "name", "?") or "?")

    def _equip_view(self, loc: str, item: dict) -> dict:
        dura_max = int(item.get("durabilityMax", 0) or 0)
        dura = int(item.get("durability", 0) or 0)
        return {
            "loc": loc, "slot": int(item.get("slot", -1) or -1),
            "makeIndex": int(item.get("makeIndex", 0) or 0),
            "index": int(item.get("index", 0) or 0),
            "name": self._name(item),
            "dura": dura, "duraMax": dura_max,
            "pct": round(100 * dura / dura_max, 1) if dura_max > 0 else 0.0,
            "forgeCount": int(item.get("forgeCount", 0) or 0),
            "capped": dura_max >= self.cap,
        }

    def state(self, account, cid: int) -> dict:
        """GET /api/dash/forge/state：可锻装备清单 + 各档矿石库存。"""
        rec = self._char(account, cid)
        if rec is None:
            return {"ok": False, "error": "角色不存在或不属于该账号。"}
        equips: list[dict] = []
        ores = {tier: 0 for tier in ORE_NAMES}
        for loc, items in (("bag", rec.get("items") or []),
                           ("storage", rec.get("storage") or [])):
            for item in items:
                tier = ore_tier(self._tpl(item.get("index")))
                if tier is not None:
                    ores[tier] += 1
                    continue
                t = self._tpl(item.get("index"))
                if t is not None and int(getattr(t, "stdMode", 0) or 0) in EQUIP_STD_MODES:
                    equips.append(self._equip_view(
                        "worn" if loc == "bag" and
                        int(item.get("slot", -1) or -1) >= 0 else loc, item))
        offline = self._offline(rec)
        return {
            "ok": True, "charId": rec["id"], "charName": rec["name"],
            "enabled": self.enabled, "offline": offline,
            "canForge": bool(self.enabled and offline),
            "cap": self.cap, "rates": dict(self.rates), "gains": dict(self.gains),
            "oreNames": dict(ORE_NAMES), "ores": ores, "equips": equips,
            "reason": "" if offline else "角色在线或正在离线修炼 / 托管，不能锻造。",
        }

    # ---- 写操作 ---------------------------------------------------------

    def do(self, account, cid: int, data: dict) -> dict:
        """POST /api/dash/forge/do：批量整单预校验 + 单事务提交 + 逐件审计。"""
        rec = self._char(account, cid)
        req_items = data.get("items") if isinstance(data, dict) else None
        req_items = req_items if isinstance(req_items, list) else []
        if rec is None:
            res = {"ok": False, "error": "角色不存在或不属于该账号。"}
            self._audit(req_items, None, [], res)
            return res
        if not self.enabled:
            res = {"ok": False, "error": "锻造功能未开启。"}
            self._audit(req_items, rec, [], res)
            return res
        if not self._offline(rec):
            res = {"ok": False, "error": "角色在线或正在离线修炼 / 托管，不能锻造。"}
            self._audit(req_items, rec, [], res)
            return res
        if not req_items:
            res = {"ok": False, "error": "请先勾选要锻造的装备。"}
            self._audit(req_items, rec, [], res)
            return res

        bag = [dict(x) for x in (rec.get("items") or [])]
        storage = [dict(x) for x in (rec.get("storage") or [])]
        lists = {"bag": bag, "storage": storage}
        plan, plan_error = self._plan(req_items, lists)
        if plan_error is not None:
            res = {"ok": False, "error": plan_error}
            self._audit(req_items, rec, [], res)
            return res

        # 掷点先算好（回滚也要如实记录），但装备/矿石在复核通过前不动。
        for p in plan:
            p["roll"] = round(self.rng() * 100.0, 6)
            # 100% 档（黑铁）无论掷点如何都必成，避免极端注入值破坏口径。
            p["success"] = p["rate"] >= 100 or p["roll"] < p["rate"]
            if p["success"]:
                p["duraMaxAfter"], p["delta"] = upgraded(
                    p["duraMaxBefore"], p["gain"], self.cap)
                p["duraAfter"] = p["duraBefore"] + p["delta"]
            else:
                p["duraMaxAfter"] = p["duraMaxBefore"]
                p["duraAfter"], p["delta"] = p["duraBefore"], 0

        conn = self.db.conn
        conflict = ""
        try:
            with conn:
                row = conn.execute(
                    "SELECT items, storage FROM characters WHERE id=?",
                    (rec["id"],)).fetchone()
                if row is None:
                    raise ForgeConflict("角色已不存在。")
                fresh = {"bag": json.loads(row["items"] or "[]"),
                         "storage": json.loads(row["storage"] or "[]")}
                for p in plan:
                    loc, pos, mi = p["loc"], p["pos"], p["makeIndex"]
                    cur = fresh[loc][pos] if pos < len(fresh[loc]) else None
                    if cur is None or int(cur.get("makeIndex", 0)) != mi or \
                            int(cur.get("index", 0)) != p["index"]:
                        raise ForgeConflict(f"{p['name']} 已损毁 / 不在原位置，整单回滚。")
                for p in plan:
                    for loc, pos, mi in p["oreRefs"]:
                        cur = fresh[loc][pos] if pos < len(fresh[loc]) else None
                        if cur is None or ore_tier(self._tpl(cur.get("index"))) != p["ore"] \
                                or int(cur.get("makeIndex", 0)) != mi:
                            raise ForgeConflict("矿石已在离线期间变动，整单回滚。")
                # 先改装备（位置未变），再删矿石（按位置从后往前删，避免串位）。
                for p in plan:
                    if not p["success"]:
                        continue
                    it = lists[p["loc"]][p["pos"]]
                    it["durabilityMax"] = p["duraMaxAfter"]
                    it["durability"] = p["duraAfter"]
                    it["forgeCount"] = p["forgeCountBefore"] + 1
                consumed: dict[str, set[int]] = {"bag": set(), "storage": set()}
                for p in plan:
                    for loc, pos, _mi in p["oreRefs"]:
                        consumed[loc].add(pos)
                for loc in ("bag", "storage"):
                    lists[loc] = [it for i, it in enumerate(lists[loc])
                                  if i not in consumed[loc]]
                conn.execute(
                    "UPDATE characters SET items=?, storage=? WHERE id=?",
                    (dumps(lists["bag"]), dumps(lists["storage"]), rec["id"]))
        except ForgeConflict as e:
            conflict = str(e)
            for p in plan:
                p["success"] = False
                p["duraMaxAfter"], p["duraAfter"], p["delta"] = \
                    p["duraMaxBefore"], p["duraBefore"], 0
        except Exception as e:
            conflict = f"写库失败已回滚：{type(e).__name__}"
            for p in plan:
                p["success"] = False
                p["duraMaxAfter"], p["duraAfter"], p["delta"] = \
                    p["duraMaxBefore"], p["duraBefore"], 0

        results = [{
            "loc": p["loc"], "slot": p["slot"], "makeIndex": p["makeIndex"],
            "name": p["name"], "ore": p["ore"], "roll": p["roll"],
            "rate": p["rate"], "success": bool(p["success"]),
            "duraBefore": p["duraBefore"], "duraAfter": p["duraAfter"],
            "duraMaxBefore": p["duraMaxBefore"], "duraMaxAfter": p["duraMaxAfter"],
            "delta": p["delta"], "reason": conflict,
        } for p in plan]
        res = {
            "ok": not conflict,
            "error": conflict,
            "charId": rec["id"], "charName": rec["name"],
            "succeeded": sum(1 for p in plan if p["success"]),
            "failed": sum(1 for p in plan if not p["success"]),
            "results": results,
        }
        self._audit(req_items, rec, plan, res)
        return res

    def _plan(self, req_items: list, lists: dict[str, list]) -> tuple[list, str | None]:
        """整单预校验。返回 (逐件计划, 拒绝原因)；有拒绝原因时不产出计划。"""
        plan: list[dict] = []
        seen: set[tuple[str, int]] = set()
        need: dict[str, int] = {tier: 0 for tier in ORE_NAMES}
        for req in req_items:
            if not isinstance(req, dict):
                return [], "锻造请求格式错误。"
            loc = str(req.get("loc") or "bag").strip()
            if loc not in _LOCS:
                return [], f"未知的物品位置：{loc}"
            try:
                mi = int(req.get("makeIndex", 0))
            except (TypeError, ValueError):
                return [], "装备实例号无效。"
            if mi <= 0 or (loc, mi) in seen:
                return [], "装备实例号无效或重复勾选。"
            seen.add((loc, mi))
            tier = parse_tier(req.get("ore"))
            if tier is None:
                return [], "未识别的矿石档位。"
            src = "bag" if loc in ("bag", "worn") else "storage"
            pos = next((i for i, it in enumerate(lists[src])
                        if int(it.get("makeIndex", 0)) == mi and
                        (loc != "worn" or int(it.get("slot", -1) or -1) >= 0) and
                        (loc != "bag" or int(it.get("slot", -1) or -1) < 0)), None)
            if pos is None:
                return [], "装备已不存在或不在指定位置。"
            it = lists[src][pos]
            t = self._tpl(it.get("index"))
            if t is None or int(getattr(t, "stdMode", 0) or 0) not in EQUIP_STD_MODES:
                return [], f"{self._name(it)} 不是可锻装备（矿石本身不可锻）。"
            dura_max = int(it.get("durabilityMax", 0) or 0)
            if dura_max >= self.cap:
                return [], f"{self._name(it)} 最大耐久已达上限 {self.cap}，拒绝锻造。"
            plan.append({
                "loc": src, "pos": pos, "slot": int(it.get("slot", -1) or -1),
                "makeIndex": mi, "index": int(it.get("index", 0) or 0),
                "name": self._name(it), "ore": tier,
                "rate": self.rates[tier], "gain": self.gains[tier],
                "duraBefore": max(0, int(it.get("durability", 0) or 0)),
                "duraMaxBefore": dura_max,
                "forgeCountBefore": int(it.get("forgeCount", 0) or 0),
                "oreRefs": [], "ores": [],
            })
            need[tier] += 1
        # 先仓后包（黑铁只存仓，天然匹配），引用用 (loc,pos,makeIndex) 复核。
        for tier, count in need.items():
            if count <= 0:
                continue
            refs = []
            for loc in ("storage", "bag"):
                for i, it in enumerate(lists[loc]):
                    if ore_tier(self._tpl(it.get("index"))) == tier:
                        refs.append((loc, i, int(it.get("makeIndex", 0) or 0)))
            if len(refs) < count:
                return [], f"{ORE_NAMES[tier]} 不足：需要 {count}，现有 {len(refs)}。"
            for p in plan:
                if p["ore"] == tier:
                    chosen = refs.pop(0)
                    p["oreRefs"].append(chosen)
                    p["ores"].append(chosen)
        return plan, None

    # ---- 审计 -----------------------------------------------------------

    def _audit(self, req_items: list, rec: dict | None, plan: list, res: dict) -> None:
        """每件一条，含掷点值 / 判定 / 耐久前后 / 拒绝原因；失败不影响回执。"""
        try:
            by_mi = {(p["loc"], p["makeIndex"]): p for p in plan}
            requests = req_items if isinstance(req_items, list) else []
            entries: list[dict] = []
            for req in requests:
                if not isinstance(req, dict):
                    entries.append({})
                    continue
                loc = str(req.get("loc") or "bag")
                src = "bag" if loc in ("bag", "worn") else "storage"
                try:
                    mi = int(req.get("makeIndex", 0))
                except (TypeError, ValueError):
                    mi = 0
                p = by_mi.get((src, mi))
                entries.append(p or {
                    "loc": loc, "slot": None, "makeIndex": mi,
                    "name": "", "index": None, "ore": parse_tier(req.get("ore")),
                    "roll": None, "rate": None, "success": False,
                    "duraBefore": None, "duraAfter": None,
                    "duraMaxBefore": None, "duraMaxAfter": None, "delta": 0,
                })
            if not entries:
                entries = [{"loc": None, "makeIndex": None, "ore": None,
                            "roll": None, "success": False, "delta": 0}]
            for e in entries:
                self.audit.event(
                    "forge_op", ok=bool(res.get("ok")),
                    charId=rec["id"] if rec else None,
                    charName=rec["name"] if rec else "",
                    loc=e.get("loc"), slot=e.get("slot"),
                    item={"name": e.get("name", ""),
                          "index": e.get("index"),
                          "makeIndex": e.get("makeIndex"),
                          "dura": e.get("duraBefore"),
                          "duraMax": e.get("duraMaxBefore"),
                          "forgeCount": e.get("forgeCountBefore")},
                    ore=e.get("ore"), oreQty=1 if e.get("ore") else 0,
                    roll=e.get("roll"), rate=e.get("rate"),
                    success=bool(e.get("success")),
                    duraBefore=e.get("duraBefore"), duraAfter=e.get("duraAfter"),
                    duraMaxBefore=e.get("duraMaxBefore"),
                    duraMaxAfter=e.get("duraMaxAfter"),
                    delta=e.get("delta", 0),
                    reason=res.get("error") or "")
        except Exception:
            pass     # 审计失败绝不影响锻造回执
