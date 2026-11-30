#!/usr/bin/env python3
"""CF 边缘缓存预热：把 resources.json 清单里的素材逐个整文件 GET 一遍。

原理（实测依据见 docs/CDN_CF_CACHE_REPORT.html §4/§6）：Cache Rule 生效时，
CF 对未缓存文件的首个请求（含 Range 分段）会把整对象拉回边缘缓存。本脚本把
这个「首个请求」安排在部署时刻，玩家此后只面对 HIT，源站不再被打尖峰。

用法（纯标准库，需 3.10）：
    D:/Python310/python.exe -I scripts/warm_cf_cache.py --dry      # 只列清单与总字节
    D:/Python310/python.exe -I scripts/warm_cf_cache.py            # 真正预热（全量走 CF 域名）
    D:/Python310/python.exe -I scripts/warm_cf_cache.py --ext wil,wix,map   # 只热大块
    D:/Python310/python.exe -I scripts/warm_cf_cache.py --exclude mmap.wil  # 排除（正则, 可多次）
    D:/Python310/python.exe -I scripts/warm_cf_cache.py --verify-only       # 只重拉并统计 HIT 率，不再新增字节

请求必须走 mir2 域名（经 CF）才有缓存效果；--base 可换入口，默认
https://mir2.notmmao.com。--jobs 控制并发整拉数（默认 2，防源站瞬时压力）。
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_BASE = "https://mir2.notmmao.com"
CHUNK = 1 << 20
WARM_EXTS_DEFAULT = "wil,wix,map,wav"


def manifest_urls(base: str, exts: set[str]) -> list[str]:
    """递归收集 resources.json 里所有字符串形态的资源路径，拼成完整 URL。"""
    req = urllib.request.Request(f"{base}/resources/resources.json",
                                 headers={"User-Agent": "jootm2-warm/1.0"})
    with urllib.request.urlopen(req, timeout=60, context=ssl.create_default_context()) as r:
        data = json.loads(r.read().decode("utf-8"))
    out: set[str] = set()

    def walk(o) -> None:
        if isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
        elif isinstance(o, str) and "." in o and not o.startswith(("http:", "ws:", "/ws")):
            if o.rsplit(".", 1)[-1].lower() in exts:
                out.add(f"{base}/resources/{urllib.parse.quote(o)}")

    walk(data)
    return sorted(out)


def size_of(url: str) -> int:
    req = urllib.request.Request(url, method="HEAD",
                                 headers={"User-Agent": "jootm2-warm/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return int(r.headers.get("content-length") or 0)
    except Exception:
        return 0


def warm_one(url: str, read_body: bool) -> tuple[str, str, int]:
    """GET 一个 URL。返回 (url, cf-cache-status, 传输字节)。"""
    req = urllib.request.Request(url, headers={"User-Agent": "jootm2-warm/1.0"})
    status, total = "-", 0
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            status = r.headers.get("cf-cache-status", "-")
            if read_body:
                while True:
                    b = r.read(CHUNK)
                    if not b:
                        break
                    total += len(b)
            else:
                total = int(r.headers.get("content-length") or 0)
    except urllib.error.HTTPError as e:
        status = f"HTTP{e.code}"
    except Exception as e:
        status = f"ERR:{type(e).__name__}"
    return url, status, total


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", default=DEFAULT_BASE)
    ap.add_argument("--ext", default=WARM_EXTS_DEFAULT, help="逗号分隔扩展名")
    ap.add_argument("--exclude", action="append", default=[], help="正则，可多次")
    ap.add_argument("--jobs", type=int, default=2)
    ap.add_argument("--limit", type=int, default=0, help="只处理前 N 个（试跑）")
    ap.add_argument("--dry", action="store_true", help="只列清单+总字节，不发 GET")
    ap.add_argument("--verify-only", action="store_true",
                    help="重拉但丢弃响应体（CF 对已缓存对象仍返回整段字节数，但会走边缘；统计 HIT 率）")
    args = ap.parse_args()

    exts = {e.strip().lower().lstrip(".") for e in args.ext.split(",")}
    urls = manifest_urls(args.base, exts)
    for pat in args.exclude:
        rx = re.compile(pat)
        urls = [u for u in urls if not rx.search(u)]
    if args.limit:
        urls = urls[: args.limit]

    if args.dry:
        with cf.ThreadPoolExecutor(max_workers=8) as ex:
            sizes = list(ex.map(size_of, urls))
        total = sum(sizes)
        print(f"清单: {len(urls)} 个文件, 合计 {total/1e6:.1f} MB  (base={args.base})")
        big = sorted(zip(urls, sizes), key=lambda t: -t[1])[:10]
        for u, s in big:
            print(f"  {s/1e6:8.2f} MB  {u.rsplit('/',2)[-2:]}")
        return 0

    mode = "verify" if args.verify_only else "warm"
    stats = {"HIT": 0, "MISS": 0, "other": 0}
    done_bytes = 0
    with cf.ThreadPoolExecutor(max_workers=args.jobs) as ex:
        futs = [ex.submit(warm_one, u, not args.verify_only) for u in urls]
        for i, f in enumerate(cf.as_completed(futs), 1):
            url, st, nbytes = f.result()
            done_bytes += nbytes
            stats[st if st in stats else "other"] += 1
            print(f"[{i}/{len(urls)}] {st:6s} {nbytes/1e6:7.2f} MB  ...{url[-64:]}", flush=True)
    print(f"\n{mode} 完成: HIT={stats['HIT']} MISS={stats['MISS']} 其他={stats['other']}, "
          f"传输合计 {done_bytes/1e6:.1f} MB")
    bad = stats["other"]
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
