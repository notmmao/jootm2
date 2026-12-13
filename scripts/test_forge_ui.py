#!/usr/bin/env python3
"""矿石锻造 UI 浏览器级验证（需求 #21，Playwright，D:/Python39/python.exe）。

真起服务端 + 真浏览器打开 afk.html：
1. 离线角色仓库放铜 / 黑铁 / 铁，背包放三件已穿戴装备；
2. 穿戴件 1 用黑铁锻（必成）→ 穿戴件 2 用铜锻（固定种子掷点成功）→ 穿戴件 3 用铁锻
   （固定种子掷点失败）；断言仅穿戴件可锻、DB 耐久与矿石消耗；
3. 关键阶段 page.screenshot(full_page=True) 存整页截图到 data/shots/forge/。

    D:/Python39/python.exe scripts/test_forge_ui.py
"""
from __future__ import annotations

import json
import random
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
SHOT_DIR = ROOT / "data" / "shots" / "forge"
SEED = 12345
P = F = 0
SHOT_N = 0
ERRORS: list[str] = []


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
    """WS 注册/登录/建号/进游戏，再断开 → 角色完全离线。"""
    sys.path.insert(0, str(ROOT / "scripts"))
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


def auth_page(page, token, cid):
    page.fill("#token", token)
    page.click("#authBtn")
    page.wait_for_selector("#dashboard:not(.hidden)", timeout=15000)
    page.select_option("#charSel", str(cid))
    page.wait_for_timeout(200)


def find_tpl(conn, needle, exact=False):
    for row in conn.execute("SELECT idx,data FROM std_items ORDER BY idx"):
        try:
            name = str(json.loads(row["data"]).get("name", ""))
        except (ValueError, TypeError):
            continue
        if (name == needle) if exact else (needle in name):
            return int(row["idx"])
    return None


def item(mi, index, slot=-1, dura=100, dura_max=500):
    return {"makeIndex": mi, "index": index, "slot": slot,
            "durability": dura, "durabilityMax": dura_max}


