#!/usr/bin/env python3
"""移动端技能键「智能选目标」回归（Playwright，Python 3.9）。

覆盖用户 2026-12-03 拍板的行为：
- 触屏技能键施放单体攻击技能（雷电11 等）：无 castTarget 时选屏内最近活怪，
  只发 1 个 castMagic，不写 chaseTargetId、不发 attack/move；
- 已有有效 castTarget 时优先它（即使有更近的怪）；
- 长按菜单显式目标（explicitTarget）优先级最高；
- 死怪/尸体/屏外/玩家/自家宝宝不会被选为攻击目标；
- 治愈术2：castTarget 是友方玩家/自己宝宝时治对方，野生怪或玩家宝宝不可选，
  无合法友方时治自己（落点取自己脚下，不用最后鼠标位置）；
- 无合法攻击目标：0 个 castMagic、不进入 spell 动作、MP 不变；
- 桌面（?touch=0）键盘 F1 行为不变：仍按鼠标位置/原逻辑发包，不套最近怪；
- 地面技能（火墙22）不因智能逻辑改变落点；
- 全程无 JS 异常。

用法：D:/Python39/python.exe scripts/test_touch_smart_target.py
"""
from __future__ import annotations

import socket
import subprocess
import sys
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
PY310 = r"D:/Python310/python.exe"
DB = ROOT / "data" / "_tmp_touch_smart_target.db"
UA_MOBILE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
             "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 "
             "Mobile/15E148 Safari/604.1")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_ready(base: str, proc, limit: float = 30.0) -> None:
    end = __import__("time").time() + limit
    while __import__("time").time() < end:
        if proc.poll() is not None:
            raise RuntimeError("服务端提前退出")
        try:
            urllib.request.urlopen(base + "/api/status", timeout=2)
            return
        except Exception:
            __import__("time").sleep(0.2)
    raise RuntimeError("服务端启动超时")


def prepare_account(port: int):
    sys.path.insert(0, str(ROOT / "scripts"))
    from smoke_ws import WS, build_steps
    import time
    steps = build_steps(str(int(time.time()))[-5:] + "st")
    pre = WS("127.0.0.1", port, "/ws", timeout=0.5)
    for name in ("register", "login", "listCharacters", "createCharacter"):
        pre.send(steps[name]); pre.drain(16)
    pre.close()
    return steps["register"]["username"], steps["createCharacter"]["name"]


def enter_game(page, base: str, user: str, char: str, suffix: str = "") -> None:
    page.goto(base + "/" + suffix, wait_until="domcontentloaded", timeout=30000)
    page.wait_for_function("window.__conn && window.__conn.connected === true", timeout=30000)
    page.evaluate("(u) => window.__conn.send('login', {username:u, password:'smoke123'})", user)
    page.wait_for_function(
        "window.__sceneManager.current && window.__sceneManager.current.constructor.name === 'SelectCharScene'",
        timeout=25000)
    page.evaluate("() => window.__conn.send('listCharacters')")
    page.wait_for_timeout(300)
    page.evaluate("(c) => window.__conn.send('enterGame', {name:c})", char)
    page.wait_for_function(
        "window.__sceneManager.current && window.__sceneManager.current.constructor.name === 'NoticeScene'",
        timeout=15000)
    page.evaluate("(c) => window.__conn.send('noticeOk', {name:c})", char)
    page.wait_for_function(
        "window.__sceneManager.current && window.__sceneManager.current.self"
        " && Array.isArray(window.__sceneManager.current.self.items)"
        " && typeof window.__touchControls !== 'undefined'", timeout=15000)
    page.wait_for_timeout(200)


