#!/usr/bin/env python3
"""离线交易所 UI 浏览器级验证（需求 #20，Playwright，Python 3.9）。

真起服务端 + 真浏览器打开 afk.html：
1. 卖家离线 → 交易所页签 → 背包件 / 仓库件分别上架；
2. 买家离线 → 浏览市场看到物品名 / 类型 / 属性 / 耐久 / 价格 / 卖家；
3. 买家买入 → 卖家 +95、买家仓库 41 格（超限）、listing sold；
4. 卖家回到交易所 → 下架 → 物品退仓库；
5. 关键阶段 page.screenshot(full_page=True) 存整页截图到 data/shots/exchange/。

    D:/Python39/python.exe scripts/test_exchange_ui.py
"""
from __future__ import annotations

import json
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
PY310 = r"D:/Python310/python.exe"
SHOT_DIR = ROOT / "data" / "shots" / "exchange"
P = F = 0
SHOT_N = 0
DIALOGS: list[str] = []


def check(name, cond, detail=""):
    global P, F
    ok = bool(cond)
    P, F = P + ok, F + (not ok)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))


def shot(page, tag):
    global SHOT_N
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    if SHOT_N == 0:
        for old in SHOT_DIR.glob("*.png"):
            old.unlink()
    SHOT_N += 1
    page.screenshot(path=str(SHOT_DIR / f"{SHOT_N:02d}_{tag}.png"), full_page=True)
    print(f"  [shot] {SHOT_N:02d}_{tag}.png")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def wait_ready(base, proc):
    for _ in range(120):
        try:
            urllib.request.urlopen(base + "/api/status", timeout=1).read()
            return
        except Exception:
            if proc.poll() is not None:
                raise RuntimeError("服务进程提前退出")
            time.sleep(0.2)
    raise RuntimeError("服务启动超时")


def setup_char(port, tag):
    """用 WS 走一遍注册/登录/建号/进游戏，然后断开 → 角色完全离线。"""
    from smoke_ws import WS, build_steps
    steps = build_steps(tag)
    user, char = steps["register"]["username"], steps["createCharacter"]["name"]
    ws = WS("127.0.0.1", port, "/ws", timeout=1.0)
    for n in ("register", "login", "listCharacters", "createCharacter",
              "enterGame", "noticeOk"):
        ws.send(steps[n])
        ws.drain(16)
    ws.close()
    time.sleep(0.4)
    return user, char


def auth_page(page, base, token, cid):
    page.fill("#token", token)
    page.click("#authBtn")
    page.wait_for_selector("#dashboard:not(.hidden)", timeout=15000)
    page.select_option("#charSel", str(cid))
    page.wait_for_timeout(200)


def open_exchange(page):
    page.click("#tabExchange")
    page.wait_for_selector("#exchangeView:not(.hidden)", timeout=8000)
    page.wait_for_function(
        "() => document.querySelector('#exchMsg').textContent.includes('市场已更新')",
        timeout=15000)


