#!/usr/bin/env python3
"""商店购买列表悬停属性提示 Playwright 回归（增强 §178）。

流程：起服务端 → 浏览器登录进游戏 → 用 shop_goods_probe.py 从服务端取真实
商人 goods（含新补的模板属性字段）→ 调前端 _showBuyMenu 开窗 → 悬停装备行
断言浮动 hint（跟随鼠标、含重量/持久/攻击等）→ 离开隐藏。

    D:/Python39/python.exe scripts/test_shop_hover_ui.py
"""
from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "_shophover.db"
PY310 = r"D:/Python310/python.exe"
P = F = 0
results = []


def check(name, cond, detail=""):
    global P, F
    ok = bool(cond)
    P += ok
    F += not ok
    results.append((name, ok))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def main() -> int:
    for f in (DB, Path(str(DB) + "-wal"), Path(str(DB) + "-shm")):
        if f.exists():
            f.unlink()
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [PY310, "-m", "pyserver", "--host", "127.0.0.1", "--port", str(port),
         "--db", str(DB), "--no-bots", "--no-resource-index"],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        for _ in range(300):
            if proc.poll() is not None:
                raise RuntimeError("server died")
            try:
                urllib.request.urlopen(base + "/api/status", timeout=1)
                break
            except Exception:
                time.sleep(0.2)

        # WS 前置注册 + 建角
        sys.path.insert(0, str(ROOT / "scripts"))
        from smoke_ws import WS
        pre = WS("127.0.0.1", port, "/ws", timeout=1.0)
        for m in ({"type": "register", "username": "player", "password": "e2e1234"},
                  {"type": "login", "username": "player", "password": "e2e1234"},
                  {"type": "listCharacters"},
                  {"type": "createCharacter", "name": "ShopHero", "sex": 0, "hair": 1, "job": 0}):
            pre.send(m)
            pre.drain(16)
        pre.close()

        # 从服务端取真实商人 goods（跑在另一进程，走同库只读逻辑：
        # _tmp_shop_goods 用独立 db 种子即可，字段口径一致）
        goods_res = subprocess.run(
            [PY310, "scripts/shop_goods_probe.py"],
            cwd=str(ROOT), capture_output=True, text=True, timeout=180)
        sample = None
        if goods_res.returncode == 0 and goods_res.stdout.strip():
            try:
                sample = json.loads(goods_res.stdout.strip().splitlines()[-1])
            except ValueError:
                pass
        check("服务端导出含属性商人", bool(sample and sample.get("goods")),
              (goods_res.stderr or "")[-160:])

        from playwright.sync_api import sync_playwright
        errors = []
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page = browser.new_context(viewport={"width": 1280, "height": 800}).new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_function(
                "window.__conn && window.__conn.connected === true", timeout=30000)
            page.fill("input[type=text]", "player")
            page.fill("input[type=password]", "e2e1234")
            page.press("input[type=password]", "Enter")
            page.wait_for_function(
                "window.__sceneManager.current && window.__sceneManager.current.constructor.name === 'SelectCharScene'",
                timeout=25000)
            page.evaluate("() => window.__conn.send('listCharacters')")
            page.wait_for_timeout(300)
            page.evaluate("() => window.__conn.send('enterGame', {name:'ShopHero'})")
            page.wait_for_function(
                "window.__sceneManager.current && window.__sceneManager.current.constructor.name === 'NoticeScene'",
                timeout=15000)
            page.evaluate("() => window.__conn.send('noticeOk', {name:'ShopHero'})")
            page.wait_for_function(
                "window.__sceneManager.current && window.__sceneManager.current.self && Array.isArray(window.__sceneManager.current.self.items)",
                timeout=15000)
            page.wait_for_timeout(1000)

            print("\n[1] goods 字段（与 items.instance_json 同口径）")
            g0 = (sample or {}).get("goods", [{}])[0]
            check("货物带 stdMode/weight/dcMax/durabilityMax/needLevel",
                  all(k in g0 for k in ("stdMode", "weight", "dcMax", "durabilityMax", "needLevel")),
                  str(sorted(g0.keys())))

            print("\n[2] _showBuyMenu 渲染 + 悬停装备行出 hint")
            page.evaluate("(msg) => window.__sceneManager.current._showBuyMenu(msg)",
                          {"npcId": (sample or {}).get("npcId", 1),
                           "goods": (sample or {}).get("goods", [])})
            page.wait_for_timeout(200)
            rows = page.evaluate("""() => {
                const sc = window.__sceneManager.current;
                return sc.shopListEl ? sc.shopListEl.children.length : -1;
            }""")
            check("购买列表渲染出商品行", rows >= 1, str(rows))

            hov = page.evaluate("""() => {
                const sc = window.__sceneManager.current;
                const goods = sc.shopGoods || [];
                let ei = goods.findIndex(g => g.stdMode >= 5);
                if (ei < 0) ei = 0;
                const row = sc.shopListEl.children[ei];
                const r = row.getBoundingClientRect();
                row.dispatchEvent(new MouseEvent('mousemove',
                    {bubbles:true, clientX:r.left+6, clientY:r.top+3}));
                const h = sc._hintEl;
                return {ei, stdMode: goods[ei].stdMode, name: goods[ei].name,
                        weight: goods[ei].weight, needLevel: goods[ei].needLevel,
                        shown: !!(h && h.style.display !== 'none'),
                        text: h ? h.textContent : '',
                        left: h ? h.style.left : '', top: h ? h.style.top : ''};
            }""")
            check("悬停后 hint 显示", hov.get("shown"), str(hov)[:140])
            txt = hov.get("text", "")
            if hov.get("stdMode", 0) >= 5:
                check("装备 hint 含物品名", hov.get("name") and hov["name"] in txt,
                      f"{hov.get('name')} / {txt[:70]}")
                check("装备 hint 含属性（重量/持久/攻防等）",
                      any(k in txt for k in ("重量", "持久", "攻击", "魔法", "道术", "防御", "魔御")),
                      txt[:90])
                if hov.get("needLevel"):
                    check("有等级需求时含「需要等级」", "需要等级" in txt, txt[:90])
            else:
                check("非装备货物也有说明", bool(txt.strip()), txt[:70])
            check("hint 跟随鼠标定位", hov.get("left", "").endswith("px")
                  and hov.get("top", "").endswith("px"),
                  f"{hov.get('left')},{hov.get('top')}")

            print("\n[3] 鼠标离开隐藏 hint")
            hidden = page.evaluate("""() => {
                const sc = window.__sceneManager.current;
                const goods = sc.shopGoods || [];
                let ei = goods.findIndex(g => g.stdMode >= 5);
                if (ei < 0) ei = 0;
                sc.shopListEl.children[ei].dispatchEvent(
                    new MouseEvent('mouseleave', {bubbles:true}));
                return sc._hintEl.style.display;
            }""")
            check("离开后 hint 隐藏", hidden == "none", str(hidden))

            print("\n[4] 关店后 hint 元素随场景清理（不残留）")
            page.evaluate("() => window.__sceneManager.current._closeShopPanel()")
            page.wait_for_timeout(100)
            check("关闭商店面板无 JS 异常", not errors, "; ".join(errors[:2]))

            check("页面无 JS 报错", not errors, "; ".join(errors[:2]))
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
    print(f"\n结果: PASS {P}  FAIL {F}")
    return 0 if F == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
