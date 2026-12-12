#!/usr/bin/env python3
"""GM 大地图看人 + 在线列表传送：浏览器端 E2E（Playwright，Python 3.9）。

真起服务端（8091+ 随机空闲端口）+ 真浏览器，验证：
1. GM 在线列表他人行有「邀请 + 传送」，自己行无传送；普通账号任何行都无传送；
2. GM 打开大地图只发一次 gmMapPlayers（不轮询），紫色标注落在当前图玩家位置；
3. 点击「传送」取消旧导航、发 gmTeleportTo，GM 落到目标 3~5 格可通行格；
4. 既有 GM 点击大地图传送 / @移动 未被覆盖（本脚本只验证按钮入口并存）；
5. 整页截图存 data/shots/gm-map-teleport/。

用法：
    D:/Python39/python.exe scripts/test_gm_map_teleport_ui.py --shots data/shots/gm-map-teleport
"""
from __future__ import annotations

import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
PY310 = r"D:/Python310/python.exe"
ARGV = sys.argv[1:]
SHOTS_ON = "--shots" in ARGV
if SHOTS_ON:
    _i = ARGV.index("--shots")
    _nxt = ARGV[_i + 1] if _i + 1 < len(ARGV) else ""
    SHOT_DIR = Path(_nxt) if _nxt and not _nxt.startswith("--") else \
        ROOT / "data" / "shots" / "gm-map-teleport"
else:
    SHOT_DIR = ROOT / "data" / "shots" / "gm-map-teleport"

P = F = 0
_SHOT_N = 0
PORT = 0
DB = ROOT / "data" / "tmp" / "_gm_teleport_ui.db"


def check(name, cond, detail=""):
    global P, F
    ok = bool(cond)
    P, F = P + ok, F + (not ok)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  · {detail}" if detail else ""))


def shot(page, tag):
    global _SHOT_N
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    if _SHOT_N == 0:
        for old in SHOT_DIR.glob("*.png"):
            old.unlink()
    _SHOT_N += 1
    path = SHOT_DIR / f"{_SHOT_N:02d}_{tag}.png"
    page.screenshot(path=str(path), full_page=True)
    print(f"  [shot] {path}")


def free_port(start=8091):
    for port in range(start, start + 500):
        try:
            with socket.socket() as s:
                s.bind(("127.0.0.1", port))
                return port
        except OSError:
            continue
    raise RuntimeError("8091+ 无空闲端口")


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
    raise RuntimeError("服务端启动超时")


def make_account(ws_cls, host, port, account, char, tag):
    """注册/建角但不一定进游戏；保留 WS 时该角色在线。"""
    ws = ws_cls(host, port, "/ws", timeout=0.5)
    for payload in (
        {"type": "register", "username": account, "password": "test12345"},
        {"type": "login", "username": account, "password": "test12345"},
        {"type": "listCharacters"},
        {"type": "createCharacter", "name": char, "sex": 0, "hair": 1,
         "job": 0, "tag": tag},
    ):
        ws.send(payload)
        ws.drain(16)
    return ws


def enter_ws(ws, char):
    for payload in ({"type": "enterGame", "name": char},
                    {"type": "noticeOk", "name": char}):
        ws.send(payload)
        ws.drain(16)


def wait_boot_done(page):
    """等资源门禁超时/放行；截图阶段强制藏掉瞬时载入层，只留游戏 UI 证据。"""
    page.wait_for_function(
        "() => { const r = document.getElementById('boot-layer'); "
        "return !r || r.classList.contains('done'); }", timeout=60000)
    page.wait_for_timeout(600)
    page.add_style_tag(content="#boot-layer{display:none !important}")


def install_fake_minimap(page):
    """无 resources 环境给大地图一张合成底图，才能验证真实点位几何。"""
    page.evaluate("""() => {
        const sc = window.__sceneManager.current;
        const c = document.createElement('canvas');
        c.width = 700; c.height = 700;
        const ctx = c.getContext('2d');
        ctx.fillStyle = '#1d241b'; ctx.fillRect(0, 0, 700, 700);
        ctx.strokeStyle = '#37402f';
        for (let i = 0; i < 700; i += 50) {
            ctx.beginPath(); ctx.moveTo(i, 0); ctx.lineTo(i, 700); ctx.stroke();
            ctx.beginPath(); ctx.moveTo(0, i); ctx.lineTo(700, i); ctx.stroke();
        }
        sc._miniMapTex = c;
        sc._miniMapKx = 1; sc._miniMapKy = 1;
    }""")


