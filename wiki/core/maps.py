# -*- coding: utf-8 -*-
"""地图标注覆盖层：怪物刷新点（同坐标环形展开）+ 出入口，守卫/摆设型怪不标注。"""
from __future__ import annotations

import collections
import math

from wiki.core.data import Data, i, safe_name
from wiki.core.render import E, rel
from wiki.data.formulas import FSTATE
from wiki.data.mapinfo_flags import FLAG_INFO as _FLAG_INFO


def _pct(v: int, total: int) -> float:
    """格坐标 → 覆盖层百分比位置（钳到图内，避免 MonGen 越界坐标溢出容器）。"""
    if not total:
        return 0.0
    return max(0.4, min(99.6, v / total * 100.0))


def _is_guard_mon(d: Data, name: str) -> bool:
    """守卫/摆设型怪：不是可打的野怪刷新点，地图标注里不显示。

    判据（Monster.csv 模板属性，避免误伤 BOSS）：
      - Race=112 且 Lv>=99：弓箭手/弓箭护卫/恶魔弓箭手（土城/沙城守卫）；
      - Exp<=1 且 Lv>=99：练功师、卫士、沙巴克城墙/城门等摆设。
    真 BOSS（祖玛教主/赤月恶魔/虹魔教主等）Lv53~60、Exp>=7000，不会命中。
    """
    r = d.mon_by_name.get(name)
    if not r:
        return False
    race, lv, exp = i(r.get('Race')), i(r.get('Level')), i(r.get('Exp'))
    return (race == 112 and lv >= 99) or (exp <= 1 and lv >= 99)


