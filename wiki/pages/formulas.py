# -*- coding: utf-8 -*-
"""首页「游戏公式总览」：分类折叠表 + 技能系数速查（数据在 wiki/data/）。"""
from __future__ import annotations

from wiki.core.data import Data, i
from wiki.core.render import E, table, _frow
from wiki.data.formulas import FSTATE, FORMULA_GROUPS
from wiki.data.jobs import JOB_NAME
from wiki.data.skill_formulas import SKILL_FORMULA


def _skill_formula_table(d: Data) -> str:
    rows = []
    for r in sorted(d.skills, key=lambda x: i(x['MagId'])):
        mid = i(r['MagId'])
        need = '/'.join(str(i(r[k])) for k in ('NeedL1', 'NeedL2', 'NeedL3'))
        train = '/'.join(str(i(r[k])) for k in ('L1Train', 'L2Train', 'L3Train'))
        pw = i(r['Power'])
        mpw = i(r['MaxPower'])
        dp = i(r['DefPower'])
        dmp = i(r['DefMaxPower'])
        rows.append('<tr><td class="num">' + str(mid) + '</td><td>' + E(r['MagName'])
                    + '</td><td>' + E(JOB_NAME.get(i(r['Job']), '通用')) + '</td>'
                    + '<td class="num">' + need + '</td>'
                    + '<td class="num">' + train + '</td>'
                    + '<td class="attr">' + (f'{pw}~{mpw}' if mpw != pw else str(pw)) + '</td>'
                    + '<td class="attr">' + (f'{dp}~{dmp}' if dmp != dp else str(dp)) + '</td>'
                    + '<td class="num">' + str(i(r['Spell'])) + '+' + str(i(r['DefSpell'])) + '</td>'
                    + '<td>' + E(SKILL_FORMULA.get(mid, '—')) + '</td></tr>')
    return table(['ID', '技能', '职业', '需求等级 L1/2/3', '修炼点 L1/2/3',
                  'Power~Max', 'Def ~ DefMax', '蓝 Spell+Def', '效果式'], rows,
                 extra_attrs=' class="skilltable"')


def game_formulas(d: Data) -> str:
    """首页公式总览：8 个分类折叠 + 33 条技能系数速查表。"""
    parts = [
        '<h2>游戏公式总览</h2>',
        '<p class="sub">从火炬 Delphi 蓝本与 pyserver 现行实现逐条挖掘，由脚本生成。'
        '「本服状态」标注原版一致 / 本服口径差异 / 来自配置 / 服务端未实现；'
        '系数以当前 <code>gamedata</code> 为准。</p>',
    ]
    for idx, (title, note, rows) in enumerate(FORMULA_GROUPS):
        markup = table(['项目', '公式 / 表达式', '参数与出处', '本服状态'],
                       [_frow(*row) for row in rows], extra_attrs=' class="ftable"')
        parts.append('<details class="fgrp"' + (' open' if idx < 2 else '') + '>'
                     '<summary>' + E(title) + ' <span class="sub">' + str(len(rows))
                     + ' 条</span></summary><p class="sub">' + E(note)
                     + '</p><div class="tblscroll">' + markup + '</div></details>')
    skill_markup = _skill_formula_table(d)
    parts.append('<details class="fgrp"><summary>技能系数速查（'
                 + str(len(d.skills)) + ' 个技能）</summary>'
                 '<p class="sub">Power / DefPower 由 <code>MPow</code>、<code>GetPower</code> '
                 '掷出后代入上表公式；需求等级与修炼点来自 Magic.csv。'
                 '「蓝」列为 Spell + DefSpell。</p>'
                 '<div class="tblscroll">' + skill_markup + '</div></details>')
    return ''.join(parts)