def browser_enter(page, base, account, char, password="test12345"):
    page.goto(base + "/", wait_until="domcontentloaded", timeout=30000)
    page.wait_for_function("window.__conn && window.__conn.connected === true", timeout=30000)
    page.evaluate("([u,p]) => window.__conn.send('login', {username:u, password:p})",
                  [account, password])
    page.wait_for_function(
        "window.__sceneManager.current && "
        "window.__sceneManager.current.constructor.name === 'SelectCharScene'",
        timeout=25000)
    page.evaluate("() => window.__conn.send('listCharacters')")
    page.wait_for_timeout(300)
    page.evaluate("(c) => window.__conn.send('enterGame', {name:c})", char)
    page.wait_for_function(
        "window.__sceneManager.current && "
        "window.__sceneManager.current.constructor.name === 'NoticeScene'", timeout=15000)
    page.evaluate("(c) => window.__conn.send('noticeOk', {name:c})", char)
    page.wait_for_function(
        "window.__sceneManager.current && window.__sceneManager.current.self "
        "&& Array.isArray(window.__sceneManager.current.self.items)", timeout=15000)


def main():
    global PORT
    sys.path.insert(0, str(ROOT))
    sys.path.insert(0, str(ROOT / "scripts"))
    from smoke_ws import WS

    PORT = free_port()
    base = "http://127.0.0.1:%d" % PORT
    for p in DB.parent.glob(DB.name + "*"):
        p.unlink()
    proc = subprocess.Popen(
        [PY310, "-m", "pyserver", "--host", "127.0.0.1", "--port", str(PORT),
         "--db", str(DB), "--no-resource-index"],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    tag = str(int(time.time()))[-6:]
    gm_acc, gm_char = "player", "MH" + tag
    target_acc, target_char = "gm_ui_target" + tag, "MT" + tag
    normal_acc, normal_char = "gm_ui_normal" + tag, "NV" + tag
    ws_list = []
    errors = []
    try:
        wait_ready(base, proc)
        # GM 账号必须是 config.GM_ACCOUNTS 里的 player；目标保持在线供在线列表/传送用。
        gm_ws = make_account(WS, "127.0.0.1", PORT, gm_acc, gm_char, tag)
        ws_list.append(gm_ws)
        target_ws = make_account(WS, "127.0.0.1", PORT, target_acc, target_char, tag)
        ws_list.append(target_ws)
        enter_ws(target_ws, target_char)
        make_account(WS, "127.0.0.1", PORT, normal_acc, normal_char, tag).close()

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)

            # ---------- GM 客户端 ----------
            gm_ctx = browser.new_context(viewport={"width": 1280, "height": 800})
            page = gm_ctx.new_page()
            page.on("pageerror", lambda e: errors.append(f"GM: {e}"))
            browser_enter(page, base, gm_acc, gm_char)
            wait_boot_done(page)
            install_fake_minimap(page)
            check("GM 客户端识别 gm=true", page.evaluate("!!window.__sceneManager.current.self.gm"))
            page.evaluate("""() => {
                const sc = window.__sceneManager.current;
                window.__sent = [];
                window.__acks = [];
                const send = sc.conn.send.bind(sc.conn);
                sc.conn.send = (t, m) => { window.__sent.push({t, m}); return send(t, m); };
                const on = sc.onMessage.bind(sc);
                sc.onMessage = (t, m) => {
                    if (t === 'gmTeleportTo') window.__acks.push(m);
                    return on(t, m);
                };
            }""")

            print("\n[1] 在线列表：GM 他人行 邀请+传送，自己行无传送")
            page.evaluate("window.__sceneManager.current.tradePartyUI.toggleOnlineList()")
            page.wait_for_function(
                "window.__sceneManager.current.tradePartyUI._onlineListEl "
                "&& window.__sceneManager.current.tradePartyUI._onlineListEl.children.length > 0",
                timeout=10000)
            page.wait_for_timeout(200)
            rows = page.evaluate("""(names) => {
                const sc = window.__sceneManager.current;
                const rs = [...sc.tradePartyUI._onlineListEl.children];
                const rowOf = (n) => rs.find(r => r.textContent.includes(n));
                const has = (r, text) => r && [...r.children].some(c => c.textContent === text);
                const tp = (r) => r && !!r.querySelector('[data-gm-teleport]');
                return {
                    total: rs.length,
                    names: rs.map(r => r.textContent.slice(0, 24)),
                    selfName: sc.self.name,
                    tpCount: rs.filter(tp).length,
                    selfTp: tp(rowOf(sc.self.name)),
                    targetTp: tp(rowOf(names.target)),
                    targetInvite: has(rowOf(names.target), '邀请')
                        || has(rowOf(names.target), '已邀请'),
                };
            }""", {"target": target_char})
            check("GM 列表有在线玩家", rows["total"] >= 2, str(rows))
            check("他人行显示传送按钮", rows["targetTp"], str(rows))
            check("自己行无传送按钮", rows["selfTp"] is False, str(rows))
            check("传送按钮数量 = 他人行数", rows["tpCount"] == rows["total"] - 1, str(rows))
            check("邀请组队按钮仍在", rows["targetInvite"], str(rows))
            shot(page, "gm_online_list_buttons")

            print("\n[2] 大地图：开图一次快照 + 当前图玩家紫色标注（不轮询）")
            page.evaluate("window.__sceneManager.current._openBigMap()")
            page.wait_for_function("window.__sceneManager.current._gmMapPlayers.length > 0",
                                   timeout=10000)
            page.wait_for_timeout(600)
            snap = page.evaluate("""() => {
                const sc = window.__sceneManager.current;
                const g = sc._bigMapGeom || {};
                const pl = sc._gmMapPlayers[0] || {};
                const cv = sc._bigMapCanvas;
                const ctx = cv.getContext('2d');
                const ds = cv.width / 580;
                const px = Math.round((g.bx + pl.x * g.kx * g.k) * ds);
                const py = Math.round((g.by + pl.y * g.ky * g.k) * ds);
                const side = Math.max(6, Math.round(9 * ds));
                const data = ctx.getImageData(
                    Math.max(0, px - side), Math.max(0, py - side),
                    side * 2, side * 2).data;
                let purple = 0;
                for (let i = 0; i < data.length; i += 4) {
                    if (data[i] > 140 && data[i + 2] > 190 && data[i + 1] < 190) purple++;
                }
                return {
                    count: sc._gmMapPlayers.length,
                    map: sc._gmMapPlayersMap,
                    geomMap: g.mapName,
                    name: pl.name,
                    purple,
                    sends: window.__sent.filter(x => x.t === 'gmMapPlayers').length,
                };
            }""")
            check("快照含当前图其他玩家", snap["count"] >= 1, str(snap))
            check("快照地图与当前图一致", snap["map"] == snap["geomMap"], str(snap))
            check("快照即目标玩家", snap["name"] == target_char, str(snap))
            check("大地图画出紫色玩家标注", snap["purple"] > 0, str(snap))
            check("打开大地图只取一次快照", snap["sends"] == 1, str(snap))
            shot(page, "gm_bigmap_player_markers")

            print("\n[3] 点击「传送」：取消旧导航 → 落到目标 3~5 格可通行格")
            click = page.evaluate("""(name) => {
                const sc = window.__sceneManager.current;
                sc._closeBigMap();
                sc._navPath = [0, 1, 2];
                sc._navCells = [{x: 1, y: 1}];
                const row = [...sc.tradePartyUI._onlineListEl.children]
                    .find(r => r.querySelector(`[data-gm-teleport="${name}"]`));
                const btn = row && row.querySelector('[data-gm-teleport]');
                if (btn) btn.click();
                return {
                    clicked: !!btn,
                    navCleared: sc._navPath === null && sc._navCells === null,
                    sent: window.__sent.filter(x => x.t === 'gmTeleportTo'),
                };
            }""", target_char)
            check("传送按钮可点击", click["clicked"], str(click))
            check("点击即取消旧自动导航", click["navCleared"], str(click))
            check("点击发 gmTeleportTo（非 @移动）",
                  bool(click["sent"]) and click["sent"][-1]["m"].get("name") == target_char,
                  str(click["sent"]))
            page.wait_for_function("window.__acks.some(a => a.ok === true)", timeout=15000)
            page.wait_for_timeout(300)
            landed = page.evaluate("""(name) => {
                const sc = window.__sceneManager.current;
                const ack = window.__acks.filter(a => a.ok)[0] || {};
                const e = [...sc.entities.values()].find(v => v.name === name && v.type === 'player');
                return {
                    ack,
                    self: {x: sc.self.x, y: sc.self.y},
                    target: e ? {x: e.x, y: e.y} : null,
                    navCleared: sc._navPath === null,
                    snapshotCleared: sc._gmMapPlayers.length === 0,
                };
            }""", target_char)
            dist = None
            if landed["target"]:
                dist = max(abs(landed["self"]["x"] - landed["target"]["x"]),
                           abs(landed["self"]["y"] - landed["target"]["y"]))
            check("服务端回执落点坐标", (landed["ack"].get("x"), landed["ack"].get("y"))
                  == (landed["self"]["x"], landed["self"]["y"]), str(landed))
            check("GM 视角出现目标实体", landed["target"] is not None, str(landed))
            check("落点距目标 3~5 格", dist is not None and 3 <= dist <= 5,
                  f"dist={dist}, {landed}")
            check("落点不与目标重叠", landed["target"] is not None
                  and landed["self"] != landed["target"], str(landed))
            check("传送后导航/旧快照均已清", landed["navCleared"] and landed["snapshotCleared"],
                  str(landed))
            shot(page, "gm_after_teleport_landing")

            # ---------- 普通玩家客户端 ----------
            print("\n[4] 普通账号：无传送按钮、无大地图标注、不发快照请求")
            n_ctx = browser.new_context(viewport={"width": 1280, "height": 800})
            np = n_ctx.new_page()
            np.on("pageerror", lambda e: errors.append(f"普通: {e}"))
            browser_enter(np, base, normal_acc, normal_char)
            wait_boot_done(np)
            install_fake_minimap(np)
            np.evaluate("""() => {
                const sc = window.__sceneManager.current;
                window.__normalSent = [];
                const send = sc.conn.send.bind(sc.conn);
                sc.conn.send = (t, m) => {
                    window.__normalSent.push({t, m});
                    return send(t, m);
                };
            }""")
            check("普通客户端 gm=false",
                  not np.evaluate("!!window.__sceneManager.current.self.gm"))
            np.evaluate("window.__sceneManager.current.tradePartyUI.toggleOnlineList()")
            np.wait_for_function(
                "window.__sceneManager.current.tradePartyUI._onlineListEl "
                "&& window.__sceneManager.current.tradePartyUI._onlineListEl.children.length > 0",
                timeout=10000)
            np.wait_for_timeout(200)
            normal_rows = np.evaluate("""() => {
                const sc = window.__sceneManager.current;
                const rs = [...sc.tradePartyUI._onlineListEl.children];
                return {
                    total: rs.length,
                    tpCount: rs.filter(r => r.querySelector('[data-gm-teleport]')).length,
                    tpText: rs.filter(r => [...r.children].some(c => c.textContent === '传送')).length,
                    inviteCount: rs.filter(r => [...r.children].some(c =>
                        c.textContent === '邀请' || c.textContent === '已邀请')).length,
                };
            }""")
            check("普通账号任何行都无传送按钮",
                  normal_rows["tpCount"] == 0 and normal_rows["tpText"] == 0, str(normal_rows))
            check("普通账号邀请组队按钮仍可用", normal_rows["inviteCount"] >= 1, str(normal_rows))
            shot(np, "normal_online_list_no_teleport")

            np.evaluate("window.__sceneManager.current._openBigMap()")
            np.wait_for_timeout(500)
            normal_map = np.evaluate("""() => {
                const sc = window.__sceneManager.current;
                return {
                    sends: window.__normalSent.filter(x => x.t === 'gmMapPlayers').length,
                    markers: sc._gmMapPlayers.length,
                };
            }""")
            check("普通账号不请求玩家快照", normal_map["sends"] == 0, str(normal_map))
            check("普通账号大地图无玩家标注", normal_map["markers"] == 0, str(normal_map))
            shot(np, "normal_bigmap_no_markers")

            check("全程无 pageerror", not errors, "; ".join(errors[:3]))
            gm_ctx.close(); n_ctx.close(); browser.close()
    finally:
        for ws in ws_list:
            try:
                ws.close()
            except Exception:
                pass
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        for p in DB.parent.glob(DB.name + "*"):
            try:
                p.unlink()
            except OSError:
                pass

    print("\n" + "=" * 64)
    print(f"结果: {P} PASS / {F} FAIL")
    print(f"截图: {SHOT_DIR}")
    print("=" * 64)
    return 1 if F else 0


if __name__ == "__main__":
    raise SystemExit(main())
