#!/usr/bin/env python3
"""股票模拟盘单测（纯 stdlib，D:/Python310/python.exe）。

覆盖：腾讯字段解析 / 交易日 16:00 窗口 / 周末与节假日沿用最后交易日价 /
盘中实时价不入库 / 接口失败兜底 / 收盘价买卖（手续费 0）/ T+1 按自然日 /
货币与持仓不足拒绝 / 股币→游戏币 1:1 单向与日限 / 持仓-股币-流水自洽。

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
from pyserver.stock import Market, StockService         # noqa: E402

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


def fake_account():
    class A:
        id = 1
        username = "tester"
    return A()


class StubWorld:
    def players(self):
        return []


def write_fixture(path: Path, trade_date: str, prices: dict) -> None:
    path.write_text(json.dumps({"tradeDate": trade_date, "prices": prices}),
                    encoding="utf-8")


class FakeResp:
    def __init__(self, data: bytes):
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.data


def row(code, name, price, ts):
    fields = ["1", name, code[2:], price, "0"] + [""] * 25 + [ts]
    return f'v_{code}="' + "~".join(fields) + '~";'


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
        acc = db.register("tester", "pw")
        cid = db.insert_character({
            "account_id": acc.id, "name": "叶奈法", "sex": 0, "hair": 1, "job": 0,
            "level": 32, "exp": 0, "map_name": "3", "x": 1, "y": 1, "dir": 0,
            "hp": 100, "mp": 100, "gold": 500, "home_map": "3", "home_x": 1,
            "home_y": 1, "items": [], "storage": [], "skills": "[]",
            "quick_slots": [], "created_at": int(time.time() * 1000)})
        stub = type("Svc", (), {})()
        stub.db, stub.world = db, StubWorld()
        svc = StockService(stub)
        account = fake_account()
        account.id = acc.id
        prices = {"sh600519": 1542.00, "sz300750": 206.34, "sz002594": 268.10,
                  "sh600036": 41.20, "sh601318": 55.30}
        write_fixture(fixture, "20261211", prices)

        print("\n[1] 交易日收盘后窗口")
        s = svc.state(account, cid)
        check("初始股币 10000", s["cash"] == 10000)
        check("交易日来自行情返回", s["market"]["tradeDate"] == "20261211")
        check("窗口开放", s["market"]["active"] is True)
        check("合规来源标注", "腾讯免费接口" in s["market"]["sourceNote"])
        check("固定 5 只标的", len(s["symbols"]) == 5)

        print("\n[2] 买入 / 无手续费 / T+1 按自然日")
        r = svc.action(account, cid, {"action": "buy", "code": "sh600519", "qty": 1})
        check("买入成功", r["ok"], str(r))
        check("成交价=收盘价、无手续费", svc.state(account, cid)["cash"] == 10000 - 1542)
        tick(2026, 12, 11, 18, 0)                     # 同自然日再卖
        r2 = svc.action(account, cid, {"action": "sell", "code": "sh600519", "qty": 1})
        check("同自然日卖出被 T+1 拒", not r2["ok"] and "T+1" in r2["error"], str(r2))
        r3 = svc.action(account, cid, {"action": "buy", "code": "sh600519", "qty": 9999})
        check("股币不足被拒", not r3["ok"] and "股币不足" in r3["error"], str(r3))
        r4 = svc.action(account, cid, {"action": "sell", "code": "sz300750", "qty": 1})
        check("持仓不足被拒", not r4["ok"] and "持仓不足" in r4["error"], str(r4))

        print("\n[3] 周末沿用最后交易日价 + 次日可卖")
        tick(2026, 12, 12, 10, 0)                     # 周六上午，无新 trade_date
        s2 = svc.state(account, cid)
        check("周末全天窗口开放", s2["market"]["active"] is True, s2["market"]["reason"])
        check("周末沿用最后交易日价", s2["market"]["tradeDate"] == "20261211")
        r5 = svc.action(account, cid, {"action": "sell", "code": "sh600519", "qty": 1})
        check("自然日次日卖出成功", r5["ok"], str(r5))
        after = svc.state(account, cid)
        check("盈亏 = 1542-1542 = 0", after["trades"][0]["pnl"] == 0,
              str(after["trades"][0]))
        check("持仓清空", after["positions"] == [], str(after["positions"]))

        print("\n[4] 周末两日买入分批（T+1 按自然日）")
        svc.action(account, cid, {"action": "buy", "code": "sz300750", "qty": 1})
        tick(2026, 12, 13, 11, 0)                     # 周日
        check("周日窗口仍开放", svc.state(account, cid)["market"]["active"] is True)
        sun_sell = svc.action(account, cid, {"action": "sell", "code": "sz300750", "qty": 1})
        check("周日卖周六买入成功", sun_sell["ok"], str(sun_sell))
        svc.action(account, cid, {"action": "buy", "code": "sh600036", "qty": 1})
        same = svc.action(account, cid, {"action": "sell", "code": "sh600036", "qty": 1})
        check("周日买入当日不可卖", not same["ok"] and "T+1" in same["error"], str(same))

        print("\n[5] 工作日节假日沿用最后交易日价")
        write_fixture(fixture, "20261211", prices)
        tick(2026, 12, 14, 10, 0)                     # 周一（fixture 仍是上周五快照）
        h = svc.state(account, cid)["market"]
        check("节假日/无新收盘价仍开放", h["active"] is True, h["reason"])
        check("价格仍是最后交易日", h["tradeDate"] == "20261211")

        print("\n[6] 交易日盘中不取数、不开放")
        os.environ.pop("JOOTM2_STOCK_FIXTURE", None)
        intraday_raw = ";".join(
            [row("sh600519", "贵州茅台", "1542.00", "20261215103000")] +
            [row(c, "N", "1.00", "20261215103000")
             for c in ("sz300750", "sz002594", "sh600036", "sh601318")])
        calls = {"n": 0}
        def counting_opener(req, timeout):
            calls["n"] += 1
            return FakeResp(intraday_raw.encode("gb18030"))
        m_intra = Market(data_dir=Path(tmp / "market_intra"), opener=counting_opener)
        tick(2026, 12, 15, 10, 0)                     # 周二盘中
        st_intra = m_intra.refresh()
        check("盘中窗口不开放", st_intra["active"] is False, st_intra["reason"])
        check("盘中实时价不入库", not st_intra["prices"])
        m_intra.refresh()
        check("同日盘中只探测一次", calls["n"] == 1, str(calls))
        tick(2026, 12, 15, 17, 0)                     # 收盘后
        st_close = m_intra.refresh()
        check("收盘后按当日价开放", st_close["active"] is True
              and st_close["tradeDate"] == "20261215", str(st_close))

        print("\n[7] 腾讯字段解析 / 接口失败兜底")
        raw = ";".join(
            [row("sh600519", "贵州茅台", "1542.00", "20261211161459")] +
            [row(c, "N", "1.00", "20261211150000")
             for c in ("sz300750", "sz002594", "sh600036", "sh601318")])
        good = Market(data_dir=Path(tmp / "market4"),
                      opener=lambda req, timeout: FakeResp(raw.encode("gb18030"))).refresh(
                          datetime(2026, 12, 12, 17, 0))
        check("字段3=收盘价、字段30=交易日", good["prices"]["sh600519"] == 1542.0
              and good["tradeDate"] == "20261211", str(good))
        bad = Market(data_dir=Path(tmp / "market5"),
                     opener=lambda req, timeout: (_ for _ in ()).throw(OSError("offline"))).refresh(
                         datetime(2026, 12, 12, 17, 0))
        check("接口失败不冒充当日价", bad["ok"] is False and bad["active"] is False
              and "不可用" in bad["error"], str(bad))

        print("\n[8] 兑换 1:1 单向 / 日限")
        os.environ["JOOTM2_STOCK_FIXTURE"] = str(fixture)
        write_fixture(fixture, "20261211", prices)
        tick(2026, 12, 11, 17, 0)
        e = svc.action(account, cid, {"action": "exchange", "amount": 100})
        check("兑换成功", e["ok"], str(e))
        st = svc.state(account, cid)
        check("游戏币 +100", st["gameGold"] == 600, str(st["gameGold"]))
        check("今日已兑 100", st["exchangeToday"] == 100)
        e2 = svc.action(account, cid, {"action": "exchange", "amount": 950})
        check("超日限被拒", not e2["ok"] and "上限" in e2["error"], str(e2))
        e3 = svc.action(account, cid, {"action": "exchange", "amount": 900})
        check("补足到 1000 成功", e3["ok"], str(e3))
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
