#!/usr/bin/env python3
"""离线仓库管理 UI 浏览器级验证（Playwright，Python 3.9，docs/AFK-STORAGE-PLAN.md）。

真起服务端 + 真浏览器打开 afk.html，验证：
1. 达标后高级面板出现仓库管理区，三 tab（仓库/背包/已装备）可切换；
2. 刷新物品 → 列表渲染，勾选为临时内存态；
3. 卖出勾选 → confirm 流程（本脚本不确认，避免改动随机物品，只验证交互无报错）；
4. 全程无 pageerror；--shots 存整页截图。

    D:/Python39/python.exe scripts/test_afk_storage_ui.py --shots
"""
from __future__ import annotations

import json
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
PY310 = r"D:/Python310/python.exe"
ARGV = sys.argv[1:]
SHOTS_ON = "--shots" in ARGV
SHOT_DIR = ROOT / "data" / "shots" / "afk-storage-ui" if SHOTS_ON else None
P = F = 0
SHOT_N = 0


def check(name, cond, detail=""):
    global P, F
    ok = bool(cond)
    P, F = P + ok, F + (not ok)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))


def shot(page, tag):
    global SHOT_N
    if SHOT_DIR is None:
        return
    if SHOT_N == 0:
        SHOT_DIR.mkdir(parents=True, exist_ok=True)
        for old in SHOT_DIR.glob("*.png"):
            old.unlink()
    SHOT_N += 1
    page.screenshot(path=str(SHOT_DIR / f"{SHOT_N:02d}_{tag}.png"), full_page=True)


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def wait_ready(base, proc):
    for _ in range(100):
        try:
            urllib.request.urlopen(base + "/api/status", timeout=1).read()
            return
        except Exception:
            if proc.poll() is not None:
                raise RuntimeError("服务进程提前退出")
            time.sleep(0.2)
    raise RuntimeError("服务启动超时")


