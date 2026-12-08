# -*- coding: utf-8 -*-
"""llms.txt 接入（llmstxt.org v2.1）。

产出三类文件，全部由数据树生成，不手写：
- 根 `llms.txt`：精选聚合页入口 + 使用说明 + 分区索引指引；
- 聚合页与明细页的 `.md` 版本（与 HTML 同 URL，仅扩展名不同）；
- 分区 `maps/llms.txt` / `mon/llms.txt` / `npc/llms.txt`：覆盖各自目录下的全部明细页。

规范要点（https://llmstxt.org/index.md v2.1）：
- H1 是唯一必需段；blockquote 摘要、`Base URL:` 行、说明块、H2 文件列表均为可选；
- 文件列表项 = `[名称](url)` + 可选 `: 说明`；
- 页面用 `rel="alternate" type="text/markdown"` 指向 .md、`rel="describedby"` 指向覆盖它的 llms.txt；
- llms.txt 是「精选导览」，不是 sitemap 替代品 —— 明细页交给分区索引。
"""
from __future__ import annotations

from pathlib import Path

from wiki.core.data import Data, NEED_EXPS, i, norm_item, safe_name
from wiki.core.render import _calc_rate, _rate_text
from wiki.data.differences import DIFF_ROWS
from wiki.data.formulas import FSTATE, FORMULA_GROUPS
from wiki.data.jobs import JOB_NAME, JOB_NAME_LIST
from wiki.data.mapinfo_flags import FLAG_INFO, MAPINFO_FLAGS
from wiki.data.skill_formulas import SKILL_FORMULA
from wiki.data.summons import SLAVE_MAX_SKILL, SLAVE_RULE_ROWS, SLAVE_SUMMONS
from wiki.pages.jobs import job_growth, rng_text

# 线上规范地址（list2 静态站）；分区文件省略 Base URL，改为按自身 URL 解析相对链接，
# 这样同一份产物挂在阿里云 /site 下也能正确解析。
BASE_URL = 'https://list.notmmao.com/mir2-wiki/'


# ---------------------------------------------------------------- 基础工具

def _cell(v) -> str:
    """表格单元格：转义竖线，None/空串显示为 —。"""
    s = '' if v is None else str(v)
    s = s.replace('|', r'\|').replace('\n', ' ')
    return s if s else '—'


def md_table(headers: list[str], rows: list[list]) -> str:
    """标准 Markdown 表格；rows 为原始值（由 _cell 统一转义）。"""
    out = ['| ' + ' | '.join(_cell(h) for h in headers) + ' |',
           '|' + '|'.join('---' for _ in headers) + '|']
    for r in rows:
        out.append('| ' + ' | '.join(_cell(c) for c in r) + ' |')
    return '\n'.join(out)


def _md_link(text: str, href: str) -> str:
    return f'[{text}]({href})'


def _head(title: str, summary: str) -> list[str]:
    return [f'# {title}', '', f'> {summary}', '']


# ---------------------------------------------------------------- 聚合页 .md

