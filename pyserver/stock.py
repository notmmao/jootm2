"""股票模拟盘：行情适配层 + 股币账本（docs/STOCK-TRADE-PLAN-20261212.md）。

边界：只在 afk.html 网页侧使用；不接真实证券账户、不产生真实资金流。
行情来源腾讯免费接口，按 trade_date 去重、每日最多拉一次；前端不直连。
股市规则（用户拍板）：交易日 16:00 后按当日收盘价成交；周末/节假日全天
沿用最后交易日收盘价；手续费 0；T+1 按自然日次日；股币→游戏币单向 1:1
（每日上限 1000），初始股币 10000（一次性）。
"""
from __future__ import annotations

import json
import os
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .config import PROJECT_ROOT

SYMBOLS: tuple[tuple[str, str], ...] = (
    ("sh600519", "贵州茅台"),
    ("sz300750", "宁德时代"),
    ("sz002594", "比亚迪"),
    ("sh600036", "招商银行"),
    ("sh601318", "中国平安"),
)
QUOTE_URL = "http://qt.gtimg.cn/q=" + ",".join(code for code, _ in SYMBOLS)
INITIAL_CASH = 10000
DAILY_EXCHANGE_LIMIT = 1000
FETCH_HOUR = 16
SOURCE_NOTE = ("行情来源：腾讯免费接口（qt.gtimg.cn）；仅作本服模拟盘展示，"
               "不转售、不对外提供，商业上线前须咨询法律意见。")


def _now() -> datetime:
    """可注入时钟：回归测试 patch 它模拟跨自然日，生产就是 datetime.now()。"""
    return datetime.now()


def _today(now: datetime | None = None) -> str:
    return (now or _now()).strftime("%Y-%m-%d")


