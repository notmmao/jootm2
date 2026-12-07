# -*- coding: utf-8 -*-
"""召唤兽升级页：规则表 + 逐级属性（按当前树模板值与服务端同款公式复算）。"""
from __future__ import annotations

from pathlib import Path

from pyserver.util import java_round as _java_round, SLAVE_UP_EXP, SLAVE_COLORS
from wiki import assets as A
from wiki.core.data import Data, i
from wiki.core.render import E, table, _frow
from wiki.data.summons import (SLAVE_SPECIAL_RACES, SLAVE_MAX_SKILL,
                               SLAVE_SUMMONS, SLAVE_RULE_ROWS)


SLAVE_STAT_HEADERS = ['经验等级', '名字颜色', '本级更多经验', 'HP上限', 'MP', 'DC',
                      'AC/MAC', '升下一级阈值']


def _slave_levels(t: dict[str, str]) -> list[list]:
    """按服务端 world.py::_apply_slave_level 同款公式复算 0~7 级属性行（纯数据）。

    HTML 表与 Markdown 表共用这一份计算，避免两条渲染路径口径漂移。
    """
    race = i(t['Race'])
    hp0 = i(t['HP'])
    mp0 = i(t['MP'])
    ac0 = i(t['AC'])
    mac0 = i(t['MAC'])
    dc0 = i(t['DC'])
    dcmax0 = i(t['DCMax'])
    beast_lv = i(t['Level'])  # 模板固有等级 = 火炬 Abil.Level
    rows = []
    for lv in range(SLAVE_MAX_SKILL * 2 + 2):  # 0~7
        if race in SLAVE_SPECIAL_RACES:
            bonus = _java_round(3 * (0.3 + lv * 0.1) * lv)
            hp = hp0 + _java_round(hp0 * (0.3 + lv * 0.1)) * lv
        else:
            bonus = 2 * lv
            hp = min(hp0 + 60 * lv, hp0 + _java_round(hp0 * 0.15) * lv)
        more = SLAVE_UP_EXP[lv] if lv < len(SLAVE_UP_EXP) else 0
        color = SLAVE_COLORS[lv] if lv < len(SLAVE_COLORS) else 255
        need = ('满级' if lv == SLAVE_MAX_SKILL * 2 + 1
                else str(100 + beast_lv * 15 + more))
        rows.append([lv, color, more, hp, mp0, f'{dc0 + bonus}-{dcmax0 + bonus}',
                     f'{ac0}/{mac0}', need])
    return rows


def _slave_stat_table(t: dict[str, str]) -> str:
    """把 _slave_levels 的行渲染成 HTML 表。"""
    rows = []
    for row in _slave_levels(t):
        cells = ''.join('<td class="num">' + str(v) + '</td>' for v in row[:7])
        rows.append('<tr data-row>' + cells + '<td>' + E(str(row[7])) + '</td></tr>')
    return table(SLAVE_STAT_HEADERS, rows, numeric_headers=True)


