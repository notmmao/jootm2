# -*- coding: utf-8 -*-
"""本服差异页：相对原版有意调整的公开登记表。"""
from __future__ import annotations

from pathlib import Path

from wiki import assets as A
from wiki.core.data import Data
from wiki.core.render import E, table
from wiki.data.differences import DIFF_ROWS


def page_differences(d: Data, out: Path) -> None:
    rows = ['<tr><td>' + E(date) + '</td><td>' + E(obj) + '</td><td>' + E(orig)
            + '</td><td>' + E(cur) + '</td><td>' + E(note) + '</td></tr>'
            for date, obj, orig, cur, note in DIFF_ROWS]
    body = f"""
<h1>本服差异 <span class="sub">{len(rows)} 条登记</span></h1>
<p class="sub">本服相对原版（Delphi 蓝本）有意做出的调整，经用户拍板后在此登记；
bug 修复与向原版对齐的改动不在此列。遇到「和原版不一样」时先查本页，
查无登记才按 bug 排查。</p>
{table(['日期', '对象', '原版行为', '本服调整', '动机'], rows, row_attr=False)}
"""
    (out / 'differences.html').write_text(
        A.page('本服差异', body, 'differences.html', md='differences.md'), encoding='utf-8')