class Market:
    """按交易日去重的行情缓存；周末/节假日沿用最后交易日收盘价。

    窗口判据（用户 2026-12-13 拍板）：交易日 16:00 后按当日收盘价成交；
    周末全天、节假日全天按缓存的最后交易日收盘价成交；交易日盘中不取数
    也不开放。缓存里的 ``holiday_date`` 记录已确认休市的自然日，供同日
    16:00 前复用（工作日节假日 16:00 前首次访问仍按盘中处理，见方案文档）。
    """

    def __init__(self, data_dir: Path | None = None,
                 opener: Callable | None = None):
        root = data_dir or Path(os.environ.get(
            "JOOTM2_STOCK_DATA_DIR", str(PROJECT_ROOT / "data" / "stock")))
        self.path = Path(root) / "market.json"
        self.opener = opener
        self.cache: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        try:
            v = json.loads(self.path.read_text(encoding="utf-8"))
            return v if isinstance(v, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.cache, ensure_ascii=False),
                             encoding="utf-8")

    def refresh(self, now: datetime | None = None) -> dict[str, Any]:
        """每次状态读取调用；当日已结算过直接复用，不产生重复网络请求。

        交易日 16:00 前是「盘中探测」：可拉一次接口判断今天是否交易日，
        但若接口返回当天 trade_date（盘中价）绝不入库，只记 ``probed_on``
        防止同日重复探测；确认休市（trade_date < 今天）则按最后交易日价
        入库并全天开放。交易日 16:00 后拉到当日收盘价入库。周末全天直接
        沿用缓存快照（周六拉一次后周日复用）。
        """
        now = now or _now()
        day = _today(now)
        compact = now.strftime("%Y%m%d")
        c = self.cache
        has_price = bool(c.get("trade_date") and c.get("prices"))
        weekend = now.weekday() >= 5
        # 周末/节假日有快照就沿用，不联网（日拉一次只针对交易日）
        if weekend and has_price:
            return self.status(now)
        if c.get("fetched_on") == day:
            return self.status(now)
        fixture = os.environ.get("JOOTM2_STOCK_FIXTURE")
        if fixture:
            try:
                obj = json.loads(Path(fixture).read_text(encoding="utf-8"))
                ftd = str(obj["tradeDate"])
                fp = obj["prices"]
            except (OSError, ValueError, KeyError, TypeError):
                pass  # fixture 坏掉 → 走真实取数/失败兜底
            else:
                if now.hour < FETCH_HOUR and ftd == compact:
                    self._mark_probe(day)   # 盘中价不入库
                else:
                    self._ingest(ftd, fp, day)
                return self.status(now)
        preclose = now.hour < FETCH_HOUR
        if preclose and c.get("probed_on") == day:
            return self.status(now)
        try:
            req = urllib.request.Request(QUOTE_URL,
                                         headers={"Referer": "https://gu.qq.com/"})
            opener = self.opener or urllib.request.urlopen
            with opener(req, timeout=8) as resp:
                raw = resp.read().decode("gb18030", "replace")
            prices: dict[str, float] = {}
            trade_date = ""
            for line in raw.split(";"):
                if '="' not in line:
                    continue
                head, body = line.split('="', 1)
                code = head.strip().replace("v_", "")
                if code not in {c for c, _ in SYMBOLS}:
                    continue
                f = body.split("~")
                if len(f) < 31:
                    continue
                try:
                    prices[code] = round(float(f[3]), 2)
                    trade_date = f[30][:8]       # 腾讯字段30：YYYYMMDDHHMMSS
                except (ValueError, IndexError):
                    continue
            if not trade_date or len(prices) != len(SYMBOLS):
                if preclose:
                    self._mark_probe(day)
                return self.status(now, error="行情返回不完整，今日未结算")
            if preclose and trade_date == compact:
                # 交易日盘中：接口给的是实时价，绝不当收盘价入库
                self._mark_probe(day)
                return self.status(now)
            self._ingest(trade_date, prices, day)
        except Exception as exc:
            if preclose:
                self._mark_probe(day)
            return self.status(now, error=f"行情接口不可用：{type(exc).__name__}")
        return self.status(now)

    def _mark_probe(self, day: str) -> None:
        self.cache["probed_on"] = day
        self._save()

    def _ingest(self, trade_date: str, prices: dict[str, float], day: str) -> None:
        old = str(self.cache.get("trade_date") or "")
        self.cache = {
            "fetched_on": day,
            "last_trade_date": trade_date,
            "trade_date": trade_date,
            "prices": {k: float(v) for k, v in prices.items()},
            # 仅作展示：同 trade_date 复用不是「新结算日」
            "is_new": trade_date != old,
        }
        self._save()

    def status(self, now: datetime | None = None, error: str = "") -> dict[str, Any]:
        c = self.cache
        now = now or _now()
        day = _today(now)
        td = str(c.get("trade_date") or "")
        prices = dict(c.get("prices") or {})
        has_price = bool(td and prices)
        weekend = now.weekday() >= 5
        settled_today = c.get("fetched_on") == day
        closed_day = settled_today and bool(td) and td < now.strftime("%Y%m%d")
        # 窗口开放：周末全天 / 已确认今日休市 / 交易日当日收盘价已入库
        active = has_price and (
            weekend or closed_day or (settled_today and not error))
        if error and not has_price:
            active = False
        if active:
            if weekend or closed_day:
                reason = f"周末/节假日沿用最后交易日 {td} 收盘价，可交易"
            else:
                reason = f"交易日收盘价已更新（{td}），可交易"
            if error:
                reason += f"（行情刷新失败：{error}，沿用缓存快照）"
        else:
            reason = error or ("交易日 16:00 收盘后开放，盘中暂不可交易"
                               if has_price else "尚无可用收盘价，暂不可交易")
        return {
            "ok": not error,
            "error": error,
            "sourceNote": SOURCE_NOTE,
            "tradeDate": td,
            "prices": prices,
            "active": active,
            "fetchedOn": c.get("fetched_on") or "",
            "reason": reason,
        }


