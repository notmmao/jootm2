"""股票模拟盘：行情适配层 + 股币账本（docs/STOCK-TRADE-PLAN-20261212.md）。

边界：只在 afk.html 网页侧使用；不接真实证券账户、不产生真实资金流。
行情来源腾讯免费接口（qt.gtimg.cn 行情 / smartbox 搜索），按交易日去重、
日历哨兵每日核对一次；前端不直连。
股市规则（用户 2026-12-13 拍板）：全市场 A 股可交易，自选列表管理标的；
交易日 16:00 后按当日收盘价成交，周末/节假日全天沿用最后交易日收盘价；
手续费 0；T+1 按自然日次日；初始股币 1,000,000（一次性）；股币↔游戏金币
双向划转 1:1，每日转入、转出各上限 100,000。
"""
from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .config import PROJECT_ROOT
from .ops_log import OpsLog

# 新用户首次进入股票页签时预置的自选标的；不是可交易白名单——
# 自选之外任意 A 股代码（sh/sz/bj+6 位）加自选后即可买卖。
DEFAULT_SYMBOLS: tuple[tuple[str, str], ...] = (
    ("sh600519", "贵州茅台"),
    ("sz300750", "宁德时代"),
    ("sz002594", "比亚迪"),
    ("sh600036", "招商银行"),
    ("sh601318", "中国平安"),
)
INITIAL_CASH = 1_000_000
DAILY_WITHDRAW_LIMIT = 100_000          # 股币→游戏币 每日上限
DAILY_DEPOSIT_LIMIT = 100_000           # 游戏币→股币 每日上限
FETCH_HOUR = 16
INDEX_CODE = "sh000001"                 # 上证指数：行情带的日期即最后结算交易日
QUOTE_BASE = "http://qt.gtimg.cn/q="
SMARTBOX_BASE = "https://smartbox.gtimg.cn/s3/?v=2&t=all&q="
CODE_RE = re.compile(r"^(sh|sz|bj)\d{6}$")
INDEX_PREFIX_RE = re.compile(r"^(sh000|sz399|bj899)")   # 指数段，不可交易
STOCK_TYPES = {"GP-A", "GP-A-KCB"}      # smartbox 第 5 段的 A 股类型（主板/科创板）
SOURCE_NOTE = ("行情来源：腾讯免费接口（qt.gtimg.cn）；仅作本服模拟盘展示，"
               "不转售、不对外提供，商业上线前须咨询法律意见。")


def _now() -> datetime:
    """可注入时钟：回归测试 patch 它模拟跨自然日，生产就是 datetime.now()。"""
    return datetime.now()


def _today(now: datetime | None = None) -> str:
    return (now or _now()).strftime("%Y-%m-%d")


def parse_smartbox(text: str) -> list[dict]:
    """解析 smartbox 搜索回报：`v_hint="sh~600519~\\u8d35...~gzmt~GP-A^..."`。

    只保留沪深京 A 股（GP-A / GP-A-KCB）；港股/美股/基金/债券等一律过滤。
    """
    m = re.search(r'v_hint="([^"]*)"', text or "")
    if not m or m.group(1) in ("N", ""):
        return []
    out: list[dict] = []
    for entry in m.group(1).split("^"):
        p = entry.split("~")
        if len(p) < 5 or p[0] not in ("sh", "sz", "bj") or not p[1].isdigit():
            continue
        if p[4] not in STOCK_TYPES:
            continue
        name = p[2]
        try:
            name = name.encode("ascii", "backslashreplace").decode("unicode_escape")
        except ValueError:
            pass
        out.append({"code": p[0] + p[1], "name": name})
    return out


