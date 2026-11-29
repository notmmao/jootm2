#!/usr/bin/env python3
"""触屏「长按怪物 → 技能菜单施法」回归（Playwright，Python 3.9）。

覆盖平板用诱惑之光的核心路径：
- 触屏长按怪弹出技能菜单，列出已学的「诱惑之光」，不含自身/被动/战士面向技能；
- 点「诱惑之光」发出 castMagic{magicId:20, targetId:<怪id>, targetX/Y:<怪坐标>}；
- 无鼠标悬停时 castMagic 回退到 castTarget（触屏关键修复）；
- 短按（mousedown）仍直接攻击、桌面长按仍直接攻击（原行为不变）；
- 全程无 JS 异常。

用法：D:/Python39/python.exe scripts/test_touch_spell_menu.py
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
DB = ROOT / "data" / "_tmp_touch_spell_menu.db"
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
    steps = build_steps(str(int(time.time()))[-5:] + "sp")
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


# 注入假技能（含诱惑）+ 假怪，并 stub _actorAtScreen / conn.send，返回干净状态
SETUP = """() => {
    const sc = window.__sceneManager.current;
    const mon = {id:9101, type:'monster', name:'多钩猫', x:30, y:28, hp:90, maxHp:90, level:3, dead:false};
    sc.entities.set(mon.id, mon);
    sc.self.x = 30; sc.self.y = 30; sc.self.dir = 0;
    sc.self.skills = {
        20: {name:'诱惑之光', level:2, train:0, key:0},
        1:  {name:'火球术',   level:1, train:0, key:0},
        2:  {name:'治愈术',   level:1, train:0, key:0},   // 自身技能，不应出现
        3:  {name:'基本剑术', level:1, train:0, key:0},   // 被动，不应出现
        25: {name:'半月弯刀', level:1, train:0, key:0},   // 战士面向，不应出现
    };
    sc._selfDead = false; sc._cancelNav(true);
    sc.self._action = 'stand'; sc._lastHitTime = 0;
    sc.magicTarget = null; sc.castTarget = null; sc.chaseTargetId = null;
    sc._actorAtScreen = (mx, my, type) => (type === 'monster' ? mon : null);
    window.__sent = []; sc.conn.send = (t, m) => window.__sent.push({t, m});
    window.__mon = mon;
    return true;
}"""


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

            print("\n[1] 触屏长按怪 → 技能菜单")
            p = mobile.new_page()
            p.on("pageerror", lambda e: errors.append(str(e)))
            enter_game(p, base, user, char, suffix="?touch=1")
            p.evaluate(SETUP)
            p.evaluate("() => window.__sceneManager.current._onLongPress({x:400,y:200})")
            menu = p.evaluate("""() => {
                const m = document.getElementById('actorMenu');
                return m ? {text: m.innerText, title: m.querySelector('div') && m.querySelector('div').textContent}
                         : null;
            }""")
            check("触屏长按怪弹出菜单", menu is not None, str(menu))
            if menu:
                check("菜单标题含怪名与施法", "多钩猫" in menu["title"] and "施法" in menu["title"], str(menu["title"]))
                check("菜单含诱惑之光 Lv2", "诱惑之光 Lv2" in menu["text"], menu["text"])
                check("菜单含火球术", "火球术" in menu["text"], menu["text"])
                check("菜单不含自身/被动/战士技能",
                      all(x not in menu["text"] for x in ("治愈术", "基本剑术", "半月弯刀")), menu["text"])
                lines = [ln.strip() for ln in menu["text"].splitlines() if ln.strip()]
                ai = next((i for i, ln in enumerate(lines) if ln == "攻击"), -1)
                ti = next((i for i, ln in enumerate(lines) if ln.startswith("诱惑之光")), -1)
                check("攻击项置顶", 0 <= ai < ti, str(lines))

            print("\n[2] 点诱惑之光 → 显式目标施法包")
            p.evaluate("window.__sent.length = 0")
            clicked = p.evaluate("""() => {
                const m = document.getElementById('actorMenu');
                const rows = [...m.querySelectorAll('div')].filter(d => d.textContent.includes('诱惑之光'));
                if (!rows.length) return false;
                rows[0].click();
                return true;
            }""")
            check("点到诱惑之光菜单项", clicked is True)
            sent = p.evaluate("window.__sent.slice()")
            casts = [x["m"] for x in sent if x["t"] == "castMagic"]
            check("发出 castMagic 包", len(casts) == 1, str(sent))
            if casts:
                c = casts[0]
                check("magicId=20 诱惑之光", c["magicId"] == 20, str(c))
                check("targetId 为锁定怪 id", c["targetId"] == 9101, str(c))
                check("落点 targetX/Y 为怪坐标", c["targetX"] == 30 and c["targetY"] == 28, str(c))
            check("菜单点选后关闭", p.evaluate("!document.getElementById('actorMenu')"))

            print("\n[3] castTarget 回退：无悬停目标也能施法")
            p.evaluate(SETUP)
            p.evaluate("""() => {
                const sc = window.__sceneManager.current;
                sc.castTarget = 9101;   // 触屏长按锁定的怪
                sc.magicTarget = null;  // 触屏无鼠标悬停
                window.__sent.length = 0;
                sc._castMagic(20);
            }""")
            sent2 = p.evaluate("window.__sent.slice()")
            casts2 = [x["m"] for x in sent2 if x["t"] == "castMagic"]
            check("回退到 castTarget 发包", len(casts2) == 1, str(sent2))
            if casts2:
                check("回退包 targetId 正确", casts2[0]["targetId"] == 9101, str(casts2[0]))

            print("\n[4] 短按仍直接攻击（原行为不变）")
            p.evaluate(SETUP)
            p.evaluate("""() => {
                const sc = window.__sceneManager.current;
                window.__mon.y = 30;   // 挪到相邻格，才满足直接攻击的 1 格条件
                sc._tryAttack = (id) => window.__sent.push({t:'attack', m:{targetId:id}});
                sc._onMouseDown({button:0, clientX:400, clientY:200, preventDefault(){}, shiftKey:false});
            }""")
            sent3 = p.evaluate("window.__sent.slice()")
            check("短按发出 attack（非菜单）", any(x["t"] == "attack" for x in sent3), str(sent3))
            check("短按不弹菜单", p.evaluate("!document.getElementById('actorMenu')"))
            p.close()

            print("\n[5] 桌面长按怪仍直接攻击（不受影响）")
            d = desktop.new_page()
            d.on("pageerror", lambda e: errors.append(str(e)))
            enter_game(d, base, user, char, suffix="?touch=0")
            d.evaluate(SETUP)
            dres = d.evaluate("""() => {
                const sc = window.__sceneManager.current;
                window.__mon.y = 30;   // 相邻格
                let attacked = false;
                sc._tryAttack = () => { attacked = true; };
                sc._onLongPress({x:400, y:200});
                return {attacked, menu: !!document.getElementById('actorMenu'),
                        touchEnabled: sc.touch.enabled};
            }""")
            check("桌面端触屏控制关闭", dres["touchEnabled"] is False, str(dres))
            check("桌面长按怪直接攻击", dres["attacked"] is True, str(dres))
            check("桌面长按不弹技能菜单", dres["menu"] is False, str(dres))
            d.close()

            check("全程无 JS 异常", not errors, "; ".join(errors[:3]))
            browser.close()
            mobile.close(); desktop.close()
    finally:
        try:
            proc.terminate(); proc.wait(timeout=10)
        except Exception:
            proc.kill()

    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\n结果：{passed}/{len(results)} 通过")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
