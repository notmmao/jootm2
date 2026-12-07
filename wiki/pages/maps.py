# -*- coding: utf-8 -*-
"""地图列表页 + 每张图详情页（标注覆盖层 / 刷怪 / NPC / 出入口）+ MapInfo 标志规格表。"""
from __future__ import annotations

import collections
from pathlib import Path

from wiki import assets as A
from wiki.core.data import Data, i, safe_name
from wiki.core.maps import _flag_bases, _flag_chips, _flag_tip, _map_overlay
from wiki.core.render import E, ic_img, map_link, mon_link, rel, table, toolbar
from wiki.data.formulas import FSTATE
from wiki.data.mapinfo_flags import FLAG_INFO as _FLAG_INFO, MAPINFO_FLAGS


def map_detail(d: Data, mid: str) -> str:
    size = d.map_size.get(mid)
    spawn = d.map_spawn.get(mid, {})
    total = sum(spawn.values())
    sp_rows = []
    for mon, cnt in sorted(spawn.items(), key=lambda kv: -kv[1]):
        m = d.mon_by_name.get(mon)
        ap = i(m['Appr']) if m else 0
        icon = rel('assets/icons/mobs/' + str(ap) + '.png', 1) if ap in d.icons['mobs'] else None
        lv = str(i(m['Level'])) if m else '—'
        ivs = sorted(v for v in d.map_spawn_iv.get(mid, {}).get(mon, ()) if v > 0)
        iv_text = '/'.join(str(v) for v in ivs) if ivs else '—'
        sp_rows.append(
            '<tr data-row data-cat="all" data-search="' + E(mon.lower()) + '">'
            + '<td>' + ic_img(icon, 'icon sm') + '</td>'
            + '<td>' + mon_link(d, mon, '../mon/') + '</td>'
            + '<td class="num">' + lv + '</td><td class="num">' + str(cnt) + '</td>'
            + '<td class="num">' + E(iv_text) + '</td></tr>')
    npc_rows = ''.join(
        '<tr data-row data-cat="all" data-search="' + E(nm.lower()) + '">'
        + '<td>' + ('<a href="../npc/' + safe_name(nm) + '.html">' + E(nm) + '</a>'
                    if nm in d.npc_by_name else E(nm))
        + '</td><td class="num">' + str(x) + '</td>'
        + '<td class="num">' + str(y) + '</td></tr>'
        for nm, x, y in d.map_npcs.get(mid, []))
    gate_rows = ''.join(
        '<tr data-row data-cat="all" data-search="' + E(d.map_name(g[3]).lower()) + '">'
        + '<td>出口</td><td class="num">' + f'{g[1]},{g[2]}' + '</td>'
        + '<td>' + map_link(d, g[3], '')
        + '<span class="sub"> ' + E(g[3]) + '</span></td>'
        + '<td class="num">' + f'{g[4]},{g[5]}' + '</td></tr>'
        for g in d.gates_from.get(mid, []))
    gate_in = ''.join(
        '<tr data-row data-cat="all" data-search="' + E(d.map_name(g[0]).lower()) + '">'
        + '<td>入口</td><td class="num">' + f'{g[4]},{g[5]}' + '</td>'
        + '<td>' + map_link(d, g[0], '')
        + '<span class="sub"> ' + E(g[0]) + '</span></td>'
        + '<td class="num">' + f'{g[1]},{g[2]}' + '</td></tr>'
        for g in d.gates_to.get(mid, []))
    return f"""
<p class="back"><a href="../maps.html">← 地图列表</a></p>
<h1>{E(d.map_name(mid))} <span class="sub">图号 {E(mid)}</span></h1>
<p class="sub">尺寸 {f'{size[0]}×{size[1]}' if size else '未知'} · 刷怪 {total} 只 ·
种类 {len(spawn)} · NPC {len(d.map_npcs.get(mid, []))}</p>
{_flag_chips(d, mid)}
{(_map_overlay(d, mid) + '<p class="sub">地图标注：怪物刷新点 / 出入口可用上方开关独立显示或隐藏；'
   '鼠标悬停标记看详情（点击标记打开原图）。</p>')
     if mid in d.maps_rendered else '<div class="empty">缺少 .map 文件，无法渲染</div>'}
<h2>刷怪分布</h2>
{toolbar('搜索怪物…') + table(['', '怪物', '等级', '数量', '刷新(分)'], sp_rows) if sp_rows else '<div class="empty">本图无刷怪配置</div>'}
<h2>NPC</h2>
{table(['名称', 'X', 'Y'], [npc_rows]) if npc_rows else '<div class="empty">无</div>'}
<h2>出入口</h2>
{table(['方向', '本图坐标', '目标地图', '目标坐标'], [gate_rows + gate_in]) if (gate_rows or gate_in) else '<div class="empty">无</div>'}
"""