# 干净状态：只保留 self 一个实体、绑定技能、stub conn.send、镜头定在 (30,30)。
SETUP = """() => {
    const sc = window.__sceneManager.current;
    const selfEnt = sc.entities.get(sc.self.id) || sc.self;
    sc.entities.clear();
    sc.entities.set(selfEnt.id, selfEnt);
    sc.self.x = 30; sc.self.y = 30; sc.self.dir = 0;
    sc._viewX = 30; sc._viewY = 30;
    sc.mapActor._cx = 30; sc.mapActor._cy = 30;
    sc.self.skills = {
        11: {name:'雷电术', level:3, train:0, key:1},
        2:  {name:'治愈术', level:3, train:0, key:2},
        22: {name:'火墙',   level:2, train:0, key:3},
    };
    sc._selfDead = false; sc._cancelNav(true);
    sc.self._action = 'stand'; sc.self._actionAt = 0;
    sc._lastHitTime = 0;
    sc.magicTarget = null; sc.castTarget = null; sc.chaseTargetId = null;
    sc._lastMouse = {mx: 0, my: 0};
    window.__sent = []; sc.conn.send = (t, m) => window.__sent.push({t, m});
    return true;
}"""

# 往 entities 里放测试实体（extra 覆盖默认字段）。
ADD = """(list) => {
    const sc = window.__sceneManager.current;
    for (const it of list) {
        sc.entities.set(it.id, Object.assign(
            {id: it.id, type: 'monster', name: '怪' + it.id, x: it.x, y: it.y,
             hp: 50, maxHp: 50, dead: false}, it));
    }
}"""


def casts_of(sent):
    return [x["m"] for x in sent if x["t"] == "castMagic"]


