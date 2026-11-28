# -*- coding: utf-8 -*-
"""MonGen 洞穴密度审计（2026-11-25，玩家反馈半兽古墓一层刷怪过密）。

对每张洞穴类地图计算：
  - 静态总怪数（Σ count，仅计 Monster.txt 存在的模板）；
  - 可走面积（.map flag==0 格数）；
  - 全图平均密度 = 总怪数 / 可走格数；
  - 局部峰值密度：按条目 (x,y,range) 在可走格上的覆盖做累加，
    统计「半径 12 格窗口内怪数」的 p50 / p90 / 峰值（进入战斗玩家
    视野约 ±12 格，即 25×25 窗口）。

用法：
    D:/Python310/python.exe scripts/analyze_mongen_density.py [--maps D001,D002,...]
默认扫描 MapInfo.txt 中名字含 墓/洞/穴/寺/窟/层 的地图。
"""
from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver.gamedata import read_lines, read_map  # noqa: E402

ENVIR = ROOT / "gamedata" / "Mir200" / "Envir"
MAPDIR = ROOT / "gamedata" / "Mir200" / "Map"


def load_map_names() -> dict[str, str]:
    names = {}
    for line in read_lines(ENVIR / "MapInfo.txt"):
        s = line.strip()
        if not s or s.startswith(";") or not s.startswith("["):
            continue
        body = s[1:].split("]")[0]
        parts = body.split()
        if len(parts) >= 2:
            names[parts[0]] = parts[1]
    return names


def load_monster_templates() -> set[str]:
    """模板名以运行库为准（MonGen 里写错名的条目服务端会直接跳过）。"""
    import sqlite3
    db = ROOT / "data" / "jootm2.db"
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        rows = {r[0] for r in con.execute("SELECT name FROM monsters")}
        con.close()
        return rows
    except Exception as e:
        print(f"[warn] 读模板失败（按全放行处理）：{e}")
        return None


def parse_mongen() -> dict[str, list[tuple]]:
    out = defaultdict(list)
    for line in read_lines(ENVIR / "MonGen.txt"):
        s = line.strip()
        if not s or s.startswith(";"):
            continue
        parts = s.split()
        if len(parts) < 6:
            continue
        try:
            mid, x, y, name, rng, cnt = (parts[0], int(parts[1]), int(parts[2]),
                                         parts[3], int(parts[4]), int(parts[5]))
        except ValueError:
            continue
        out[mid].append((x, y, name, rng, cnt))
    return out


def walkable_grid(map_id: str):
    try:
        g = read_map(map_id, MAPDIR)
    except FileNotFoundError:
        return None
    w, h = g.width, g.height
    flags = bytearray(w * h)
    for i in range(w * h):
        flags[i] = 0 if g.flags[i] == 0 else 1
    return w, h, flags


def entry_cover(w, h, flags, x, y, rng):
    """条目覆盖到的可走格列表（方形近似圆形，够用）。"""
    cells = []
    x0, x1 = max(0, x - rng), min(w - 1, x + rng)
    y0, y1 = max(0, y - rng), min(h - 1, y + rng)
    for gx in range(x0, x1 + 1):
        base = gx * h
        for gy in range(y0, y1 + 1):
            if flags[base + gy] == 0:
                cells.append((base, gy))
    return cells


def audit(map_id: str, title: str, entries, templates) -> dict | None:
    grid = walkable_grid(map_id)
    if grid is None:
        return {"map": map_id, "title": title, "error": "无 .map 文件"}
    w, h, flags = grid
    walk_n = sum(1 for i in range(w * h) if flags[i] == 0)
    if walk_n == 0:
        return {"map": map_id, "title": title, "error": "无可走格"}
    # 每格承载权重：count / 覆盖可走格数
    weight = [0.0] * (w * h)
    total = 0
    unknown = 0
    for (x, y, name, rng, cnt) in entries:
        if templates is not None and name not in templates:
            unknown += cnt
            continue
        cells = entry_cover(w, h, flags, x, y, rng)
        total += cnt
        if not cells:
            continue
        per = cnt / len(cells)
        for base, gy in cells:
            weight[base + gy] += per
    # 25×25 窗口峰值（视野窗口）
    VIEW = 12
    # 为省内存：只扫可走格做窗口中心
    sums = []
    col_prefix = [0.0] * ((w + 1) * (h + 1))
    # 二维前缀和
    for gx in range(w):
        for gy in range(h):
            idx = (gx + 1) * (h + 1) + (gy + 1)
            col_prefix[idx] = (weight[gx * h + gy]
                               + col_prefix[idx - (h + 1)]
                               + col_prefix[idx - 1]
                               - col_prefix[idx - (h + 1) - 1])

    def rect(a, b, c, d):   # [a,c) x [b,d)
        return (col_prefix[c * (h + 1) + d] - col_prefix[a * (h + 1) + d]
                - col_prefix[c * (h + 1) + b] + col_prefix[a * (h + 1) + b])

    for gx in range(w):
        for gy in range(h):
            if flags[gx * h + gy]:
                continue
            a, b = max(0, gx - VIEW), max(0, gy - VIEW)
            c, d = min(w, gx + VIEW + 1), min(h, gy + VIEW + 1)
            sums.append(rect(a, b, c, d))
    sums.sort()
    def pct(p):
        if not sums:
            return 0.0
        return sums[min(len(sums) - 1, int(len(sums) * p))]
    return {
        "map": map_id, "title": title, "size": f"{w}x{h}", "walk": walk_n,
        "total": total, "unknown": unknown,
        "avg_per_100": 100.0 * total / walk_n,
        "p50": pct(0.50), "p90": pct(0.90), "peak": sums[-1] if sums else 0,
        "entries": len(entries),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--maps", default="")
    ap.add_argument("--min-total", type=int, default=30)
    args = ap.parse_args()

    names = load_map_names()
    templates = load_monster_templates()
    mongen = parse_mongen()

    if args.maps:
        targets = [m for m in args.maps.split(",")]
    else:
        targets = [m for m, t in names.items()
                   if any(k in t for k in "墓洞穴寺窟层殿")
                   and m in mongen and not t.startswith(("比奇", "盟重", "毒蛇", "白日门"))]

    rows = []
    for mid in targets:
        r = audit(mid, names.get(mid, ""), mongen.get(mid, []), templates)
        if r and "total" in r and r["total"] >= args.min_total:
            rows.append(r)
    rows.sort(key=lambda r: -r["p90"])

    print(f"{'地图':<8}{'名称':<12}{'尺寸':>10}{'总怪':>6}{'条目':>5}"
          f"{'平均/100格':>10}{'视野p50':>8}{'视野p90':>8}{'峰值':>8}")
    for r in rows:
        print(f"{r['map']:<8}{r['title']:<12}{r['size']:>10}{r['total']:>6}"
              f"{r['entries']:>5}{r['avg_per_100']:>10.1f}{r['p50']:>8.0f}"
              f"{r['p90']:>8.0f}{r['peak']:>8.0f}")
    for mid in targets:
        r = audit(mid, names.get(mid, ""), mongen.get(mid, []), templates)
        if r and "error" in r:
            print(f"{mid} {names.get(mid,'')}: {r['error']}")


if __name__ == "__main__":
    main()
