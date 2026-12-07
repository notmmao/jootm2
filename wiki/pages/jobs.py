# -*- coding: utf-8 -*-
"""首页「三职业基础数据」：初始属性 / 升级提升 / 关键等级 / 完整经验表。"""
from __future__ import annotations

from pyserver.util import delphi_round as _round
from wiki.core.data import NEED_EXPS
from wiki.core.render import E, table
from wiki.data.jobs import JOB_NAME_LIST, WEIGHT_DIV, WEAR_DIV, HAND_DIV


def job_growth(job: int, level: int) -> dict[str, int | tuple[int, int]]:
    """按火炬源码推导某职业某等级的基础属性（不含装备、Buff、奖励点）。"""
    L = level
    if job == 0:
        hp = 14 + _round((L / 4 + 4.5 + L / 20) * L)
        mp = 11 + _round(L * 3.5)
        dc = (max(L // 5 - 1, 1), max(1, L // 5))
        mc = sc = (0, 0)
        ac, mac = (0, L // 7), (0, 0)
    elif job == 1:
        hp = 14 + _round((L / 15 + 1.8) * L)
        mp = 13 + _round((L / 5 + 2) * 2.2 * L)
        n = L // 7
        dc = mc = (max(n - 1, 0), max(1, n))
        sc, ac, mac = (0, 0), (0, 0), (0, 0)
    else:
        hp = 14 + _round((L / 6 + 2.5) * L)
        mp = 13 + _round((L / 8) * 2.2 * L)
        n = L // 7
        dc = (max(n - 1, 0), max(1, n))
        mc, ac = (0, 0), (0, 0)
        sc = dc
        n = _round(L / 6)
        mac = (n // 2, n + 1)
    return {'hp': hp, 'mp': mp, 'dc': dc, 'mc': mc, 'sc': sc, 'ac': ac, 'mac': mac,
            'weight': 50 + _round((L / WEIGHT_DIV[job]) * L),
            'wear': 15 + _round((L / WEAR_DIV[job]) * L),
            'hand': min(255, 12 + _round((L / HAND_DIV[job]) * L))}


def rng_text(v: tuple[int, int]) -> str:
    return '0' if v == (0, 0) else f'{v[0]}-{v[1]}'


def job_basics() -> str:
    """首页三段：初始属性 / 升级提升 / 升级经验表。"""
    init_rows = []
    for jid, jn in JOB_NAME_LIST:
        s = job_growth(jid, 1)
        init_rows.append('<tr><td>' + jn + '</td>'
                         + ''.join('<td class="num">' + str(k) + '</td>'
                                   for k in (s['hp'], s['mp'], rng_text(s['dc']),
                                             rng_text(s['mc']), rng_text(s['sc']),
                                             rng_text(s['ac']), rng_text(s['mac']),
                                             s['weight'], s['wear'], s['hand']))
                         + '</tr>')
    init_tbl = table(['职业', 'HP', 'MP', '攻击 DC', '魔法 MC', '道术 SC', '防御 AC',
                      '魔防 MAC', '负重', '穿戴', '腕力'], init_rows)

    formula_rows = [
        '<tr><td>战士</td><td class="attr">14 + Round((L/4 + 4.5 + L/20)×L)</td>'
        '<td class="attr">11 + Round(3.5×L)</td>'
        '<td class="attr">DC = max(L div 5 − 1, 1) ~ max(1, L div 5)；AC 上限 L div 7</td></tr>',
        '<tr><td>法师</td><td class="attr">14 + Round((L/15 + 1.8)×L)</td>'
        '<td class="attr">13 + Round((L/5 + 2)×2.2×L)</td>'
        '<td class="attr">DC / MC = max(n−1, 0) ~ max(1, n)，n = L div 7</td></tr>',
        '<tr><td>道士</td><td class="attr">14 + Round((L/6 + 2.5)×L)</td>'
        '<td class="attr">13 + Round((L/8)×2.2×L)</td>'
        '<td class="attr">DC / SC 同上（n = L div 7）；MAC = Round(L/6) div 2 ~ +1</td></tr>',
    ]
    formula_tbl = table(['职业', '最大 HP 公式', '最大 MP 公式', '攻魔道 / 防具属性'], formula_rows)

    lv_samples = (1, 2, 5, 10, 20, 30, 40)
    grow_rows = []
    for L in lv_samples:
        row = ['<tr><td class="num" data-v="' + str(L) + '">' + str(L) + '</td>']
        for jid, _ in JOB_NAME_LIST:
            s = job_growth(jid, L)
            main = ('dc', 'mc', 'sc')[jid]
            row += ['<td class="num">' + str(s['hp']) + '</td>',
                    '<td class="num">' + str(s['mp']) + '</td>',
                    '<td class="num">' + rng_text(s[main]) + '</td>']
        grow_rows.append(''.join(row) + '</tr>')
    grow_tbl = table(['等级', '战 HP', '战 MP', '战 攻', '法 HP', '法 MP', '法 魔',
                      '道 HP', '道 MP', '道 道'], grow_rows)

    cum = 0
    exp_rows = []
    for lv, need in enumerate(NEED_EXPS, start=1):
        cum += need
        exp_rows.append('<tr><td class="num" data-v="' + str(lv) + '">' + str(lv) + '</td>'
                        '<td class="num" data-v="' + str(need) + '">' + f'{need:,}' + '</td>'
                        '<td class="num" data-v="' + str(cum) + '">' + f'{cum:,}' + '</td></tr>')
    exp_tbl = table(['等级', '本级所需经验', '累计经验（从 1 级起）'], exp_rows)
    marks = ' · '.join(f'Lv{n} {NEED_EXPS[n-1]:,}' for n in (10, 20, 30, 40, 50))

    return f"""
<h2>三职业基础数据</h2>
<p class="sub">按原版 1.76（火炬源码）公式推导：<code>ObjBase.pas:4159-4222 RecalcLevelAbilitys</code>
取 <code>$ELSE</code> 分支（cfg 未开 <code>FOR_ABIL_POINT</code>）；<code>Round</code> 为 Delphi 银行家舍入。
<b>升级不回满血蓝</b>，只按新等级整表重算属性（<code>ObjBase.pas:4219-4220</code>）。
<b>本服状态</b>：HP/MP/攻魔道已按本表原版曲线实现（<code>world.level_max_hp/max_mp/level_dc</code>），与本表一致；装备加值在曲线结果上叠加（HP/MP 65535 封顶）。</p>
<h3>初始属性（Lv1）</h3>
<div class="tblscroll">{init_tbl}</div>
<h3>升级带来的提升</h3>
<p class="sub">HP / MP / 攻魔道按等级重算（阶梯式增长，非每级固定）；负重 = 50 + Round(L²/div)，div 战士 3 / 法师 5 / 道士 4；穿戴 divisor 20 / 100 / 50、腕力 divisor 13 / 90 / 42（战士腕力 255 封顶）。</p>
<div class="tblscroll">{formula_tbl}</div>
<p class="sub">代入公式得到的关键等级数值（不含装备）：</p>
<div class="tblscroll">{grow_tbl}</div>
<h3>升级所需经验</h3>
<p class="sub">原版写死 101 项常量表 <code>M2Share.pas:71-176 NEEDEXPS</code>，无公式；<code>NEEDEXPS[n]</code> = 从 n 级升到 n+1 级所需经验，<b>不是累计值</b>。本服 <code>pyserver.world.NEED_EXPS</code> 与之逐值一致。关键节点：{marks}。</p>
<details><summary>展开完整经验表（1–101 级）</summary><div class="tblscroll">{exp_tbl}</div></details>
"""