def md_index(d: Data) -> str:
    L = _head('传奇数据库（jootm2 wiki）',
              '由脚本从 gamedata 数据树生成的传奇（Mir2）数据库：物品、技能、怪物、地图、'
              'NPC、掉落表与游戏公式总览。本页为首页的 Markdown 版本，数值与 HTML 版同源。')
    L += [f'当前树共 {len(d.items)} 件物品 · {len(d.skills)} 个技能 · {len(d.monsters)} 种怪物 · '
          f'{len(d.map_title)} 张地图 · {len(d.npc_by_name)} 个 NPC · {len(d.drops)} 张掉落表。', '']

    L += ['## 三职业基础数据', '',
          '按原版 1.76（火炬源码）公式推导：`ObjBase.pas:4159-4222 RecalcLevelAbilitys` 取 '
          '`$ELSE` 分支（cfg 未开 `FOR_ABIL_POINT`）；`Round` 为 Delphi 银行家舍入。'
          '升级不回满血蓝，只按新等级整表重算属性（`ObjBase.pas:4219-4220`）。', '']

    init_rows = []
    for jid, jn in JOB_NAME_LIST:
        s = job_growth(jid, 1)
        init_rows.append([jn, s['hp'], s['mp'], rng_text(s['dc']), rng_text(s['mc']),
                          rng_text(s['sc']), rng_text(s['ac']), rng_text(s['mac']),
                          s['weight'], s['wear'], s['hand']])
    L += ['### 初始属性（Lv1）', '',
          md_table(['职业', 'HP', 'MP', '攻击 DC', '魔法 MC', '道术 SC', '防御 AC',
                    '魔防 MAC', '负重', '穿戴', '腕力'], init_rows), '']

    L += ['### 升级带来的提升', '',
          md_table(['职业', '最大 HP 公式', '最大 MP 公式', '攻魔道 / 防具属性'], [
              ['战士', '14 + Round((L/4 + 4.5 + L/20)×L)', '11 + Round(3.5×L)',
               'DC = max(L div 5 − 1, 1) ~ max(1, L div 5)；AC 上限 L div 7'],
              ['法师', '14 + Round((L/15 + 1.8)×L)', '13 + Round((L/5 + 2)×2.2×L)',
               'DC / MC = max(n−1, 0) ~ max(1, n)，n = L div 7'],
              ['道士', '14 + Round((L/6 + 2.5)×L)', '13 + Round((L/8)×2.2×L)',
               'DC / SC 同上（n = L div 7）；MAC = Round(L/6) div 2 ~ +1'],
          ]), '']

    grow_rows = []
    for lv in (1, 2, 5, 10, 20, 30, 40):
        row = [lv]
        for jid, _ in JOB_NAME_LIST:
            s = job_growth(jid, lv)
            main = ('dc', 'mc', 'sc')[jid]
            row += [s['hp'], s['mp'], rng_text(s[main])]
        grow_rows.append(row)
    L += ['关键等级代入值（不含装备）：', '',
          md_table(['等级', '战 HP', '战 MP', '战 攻', '法 HP', '法 MP', '法 魔',
                    '道 HP', '道 MP', '道 道'], grow_rows), '']

    exp_rows, cum = [], 0
    for lv, need in enumerate(NEED_EXPS, start=1):
        cum += need
        exp_rows.append([lv, need, cum])
    L += ['### 升级所需经验', '',
          '原版写死 101 项常量表 `M2Share.pas:71-176 NEEDEXPS`，无公式；'
          '`NEEDEXPS[n]` = 从 n 级升到 n+1 级所需经验，**不是累计值**。'
          '本服 `pyserver.world.NEED_EXPS` 与之逐值一致。', '',
          md_table(['等级', '本级所需经验', '累计经验（从 1 级起）'], exp_rows), '']

    L += ['## 游戏公式总览', '',
          '从火炬 Delphi 蓝本与 pyserver 现行实现逐条挖掘。'
          '「本服状态」标注原版一致 / 本服口径差异 / 来自配置 / 服务端未实现；'
          '系数以当前 gamedata 为准。', '']
    for title, note, rows in FORMULA_GROUPS:
        L += [f'### {title}', '', note, '',
              md_table(['项目', '公式 / 表达式', '参数与出处', '本服状态'],
                       [[n, e, t, FSTATE[st][0]] for n, e, t, st in rows]), '']

    skill_rows = []
    for r in sorted(d.skills, key=lambda x: i(x['MagId'])):
        mid = i(r['MagId'])
        pw, mpw = i(r['Power']), i(r['MaxPower'])
        dp, dmp = i(r['DefPower']), i(r['DefMaxPower'])
        skill_rows.append([
            mid, r['MagName'], JOB_NAME.get(i(r['Job']), '通用'),
            '/'.join(str(i(r[k])) for k in ('NeedL1', 'NeedL2', 'NeedL3')),
            '/'.join(str(i(r[k])) for k in ('L1Train', 'L2Train', 'L3Train')),
            f'{pw}~{mpw}' if mpw != pw else pw,
            f'{dp}~{dmp}' if dmp != dp else dp,
            f"{i(r['Spell'])}+{i(r['DefSpell'])}",
            SKILL_FORMULA.get(mid, '—')])
    L += [f'### 技能系数速查（{len(d.skills)} 个技能）', '',
          'Power / DefPower 由 `MPow`、`GetPower` 掷出后代入上表公式；'
          '需求等级与修炼点来自 Magic.csv。「蓝」列为 Spell + DefSpell。', '',
          md_table(['ID', '技能', '职业', '需求等级 L1/2/3', '修炼点 L1/2/3',
                    'Power~Max', 'Def ~ DefMax', '蓝 Spell+Def', '效果式'], skill_rows), '']
    return '\n'.join(L)