def _map_overlay(d: Data, mid: str) -> str:
    """生成地图图片上的可切换标注覆盖层（怪物刷新点 + 出入口）。

    坐标口径与 render_maps 一致：小图 cx/W = x/w、大图 cx/W = x/w，
    故用格坐标 x/w、y/h 定位即可与底图精确对齐，与图片显示缩放无关。
    每条 MonGen 记录单独一个标记（同坐标会重叠），守卫型怪不标注。
    """
    size = d.map_size.get(mid)
    if not size:
        return ''
    w, h = size

    # 怪物刷新点：每条 MonGen 记录单独一个标记（不再按坐标合并）；
    # 过滤守卫/摆设型怪（见 _is_guard_mon），它们不是可打的野怪刷新点。
    # 同坐标多条会重叠，这是数据的真实形态（服务端也按每条记录各刷一群）。
    spawn_marks = []
    n_guard = 0
    # 同坐标的多条记录会完全重叠（如 D003 的 13 条全在 200,200），最上层图标会把
    # 其余全盖住，看起来像"只标了一种怪"。按坐标分组后做环形展开：每条记录仍保留
    # 自己的图标与 tooltip，但都能露出来（偏移仅用于显示，tooltip 里仍是真实坐标）。
    groups: dict[tuple[int, int], list[str]] = collections.defaultdict(list)
    for m, mon, cnt, x, y, iv in d.spawns:
        if m != mid:
            continue
        if _is_guard_mon(d, mon):
            n_guard += 1
            continue
        tip = f'{mon} ×{cnt}\n{x},{y}' + (f'\n刷新 {iv} 分钟' if iv > 0 else '')
        mr = d.mon_by_name.get(mon)
        ap = i(mr['Appr']) if mr else 0
        icon = rel('assets/icons/mobs/' + str(ap) + '.png', 1) if ap in d.icons['mobs'] else None
        face = ('<img src="' + E(icon) + '" alt="">') if icon else '<b class="mk-dot"></b>'
        groups[(x, y)].append((tip, face))

    for (x, y), items in groups.items():
        n = len(items)
        for k, (tip, face) in enumerate(items):
            if n <= 1:
                dx = dy = 0.0
            else:
                r = max(12.0, n * 17.0 / (2 * math.pi))
                ang = 2 * math.pi * k / n - math.pi / 2
                dx, dy = r * math.cos(ang), r * math.sin(ang)
            shift = (f' translate({dx:.1f}px,{dy:.1f}px)' if (dx or dy) else '')
            spawn_marks.append(
                '<span class="mk mk-spawn" data-layer="spawn" data-tip="' + E(tip) + '" '
                + f'style="left:{_pct(x, w):.3f}%;top:{_pct(y, h):.3f}%;'
                + 'transform:translate(-50%,-50%)' + shift + '">' + face + '</span>')

    # 出入口：按本图坐标聚合（出口用 g[1],g[2]；入口用 g[4],g[5]）
    gates: dict[tuple[int, int], list[str]] = collections.defaultdict(list)
    for g in d.gates_from.get(mid, []):
        gates[(g[1], g[2])].append(
            f'出口 → {E(d.map_name(g[3]))} ({g[3]} {g[4]},{g[5]})')
    for g in d.gates_to.get(mid, []):
        gates[(g[4], g[5])].append(
            f'入口 ← {E(d.map_name(g[0]))} ({g[0]} {g[1]},{g[2]})')
    gate_marks = []
    for (x, y), tips in sorted(gates.items()):
        tip = '\n'.join(tips)
        cls = 'mk-gate-out' if any(t.startswith('出口') for t in tips) else 'mk-gate-in'
        if len(tips) > 1:
            cls += ' mk-gate-multi'
        gate_marks.append(
            '<span class="mk mk-gate ' + cls + '" data-layer="gate" data-tip="'
            + E(tip) + '" ' + f'style="left:{_pct(x, w):.3f}%;top:{_pct(y, h):.3f}%">'
            + ('⇄' if len(tips) > 1 else ('↗' if 'out' in cls else '↙'))
            + '</span>')

    # 底图始终渲染：即使本图刷怪全被判为守卫/摆设、也没有出入口，
    # 也不能让整张地图消失（此前直接 return '' 会让 T131 这类图只剩一行说明文字）。
    toggles = ''
    if spawn_marks or gate_marks:
        toggles = (
            '<div class="map-toggles">'
            + ('<label><input type="checkbox" data-layer-toggle="spawn" checked> '
               f'怪物刷新点 ({len(spawn_marks)} 处'
               + (f'，已滤守卫 {n_guard}' if n_guard else '') + ')</label>'
               if spawn_marks else '')
            + ('<label><input type="checkbox" data-layer-toggle="gate" checked> '
               f'出入口 ({len(gates)} 处)</label>' if gate_marks else '')
            + '</div>')
    hint = ''
    if n_guard and not spawn_marks:
        hint = (f'<p class="sub">本图 {n_guard} 条刷怪配置均为守卫/摆设型'
                '（如练功师、弓箭护卫），按约定不标注刷新点。</p>')
    return (
        toggles + hint
        + '<div class="mapbox"><img class="mapbase" src="' + E(rel('assets/maps/' + safe_name(mid) + '.png', 1))
        + '" alt="' + E(d.map_name(mid)) + '" loading="lazy">'
        + '<div class="map-overlay">'
        + ''.join(spawn_marks) + ''.join(gate_marks)
        + '</div></div>')


def _flag_tip(tok: str) -> str:
    """标志 chip 的 tooltip：规格表释义 + 本服状态（已 HTML 转义，无则空串）。"""
    info = _FLAG_INFO.get(tok.split('(')[0])
    return (E(info[0] + '（本服：' + FSTATE[info[2]][0] + '）')
            if info else '')


def _flag_bases(d: Data, mid: str) -> list[str]:
    bases: list[str] = []
    for t in d.map_flags.get(mid, ()):
        b = t.split('(')[0]
        if b not in bases:
            bases.append(b)
    return bases


def _flag_chips(d: Data, mid: str) -> str:
    """地图详情页的 MapInfo 标志 chips；tooltip 用规格表的首行释义。"""
    toks = d.map_flags.get(mid)
    if not toks:
        return ''
    chips = []
    for t in toks:
        tip = _flag_tip(t)
        chips.append('<code class="mapflag"' + (f' title="{tip}"' if tip else '')
                     + '>' + E(t) + '</code>')
    return '<p class="sub">MapInfo 标志：' + ' '.join(chips) + '</p>'
