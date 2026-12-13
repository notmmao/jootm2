#!/usr/bin/env python3
"""股票模拟盘单测（纯 stdlib，D:/Python310/python.exe）。

2026-12-13 全市场改版覆盖：百万本金 / 存量账户补差迁移（幂等）/
自选列表维护（增删、不依赖窗口）/ 任意 A 股代码买入卖出 / 指数与非法码拒绝 /
双向划转（股币↔游戏币 1:1，每日各上限 100,000）/ 交易日字段解析 /
搜索解析 / 日历哨兵窗口 / 周末与节假日沿用最后交易日价 / 接口失败兜底。

时钟统一 patch `pyserver.stock._now`，不依赖运行当天真实日期。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver import stock as stock_mod                 # noqa: E402
from pyserver.db import Database                        # noqa: E402
from pyserver.stock import (Market, StockService,        # noqa: E402
                            DEFAULT_SYMBOLS, INITIAL_CASH,
                            DAILY_WITHDRAW_LIMIT, DAILY_DEPOSIT_LIMIT,
                            parse_smartbox)

P = F = 0
CLOCK: dict[str, datetime] = {"now": datetime(2026, 12, 11, 17, 0)}
stock_mod._now = lambda: CLOCK["now"]


def tick(year, month, day, hour=17, minute=0):
    CLOCK["now"] = datetime(year, month, day, hour, minute)


def check(name, cond, detail=""):
    global P, F
    ok = bool(cond)
    P, F = P + ok, F + (not ok)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))


def fake_account(aid=1):
    class A:
        id = aid
        username = "tester"
    return A()


class StubWorld:
    def players(self):
        return []


def write_fixture(path: Path, trade_date: str, prices: dict) -> None:
    path.write_text(json.dumps({"tradeDate": trade_date, "prices": prices}),
                    encoding="utf-8")


def new_char(db: Database, name="叶奈法", gold=500) -> int:
    acc = db.register(name + "_acct", "pw")
    return db.insert_character({
        "account_id": acc.id, "name": name, "sex": 0, "hair": 1, "job": 0,
        "level": 32, "exp": 0, "map_name": "3", "x": 1, "y": 1, "dir": 0,
        "hp": 100, "mp": 100, "gold": gold, "home_map": "3", "home_x": 1,
        "home_y": 1, "items": [], "storage": [], "skills": "[]",
        "quick_slots": [], "created_at": int(time.time() * 1000)}), acc


def make_service(db: Database, log_dir=None) -> StockService:
    stub = type("Svc", (), {})()
    stub.db, stub.world = db, StubWorld()
    stub.config = type("Cfg", (), {
        "ops_log_dir": log_dir or (db.path.parent / "ops"),
        "ops_stock_log_enabled": 1})()
    return StockService(stub)


class FakeResp:
    def __init__(self, data: bytes):
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.data


def quote_row(code, name, price, ts):
    fields = ["1", name, code[2:], price, "0"] + [""] * 25 + [ts]
    return f'v_{code}="' + "~".join(fields) + '";'


def main():
    tmp = Path(stock_mod.PROJECT_ROOT / "data" / "tmp" /
               ("jootm2_stock_" + str(int(time.time() * 1000))))
    tmp.mkdir(parents=True, exist_ok=True)
    old_dir = os.environ.get("JOOTM2_STOCK_DATA_DIR")
    old_fix = os.environ.get("JOOTM2_STOCK_FIXTURE")
    fixture = tmp / "quotes.json"
    os.environ["JOOTM2_STOCK_DATA_DIR"] = str(tmp / "market")
    os.environ["JOOTM2_STOCK_FIXTURE"] = str(fixture)
    try:
        tick(2026, 12, 11, 17, 0)                     # 周五收盘后
        db = Database(tmp / "test.db")
        cid, acc = new_char(db)
        svc = make_service(db)
        account = fake_account(acc.id)
        prices = {c: round(10 + i * 3.7, 2) for i, (c, _) in enumerate(DEFAULT_SYMBOLS)}
        prices["sh601899"] = 18.20                    # 紫金矿业（自选外，验证全市场）
        write_fixture(fixture, "20261211", prices)

        print("\n[1] 百万本金 / 自选预置 / 窗口")
        s = svc.state(account, cid)
        check("初始股币 1,000,000", s["cash"] == 1_000_000, str(s["cash"]))
        check("INITIAL_CASH 常量一致", INITIAL_CASH == 1_000_000)
        check("预置自选 5 只", len(s["symbols"]) == 5, str(s["symbols"]))
        check("全部为自选标的", all(x["watch"] for x in s["symbols"]))
        check("日历交易日来自行情", s["market"]["tradeDate"] == "20261211")
        check("窗口开放", s["market"]["active"] is True, s["market"]["reason"])
        check("转出上限 100,000", s["withdrawLimit"] == DAILY_WITHDRAW_LIMIT == 100_000)
        check("转入上限 100,000", s["depositLimit"] == DAILY_DEPOSIT_LIMIT == 100_000)
        check("合规来源标注", "腾讯免费接口" in s["market"]["sourceNote"])

        print("\n[2] 自选外任意 A 股买入（全市场）")
        r = svc.action(account, cid, {"action": "buy", "code": "sh601899", "qty": 100})
        check("自选外标的买入成功", r["ok"], str(r))
        check("成交价=收盘价 18.20，花费 1820", r["price"] == 18.20 and r["cash"] == 1_000_000 - 1820,
              str(r["cash"]))
        s2 = svc.state(account, cid)
        held = [x for x in s2["symbols"] if x["code"] == "sh601899"]
        check("持仓标的并入列表且标注非自选", held and held[0]["watch"] is False, str(held))
        check("持仓分批可见", any(p["code"] == "sh601899" for p in s2["positions"]))

        print("\n[3] 加自选 / 移除自选（不依赖行情窗口）")
        aw = svc.action(account, cid, {"action": "add_watch", "code": "sh601899"})
        check("加自选成功", aw["ok"], str(aw))
        check("加自选后 watch=True",
              any(x["code"] == "sh601899" and x["watch"]
                  for x in svc.state(account, cid)["symbols"]))
        dw = svc.action(account, cid, {"action": "del_watch", "code": "sh601899"})
        check("移除自选成功（持仓仍在）", dw["ok"], str(dw))
        s3 = svc.state(account, cid)
        check("移除后仍作为持仓列出", any(x["code"] == "sh601899" for x in s3["symbols"]))
        check("移除自选不影响持仓", any(p["code"] == "sh601899" for p in s3["positions"]))
        dup = svc.action(account, cid, {"action": "add_watch", "code": "sh600519"})
        check("重复加自选被拒", not dup["ok"] and "已在自选" in dup["error"], str(dup))

        print("\n[4] 非法代码 / 指数拒绝")
        bad1 = svc.action(account, cid, {"action": "buy", "code": "sh000001", "qty": 1})
        check("买入指数代码被拒", not bad1["ok"] and "代码无效" in bad1["error"], str(bad1))
        bad2 = svc.action(account, cid, {"action": "buy", "code": "usAAPL", "qty": 1})
        check("买入非 A 股代码被拒", not bad2["ok"] and "代码无效" in bad2["error"], str(bad2))
        bad3 = svc.action(account, cid, {"action": "add_watch", "code": "sz399001"})
        check("加指数进自选被拒", not bad3["ok"] and "代码无效" in bad3["error"], str(bad3))

        print("\n[5] T+1 按自然日 / 资金与持仓不足")
        r2 = svc.action(account, cid, {"action": "sell", "code": "sh601899", "qty": 100})
        check("同自然日卖出被 T+1 拒", not r2["ok"] and "T+1" in r2["error"], str(r2))
        big = svc.action(account, cid, {"action": "buy", "code": "sh600519", "qty": 9999999})
        check("股币不足被拒", not big["ok"] and "股币不足" in big["error"], str(big))
        nos = svc.action(account, cid, {"action": "sell", "code": "sz002594", "qty": 1})
        check("持仓不足被拒", not nos["ok"] and "持仓不足" in nos["error"], str(nos))
        tick(2026, 12, 12, 10, 0)                     # 周六上午
        check("周末窗口开放", svc.state(account, cid)["market"]["active"] is True)
        r5 = svc.action(account, cid, {"action": "sell", "code": "sh601899", "qty": 100})
        check("自然日次日卖出成功", r5["ok"], str(r5))
        check("卖出盈亏 0（价格不变）", svc.state(account, cid)["trades"][0]["pnl"] == 0)

        print("\n[6] 双向划转：股币→游戏币（转出）")
        e = svc.action(account, cid, {"action": "exchange", "amount": 1000})
        check("转出成功", e["ok"], str(e))
        st = svc.state(account, cid)
        check("游戏币 +1000（起始 500→…）", st["gameGold"] == 500 + 1000, str(st["gameGold"]))
        check("今日转出 1000", st["withdrawToday"] == 1000)
        check("划转流水记 direction=out",
              st["exchanges"][0]["direction"] == "out", str(st["exchanges"][0]))
        e2 = svc.action(account, cid, {"action": "exchange", "amount": DAILY_WITHDRAW_LIMIT})
        check("超转出日限被拒", not e2["ok"] and "上限" in e2["error"], str(e2))
        e3 = svc.action(account, cid, {"action": "exchange", "amount": DAILY_WITHDRAW_LIMIT - 1000})
        check("补足到 100,000 成功", e3["ok"], str(e3))
        check("补足后今日转出满额",
              svc.state(account, cid)["withdrawToday"] == DAILY_WITHDRAW_LIMIT)

        print("\n[7] 双向划转：游戏币→股币（转入）")
        d0 = svc.state(account, cid)
        gold_before = d0["gameGold"]
        cash_before = d0["cash"]
        dep = svc.action(account, cid, {"action": "deposit", "amount": 500})
        check("转入成功", dep["ok"], str(dep))
        d1 = svc.state(account, cid)
        check("股币 +500", d1["cash"] == cash_before + 500, str(d1["cash"]))
        check("游戏币 -500", d1["gameGold"] == gold_before - 500, str(d1["gameGold"]))
        check("今日转入 500", d1["depositToday"] == 500)
        check("划转流水记 direction=in", d1["exchanges"][0]["direction"] == "in")
        dep_big = svc.action(account, cid, {"action": "deposit", "amount": 999999999})
        check("游戏币不足转入被拒", not dep_big["ok"]
              and ("游戏币不足" in dep_big["error"] or "上限" in dep_big["error"]), str(dep_big))
        # 转入日限：金币拉满后累加到上限
        db.conn.execute("UPDATE characters SET gold=200000 WHERE id=?", (cid,))
        dep2 = svc.action(account, cid, {"action": "deposit", "amount": DAILY_DEPOSIT_LIMIT})
        check("累加超转入日限被拒", not dep2["ok"] and "上限" in dep2["error"], str(dep2))
        dep3 = svc.action(account, cid, {"action": "deposit", "amount": DAILY_DEPOSIT_LIMIT - 500})
        check("补足转入到 100,000 成功", dep3["ok"], str(dep3))

        print("\n[8] 跨自然日：次日划转额度重置")
        tick(2026, 12, 13, 11, 0)                     # 周日
        sn = svc.state(account, cid)
        check("周日转出额度重置", sn["withdrawToday"] == 0, str(sn["withdrawToday"]))
        check("周日转入额度重置", sn["depositToday"] == 0, str(sn["depositToday"]))
        check("周日窗口仍开放", sn["market"]["active"] is True)

        print("\n[9] 存量账户补差迁移（幂等）")
        mdb = Database(tmp / "mig.db")
        macc = mdb.register("old", "pw")
        mcid = mdb.insert_character({
            "account_id": macc.id, "name": "老角色", "sex": 0, "hair": 1, "job": 0,
            "level": 10, "exp": 0, "map_name": "3", "x": 1, "y": 1, "dir": 0,
            "hp": 50, "mp": 50, "gold": 0, "home_map": "3", "home_x": 1, "home_y": 1,
            "items": [], "storage": [], "skills": "[]", "quick_slots": [],
            "created_at": int(time.time() * 1000)})
        # 模拟改版前已开户且本金为旧值 10000：撤销标记后再跑迁移
        mdb.conn.execute("INSERT OR REPLACE INTO stock_accounts(character_id,cash) VALUES(?,10000)",
                         (mcid,))
        mdb.conn.execute("DELETE FROM meta WHERE key=?", (mdb._STOCK_CAPITAL_KEY,))
        mdb._migrate_stock_capital()
        row = mdb.conn.execute("SELECT cash FROM stock_accounts WHERE character_id=?",
                               (mcid,)).fetchone()
        check("老账户补差到 1,000,000", row["cash"] == 1_000_000, str(row["cash"]))
        mdb._migrate_stock_capital()                 # 再跑一次不应叠加
        row2 = mdb.conn.execute("SELECT cash FROM stock_accounts WHERE character_id=?",
                                (mcid,)).fetchone()
        check("迁移幂等（不重复补差）", row2["cash"] == 1_000_000, str(row2["cash"]))
        # 老账户自选为空 → _ensure 回填预置
        msvc = make_service(mdb)
        ms = msvc.state(fake_account(macc.id), mcid)
        check("老账户回填预置自选", len([x for x in ms["symbols"] if x["watch"]]) == 5,
              str(ms["symbols"]))
        mdb.close()

        print("\n[10] 日历哨兵：交易日盘中不开放 / 收盘后开放")
        os.environ.pop("JOOTM2_STOCK_FIXTURE", None)
        intraday_idx = quote_row("sh000001", "上证指数", "3629.10", "20261215103000")

        def intraday_opener(req, timeout):
            return FakeResp(intraday_idx.encode("gb18030"))
        m_intra = Market(data_dir=Path(tmp / "market_intra"), opener=intraday_opener)
        tick(2026, 12, 15, 10, 0)                     # 周二盘中
        st_intra = m_intra.refresh([c for c, _ in DEFAULT_SYMBOLS])
        check("盘中窗口不开放", st_intra["active"] is False, st_intra["reason"])
        # 收盘后同一 Market 换 opener 返回当日结算
        close_idx = quote_row("sh000001", "上证指数", "3640.00", "20261215161459")
        m_intra.opener = lambda req, timeout: FakeResp(close_idx.encode("gb18030"))
        tick(2026, 12, 15, 17, 0)
        st_close = m_intra.refresh([])
        check("收盘后按当日开放", st_close["active"] is True
              and st_close["tradeDate"] == "20261215", str(st_close["tradeDate"]))

        print("\n[11] 腾讯字段解析 / 接口失败兜底")
        raw = ";".join([
            quote_row("sh000001", "上证指数", "3629.10", "20261211161459"),
            quote_row("sh600519", "贵州茅台", "1542.00", "20261211161459")])
        good = Market(data_dir=Path(tmp / "market4"),
                      opener=lambda req, timeout: FakeResp(raw.encode("gb18030")))
        g = good.refresh(["sh600519"], now=datetime(2026, 12, 11, 17, 0))
        check("字段3=收盘价、字段30=交易日", g["prices"].get("sh600519") == 1542.0
              and g["tradeDate"] == "20261211", str(g))
        bad = Market(data_dir=Path(tmp / "market5"),
                     opener=lambda req, timeout: (_ for _ in ()).throw(OSError("offline")))
        b = bad.refresh(["sh600519"], now=datetime(2026, 12, 11, 17, 0))
        check("接口失败不冒充可交易", b["active"] is False or "不可用" in b["error"]
              or "失败" in b["error"], str(b.get("error") or b.get("reason")))

        print("\n[12] 搜索解析 / Market.search")
        sb = parse_smartbox('v_hint="sh~600519~\\u8d35\\u5dde\\u8305\\u53f0~gzmt~GP-A'
                            '^hk~00700~\\u817e\\u8baf~tx~GP^sh~688981~\\u4e2d\\u82af\\u56fd\\u9645'
                            '~zxgj~GP-A-KCB^"')
        codes = [x["code"] for x in sb]
        check("过滤港股只留 A 股", "sh600519" in codes and "sh688981" in codes
              and "hk00700" not in codes, str(sb))
        check("中文转义还原", any(x["name"] == "贵州茅台" for x in sb))
        check("空/无结果返回空", parse_smartbox('v_hint="N";') == [])
        def s_opener(req, timeout):
            u = req.full_url if hasattr(req, "full_url") else str(req)
            if "smartbox" in u:
                body = 'v_hint="sz~000001~\\u5e73\\u5b89\\u94f6\\u884c~payh~GP-A^"'
            else:
                body = quote_row("sh600519", "贵州茅台", "1542.00", "20261211161459")
            return FakeResp(body.encode("gb18030"))
        smk = Market(data_dir=Path(tmp / "market_search"), opener=s_opener)
        sr = smk.search("平安")
        check("Market.search 命中", sr["ok"] and sr["results"][0]["code"] == "sz000001", str(sr))
        sr2 = smk.search("sh600519")
        check("Market.search 完整代码走行情解析",
              sr2["ok"] is True and sr2["results"][0]["name"] == "贵州茅台", str(sr2))
        sr3 = smk.search("sh000001")
        check("Market.search 拒绝指数代码", not sr3["ok"] and "指数" in sr3["error"], str(sr3))

        print("\n[13] 每笔操作 JSONL 审计日志（对账）")
        adir = tmp / "audit"
        adb = Database(tmp / "audit.db")
        ac_id, aacc = new_char(adb, name="审计员", gold=3000)
        asvc = make_service(adb, log_dir=adir)
        aacct = fake_account(aacc.id)
        tick(2026, 12, 11, 17, 0)
        write_fixture(fixture, "20261211", prices)
        buy_r = asvc.action(aacct, ac_id, {"action": "buy", "code": "sh601899", "qty": 10})
        asvc.action(aacct, ac_id, {"action": "deposit", "amount": 500})
        asvc.action(aacct, ac_id, {"action": "exchange", "amount": 300})
        asvc.action(aacct, ac_id, {"action": "add_watch", "code": "sh601899"})
        rej = asvc.action(aacct, ac_id, {"action": "sell", "code": "sh601899", "qty": 999})
        check("审计场景交易先行成功", buy_r["ok"] and not rej["ok"])
        asvc.audit.close()
        import glob
        afiles = glob.glob(str(adir / "stock" / "*.jsonl"))
        recs = []
        for fp in afiles:
            recs += [json.loads(ln) for ln in Path(fp).read_text(encoding="utf-8").splitlines() if ln]
        kinds = [r for r in recs if r.get("kind") == "stock_op"]
        check("每笔操作各记一条（含被拒）", len(kinds) == 5, str(len(kinds)))
        by = {(r["action"], r["ok"]): r for r in kinds}
        b = by.get(("buy", True))
        check("买入条目带前后股币余额", b and b["cash_before"] == 1_000_000
              and b["cash_after"] == 1_000_000 - int(round(18.20 * 10))
              and b["price"] == 18.20 and b["qty"] == 10, str(b))
        d = by.get(("deposit", True))
        check("转入条目带前后金币与股币", d and d["gold_before"] == 3000
              and d["gold_after"] == 2500 and d["cash_after"] == b["cash_after"] + 500, str(d))
        w = by.get(("exchange", True))
        check("转出条目方向可辨", w and w["gold_before"] == 2500 and w["gold_after"] == 2800, str(w))
        chk = by.get(("add_watch", True))
        check("自选操作也留痕", chk is not None and chk["code"] == "sh601899")
        rj = by.get(("sell", False))
        check("被拒操作记 ok=false+原因", rj and "T+1" in rj["note"] or (rj and "持仓" in rj["note"]), str(rj))
        check("条目含角色与交易日", all(x.get("charId") and "tradeDate" in x for x in kinds))
        check("审计日志按天分文件", afiles and "stock" in afiles[0], str(afiles))
        adb.close()
    finally:
        if old_dir is None:
            os.environ.pop("JOOTM2_STOCK_DATA_DIR", None)
        else:
            os.environ["JOOTM2_STOCK_DATA_DIR"] = old_dir
        if old_fix is None:
            os.environ.pop("JOOTM2_STOCK_FIXTURE", None)
        else:
            os.environ["JOOTM2_STOCK_FIXTURE"] = old_fix
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n结果: {P} PASS / {F} FAIL")
    sys.exit(1 if F else 0)


if __name__ == "__main__":
    main()
