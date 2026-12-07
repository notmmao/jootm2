# -*- coding: utf-8 -*-
"""怪物列表页 + 每只怪物详情页（属性 / 分布 / 掉落）。"""
from __future__ import annotations

from pathlib import Path

from wiki import assets as A
from wiki.core.data import Data, i, norm_item, safe_name
from wiki.core.render import E, ic_img, map_link, rel, table, toolbar


def page_monsters(d: Data, out: Path) -> None:
    rows = []
    for r in sorted(d.monsters, key=lambda x: (i(x['Level']), x['Name'])):
        name = r['Name'].strip()
        ap = i(r['Appr'])
        icon = rel('assets/icons/mobs/' + str(ap) + '.png', 0) if ap in d.icons['mobs'] else None
        rows.append(
            '<tr data-row data-cat="all" data-search="' + E(name.lower()) + '">'
            + '<td>' + ic_img(icon) + '</td>'
            + '<td><a href="mon/' + safe_name(name) + '.html">' + E(name) + '</a></td>'
            + '<td class="num" data-v="' + str(i(r['Level'])) + '">' + str(i(r['Level'])) + '</td>'
            + '<td class="num" data-v="' + str(i(r['HP'])) + '">' + str(i(r['HP'])) + '</td>'
            + '<td class="num" data-v="' + str(i(r['Exp'])) + '">' + str(i(r['Exp'])) + '</td>'
            + '<td class="num" data-v="' + str(i(r['AC'])) + '">' + str(i(r['AC'])) + '</td>'
            + '<td class="num" data-v="' + str(i(r['MAC'])) + '">' + str(i(r['MAC'])) + '</td>'
            + '<td class="num" data-v="' + str(i(r['DC'])) + '">' + str(i(r['DC'])) + '-'
            + str(i(r['DCMax'])) + '</td>'
            + '<td class="num">' + str(i(r['MC'])) + '/' + str(i(r['SC'])) + '</td>'
            + '<td class="num" data-v="' + str(len(d.mon_map_total.get(name, {}))) + '">'
            + str(len(d.mon_map_total.get(name, {}))) + '</td>'
            + '<td class="num" data-v="' + str(len(d.drops.get(name, []))) + '">'
            + str(len(d.drops.get(name, []))) + '</td></tr>')
    body = f"""
<h1>怪物 <span class="sub">{len(d.monsters)} 种</span></h1>
<p class="sub">属性来自怪物 CSV；分布图数 = 刷怪表中出现的图数；掉落种类 = 掉落行数。
点名称进入详情（属性 + 分布 + 掉落）。</p>
{toolbar('搜索怪物名…')}
{table(['', '名称', '等级', 'HP', '经验', '防', '魔防', '攻', '魔/道',
       '分布图数', '掉落种类'], rows)}
"""
    (out / 'monsters.html').write_text(A.page('怪物', body, 'monsters.html', md='monsters.md'), encoding='utf-8')


def mon_detail(d: Data, r: dict) -> str:
    name = r['Name'].strip()
    ap = i(r['Appr'])
    icon = rel('assets/icons/mobs/' + str(ap) + '.png', 1) if ap in d.icons['mobs'] else None
    agg = sorted(d.mon_map_total.get(name, {}).items(), key=lambda kv: -kv[1])
    total = sum(cnt for _, cnt in agg)
    sp_rows = []
    for mid, cnt in agg:
        pts = [s for s in d.mon_spawn.get(name, []) if s[0] == mid]
        sp_rows.append(
            '<tr data-row data-cat="all" data-search="'
            + E((d.map_name(mid) + ' ' + mid).lower()) + '">'
            + '<td>' + map_link(d, mid, '../maps/')
            + '<span class="sub"> ' + E(mid) + '</span></td>'
            + '<td class="num">' + str(cnt) + '</td>'
            + '<td class="num">' + str(len(pts)) + '</td></tr>')
    dep_rows = []
    for rate, item, qty in d.drops.get(name, []):
        it = d.item_by_name.get(norm_item(item))
        disp = ('<a href="../items.html?q=' + E(it['Name']) + '">' + E(item) + '</a>'
                if it else E(item) + '<span class="sub">（模板库无此物）</span>')
        dep_rows.append('<tr data-row data-cat="all" data-search="' + E(item.lower()) + '">'
                        + '<td>' + disp + '</td>'
                        + '<td class="num">' + E(rate) + '</td>'
                        + '<td class="num">' + str(qty) + '</td></tr>')
    attrs = [('等级', i(r['Level'])), ('HP', i(r['HP'])), ('MP', i(r['MP'])),
             ('经验', i(r['Exp'])), ('防', i(r['AC'])), ('魔防', i(r['MAC'])),
             ('攻', str(i(r['DC'])) + '-' + str(i(r['DCMax']))), ('魔攻', i(r['MC'])),
             ('道术', i(r['SC'])), ('速度', i(r['Speed'])), ('准确', i(r['Hit'])),
             ('攻击间隔', i(r['AttackSpeed'])), ('不死系', i(r['Undead']))]
    attr_html = ''.join('<span class="chip">' + E(k) + ' <i>' + E(str(v)) + '</i></span>'
                        for k, v in attrs)
    spawn_block = (toolbar('搜索地图…') + table(['地图', '数量', '刷新点'], sp_rows)
                   if sp_rows else '<div class="empty">本树刷怪表未配置该怪物</div>')
    drop_block = (toolbar('搜索物品…') + table(['物品', '概率', '数量'], dep_rows)
                  if dep_rows else '<div class="empty">无掉落配置</div>')
    return f"""
<p class="back"><a href="../monsters.html">← 怪物列表</a></p>
<h1>{ic_img(icon, 'icon lg')} {E(name)}</h1>
<div>{attr_html}</div>
<h2>分布 <span class="sub">{len(agg)} 张图 · 共 {total} 只</span></h2>
{spawn_block}
<h2>掉落 <span class="sub">{len(dep_rows)} 行</span></h2>
{drop_block}
"""


def page_mon_detail(d: Data, out: Path) -> None:
    md = out / 'mon'
    md.mkdir(exist_ok=True)
    for r in d.monsters:
        name = r['Name'].strip()
        (md / (safe_name(name) + '.html')).write_text(
            A.page(name, mon_detail(d, r), 'monsters.html', depth=1,
                    md=safe_name(name) + '.md'), encoding='utf-8')
