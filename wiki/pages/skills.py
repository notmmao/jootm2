# -*- coding: utf-8 -*-
"""技能列表页：按职业分组。"""
from __future__ import annotations

from pathlib import Path

from wiki import assets as A
from wiki.core.data import Data, i
from wiki.core.render import E, ic_img, rel, table, toolbar
from wiki.data.jobs import JOB_NAME


def page_skills(d: Data, out: Path) -> None:
    seen: set[tuple] = set()
    skills = []
    for r in d.skills:
        key = tuple(r.values())
        if key not in seen:
            seen.add(key)
            skills.append(r)
    show_descr = any(r['Descr'].strip() not in ('', '0') for r in skills)
    blocks = []
    for job in (0, 1, 2):
        sub = [r for r in skills if i(r['Job']) == job]
        if not sub:
            continue
        rows = []
        for r in sorted(sub, key=lambda x: i(x['MagId'])):
            ef = i(r['Effect'])
            icon = (rel('assets/icons/skills/' + str(ef) + '.png', 0)
                    if ef in d.icons['skills'] else None)
            rows.append(
                '<tr data-row data-cat="all" data-search="'
                + E(r['MagName'].lower()) + '">'
                + '<td>' + ic_img(icon) + '</td>'
                + '<td>' + E(r['MagName']) + '<span class="sub"> #' + str(i(r['MagId'])) + '</span></td>'
                + '<td class="num">' + str(i(r['NeedL1'])) + '</td>'
                + '<td class="num">' + str(i(r['L1Train'])) + '</td>'
                + '<td class="num">' + str(i(r['NeedL2'])) + '</td>'
                + '<td class="num">' + str(i(r['L2Train'])) + '</td>'
                + '<td class="num">' + str(i(r['NeedL3'])) + '</td>'
                + '<td class="num">' + str(i(r['L3Train'])) + '</td>'
                + '<td class="num">' + str(i(r['Power'])) + '-' + str(i(r['MaxPower'])) + '</td>'
                + '<td class="num">' + str(i(r['Delay'])) + '</td>'
                + ('<td>' + E(r['Descr']) + '</td>' if show_descr else '') + '</tr>')
        headers = ['', '名称', '需求L1', '修炼1', '需求L2', '修炼2', '需求L3',
                   '修炼3', '威力', '延迟'] + (['备注'] if show_descr else [])
        blocks.append('<h2>' + JOB_NAME[job] + '技能 <span class="sub">' + str(len(sub))
                      + ' 个</span></h2>' + table(headers, rows))
    body = f"""
<h1>技能 <span class="sub">{len(skills)} 个</span></h1>
<p class="sub">按职业分组（Job 0/1/2 = 战/法/道）；修炼点 = 升到该级所需累计修炼值；
威力 = 基础值-上限值。图标帧号 = Effect×2（Delphi 客户端 FState.pas 同款规则）。</p>
{toolbar('搜索技能名…')}
{''.join(blocks)}
"""
    (out / 'skills.html').write_text(A.page('技能', body, 'skills.html', md='skills.md'), encoding='utf-8')