def md_items(d: Data) -> str:
    L = _head(f'物品（{len(d.items)} 件）',
              '物品列表的 Markdown 版本：分类 / 属性 / 需求 / 重量 / 耐久 / 价格。'
              '分类口径见 HTML 版说明（武器 = StdMode 5/6，装备粗分为衣服/头盔/首饰/其他）。')
    rows = []
    for r in sorted(d.items, key=lambda x: i(x['Idx'])):
        cat, sub = d.item_cat(r)
        rows.append([i(r['Idx']), r['Name'], f'{cat} / {sub}', d.item_attr(r),
                     d.item_need(r), i(r['Weight']), i(r['DuraMax']), i(r['Price'])])
    L += [md_table(['Idx', '名称', '分类', '属性', '需求', '重量', '耐久', '价格'], rows), '']
    return '\n'.join(L)


def md_skills(d: Data) -> str:
    L = _head(f'技能（{len(d.skills)} 个）',
              '技能列表的 Markdown 版本：按职业分组（Job 0/1/2 = 战/法/道）；'
              '修炼点 = 升到该级所需累计修炼值；威力 = 基础值-上限值。')
    seen, skills = set(), []
    for r in d.skills:
        key = tuple(r.values())
        if key not in seen:
            seen.add(key)
            skills.append(r)
    for job in (0, 1, 2):
        sub = [r for r in skills if i(r['Job']) == job]
        if not sub:
            continue
        L += [f'## {JOB_NAME[job]}技能（{len(sub)} 个）', '']
        rows = []
        for r in sorted(sub, key=lambda x: i(x['MagId'])):
            rows.append([i(r['MagId']), r['MagName'], i(r['NeedL1']), i(r['L1Train']),
                         i(r['NeedL2']), i(r['L2Train']), i(r['NeedL3']), i(r['L3Train']),
                         f"{i(r['Power'])}-{i(r['MaxPower'])}", i(r['Delay']),
                         r['Descr'].strip()])
        L += [md_table(['ID', '名称', '需求L1', '修炼1', '需求L2', '修炼2', '需求L3',
                        '修炼3', '威力', '延迟', '备注'], rows), '']
    return '\n'.join(L)


def md_monsters(d: Data) -> str:
    L = _head(f'怪物（{len(d.monsters)} 种）',
              '怪物列表的 Markdown 版本：属性来自怪物 CSV；分布图数 = 刷怪表中出现的图数；'
              '掉落种类 = 掉落行数。每只怪另有明细页（见 mon/llms.txt）。')
    rows = []
    for r in sorted(d.monsters, key=lambda x: (i(x['Level']), x['Name'])):
        name = r['Name'].strip()
        rows.append([
            _md_link(name, f'mon/{safe_name(name)}.md'), i(r['Level']), i(r['HP']),
            i(r['Exp']), i(r['AC']), i(r['MAC']),
            f"{i(r['DC'])}-{i(r['DCMax'])}", f"{i(r['MC'])}/{i(r['SC'])}",
            len(d.mon_map_total.get(name, {})), len(d.drops.get(name, []))])
    L += [md_table(['名称', '等级', 'HP', '经验', '防', '魔防', '攻', '魔/道',
                    '分布图数', '掉落种类'], rows), '']
    return '\n'.join(L)


def md_maps(d: Data) -> str:
    L = _head(f'地图（{len(d.map_title)} 张）',
              '地图列表的 Markdown 版本：尺寸读自 .map 文件头；刷新(分)取 MonGen 第 7 列 '
              'ZenTime（同一图多档以 / 分隔）。每张图另有明细页（见 maps/llms.txt）。')
    rows, n_nomap = [], 0
    for mid in d.map_title:
        size = d.map_size.get(mid)
        if size is None:
            n_nomap += 1
            continue
        spawn = d.map_spawn.get(mid, {})
        ivs = sorted({v for vals in d.map_spawn_iv.get(mid, {}).values() for v in vals if v > 0})
        rows.append([
            _md_link(d.map_name(mid), f'maps/{safe_name(mid)}.md'), mid,
            ' '.join(t.split('(')[0] for t in d.map_flags.get(mid, ())) or '—',
            f'{size[0]}×{size[1]}', len(spawn), sum(spawn.values()),
            '/'.join(str(v) for v in ivs) or '—',
            len(d.map_npcs.get(mid, [])), len(d.gates_from.get(mid, []))])
    L += [f'另有 {n_nomap} 张只有 MapInfo 登记、客户端资源里没有 .map 文件'
          '（数据包缺文件，非站点引用错误），不列入本表——其明细页仍可由其它地图的出入口链接到达。', '',
          md_table(['名称', '图号', '标志', '尺寸', '怪物种类', '刷怪总数', '刷新(分)',
                    'NPC', '出口'], rows), '']

    used: dict[str, int] = {}
    for toks in d.map_flags.values():
        for t in toks:
            used[t.split('(')[0]] = used.get(t.split('(')[0], 0) + 1
    L += ['## MapInfo 地图标志', '',
          'MapInfo.txt 中 `[地图号 地图名]` 行 ] 之后的标志段，空白分隔、可带括号参数'
          '（如 `NORECONNECT(0100)`）。效果与出处以火炬 Delphi 蓝本为准；'
          '「本服状态」指 pyserver 是否消费该标志。', '',
          md_table(['标志', '效果', '参数与出处', '本服使用(图)', '本服状态'],
                   [[t, eff, note, used.get(t.split('(')[0]) or '—', FSTATE[st][0]]
                    for t, eff, note, st in MAPINFO_FLAGS]), '']
    return '\n'.join(L)


