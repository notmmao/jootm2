# -*- coding: utf-8 -*-
"""物品列表页：分类 tab + 搜索 + 排序。"""
from __future__ import annotations

from pathlib import Path

from wiki import assets as A
from wiki.core.data import Data, i
from wiki.core.render import E, ic_img, rel, table, toolbar


def item_tab(cat: str, std_mode: int) -> str:
    """物品页快捷分类：装备按大部位粗分，不按 StdMode 逐类铺开。"""
    if cat != '装备':
        return cat
    if std_mode in (10, 11):
        return '衣服'
    if std_mode in (15, 16):
        return '头盔'
    if std_mode in (19, 20, 21, 22, 23, 24, 25, 26):
        return '首饰'
    return '其他装备'


def page_items(d: Data, out: Path) -> None:
    rows = []
    for r in sorted(d.items, key=lambda x: i(x['Idx'])):
        cat, sub = d.item_cat(r)
        tab = item_tab(cat, i(r['StdMode']))
        lk = i(r['Looks'])
        icon = rel('assets/icons/items/' + str(lk) + '.png', 0) if lk in d.icons['items'] else None
        rows.append(
            '<tr data-row data-cat="' + E(tab) + '" data-search="'
            + E((r['Name'] + ' ' + cat + ' ' + sub).lower()) + '">'
            + '<td>' + ic_img(icon, 'icon sm') + '</td>'
            + '<td data-v="' + str(i(r['Idx'])) + '"><a href="drops.html?q='
            + E(r['Name']) + '" title="查看掉落">' + E(r['Name']) + '</a></td>'
            + '<td>' + E(cat) + '<span class="sub"> / ' + E(sub) + '</span></td>'
            + '<td class="attr">' + E(d.item_attr(r)) + '</td>'
            + '<td class="attr">' + E(d.item_need(r)) + '</td>'
            + '<td class="num" data-v="' + str(i(r['Weight'])) + '">' + str(i(r['Weight'])) + '</td>'
            + '<td class="num" data-v="' + str(i(r['DuraMax'])) + '">' + str(i(r['DuraMax'])) + '</td>'
            + '<td class="num" data-v="' + str(i(r['Price'])) + '">' + str(i(r['Price'])) + '</td></tr>')
    tabs = [('all', '全部')] + [(c, c) for c in (
        '武器', '衣服', '头盔', '首饰', '其他装备', '消耗品', '书', '杂项')]
    body = f"""
<h1>物品 <span class="sub">{len(d.items)} 件</span></h1>
<p class="sub">快捷分类：武器 = StdMode 5/6；装备粗分为衣服 / 头盔 / 首饰（项链·戒指·手镯·护身符）/ 其他装备（右手·靴子·护符·腰带）；
消耗品 = 药水/卷轴/食物；书 = 技能书。分类列仍显示原始 StdMode 部位名。点名称查该物品的全部掉落来源。</p>
{toolbar('搜索物品名 / 部位 / 分类…', tabs)}
{table(['', '名称', '分类', '属性', '需求', '重量', '耐久', '价格'], rows)}
"""
    (out / 'items.html').write_text(A.page('物品', body, 'items.html', md='items.md'), encoding='utf-8')