def mapinfo_flag_section(d: Data) -> str:
    """maps.html 底部「MapInfo 地图标志」规格表 + 本棵树使用统计。"""
    if not MAPINFO_FLAGS:
        return ''
    used: dict[str, int] = collections.Counter()
    for toks in d.map_flags.values():
        for t in toks:
            used[t.split('(')[0]] += 1
    rows = []
    for t, eff, note, st in MAPINFO_FLAGS:
        label, cls = FSTATE[st]
        rows.append(
            '<tr><td><code class="mapflag">' + E(t) + '</code></td>'
            '<td>' + E(eff) + '</td><td class="sub">' + E(note) + '</td>'
            '<td class="num">' + (str(used[t.split('(')[0]])
                                   if used.get(t.split('(')[0]) else '—') + '</td>'
            '<td><span class="fst fst-' + cls + '">' + label + '</span></td></tr>')
    n_flag_maps = sum(1 for v in d.map_flags.values() if v)
    return (
        '<h2>MapInfo 地图标志</h2>'
        f'<p class="sub">MapInfo.txt 中 <code>[地图号 地图名]</code> 行 ] 之后的标志段，'
        f'空白分隔、可带括号参数（如 <code>NORECONNECT(0100)</code>）。'
        f'本树 {len(d.map_title)} 张图有 {n_flag_maps} 张登记了标志。'
        '效果与出处以火炬 Delphi 蓝本为准（取证见 GAME.md）；'
        '「本服状态」指 pyserver 是否消费该标志。'
        'GameOfMir 旁支另有 MUSIC / EXPRATE / NODROPITEM / NOCHAT / RUNHUMAN 等扩展标志，'
        '非本服蓝本、不列入本表；本服数据中的 <code>NOREBONNECT</code> 系原包笔误，'
        '匹配不到任何标志，无效果。</p>'
        + table(['标志', '效果', '参数与出处', '本服使用(图)', '本服状态'], rows))


def page_maps(d: Data, out: Path) -> None:
    rows = []
    n_spawn = 0
    n_nomap = 0
    flag_used: dict[str, int] = collections.Counter()
    for mid in d.map_title:
        size = d.map_size.get(mid)
        if size is None:
            n_nomap += 1               # 只登记无 .map：不列入本表（详情页仍生成，传送链可达）
            continue
        spawn = d.map_spawn.get(mid, {})
        bases = _flag_bases(d, mid)
        flag_used.update(bases)
        cat = 'spawn' if spawn else 'nospawn'
        n_spawn += bool(spawn)
        ivs = sorted({v for vals in d.map_spawn_iv.get(mid, {}).values()
                      for v in vals if v > 0})
        iv_text = '/'.join(str(v) for v in ivs) if ivs else '—'
        thumb = rel('assets/maps/' + safe_name(mid) + '.png', 0)
        flag_cell = ''.join(
            '<code class="mapflag"' + (f' title="{_flag_tip(b)}"' if _flag_tip(b) else '')
            + '>' + E(b) + '</code>' for b in bases) or '—'
        rows.append(
            '<tr data-row data-cat="' + cat
            + ''.join(' f:' + b for b in bases) + '" data-search="'
            + E((d.map_name(mid) + ' ' + mid + ' ' + ' '.join(spawn)
                 + ' ' + ' '.join(bases)).lower()) + '">'
            + '<td>' + ic_img(thumb if mid in d.maps_rendered else None, 'icon lg') + '</td>'
            + '<td><a href="maps/' + safe_name(mid) + '.html">' + E(d.map_name(mid)) + '</a></td>'
            + '<td class="mono">' + E(mid) + '</td>'
            + '<td>' + flag_cell + '</td>'
            + '<td class="num" data-v="' + str(size[0]) + '">' + f'{size[0]}×{size[1]}' + '</td>'
            + '<td class="num">' + str(len(spawn)) + '</td>'
            + '<td class="num">' + str(sum(spawn.values())) + '</td>'
            + '<td class="num">' + E(iv_text) + '</td>'
            + '<td class="num">' + str(len(d.map_npcs.get(mid, []))) + '</td>'
            + '<td class="num">' + str(len(d.gates_from.get(mid, []))) + '</td></tr>')
    flag_tabs = [('f:' + b, b + ' ' + str(c))
                 for b, c in flag_used.most_common() if b in _FLAG_INFO]
    body = f"""
<h1>地图 <span class="sub">{len(rows)} 张</span></h1>
<p class="sub">尺寸读自 .map 文件头；点名称进入详情（渲染图 / 刷怪分布 / NPC / 出入口）。
刷新(分)取 MonGen 第 7 列 ZenTime（同一图多档以 / 分隔）。
另有 {n_nomap} 张只有 MapInfo 登记、客户端资源里没有 .map 文件（数据包缺文件，非站点引用错误），
不列入本表——其详情页仍可由其它地图的出入口链接到达。标志列悬停看释义，下方表尾是
MapInfo 标志规格。</p>
{toolbar('搜索地图名 / 图号 / 怪物名 / 标志…',
         [('all', '全部 ' + str(len(rows))),
          ('spawn', '有怪物刷新 ' + str(n_spawn)),
          ('nospawn', '无怪物刷新 ' + str(len(rows) - n_spawn))] + flag_tabs)}
{table(['', '名称', '图号', '标志', '尺寸', '怪物种类', '刷怪总数', '刷新(分)', 'NPC', '出口'], rows)}
{mapinfo_flag_section(d)}
"""
    (out / 'maps.html').write_text(A.page('地图', body, 'maps.html', md='maps.md'), encoding='utf-8')
    md = out / 'maps'
    md.mkdir(exist_ok=True)
    for mid in d.map_title:
        (md / (safe_name(mid) + '.html')).write_text(
            A.page(d.map_name(mid), map_detail(d, mid), 'maps.html', depth=1,
                    md=safe_name(mid) + '.md'),
            encoding='utf-8')