def md_npcs(d: Data) -> str:
    L = _head(f'NPC（{len(d.npc_by_name)} 个）',
              'NPC 列表的 Markdown 版本：来源 Npcs.txt / MerChant.txt；'
              '商品来自 Market_Def 与 Npc_Def 脚本的 [goods] 段。每个 NPC 另有明细页（见 npc/llms.txt）。')
    rows = []
    for name in sorted(d.npc_by_name):
        locs = d.npc_by_name[name]
        goods = d.npc_goods.get(name, [])
        kind = '商人' if any(x['merchant'] for x in locs) else '固定 NPC'
        maps = sorted({x['map'] for x in locs})
        rows.append([_md_link(name, f'npc/{safe_name(name)}.md'), kind, len(locs),
                     ' '.join(d.map_name(m) for m in maps), len(goods) or '—'])
    L += [md_table(['名称', '类型', '位置数', '所在地图', '商品数'], rows), '']
    return '\n'.join(L)


def md_dist(d: Data) -> str:
    L = _head('怪物分布',
              '每张图的怪物种类与数量（MonGen.txt 汇总）的 Markdown 版本。')
    rows = []
    for mid in d.map_title:
        spawn = d.map_spawn.get(mid, {})
        if not spawn:
            continue
        chips = '、'.join(f'{mon}×{cnt}'
                          for mon, cnt in sorted(spawn.items(), key=lambda kv: -kv[1]))
        rows.append([_md_link(d.map_name(mid), f'maps/{safe_name(mid)}.md'), mid,
                     sum(spawn.values()), chips])
    L += [md_table(['地图', '图号', '刷怪总数', '怪物分布（×数量）'], rows), '']
    return '\n'.join(L)


def md_drops(d: Data) -> str:
    L = _head('掉落',
              '掉落表的 Markdown 版本：来源 MonItems/*.txt。爆率列为原表 `1/N` 的计算后百分比'
              '（当前倍率均为 1）。')
    L += ['## 按怪物', '']
    rows = []
    for mon, entries in sorted(d.drops.items(), key=lambda kv: -len(kv[1])):
        items = '、'.join(
            f"{item}（{rate}→{_rate_text(rate)}" + (f'×{qty}' if qty != 1 else '') + '）'
            for rate, item, qty in entries)
        rows.append([_md_link(mon, f'mon/{safe_name(mon)}.md')
                     if mon in d.mon_by_name else mon, len(entries), items])
    L += [md_table(['怪物', '掉落种类', '掉落物（原表概率 → 计算后爆率）'], rows), '']

    L += ['## 按物品', '']
    rows = []
    for item, recs in sorted(d.item_dropped_by.items()):
        it = d.item_by_name.get(item)
        name = it['Name'] if it else item
        ordered = sorted(recs, key=lambda x: -_calc_rate(x[1]))
        srcs = '、'.join(f'{m}（{r}→{_rate_text(r)}）' for m, r in ordered)
        best = max((_calc_rate(r) for _, r in recs), default=0.0)
        rows.append([name, _rate_text(best) if best else '—', len(recs), srcs])
    L += [md_table(['物品', '最高计算后爆率', '来源数', '掉落来源（原表概率 → 计算后爆率）'], rows), '']
    return '\n'.join(L)


def md_differences(d: Data) -> str:
    L = _head('本服差异',
              '本服相对原版（Delphi 蓝本）有意做出的调整登记表（Markdown 版本，与 HTML 版同源）。'
              'bug 修复与向原版对齐的改动不在此列。')
    L += [md_table(['日期', '对象', '原版行为', '本服调整', '动机'],
                   [list(r) for r in DIFF_ROWS]), '']
    return '\n'.join(L)