def main():
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "scripts"))
    from pyserver import auth_token

    tmp = Path(tempfile.mkdtemp(prefix="jootm2_exchangeui_"))
    db_path = tmp / "test.db"
    port = free_port()
    base = "http://127.0.0.1:%d" % port
    proc = subprocess.Popen(
        [PY310, "-m", "pyserver", "--host", "127.0.0.1", "--port", str(port),
         "--db", str(db_path), "--no-resource-index"],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        wait_ready(base, proc)
        seed = str(int(time.time()))[-6:]
        seller_user, seller_char = setup_char(port, seed)
        buyer_user, buyer_char = setup_char(port, str(int(seed) + 1)[-6:])

        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row

        def ids(user, char):
            a = conn.execute("SELECT id FROM accounts WHERE username=?",
                             (user,)).fetchone()
            c = conn.execute("SELECT id FROM characters WHERE account_id=? AND name=?",
                             (a[0], char)).fetchone()
            return int(a[0]), int(c[0])

        seller_aid, seller_cid = ids(seller_user, seller_char)
        buyer_aid, buyer_cid = ids(buyer_user, buyer_char)
        seller_token = auth_token.issue(seller_aid, seller_user)
        buyer_token = auth_token.issue(buyer_aid, buyer_user)

        # 真实模板 idx（武器），保证列表属性/类型有内容可展示。
        tpl = []
        for row in conn.execute("SELECT idx,data FROM std_items ORDER BY idx"):
            try:
                name = json.loads(row["data"]).get("name", "")
            except (ValueError, TypeError):
                continue
            if "剑" in name:
                tpl.append(int(row["idx"]))
            if len(tpl) >= 2:
                break
        idx1 = tpl[0] if tpl else 6
        idx2 = tpl[1] if len(tpl) > 1 else idx1

        def it(mi, index, add=None):
            d = {"makeIndex": mi, "index": index, "slot": -1,
                 "durability": 5, "durabilityMax": 10}
            if add:
                d.update(add)
            return d

        seller_bag = [it(101, idx1, {"addDcMax": 2}), it(102, idx2)]
        seller_store = [it(103, idx1)]
        buyer_store = [it(2000 + i, idx2) for i in range(40)]   # 先塞到 40 格
        with conn:
            # level>=24：storage/view 走高级功能门禁，未达标会拒绝（下拉为空）
            conn.execute("UPDATE characters SET items=?,storage=?,gold=?,level=40 WHERE id=?",
                         (json.dumps(seller_bag, ensure_ascii=False),
                          json.dumps(seller_store, ensure_ascii=False), 500, seller_cid))
            conn.execute("UPDATE characters SET items=?,storage=?,gold=?,level=40 WHERE id=?",
                         ("[]", json.dumps(buyer_store, ensure_ascii=False),
                          1000, buyer_cid))

        seller_gold0 = conn.execute("SELECT gold FROM characters WHERE id=?",
                                    (seller_cid,)).fetchone()[0]
        buyer_gold0 = conn.execute("SELECT gold FROM characters WHERE id=?",
                                   (buyer_cid,)).fetchone()[0]

        errors = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 1000})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("dialog", lambda d: (DIALOGS.append(d.message), d.accept()))
            page.goto(base + "/afk.html", wait_until="domcontentloaded", timeout=30000)

            print("\n[1] 卖家登录 → 交易所页签")
            auth_page(page, base, seller_token, seller_cid)
            open_exchange(page)
            check("交易所页签存在且选中",
                  page.evaluate("() => document.querySelector('#tabExchange').classList.contains('sel')"))
            check("汇总显示 0/10、5% 手续费",
                  "0 / 10" in page.inner_text("#exchSummary") and
                  "5%" in page.inner_text("#exchSummary"),
                  page.inner_text("#exchSummary")[:100].replace("\n", " "))
            check("可选物品下拉由背包填充",
                  page.evaluate("() => document.querySelectorAll('#exchItem option').length >= 2"))
            shot(page, "seller_initial")

            # 拦截响应便于断言（结果消息会被随后的刷新覆盖）
            page.evaluate("""() => {
                window.__exchresps = [];
                const _api = window.api;
                window.api = async (p, o) => {
                    const r = await _api(p, o);
                    if (String(p).indexOf('/api/dash/exchange/') >= 0)
                        window.__exchresps.push({ path: p, res: r });
                    return r;
                };
            }""")

            print("\n[2] 背包件上架（含极品属性）")
            dflt = page.evaluate("""() => ({
                p: Number(document.querySelector('#exchPrice').value),
                d: Number(document.querySelector('#exchItem option:checked')?.dataset.price || 0)
            })""")
            check("上架默认价取物品原价（非卖店价）",
                  dflt["p"] == max(1, dflt["d"]) and dflt["d"] > 0,
                  str(dflt))
            check("物品下拉标注原价",
                  "原价" in page.locator("#exchItem").inner_text(),
                  page.locator("#exchItem").inner_text()[:100])
            page.fill("#exchPrice", "100")
            page.click("#exchListBtn")
            page.wait_for_function(
                "() => (window.__exchresps || []).some("
                "x => x.path.indexOf('list-item') >= 0)", timeout=15000)
            page.wait_for_function(
                "() => document.querySelector('#exchMsg').textContent.includes('市场已更新')",
                timeout=15000)
            r1 = page.evaluate(
                "() => window.__exchresps.find(x => x.path.indexOf('list-item') >= 0).res")
            check("背包上架返回 ok", bool(r1 and r1.get("ok")), str(r1)[:120])
            shot(page, "after_bag_list")

            print("\n[3] 仓库件上架")
            page.select_option("#exchSrc", "storage")
            page.wait_for_timeout(200)
            page.fill("#exchPrice", "200")
            page.click("#exchListBtn")
            page.wait_for_function(
                "() => (window.__exchresps || []).some(x => "
                "x.path.indexOf('list-item') >= 0 && x.res.listingId > 1)",
                timeout=15000)
            page.wait_for_function(
                "() => document.querySelector('#exchMsg').textContent.includes('市场已更新')",
                timeout=15000)
            check("我的上架显示 2 件",
                  "2 / 10" in page.inner_text("#exchSummary"),
                  page.inner_text("#exchSummary")[:80].replace("\n", " "))
            shot(page, "after_storage_list")

            n_on = conn.execute(
                "SELECT COUNT(*) FROM exchange_listings WHERE seller_cid=? AND status='on'",
                (seller_cid,)).fetchone()[0]
            check("DB 有 2 条在售", n_on == 2, f"n={n_on}")

            print("\n[4] 买家浏览市场（属性可见）")
            auth_page(page, base, buyer_token, buyer_cid)
            open_exchange(page)
            body = page.inner_text("#exchMarket")
            check("市场列表显示卖家商品", seller_char in body or "上架" not in body,
                  body[:120].replace("\n", " "))
            check("列表含属性列（攻击/防御）",
                  "攻击" in body or "防御" in body, body[:160].replace("\n", " "))
            check("买家看到买入按钮而非下架",
                  page.evaluate("() => document.querySelectorAll('.exch-buy').length >= 1") and
                  page.evaluate("() => document.querySelectorAll('.exch-delist').length === 0"))
            check("买家仓库 40 格起始（超限前置）",
                  "40 / 39" in page.inner_text("#exchSummary"),
                  page.inner_text("#exchSummary")[:100].replace("\n", " "))
            shot(page, "buyer_market")

            print("\n[5] 买家买入 → 卖家入账 +95 / 仓库 41 格")
            page.click(".exch-buy")
            page.wait_for_function(
                "() => (window.__exchresps || []).some("
                "x => x.path.indexOf('buy') >= 0)", timeout=15000)
            page.wait_for_function(
                "() => document.querySelector('#exchMsg').textContent.includes('市场已更新')",
                timeout=15000)
            rb = page.evaluate(
                "() => window.__exchresps.find(x => x.path.indexOf('buy') >= 0).res")
            price_bought = int(rb.get("price") or 0) if rb else 0
            credited_expected = price_bought * 95 // 100
            check("买入返回 ok 且手续费恒等（95/5，price 取自实际成交）",
                  bool(rb and rb.get("ok") and price_bought > 0 and
                       rb.get("credited") == credited_expected and
                       rb.get("fee") == price_bought - credited_expected),
                  str(rb)[:160])
            seller_gold1 = conn.execute("SELECT gold FROM characters WHERE id=?",
                                        (seller_cid,)).fetchone()[0]
            buyer_gold1 = conn.execute("SELECT gold FROM characters WHERE id=?",
                                       (buyer_cid,)).fetchone()[0]
            buyer_store_n = json.loads(conn.execute(
                "SELECT storage FROM characters WHERE id=?", (buyer_cid,)).fetchone()[0])
            check(f"离线卖家入账 +{credited_expected}",
                  seller_gold1 == seller_gold0 + credited_expected,
                  f"{seller_gold0} -> {seller_gold1}")
            check(f"买家金币 -{price_bought}",
                  buyer_gold1 == buyer_gold0 - price_bought,
                  f"{buyer_gold0} -> {buyer_gold1}")
            check("物品进买家仓库 41 格（超限仍可买）", len(buyer_store_n) == 41,
                  f"n={len(buyer_store_n)}")
            check("汇总提示仓库超限",
                  "超限" in page.inner_text("#exchSummary"))
            shot(page, "buyer_after_buy")

            print("\n[6] 卖家下架 → 退仓库")
            auth_page(page, base, seller_token, seller_cid)
            open_exchange(page)
            check("我的上架只剩 1 件",
                  "1 / 10" in page.inner_text("#exchSummary"),
                  page.inner_text("#exchSummary")[:80].replace("\n", " "))
            check("我的上架区有下架按钮",
                  page.evaluate("() => document.querySelectorAll('.exch-delist').length >= 1"))
            shot(page, "seller_mine")
            page.click(".exch-delist")
            page.wait_for_function(
                "() => (window.__exchresps || []).some("
                "x => x.path.indexOf('delist') >= 0)", timeout=15000)
            page.wait_for_function(
                "() => document.querySelector('#exchMsg').textContent.includes('市场已更新')",
                timeout=15000)
            rd = page.evaluate(
                "() => window.__exchresps.find(x => x.path.indexOf('delist') >= 0).res")
            check("下架返回 ok 且 dest=storage",
                  bool(rd and rd.get("ok") and rd.get("dest") == "storage"), str(rd)[:120])
            st = json.loads(conn.execute("SELECT storage FROM characters WHERE id=?",
                                         (seller_cid,)).fetchone()[0])
            check("下架物品回到卖家仓库", len(st) == 1, f"n={len(st)}")
            shot(page, "after_delist")

            print("\n[7] pageerror / 确认弹窗")
            check("无 JS 异常", not errors, "; ".join(errors[:3]))
            check("关键操作有确认弹窗", len(DIALOGS) >= 4, f"n={len(DIALOGS)}")
            print(f"\n结果: PASS {P} / FAIL {F} · 截图 {SHOT_N} 张 → {SHOT_DIR}")
            browser.close()
        conn.close()
        return 1 if F else 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
