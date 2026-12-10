#!/usr/bin/env python3
"""afk.html 高级功能浏览器级 E2E（Playwright，Python 3.9）。

真起服务端 + 真浏览器打开后台页，验证：
1. 门槛未达 → 高级区显示「未开放」提示，不显操作按钮；
2. 拉等级达标后 → 白名单下拉 7 项、状态条/定位/事件流渲染；
3. 免登录启动 → running 显示、定位切图、事件流出 session_start；
4. 签到 → 余额同步；
5. 中止 → running 清空；
6. 全程无 pageerror。

    D:/Python39/python.exe scripts/test_afk_dash_adv_ui.py

可选参数：
    --shots [目录]   每个关键阶段存整页截图（默认 data/shots/afk-dash-adv-ui/）
    --headed         有头模式，肉眼旁观浏览器操作
    --keep           不删临时库目录，结束后打印路径（可事后拿它手动起服务核对）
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
HEADED = "--headed" in ARGV
KEEP = "--keep" in ARGV
if SHOTS_ON:
    _i = ARGV.index("--shots")
    _nxt = ARGV[_i + 1] if _i + 1 < len(ARGV) else ""
    SHOT_DIR = Path(_nxt) if _nxt and not _nxt.startswith("--") else \
        ROOT / "data" / "shots" / "afk-dash-adv-ui"
else:
    SHOT_DIR = None

P = F = 0


def check(name, cond, detail=""):
    global P, F
    ok = bool(cond)
    P, F = P + ok, F + (not ok)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))


_SHOT_N = 0


def shot(page, tag):
    """--shots 开启时存整页截图到 SHOT_DIR/<NN>_<tag>.png（每次运行先清旧图）"""
    global _SHOT_N
    if SHOT_DIR is None:
        return
    if _SHOT_N == 0:
        SHOT_DIR.mkdir(parents=True, exist_ok=True)
        for old in SHOT_DIR.glob("*.png"):
            old.unlink()
    _SHOT_N += 1
    p = SHOT_DIR / f"{_SHOT_N:02d}_{tag}.png"
    page.screenshot(path=str(p), full_page=True)
    print(f"  [shot] {p}")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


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


def post(base, path, obj):
    req = urllib.request.Request(base + path, data=json.dumps(obj).encode(),
                                 headers={"Content-Type": "application/json"},
                                 method="POST")
    return json.loads(urllib.request.urlopen(req, timeout=5).read().decode())


def main():
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "scripts"))
    from smoke_ws import WS, build_steps
    from pyserver import auth_token   # 3.9 可导入（纯 stdlib）

    tmp = Path(tempfile.mkdtemp(prefix="jootm2_advui_"))
    db_path = tmp / "test.db"
    port = free_port()
    base = "http://127.0.0.1:%d" % port
    proc = subprocess.Popen(
        [PY310, "-m", "pyserver", "--host", "127.0.0.1", "--port", str(port),
         "--db", str(db_path), "--no-resource-index"],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    ws_list = []
    try:
        wait_ready(base, proc)
        steps = build_steps(str(int(time.time()))[-6:])
        user, char = steps["register"]["username"], steps["createCharacter"]["name"]
        ws = WS("127.0.0.1", port, "/ws", timeout=1.0)
        ws_list.append(ws)
        for n in ("register", "login", "listCharacters", "createCharacter",
                  "enterGame", "noticeOk"):
            ws.send(steps[n]); ws.drain(16)
        db_conn = __import__("sqlite3").connect(str(db_path))
        acc_row = db_conn.execute(
            "SELECT id FROM accounts WHERE username = ?", (user,)).fetchone()
        cid_row = db_conn.execute(
            "SELECT id FROM characters WHERE account_id = ? AND name = ?",
            (acc_row[0], char)).fetchone()
        cid = cid_row[0]
        token = auth_token.issue(acc_row[0], user)
        # 角色下线（关 WS）→ 后台「人不在游戏里」主场景
        ws.close()
        time.sleep(0.4)

        errors: list[str] = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=not HEADED)
            page = browser.new_page(viewport={"width": 1280, "height": 900})
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/afk.html", wait_until="domcontentloaded", timeout=30000)
            page.fill("#token", token)
            page.click("#authBtn")
            page.wait_for_selector("#dashboard:not(.hidden)", timeout=15000)

            print("\n[1] 门槛未达（1 级）→ 高级区提示，无操作面板")
            page.wait_for_selector("#advWrap:not(.hidden)", timeout=10000)
            page.wait_for_selector("#advGate:not(.hidden)", timeout=10000)
            txt = page.inner_text("#advGate")
            check("提示写明等级要求", "24" in txt and "高级功能" in txt, txt)
            check("操作面板隐藏", page.evaluate("() => document.querySelector('#advBody').classList.contains('hidden')"))
            shot(page, "gate_blocked")

            print("\n[2] 达标（改库 32 级）→ 面板出现")
            with db_conn:
                db_conn.execute("UPDATE characters SET level = 32 WHERE id = ?", (cid,))
            page.click("#refreshBtn")
            page.wait_for_selector("#advBody:not(.hidden)", timeout=10000)
            opts = page.evaluate("() => Array.from(document.querySelectorAll('#advMapSel option')).map(o => o.value)")
            check("白名单下拉 7 图", len(opts) == 7, str(opts))
            check("状态条含 HP/MP/经验", all(k in page.inner_text("#advStatus")
                  for k in ("HP", "MP", "经验")), page.inner_text("#advStatus")[:80])
            check("定位区有图名", page.inner_text("#advPosTitle").strip() != "",
                  page.inner_text("#advPosTitle"))
            check("存档快照标注", "快照" in page.inner_text("#advStatus"))
            shot(page, "adv_panel")

            print("\n[3] 免登录启动 D401")
            page.select_option("#advMapSel", "D401")
            page.select_option("#advMinSel", "30")
            page.once("dialog", lambda d: d.accept())
            page.click("#advStart")
            page.wait_for_function(
                "() => document.querySelector('#advRunning').textContent.includes('修炼中')",
                timeout=15000)
            check("启动提示成功", page.is_visible("#advMsg.ok")
                  and "启动" in page.inner_text("#advMsg"), page.inner_text("#advMsg"))
            check("运行行显示剩余约 30 分", ("剩余 30 分" in page.inner_text("#advRunning")
                  or "剩余 29 分" in page.inner_text("#advRunning"))
                  and "D401" in page.inner_text("#advRunning"),
                  page.inner_text("#advRunning"))
            page.wait_for_function("() => document.querySelector('#advPosText').textContent.includes('D401')", timeout=10000)
            check("定位切 D401 + 点位可见",
                  page.evaluate("() => document.querySelector('#advPosDot').style.display === 'block'"))
            rows = page.evaluate("() => Array.from(document.querySelectorAll('#advEvents .ev')).map(e => e.textContent)")
            check("事件流出现开始修炼", any("开始修炼" in r for r in rows), str(rows)[:150])
            shot(page, "running_d401")

            print("\n[3.5] 手机竖屏适配（390×844）")
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(300)   # 等重排
            # 高级面板内容仍可见（media query 不应把它整块隐藏）
            check("竖屏下高级面板可见", page.is_visible("#advBody"))
            # 无横向溢出：文档宽度 ≤ 视口宽度 + 容差
            overflow = page.evaluate(
                "() => document.documentElement.scrollWidth"
                " - document.documentElement.clientWidth")
            check("竖屏无横向溢出", overflow <= 2, f"overflow={overflow}px")
            shot(page, "mobile_portrait")
            page.set_viewport_size({"width": 1280, "height": 900})
            page.wait_for_timeout(200)

            print("\n[4] 签到")
            page.once("dialog", lambda d: d.accept())
            page.click("#advClaim")
            # 提示先到、advRefresh 后禁用按钮——直接等禁用态，避免竞态
            try:
                page.wait_for_function(
                    "() => document.querySelector('#advClaim').disabled"
                    " || document.querySelector('#advMsg').textContent.includes('失败')",
                    timeout=10000)
            except Exception:
                pass
            check("签到提示成功", "领取" in page.inner_text("#advMsg")
                  and page.inner_text("#advMsg").startswith("✓"),
                  page.inner_text("#advMsg"))
            check("签到后按钮禁用", page.evaluate("() => document.querySelector('#advClaim').disabled"))
            shot(page, "claimed")

            print("\n[5] 中止")
            page.once("dialog", lambda d: d.accept())
            page.click("#advStop")
            page.wait_for_function("() => document.querySelector('#advRunning').textContent.includes('未在修炼')", timeout=15000)
            check("中止后启动按钮恢复", page.evaluate("() => !document.querySelector('#advStart').disabled"))
            shot(page, "stopped")

            check("全程无 JS 异常", not errors, "; ".join(errors)[:200])
            browser.close()
    finally:
        for w in ws_list:
            try: w.close()
            except Exception: pass
        proc.terminate()
        try: proc.wait(timeout=8)
        except subprocess.TimeoutExpired: proc.kill()
        import shutil
        if KEEP:
            print(f"\n[keep] 临时库保留：{db_path}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n结果: {P} PASS / {F} FAIL")
    sys.exit(1 if F else 0)


if __name__ == "__main__":
    main()
