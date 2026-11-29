"""断点续传专项回归（D:/Python39 Playwright）。

前置：服务端已在 127.0.0.1:8098 运行（D:/Python310）。
用 mock 合成 3MB 假 WIL（3 段 × 1MB），验证整文件预取中断后不重复烧带宽：
1. 第 3 段失败 → 前 2 段仍落盘（段库持久化，不是整轮丢弃）
2. reload 后段库恢复
3. 重触发预取 → 已下 2 段跳过（resumedSegments≥2）、只补下第 3 段
4. 全齐后合并成整文件、半成品段清空

后台预热会长期占用预取链（pending=6），故用 route 屏蔽 main.mjs，
只加载 opfsStore 模块本身，避免测试被预热任务干扰。
"""
import time
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8098"
SEG = 1 << 20
TOTAL = SEG * 3
results = []
def check(name, cond, detail=""):
    ok = bool(cond); results.append((name, ok, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))

def route_fn(state, fail_from):
    def h(route):
        rng = route.request.headers.get("range", "")
        if "ResumeProbe" not in route.request.url or not rng.startswith("bytes="):
            route.continue_(); return
        start = int(rng.split("bytes=")[1].split("-")[0]); state.append(start)
        if fail_from is not None and start >= fail_from:
            route.fulfill(status=502, body=""); return
        end = min(start + SEG, TOTAL) - 1
        body = bytes([0x41 + start // SEG]) * (end - start + 1)
        route.fulfill(status=206, headers={
            "Content-Range": f"bytes {start}-{end}/{TOTAL}",
            "Content-Length": str(len(body))}, body=body)
    return h

def wait_done(page, mref="window.__m", max_s=40):
    for _ in range(max_s * 2):
        st = page.evaluate(f"() => {mref}.opfsGetStats()")
        if st.get("pending", 0) == 0: return st
        time.sleep(0.5)
    return page.evaluate(f"() => {mref}.opfsGetStats()")

BOOT = """async () => {
  const m = await import('/gfx/opfsStore.mjs');
  await m.opfsInit('resume-probe-v1');
  window.__m = m;
  return m.opfsGetStats();
}"""

with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=True)
    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    ctx.route("**/main.mjs", lambda r: r.fulfill(status=200, content_type="text/javascript", body=""))
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(BASE + "/", wait_until="domcontentloaded", timeout=60000)
    page.evaluate(BOOT)

    c1 = []
    page.route("**/*ResumeProbe*", route_fn(c1, SEG*2))  # 第3段失败
    page.evaluate("() => window.__m.opfsPrefetch('/resources/Data/_ResumeProbe.wil', 3*(1<<20))")
    st1 = wait_done(page)
    print("  轮1:", {k: st1.get(k) for k in ("partialFiles","resumedSegments","pending")}, "calls:", c1)
    check("1 前2段落盘（第3段失败不丢前2段）", st1.get("partialFiles",0) >= 1, f"pf={st1.get('partialFiles')}")
    check("1b 确实下了前2段", c1[:2] == [0, SEG], f"calls={c1}")
    page.unroute("**/*ResumeProbe*")

    page.reload(wait_until="domcontentloaded", timeout=60000)
    st2 = page.evaluate(BOOT)
    print("  reload:", {k: st2.get(k) for k in ("partialFiles","resumedSegments")})
    check("2 reload 后段库恢复", st2.get("partialFiles",0) >= 1, f"pf={st2.get('partialFiles')}")

    c2 = []
    page.route("**/*ResumeProbe*", route_fn(c2, None))
    page.evaluate("() => window.__m.opfsPrefetch('/resources/Data/_ResumeProbe.wil', 3*(1<<20))")
    st3 = wait_done(page)
    print("  轮2:", {k: st3.get(k) for k in ("partialFiles","resumedSegments","prefetches")}, "calls:", c2)
    check("3 已下段跳过（resumedSegments≥2）", st3.get("resumedSegments",0) >= 2, f"resumed={st3.get('resumedSegments')}")
    check("4 只补下第3段（零重复下载）", c2 == [SEG*2], f"calls={c2}")
    check("5 全齐合并后清零", st3.get("partialFiles",0) == 0, f"pf={st3.get('partialFiles')}")
    check("Z 无页面 JS 报错", not errors, "; ".join(errors[:2]))
    browser.close()
p = sum(1 for _, ok, _ in results if ok)
print(f"\n结论: {p}/{len(results)} 通过")
