# -*- coding: utf-8 -*-
"""游戏公式总览数据表。

数据来源：火炬 Delphi 蓝本（权威）+ pyserver 现行实现；全部由脚本渲染，
不手改 HTML。「本服状态」列区分原版一致 / 本服差异 / 仅配置 / 未实现。
"""

FSTATE = {
    'same': ('原版一致', 'ok'), 'diff': ('本服差异', 'warn'),
    'cfg': ('本服配置', 'cfg'), 'todo': ('服务端未实现', 'todo'),
}

FORMULA_GROUPS = [
    ('掷点与舍入', '所有战斗/掉落公式的公共口径；同一符号在不同源码里含义可能不同（见「本服状态」）。', [
        ('Random(n)', 'Random(n) → 0 … n−1；n≤0 时取 0', 'Object Pascal 语义；全服通用（world.delphi_random）', 'same'),
        ('Delphi Round', 'Round(x) 银行家舍入：2.5→2、3.5→4', '成长 / 治愈 / 买价 / 武炼；util.delphi_round', 'same'),
        ('Java Math.round', 'floor(x + 0.5)', '技能公式从 Java 移植时的舍入口径；util.java_round', 'diff'),
        ('GetAttackPower', 'base + Random(nPower + 1)', '幸运>0 时 1/(10−min(9,L)) 取上限；L<0 时 1/(10−max(0,−L)) 取下限；ObjBase.pas:2416', 'same'),
        ('MPow（技能基础威力）', 'Power + Random(MaxPower − Power)', '上界不含；Magic.csv 中 Power=MaxPower 的技能恒定；Magic.pas:230', 'same'),
        ('GetPower', 'Round(n / 4 × (lv+1)) + DefPower + Random(DefMaxPower − DefPower)', '技能最高 3 级（btTrainLv=3 → 除 4）；Magic.pas:234', 'same'),
        ('GetPower13', 'Round(n/3 + (2n/3)/4 × (lv+1)) + DefPower + Random(DefMaxPower − DefPower)', '1/3 固定 + 2/3 随技能等级；毒、盾、隐身、召唤；Magic.pas:238', 'same'),
        ('GetRPow(lo,hi)', 'lo + Random(hi − lo + 1)；hi≤lo 取 lo', '属性区间随机；Magic.pas:247', 'same'),
        ('技能耗蓝', 'Math.round(Spell / 4 × (lv+1)) + DefSpell', '施法成功即扣；handlers_combat.spell_cost', 'same'),
    ]),
    ('物理攻击与命中', '玩家命中/敏捷按「基础 + 装备 + 技能」算；怪物直接取 Monster.csv 的 Hit / Speed。', [
        ('命中点 Hit', '5 + 装备准确 + Σ Round(技能系数 × lv)', 'DEFHIT=5；基本剑术 9/3、精神力战法 8/3、攻杀剑术 3/3；本服无加点系统；ObjBase.pas:3395/18563', 'same'),
        ('敏捷 Speed', '15 + 装备敏捷（道士另 +3）', 'DEFSPEED=15；怪物取 Monster.csv.Speed；ObjBase.pas:3394/18565', 'same'),
        ('近战命中', '目标命中点>0 且 命中点 < Random(目标敏捷) → MISS', '命中点 ≥ 敏捷−1 必中；MISS 照发动作但不结算伤害；ObjBase.pas:22240', 'same'),
        ('正向命中', 'Random(目标敏捷) < 命中点', '刺杀/半月副目标、怪物远程；原版两种写法并存；ObjBase.pas:21978', 'same'),
        ('普通攻击伤害', 'max(1, DC掷点 − 目标AC)', 'DC掷点走 GetAttackPower；怪物 AC 取模板，玩家走受击磨损链', 'same'),
        ('烈火剑法（26）', 'dam + Round(dam × (4 + 4×lv) / 10)', 'ObjBase.pas:5372；必须用 Delphi Round，截断会让 2/3 级各少 1 点', 'same'),
        ('攻杀剑术（7）', '每 (7 − lv) 刀触发一次：dam + (5 + lv)', '触发点 Random(7−lv)；handlers_combat._sword_flag', 'same'),
        ('刺杀剑术（12）副目标', 'max(1, Math.round(dam / 5 × (lv + 2)))', '隔格目标，每个目标单独掷正向命中；ObjBase.pas:21986', 'same'),
        ('半月弯刀（25）副目标', 'max(1, Math.round(dam / 13 × (lv + 2)))', '身前/侧后三个方向，副目标不加熟练度', 'same'),
        ('绿毒增伤', 'Round(dmg × 1.2)', '目标带 POISON_DAMAGEARMOR 状态时生效', 'same'),
        ('吸血 / 麻痹', '吸血 = Math.round(dmg × 吸血% / 100)；麻痹 15% 概率定身 2 秒', '装备特效参数来自 config；world / handlers_combat', 'cfg'),
        ('武器磨损', '攻击：Random(5)+2 − Strong；挨打：衣服 Random(10)+5、其他槽 1/8 概率', '扣到 0 直接损毁清槽；节流 Round(持久/1000) 才发同步；ObjBase.pas:5187/3464', 'same'),
        ('野蛮冲撞（27）', '(1+L)×4 + Random((1+L)×5) − 目标AC，L = damage_level', '3/4/5 格位移；推人判定 Random(20)<6+3lv+(人物等级−目标等级)；ObjBase.pas:5788', 'same'),
    ]),
    ('法术与状态', 'MAC 在法术路径只做减伤、不闪避；魔法命中另按 AntiMagic 判定。', [
        ('魔法命中闸门', 'Random(10) ≥ AntiMagic', '怪物 AntiMagic=1 → 90%；玩家项链魔法躲避直接降低该值', 'same'),
        ('魔法减伤', 'max(0, dmg − (MAC_lo + Random(MAC_hi − MAC_lo + 1)))', 'GetMagStruckDamage；ObjBase.pas:22441', 'same'),
        ('魔法盾减伤', '剩余伤害 × 15 × (盾等级+1) %：Lv1/2/3/4 = 15/30/45/60%', '火炬源码为 (lv+2)×8% = 16/24/32/40%；本服按官服手感取 15×；world.mag_struck_damage', 'diff'),
        ('魔法盾持续（31）', 'GetPower(Random(MC) + 15) 秒', 'Magic.pas:568；盾未到期不能重复施放', 'same'),
        ('对怪魔法折减', '延迟魔法 race≥50 先 Round(pwr÷1.2) 再减 MAC（怪比玩家少吃魔法）；雷电术对不死系 ×1.5', 'RC_ANIMAL=50；ObjBase.pas:4577-4578（用户 12-01 按原版把旧 ×1.2 还原为 ÷1.2）', 'same'),
        ('治愈术（2）/ 群疗（29）', 'GetAttackPower(GetPower(MPow) + SC_lo×2, (SC_hi−SC_lo)×2 + 1)，入池上限 300', '取 SC 下限×2；玩家走 inc_healing 池分拍回复；Magic.pas:308/533', 'same'),
        ('施毒术（6）', 'n = GetPower13(40/30) + Random(SC区间)×2；每跳伤害 = Round(lv/3 × n/10)+1；2.5 秒一跳，跳数 = Round(n×1000/2500)', '灰粉=绿毒掉血，黄粉=红毒增伤 n 秒；抗毒判定 Random(antiPoison+7)>6 则抵抗', 'same'),
        ('灵魂火符（13）', 'GetPower13(60) + SC_lo×10，随机段 = (SC_hi−SC_lo)+1', '走道术 SC，无不死系加成；Magic.pas:286', 'same'),
        ('幽灵盾（14）/ 战甲（15）', '时长 n = GetPower13(60) + SC_lo×10 + Random(SC区间)；加成 2 + 等级//7', '加 MAC / AC 两种状态可并存、只延长不缩短', 'same'),
        ('困魔咒（16）', 'n = GetPower13(40) + Random(SC区间)×3；3×3 内 Random(4)+人物等级−1 > 怪等级才定住', '任一目标失败整体失败', 'same'),
        ('隐身术（18/19）', 'n = GetPower13(30) + Random(SC区间)×3 秒；清 9 格内以自己为目标的仇恨', '19 对 3×3 队友；移动/攻击立刻破除', 'same'),
        ('火墙（22）', '伤害 = magic_power（MC 掷点）；持续 = GetPower(10) + (Random(MC)>>1) 秒', '十字 5 格；Magic.pas:501', 'same'),
        ('圣言术（32）', 'Random(2)+人物等级−1 > 目标等级 且 Random(100) < lv×8−lv+15+(人物等级−目标等级) → 秒杀', '仅不死系且目标等级 < 55；火炬上限 50，本服按官服取 55', 'diff'),
        ('诱惑之光（20）', '入门 Random(4−lv)=0；成功率 1/(2×max(2,目标HP//100))；奴隶池上限固定 5、目标≤50 级、非不死系', '定身 Random(lv×5+10) 秒；与骷髅/神兽共用单池（原版 m_SlaveList，nMagTammingCount=5）', 'same'),
        ('心灵启示（28）', 'Random(6) ≤ lv+3 成功；显示 n = GetPower13(Random(SC)×2+30) 秒', 'Magic.pas:522', 'same'),
    ]),
    ('成长 · 经验 · 修炼', '原版成长公式见本页上方「三职业基础数据」；这里列出判定与倍率。', [
        ('本服 HP', '14 + Round(f(job, L) × L)，f = 战 L/4+4.5+L/20；法 L/15+1.8；道 L/6+2.5', 'world.level_max_hp，与原版职业表一致；装备/强化水加值另叠加，65535 封顶（world.py:974）', 'same'),
        ('本服 MP', '战 11 + Round(L×3.5)；法 13 + Round((L/5+2)×2.2×L)；道 13 + Round(L/8×2.2×L)', 'world.level_max_mp，与原版职业表一致；攻魔道也按 level_dc 等随级覆盖（world.py:790/975）', 'same'),
        ('本级经验', '升级所需 = NEEDEXPS[L]（101 项常量表）', 'NEEDEXPS[n] 是 n→n+1 所需，非累计；pyserver.world 与原版逐值一致', 'same'),
        ('升级结算', 'exp ≥ maxExp → exp −= maxExp，一次最多升 1 级，不回满血蓝', 'ObjBase.pas:1844 GetExp', 'same'),
        ('杀怪经验惩罚', '玩家等级 < 怪等级+10 → 全额；否则 exp − Round(exp/15 × (玩家等级−怪等级−10))，下限 1', 'CalcGetExp，ObjBase.pas:2250；配置 boHighLevelKillMonFixExp 默认 False', 'same'),
        ('组队经验', '有效人数 n 的倍率 (1.0, 1.2, 1.3 … 2.2)，再按等级比例分配', '同图、12 格内、存活；boHighLevelKillMonFixExp 平均分配分支默认关闭', 'same'),
        ('击杀经验倍率', 'Monster.Exp × exp倍率 × max(周末倍率, 节日倍率)', 'config/game_rates.json 可按怪物覆盖；周末/节日取 max 不叠乘', 'cfg'),
        ('技能升级', '熟练度累计 ≥ maxTrain[L] 且 人物等级 ≥ NeedL[L+1] → L+1，最高 3 级', 'TrainSkill + CheckMagicLevelup；Magic.csv 的 L1/L2/L3Train', 'same'),
        ('修炼点来源', '平A：基本剑术每击 Random(3)+1、攻杀在发动击 Random(3)+1、刺杀/半月/烈火每击 1；法术：成功施放 Random(3)+1', '副目标不加熟练度；skill_level<3 且等级达标才修炼', 'same'),
    ]),
    ('掉落 · 经济 · 强化', '爆率/经验倍率全部来自 config/game_rates.json；wiki 掉落页显示的是 1/N × 倍率后的结果。', [
        ('掉落判定', 'Random(selPoint) / maxPoint < (1/N) × 物品倍率 × 怪物倍率 × 周末倍率 × 精英倍率', 'MonItems 的 1/N；命中率封顶 100%；不修改掉落表本身', 'cfg'),
        ('金币掉落', 'max(1, (⌊count/2⌋ + Random(count)) × 金币倍率)', '周末倍率同时生效；world.drop_loot', 'cfg'),
        ('掉落装备耐久', 'max(1, ⌊duraMax × (20 + Random(81)) / 100⌋)', '即 20%~100% 持久', 'same'),
        ('掉落位置', 'GetDropPosition 以格中心 24/16 为锚点，按环形确定性扩散', '完全无 Random；同格堆叠/合并；ObjBase.pas:1534-1584', 'same'),
        ('商店买价', 'max(1, Round(Round(StdItem.Price × 1.1) / 100 × priceRate))', 'priceRate = 脚本头 %100、钳制 1~1000；ObjNpc.pas:798/999/1385', 'same'),
        ('卖价', 'GetItemPrice 基础上按耐久比例折旧；肉(StdMode40)按品质、矿(StdMode43)按纯度特例', '不收的店返回 −1；ObjNpc.pas:1838-1919', 'same'),
        ('NPC 修理', '普通：DuraMax − (DuraMax − Dura)//30 后补满；特修：Dura = DuraMax 且不降上限', '与修复油「单次最多 +5000」不同；ObjNpc.pas:2476-2486', 'same'),
        ('祝福油', '先掷 Random(20)=1 → 幸运 −1（5% 诅咒）；否则幸运<1 必成、<3 为 1/(nRand+6)、<7 为 1/(nRand×40)、≥7 无效；nRand = |MaxDC−MinDC|//5', '幸运下限 −10；失败也消耗油；ObjBase.pas:23621-23671', 'same'),
        ('修复油 / 战神油', '普通：DuraMax − (DuraMax−Dura)//30，Dura += min(5000, 新上限−Dura)；战神油 Dura = DuraMax', 'StdMode=3 按 Shape 分流；handlers_items', 'same'),
        ('武器升级（祈炼）', '首饰属性 d = LoByte+HiByte（StdMode 24/26 再 +1），取前两大：adc = top + top//5 + second//3；黑铁纯度前 5 块：dura = Round(min(5,k) + (Σ纯度/k)/5 × min(5,k))', '手续费 10000 金币、黑铁必需、1 小时后取回；火炬 ObjNpc.pas:2140/2314，本服 pyserver/weapon_upgrade.py', 'same'),
        ('武器升级成功率', 'per = min(85, 10 + min(11,adc)×7 + 武器幸运计数 − 诅咒计数 + BodyLuckLevel)；Random(100)<per 成功，per>63 有 1/30 出 +2 档，per>79 有 1/200 出 +3 档', '幸运/诅咒计数 = 原版 Desc[3]-Desc[4]；BodyLuckLevel = Trunc(BodyLuck/5000) 钳到 −10~+5；ObjNpc.pas:2371-2406', 'same'),
        ('武器升级鉴定', '取回时只写 Desc[10]；首次命中若已加点合计<20：成功 10/20/30 档给对应 DC/MC/SC +1~+3，pending=1 碎武器；合计≥20 也碎', 'ObjBase.pas:5544-5601；本服命中后按 upDc/upMc/upSc 重算属性', 'same'),
        ('矿石纯度', 'Random(13000) + 3000；1/20 概率再 + Random(10000)', '即 3000~23000，决定卖价；util.random_mine_dura', 'same'),
        ('肉品质', '鸡 Random(3500)+3000；鹿/狼 Random(8000)+8000；鹿 1/30 变种 Random(20000)+10000', '被砍 -Random(300)、绿毒 -1000/跳，品质写入肉耐久决定卖价', 'same'),
    ]),
    ('恢复 · PK · 死亡', '三个回复池（药水/蓝/治愈）共用同一 tick；挨打会清零自然回复计时。', [
        ('自然回 HP', '每 6 秒 MaxHP//75 + 1', 'HEALTHFILLTICK=300 × 20ms；ObjBase.pas:7548', 'same'),
        ('自然回 MP', '每 16 秒 MaxMP//18 + 1', 'SPELLFILLTICK=800；ObjBase.pas:7565', 'same'),
        ('药水 / 回蓝 / 治愈池', '间隔 = 600 − min(400, L×10) ms；每拍 HP/MP 各 min(池, max(1, L//10+5))，治愈池 min(池,5)', '治疗池上限 300；HP 满清 HP/治疗池，MP 满清蓝池；走路/跑步再加 200/1200ms 延迟', 'same'),
        ('PK 值', '杀白名 +100；灰名 60 秒内对方反击属正当防卫不加 PK；在线每 2 分钟 −1 点', '本服 pk.decayIntervalSec 默认 15 秒/点（原版 2 分钟）', 'diff'),
        ('死亡掉落（背包）', '白名每件 Random(3)=0（1/3）；PK≥200 全掉，落地半径 2', 'ScatterBagItems，ObjBase.pas:2385/2397', 'same'),
        ('死亡掉落（装备）', '每槽 Random(ran)=0；PK<300 时 ran=30，PK≥300 时 ran=15', '只有被怪杀死才掉装备；毒死/玩家杀死不触发', 'same'),
        ('地面物时限', '掉落后 1 小时消失', 'GROUND_ITEM_TTL_MS；ObjBase.pas:1784', 'same'),
    ]),
    ('刷怪 · 地图', 'MonGen 一条记录代表一片区域，不是一只怪。', [
        ('MonGen 记录', '地图 X Y 怪名 range count interval', 'X/Y 为中心，实际坐标 = Random(2×range+1) + X − range；本服大量区域刷怪把 range 写 0', 'same'),
        ('重生间隔', 'interval（分钟）× 60 秒', 'ZenTime；不要按秒理解', 'same'),
        ('守卫视图过滤', 'Race=112 且等级≥99（弓箭护卫）、或 Exp≤1 且等级≥99（练功师）不标注刷新点', '仅影响 wiki 地图页展示，不影响服务端刷怪', 'cfg'),
        ('同坐标标注', '同一 (X,Y) 的多条记录按半径 max(12, n×17/2π) px 环形展开', '仅显示偏移，tooltip 保留真实坐标；D003/M001 等 149 张图受益', 'cfg'),
    ]),
]
