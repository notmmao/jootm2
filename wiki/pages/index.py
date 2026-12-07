# -*- coding: utf-8 -*-
"""首页：统计卡片 + 三职业数据 + 公式总览 + 全局快速检索。"""
from __future__ import annotations

from pathlib import Path

from wiki import assets as A
from wiki.core.data import Data, i, safe_name
from wiki.core.render import E
from wiki.data.jobs import JOB_NAME
from wiki.pages.formulas import game_formulas
from wiki.pages.jobs import job_basics


def page_index(d: Data, out: Path) -> None:
    counts = [('物品', len(d.items), 'items.html'), ('技能', len(d.skills), 'skills.html'),
              ('怪物', len(d.monsters), 'monsters.html'),
              ('地图', len(d.map_title), 'maps.html'),
              ('NPC', len(d.npc_by_name), 'npcs.html'),
              ('掉落表', len(d.drops), 'drops.html')]
    cards = ''.join('<a class="card" href="' + u + '"><div class="n">' + str(n)
                    + '</div><div>' + E(t) + '</div></a>' for t, n, u in counts)
    idx = []
    for r in d.items:
        cat, _ = d.item_cat(r)
        idx.append((r['Name'], cat + ' · 物品', 'items.html?q=' + r['Name']))
    for r in d.monsters:
        idx.append((r['Name'].strip(), '怪物', 'mon/' + safe_name(r['Name'].strip()) + '.html'))
    for mid, title in d.map_title.items():
        idx.append((title, '地图 · ' + mid, 'maps/' + safe_name(mid) + '.html'))
    for name in d.npc_by_name:
        idx.append((name, 'NPC', 'npc/' + safe_name(name) + '.html'))
    for r in d.skills:
        idx.append((r['MagName'], JOB_NAME.get(i(r['Job']), '通用') + ' · 技能',
                    'skills.html?q=' + r['MagName']))
    lis = ''.join('<li data-k="' + E(n.lower()) + '"><a href="' + u + '">' + E(n)
                  + '</a><span class="sub"> — ' + E(t) + '</span></li>'
                  for n, t, u in idx)
    body = f"""
<h1>传奇数据库</h1>
<p class="sub">由脚本从 gamedata 树生成 · 共 {len(idx)} 条可检索条目</p>
<div class="cards">{cards}</div>
{job_basics()}
{game_formulas(d)}
<h2>快速检索</h2>
<div class="toolbar"><input id="gsearch" type="search"
  placeholder="输入名称，检索物品 / 怪物 / 地图 / 技能…"></div>
<ul id="gresults">{lis}</ul>
"""
    (out / 'index.html').write_text(A.page('首页', body, 'index.html', md='index.md'), encoding='utf-8')