class Market:
    """按交易日缓存的行情层：日历哨兵 + 每只标的各自的收盘价。

    窗口判据（用户 2026-12-13 拍板）：交易日 16:00 后按当日收盘价成交；
    周末/节假日全天沿用最后交易日收盘价；交易日盘中不取数、不开放。
    日历由 ``INDEX_CODE`` 行情自带的交易日字段判定（每日核对一次，收盘后
    再核对一次）；每只标的的收盘价独立入库（``quotes[code]``），停牌股沿用
    其自身最后收盘价并按 ``trade_date`` 标注。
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

    def _fetch(self, codes: list[str]) -> dict[str, tuple[str, float, str]]:
        """批量取行情：{code: (名称, 收盘价/最新价, 行情日期YYYYMMDD)}。网络失败抛异常。

        盘中/收盘价区分由调用方按日历哨兵判断；这里只负责解析。
        """
        out: dict[str, tuple[str, float, str]] = {}
        for i in range(0, len(codes), 60):
            batch = codes[i:i + 60]
            req = urllib.request.Request(QUOTE_BASE + ",".join(batch),
                                         headers={"Referer": "https://gu.qq.com/"})
            opener = self.opener or urllib.request.urlopen
            with opener(req, timeout=8) as resp:
                raw = resp.read().decode("gb18030", "replace")
            want = set(batch)
            for line in raw.split(";"):
                if '="' not in line:
                    continue
                head, body = line.split('="', 1)
                code = head.strip().replace("v_", "")
                if code not in want:
                    continue
                f = body.split("~")
                if len(f) < 31 or not f[30][:8].isdigit():
                    continue
                try:
                    price = round(float(f[3]), 2)
                except ValueError:
                    continue
                out[code] = (f[1].strip(), price, f[30][:8])
        return out

    def refresh(self, codes: list[str] | None = None,
                now: datetime | None = None) -> dict[str, Any]:
        """状态读取入口：先核日历（每日至多两次），再补自选列表里过期的收盘价。

        fixture（``JOOTM2_STOCK_FIXTURE``）优先：格式
        ``{"tradeDate": "YYYYMMDD", "prices": {code: price}}``；16:00 前给出
        当日行情即视为盘中，不入库。
        """
        now = now or _now()
        day = _today(now)
        compact = now.strftime("%Y%m%d")
        c = self.cache
        want = [cd for cd in (codes or [])
                if CODE_RE.match(cd) and not INDEX_PREFIX_RE.match(cd)]
        cal = dict(c.get("cal") or {})
        # 每日核一次日历；若上次核到「盘中」，16:00 后要再核一次
        need_cal = (cal.get("checked_on") != day
                    or (cal.get("intraday") and now.hour >= FETCH_HOUR))
        error = ""
        fixture = os.environ.get("JOOTM2_STOCK_FIXTURE")
        if need_cal:
            if fixture:
                try:
                    obj = json.loads(Path(fixture).read_text(encoding="utf-8"))
                    ftd = str(obj["tradeDate"])
                except (OSError, ValueError, KeyError, TypeError):
                    ftd = ""
                    error = "fixture 行情不可用"
                if ftd:
                    if now.hour < FETCH_HOUR and ftd == compact:
                        cal = {"checked_on": day, "intraday": True,
                               "settled": str(cal.get("settled") or "")}
                    else:
                        cal = {"checked_on": day, "intraday": False,
                               "settled": ftd}
                    c["cal"] = cal
                    c["fetched_on"] = day
                    self._save()
            else:
                try:
                    idx = self._fetch([INDEX_CODE])
                except Exception as exc:
                    error = f"日历探测失败：{type(exc).__name__}"
                else:
                    if INDEX_CODE not in idx:
                        error = "日历探测返回不完整"
                    else:
                        ftd = idx[INDEX_CODE][2]
                        intraday = ftd == compact and now.hour < FETCH_HOUR
                        cal = {"checked_on": day, "intraday": intraday,
                               "settled": ftd}
                        c["cal"] = cal
                        c["fetched_on"] = day
                        self._save()
        if cal.get("intraday") and cal.get("checked_on") == day:
            return self.status(now, error=error)
        if not cal.get("settled"):
            return self.status(now, error=error)
        settled = str(cal["settled"])
        quotes = dict(c.get("quotes") or {})
        stale = [cd for cd in want
                 if (quotes.get(cd) or {}).get("trade_date") != settled
                 and (quotes.get(cd) or {}).get("checked_on") != day]
        if stale:
            if fixture:
                try:
                    fobj = json.loads(Path(fixture).read_text(encoding="utf-8"))
                    fp = fobj["prices"]
                    fn = fobj.get("names") or {}
                except (OSError, ValueError, KeyError, TypeError):
                    fp = {}
                    fn = {}
                for cd in stale:
                    if cd in fp:
                        old = quotes.get(cd) or {}
                        quotes[cd] = {"name": str(fn.get(cd) or old.get("name") or cd),
                                      "price": round(float(fp[cd]), 2),
                                      "trade_date": settled, "checked_on": day}
                c["quotes"] = quotes
                c["fetched_on"] = day
                self._save()
            else:
                try:
                    got = self._fetch(stale)
                except Exception as exc:
                    error = f"行情接口不可用：{type(exc).__name__}"
                else:
                    for cd in stale:
                        if cd in got:
                            name, price, ftd = got[cd]
                            quotes[cd] = {"name": name, "price": price,
                                          "trade_date": ftd, "checked_on": day}
                        else:
                            q = dict(quotes.get(cd) or {})
                            q["checked_on"] = day      # 查无此码：当日不再重复请求
                            quotes[cd] = q
                    c["quotes"] = quotes
                    c["fetched_on"] = day
                    self._save()
        return self.status(now, error=error)

    def status(self, now: datetime | None = None, error: str = "") -> dict[str, Any]:
        c = self.cache
        now = now or _now()
        cal = dict(c.get("cal") or {})
        quotes = dict(c.get("quotes") or {})
        td = str(cal.get("settled") or "")
        compact = now.strftime("%Y%m%d")
        weekend = now.weekday() >= 5
        prices = {k: float(v["price"]) for k, v in quotes.items()
                  if v.get("price") is not None}
        dates = {k: str(v.get("trade_date") or "") for k, v in quotes.items()
                 if v.get("price") is not None}
        names = {k: str(v.get("name") or k) for k, v in quotes.items() if v}
        # 窗口开放 = 已知最后结算交易日 且 当前不是交易日盘中
        intraday = bool(cal.get("intraday")) and cal.get("checked_on") == _today(now)
        active = bool(td) and not intraday
        if active:
            if weekend or td < compact:
                reason = f"周末/节假日沿用最后交易日 {td} 收盘价，可交易"
            else:
                reason = f"交易日收盘价已更新（{td}），可交易"
            if error:
                reason += f"（行情刷新失败：{error}，沿用缓存快照）"
        else:
            reason = error or ("交易日盘中暂不可交易，16:00 收盘后开放"
                               if intraday
                               else "尚无可用收盘价，暂不可交易")
        return {
            "ok": not error,
            "error": error,
            "sourceNote": SOURCE_NOTE,
            "tradeDate": td,
            "prices": prices,
            "dates": dates,
            "names": names,
            "active": active,
            "fetchedOn": c.get("fetched_on") or "",
            "reason": reason,
        }

    def search(self, q: str, limit: int = 20) -> dict[str, Any]:
        """按名称/拼音/代码搜 A 股；只返回可交易的沪深京个股。"""
        q = (q or "").strip().lower()
        if not q:
            return {"ok": False, "error": "请输入股票名称或代码。"}
        fixture = os.environ.get("JOOTM2_STOCK_FIXTURE")
        if fixture:
            try:
                obj = json.loads(Path(fixture).read_text(encoding="utf-8"))
                fp = obj["prices"]
                fn = obj.get("names") or {}
            except (OSError, ValueError, KeyError, TypeError):
                fn = {}
            else:
                if CODE_RE.match(q):
                    if q in fn or q in fp:
                        return {"ok": True, "results": [{"code": q,
                                                         "name": str(fn.get(q) or q)}]}
                    return {"ok": False, "error": "fixture 行情无此代码。"}
                if re.fullmatch(r"\d{6}", q):
                    hits = [{"code": cd, "name": str(fn.get(cd) or cd)}
                            for cd in (f"sh{q}", f"sz{q}", f"bj{q}") if cd in fp]
                    return {"ok": bool(hits), "results": hits[:limit],
                            **({} if hits else {"error": "未找到该 6 位代码对应的 A 股。"})}
                hits = [{"code": cd, "name": str(fn.get(cd) or cd)}
                        for cd in fp if fn.get(cd) and q in str(fn[cd])]
                return {"ok": bool(hits), "results": hits[:limit],
                        **({} if hits else {"error": "fixture 模式按名称精确匹配。"})}
        if CODE_RE.match(q):
            if INDEX_PREFIX_RE.match(q):
                return {"ok": False, "error": "指数/板块代码不可交易，请输入个股。"}
            try:
                got = self._fetch([q])
            except Exception as exc:
                return {"ok": False, "error": f"搜索接口不可用：{type(exc).__name__}"}
            if q in got and got[q][0]:
                return {"ok": True, "results": [{"code": q, "name": got[q][0]}]}
            return {"ok": False, "error": "腾讯行情无此代码（仅支持沪深京 A 股）。"}
        candidates = None
        if re.fullmatch(r"\d{6}", q):
            try:
                got = self._fetch([p + q for p in ("sh", "sz", "bj")])
            except Exception as exc:
                return {"ok": False, "error": f"搜索接口不可用：{type(exc).__name__}"}
            candidates = [{"code": cd, "name": v[0]} for cd, v in got.items() if v[0]]
            return {"ok": bool(candidates), "results": candidates[:limit],
                    **({} if candidates else
                       {"error": "未找到该 6 位代码对应的沪深京 A 股。"})}
        try:
            req = urllib.request.Request(SMARTBOX_BASE + urllib.parse.quote(q),
                                         headers={"Referer": "https://gu.qq.com/",
                                                  "User-Agent": "Mozilla/5.0"})
            opener = self.opener or urllib.request.urlopen
            with opener(req, timeout=8) as resp:
                text = resp.read().decode("gb18030", "replace")
        except Exception as exc:
            return {"ok": False, "error": f"搜索接口不可用：{type(exc).__name__}"}
        results = parse_smartbox(text)[:limit]
        if not results:
            return {"ok": False, "error": "未找到匹配的 A 股（支持名称/拼音，或 6 位代码）。"}
        return {"ok": True, "results": results}


class StockService:
    """股币账本、自选与游戏金币双向划转；与 db.conn 同事务，避免单边落账。"""

    def __init__(self, service: Any):
        self.service = service
        self.db = service.db
        self.market = Market()
        # 每笔股票操作（买卖/划转/自选）落一条 JSONL 审计日志，带前后余额，
        # 与 DB 流水互为印证，方便对账（用户 2026-12-13）。IO 失败静默降级。
        cfg = getattr(service, "config", None)
        self.audit = OpsLog(
            getattr(cfg, "ops_log_dir", PROJECT_ROOT / "data" / "ops-logs"),
            "stock",
            enabled=bool(getattr(cfg, "ops_stock_log_enabled", 1)))

    # ---- 只读视图 --------------------------------------------------------
    def _char(self, account: Any, cid: int) -> dict | None:
        try:
            cid = int(cid)
        except (TypeError, ValueError):
            return None
        return next((c for c in self.db.list_characters(account.id)
                     if c["id"] == cid), None)

    def _ensure(self, cid: int) -> dict:
        """开股本账户（百万本金）并预置自选名单；幂等。

        老玩家改版前已开户（自选表为空）时也回填一次预置 5 只，保持
        与旧「固定名单」体验连续。
        """
        conn = self.db.conn
        row = conn.execute("SELECT * FROM stock_accounts WHERE character_id=?",
                           (cid,)).fetchone()
        if row is None:
            with conn:
                conn.execute(
                    "INSERT OR IGNORE INTO stock_accounts(character_id,cash) VALUES(?,?)",
                    (cid, INITIAL_CASH))
        if not self._watch(cid):
            with conn:
                ts = int(_now().timestamp() * 1000)
                for i, (code, name) in enumerate(DEFAULT_SYMBOLS):
                    conn.execute(
                        "INSERT OR IGNORE INTO stock_watchlist(character_id,code,name,"
                        "added_at) VALUES(?,?,?,?)", (cid, code, name, ts + i))
            row = conn.execute("SELECT * FROM stock_accounts WHERE character_id=?",
                               (cid,)).fetchone()
        if row is None:
            row = conn.execute("SELECT * FROM stock_accounts WHERE character_id=?",
                               (cid,)).fetchone()
        return dict(row)

    def _watch(self, cid: int) -> list[dict]:
        return [dict(r) for r in self.db.conn.execute(
            "SELECT code,name FROM stock_watchlist WHERE character_id=?"
            " ORDER BY added_at,code", (cid,)).fetchall()]

    def state(self, account: Any, cid: int) -> dict[str, Any]:
        rec = self._char(account, cid)
        if rec is None:
            return {"ok": False, "error": "角色不存在或不属于该账号。"}
        with self.db.conn:
            acc = self._ensure(rec["id"])
            watch = self._watch(rec["id"])
            lots = [dict(r) for r in self.db.conn.execute(
                "SELECT code,buy_trade_date,qty,price FROM stock_positions "
                "WHERE character_id=? AND qty>0 ORDER BY buy_trade_date,code",
                (rec["id"],)).fetchall()]
            trades = [dict(r) for r in self.db.conn.execute(
                "SELECT trade_date,ts,code,name,side,qty,price,cash_delta,pnl "
                "FROM stock_trades WHERE character_id=? ORDER BY id DESC LIMIT 20",
                (rec["id"],)).fetchall()]
            exchanges = [dict(r) for r in self.db.conn.execute(
                "SELECT ts,amount,gold,direction FROM stock_exchanges "
                "WHERE character_id=? ORDER BY id DESC LIMIT 20",
                (rec["id"],)).fetchall()]
        codes = [w["code"] for w in watch]
        codes += [l["code"] for l in lots if l["code"] not in codes]
        m = self.market.refresh(codes)
        names = dict(m.get("names") or {})
        symbols = [{"code": w["code"], "name": names.get(w["code"]) or w["name"],
                    "watch": True} for w in watch]
        for l in lots:
            if l["code"] not in {s["code"] for s in symbols}:
                symbols.append({"code": l["code"], "name": names.get(l["code"]) or l["code"],
                                "watch": False})
        today = _today()
        same_day = lambda e: datetime.fromtimestamp(e["ts"] / 1000).strftime("%Y-%m-%d") == today
        out_today = sum(int(e["amount"]) for e in exchanges
                        if e.get("direction", "out") == "out" and same_day(e))
        in_today = sum(int(e["amount"]) for e in exchanges
                       if e.get("direction") == "in" and same_day(e))
        return {
            "ok": True, "charId": rec["id"], "charName": rec["name"],
            "market": m,
            "symbols": symbols,
            "cash": acc["cash"],
            "withdrawToday": out_today, "withdrawLimit": DAILY_WITHDRAW_LIMIT,
            "depositToday": in_today, "depositLimit": DAILY_DEPOSIT_LIMIT,
            "gameGold": int(rec["gold"]),
            "positions": lots, "trades": trades, "exchanges": exchanges,
        }

    # ---- 交易 ------------------------------------------------------------
    def action(self, account: Any, cid: int, data: dict[str, Any]) -> dict[str, Any]:
        """统一入口：执行后无论成败都记一条 ``stock_op`` 审计事件。"""
        rec = self._char(account, cid)
        before_cash = before_gold = None
        if rec is not None:
            with self.db.conn:
                acc = self._ensure(rec["id"])       # 首笔也保证有真实「操作前」余额
            before_cash = int(acc["cash"])
            before_gold = int(rec["gold"])
        res = self._action_impl(account, cid, data)
        self._audit(rec, data, res, before_cash, before_gold)
        return res

    def _audit(self, rec, data, res, before_cash, before_gold) -> None:
        try:
            act = str(data.get("action") or "")
            after_gold = None
            if act in ("exchange", "withdraw", "deposit") and rec is not None:
                g = self.db.conn.execute(
                    "SELECT gold FROM characters WHERE id=?", (rec["id"],)).fetchone()
                after_gold = int(g["gold"]) if g else None
            self.audit.event(
                "stock_op",
                charId=rec["id"] if rec else None,
                charName=rec["name"] if rec else "",
                action=act,
                code=str(data.get("code") or "").strip().lower(),
                qty=data.get("qty"), amount=data.get("amount"),
                ok=bool(res.get("ok")),
                tradeDate=res.get("tradeDate") or "",
                price=res.get("price"),
                cash_before=before_cash, cash_after=res.get("cash"),
                gold_before=before_gold, gold_after=after_gold,
                note=res.get("reason") or res.get("error") or "")
        except Exception:
            pass  # 审计失败绝不影响交易回执

    def _action_impl(self, account: Any, cid: int, data: dict[str, Any]) -> dict[str, Any]:
        rec = self._char(account, cid)
        if rec is None:
            return {"ok": False, "error": "角色不存在或不属于该账号。"}
        act = str(data.get("action") or "")
        code = str(data.get("code") or "").strip().lower()
        conn = self.db.conn
        # 自选维护不依赖行情窗口，全天可用
        if act in ("add_watch", "del_watch"):
            return self._watch_action(rec["id"], act, code)
        if act in ("buy", "sell") and (not CODE_RE.match(code)
                                       or INDEX_PREFIX_RE.match(code)):
            return {"ok": False,
                    "error": "股票代码无效：仅支持沪深京 A 股（sh/sz/bj+6 位数字）。"}
        m = self.market.refresh([code])
        if not m["active"]:
            return {"ok": False, "error": m["reason"]}
        price = None
        if act in ("buy", "sell"):
            price = m["prices"].get(code)
            if price is None:
                return {"ok": False, "error": "该标的暂无可用收盘价（代码有误或行情未覆盖）。"}
        names = dict(m.get("names") or {})
        with conn:
            watch_names = {w["code"]: w["name"] for w in self._watch(rec["id"])}
        name = watch_names.get(code) or names.get(code) or code
        qty = data.get("qty", 0)
        try:
            qty = int(qty)
        except (TypeError, ValueError):
            qty = 0
        now = _now()
        ts = int(now.timestamp() * 1000)
        td = m["tradeDate"]                     # 日历哨兵的结算交易日（展示/流水用）
        buy_day = now.strftime("%Y%m%d")        # T+1 按自然日：买入日分批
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
                    self._log(conn, rec["id"], td, ts, code, name, "buy",
                              qty, float(price), -cost, 0)
                    cash -= cost
                    day_note = f"（按最后交易日 {td} 收盘价）" if td < buy_day else ""
                    reason = (f"已按 {td} 收盘价 {price} 买入 {name} {qty} 股，"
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
                    self._log(conn, rec["id"], td, ts, code, name, "sell",
                              qty, float(price), proceeds, pnl)
                    cash += proceeds
                    reason = (f"已按 {td} 收盘价 {price} 卖出 {name} {qty} 股，"
                              f"得 {proceeds} 股币，盈亏 {pnl:+d}（无手续费）")
                elif act in ("exchange", "withdraw"):
                    amount = self._amount(data)
                    if amount <= 0:
                        return {"ok": False, "error": "转出股币数必须为正整数。"}
                    used = conn.execute(
                        "SELECT COALESCE(SUM(amount),0) FROM stock_exchanges "
                        "WHERE character_id=? AND direction='out' AND ts>=?",
                        (rec["id"], self._day_start_ms(now))).fetchone()[0]
                    if used + amount > DAILY_WITHDRAW_LIMIT:
                        return {"ok": False,
                                "error": f"每日转出上限 {DAILY_WITHDRAW_LIMIT} 股币，今日已转 {used}。"}
                    if cash < amount:
                        return {"ok": False, "error": f"股币不足：需 {amount}，仅有 {cash}。"}
                    conn.execute("UPDATE stock_accounts SET cash=cash-? WHERE character_id=?",
                                 (amount, rec["id"]))
                    conn.execute("UPDATE characters SET gold=gold+? WHERE id=?",
                                 (amount, rec["id"]))
                    conn.execute(
                        "INSERT INTO stock_exchanges(character_id,ts,amount,gold,trade_date,"
                        "direction) VALUES(?,?,?,?,?,?)",
                        (rec["id"], ts, amount, amount, td, "out"))
                    cash -= amount
                    new_gold = int(conn.execute(
                        "SELECT gold FROM characters WHERE id=?", (rec["id"],)).fetchone()[0])
                    p = next((q for q in self.service.world.players()
                              if q.character_id == rec["id"]), None)
                    if p is not None:
                        p.gold = new_gold
                    reason = (f"已按 1:1 将 {amount} 股币兑为 {amount} 游戏币"
                              f"（今日已转 {used + amount}/{DAILY_WITHDRAW_LIMIT}）")
                elif act == "deposit":
                    amount = self._amount(data)
                    if amount <= 0:
                        return {"ok": False, "error": "转入股币数必须为正整数。"}
                    used = conn.execute(
                        "SELECT COALESCE(SUM(amount),0) FROM stock_exchanges "
                        "WHERE character_id=? AND direction='in' AND ts>=?",
                        (rec["id"], self._day_start_ms(now))).fetchone()[0]
                    if used + amount > DAILY_DEPOSIT_LIMIT:
                        return {"ok": False,
                                "error": f"每日转入上限 {DAILY_DEPOSIT_LIMIT} 股币，今日已转 {used}。"}
                    gold = int(conn.execute(
                        "SELECT gold FROM characters WHERE id=?", (rec["id"],)).fetchone()[0])
                    if gold < amount:
                        return {"ok": False, "error": f"游戏币不足：需 {amount}，仅有 {gold}。"}
                    conn.execute("UPDATE characters SET gold=gold-? WHERE id=? AND gold>=?",
                                 (amount, rec["id"], amount))
                    conn.execute("UPDATE stock_accounts SET cash=cash+? WHERE character_id=?",
                                 (amount, rec["id"]))
                    conn.execute(
                        "INSERT INTO stock_exchanges(character_id,ts,amount,gold,trade_date,"
                        "direction) VALUES(?,?,?,?,?,?)",
                        (rec["id"], ts, amount, amount, td, "in"))
                    cash += amount
                    new_gold = gold - amount
                    p = next((q for q in self.service.world.players()
                              if q.character_id == rec["id"]), None)
                    if p is not None:
                        p.gold = new_gold
                    reason = (f"已按 1:1 将 {amount} 游戏币兑为 {amount} 股币"
                              f"（今日已转 {used + amount}/{DAILY_DEPOSIT_LIMIT}）")
                else:
                    return {"ok": False, "error": f"未知操作：{act}"}
        except Exception as exc:
            return {"ok": False, "error": f"交易失败：{type(exc).__name__}: {exc}"}
        return {"ok": True, "reason": reason, "cash": cash,
                "tradeDate": td, "price": price}

    # ---- 自选 ------------------------------------------------------------
    def _watch_action(self, cid: int, act: str, code: str) -> dict[str, Any]:
        conn = self.db.conn
        with conn:
            self._ensure(cid)
            if act == "del_watch":
                n = conn.execute(
                    "DELETE FROM stock_watchlist WHERE character_id=? AND code=?",
                    (cid, code)).rowcount
                return ({"ok": True, "reason": f"已从自选移除 {code}（持仓与交易不受影响）。"}
                        if n else {"ok": False, "error": "该标的不在自选列表内。"})
            if not CODE_RE.match(code) or INDEX_PREFIX_RE.match(code):
                return {"ok": False,
                        "error": "股票代码无效：仅支持沪深京 A 股（sh/sz/bj+6 位数字）。"}
            hit = conn.execute(
                "SELECT 1 FROM stock_watchlist WHERE character_id=? AND code=?",
                (cid, code)).fetchone()
            if hit:
                return {"ok": False, "error": "该标的已在自选列表内。"}
            # 名称优先取行情缓存，其次单次联网解析；失败不阻塞加自选
            name = ""
            m = self.market.refresh([code])
            name = str((m.get("names") or {}).get(code) or "")
            if not name:
                try:
                    got = self.market._fetch([code])
                    name = got[code][0] if code in got else ""
                except Exception:
                    name = ""
            if not name and not m["active"]:
                return {"ok": False, "error": f"无法识别代码 {code}（腾讯行情无此标的）。"}
            conn.execute(
                "INSERT INTO stock_watchlist(character_id,code,name,added_at) VALUES(?,?,?,?)",
                (cid, code, name or code, int(_now().timestamp() * 1000)))
            return {"ok": True, "reason": f"已加入自选：{name or code}（{code}）。"}

    def search(self, q: str) -> dict[str, Any]:
        return self.market.search(q)

    @staticmethod
    def _amount(data: dict[str, Any]) -> int:
        try:
            return int(data.get("amount", 0))
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _day_start_ms(now: datetime) -> int:
        return int(now.replace(hour=0, minute=0, second=0, microsecond=0)
                   .timestamp() * 1000)

    @staticmethod
    def _log(conn: Any, cid: int, td: str, ts: int, code: str, name: str,
             side: str, qty: int, price: float, cash_delta: int, pnl: int) -> None:
        conn.execute(
            "INSERT INTO stock_trades(character_id,trade_date,ts,code,name,side,qty,"
            "price,cash_delta,pnl) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (cid, td, ts, code, name, side, qty, price, cash_delta, pnl))
