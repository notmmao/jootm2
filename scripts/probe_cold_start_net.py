"""公网冷启动验证（2026-11-26 §176 修复后）。

全新 browser context（冷缓存/无 OPFS）打开 https://mir2.notmmao.com，
走「登录 → 选角 → 进游戏 → 走几步」，抓所有响应头断言：

A. 不存在「无 Range 的 .wil 整文件 200」——分段压缩预取的硬判据
B. 所有 .wil 的 206 都带 X-Jootm2-Gzip（压缩生效）
C. mmap.wil 无整文件预取（价值闸门）
D. 预取分段确实发生（同 URL 多个连续 1MB 段）
E. 总下载量（对比 HAR 基线 265MB）
F. 无 JS 报错、进游戏成功

用法：D:/Python39/python.exe scripts/probe_cold_start_net.py [--base URL]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import collections
from pathlib import Path

from playwright.sync_api import sync_playwright

DEFAULT_BASE = "https://mir2.notmmao.com"
USER = "netprobe1126"
PWD = "probe123"
CHAR = "NetHero"

results: list[tuple[str, bool, str]] = []


def check(name, cond, detail=""):
    ok = bool(cond)
    results.append((name, ok, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=DEFAULT_BASE)
    ap.add_argument("--warm-wait", type=int, default=90,
                    help="登录后等后台预取的秒数")
    ap.add_argument("--keep", type=int, default=0,
                    help="进游戏后再停留秒数（观察预取让路）")
    args = ap.parse_args()
    base = args.base

    recs = []          # 每条响应
    errors = []        # 页面 JS 错误
    req_start = {}     # request id -> started_at (perf)

    def on_response(resp):
        try:
            req = resp.request
            hdrs = req.headers or {}
            rh = resp.headers or {}
            cr = rh.get("content-range", "")
            m = re.match(r"bytes (\d+)-(\d+)/(\d+)", cr)
            recs.append({
                "url": resp.url,
                "path": re.sub(r"^https?://[^/]+", "", resp.url).split("?")[0],
                "status": resp.status,
                "range": hdrs.get("range", ""),
                "req_gzip": hdrs.get("x-jootm2-gzip", ""),
                "resp_gzip": rh.get("x-jootm2-gzip", ""),
                "cl": int(rh.get("content-length", "0") or 0),
                "ce": rh.get("content-encoding", ""),
                "seg": (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None,
                "t_wall": time.time(),
            })
        except Exception as e:            # 探针自身绝不能影响页面
            errors.append("probe:" + str(e))

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        ctx = browser.new_context(viewport={"width": 1280, "height": 800})
        page = ctx.new_page()
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("response", on_response)
        t0 = time.time()

        def scene():
            try:
                return page.evaluate(
                    "() => window.__sceneManager && window.__sceneManager.current "
                    "&& window.__sceneManager.current.constructor.name")
            except Exception:
                return None

        print(f"[1] 打开 {base}")
        page.goto(base + "/", wait_until="domcontentloaded", timeout=120000)
        page.wait_for_function("window.__conn && window.__conn.connected === true",
                               timeout=120000)
        try:
            page.wait_for_function(
                f"() => window.__sceneManager && window.__sceneManager.current "
                f"&& window.__sceneManager.current.constructor.name === 'LoginScene'",
                timeout=90000)
            check("1 登录界面到达", True, f"{time.time()-t0:.1f}s")
        except Exception as e:
            check("1 登录界面到达", False, f"{scene()} {e}"[:160])

        page.wait_for_selector("input[type=text]", timeout=60000)

        # ---- 登录（不存在则先注册） ----
        page.fill("input[type=text]", USER)
        page.fill("input[type=password]", PWD)
        page.press("input[type=password]", "Enter")
        got_select = False
        for _ in range(40):
            time.sleep(0.5)
            if scene() == "SelectCharScene":
                got_select = True
                break
        if not got_select:
            print(f"[1b] 登录未进选角（scene={scene()}）——账号应由 probe_setup_account.py 预建")
        check("2 进入选角界面", got_select, f"scene={scene()} t={time.time()-t0:.1f}s")

        in_game = False
        if got_select:
            time.sleep(2.0)   # 等角色列表/按钮渲染

            def hot(i):
                return page.evaluate("""(idx) => {
                    const cur = window.__sceneManager.current;
                    if (!cur || cur.constructor.name !== 'SelectCharScene' || !cur.root) return null;
                    const hots = [...cur.root.children].filter(
                        el => el.style && el.style.cursor === 'pointer');
                    const el = hots[idx];
                    if (!el) return null;
                    const r = el.getBoundingClientRect();
                    return {x: r.left + r.width/2, y: r.top + r.height/2, n: hots.length};
                }""", i)

            sel = hot(0)   # 选角色1 = NetHero
            if sel:
                page.mouse.click(sel["x"], sel["y"])
                time.sleep(1.5)
            st_ = hot(2)   # 开始（_buildButtons index 2）
            print("[2] 选角/开始热区:", sel, st_)
            if st_:
                page.mouse.click(st_["x"], st_["y"])

            for _ in range(160):
                time.sleep(0.5)
                cur = scene()
                if cur == "NoticeScene":
                    # 登录公告「确定」img（cursor:pointer）→ noticeOk 才进 PlayScene
                    page.evaluate("""() => {
                        const c = window.__sceneManager.current;
                        if (!c || c.constructor.name !== 'NoticeScene' || !c.root) return;
                        const ok = [...c.root.querySelectorAll('img')]
                            .find(el => el.style.cursor === 'pointer');
                        if (ok) ok.click();
                    }""")
                if cur == "PlayScene":
                    in_game = True
                    break
            check("3 进入游戏（PlayScene）", in_game, f"scene={scene()} t={time.time()-t0:.1f}s")

            if in_game:
                # 走几步：方向键移动，制造真实纹理需求
                for _ in range(12):
                    page.keyboard.press("ArrowRight")
                    time.sleep(0.25)
                for _ in range(8):
                    page.keyboard.press("ArrowUp")
                    time.sleep(0.25)
                print(f"[3] 走动完成 t={time.time()-t0:.1f}s")

        # ---- 等后台预取跑起来 ----
        print(f"[4] 等待后台预取 {args.warm_wait}s")
        time.sleep(args.warm_wait)
        try:
            st = page.evaluate("() => window.__opfs && window.__opfs()")
            sched = page.evaluate("() => window.__scheduler && window.__scheduler.stats()")
            print("[4] __opfs:", json.dumps(st, ensure_ascii=False))
            print("[4] scheduler:", json.dumps({k: sched.get(k) for k in
                  ("totalRequests", "opfsHits", "cacheHits", "bytesDown",
                   "bytesPlain", "gzip", "gzipSaved")}, ensure_ascii=False))
        except Exception as e:
            check("4 调试接口可用", False, str(e)[:120])
        if args.keep:
            time.sleep(args.keep)

        # ---- 收尾快照 ----
        try:
            st2 = page.evaluate("() => window.__opfs && window.__opfs()")
            sched2 = page.evaluate("() => window.__scheduler && window.__scheduler.stats()")
        except Exception:
            st2, sched2 = {}, {}

        if st2:
            print("[5] 最终 __opfs:", json.dumps(st2, ensure_ascii=False))
        if sched2:
            print("[5] 最终 scheduler:", json.dumps({k: sched2.get(k) for k in
                  ("totalRequests", "opfsHits", "cacheHits", "bytesDown", "bytesPlain")}))

        _analyze(recs, t0, st2, sched2)
        check("Z 无页面 JS 报错", not errors, "; ".join(errors[:2])[:180])
        browser.close()

    total = len(results)
    passed = sum(1 for _, ok, _ in results if ok)
    print(f"\n结论: {passed}/{total} 通过")
    return 0 if passed == total else 1


def _analyze(recs, t0, st2, sched2):
    print("\n=== 网络流量分析 ===")
    # 排除 data: URI
    recs = [r for r in recs if not r["url"].startswith("data:")]
    total = sum(r["cl"] for r in recs)
    print(f"请求数 {len(recs)}，响应头声明总字节 {total/1024/1024:.1f}MB")

    # A) 无 Range 的 .wil 200
    full_wil = [r for r in recs
                if r["path"].lower().endswith(".wil") and not r["range"]
                and r["status"] in (200, 206)]
    check("A 无「整文件裸 GET .wil」（预取已分段）", not full_wil,
          f"{len(full_wil)} 个" + (f" 例:{full_wil[0]['path']}" if full_wil else ""))

    # B) 206 压缩覆盖
    wil206 = [r for r in recs if r["path"].lower().endswith(".wil") and r["status"] == 206]
    gz = [r for r in wil206 if r["resp_gzip"] == "1"]
    check("B WIL 分片全部 gzip 压缩", len(wil206) > 0 and len(gz) == len(wil206),
          f"{len(gz)}/{len(wil206)}")
    wire = sum(r["cl"] for r in gz)
    raw = sum(e - s + 1 for r in gz for (s, e, _t) in [r["seg"]] if r["seg"])
    print(f"    压缩分片：线上 {wire/1024/1024:.1f}MB → 解压 {raw/1024/1024:.1f}MB "
          f"({raw/max(wire,1):.2f}x)")

    # C) mmap 闸门
    mmap = [r for r in recs if "mmap.wil" in r["path"].lower()]
    mmap_big = [r for r in mmap if r["cl"] > 2 << 20]
    check("C mmap.wil 无整文件预取", not mmap_big,
          f"{len(mmap)} 次请求，最大 {max([r['cl'] for r in mmap] or [0])/1024:.0f}KB")

    # D) 分段预取确实发生（同 URL >=3 个 1MB 级段）
    by_file = collections.defaultdict(list)
    for r in wil206:
        if r["seg"]:
            by_file[r["path"]].append(r["seg"])
    prefetched = []
    for p, segs in by_file.items():
        big = [s for s in segs if (s[1] - s[0] + 1) >= 900_000]
        if len(big) >= 3:
            prefetched.append((p, len(big), sum(s[1]-s[0]+1 for s in big)))
    check("D 分段压缩预取发生（≥3 个大段的文件）", len(prefetched) > 0,
          "; ".join(f"{Path(p).name}×{n}" for p, n, _ in prefetched[:5]))
    for p, n, b in prefetched:
        print(f"    {Path(p).name}: {n} 段 ≈{b/1024/1024:.1f}MB 原始")

    # E) 总下载量 vs HAR 基线
    print(f"    会话累计（响应头）{total/1024/1024:.1f}MB —— HAR 基线 265MB")

    # 音频
    aud = collections.Counter()
    for r in recs:
        if "/Audio/" in r["path"]:
            aud[r["status"]] += 1
        if "/Wav/" in r["path"]:
            aud["wav_" + str(r["status"])] += 1
    print(f"    音频请求状态分布: {dict(aud)}")
    wav_bytes = sum(r["cl"] for r in recs if "/Wav/" in r["path"])
    mp3_bytes = sum(r["cl"] for r in recs if "/Audio/" in r["path"] and r["status"] == 200)
    print(f"    WAV {wav_bytes/1024/1024:.1f}MB / MP3 {mp3_bytes/1024/1024:.1f}MB")

    # 其他 404
    bad = collections.Counter(r["path"] for r in recs if r["status"] >= 400)
    non_a = {p: c for p, c in bad.items() if "/Audio/" not in p}
    if non_a:
        print(f"    非音频 4xx: {non_a}")

    # 时序：各阶段首字节
    print("    阶段流量分布:")
    buckets = collections.Counter()
    for r in recs:
        buckets[int((r["t_wall"] - t0) // 15) * 15] += r["cl"]
    for k in sorted(buckets):
        print(f"      {k:4d}s+ {buckets[k]/1024/1024:7.2f}MB")


if __name__ == "__main__":
    sys.exit(main())