def main() -> int:
    results = []
    def check(name, cond, detail=""):
        ok = bool(cond)
        results.append((name, ok, detail))
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))

    port = free_port()
    base = "http://127.0.0.1:%d" % port
    for pth in DB.parent.glob(DB.name + "*"):
        pth.unlink()
    proc = subprocess.Popen(
        [PY310, "-m", "pyserver", "--host", "127.0.0.1", "--port", str(port),
         "--db", str(DB), "--no-resource-index"],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        wait_ready(base, proc)
        user, char = prepare_account(port)
        errors = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            mobile = browser.new_context(viewport={"width": 844, "height": 390},
                                         is_mobile=True, has_touch=True, user_agent=UA_MOBILE)
            desktop = browser.new_context(viewport={"width": 1280, "height": 800})

            p = mobile.new_page()
            p.on("pageerror", lambda e: errors.append(str(e)))
            enter_game(p, base, user, char, suffix="?touch=1")

            print("\n[1] 触屏技能键：无 castTarget → 屏内最近活怪")
            p.evaluate(SETUP)
            p.evaluate(ADD, [
                {"id": 9102, "x": 32, "y": 30},   # 最近（2 格）
                {"id": 9103, "x": 30, "y": 35},   # 更远（5 格）
                {"id": 9104, "x": 80, "y": 80},   # 屏外
            ])
            p.locator("#tc-s1").click()
            s1 = p.evaluate("window.__sent.slice()")
            c1 = casts_of(s1)
            check("只发 1 个 castMagic", len(c1) == 1, str(s1))
            if c1:
                check("magicId=11 雷电", c1[0]["magicId"] == 11, str(c1[0]))
                check("targetId=最近怪 9102", c1[0]["targetId"] == 9102, str(c1[0]))
                check("落点为怪坐标 32,30",
                      c1[0]["targetX"] == 32 and c1[0]["targetY"] == 30, str(c1[0]))
            check("不发 attack/move", not any(x["t"] in ("attack", "move") for x in s1), str(s1))
            lock1 = p.evaluate("""() => { const sc = window.__sceneManager.current;
                return {chase: sc.chaseTargetId, cast: sc.castTarget}; }""")
            check("不写 chaseTargetId / castTarget",
                  lock1["chase"] is None and lock1["cast"] is None, str(lock1))

            print("\n[2] 已有有效 castTarget → 优先它（即使有更近的怪）")
            p.evaluate(SETUP)
            p.evaluate(ADD, [
                {"id": 9102, "x": 32, "y": 30},
                {"id": 9103, "x": 30, "y": 35},
            ])
            p.evaluate("() => { window.__sceneManager.current.castTarget = 9103; }")
            p.locator("#tc-s1").click()
            c2 = casts_of(p.evaluate("window.__sent.slice()"))
            check("选 castTarget 9103", len(c2) == 1 and c2[0]["targetId"] == 9103, str(c2))

            print("\n[3] 显式目标（长按菜单）优先级最高")
            p.evaluate(SETUP)
            p.evaluate(ADD, [
                {"id": 9106, "x": 31, "y": 30},   # 更近
                {"id": 9105, "x": 36, "y": 30},   # 显式指定
            ])
            p.evaluate("""() => {
                const sc = window.__sceneManager.current;
                sc._castMagic(11, sc.entities.get(9105), true);
            }""")
            c3 = casts_of(p.evaluate("window.__sent.slice()"))
            check("显式目标 9105 胜出", len(c3) == 1 and c3[0]["targetId"] == 9105, str(c3))

            print("\n[4] 死怪/尸体/屏外/玩家/自家宝宝不作为攻击目标")
            p.evaluate(SETUP)
            p.evaluate("""() => {
                const sc = window.__sceneManager.current;
                const add = (o) => sc.entities.set(o.id, Object.assign(
                    {type:'monster', name:'怪'+o.id, hp:50, maxHp:50, dead:false}, o));
                add({id:9201, x:31, y:30, dead:true});
                add({id:9202, x:31, y:31, _corpse:true});
                add({id:9203, x:31, y:32, hp:0});
                add({id:9204, x:31, y:33, type:'player', name:'玩家'});
                add({id:9205, x:31, y:34, masterId: sc.self.id});
                add({id:9206, x:80, y:80});
                add({id:9207, x:32, y:31});   // 唯一合法
            }""")
            p.locator("#tc-s1").click()
            c4 = casts_of(p.evaluate("window.__sent.slice()"))
            check("只选唯一合法怪 9207", len(c4) == 1 and c4[0]["targetId"] == 9207, str(c4))

            print("\n[5] 无合法攻击目标：零发包、不进 spell、MP 不变")
            p.evaluate(SETUP)
            p.evaluate("""() => {
                const sc = window.__sceneManager.current;
                const add = (o) => sc.entities.set(o.id, Object.assign(
                    {type:'monster', name:'怪'+o.id, hp:50, maxHp:50, dead:false}, o));
                add({id:9211, x:31, y:30, dead:true});
                add({id:9212, x:80, y:80});
                add({id:9213, x:31, y:31, type:'player', name:'玩家'});
                add({id:9214, x:31, y:32, masterId: sc.self.id});
                window.__mpBefore = sc.self.mp;
            }""")
            p.locator("#tc-s1").click()
            s5 = p.evaluate("window.__sent.slice()")
            st5 = p.evaluate("""() => { const sc = window.__sceneManager.current;
                return {action: sc.self._action, mp: sc.self.mp,
                        mpBefore: window.__mpBefore,
                        lastChat: sc.chatLines && sc.chatLines.length
                            ? sc.chatLines[sc.chatLines.length - 1].text : ''}; }""")
            check("0 个 castMagic", not any(x["t"] == "castMagic" for x in s5), str(s5))
            check("不发任何包", len(s5) == 0, str(s5))
            check("不进入 spell 动作", st5["action"] != "spell", str(st5))
            check("MP 未变化", st5["mp"] == st5["mpBefore"], str(st5))
            check("有目标提示", "没有可施法目标" in (st5["lastChat"] or ""), str(st5["lastChat"]))

            print("\n[5b] 智能攻击只选服务端施法半径 ≤8 格（屏内 9~11 格不白扣蓝）")
            # 9 格：屏内（镜头 ±11）但超过服务端半径 8 → 不选、零发包
            p.evaluate(SETUP)
            p.evaluate(ADD, [{"id": 9220, "x": 39, "y": 30}])
            p.locator("#tc-s1").click()
            s5b = p.evaluate("window.__sent.slice()")
            check("仅 9 格怪：不选中、零发包",
                  not any(x["t"] == "castMagic" for x in s5b) and len(s5b) == 0,
                  str(s5b))
            # 恰好 8 格：合法
            p.evaluate(SETUP)
            p.evaluate(ADD, [{"id": 9221, "x": 38, "y": 30}])
            p.locator("#tc-s1").click()
            c5b = casts_of(p.evaluate("window.__sent.slice()"))
            check("恰好 8 格怪：选中施法",
                  len(c5b) == 1 and c5b[0]["targetId"] == 9221, str(c5b))
            # 9 格 + 3 格：跳过超程，选近的合法怪
            p.evaluate(SETUP)
            p.evaluate(ADD, [{"id": 9222, "x": 39, "y": 30},
                             {"id": 9223, "x": 33, "y": 30}])
            p.locator("#tc-s1").click()
            c5b2 = casts_of(p.evaluate("window.__sent.slice()"))
            check("9 格超程被跳过、选 3 格怪",
                  len(c5b2) == 1 and c5b2[0]["targetId"] == 9223, str(c5b2))

            print("\n[6] 治愈术：友方玩家 / 自己宝宝 / 默认自己")
            p.evaluate(SETUP)
            p.evaluate(ADD, [{"id": 9301, "x": 32, "y": 30, "type": "player", "name": "友方"}])
            p.evaluate("""() => { const sc = window.__sceneManager.current;
                sc.castTarget = 9301; sc._castFromSlot(2, true); }""")
            c6a = casts_of(p.evaluate("window.__sent.slice()"))
            check("castTarget 友方玩家 → 治对方",
                  len(c6a) == 1 and c6a[0]["targetId"] == 9301
                  and c6a[0]["targetX"] == 32, str(c6a))

            p.evaluate(SETUP)
            p.evaluate(ADD, [{"id": 9302, "x": 30, "y": 32, "masterId": None}])
            p.evaluate("""() => { const sc = window.__sceneManager.current;
                sc.entities.get(9302).masterId = sc.self.id;
                sc.castTarget = 9302; sc._castFromSlot(2, true); }""")
            c6b = casts_of(p.evaluate("window.__sent.slice()"))
            check("castTarget 自己宝宝 → 治宝宝",
                  len(c6b) == 1 and c6b[0]["targetId"] == 9302
                  and c6b[0]["targetY"] == 32, str(c6b))

            p.evaluate(SETUP)
            p.evaluate(ADD, [{"id": 9303, "x": 31, "y": 30}])
            p.evaluate("""() => { const sc = window.__sceneManager.current;
                sc.castTarget = 9303; sc._castFromSlot(2, true); }""")
            c6c = casts_of(p.evaluate("window.__sent.slice()"))
            selfid = p.evaluate("window.__sceneManager.current.self.id")
            check("野生怪不可选 → 治自己",
                  len(c6c) == 1 and c6c[0]["targetId"] == selfid
                  and c6c[0]["targetX"] == 30 and c6c[0]["targetY"] == 30, str(c6c))

            p.evaluate(SETUP)
            p.evaluate("() => { window.__sceneManager.current._castFromSlot(2, true); }")
            c6d = casts_of(p.evaluate("window.__sent.slice()"))
            check("无目标 → 默认治自己（落点自己脚下）",
                  len(c6d) == 1 and c6d[0]["targetId"] == selfid
                  and c6d[0]["targetX"] == 30 and c6d[0]["targetY"] == 30, str(c6d))
            p.close()   # 同一账号不能两个页面同时在线：先让出移动端会话再登桌面

            print("\n[7] 桌面 ?touch=0 键盘 F1 行为不变（按鼠标位置，不套最近怪）")
            d = desktop.new_page()
            d.on("pageerror", lambda e: errors.append(str(e)))
            enter_game(d, base, user, char, suffix="?touch=0")
            d.evaluate(SETUP)
            d.evaluate(ADD, [{"id": 9401, "x": 32, "y": 30}])
            grid = d.evaluate("""() => {
                const sc = window.__sceneManager.current;
                sc._lastMouse = {mx: 400, my: 300};
                window.__sent.length = 0;
                const g = sc._gridFromXY(400, 300);
                document.dispatchEvent(new KeyboardEvent('keydown', {code:'F1'}));
                return {g, sent: window.__sent.slice(),
                        touch: sc.touch.enabled, chase: sc.chaseTargetId};
            }""")
            c7 = casts_of(grid["sent"])
            check("桌面触屏控制关闭", grid["touch"] is False, str(grid))
            check("F1 发出 1 个 castMagic", len(c7) == 1, str(grid["sent"]))
            if c7:
                check("targetId=0（原逻辑）", c7[0]["targetId"] == 0, str(c7[0]))
                check("落点仍为鼠标格子",
                      c7[0]["targetX"] == grid["g"]["tx"] and c7[0]["targetY"] == grid["g"]["ty"],
                      f'{c7[0]} vs {grid["g"]}')
                check("落点不是最近怪坐标",
                      not (c7[0]["targetX"] == 32 and c7[0]["targetY"] == 30), str(c7[0]))
            check("桌面不写 chaseTargetId", grid["chase"] is None, str(grid["chase"]))
            d.close()

            print("\n[8] 地面技能火墙22 落点不受智能逻辑影响")
            p8 = mobile.new_page()
            p8.on("pageerror", lambda e: errors.append(str(e)))
            enter_game(p8, base, user, char, suffix="?touch=1")
            p8.evaluate(SETUP)
            p8.evaluate(ADD, [{"id": 9501, "x": 32, "y": 30}])
            g8 = p8.evaluate("""() => {
                const sc = window.__sceneManager.current;
                sc._lastMouse = {mx: 400, my: 300};
                const g = sc._gridFromXY(400, 300);
                sc._castFromSlot(3, true);   // key3 = 火墙22
                return {g, sent: window.__sent.slice()};
            }""")
            c8 = casts_of(g8["sent"])
            check("火墙发出 1 个 castMagic", len(c8) == 1, str(g8["sent"]))
            if c8:
                check("magicId=22", c8[0]["magicId"] == 22, str(c8[0]))
                check("targetId=0 且落点为鼠标格子",
                      c8[0]["targetId"] == 0
                      and c8[0]["targetX"] == g8["g"]["tx"]
                      and c8[0]["targetY"] == g8["g"]["ty"], str(c8[0]))
                check("落点不是怪物坐标 32,30",
                      not (c8[0]["targetX"] == 32 and c8[0]["targetY"] == 30), str(c8[0]))
            p8.close()

            print("\n[9] 守卫 race112 弓箭手/弓箭护卫不作法术目标（用户定制：火球不打弓箭手）")
            p9 = mobile.new_page()
            p9.on("pageerror", lambda e: errors.append(str(e)))
            enter_game(p9, base, user, char, suffix="?touch=1")
            p9.evaluate(SETUP)
            p9.evaluate("""() => {
                const sc = window.__sceneManager.current;
                const add = (o) => sc.entities.set(o.id, Object.assign(
                    {type:'monster', name:'怪'+o.id, hp:2000, maxHp:2000, dead:false}, o));
                add({id:9601, x:31, y:30, race:112});   // 弓箭护卫（比奇城）
                add({id:9602, x:32, y:30, race:104});   // 祖玛弓箭手（正常怪，不在守卫集合）
            }""")
            p9.locator("#tc-s1").click()
            c9 = casts_of(p9.evaluate("window.__sent.slice()"))
            check("守卫被排除，选中正常怪 9602",
                  len(c9) == 1 and c9[0]["targetId"] == 9602, str(c9))
            check("守卫 9601 从未被选中",
                  all(c.get("targetId") != 9601 for c in c9), str(c9))
            p9.close()

            print("\n[10] 瞬息移动21 自施：触屏无鼠标悬停时落点为自己脚下")
            p10 = mobile.new_page()
            p10.on("pageerror", lambda e: errors.append(str(e)))
            enter_game(p10, base, user, char, suffix="?touch=1")
            p10.evaluate(SETUP)
            t10 = p10.evaluate("""() => {
                const sc = window.__sceneManager.current;
                sc.self.skills[21] = {name:'瞬息移动', level:3, train:0, key:4};
                sc._lastMouse = {mx:0, my:0};   // 触屏从未悬停鼠标
                sc._castMagic(21, null, true);   // 走触屏技能键同款 smart 分支
                return {sent: window.__sent.slice(), x: sc.self.x, y: sc.self.y};
            }""")
            c10 = casts_of(t10["sent"])
            check("瞬移发出 1 个 castMagic", len(c10) == 1, str(t10["sent"]))
            if c10:
                check("瞬移 magicId=21", c10[0]["magicId"] == 21, str(c10[0]))
                check("瞬移落点为自己脚下（非 (0,0) 换算格）",
                      c10[0]["targetX"] == t10["x"] and c10[0]["targetY"] == t10["y"],
                      str(c10[0]))
            p10.close()

            print("\n[11] 幽灵盾14/神圣战甲15/魔法盾31/抗拒火环8/地狱雷光24 自施：落点为自己脚下")
            p11 = mobile.new_page()
            p11.on("pageerror", lambda e: errors.append(str(e)))
            enter_game(p11, base, user, char, suffix="?touch=1")
            p11.evaluate(SETUP)
            # 基线对照（非断言，供报告引用）：旧代码对不在 SELF_MAGICS 里的
            # 技能走 _gridFromXY(_lastMouse) —— 触屏 _lastMouse=(0,0)。
            diag = p11.evaluate("""() => {
                const sc = window.__sceneManager.current;
                return {grid: sc._gridFromXY(0, 0), x: sc.self.x, y: sc.self.y};
            }""")
            print(f"  [基线对照] 改前落点 = {diag['grid']}，自身 = ({diag['x']},{diag['y']})")
            t11 = p11.evaluate("""() => {
                const sc = window.__sceneManager.current;
                const names = [[14, '幽灵盾'], [15, '神圣战甲术'], [31, '魔法盾'],
                               [8, '抗拒火环'], [24, '地狱雷光']];
                const out = [];
                for (const [mid, nm] of names) {
                    sc.self.skills[mid] = {name: nm, level: 3, train: 0, key: 0};
                    sc.self._action = 'stand'; sc.self._actionAt = 0;   // 每次重新空闲
                    window.__sent = [];
                    sc._castMagic(mid, null, true);   // 触屏技能键同款 smart 分支
                    out.push({mid, nm, sent: window.__sent.slice()});
                }
                return {out, x: sc.self.x, y: sc.self.y};
            }""")
            for case in t11["out"]:
                cs = casts_of(case["sent"])
                check(f'{case["nm"]}{case["mid"]} 发出 1 个 castMagic',
                      len(cs) == 1, str(case["sent"]))
                if cs:
                    check(f'{case["nm"]}{case["mid"]} 落点为自己脚下（非 (0,0) 换算格）',
                          cs[0]["targetX"] == t11["x"] and cs[0]["targetY"] == t11["y"]
                          and cs[0]["targetId"] == 0, str(cs[0]))
            # 触屏点怪会留下 castTarget 锁：自施技能不得被它改落点（否则 buff
            # 开在 3 格外，服务端只 buff 落点 3 格内玩家 → 自己吃不到）。
            t11b = p11.evaluate("""() => {
                const sc = window.__sceneManager.current;
                sc.entities.set(9911, {id: 9911, type: 'monster', name: '怪9911',
                                       x: 34, y: 34, hp: 50, maxHp: 50, dead: false});
                sc.castTarget = 9911;
                sc.self._action = 'stand'; sc.self._actionAt = 0;
                window.__sent = [];
                sc._castMagic(14, null, true);
                return {sent: window.__sent.slice(), x: sc.self.x, y: sc.self.y};
            }""")
            c11b = casts_of(t11b["sent"])
            check("有 castTarget 锁时幽灵盾仍落在自己脚下",
                  len(c11b) == 1 and c11b[0]["targetX"] == t11b["x"]
                  and c11b[0]["targetY"] == t11b["y"] and c11b[0]["targetId"] == 0,
                  str(c11b))
            p11.close()

            check("全程无 JS 异常", not errors, "; ".join(errors[:3]))
            browser.close()
            mobile.close(); desktop.close()
    finally:
        try:
            proc.terminate(); proc.wait(timeout=10)
        except Exception:
            proc.kill()
        for pth in DB.parent.glob(DB.name + "*"):
            try:
                pth.unlink()
            except OSError:
                pass

    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\n结果：{passed}/{len(results)} 通过")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
