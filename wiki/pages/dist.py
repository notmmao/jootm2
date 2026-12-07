# -*- coding: utf-8 -*-
"""怪物分布总表：每张图的怪物种类与数量。"""
from __future__ import annotations

from pathlib import Path

from wiki import assets as A
from wiki.core.data import Data, safe_name
from wiki.core.render import E, chip, table, toolbar


def page_dist(d: Data, out: Path) -> None:
    rows = []
    for mid in d.map_title:
        spawn = d.map_spawn.get(mid, {})
        if not spawn:
            continue
        chips = ''.join(chip(mon, f'×{cnt}',
                             ('mon/' + safe_name(mon) + '.html')
                             if mon in d.mon_by_name else None)
                        for mon, cnt in sorted(spawn.items(), key=lambda kv: -kv[1]))
        rows.append(
            '<tr data-row data-cat="all" data-search="'
            + E((d.map_name(mid) + ' ' + mid + ' ' + ' '.join(spawn)).lower()) + '">'
            + '<td><a href="maps/' + safe_name(mid) + '.html">' + E(d.map_name(mid))
            + '</a><span class="sub"> ' + E(mid) + '</span></td>'
            + '<td class="num">' + str(sum(spawn.values())) + '</td>'
            + '<td>' + chips + '</td></tr>')
    body = f"""
<h1>怪物分布 <span class="sub">{len(rows)} 张有刷怪的图</span></h1>
<p class="sub">每张图的怪物种类与数量（MonGen.txt 汇总）；点怪物看详情。搜索框可搜图名或怪物名。</p>
{toolbar('搜索地图 / 怪物名…')}
{table(['地图', '刷怪总数', '怪物分布（×数量）'], rows)}
"""
    (out / 'dist.html').write_text(A.page('怪物分布', body, 'dist.html', md='dist.md'), encoding='utf-8')
