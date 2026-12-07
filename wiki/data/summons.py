# -*- coding: utf-8 -*-
"""召唤兽升级规则数据。

骷髅/神兽/诱惑怪共用的升级规则（火炬 ObjBase.pas:3667-3726 GainSlaveExp /
ApplySlaveLevelAbilitys；本服 pyserver/world.py:4100-4134）。
属性表按当前数据树的 Monster.csv 模板基础值 + 服务端同款公式在生成时复算，
保证「每树一份」口径；权威依据见 docs/WIKI-PLAN.md 与 HANDOFF §247。
"""

SLAVE_SPECIAL_RACES = (100, 113, 114)  # 白骷髅 / 精灵 / 精灵战士：专用 DC/HP 成长
SLAVE_MAX_SKILL = 3                   # 技能满级 3 → 等级上限 = 3*2+1 = 7
SLAVE_SUMMONS = (
    # (模板名, 技能名, 来源说明)
    ('变异骷髅', '召唤骷髅', '道士 17 号技能；技能等级决定初始上限，满级 3 → 7 级'),
    ('神兽', '召唤神兽', '道士 30 号技能；与骷髅共用同一召唤池，满级 3 → 7 级'),
)
SLAVE_RULE_ROWS = [
    ['等级上限', 'lv < slave_make_level × 2 + 1 才能继续升；上限 = 技能等级 × 2 + 1',
     '火炬 ObjBase.pas:3684 的升级守卫条件；make_level = 施法技能等级（0~3），满级 3 → 7 级。'
     '火炬无「7 级」字面，为公式推导值', 'same'],
    ['初始经验等级', '召唤时 = 技能等级',
     '火炬 ObjBase.pas:5991-5992 SlaveExpLevel := slevel；满级技能起手 3 级，2026-12-07 还原', 'same'],
    ['单次获经验', 'slave_exp += killed.level；若 slave_exp > NextExp：slave_exp −= NextExp，经验等级 +1',
     '火炬 ObjBase.pas:3681-3689 GainSlaveExp：严格「>」而非「≥」；单次击杀只升一级，'
     '余量结转不循环补升；升级后 RecalcAbilitys + ChangeNameColor。本服 world.py:4106-4111 同口径', 'same'],
    ['本级升级阈值', 'NextExp = 100 + 召唤兽模板 Lv × 15 + SLAVE_UP_EXP[lv]',
     '火炬 ObjBase.pas:3674-3676 的 `Abil.Level` 是召唤兽**自身模板等级**，不是被杀怪等级；'
     'lv = 当前经验等级；more = 0/0/50/100/200/300/600；2026-12-07 还原', 'same'],
    ['白骷髅系 DC 加成', 'Round(3 × (0.3 + lv×0.1) × lv)',
     'race 100/113/114 专用；lv = 经验等级。Round = floor(x+0.5) Java 舍入', 'same'],
    ['白骷髅系 HP', '基础HP + Round(基础HP × (0.3+lv×0.1)) × lv',
     '先取整再乘等级（火炬 :3705/:3709 时点），基础 HP 取当前树模板', 'same'],
    ['其它召唤物 DC', '+ 2 × lv',
     '诱惑怪等非白骷髅系走通用分支', 'same'],
    ['其它召唤物 HP', 'min(基础HP + 60×lv, 基础HP + Round(基础HP×0.15)×lv)',
     '通用分支上限受 0.15 系数约束', 'same'],
    ['MP / AC / MAC', '不随等级变化',
     '升级只改 HP 上限与 DC；MP 恒取模板值（召唤兽模板 MP=0）', 'same'],
    ['名字颜色', '按经验等级切换调色板索引',
     'SLAVE_COLORS = (255,254,147,154,229,168,180,252)，升级即广播换色', 'same'],
    ['攻击间隔', 'max(500, 3000 − 技能等级×600) ms',
     '随施法技能等级缩短，与经验等级无关', 'same'],
    ['召唤池容量', '骷髅/神兽 = 1；诱惑怪 ≤ 5',
     '三类共用单池 m_SlaveList；诱惑固定 5 是用户 2026-12-01 拍板的本服定制', 'cfg'],
]
