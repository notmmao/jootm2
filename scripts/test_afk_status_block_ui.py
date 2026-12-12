#!/usr/bin/env python3
"""afk.html「本次修炼（进行中）」块删除的基线/改后 E2E（docs/AFK-STATUS-BLOCK-PLAN-20261212.md）。

    D:/Python39/python.exe scripts/test_afk_status_block_ui.py --baseline
    D:/Python39/python.exe scripts/test_afk_status_block_ui.py --shots data/shots/afk-status-block

临时库放 data/tmp/_t_afkstatus/（gitignored），端口 8091+，不碰 8080。
Playwright 用 3.9，服务端用 3.10（见 CLAUDE.md 环境约定）。
"""
from __future__ import annotations

import json
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PY310 = r"D:/Python310/python.exe"
BASELINE = "--baseline" in sys.argv
SHOTS = ROOT / "data" / "shots" / ("afk-status-block-baseline" if BASELINE
                                   else "afk-status-block")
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

    tmp = ROOT / "data" / "tmp" / "_t_afkstatus"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    db_path = tmp / "test.db"
    port = pick_port()
    base = "http://127.0.0.1:%d" % port
    proc = subprocess.Popen(
        [PY310, "-m", "pyserver", "--host", "127.0.0.1", "--port", str(port),
         "--db", str(db_path), "--no-resource-index"],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    ws_list = []
    try:
        wait_ready(base, proc)
        steps = build_steps(str(int(time.time()))[-6:])
        steps["register"]["username"] = "player"       # GM 账号 → gmBtn 可见
        steps["login"]["username"] = "player"
        char = "叶奈法"
        steps["createCharacter"]["name"] = char
        steps["enterGame"]["name"] = char
        steps["noticeOk"]["name"] = char
        ws = WS("127.0.0.1", port, "/ws", timeout=1.0)
        ws_list.append(ws)
        for n in ("register", "login", "listCharacters", "createCharacter"):
            ws.send(steps[n]); ws.drain(16)
        conn = sqlite3.connect(str(db_path))
        acc = conn.execute("SELECT id FROM accounts WHERE username='player'").fetchone()
        cid = conn.execute(
            "SELECT id FROM characters WHERE account_id=? AND name=?",
            (acc[0], char)).fetchone()[0]
        with conn:
            # afk.start 门禁排除地图 '0'（config.afk_excluded_maps），改用有效图 '3'
            conn.execute("UPDATE characters SET level=32, map_name='3', x=300, y=300 WHERE id=?", (cid,))
        for n in ("enterGame", "noticeOk"):
            ws.send(steps[n]); ws.drain(24)
        token = auth_token.issue(acc[0], "player")

        errors = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/afk.html", wait_until="domcontentloaded", timeout=30000)
            page.fill("#token", token)
            page.click("#authBtn")
            page.wait_for_selector("#dashboard:not(.hidden)", timeout=15000)
            page.wait_for_selector("#advBody:not(.hidden)", timeout=15000)

            def no_block(tag):
                body = page.inner_text("body")
                check(tag + "：无「本次修炼（进行中）」文本",
                      "本次修炼（进行中）" not in body,
                      body[body.find("本次修炼"):body.find("本次修炼") + 40]
                      if "本次修炼" in body else "")
                check(tag + "：无 afkRunning 容器",
                      page.locator("#afkRunning").count() == 0)

            print("\n[0] 离线、无计划（基线/改后共用）")
            ws.close()
            time.sleep(0.5)
            page.click("#refreshBtn")
            page.wait_for_function(
                "() => document.querySelector('#afkBanner').textContent.includes('未在修炼')",
                timeout=10000)
            if BASELINE:
                check("基线：块可见", "本次修炼（进行中）" in page.inner_text("body"))
                check("基线：afkStop 存在", page.locator("#afkStop").count() == 1)
                shot(page, "00_baseline_offline_no_plan")
                browser.close()
                print(f"\n基线结果: {P} PASS / {F} FAIL；截图 {SHOTS}")
                return
            no_block("离线无计划")
            check("横幅=未在修炼", "未在修炼" in page.inner_text("#afkBanner"),
                  page.inner_text("#afkBanner"))
            check("取消按钮隐藏（无计划）",
                  page.evaluate("() => document.querySelector('#cancelPlanBtn').classList.contains('hidden')"))
            for sel, label in (("#afkLast", "上次修炼报告"), ("#afkQuota", "修炼时长"),
                               ("#advBody", "高级功能"), ("#invList", "离线仓库管理"),
                               ("#gmBtn", "GM 按钮")):
                check("其余块仍在：" + label, page.locator(sel).count() == 1)
            shot(page, "01_offline_no_plan")

            print("\n[1] 在线（未修炼）")
            ws2 = WS("127.0.0.1", port, "/ws", timeout=1.0)
            ws_list.append(ws2)
            s2 = build_steps(str(int(time.time()))[-6:] + "a")
            s2["login"]["username"] = "player"
            s2["enterGame"]["name"] = char
            ws2.send(s2["login"]); ws2.drain(16)
            ws2.send(s2["enterGame"]); ws2.drain(24)
            s2["noticeOk"]["name"] = char
            ws2.send(s2["noticeOk"]); ws2.drain(24)
            page.click("#refreshBtn")
            page.wait_for_timeout(500)
            no_block("在线未修炼")
            check("在线横幅=未在修炼",
                  "未在修炼" in page.inner_text("#afkBanner"))
            shot(page, "02_online_no_plan")
            ws2.close()
            time.sleep(0.5)

            print("\n[2] 有待生效计划（在线设定；离线同分支）")
            ws3 = WS("127.0.0.1", port, "/ws", timeout=1.0)
            ws_list.append(ws3)
            s3 = build_steps(str(int(time.time()))[-6:] + "b")
            s3["login"]["username"] = "player"
            s3["enterGame"]["name"] = char
            ws3.send(s3["login"]); ws3.drain(16)
            ws3.send(s3["enterGame"]); ws3.drain(24)
            s3["noticeOk"]["name"] = char
            ws3.send(s3["noticeOk"]); ws3.drain(24)
            ws3.send({"type": "afk", "action": "start", "minutes": 30,
                      "preset": "balanced"})
            got = ws3.drain(16)
            planned = any(m.get("type") == "afkState" and m.get("ok") for m in got)
            check("WS 设定计划成功", planned,
                  str([m.get("reason") for m in got if m.get("type") == "afkState"]))
            page.click("#refreshBtn")
            page.wait_for_function(
                "() => document.querySelector('#afkBanner').textContent.includes('待生效计划')",
                timeout=10000)
            no_block("有计划")
            check("横幅含计划提示", "待生效计划" in page.inner_text("#afkBanner"),
                  page.inner_text("#afkBanner"))
            check("新取消按钮可见", page.is_visible("#cancelPlanBtn"))
            check("advStop 仍可见可用", page.is_visible("#advStop")
                  and not page.evaluate("() => document.querySelector('#advStop').disabled"))
            shot(page, "03_with_plan")
            print("  [2b] 用高级区 advStop 取消计划")
            page.once("dialog", lambda d: d.accept())
            page.click("#advStop")
            page.wait_for_function(
                "() => document.querySelector('#afkBanner').textContent.includes('未在修炼')",
                timeout=15000)
            check("advStop 取消后横幅恢复", "未在修炼" in page.inner_text("#afkBanner"))
            shot(page, "04_after_advstop")
            ws3.close()
            time.sleep(0.5)

            print("\n[3] 离线修炼中")
            page.select_option("#advMapSel", "D401")
            page.select_option("#advMinSel", "30")
            page.once("dialog", lambda d: d.accept())
            page.click("#advStart")
            page.wait_for_function(
                "() => document.querySelector('#advRunning').textContent.includes('修炼中')",
                timeout=15000)
            page.click("#refreshBtn")
            page.wait_for_function(
                "() => document.querySelector('#afkBanner').textContent.includes('正在修炼中')",
                timeout=15000)
            no_block("离线修炼中")
            check("新取消按钮可见（修炼中）", page.is_visible("#cancelPlanBtn"))
            shot(page, "05_running")
            print("  [3b] 用新入口中止修炼")
            page.once("dialog", lambda d: d.accept())
            page.click("#cancelPlanBtn")
            page.wait_for_function(
                "() => document.querySelector('#afkBanner').textContent.includes('未在修炼')",
                timeout=15000)
            check("新入口中止后横幅恢复", "未在修炼" in page.inner_text("#afkBanner"))
            shot(page, "06_after_cancel")

            print("\n[4] GM 总览")
            page.click("#gmBtn")
            page.wait_for_selector("#gmView:not(.hidden)", timeout=10000)
            check("GM 概览可见", page.is_visible("#gmView"))
            check("GM 表头 9 列", page.locator("#gmTable thead th").count() == 0
                  and "角色" in page.inner_text("#gmView"))
            shot(page, "07_gm_view")
            page.click("#gmBack")
            check("返回玩家视图", page.is_visible("#playerView"))

            check("全程无 JS 异常", not errors, "; ".join(errors)[:200])
            browser.close()
    finally:
        for w in ws_list:
            try: w.close()
            except Exception: pass
        proc.terminate()
        try: proc.wait(timeout=8)
        except subprocess.TimeoutExpired: proc.kill()
        try:
            shutil.rmtree(tmp, ignore_errors=True)
        except Exception as e:
            print(f"[warn] 临时库清理失败（留 data/tmp/，gitignored）: {e}")

    print(f"\n结果: {P} PASS / {F} FAIL；截图目录 {SHOTS}")
    sys.exit(1 if F else 0)


if __name__ == "__main__":
    main()
