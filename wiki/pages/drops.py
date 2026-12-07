# -*- coding: utf-8 -*-
"""掉落页：按怪物 / 按物品双向表；爆率默认隐藏，搜索命中才显示。"""
from __future__ import annotations

from pathlib import Path

from wiki import assets as A
from wiki.core.data import Data, i, norm_item, safe_name
from wiki.core.render import (E, ic_img, mon_link, rel, table, toolbar,
                              drop_chip, _calc_rate, _rate_text)


def _drop_icon(d: Data, name: str, kind: str) -> str:
    """按物品/怪物名取小图标（用于掉落表的来源/掉落物列）。"""
    r = (d.item_by_name if kind == 'items' else d.mon_by_name).get(name)
    if not r:
        return ''
    key = i(r['Looks']) if kind == 'items' else i(r['Appr'])
    if key not in d.icons[kind]:
        return ''
    return rel(f'assets/icons/{kind}/{key}.png', 0)

def page_drops(d: Data, out: Path) -> None:
    by_mon = []
    for mon, entries in sorted(d.drops.items(), key=lambda kv: -len(kv[1])):
        mr = d.mon_by_name.get(mon)
        ap = i(mr['Appr']) if mr else 0
        micon = ic_img(rel('assets/icons/mobs/' + str(ap) + '.png', 0)
                       if ap in d.icons['mobs'] else None, 'icon sm')
        chips = []
        for rate, item, qty in entries:
            chips.append(drop_chip(_drop_icon(d, item, 'items'), item, rate, qty,
                                   mon + ' ' + item))
        by_mon.append(
            '<tr data-row data-cat="all" data-search="'
            + E((mon + ' ' + ' '.join(e[1] for e in entries)).lower()) + '">'
            + '<td>' + micon + '</td>'
            + '<td>' + mon_link(d, mon, 'mon/') + '</td>'
            + '<td class="num">' + str(len(entries)) + '</td>'
            + '<td class="num ratecell"></td>'
            + '<td>' + ''.join(chips) + '</td></tr>')
    by_item = []
    for item, recs in sorted(d.item_dropped_by.items()):
        it = d.item_by_name.get(item)
        name = it['Name'] if it else item
        lk = i(it['Looks']) if it else 0
        iicon = ic_img(rel('assets/icons/items/' + str(lk) + '.png', 0)
                       if lk in d.icons['items'] else None, 'icon sm')
        # 来源按计算后爆率降序；爆率默认隐藏，搜索命中物品后前端才显示
        ordered = sorted(recs, key=lambda x: -_calc_rate(x[1]))
        chips = []
        for m, r in ordered:
            href = ('mon/' + safe_name(m) + '.html') if m in d.mon_by_name else None
            chips.append(drop_chip(_drop_icon(d, m, 'mobs'), m, r, 1, m, href))
        best = max((_calc_rate(r) for _, r in recs), default=0.0)
        best_txt = _rate_text(best) if best else '—'
        disp = '<a href="items.html?q=' + E(it['Name']) + '">' + E(name) + '</a>' if it else E(name)
        by_item.append(
            '<tr data-row data-cat="all" data-search="'
            + E((name + ' ' + ' '.join(x[0] for x in recs)).lower()) + '">'
            + '<td>' + iicon + '</td>'
            + '<td>' + disp + '</td>'
            + '<td class="num ratecell" data-v="' + f'{best:.6f}' + '" data-text="'
            + E(best_txt) + '"></td>'
            + '<td class="num">' + str(len(recs)) + '</td>'
            + '<td>' + ''.join(chips) + '</td></tr>')
    body = f"""
<h1>掉落</h1>
<p class="sub">来源 MonItems/*.txt。爆率默认不显示；在搜索框输入物品名（如「基本剑术」）后，命中行的「计算后爆率」列与来源 chip 才显示对应爆率（原表 1/N × 倍率，当前倍率均为 1）。「按怪物」表按命中物品显示对应爆率，「按物品」表显示该物品各来源爆率；清空搜索即恢复隐藏。</p>
{toolbar('搜索怪物 / 物品名…（同时过滤两张表）')}
<h2>按怪物 <span class="sub">{len(by_mon)} 种</span></h2>
{table(['', '怪物', '掉落种类', '计算后爆率', '掉落物（原表概率 · 计算后爆率）'], by_mon,
       extra_attrs=' data-rate-col="3"')}
<h2>按物品 <span class="sub">{len(by_item)} 种</span></h2>
{table(['', '物品', '计算后爆率', '来源数', '掉落来源（原表概率 · 计算后爆率）'], by_item,
       extra_attrs=' data-rate-col="2" data-rate-match="all"')}
"""
    (out / 'drops.html').write_text(A.page('掉落', body, 'drops.html', md='drops.md'), encoding='utf-8')