def md_mods(d: Data) -> str:
    from wiki.pages.mods import load_mods
    rows = load_mods()
    L = _head('模组',
              '线上启用的 mod 内容包清单（Markdown 版本，与 HTML 版同源，按部署顺序）：'
              '来源 mods.server.json，本地未启用的不列。')
    L += [md_table(['mod', '名称', '版本', '简介'],
                   [[r['id'], r['name'], r['version'], r['desc']] for r in rows]), '']
    return '\n'.join(L)


def md_summons(d: Data) -> str:
    L = _head('召唤兽升级',
              '骷髅 / 神兽 / 诱惑怪共用一套升级规则与召唤池。等级上限 = 施法技能等级 × 2 + 1，'
              f'技能满级 {SLAVE_MAX_SKILL} → {SLAVE_MAX_SKILL * 2 + 1} 级'
              '（公式推导，火炬源码无该字面）。数值按当前树 Monster.csv 模板基础值、'
              '用服务端同款公式在生成时复算。')
    L += ['## 升级规则', '',
          md_table(['项目', '公式 / 规则', '参数与出处', '本服状态'],
                   [[a, b, c, FSTATE[st][0]] for a, b, c, st in SLAVE_RULE_ROWS]), '']
    for tname, skill, desc in SLAVE_SUMMONS:
        t = d.mon_by_name.get(tname)
        if t is None:
            continue
        L += [f'## {tname}（{skill}）', '', desc, '',
              f"模板：Race={i(t['Race'])} / Lv={i(t['Level'])} / 基础 HP={i(t['HP'])} / "
              f"基础 DC={i(t['DC'])}-{i(t['DCMax'])} / AC={i(t['AC'])}/{i(t['MAC'])}", '']
        from wiki.pages.summons import _slave_levels
        L += [md_table(['经验等级', '名字颜色', '本级更多经验', 'HP上限', 'MP', 'DC',
                        'AC/MAC', '升下一级阈值'], _slave_levels(t)), '']
    L += ['## 经验阈值速查', '',
          '单次升级阈值 NextExp = 100 + 宝宝**模板等级** × 15 + 本级 more'
          '（火炬 ObjBase.pas:3674-3676）。宝宝每击杀一只怪获得「该怪等级」点经验'
          '（不是怪的 Exp 字段）；累加后严格大于 NextExp 才升级，单次击杀最多升一级，余量结转。', '']
    from pyserver.util import SLAVE_UP_EXP
    rows = []
    for beast_level in (5, 15, 32, 50, 60):
        rows.append([beast_level] + [
            100 + beast_level * 15 + (SLAVE_UP_EXP[lv] if lv < len(SLAVE_UP_EXP) else 0)
            for lv in range(1, SLAVE_MAX_SKILL * 2 + 1)])
    L += [md_table(['宝宝模板等级'] + [f'→{x}级' for x in range(1, SLAVE_MAX_SKILL * 2 + 1)],
                   rows), '',
          '阈值只由**宝宝自身模板等级**决定，与被杀怪等级无关；累加越过阈值即升一级'
          '（一级一级升，多余经验结转）。', '']
    L += ['## 与火炬原版的对齐情况', '',
          '权威依据：火炬 `ObjBase.pas:3670-3726`（GainSlaveExp / ApplySlaveLevelAbilitys）、'
          '`ObjBase.pas:5991-5993`（MakeSlave 初始等级 + 属性复算）、'
          '`LocalDB.pas:276`（MaxTrainLevel=3）、`Magic.pas:960/125`（神兽 / 诱惑容量）；'
          '本服 `world.py:4100-4134`、`handlers_combat.py:25/1699/1942`。'
          '诱惑之光火炬 `Magic.pas:127` 的 `SlaveExpLevel := 0` 被注释，'
          '即诱惑怪沿用原怪等级（通常为 0），本服一致。召唤池容量固定 5 是用户拍板定制。', '']
    return '\n'.join(L)


# ---------------------------------------------------------------- 明细页 .md

