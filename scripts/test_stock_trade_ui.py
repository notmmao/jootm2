#!/usr/bin/env python3
"""股票模拟盘浏览器级 E2E（Playwright，Python 3.9）。

真起 8091+ 本地服务（env 注入固定行情 fixture，不联网），真浏览器打开
afk.html 股票标签页：百万本金 / 自选 5 只 / 搜索加自选任意 A 股 / 买入 /
T+1 拒绝 / 双向划转（转出、转入）/ 整页截图到 data/shots/stock-trade/，
并断言游戏主界面无股票入口。

    D:/Python39/python.exe scripts/test_stock_trade_ui.py --shots data/shots/stock-trade
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
PY310 = r"D:/Python310/python.exe"
SHOTS = ROOT / "data" / "shots" / "stock-trade"
if "--shots" in sys.argv:
    i = sys.argv.index("--shots")
    if i + 1 < len(sys.argv) and not sys.argv[i + 1].startswith("--"):
        SHOTS = Path(sys.argv[i + 1])
P = F = 0
SHOT_N = 0


def check(name, cond, detail=""):
    global P, F
    ok = bool(cond)
    P, F = P + ok, F + (not ok)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))


def shot(page, tag):
    global SHOT_N
    SHOT_N += 1
    SHOTS.mkdir(parents=True, exist_ok=True)
    p = SHOTS / f"{SHOT_N:02d}_{tag}.png"
    page.screenshot(path=str(p), full_page=True)
    print(f"  [shot] {p}")


def pick_port():
    for port in range(8091, 8100):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    raise RuntimeError("8091~8099 全占用")


def wait_ready(base, proc, limit=40):
    end = time.time() + limit
    while time.time() < end:
        if proc.poll() is not None:
            raise RuntimeError("服务端提前退出")
        try:
            urllib.request.urlopen(base + "/api/status", timeout=2).read()
            return
        except Exception:
            time.sleep(0.2)
    raise RuntimeError("启动超时")


def main():
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "scripts"))
    from smoke_ws import WS, build_steps
    from pyserver import auth_token

    tmp = ROOT / "data" / "tmp" / "_t_stockui"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    fixture = tmp / "quotes.json"
    fixture.write_text(json.dumps({
        "tradeDate": "20261212",
        "prices": {"sh600519": 1542.00, "sz300750": 206.34, "sz002594": 268.10,
                   "sh600036": 41.20, "sh601318": 55.30, "sh601899": 18.20},
        "names": {"sh600519": "贵州茅台", "sz300750": "宁德时代", "sz002594": "比亚迪",
                  "sh600036": "招商银行", "sh601318": "中国平安", "sh601899": "紫金矿业"}}),
        encoding="utf-8")
    env = os.environ.copy()
    env["JOOTM2_STOCK_FIXTURE"] = str(fixture)
    env["JOOTM2_STOCK_DATA_DIR"] = str(tmp / "market")
    port = pick_port()
    base = "http://127.0.0.1:%d" % port
    proc = subprocess.Popen(
        [PY310, "-m", "pyserver", "--host", "127.0.0.1", "--port", str(port),
         "--db", str(tmp / "test.db"), "--no-resource-index"],
        cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    ws_list = []
    try:
        wait_ready(base, proc)
        steps = build_steps(str(int(time.time()))[-6:])
        char = "叶奈法"
        steps["createCharacter"]["name"] = char
        steps["enterGame"]["name"] = char
        steps["noticeOk"]["name"] = char
        ws = WS("127.0.0.1", port, "/ws", timeout=1.0)
        ws_list.append(ws)
        for n in ("register", "login", "listCharacters", "createCharacter"):
            ws.send(steps[n]); ws.drain(16)
        acc = __import__("sqlite3").connect(str(tmp / "test.db")).execute(
            "SELECT id FROM accounts WHERE username=?", (steps["register"]["username"],)).fetchone()
        token = auth_token.issue(acc[0], steps["register"]["username"])

        errors = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.on("pageerror", lambda e: errors.append(str(e)))
            dialogs = []
            page.on("dialog", lambda d: (dialogs.append(d.message), d.accept()))
            page.goto(base + "/afk.html", wait_until="domcontentloaded", timeout=30000)
            page.fill("#token", token)
            page.click("#authBtn")
            page.wait_for_selector("#dashboard:not(.hidden)", timeout=15000)

            print("\n[1] 股票标签页")
            check("默认仍在离线修炼页", page.is_visible("#playerView")
                  and page.is_hidden("#stockView"))
            page.click("#tabStock")
            page.wait_for_selector("#stockView:not(.hidden)", timeout=10000)
            page.wait_for_function(
                "() => document.querySelector('#stockQuotes').textContent.includes('1542.00')",
                timeout=10000)
            check("来源与模拟盘标注", "腾讯免费接口" in page.inner_text("#stockSrcNote")
                  and "模拟盘" in page.inner_text("#stockSrcNote"))
            check("预置自选 5 只", page.locator("#stockQuotes tr").count() == 5,
                  page.inner_text("#stockQuotes")[:120])
            check("百万本金", "1,000,000" in page.inner_text("#stockSummary"),
                  page.inner_text("#stockSummary"))
            check("周末沿用最后交易日价、窗口开放",
                  "已开放" in page.inner_text("#stockSummary")
                  and "20261212" in page.inner_text("#stockSrcNote")
                  and "沿用最后交易日" in page.inner_text("#stockMsg"),
                  page.inner_text("#stockMsg"))
            shot(page, "01_stock_tab")

            print("\n[2] 买入茅台 / T+1")
            page.select_option("#stockCode", "sh600519")
            page.fill("#stockQty", "1")
            page.once("dialog", lambda d: d.accept())
            page.click("#stockBuy")
            page.wait_for_function(
                "() => document.querySelector('#stockMsg').textContent.includes('买入')",
                timeout=15000)
            check("买入成交价=收盘价", "1542" in page.inner_text("#stockMsg"),
                  page.inner_text("#stockMsg"))
            check("股币扣减 998,458", "998,458" in page.inner_text("#stockSummary"),
                  page.inner_text("#stockSummary"))
            check("持仓与流水可见", "贵州茅台" in page.inner_text("#stockPositions")
                  and "买入" in page.inner_text("#stockTrades"))
            shot(page, "02_after_buy")

            print("\n[3] 搜索自选外 A 股 → 加自选 → 买入")
            page.fill("#stockSearch", "601899")
            page.click("#stockSearchBtn")
            page.wait_for_selector("[data-addwatch='sh601899']", timeout=10000)
            check("搜索结果显示紫金矿业", "紫金矿业" in page.inner_text("#stockSearchResults"),
                  page.inner_text("#stockSearchResults"))
            page.once("dialog", lambda d: d.accept())
            page.click("[data-addwatch='sh601899']")
            page.wait_for_function(
                "() => document.querySelector('#stockMsg').textContent.includes('自选')",
                timeout=15000)
            check("加自选成功", "已加入自选" in page.inner_text("#stockMsg"),
                  page.inner_text("#stockMsg"))
            check("自选表出现 6 行", page.locator("#stockQuotes tr").count() == 6,
                  page.inner_text("#stockQuotes")[:200])
            page.select_option("#stockCode", "sh601899")
            page.fill("#stockQty", "100")
            page.once("dialog", lambda d: d.accept())
            page.click("#stockBuy")
            page.wait_for_function(
                "() => document.querySelector('#stockMsg').textContent.includes('紫金矿业')",
                timeout=15000)
            check("自选外股票买入成交", "18.2" in page.inner_text("#stockMsg"),
                  page.inner_text("#stockMsg"))
            shot(page, "03_any_stock_buy")
            page.once("dialog", lambda d: d.accept())
            page.click("#stockSell")
            page.wait_for_function(
                "() => document.querySelector('#stockMsg').textContent.includes('T+1')",
                timeout=15000)
            check("当日卖出被 T+1 拒绝", "T+1" in page.inner_text("#stockMsg"))
            shot(page, "04_t1_reject")

            print("\n[4] 双向划转：转出 / 转入")
            page.fill("#stockAmt", "100")
            page.once("dialog", lambda d: d.accept())
            page.click("#stockExchange")
            page.wait_for_function(
                "() => document.querySelector('#stockMsg').textContent.includes('兑为')",
                timeout=15000)
            check("转出提示 1:1", "100 股币兑为 100 游戏币" in page.inner_text("#stockMsg"),
                  page.inner_text("#stockMsg"))
            check("今日转出 100 / 100,000", "100 / 100,000" in page.inner_text("#stockSummary"),
                  page.inner_text("#stockSummary"))
            page.fill("#stockDepositAmt", "50")
            page.once("dialog", lambda d: d.accept())
            page.click("#stockDeposit")
            page.wait_for_function(
                "() => document.querySelector('#stockMsg').textContent.includes('游戏币兑为')",
                timeout=15000)
            check("转入提示 1:1", "50 游戏币兑为 50 股币" in page.inner_text("#stockMsg"),
                  page.inner_text("#stockMsg"))
            check("划转流水含转入/转出", "转入" in page.inner_text("#stockExchanges")
                  and "转出" in page.inner_text("#stockExchanges"),
                  page.inner_text("#stockExchanges"))
            shot(page, "05_transfers")

            print("\n[5] 移除自选 / 切回与边界")
            page.click("[data-unwatch='sh601899']")
            page.wait_for_function(
                "() => document.querySelector('#stockMsg').textContent.includes('移除')",
                timeout=15000)
            check("移除自选成功且持仓保留", "已从自选移除" in page.inner_text("#stockMsg")
                  and "紫金矿业" in page.inner_text("#stockPositions"),
                  page.inner_text("#stockPositions"))
            page.click("#tabAfk")
            page.wait_for_selector("#playerView:not(.hidden)", timeout=10000)
            check("切回离线修炼页", page.is_visible("#playerView")
                  and page.is_hidden("#stockView"))
            index_txt = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
            check("游戏主界面无股票入口", "stockView" not in index_txt
                  and "股票 · 模拟盘" not in index_txt)
            check("全程无 JS 异常", not errors, "; ".join(errors)[:200])
            browser.close()
    finally:
        for w in ws_list:
            try: w.close()
            except Exception: pass
        proc.terminate()
        try: proc.wait(timeout=8)
        except subprocess.TimeoutExpired: proc.kill()
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n结果: {P} PASS / {F} FAIL；截图 {SHOTS}")
    sys.exit(1 if F else 0)


if __name__ == "__main__":
    main()
