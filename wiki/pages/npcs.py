# -*- coding: utf-8 -*-
"""NPC 列表页 + 每个 NPC 详情页（位置 / 售卖商品）。"""
from __future__ import annotations

from pathlib import Path

from wiki import assets as A
from wiki.core.data import Data, i, norm_item, safe_name
from wiki.core.render import E, ic_img, map_link, rel, table, toolbar


def npc_detail(d: Data, name: str) -> str:
    locs = d.npc_by_name[name]
    goods = d.npc_goods.get(name, [])
    ap = locs[0]['appr']
    icon = rel('assets/icons/npc/' + str(ap) + '.png', 1) if ap in d.icons['npc'] else None
    kind = '商人' if any(l['merchant'] for l in locs) else '固定 NPC'
    loc_rows = ''.join(
        '<tr data-row data-cat="all" data-search="'
        + E(d.map_name(l['map']).lower() + ' ' + l['map']) + '">'
        + '<td>' + map_link(d, l['map'], '../maps/')
        + '<span class="sub"> ' + E(l['map']) + '</span></td>'
        + '<td class="num">' + str(l['x']) + '</td>'
        + '<td class="num">' + str(l['y']) + '</td>'
        + '<td class="mono">' + E(l['script']) + '</td></tr>'
        for l in sorted(locs, key=lambda r: (r['map'], r['x'], r['y'])))
    goods_rows = []
    for g in goods:
        it = d.item_by_name.get(norm_item(g['name']))
        if it:
            lk = i(it['Looks'])
            gicon = rel('assets/icons/items/' + str(lk) + '.png', 1) if lk in d.icons['items'] else None
            disp = ('<a href="../items.html?q=' + E(it['Name']) + '">' + E(g['name'])
                    + '</a>')
        else:
            gicon = None
            disp = E(g['name']) + '<span class="sub">（模板库无此物）</span>'
        goods_rows.append(
            '<tr data-row data-cat="all" data-search="' + E(g['name'].lower()) + '">'
            + '<td>' + ic_img(gicon, 'icon sm') + '</td>'
            + '<td>' + disp + '</td>'
            + '<td class="num" data-v="' + str(g['price']) + '">' + str(g['price']) + '</td>'
            + '<td class="num" data-v="' + str(g['stock']) + '">' + str(g['stock']) + '</td></tr>')
    goods_block = (table(['', '名称', '售价', '库存'], goods_rows)
                   if goods_rows else '<div class="empty">该 NPC 无商品出售（或脚本无 [goods] 段）</div>')
    return f"""
<p class="back"><a href="../npcs.html">← NPC 列表</a></p>
<h1>{ic_img(icon, 'icon lg')} {E(name)}</h1>
<div><span class="chip">类型 <i>{kind}</i></span>
<span class="chip">位置 <i>{len(locs)} 处</i></span>
<span class="chip">商品 <i>{len(goods)}</i></span></div>
<h2>位置</h2>
{table(['地图', 'X', 'Y', '脚本'], [loc_rows])}
<h2>售卖商品 <span class="sub">售价 = 原价 × 1.1 × 脚本倍率（Delphi ObjNpc.pas CheckItemPrice/GetUserPrice 同款链路）</span></h2>
{goods_block}
"""


def page_npcs(d: Data, out: Path) -> None:
    rows = []
    for name in sorted(d.npc_by_name):
        locs = d.npc_by_name[name]
        goods = d.npc_goods.get(name, [])
        ap = locs[0]['appr']
        icon = rel('assets/icons/npc/' + str(ap) + '.png', 0) if ap in d.icons['npc'] else None
        kind = '商人' if any(l['merchant'] for l in locs) else '固定 NPC'
        maps = sorted({l['map'] for l in locs})
        maplinks = ' '.join(map_link(d, m, 'maps/') for m in maps)
        rows.append(
            '<tr data-row data-cat="' + kind + '" data-search="'
            + E((name + ' ' + ' '.join(maps)).lower()) + '">'
            + '<td>' + ic_img(icon, 'icon sm') + '</td>'
            + '<td><a href="npc/' + safe_name(name) + '.html">' + E(name) + '</a></td>'
            + '<td>' + kind + '<span class="sub"> / ' + str(len(locs)) + ' 处</span></td>'
            + '<td>' + maplinks + '</td>'
            + '<td class="num" data-v="' + str(len(goods)) + '">'
            + (str(len(goods)) if goods else '—') + '</td></tr>')
    tabs = [('all', '全部'), ('商人', '商人'), ('固定 NPC', '固定 NPC')]
    body = f"""
<h1>NPC <span class="sub">{len(d.npc_by_name)} 个</span></h1>
<p class="sub">来源 Npcs.txt / MerChant.txt；商品来自 Market_Def 与 Npc_Def 脚本的
[goods] 段（Gee 风格 #CALL 子脚本自动回退）。点名称看位置与售卖物。</p>
{toolbar('搜索 NPC 名 / 地图…', tabs)}
{table(['', '名称', '类型', '所在地图', '商品数'], rows)}
"""
    (out / 'npcs.html').write_text(A.page('NPC', body, 'npcs.html', md='npcs.md'), encoding='utf-8')
    nd = out / 'npc'
    nd.mkdir(exist_ok=True)
    for name in d.npc_by_name:
        (nd / (safe_name(name) + '.html')).write_text(
            A.page(name, npc_detail(d, name), 'npcs.html', depth=1,
                    md=safe_name(name) + '.md'), encoding='utf-8')
