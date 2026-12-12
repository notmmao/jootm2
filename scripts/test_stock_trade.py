#!/usr/bin/env python3
"""股票模拟盘单测（纯 stdlib，D:/Python310/python.exe）。

覆盖：行情字段解析 / trade_date 去重（周末快照不重复结算）/ 当日取数失败兜底 /
收盘价买卖（手续费 0）/ T+1 / 货币与持仓不足拒绝 / 股币→游戏币 1:1 单向与日限 /
持仓-股币-流水三者自洽。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver.db import Database                      # noqa: E402
from pyserver.stock import Market, StockService        # noqa: E402

P = F = 0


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
    def __init__(self):
        self.players_called = 0

    def players(self):
        self.players_called += 1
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


def main():
    tmp = Path(tempfile.mkdtemp(prefix="jootm2_stock_", dir=str(ROOT / "data" / "tmp")))
    old_dir = os.environ.get("JOOTM2_STOCK_DATA_DIR")
    old_fix = os.environ.get("JOOTM2_STOCK_FIXTURE")
    os.environ["JOOTM2_STOCK_DATA_DIR"] = str(tmp / "market")
    fixture = tmp / "quotes.json"
    os.environ["JOOTM2_STOCK_FIXTURE"] = str(fixture)
    try:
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
        write_fixture(fixture, "20261212", prices)

        print("\n[1] 初始状态与行情")
        s = svc.state(account, cid)
        check("初始股币 10000", s["cash"] == 10000, str(s["cash"]))
        check("交易日来自行情返回", s["market"]["tradeDate"] == "20261212")
        check("交易窗口开放", s["market"]["active"] is True)
        check("合规来源标注", "腾讯免费接口" in s["market"]["sourceNote"])
        check("固定 5 只标的", len(s["symbols"]) == 5)

        print("\n[2] 买入 / 无手续费 / T+1")
        r = svc.action(account, cid, {"action": "buy", "code": "sh600519", "qty": 1})
        check("买入成功", r["ok"], str(r))
        check("成交价=收盘价、无手续费", svc.state(account, cid)["cash"] == 10000 - 1542)
        r2 = svc.action(account, cid, {"action": "sell", "code": "sh600519", "qty": 1})
        check("T+1 当日卖出被拒", not r2["ok"] and "T+1" in r2["error"], str(r2))
        r3 = svc.action(account, cid, {"action": "buy", "code": "sh600519", "qty": 9999})
        check("股币不足被拒", not r3["ok"] and "股币不足" in r3["error"], str(r3))
        r4 = svc.action(account, cid, {"action": "sell", "code": "sz300750", "qty": 1})
        check("持仓不足被拒", not r4["ok"] and "持仓不足" in r4["error"], str(r4))

        print("\n[3] 换交易日卖出（盈亏入账）")
        prices2 = dict(prices, **{"sh600519": 1600.00})
        write_fixture(fixture, "20261215", prices2)
        svc.market.cache = {}
        s2 = svc.state(account, cid)
        check("新交易日窗口开放", s2["market"]["active"] is True)
        r5 = svc.action(account, cid, {"action": "sell", "code": "sh600519", "qty": 1})
        check("次日卖出成功", r5["ok"], str(r5))
        after = svc.state(account, cid)
        check("盈亏 = 1600-1542 = 58", after["trades"][0]["pnl"] == 58,
              str(after["trades"][0]))
        check("股币 = 8458+1600", after["cash"] == 10058, str(after["cash"]))
        check("持仓清空", after["positions"] == [], str(after["positions"]))

        print("\n[4] 兑换 1:1 单向 / 日限")
        e = svc.action(account, cid, {"action": "exchange", "amount": 100})
        check("兑换成功", e["ok"], str(e))
        st = svc.state(account, cid)
        check("股币 -100", st["cash"] == 9958, str(st["cash"]))
        check("游戏币 +100", st["gameGold"] == 600, str(st["gameGold"]))
        check("今日已兑 100", st["exchangeToday"] == 100)
        e2 = svc.action(account, cid, {"action": "exchange", "amount": 950})
        check("超日限被拒", not e2["ok"] and "上限" in e2["error"], str(e2))
        e3 = svc.action(account, cid, {"action": "exchange", "amount": 900})
        check("补足到 1000 成功", e3["ok"], str(e3))

        print("\n[5] trade_date 去重（周末快照不重复结算）")
        write_fixture(fixture, "20261212", prices)
        m2 = Market(data_dir=Path(tmp / "market2"), opener=None)
        st2 = m2.refresh(datetime(2026, 12, 13, 17, 0))
        st3 = m2.refresh(datetime(2026, 12, 14, 17, 0))  # 同 trade_date，缓存命中
        check("同 trade_date 换日不再开放结算",
              st2["active"] is True and st3["active"] is False
              and st2["tradeDate"] == st3["tradeDate"], str(st3))
        m3 = Market(data_dir=Path(tmp / "market3"), opener=None)
        m3.cache = {"trade_date": "20261212", "last_trade_date": "20261212",
                    "prices": prices, "fetched_on": "2026-12-11", "is_new": True}
        write_fixture(fixture, "20261212", prices)
        st4 = m3.refresh(datetime(2026, 12, 14, 17, 0))
        check("周末同快照不再产生新交易日", st4["active"] is False, str(st4))

        print("\n[6] 腾讯字段解析 / 接口失败兜底")
        os.environ.pop("JOOTM2_STOCK_FIXTURE", None)
        def row(code, name, price, ts):
            fields = ["1", name, code[2:], price, "0"] + [""] * 25 + [ts]
            return f'v_{code}="' + "~".join(fields) + '~";'

        raw = ";".join(
            [row("sh600519", "贵州茅台", "1542.00", "20261211161459")] +
            [row(c, "N", "1.00", "20261211150000")
             for c in ("sz300750", "sz002594", "sh600036", "sh601318")])
        m4 = Market(data_dir=Path(tmp / "market4"),
                    opener=lambda req, timeout: FakeResp(raw.encode("gb18030")))
        good = m4.refresh(datetime(2026, 12, 12, 17, 0))
        check("字段3=收盘价、字段30=交易日", good["prices"]["sh600519"] == 1542.0
              and good["tradeDate"] == "20261211", str(good))
        m5 = Market(data_dir=Path(tmp / "market5"),
                    opener=lambda req, timeout: (_ for _ in ()).throw(OSError("offline")))
        bad = m5.refresh(datetime(2026, 12, 12, 17, 0))
        check("接口失败不冒充当日价", bad["ok"] is False and bad["active"] is False
              and "不可用" in bad["error"], str(bad))
        check("盘中不取数", Market(data_dir=Path(tmp / "market6"),
                                   opener=lambda *a: 1 / 0).refresh(
                                       datetime(2026, 12, 12, 14, 0))["active"] is False)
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