def md_mon_detail(d: Data, r: dict) -> str:
    name = r['Name'].strip()
    L = _head(name, f'怪物「{name}」的明细：属性 / 分布 / 掉落（Markdown 版本）。')
    L += [md_table(['等级', 'HP', 'MP', '经验', '防', '魔防', '攻', '魔攻', '道术',
                    '速度', '准确', '攻击间隔', '不死系'],
                   [[i(r['Level']), i(r['HP']), i(r['MP']), i(r['Exp']), i(r['AC']),
                     i(r['MAC']), f"{i(r['DC'])}-{i(r['DCMax'])}", i(r['MC']), i(r['SC']),
                     i(r['Speed']), i(r['Hit']), i(r['AttackSpeed']), i(r['Undead'])]]), '']

    agg = sorted(d.mon_map_total.get(name, {}).items(), key=lambda kv: -kv[1])
    L += [f'## 分布（{len(agg)} 张图 · 共 {sum(c for _, c in agg)} 只）', '']
    if agg:
        rows = []
        for mid, cnt in agg:
            pts = [s for s in d.mon_spawn.get(name, []) if s[0] == mid]
            rows.append([_md_link(d.map_name(mid), f'../maps/{safe_name(mid)}.md'), mid,
                         cnt, len(pts)])
        L += [md_table(['地图', '图号', '数量', '刷新点'], rows), '']
    else:
        L += ['本树刷怪表未配置该怪物。', '']

    entries = d.drops.get(name, [])
    L += [f'## 掉落（{len(entries)} 行）', '']
    if entries:
        rows = []
        for rate, item, qty in entries:
            it = d.item_by_name.get(norm_item(item))
            rows.append([item if it else f'{item}（模板库无此物）', rate,
                         _rate_text(rate), qty])
        L += [md_table(['物品', '原表概率', '计算后爆率', '数量'], rows), '']
    else:
        L += ['无掉落配置。', '']
    return '\n'.join(L)


def md_map_detail(d: Data, mid: str) -> str:
    size = d.map_size.get(mid)
    spawn = d.map_spawn.get(mid, {})
    L = _head(f'{d.map_name(mid)}（图号 {mid}）',
              f'地图「{d.map_name(mid)}」的明细：刷怪分布 / NPC / 出入口（Markdown 版本）。')
    L += [f"尺寸 {f'{size[0]}×{size[1]}' if size else '未知'} · 刷怪 {sum(spawn.values())} 只 · "
          f"种类 {len(spawn)} · NPC {len(d.map_npcs.get(mid, []))}", '']
    toks = d.map_flags.get(mid)
    if toks:
        tips = []
        for t in toks:
            info = FLAG_INFO.get(t.split('(')[0])
            tips.append(f'`{t}`' + (f'（{info[0]}；本服：{FSTATE[info[2]][0]}）' if info else ''))
        L += ['MapInfo 标志：' + ' '.join(tips), '']

    L += ['## 刷怪分布', '']
    if spawn:
        rows = []
        for mon, cnt in sorted(spawn.items(), key=lambda kv: -kv[1]):
            m = d.mon_by_name.get(mon)
            ivs = sorted(v for v in d.map_spawn_iv.get(mid, {}).get(mon, ()) if v > 0)
            rows.append([_md_link(mon, f'../mon/{safe_name(mon)}.md')
                         if mon in d.mon_by_name else mon,
                         str(i(m['Level'])) if m else '—', cnt,
                         '/'.join(str(v) for v in ivs) or '—'])
        L += [md_table(['怪物', '等级', '数量', '刷新(分)'], rows), '']
    else:
        L += ['本图无刷怪配置。', '']

    L += ['## NPC', '']
    npcs = d.map_npcs.get(mid, [])
    if npcs:
        L += [md_table(['名称', 'X', 'Y'],
                       [[_md_link(nm, f'../npc/{safe_name(nm)}.md')
                         if nm in d.npc_by_name else nm, x, y] for nm, x, y in npcs]), '']
    else:
        L += ['无。', '']

    L += ['## 出入口', '']
    gate_rows = [['出口', f'{g[1]},{g[2]}', d.map_name(g[3]), g[3], f'{g[4]},{g[5]}']
                 for g in d.gates_from.get(mid, [])]
    gate_rows += [['入口', f'{g[4]},{g[5]}', d.map_name(g[0]), g[0], f'{g[1]},{g[2]}']
                  for g in d.gates_to.get(mid, [])]
    L += ([md_table(['方向', '本图坐标', '目标地图', '目标图号', '目标坐标'], gate_rows), '']
          if gate_rows else ['无。', ''])
    return '\n'.join(L)


def md_npc_detail(d: Data, name: str) -> str:
    locs = d.npc_by_name[name]
    goods = d.npc_goods.get(name, [])
    kind = '商人' if any(x['merchant'] for x in locs) else '固定 NPC'
    L = _head(name, f'NPC「{name}」的明细：位置 / 售卖商品（Markdown 版本）。')
    L += [f'类型：{kind} · 位置 {len(locs)} 处 · 商品 {len(goods)}', '',
          '## 位置', '',
          md_table(['地图', '图号', 'X', 'Y', '脚本'],
                   [[_md_link(d.map_name(x['map']), f'../maps/{safe_name(x["map"])}.md'),
                     x['map'], x['x'], x['y'], x['script']]
                    for x in sorted(locs, key=lambda r: (r['map'], r['x'], r['y']))]), '',
          '## 售卖商品', '',
          '售价 = 原价 × 1.1 × 脚本倍率（Delphi ObjNpc.pas CheckItemPrice/GetUserPrice 同款链路）。', '']
    if goods:
        rows = []
        for g in goods:
            it = d.item_by_name.get(norm_item(g['name']))
            rows.append([g['name'] if it else f"{g['name']}（模板库无此物）",
                         g['price'], g['stock']])
        L += [md_table(['名称', '售价', '库存'], rows), '']
    else:
        L += ['该 NPC 无商品出售（或脚本无 [goods] 段）。', '']
    return '\n'.join(L)


