#!/usr/bin/env python3
"""移动触屏控制栏外移回归（Playwright，Python 3.9）。

覆盖：
- 横屏：左右侧栏固定在舞台两侧，任何常驻控件与游戏舞台零交叠；
- 竖屏：上下控制栏，控件不压画面；横竖切换后按钮正确回收、无残留；
- 尺寸矩阵：844×390 / 1280×390 / 1180×820 / 390×844 / 320×568；
- 舞台保持 4:3，back buffer 800×600，地图视口 800×445；
- 在按钮上拖动不触发黑边亮度/音量手势；空白侧栏拖动仍可用；
- 截图存 data/touch-rails-*.png（不提交）。

用法：D:/Python39/python.exe scripts/test_touch_rails.py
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
DB = ROOT / "data" / "_tmp_touch_rails.db"
SHOT_DIR = ROOT / "data"
UA_MOBILE = ("Mozilla/5.0 (Linux; Android 14; Pixel 8) "
             "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36")

SIZES = [
    ("landscape", 844, 390),
    ("wide", 1280, 390),
    ("tablet", 1180, 820),
    ("portrait", 390, 844),
    ("small-portrait", 320, 568),
]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_ready(base: str, proc, limit: float = 30.0) -> None:
    end = time.time() + limit
    while time.time() < end:
        if proc.poll() is not None:
            raise RuntimeError("服务端提前退出")
        try:
            urllib.request.urlopen(base + "/api/status", timeout=2)
            return
        except Exception:
            time.sleep(0.2)
    raise RuntimeError("服务端启动超时")


def prepare_account(port: int):
    sys.path.insert(0, str(ROOT / "scripts"))
    from smoke_ws import WS, build_steps
    steps = build_steps(str(int(time.time()))[-5:] + "r")
    pre = WS("127.0.0.1", port, "/ws", timeout=0.5)
    for name in ("register", "login", "listCharacters", "createCharacter"):
        pre.send(steps[name])
        pre.drain(16)
    pre.close()
    return steps["register"]["username"], steps["createCharacter"]["name"]


def enter_game(page, base: str, user: str, char: str) -> None:
    page.goto(base + "/", wait_until="domcontentloaded", timeout=30000)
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
    page.wait_for_timeout(300)


def geometry(page):
    return page.evaluate("""() => {
        const st = document.getElementById('stage').getBoundingClientRect();
        const sc = window.__sceneManager.current;
        const vis = [...document.querySelectorAll(
            '#touch-ui button, #touch-stick, #touch-move-zone')]
            .filter(el => { const r = el.getBoundingClientRect(); return r.width > 1 && r.height > 1; });
        const rects = vis.map(el => {
            const r = el.getBoundingClientRect();
            return { id: el.id || el.className, left: r.left, top: r.top, right: r.right, bottom: r.bottom };
        });
        const inter = rects.filter(o =>
            !(o.right <= st.left || o.left >= st.right || o.bottom <= st.top || o.top >= st.bottom));
        const leftRail = document.getElementById('touch-rail-left');
        const rightRail = document.getElementById('touch-rail-right');
        const barTop = document.getElementById('touch-bar-top');
        const barBottom = document.getElementById('touch-bar-bottom');
        return {
            stage: { left: st.left, top: st.top, right: st.right, bottom: st.bottom,
                     width: st.width, height: st.height },
            ratio: st.width / st.height,
            backW: window.__presenter.backCtx.canvas.width,
            backH: window.__presenter.backCtx.canvas.height,
            viewW: sc.mapActor.viewW, viewH: sc.mapActor.viewH,
            rects, inter,
            leftShown: leftRail.getBoundingClientRect().width > 1,
            rightShown: rightRail.getBoundingClientRect().width > 1,
            topShown: barTop.getBoundingClientRect().height > 1,
            bottomShown: barBottom.getBoundingClientRect().height > 1,
            leftRailRight: leftRail.getBoundingClientRect().right,
            rightRailLeft: rightRail.getBoundingClientRect().left,
        };
    }""")


# 在侧栏中找一个空白点：离舞台 >=30px（黑边手势门槛 24），且不在任何按钮上。
FIND_BLANK = """(side) => {
    const st = document.getElementById('stage').getBoundingClientRect();
    const rail = document.getElementById(side === 'left' ? 'touch-rail-left' : 'touch-rail-right');
    if (!rail) return null;
    const rr = rail.getBoundingClientRect();
    for (let dx = 0; dx <= rr.width; dx += 4) {
        const x = side === 'left' ? st.left - 30 - dx : st.right + 30 + dx;
        if (x < rr.left || x > rr.right) continue;
        for (let y = st.top + 20; y <= st.bottom - 20; y += 12) {
            const el = document.elementFromPoint(x, y);
            if (el && !el.closest('button')) return { x, y };
        }
    }
    return null;
}"""

TOUCH_START = """([x, y, id]) => {
    const el = document.elementFromPoint(x, y) || document.body;
    window.__touchEl = el;
    const t = new Touch({ identifier: id, target: el, clientX: x, clientY: y,
                          pageX: x, pageY: y, screenX: x, screenY: y, force: 1 });
    el.dispatchEvent(new TouchEvent('touchstart', { bubbles: true, cancelable: true,
        touches: [t], targetTouches: [t], changedTouches: [t] }));
}"""

TOUCH_MOVE = """([x, y, id]) => {
    const el = window.__touchEl || document.body;
    const t = new Touch({ identifier: id, target: el, clientX: x, clientY: y,
                          pageX: x, pageY: y, screenX: x, screenY: y, force: 1 });
    document.dispatchEvent(new TouchEvent('touchmove', { bubbles: true, cancelable: true,
        touches: [t], targetTouches: [t], changedTouches: [t] }));
}"""

TOUCH_END = """([x, y, id]) => {
    const el = window.__touchEl || document.body;
    const t = new Touch({ identifier: id, target: el, clientX: x, clientY: y,
                          pageX: x, pageY: y, screenX: x, screenY: y, force: 1 });
    document.dispatchEvent(new TouchEvent('touchend', { bubbles: true, cancelable: true,
        touches: [], targetTouches: [], changedTouches: [t] }));
}"""


def main() -> int:
    results = []

    def check(name, cond, detail=""):
        ok = bool(cond)
        results.append((name, ok, detail))
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))

    port = free_port()
    base = "http://127.0.0.1:%d" % port
    for p in DB.parent.glob(DB.name + "*"):
        p.unlink()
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
            ctx = browser.new_context(viewport={"width": 844, "height": 390},
                                      is_mobile=True, has_touch=True, user_agent=UA_MOBILE)
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            enter_game(page, base, user, char)

            print("\n[1] 尺寸矩阵：控件全部在舞台外，舞台保持 4:3")
            for name, w, h in SIZES:
                page.set_viewport_size({"width": w, "height": h})
                page.wait_for_timeout(350)
                g = geometry(page)
                check(f"{w}×{h} 无控件压画面", not g["inter"],
                      str(g["inter"])[:200])
                check(f"{w}×{h} 舞台 4:3", abs(g["ratio"] - 4 / 3) < 0.02, f"{g['ratio']:.4f}")
                check(f"{w}×{h} back buffer 800×600",
                      g["backW"] == 800 and g["backH"] == 600,
                      f"{g['backW']}×{g['backH']}")
                check(f"{w}×{h} 地图视口 800×445",
                      g["viewW"] == 800 and g["viewH"] == 445,
                      f"{g['viewW']}×{g['viewH']}")
                portrait = h >= w * 1.15
                if portrait:
                    check(f"{w}×{h} 竖屏上下栏",
                          g["topShown"] and g["bottomShown"]
                          and not g["leftShown"] and not g["rightShown"],
                          str({k: g[k] for k in ("leftShown", "rightShown", "topShown", "bottomShown")}))
                else:
                    check(f"{w}×{h} 横屏左右栏",
                          g["leftShown"] and g["rightShown"]
                          and not g["topShown"] and not g["bottomShown"],
                          str({k: g[k] for k in ("leftShown", "rightShown", "topShown", "bottomShown")}))
                    check(f"{w}×{h} 侧栏贴舞台两缘",
                          g["leftRailRight"] <= g["stage"]["left"] + 0.5
                          and g["rightRailLeft"] >= g["stage"]["right"] - 0.5,
                          f"leftRail.right={g['leftRailRight']:.1f} "
                          f"stage.left={g['stage']['left']:.1f} "
                          f"rightRail.left={g['rightRailLeft']:.1f} "
                          f"stage.right={g['stage']['right']:.1f}")
                page.screenshot(path=str(SHOT_DIR / f"touch-rails-{name}.png"))

            print("\n[2] 横竖切换：按钮回收、无残留")
            page.set_viewport_size({"width": 844, "height": 390})
            page.wait_for_timeout(300)
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(300)
            page.set_viewport_size({"width": 844, "height": 390})
            page.wait_for_timeout(300)
            g = geometry(page)
            ids = [r["id"] for r in g["rects"]]
            check("切回横屏无控件压画面", not g["inter"], str(g["inter"])[:200])
            check("左栏恢复拾取/快捷栏/摇杆",
                  any("tc-pick" in i for i in ids)
                  and all(any("tc-q%d" % n in i for i in ids) for n in range(1, 7))
                  and any("touch-stick" in i for i in ids), str(ids))
            check("右栏恢复技能/攻击",
                  any("tc-s1" in i for i in ids) and any("tc-attack" in i for i in ids), str(ids))
            # 重复调用 layout 不产生重复节点
            n = page.evaluate("document.querySelectorAll('#touch-ui').length")
            check("只有一个 #touch-ui 根节点", n == 1, str(n))

            print("\n[2b] 技能键名映射与「更多」展开 4-6")
            # 走真实 stats 消息路径（服务端改键后就是下发 skills），验证刷新钩子已接线
            page.evaluate("""() => {
                const sc = window.__sceneManager.current;
                sc.onMessage('stats', {id: sc.self.id, skills: {
                    1: {name: '火球术', key: 1, level: 1},
                    11: {name: '雷电术', key: 2, level: 1},
                    2: {name: '治愈术', key: 3, level: 1},
                    31: {name: '魔法盾', key: 4, level: 1},
                }});
            }""")
            labels = page.evaluate("""() => [1,2,3,4,5,6].map(
                n => document.getElementById('tc-s' + n).innerText)""")
            check("技能 1-4 显示绑定短名（≤2 字）",
                  labels == ["火球", "雷电", "治愈", "魔盾", "技5", "技6"], str(labels))
            check("未绑定槽显示技N", labels[4] == "技5" and labels[5] == "技6", str(labels))

            page.locator("#tc-more").click()
            check("更多展开技能 4-6",
                  all(page.locator(f"#tc-s{i}").is_visible() for i in (4, 5, 6)))
            for name, w, h in (("landscape", 844, 390), ("portrait", 390, 844),
                               ("small-portrait", 320, 568)):
                page.set_viewport_size({"width": w, "height": h})
                page.wait_for_timeout(300)
                g = geometry(page)
                check(f"展开态 {w}×{h} 无控件压画面", not g["inter"], str(g["inter"])[:200])
                check(f"展开态 {w}×{h} 六技能都可见",
                      all(page.locator(f"#tc-s{i}").is_visible() for i in range(1, 7)))
                page.screenshot(path=str(SHOT_DIR / f"touch-rails-expanded-{name}.png"))
            page.set_viewport_size({"width": 844, "height": 390})
            page.wait_for_timeout(250)
            page.locator("#tc-more").click()
            check("再点更多收回 4-6、1-3 仍显示",
                  not page.locator("#tc-s4").is_visible()
                  and page.locator("#tc-s3").is_visible())

            print("\n[3] 按钮上拖动不触发黑边手势")
            pot = page.locator("#tc-q1").bounding_box()
            px, py = pot["x"] + pot["width"] / 2, pot["y"] + pot["height"] / 2
            before = page.evaluate("() => ({v: window.__sound.status().volume, "
                                   "b: window.__sound.status().bgmVolume})")
            page.evaluate(TOUCH_START, [px, py, 11])
            page.evaluate(TOUCH_MOVE, [px, py - 70, 11])
            page.evaluate(TOUCH_MOVE, [px, py - 140, 11])
            mid = page.evaluate("() => window.__edgeGesture.state()")
            page.evaluate(TOUCH_END, [px, py - 140, 11])
            after = page.evaluate("() => ({v: window.__sound.status().volume, "
                                  "b: window.__sound.status().bgmVolume})")
            check("快捷栏键拖动不启动黑边手势", mid["active"] is False, str(mid))
            check("音量/BGM 未被快捷栏键拖动改变",
                  before["v"] == after["v"] and before["b"] == after["b"],
                  f"{before} -> {after}")

            atk = page.locator("#tc-attack").bounding_box()
            ax, ay = atk["x"] + atk["width"] / 2, atk["y"] + atk["height"] / 2
            page.evaluate(TOUCH_START, [ax, ay, 12])
            page.evaluate(TOUCH_MOVE, [ax, ay - 60, 12])
            state = page.evaluate("() => window.__edgeGesture.state()")
            page.evaluate(TOUCH_END, [ax, ay - 60, 12])
            check("攻击键拖动不启动黑边手势", state["active"] is False, str(state))

            print("\n[4] 空白侧栏拖动仍可调音量")
            blank = page.evaluate(FIND_BLANK, "right")
            check("右侧栏存在空白触摸区", blank is not None, str(blank))
            if blank:
                v0 = page.evaluate("window.__sound.status().volume")
                page.evaluate(TOUCH_START, [blank["x"], blank["y"], 13])
                page.evaluate(TOUCH_MOVE, [blank["x"], blank["y"] + 60, 13])
                act = page.evaluate("() => window.__edgeGesture.state()")
                v1 = page.evaluate("window.__sound.status().volume")
                page.evaluate(TOUCH_END, [blank["x"], blank["y"] + 60, 13])
                check("空白侧栏启动音量手势", act["active"] is True and act["side"] == "volume", str(act))
                check("空白侧栏拖动改变音量", v1 != v0, f"{v0} -> {v1}")

            check("全程无 JS 异常", not errors, "; ".join(errors[:3]))
            ctx.close()
            browser.close()
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:
            proc.kill()

    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\n结果：{passed}/{len(results)} 通过")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
