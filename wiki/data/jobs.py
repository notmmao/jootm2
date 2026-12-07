# -*- coding: utf-8 -*-
"""三职业成长常量。

权威蓝本：火炬源码 Source/M2Server/ObjBase.pas:4159-4222 `RecalcLevelAbilitys`
的 $ELSE 分支（M2Server.cfg 未定义 FOR_ABIL_POINT，奖励点分支未编译）。
升级是「按新等级整表重算」，不是每级固定加几点；Round 必须走 Delphi 银行家舍入。
"""

JOB_NAME = {0: '战士', 1: '法师', 2: '道士'}
NEED_NAME = {0: '等级', 1: '攻击力', 2: '魔法力', 3: '道术力'}
JOB_NAME_LIST = ((0, '战士'), (1, '法师'), (2, '道士'))
WEIGHT_DIV = (3, 5, 4)      # MaxWeight   = 50 + Round(L²/div)
WEAR_DIV = (20, 100, 50)    # MaxWearWeight = 15 + Round(L²/div)
HAND_DIV = (13, 90, 42)     # MaxHandWeight = 12 + Round(L²/div)，战士 255 封顶