def main():
    sys.path.insert(0, str(ROOT))
    from pyserver import auth_token

    tmp = Path(tempfile.mkdtemp(prefix="jootm2_forgeui_"))
    db_path = tmp / "test.db"
    ops_dir = tmp / "ops"
    cfg_path = tmp / "server.properties"
    cfg_path.write_text(
        "forge.enabled=1\nforge.seed=%d\nops.forgeLogEnabled=1\nops.logDir=%s\n" %
        (SEED, str(ops_dir).replace("\\", "/")), encoding="utf-8")
    port = free_port()
    base = "http://127.0.0.1:%d" % port
    proc = subprocess.Popen(
        [PY310, "-m", "pyserver", "--host", "127.0.0.1", "--port", str(port),
         "--db", str(db_path), "--config", str(cfg_path), "--no-resource-index"],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        wait_ready(base, proc)
        seed = str(int(time.time()))[-6:]
        user, char = setup_char(port, seed)

        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        a = conn.execute("SELECT id FROM accounts WHERE username=?", (user,)).fetchone()
        cid = int(conn.execute(
            "SELECT id FROM characters WHERE account_id=? AND name=?",
            (a[0], char)).fetchone()[0])
        token = auth_token.issue(int(a[0]), user)

        weapon_idx = find_tpl(conn, "剑") or 6
        brace_idx = find_tpl(conn, "手镯") or 106
        copper_idx = find_tpl(conn, "铜矿", exact=True) or 129
        iron_idx = find_tpl(conn, "铁矿", exact=True) or 130
        black_idx = find_tpl(conn, "黑铁矿石", exact=True) or 198
        print(f"[seed] weapon={weapon_idx} brace={brace_idx} "
              f"ores={copper_idx}/{iron_idx}/{black_idx}")

        bag = [item(1, weapon_idx, 1, 100, 500),
               item(2, brace_idx, 2, 200, 800),
               item(3, weapon_idx, 3, 80, 600)]   # 三件均为穿戴件
        storage = [item(10, black_idx), item(11, black_idx),
                   item(20, copper_idx), item(21, copper_idx), item(22, copper_idx),
                   item(30, iron_idx), item(31, iron_idx)]
        with conn:
            conn.execute(
                "UPDATE characters SET items=?,storage=?,level=40 WHERE id=?",
                (json.dumps(bag, ensure_ascii=False),
                 json.dumps(storage, ensure_ascii=False), cid))

        rng = random.Random(SEED)
        expected_rolls = [round(rng.random() * 100, 6) for _ in range(3)]
        print(f"[seed] expected rolls = {expected_rolls}")

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1280, "height": 1000})
            page.on("pageerror", lambda e: ERRORS.append(str(e)))
            page.goto(base + "/afk.html", wait_until="domcontentloaded", timeout=30000)
            auth_page(page, token, cid)
            page.click("#tabForge")
            page.wait_for_selector("#forgeView:not(.hidden)", timeout=8000)
            page.wait_for_function(
                "() => document.querySelectorAll('#forgeEquips .forge-pick').length >= 3",
                timeout=15000)

            print("\n[1] 锻造页签：装备 / 矿石汇总")
            check("页签选中且锻造按钮可用",
                  page.evaluate("() => document.querySelector('#tabForge').classList.contains('sel')")
                  and not page.locator("#forgeDoBtn").is_disabled())
            summary_text = page.inner_text("#forgeSummary")
            check("汇总含黑铁 2 / 铜 3 / 铁 2",
                  all(x in summary_text for x in ("黑铁", "铜矿", "铁矿",
                                                  "3 颗", "2 颗")),
                  summary_text[:160].replace("\n", " "))
            ore_opts = page.locator("#forgeDefaultOre").inner_text()
            check("矿石下拉显示 5 档与库存",
                  "黑铁矿石 ×2" in ore_opts and "铜矿 ×3" in ore_opts and
                  "铁矿 ×2" in ore_opts, ore_opts[:120].replace("\n", " "))
            check("穿戴件带标记", "穿戴" in page.inner_text("#forgeEquips"))
            check("可锻装备只有已穿戴的 3 件",
                  page.evaluate(
                      "() => document.querySelectorAll('#forgeEquips .forge-pick').length") == 3)
            shot(page, "initial")

            page.evaluate("""() => {
                window.__forgeresps = [];
                const _api = window.api;
                window.api = async (p, o) => {
                    const r = await _api(p, o);
                    if (String(p).indexOf('/api/dash/forge/') >= 0)
                        window.__forgeresps.push({ path: p, res: r });
                    return r;
                };
            }""")
            st = page.evaluate(
                "() => window.__forgeresps.find(x => x.path.indexOf('/state') >= 0)?.res || null")

            def do_forge(key, ore, expect_roll, stage):
                page.check(f'.forge-pick[data-key="{key}"]')
                page.select_option(f'.forge-ore[data-key="{key}"]', ore)
                n = page.evaluate("() => window.__forgeresps.filter("
                                  "x => x.path.indexOf('/do') >= 0).length")
                page.click("#forgeDoBtn")
                page.wait_for_function(
                    "(n) => window.__forgeresps.filter("
                    "x => x.path.indexOf('/do') >= 0).length > n",
                    arg=n, timeout=15000)
                result = page.evaluate(
                    "() => window.__forgeresps.filter("
                    "x => x.path.indexOf('/do') >= 0).slice(-1)[0].res")
                check(f"{stage}：掷点与固定种子一致",
                      bool(result and result.get("ok") and
                           abs(float(result["results"][0]["roll"]) - expect_roll) < 0.01),
                      str(result.get("results"))[:130] if result else "no response")
                page.wait_for_function(
                    "() => document.querySelectorAll('#forgeEquips .forge-pick').length >= 3",
                    timeout=15000)
                shot(page, stage)
                return result

            print("\n[2] 穿戴武器 1 · 黑铁必成")
            r1 = do_forge("worn:1", "blackiron", expected_rolls[0], "blackiron_success")
            check("黑铁成功：500→525，当前耐久 100→125",
                  bool(r1["results"][0]["success"] and
                       r1["results"][0]["duraMaxAfter"] == 525 and
                       r1["results"][0]["duraAfter"] == 125),
                  str(r1["results"][0])[:150])

            print("\n[3] 穿戴件 · 铜矿赌概率（固定种子命中成功）")
            r2 = do_forge("worn:2", "copper", expected_rolls[1], "worn_copper")
            check(f"铜矿掷点 {expected_rolls[1]}% < 20% → 成功 800→824（+3%）",
                  bool(r2["results"][0]["success"] and
                       r2["results"][0]["duraMaxAfter"] == 824 and
                       r2["results"][0]["duraAfter"] == 224),
                  str(r2["results"][0])[:150])

            print("\n[4] 穿戴武器 3 · 铁矿赌概率（固定种子命中失败）")
            r3 = do_forge("worn:3", "iron", expected_rolls[2], "iron_fail")
            check(f"铁矿掷点 {expected_rolls[2]}% ≥ 35% → 失败不伤装",
                  bool(not r3["results"][0]["success"] and
                       r3["results"][0]["duraMaxAfter"] == 600 and
                       r3["results"][0]["duraAfter"] == 80),
                  str(r3["results"][0])[:150])

            print("\n[5] DB / 审计核对")
            row = conn.execute("SELECT items,storage FROM characters WHERE id=?",
                               (cid,)).fetchone()
            bag_db = json.loads(row["items"])
            store_db = json.loads(row["storage"])
            check("三件穿戴装备 DB 字段已更新且未卸下",
                  bag_db[0]["durabilityMax"] == 525 and bag_db[0]["slot"] == 1 and
                  bag_db[1]["durabilityMax"] == 824 and bag_db[1]["slot"] == 2 and
                  bag_db[2]["durabilityMax"] == 600 and bag_db[2]["slot"] == 3)
            check("失败件耐久未受损", bag_db[2]["durability"] == 80)
            left = {}
            for it in store_db:
                tpl_row = conn.execute(
                    "SELECT data FROM std_items WHERE idx=?", (it["index"],)).fetchone()
                if tpl_row:
                    name = json.loads(tpl_row["data"]).get("name", "")
                    left[name] = left.get(name, 0) + 1
            check("矿石先仓后包扣减：黑铁 -1 / 铜 -1 / 铁 -1",
                  left.get("黑铁矿石") == 1 and left.get("铜矿") == 2 and
                  left.get("铁矿") == 1,
                  str(left))
            audit = [json.loads(line) for p in ops_dir.glob("forge/*.jsonl")
                     for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
            check("审计 3 条且掷点与 UI 回执一致",
                  len(audit) == 3 and all(
                      any(abs(a["roll"] - e) < 0.01 for e in expected_rolls)
                      for a in audit),
                  f"n={len(audit)}")
            check("无 JS 异常", not ERRORS, "; ".join(ERRORS[:3]))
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