# ---------------------------------------------------------------- llms.txt 索引

def root_llms_txt(d: Data) -> str:
    n_maps = sum(1 for mid in d.map_title if mid in d.map_size)
    L = ['# 传奇数据库（jootm2 wiki）', '',
         '> 由脚本从 gamedata 数据树自动生成的传奇（Mir2）数据库静态站：'
         '物品、技能、怪物、地图、NPC、掉落表与游戏公式总览。'
         '所有数值与线上服务端同源，改数据后重跑生成器即可，不手改页面。', '',
         f'Base URL: {BASE_URL}', '',
         '使用说明：', '',
         '- 每个聚合页都提供同名 `.md` 版本（`index.md`、`items.md` …），内容与 HTML 版同源，'
         '代理可直接读取 Markdown，无需解析 HTML。',
         '- 明细页（每张地图 / 每只怪物 / 每个 NPC）由分区索引覆盖：'
         '`maps/llms.txt`、`mon/llms.txt`、`npc/llms.txt`，各自列出该目录下全部明细页的 `.md`。',
         '- 掉落爆率为原表 `1/N` 乘配置倍率；「计算后爆率」按当前 `config/game_rates.json` 计算。',
         '- 展示内容经 `config/content_policy.json` 剥离「我本沉默」私服内容；'
         '地图页不标注守卫/摆设型怪（弓箭护卫、练功师等）的刷新点。', '',
         '## 核心页面', '',
         f'- [首页：职业基础数据与游戏公式总览](index.md): 三职业成长公式、'
         f'{sum(len(rows) for _, _, rows in FORMULA_GROUPS)} 条游戏公式、'
         f'{len(d.skills)} 条技能系数速查、全局检索',
         f'- [物品](items.md): {len(d.items)} 件物品的分类 / 属性 / 需求 / 重量 / 耐久 / 价格',
         f'- [技能](skills.md): {len(d.skills)} 个技能的需求等级 / 修炼点 / 威力 / 延迟',
         f'- [怪物](monsters.md): {len(d.monsters)} 种怪物的等级 / HP / 经验 / 攻防 / 分布图数 / 掉落种类',
         f'- [地图](maps.md): {len(d.map_title)} 张地图的尺寸 / 刷怪 / NPC / 出入口与 MapInfo 标志规格',
         f'- [NPC](npcs.md): {len(d.npc_by_name)} 个 NPC 的位置与售卖商品',
         '- [怪物分布](dist.md): 每张图的怪物种类与数量汇总',
         f'- [掉落](drops.md): 按怪物与按物品双向掉落表（{len(d.drops)} 张 MonItems 表）',
         '- [召唤兽升级](summons.md): 骷髅 / 神兽 / 诱惑怪的升级规则与逐级属性',
         '- [本服差异](differences.md): 本服相对原版有意调整的登记表',
         '- [模组](mods.md): 本服 mod 内容包清单（启用状态 / 简介）',
         '- [武器祈炼](weapon-upgrade.html): 武器升级流程、成功率与材料折算（手工维护页，仅 HTML）',
         '', '## 分区索引', '',
         f'- [地图明细索引](maps/llms.txt): {len(d.map_title)} 张地图的明细页'
         f'（其中 {n_maps} 张有 .map 可渲染底图，{len(d.map_title) - n_maps} 张仅 MapInfo 登记）',
         f'- [怪物明细索引](mon/llms.txt): {len(d.monsters)} 只怪物的属性 / 分布 / 掉落',
         f'- [NPC 明细索引](npc/llms.txt): {len(d.npc_by_name)} 个 NPC 的位置 / 售卖商品',
         '']
    return '\n'.join(L)