def main():
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "scripts"))
    from smoke_ws import WS, build_steps
    from pyserver import auth_token

    tmp = Path(tempfile.mkdtemp(prefix="jootm2_storageui_"))
    db_path = tmp / "test.db"
    port = free_port()
    base = "http://127.0.0.1:%d" % port
    proc = subprocess.Popen(
        [PY310, "-m", "pyserver", "--host", "127.0.0.1", "--port", str(port),
         "--db", str(db_path), "--no-resource-index"],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        wait_ready(base, proc)
        steps = build_steps(str(int(time.time()))[-6:])
        user, char = steps["register"]["username"], steps["createCharacter"]["name"]
        ws = WS("127.0.0.1", port, "/ws", timeout=1.0)
        for n in ("register", "login", "listCharacters", "createCharacter",
                  "enterGame", "noticeOk"):
            ws.send(steps[n]); ws.drain(16)
        import sqlite3
        db_conn = sqlite3.connect(str(db_path))
        acc_row = db_conn.execute("SELECT id FROM accounts WHERE username=?", (user,)).fetchone()
        cid_row = db_conn.execute(
            "SELECT id FROM characters WHERE account_id=? AND name=?",
            (acc_row[0], char)).fetchone()
        cid = cid_row[0]
        token = auth_token.issue(acc_row[0], user)
        ws.close()
        time.sleep(0.4)
        # 角色完全离线后再改库（在线时 refresh 读 world 内存对象，改库无效）
        with db_conn:
            db_conn.execute("UPDATE characters SET level=32 WHERE id=?", (cid,))
            # 挪到比奇仓库保管员 (301,257) 附近，免跨图长途寻路
            db_conn.execute(
                "UPDATE characters SET map_name='0', x=305, y=260 WHERE id=?", (cid,))
        db_conn.commit()

        errors = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/afk.html", wait_until="domcontentloaded", timeout=30000)
            page.fill("#token", token)
            page.click("#authBtn")
            page.wait_for_selector("#dashboard:not(.hidden)", timeout=15000)
            page.click("#refreshBtn")
            page.wait_for_timeout(600)
            print("  [diag] advWrap=", page.evaluate("() => document.querySelector('#advWrap').className"),
                  " advBody=", page.evaluate("() => document.querySelector('#advBody').className"),
                  " gate=", page.inner_text("#advGate")[:80],
                  " charSel=", page.input_value("#charSel"))
            page.wait_for_selector("#advBody:not(.hidden)", timeout=15000)

            print("\n[1] 仓库管理区存在，三 tab")
            check("仓库管理标题存在",
                  "离线仓库管理" in page.inner_text("body"))
            check("三 tab 存在",
                  page.evaluate("() => document.querySelectorAll('#invTabs button').length") == 3)
            shot(page, "panel_initial")

            print("\n[2] 刷新物品 → 列表渲染")
            page.click("#invRefresh")
            page.wait_for_timeout(700)
            check("仓库列表已渲染",
                  page.evaluate("() => !!document.querySelector('#invList table') || !!document.querySelector('#invList .inv-empty')"))
            # 切到背包
            page.click("#invTabs button[data-src=bag]")
            page.wait_for_timeout(200)
            check("背包 tab 选中",
                  page.evaluate("() => document.querySelector('#invTabs button[data-src=bag]').classList.contains('sel')"))
            # 切到装备（只读）
            page.click("#invTabs button[data-src=equipment]")
            page.wait_for_timeout(200)
            check("装备 tab 无勾选框（只读）",
                  page.evaluate("() => document.querySelectorAll('#invList input[type=checkbox]').length") == 0)
            shot(page, "equipment_readonly")

            print("\n[3] 排序与存入仓库（需求 2026-12-13）")
            page.set_viewport_size({"width": 1280, "height": 900})
            page.wait_for_timeout(200)
            dialogs = []
            page.on("dialog", lambda d: (dialogs.append(d.message), d.accept()))
            check("排序下拉存在", page.evaluate("() => !!document.querySelector('#invSort')"))
            page.click("#invTabs button[data-src=bag]")
            page.wait_for_timeout(150)
            check("背包页签显示存入按钮",
                  page.evaluate("() => !document.querySelector('#invPut').classList.contains('hidden')"))
            page.click("#invTabs button[data-src=storage]")
            page.wait_for_timeout(150)
            check("仓库页签隐藏存入按钮",
                  page.evaluate("() => document.querySelector('#invPut').classList.contains('hidden')"))
            page.click("#invTabs button[data-src=bag]")
            page.wait_for_timeout(150)
            # 排序：默认 / 估价高→低 / 名称，断言前端排序函数结果有序
            prices_desc = page.evaluate(
                "() => { document.querySelector('#invSort').value='price_desc';"
                " document.querySelector('#invSort').onchange();"
                " return invSortedRows(INV_DATA.bag).map(r => r.sellPrice); }")
            check("估价高→低有序",
                  all(prices_desc[i] >= prices_desc[i + 1] for i in range(len(prices_desc) - 1)),
                  prices_desc[:5])
            names_asc = page.evaluate(
                "() => { document.querySelector('#invSort').value='name';"
                " document.querySelector('#invSort').onchange();"
                " const ns = invSortedRows(INV_DATA.bag).map(r => r.name);"
                " return ns.every((n, i) => i === 0 ||"
                "   String(ns[i-1]).localeCompare(n, 'zh') <= 0); }")
            check("名称排序生效", names_asc is True, names_asc)
            shot(page, "sorted_bag")

            # 真实存入：勾选背包前 2 件 → 存入仓库 → 仓库计数增加
            before = page.evaluate("() => (INV_DATA.storage || []).length")
            cbs = page.query_selector_all("#invList input[type=checkbox]")
            check("背包有可勾选物品", len(cbs) >= 2, f"count={len(cbs)}")
            for cb in cbs[:2]:
                cb.click()
            page.wait_for_timeout(150)
            # 结果消息闪现即被刷新清空，直接拦截 api 响应做断言
            page.evaluate("""() => {
                window.__putresp = null;
                const _api = window.api;
                window.api = async (p, o) => {
                    const r = await _api(p, o);
                    if (String(p).indexOf('storage/put') >= 0) window.__putresp = r;
                    return r;
                };
            }""")
            page.click("#invPut")
            try:
                page.wait_for_function("() => !!window.__putresp", timeout=40000)
            except Exception:
                pass
            try:
                page.wait_for_function(
                    "() => (INV_DATA.storage || []).length >= %d" % (before + 2),
                    timeout=20000)   # 等 invRefresh 完成
            except Exception:
                pass
            after = page.evaluate("() => (INV_DATA.storage || []).length")
            put_resp = page.evaluate("() => window.__putresp")
            check("存入后仓库件数增加", after >= before + 1,
                  f"{before} -> {after} · {str(put_resp)[:80]}")
            check("存入确认弹窗出现", any("存入" in m for m in dialogs), dialogs[:2])
            check("执行结果全部成功",
                  bool(put_resp) and put_resp.get("ok") is True
                  and put_resp.get("failed") == 0 and put_resp.get("stored") == 2,
                  str(put_resp)[:120])
            shot(page, "after_put")

            print("\n[4] 手机竖屏适配（375×812）")
            page.set_viewport_size({"width": 375, "height": 812})
            page.wait_for_timeout(300)
            overflow = page.evaluate(
                "() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
            check("竖屏无横向溢出", overflow <= 1, f"overflow={overflow}px")
            check("竖屏下三 tab 仍可见",
                  page.evaluate("() => Array.from(document.querySelectorAll('#invTabs button')).every(b => b.offsetWidth > 0)"))
            check("竖屏下仓库清单不撑破屏",
                  page.evaluate("() => document.querySelector('#invList').getBoundingClientRect().width <= 375"))
            shot(page, "portrait_375")

            print("\n[5] pageerror")
            check("无 JS 异常", not errors, "; ".join(errors[:3]))
            print(f"\n结果: PASS {P} / FAIL {F}")
            browser.close()
        return 1 if F else 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