class StockService:
    """股币账本与游戏金币兑换；与 db.conn 同事务，避免单边落账。"""

    def __init__(self, service: Any):
        self.service = service
        self.db = service.db
        self.market = Market()

    # ---- 只读视图 --------------------------------------------------------
    def _char(self, account: Any, cid: int) -> dict | None:
        try:
            cid = int(cid)
        except (TypeError, ValueError):
            return None
        return next((c for c in self.db.list_characters(account.id)
                     if c["id"] == cid), None)

    def _ensure(self, cid: int) -> dict:
        conn = self.db.conn
        row = conn.execute("SELECT * FROM stock_accounts WHERE character_id=?",
                           (cid,)).fetchone()
        if row is None:
            with conn:
                conn.execute(
                    "INSERT OR IGNORE INTO stock_accounts(character_id,cash) VALUES(?,?)",
                    (cid, INITIAL_CASH))
            row = conn.execute("SELECT * FROM stock_accounts WHERE character_id=?",
                               (cid,)).fetchone()
        return dict(row)

    def state(self, account: Any, cid: int) -> dict[str, Any]:
        rec = self._char(account, cid)
        if rec is None:
            return {"ok": False, "error": "角色不存在或不属于该账号。"}
        m = self.market.refresh()
        with self.db.conn:
            acc = self._ensure(rec["id"])
            lots = [dict(r) for r in self.db.conn.execute(
                "SELECT code,buy_trade_date,qty,price FROM stock_positions "
                "WHERE character_id=? AND qty>0 ORDER BY buy_trade_date,code",
                (rec["id"],)).fetchall()]
            trades = [dict(r) for r in self.db.conn.execute(
                "SELECT trade_date,ts,code,name,side,qty,price,cash_delta,pnl "
                "FROM stock_trades WHERE character_id=? ORDER BY id DESC LIMIT 20",
                (rec["id"],)).fetchall()]
            exchanges = [dict(r) for r in self.db.conn.execute(
                "SELECT ts,amount,gold FROM stock_exchanges WHERE character_id=? "
                "ORDER BY id DESC LIMIT 10", (rec["id"],)).fetchall()]
        today = _today()
        exchanged = sum(int(e["amount"]) for e in exchanges
                        if datetime.fromtimestamp(e["ts"] / 1000).strftime("%Y-%m-%d") == today)
        return {
            "ok": True, "charId": rec["id"], "charName": rec["name"],
            "market": m,
            "symbols": [{"code": c, "name": n} for c, n in SYMBOLS],
            "cash": acc["cash"],
            "exchangeToday": exchanged,
            "exchangeLimit": DAILY_EXCHANGE_LIMIT,
            "gameGold": int(rec["gold"]),
            "positions": lots, "trades": trades, "exchanges": exchanges,
        }

    # ---- 交易 ------------------------------------------------------------
    def action(self, account: Any, cid: int, data: dict[str, Any]) -> dict[str, Any]:
        rec = self._char(account, cid)
        if rec is None:
            return {"ok": False, "error": "角色不存在或不属于该账号。"}
        act = str(data.get("action") or "")
        m = self.market.refresh()
        if not m["active"]:
            return {"ok": False, "error": m["reason"]}
        code = str(data.get("code") or "")
        names = dict(SYMBOLS)
        price = None
        if act in ("buy", "sell"):
            if code not in names:
                return {"ok": False, "error": "标的不在固定名单内。"}
            price = m["prices"].get(code)
            if price is None:
                return {"ok": False, "error": "该标的今日无收盘价。"}
        qty = data.get("qty", 0)
        try:
            qty = int(qty)
        except (TypeError, ValueError):
            qty = 0
        now = _now()
        ts = int(now.timestamp() * 1000)
        td = m["tradeDate"]                     # 行情收盘价所属交易日（展示/流水用）
        buy_day = now.strftime("%Y%m%d")        # T+1 按自然日：买入日分批
        conn = self.db.conn
        try:
            with conn:
                acc = self._ensure(rec["id"])
                cash = int(acc["cash"])
                if act == "buy":
                    if qty <= 0:
                        return {"ok": False, "error": "买入数量必须为正整数。"}
                    cost = int(round(float(price) * qty))
                    if cash < cost:
                        return {"ok": False, "error": f"股币不足：需 {cost}，仅有 {cash}。"}
                    conn.execute("UPDATE stock_accounts SET cash=cash-? WHERE character_id=?",
                                 (cost, rec["id"]))
                    conn.execute(
                        "INSERT INTO stock_positions(character_id,code,buy_trade_date,qty,price) "
                        "VALUES(?,?,?,?,?) ON CONFLICT(character_id,code,buy_trade_date) "
                        "DO UPDATE SET qty=qty+excluded.qty, price=excluded.price",
                        (rec["id"], code, buy_day, qty, float(price)))
                    self._log(conn, rec["id"], td, ts, code, names[code], "buy",
                              qty, float(price), -cost, 0)
                    cash -= cost
                    day_note = f"（按最后交易日 {td} 收盘价）" if td < buy_day else ""
                    reason = (f"已按 {td} 收盘价 {price} 买入 {names[code]} {qty} 股，"
                              f"花费 {cost} 股币（无手续费）{day_note}")
                elif act == "sell":
                    if qty <= 0:
                        return {"ok": False, "error": "卖出数量必须为正整数。"}
                    lots = conn.execute(
                        "SELECT rowid,buy_trade_date,qty,price FROM stock_positions "
                        "WHERE character_id=? AND code=? AND qty>0 "
                        "AND buy_trade_date<? ORDER BY buy_trade_date,rowid",
                        (rec["id"], code, buy_day)).fetchall()
                    available = sum(int(r["qty"]) for r in lots)
                    if qty > available:
                        total = conn.execute(
                            "SELECT COALESCE(SUM(qty),0) FROM stock_positions "
                            "WHERE character_id=? AND code=? AND qty>0",
                            (rec["id"], code)).fetchone()[0]
                        why = ("T+1：按自然日，当日买入次日起才可卖"
                               if total > available else "持仓不足")
                        return {"ok": False, "error": f"{why}：可卖 {available} 股，持有 {total} 股。"}
                    proceeds = int(round(float(price) * qty))
                    cost_basis = 0.0
                    left = qty
                    for lot in lots:
                        take = min(int(lot["qty"]), left)
                        cost_basis += take * float(lot["price"])
                        left -= take
                        if take == int(lot["qty"]):
                            conn.execute("DELETE FROM stock_positions WHERE rowid=?", (lot["rowid"],))
                        else:
                            conn.execute("UPDATE stock_positions SET qty=qty-? WHERE rowid=?",
                                         (take, lot["rowid"]))
                        if left <= 0:
                            break
                    pnl = int(round(proceeds - cost_basis))
                    conn.execute("UPDATE stock_accounts SET cash=cash+? WHERE character_id=?",
                                 (proceeds, rec["id"]))
                    self._log(conn, rec["id"], td, ts, code, names[code], "sell",
                              qty, float(price), proceeds, pnl)
                    cash += proceeds
                    reason = (f"已按 {td} 收盘价 {price} 卖出 {names[code]} {qty} 股，"
                              f"得 {proceeds} 股币，盈亏 {pnl:+d}（无手续费）")
                elif act == "exchange":
                    amount = data.get("amount", 0)
                    try:
                        amount = int(amount)
                    except (TypeError, ValueError):
                        amount = 0
                    if amount <= 0:
                        return {"ok": False, "error": "兑换股币数必须为正整数。"}
                    today = _today()
                    used = conn.execute(
                        "SELECT COALESCE(SUM(amount),0) FROM stock_exchanges "
                        "WHERE character_id=? AND ts>=?",
                        (rec["id"], int(datetime.strptime(today, "%Y-%m-%d").timestamp() * 1000))
                    ).fetchone()[0]
                    if used + amount > DAILY_EXCHANGE_LIMIT:
                        return {"ok": False,
                                "error": f"每日兑换上限 {DAILY_EXCHANGE_LIMIT} 股币，今日已兑 {used}。"}
                    if cash < amount:
                        return {"ok": False, "error": f"股币不足：需 {amount}，仅有 {cash}。"}
                    conn.execute("UPDATE stock_accounts SET cash=cash-? WHERE character_id=?",
                                 (amount, rec["id"]))
                    conn.execute("UPDATE characters SET gold=gold+? WHERE id=?",
                                 (amount, rec["id"]))
                    conn.execute(
                        "INSERT INTO stock_exchanges(character_id,ts,amount,gold,trade_date) "
                        "VALUES(?,?,?,?,?)", (rec["id"], ts, amount, amount, td))
                    cash -= amount
                    new_gold = int(conn.execute(
                        "SELECT gold FROM characters WHERE id=?", (rec["id"],)).fetchone()[0])
                    p = next((q for q in self.service.world.players()
                              if q.character_id == rec["id"]), None)
                    if p is not None:
                        p.gold = new_gold
                    reason = f"已按 1:1 将 {amount} 股币兑为 {amount} 游戏币（今日累计 {used + amount}/{DAILY_EXCHANGE_LIMIT}）"
                else:
                    return {"ok": False, "error": f"未知操作：{act}"}
        except Exception as exc:
            return {"ok": False, "error": f"交易失败：{type(exc).__name__}: {exc}"}
        return {"ok": True, "reason": reason, "cash": cash,
                "tradeDate": td, "price": price}

    @staticmethod
    def _log(conn: Any, cid: int, td: str, ts: int, code: str, name: str,
             side: str, qty: int, price: float, cash_delta: int, pnl: int) -> None:
        conn.execute(
            "INSERT INTO stock_trades(character_id,trade_date,ts,code,name,side,qty,"
            "price,cash_delta,pnl) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (cid, td, ts, code, name, side, qty, price, cash_delta, pnl))