def partition_llms_txt(kind: str, d: Data) -> str:
    """kind ∈ maps / mon / npc。省略 Base URL：相对链接按本文件自身 URL 解析。"""
    if kind == 'maps':
        title = '传奇数据库 · 地图明细'
        summary = (f'全部 {len(d.map_title)} 张地图的明细页索引（尺寸 / MapInfo 标志 / 刷怪分布 / '
                   'NPC / 出入口）。每条链接指向该图的 `.md` 版本。')
        entries = []
        for mid in d.map_title:
            spawn = d.map_spawn.get(mid, {})
            size = d.map_size.get(mid)
            note = (f"图号 {mid} · {f'{size[0]}×{size[1]}' if size else '无 .map'} · "
                    f"刷怪 {len(spawn)} 种 {sum(spawn.values())} 只 · "
                    f"NPC {len(d.map_npcs.get(mid, []))}")
            entries.append((d.map_name(mid), f'{safe_name(mid)}.md', note))
    elif kind == 'mon':
        title = '传奇数据库 · 怪物明细'
        summary = (f'全部 {len(d.monsters)} 只怪物的明细页索引（属性 / 分布 / 掉落）。'
                   '每条链接指向该怪的 `.md` 版本。')
        entries = []
        for r in sorted(d.monsters, key=lambda x: (i(x['Level']), x['Name'])):
            name = r['Name'].strip()
            entries.append((name, f'{safe_name(name)}.md',
                            f"Lv{i(r['Level'])} · HP {i(r['HP'])} · 经验 {i(r['Exp'])} · "
                            f"攻 {i(r['DC'])}-{i(r['DCMax'])} · "
                            f"分布 {len(d.mon_map_total.get(name, {}))} 图 · "
                            f"掉落 {len(d.drops.get(name, []))} 行"))
    else:
        title = '传奇数据库 · NPC 明细'
        summary = (f'全部 {len(d.npc_by_name)} 个 NPC 的明细页索引（位置 / 售卖商品）。'
                   '每条链接指向该 NPC 的 `.md` 版本。')
        entries = []
        for name in sorted(d.npc_by_name):
            locs = d.npc_by_name[name]
            goods = d.npc_goods.get(name, [])
            kind_label = '商人' if any(x['merchant'] for x in locs) else '固定 NPC'
            maps = sorted({x['map'] for x in locs})
            entries.append((name, f'{safe_name(name)}.md',
                            f"{kind_label} · {len(locs)} 处（"
                            + '、'.join(d.map_name(m) for m in maps[:4])
                            + ('…' if len(maps) > 4 else '')
                            + f"）· 商品 {len(goods)}"))

    L = [f'# {title}', '', f'> {summary}', '',
         '本页由生成器从数据树产出；相对链接按本文件自身 URL 解析。', '',
         '## 明细页', '']
    for name, href, note in entries:
        L.append(f'- [{name}]({href}): {note}')
    L.append('')
    return '\n'.join(L)


# ---------------------------------------------------------------- 落盘

AGGREGATE_MD = (
    ('index.md', md_index),
    ('items.md', md_items),
    ('skills.md', md_skills),
    ('monsters.md', md_monsters),
    ('maps.md', md_maps),
    ('npcs.md', md_npcs),
    ('dist.md', md_dist),
    ('drops.md', md_drops),
    ('summons.md', md_summons),
    ('differences.md', md_differences),
    ('mods.md', md_mods),
)


def write_llms(d: Data, out: Path, log) -> None:
    """写根 llms.txt、分区 llms.txt 与全部 .md 版本。"""
    (out / 'llms.txt').write_text(root_llms_txt(d), encoding='utf-8', newline='\n')
    n = 1
    for name, fn in AGGREGATE_MD:
        (out / name).write_text(fn(d), encoding='utf-8', newline='\n')
        n += 1

    for sub, kind in (('maps', 'maps'), ('mon', 'mon'), ('npc', 'npc')):
        sd = out / sub
        if not sd.is_dir():
            continue
        (sd / 'llms.txt').write_text(partition_llms_txt(kind, d),
                                     encoding='utf-8', newline='\n')
        n += 1
        if kind == 'maps':
            for mid in d.map_title:
                (sd / f'{safe_name(mid)}.md').write_text(
                    md_map_detail(d, mid), encoding='utf-8', newline='\n')
                n += 1
        elif kind == 'mon':
            for r in d.monsters:
                (sd / f"{safe_name(r['Name'].strip())}.md").write_text(
                    md_mon_detail(d, r), encoding='utf-8', newline='\n')
                n += 1
        else:
            for name in d.npc_by_name:
                (sd / f'{safe_name(name)}.md').write_text(
                    md_npc_detail(d, name), encoding='utf-8', newline='\n')
                n += 1
    log(f'llms.txt + Markdown 版本: {n} 个文件')