def page_summons(d: Data, out: Path) -> None:
    """召唤兽升级规则与逐级属性表（按当前 gamedata 树复算，随树切换）。"""
    parts = [
        '<h1>召唤兽升级</h1>',
        '<p class="sub">骷髅 / 神兽 / 诱惑怪共用一套升级规则与召唤池。'
        '等级上限 = 施法技能等级 × 2 + 1，技能满级 3 → <b>7 级</b>（公式推导，火炬源码无「7 级」字面）。'
        '下表数值由 <code>wiki/gen_website.py</code> 读当前树的 <code>Monster.csv</code> '
        '模板基础值，按服务端 <code>world.py::_apply_slave_level</code> 同款公式在生成时复算，'
        '切换数据树会同步更新。</p>',
        '<div class="tblscroll">' + table(['项目', '公式 / 规则', '参数与出处', '本服状态'],
                                          [_frow(*r) for r in SLAVE_RULE_ROWS])
        + '</div>',
    ]
    for tname, skill, desc in SLAVE_SUMMONS:
        t = d.mon_by_name.get(tname)
        if t is None:
            continue
        parts.append('<h2>' + E(tname) + ' <span class="sub">· ' + E(skill) + '</span></h2>')
        parts.append('<p class="sub">' + E(desc)
                     + ' · 模板：Race=' + str(i(t['Race']))
                     + ' / Lv=' + str(i(t['Level']))
                     + ' / 基础 HP=' + str(i(t['HP']))
                     + ' / 基础 DC=' + str(i(t['DC'])) + '-' + str(i(t['DCMax']))
                     + ' / AC=' + str(i(t['AC'])) + '/' + str(i(t['MAC'])) + '</p>')
        parts.append('<div class="tblscroll">' + _slave_stat_table(t) + '</div>')

    parts.extend([
        '<h2>经验阈值速查</h2>',
        '<p class="sub">单次升级阈值 NextExp = 100 + 宝宝<b>模板等级</b> × 15 + 本级 more'
        '（火炬 ObjBase.pas:3674-3676）。宝宝每击杀一只怪获得「该怪等级」点经验（不是怪的 Exp 字段）；'
        '累加后<b>严格大于</b> NextExp 才升级，单次击杀最多升一级，余量结转。下表按宝宝模板等级列出各级阈值：</p>',
    ])
    exp_rows = []
    for beast_level in (5, 15, 32, 50, 60):
        vals = [str(100 + beast_level * 15 + (SLAVE_UP_EXP[lv] if lv < len(SLAVE_UP_EXP) else 0))
                for lv in range(1, SLAVE_MAX_SKILL * 2 + 1)]
        exp_rows.append('<tr data-row><td class="num">' + str(beast_level) + '</td>'
                        + ''.join('<td class="num">' + v + '</td>' for v in vals) + '</tr>')
    parts.append('<div class="tblscroll">' + table(
        ['宝宝模板等级', '→1级'] + ['→' + str(x) + ' 级' for x in range(2, 8)],
        exp_rows, numeric_headers=True) + '</div>')
    parts.append('<p class="sub">阈值只由<b>宝宝自身模板等级</b>决定，与被杀怪等级无关；'
                 '宝宝每击杀一只怪获得「该怪等级」点经验，累加越过阈值即升一级（一级一级升，'
                 '多余经验结转）。变异骷髅模板 Lv15 → 阈值 325/325/375/425/525/625/925；'
                 '神兽 Lv32 → 580/580/630/680/780/880/1180。</p>')

    parts.extend([
        '<h2>与火炬原版的对齐情况</h2>',
        '<p class="sub">下表两处口径曾为本服差异，已于 2026-12-07 按用户拍板还原火炬设定：</p>',
        '<div class="tblscroll">' + table(['规则项', '火炬原版', '本服现行', '状态'], [
            '<tr data-row><td>升级阈值基数</td><td>100 + 宝宝自身等级 × 15 + more</td>'
            '<td>100 + <b>宝宝自身等级</b> × 15 + more（<code>world.py:_gain_slave_exp</code>）</td>'
            '<td><span class="fst fst-ok">已对齐</span></td></tr>',
            '<tr data-row><td>召唤初始等级</td><td> SlaveExpLevel = 技能等级（3 级技能起手 3 级）</td>'
            '<td>召唤时 <code>slave_exp_level = lv</code> 并即时复算属性（<code>handlers_combat.py</code>）</td>'
            '<td><span class="fst fst-ok">已对齐</span></td></tr>',
        ]) + '</div>',
        '<p class="sub">权威依据：火炬 <code>ObjBase.pas:3670-3726</code>（GainSlaveExp / '
        'ApplySlaveLevelAbilitys）、<code>ObjBase.pas:5991-5993</code>（MakeSlave 初始等级 + 属性复算）、'
        '<code>LocalDB.pas:276</code>（MaxTrainLevel=3）、'
        '<code>Magic.pas:960/125</code>（神兽 / 诱惑容量）；本服 '
        '<code>world.py:4100-4134</code>、<code>handlers_combat.py:25/1699/1942</code>。'
        '诱惑之光火炬 <code>Magic.pas:127</code> 的 <code>SlaveExpLevel := 0</code> 被注释，'
        '即诱惑怪沿用原怪等级（通常为 0），本服一致。召唤池容量固定 5 是用户拍板定制；详见 HANDOFF §247。</p>',
    ])
    (out / 'summons.html').write_text(
        A.page('召唤兽', ''.join(parts), 'summons.html', md='summons.md'), encoding='utf-8')
