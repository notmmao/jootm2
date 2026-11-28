# -*- coding: utf-8 -*-
"""MonGen 实际落点密度模拟（贴近 _free_near 拒绝采样行为）。

理想化「range 内均匀散布」不符合实际：world._free_near 在 (cx±r, cy±r)
方块内随机 50 次，全撞墙就回退中心 (cx,cy)。洞穴小房间多时，大 range
条目实际全部堆在中心附近——玩家看到的「刷怪点密集」正是这个。

本脚本用同算法模拟 N 次实际落点（不含占用检查，占用只会让回退更集中，
所以是密度的下界估计），再按 ±12 视野窗口统计分布。

用法：
    D:/Python310/python.exe scripts/sim_mongen_actual_density.py [D001 D002 ...]
不给参数则跑默认洞穴清单。
"""
from __future__ import annotations

import random
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver.gamedata import read_lines, read_map  # noqa: E402

ENVIR = ROOT / "gamedata" / "Mir200" / "Envir"
MAPDIR = ROOT / "gamedata" / "Mir200" / "Map"

DEFAULT_MAPS = [
    # 半兽古墓
    "D001", "D002", "D003",
    # 天然洞穴
    "D011", "D012",
    # 沃玛
    "D021", "D022", "D032", "D042", "D052", "D023", "D033", "D043", "D053", "D024",
    # 骷髅洞
    "D405", "D406", "D407",
    # 祖玛
    "D501", "D502", "D503", "D504", "D505",
    # 石墓
    "D710", "D711", "D712", "D713", "D714", "D715", "D716", "D717",
    # 矿区/蜈蚣洞
    "D403", "D404", "D421", "D422",
    # 牛魔
    "D2049", "D2050", "D2051", "D2052", "D2053", "D2054",
    # 封魔
    "D2006", "D2011", "D2013", "D2004",
    # 香石古墓
    "E701", "E702", "E703",
    # 地牢
    "D601", "D602", "D603", "D604", "D605",
]


def load_names():
    names = {}
    for line in read_lines(ENVIR / "MapInfo.txt"):
        s = line.strip()
        if s.startswith("["):
            parts = s[1:].split("]")[0].split()
            if len(parts) >= 2:
                names[parts[0]] = parts[1]
    return names


def load_mongen():
    out = defaultdict(list)
    for line in read_lines(ENVIR / "MonGen.txt"):
        s = line.strip()
        if not s or s.startswith(";"):
            continue
        p = s.split()
        if len(p) < 6:
            continue
        try:
            out[p[0]].append((int(p[1]), int(p[2]), p[3], int(p[4]), int(p[5])))
        except ValueError:
            continue
    return out


def simulate(map_id, entries, can_walk, width, height, trials=200):
    """返回实际落点列表 [(x,y), ...]（含重复采样）。"""
    pts = []
    for (cx, cy, name, r, cnt) in entries:
        for _ in range(cnt):
            for _t in range(trials):
                x = cx + (random.randint(-r, r) if r > 0 else 0)
                y = cy + (random.randint(-r, r) if r > 0 else 0)
                if 0 <= x < width and 0 <= y < height and can_walk(x, y):
                    pts.append((x, y))
                    break
            else:
                if can_walk(cx, cy):
                    pts.append((cx, cy))
                # 中心也不可行 → 服务端 continue（不刷）
    return pts


def window_density(pts, view=12):
    """随机取落点做视野中心，统计 ±view 内怪数分位。"""
    if not pts:
        return (0, 0, 0, 0)
    centers = random.sample(pts, min(400, len(pts)))
    counts = []
    for (px, py) in centers:
        n = 0
        for (x, y) in pts:
            if abs(x - px) <= view and abs(y - py) <= view:
                n += 1
        counts.append(n)
    counts.sort()
    L = len(counts)
    return (counts[L // 2], counts[int(L * 0.9)], counts[-1], len(pts))


def main():
    names = load_names()
    mongen = load_mongen()
    targets = sys.argv[1:] or DEFAULT_MAPS
    random.seed(42)
    rows = []
    for mid in targets:
        entries = mongen.get(mid)
        if not entries:
            continue
        try:
            g = read_map(mid, MAPDIR)
        except FileNotFoundError:
            rows.append((mid, names.get(mid, ""), 0, 0, 0, 0, 0, "无.map"))
            continue
        pts = simulate(mid, entries, g.can_walk, g.width, g.height)
        p50, p90, peak, total = window_density(pts)
        rows.append((mid, names.get(mid, ""), g.width * g.height, total, p50, p90, peak, ""))
    rows.sort(key=lambda r: -r[5])
    print(f"{'图':<8}{'名称':<12}{'实际怪数':>8}{'视野p50':>8}{'p90':>6}{'峰值':>6}  备注")
    for (mid, title, cells, total, p50, p90, peak, note) in rows:
        print(f"{mid:<8}{title:<12}{total:>8}{p50:>8}{p90:>6}{peak:>6}  {note}")


if __name__ == "__main__":
    main()
