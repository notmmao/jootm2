# -*- coding: utf-8 -*-
"""MapInfo.txt 地图标志规格：token → (效果, 参数与出处, 本服状态)。

原版行为以火炬 Delphi 蓝本为准（取证记录见 GAME.md / HANDOFF-PYSERVER），
「本服状态」指 pyserver 是否消费该标志：same=已按原版实现 / todo=未实现。
"""

MAPINFO_FLAGS: list[tuple[str, str, str, str]] = [
    ('SAFE', '全图即安全区：玩家间攻击被判为不可攻击（静默无提示）；打怪、被怪攻击不受'
             '影响，怪物照常刷进安全区。原版还叠加红名村与所有出生点 ±10 格的安全圈。',
     '火炬 LocalDB.pas:446 → LawFull；消费 ObjBase.pas:3818-3839（InSafeZone）/:5250/'
     ':7922。本服未实现安全区豁免（攻击玩家无距离/区域拦截）。', 'todo'),
    ('FIGHT', '角斗场：允许互砍（非 PK 服也是合法目标），且杀人不加 PK 点、死亡不掉'
              '装备/背包、不扣幸运、互砍不挂灰名。',
     '火炬 LocalDB.pas:448 → FightZone；消费 GetNonPKServerRule ObjBase.pas:7949、'
     'Die :2674/:2729、AddPkHiter :2830。本服 world.in_fight_zone 已接入死亡掉落与 '
     'PK 豁免。', 'same'),
    ('FIGHT3', '行会战场：拥有 FIGHT 的全部豁免，另加战场死亡计数（≤3 次）、进出战场'
               '名字变色、开战会比赛命令的场地限制。',
     '火炬 LocalDB.pas:449 → Fight3Zone；消费 EnterAnotherMap ObjBase.pas:2293、'
     'Die :2763-2775。本服仅实现与 FIGHT 共享的结算豁免，行会战计分/变色未实现。', 'diff'),
    ('DAY', '该图恒定白天视野，覆盖全局昼夜循环（客户端第 5 参数 n=0）。',
     '火炬 LocalDB.pas:450 → DayLight；消费 ObjBase.pas:12294/:12332/:12349。'
     '本服 world.dark_level 已按 DAY 前缀判定。', 'same'),
    ('DARK', '该图恒定黑夜视野（雾效、需火把），覆盖全局昼夜循环。',
     '火炬 LocalDB.pas:447 → Darkness；消费 ObjBase.pas:12287/:12325/:12342。'
     '本服 dark_level 还把 MINE 与图名含「洞/矿/穴/墓/窟」的图并入恒暗（原版只认 '
     'DARK，本服数据层放宽）；原版数据里 DARKNORECALL 连写经前缀匹配实际只生效 DARK。', 'diff'),
    ('QUIZ', '图内禁用「!」全服喊话（提示无法使用）。',
     '火炬 LocalDB.pas:451 → QuizZone；消费 Say ObjBase.pas:11711-11724。'
     '本服未实现全服喊话，标志无消费点。', 'todo'),
    ('NORECONNECT(图号)', '不允许原图重连：玩家对象初始化时直接随机甩到括号里指定的'
                          '备份地图（尸王殿掉线重登不落殿内即此机制）。括号为空原版报错。',
     '火炬 LocalDB.pas:452-456 → NoReconnect+BackMap；消费 TUserHuman.Initialize '
     'ObjBase.pas:8520/:8798。本服 world.noreconnect_target 已消费（登录改甩目标图）。', 'same'),
    ('CHECKQUEST(NPC名)', '进图前自动触发该任务 NPC 脚本（UserCall），配合 #IF/#ACT '
                          '动态改变能否入图。',
     '火炬 LocalDB.pas:457-460 → MapQuest；消费 EnterAnotherMap ObjBase.pas:2200。'
     '本服未实现。', 'todo'),
    ('NEEDSET_ON(n)', '需要任务标记 n=1 才能进图，否则进图请求被直接丢弃。',
     '火炬 LocalDB.pas:461-470 → NeedSetNumber/NeedSetValue；消费 EnterAnotherMap '
     'ObjBase.pas:2204-2207。本服 MapQuest 标记体系未实现。', 'todo'),
    ('NEEDSET_OFF(n)', '需要任务标记 n=0（未触发）才能进图。',
     '同上（火炬 LocalDB.pas:461-470）。本服未实现。', 'todo'),
    ('NEEDHOLE', '目标图必须已存在「挖僵尸洞」事件（ET_DIGOUTZOMBI）才能经门/入口进入，'
                 '踩了没洞的门等于没踩。',
     '火炬 LocalDB.pas:471 → NeedHole；消费门穿越 ObjBase.pas:2151-2158。'
     '本服 world.gate_open 已接入（race95 出土事件 5 分钟）。', 'same'),
    ('NORECALL', '图内禁用「天地合一」组召与「爱情召唤」。',
     '火炬 LocalDB.pas:472 → NoRecall；消费 ObjBase.pas:11041/:11067。'
     '本服这两个技能未实现，标志无消费点。', 'todo'),
    ('NORANDOMMOVE', '图内随机传送卷无效。',
     '火炬 LocalDB.pas:473 → NoRandomMove；消费 ObjBase.pas:3136/:3146。'
     '本服 world_extra 随机传送与 autopilot 用卷逻辑均已消费。', 'same'),
    ('NODRUG', '图内禁止使用恢复类药物（提示「在这里您无法使用」）。',
     '火炬 LocalDB.pas:474 → NoDrug；消费 EatItem ObjBase.pas:6935-6943。'
     '本服 handlers_items 已拦；当前两棵数据树都没有登记 NODRUG 的图。', 'same'),
    ('MINE', '矿区：全图每格铺 ET_MINE 事件，锄头可挖出矿石（纯度随机）。',
     '火炬 LocalDB.pas:475 → MineMap=1；消费 svMain.pas:1113-1132（MakeStoneMines）、'
     'DigUpMine ObjBase.pas:9207-9242。本服 world.map_mine_type + handlers_combat 挖矿已接。', 'same'),
    ('MINE2', '宝石矿区：同 MINE，但挖出宝石（GetRandomGems）而非矿石。',
     '火炬 LocalDB.pas:476 → MineMap=2（注意前缀匹配顺序，MINE 先命中、MINE2 覆盖）；'
     '消费 ObjBase.pas:9230。本服挖矿分支已支持，但两棵树均未登记 MINE2 图。', 'same'),
    ('NOPOSITIONMOVE', '图内禁用按坐标传送（传送戒指 / Move 命令）。',
     '火炬 LocalDB.pas:477 → NoPositionMove；消费 ObjBase.pas:10996-11010。'
     '本服传送戒指未实现，标志无消费点。', 'todo'),
    ('L<等级>', '进图最低等级门槛（默认 1），如 L10。注意：等级 token 原版必须大写 L 开头'
                '（其余标志名大小写不敏感）。',
     '火炬 LocalDB.pas:478 → NeedLevel（data[1]=\'L\' 直接字符比较）；消费 '
     'EnterAnotherMap ObjBase.pas:2198。本服未实现，数据中无图使用。', 'todo'),
]

FLAG_INFO = {t.split('(')[0]: (eff, note, st) for t, eff, note, st in MAPINFO_FLAGS}
