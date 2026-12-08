# GAME.md — 《热血传奇》（Mir 2 / 1.80 风格）原版行为规格

> 本文档记录**原版游戏实际如何运行**，作为 jootm2 复刻开发的行为依据与验证标尺。它不是策划案、当前实现清单或任务列表。
> 建立日期：2026-12-03。最近证据复核：2026-12-08。
>
> **更新边界**：本文只维护相对稳定的原版行为、蓝本差异与证据，取得新证据时阶段性更新。测试 PASS/FAIL、当前消息/条目数量、当轮修复进度等易变状态一律写入 `HANDOFF-PYSERVER.md`，不在本文维护。
>
> **重要前提**：本项目**未运行原版客户端/服务端做实机逐帧验证**，故 `VERIFIED` 条目目前为零。
> 本项目拥有两套 Delphi 源码；静态源码证据充分**不等于**实机验证，也不等于两套蓝本行为相同。每条 `SOURCE` 必须能回溯到明确蓝本的 `.pas` 文件、行号或原始数据。

---

## 证据等级

每项原版行为必须标注其一：

| 标记 | 含义 | 本项目现状 |
|---|---|---|
| `VERIFIED` | 通过原版实际运行和逐帧测试确认 | 当前无（未起原版实机） |
| `SOURCE` | 从原版代码、数据或资源确认 | **主体来源**：Delphi `.pas` 源码、`.map`/`.wil` 资源、配置文本 |
| `INFERRED` | 依据间接证据推断，未完全验证 | 部分条目（社区资料、实测反推） |
| `UNKNOWN` | 尚未调查或无法确定 | 见第 12 节 |

**实现状态与证据等级正交**。本文不逐条跟踪浏览器版的已接入/未实现状态；当前实现、用户拍板的本服定制、已知差异与验证结果统一查 `HANDOFF-PYSERVER.md`。两套 Delphi 蓝本并存时分别写明行为，不得把 GameOfMir 旁支规则直接称为火炬规则。

## 证据来源分层（本项目特有，按权威性排序）

| 层级 | 来源 | 地位 |
|---|---|---|
| L1 | **火炬** `D:\work\me\game\传奇\火炬源码+配套服务端\Source`（GBK/GB18030）：`M2Server/`、`Client/`、`Common/`；**GameOfMir 旁支** `D:\work\me\game\传奇\MIR2\GameOfMir`：`M2Server/`、`MirClient/`、`Common/` | **火炬是本服原版对齐的最高权威，GameOfMir 仅作旁证**（`docs/DELPHI_SOURCE_TORCH_VS_GAMEOFMIR.md:3-13`）。两套文件行号不可混用；引用必须写“火炬”或“GameOfMir”，冲突时分别记录并以火炬为本服对齐依据 |
| L2 | `client_original/传奇1.76客户端`、`client_original/传奇1.80客户端`、`jootm2-base.apk` | 原版客户端安装包，**素材/协议参考**，不入 git（版权） |
| L3 | `HANDOFF.md`（远澜原版 Java 交接，**永不编辑**） | Java 时代权威基线与原版线索；属于二手记录，关键规则须回查 L1，不能仅凭本层标 `SOURCE` |
| L4 | `HANDOFF-PYSERVER.md`（当前主交接，§N 轮次） | 用户拍板结论与保真还原证据的活文档；`docs/handoff/archive-*` 为只读历史。本文引用的 §211~§259 已归档至 `docs/handoff/archive-2026-12-a.md`（节号不变），更早轮次查主文件归档索引 |
| L5 | `pyserver/`（Python 3.10 当前实现）、`src/`（Java 对照，不再演进） | **重制版实现**，非原版事实；可用于定位差异，不可反向当原版依据 |
| L6 | `frontend/`（原生 Canvas 2D 客户端） | 重制版客户端表现层 |
| L7 | `gamedata/mud2/DB/*.csv`（StdItems/Monster/Magic 模板）、`gamedata/Mir200/Envir/`（配置/脚本） | 项目内已统一为 UTF-8；原始对照资料可能为 GBK。字段语义须回查 L1 的 `LocalDB.pas`，当前数据变化不反向证明原版规则 |
| L8 | `docs/GAME_DATA_REFERENCE/`（B站视频转录，996 引擎/官服实测） | **非 Delphi 原版权威**，仅用于定位差异、生成调优假设；不得据此硬改数值 |

**版本基准**：热血传奇 1.80 风格（客户端资源为 2003–2005 WIL/WIX 版）；`client_original/` 并存 1.76 与 1.80 两套，差异见 `docs/CLIENT_176_VS_180_DIFF.md`。

---

## 1. Game Overview

- 游戏名称：热血传奇（Legend of Mir 2），本复刻定位 1.80 风格。
- 原版架构（L1）：Delphi 7 + DirectX 7 客户端 + M2Server 服务端 + 6bit 编码 TCP 协议； Paradox `.DB` 模板数据。
- 本复刻架构：`pyserver/`（Python 3.10 纯标准库 asyncio + SQLite） + `frontend/`（原生 Canvas 2D + DOM，ESM，无框架）；WS JSON 协议，**不兼容原版二进制客户端**。
- 核心职业：战士 / 法师 / 道士（三职业，技能与属性成长路线不同）。
- 游戏目标：打怪练级 → 提升属性与装备 → 挑战高级地图与 Boss → PK/行会攻城。
- 参考资料：`README.md`、`HANDOFF.md`、`HANDOFF-PYSERVER.md`、`docs/CLIENT_ANALYSIS.md`、`docs/GAME_DATA_REFERENCE/`。

## 2. Game Loop

**原版（L1/L3）**：
1. 启动 mir2.exe → 读 `mir.ini` → 反外挂/补丁检查 → 登录场景（注册/改密/选服）。
2. 选择/创建角色场景 → 进入游戏场景。
3. 游戏场景主循环：接收输入/网络包 → tick 驱动实体行动（移动、攻击、施法、怪物 AI、regen）→ 渲染地图/实体/特效/GUI。
4. 退出/断线 → 回到登录。

**本复刻（L5/L6）**：
`frontend/main.mjs` 加载资源 → WS `/ws` → `LoginScene` → `SelectCharScene` → `NoticeScene` → `PlayScene`。
`PlayScene.onEnter` 首进收集必需纹理并显示加载条（§233）；主循环见 `core/loop.mjs`；场景由 `SceneManager.mjs` 驱动，`conn.on('*')` 路由消息到当前场景 `onMessage(type,msg)`。
服务端 `GameService.tick` 在 `world.tick` 后调用 `_tick_pending_player_magic`（§233，飞行魔法结算）。

**tick 周期**：原版 20ms 累加回复的现有线索来自 GameOfMir，火炬行号待复核；本服当前 tick 配置只记 `HANDOFF-PYSERVER.md`。

## 3. Game States

**角色状态**：在线/离线、当前地图与坐标、方向（0–7）、动作（stand/walk/run/rush/attack/spell/struck/die）、HP/MP、PK 状态（灰名/黄名/红名）、是否托管/离线修炼（本服功能）。

**状态互斥与转换**：
- `UNKNOWN` 移动中攻击/施法的完整动作互斥尚未按火炬逐分支复核；当前 Web 动作切换不是原版证据。
- 死亡 → 复活（回城或原地，取决于道具/技能）→ 清除部分状态；各道具/技能的细分规则待补。
- `SOURCE` 灰名持续 60 秒（火炬 `ObjBase.pas:2824-2837/:2866-2870`）。
- `SOURCE` 红名判定 `PKLevel = PlayerKillingPoint div 100`（火炬 `ObjBase.pas:3863-3866`），杀 1 人 +100（`:2707-2720`）。

**客户端场景状态**：LoginScene → SelectCharScene → NoticeScene → PlayScene（须回 `noticeOk` 才进游戏，见 `docs/handoff/archive-2026-12-a.md` §236 探针坑）；`PlayScene` 内叠加背包/装备/技能/商店/交易/行会等 DOM 窗口。

## 4. Core Mechanics

### 4.1 角色、职业与属性

- **属性字段**（L3/L7）：HP/MP、AC/MAC（物防/魔防）、DC/MC/SC（攻击/魔法/道术，均有 Min/Max 区间）、Hit（准确）、Speed（敏捷）、Luck（幸运）、等级、经验。背包格数、装备槽数等当前实现容量不在本文固化，查 `HANDOFF-PYSERVER.md`。
- 模板字段（L7；字段语义须回查 L1，当前行数不写入规格）：
  - `StdItems.csv`：`Idx,Name,StdMode,Shape,Weight,AniCount,SpecialPwr,ItemDesc,Looks,DuraMax,AcMin,AcMax,MacMin,MacMax,DcMin,DcMax,McMin,McMax,ScMin,ScMax,Need,NeedLevel,Price,Stock`。
  - `Monster.csv`：`Name,Race,RaceImg,Appr,Level,Undead,CoolEye,Exp,HP,MP,AC,MAC,DC,DCMax,MC,SC,Speed,Hit,WalkSpeed,WalkStep,WalkWait,AttackSpeed`。
  - `Magic.csv`：`MagId,MagName,EffectType,Effect,Spell,Power,MaxPower,DefSpell,DefPower,DefMaxPower,Job,NeedL1,L1Train,NeedL2,L2Train,NeedL3,L3Train,Delay,Descr`。
  - ⚠️ Magic 列序 ≠ 文件顺序：`DelayTime = Delay*10`；`NeedLevel` 是学习门槛（施放不检查）；`Spell` 是 MP 消耗（`HANDOFF.md` §10，源自 L1 `LocalDB.pas`）。

### 4.2 移动机制

- `SOURCE` 原版 `.map` 资源为 52 字节头 + tile、列优先 `i=x*height+y`，`0x8000` 为阻挡位；项目资源还存在 12/14 字节 tile 变体与尾块。具体解析器是复刻实现，不作为额外原版证据。
- `UNKNOWN` 原版移动的门、占位与换图锁定完整执行顺序尚未逐项核对；本服当前移动实现见 `HANDOFF-PYSERVER.md`，不作为原版证据。
- `SOURCE` 八方向常量为 `DR_UP=0…DR_UPLEFT=7`（GameOfMir `Common/Grobal2.pas:19-26`，火炬同值）。火炬 `TCreature.WalkTo` 每步 x/y 各 ±1（`M2Server/ObjBase.pas:6202-6244`）。GameOfMir `GetNextPosition` 按方向同时改变 x/y 并做边界检查（`Envir.pas:1110-1153`）；其中向下分支存在 `wWidth/wHeight` 混用的原版怪癖。**斜向无 √2 归一化**。
- `SOURCE` 火炬跑步不是 `nFlag=2`，而是 `TCreature.RunTo` 自己逐格检查中间格与目标格后移动 **2 格**（火炬 `ObjBase.pas:6270-6345`）；因此走路 1 格、跑步 2 格。骑马 3 格见 GameOfMir 旁支 `TPlayObject.HorseRunTo`（`ObjBase.pas:9369-9500`），火炬对应版本未找到该函数。
- `SOURCE（GameOfMir 旁支）` 阻挡：`CanWalk` 要求 `chFlag=0` 且目标格无未死亡/未隐藏的 `OS_MOVINGOBJECT`（`Envir.pas:392-427`）；`CanSafeWalk` 另拒绝伤害 >0 的 `OS_EVENTOBJECT`（`:1157-1175`）。火炬对应语义待逐项复核。
- `SOURCE（GameOfMir 旁支）` 走/跑默认间隔均 600ms（`M2Share.pas:2119-2120`），走路回血延迟 `-200ms`、跑步 `-1200ms`（`ObjBase.pas:8995/:9049`）。这些是 GameOfMir 行号，不得拿去定位火炬 `M2Share.pas`。
- `UNKNOWN` 原版门开启时长与瞬息移动的完整客户端快照规则尚未按火炬复核；本服当前门时长与 `changeMap` 处理见 `HANDOFF-PYSERVER.md`。
- `UNKNOWN` 原版客户端点地寻路细节需从火炬 `Client/PlayScn.pas` 逐行复核；本服是否有点地寻路不能作为原版证据。

### 4.3 战斗：命中与伤害

> 本节 `ObjBase.pas:20000+`、`M2Share.pas:1000+` 等行号均为 **GameOfMir 旁支**，不是火炬行号；除明确写出火炬证据的条目外，火炬是否一致仍待逐项复核。L5 当前公式只作为定位线索，不能单独支撑 `SOURCE`。

**命中（GameOfMir `ObjBase.pas:22240-22247`；本服对应实现见 HANDOFF）**
- `SOURCE（GameOfMir 旁支）` 服务端掷骰；玩家命中点 = `5 + 准确 div 职业tick + 剑术技能加成`，怪物取模板的 `Hit/Speed`。火炬待复核。
- `SOURCE` 火炬魔法命中闸门为 `Random(10) >= AntiMagic`（`Magic.pas:552/:612/:861`），MAC 只减伤、不参与该闪避闸门。怪物 AntiMagic 是否恒 1 尚未按火炬全类核实，不据此固定写 90%。
- 本服 PvP 近战是否存在独立命中判定属于当前实现状态，见 `HANDOFF-PYSERVER.md` 已知边界，不在本文跟踪。

**物理伤害（GameOfMir `ObjBase.pas:2416` `GetAttackPower`；火炬待复核）**
- `SOURCE（GameOfMir 旁支）` 掷骰 `base + Random(nPower+1)`；幸运 >0 时 `Random(10-min(9,luck))==0` 取上界（幸运 1 → 1/9，幸运 7 → 1/3）；幸运 <0 时 `Random(10-max(0,-luck))==0` 取下界。
- `UNKNOWN` 火炬近战/魔法伤害的最终上下限尚未逐分支复核；GameOfMir 与本服现有保底处理均不能代替火炬证据。本服当前差异见 `docs/handoff/archive-2026-12-a.md` §231。
- `SOURCE（GameOfMir 旁支）` 命中公式：`Random(AttackTarget.m_btSpeedPoint) < m_btHitPoint` 否则伤害归零（`ObjBase.pas:21978/:22243-22247`）。`m_btHitPoint=DEFHIT(5)+Bonus.Hit/BonusTick.Hit`（`:18563-18568`），`DEFSPEED=15`、道士 +3（`M2Share.pas:128-129`）；职业系数战 Hit20/Speed35、法 25/35、道 30/30（`:1725-1727`）。火炬待复核。
- `SOURCE（GameOfMir 旁支）` 物理减伤 `armor=AClo+Random(AChi-AClo+1)`，魔法使用 MAC 同理（`ObjBase.pas:22414-22458`）。魔法盾 `(Level+2)*8/100`、护身戒指 `Round(damage*1.5)` 转 MP、麻痹 `Random(AntiPoison+5)=0` 等也均为 GameOfMir 线索，火炬未核前不得合并成共同原版结论。
- `SOURCE（GameOfMir 旁支）` 攻击间隔 `Max(0,900-m_nHitSpeed*25)`（`ObjBase.pas:8774`）。玩家暴击未找到直接依据；怪物 `TDoubleCriticalMonster` 双次攻击不能证明玩家也有同式暴击。
- `UNKNOWN` 魔法盾的火炬最终伤害公式尚未复核；GameOfMir 的 `(Level+2)*8/100` 不能自动视为火炬结论。本服当前系数与验证记录见 `HANDOFF-PYSERVER.md`。

**经验惩罚（GameOfMir `ObjBase.pas:2250-2261`；火炬待复核）**
```
if player_level < mon_level + 10:  exp
else:                              exp - Round((exp/15) * (player_level - (mon_level+10)))
下限 1；g_Config.boHighLevelKillMonFixExp 默认 False（M2Share.pas:2141），故惩罚默认生效
```

### 4.4 技能与魔法

- `SOURCE` 法师/道士魔法伤害掷点：法师 `GetAttackPower(GetPower(MPow) + MC底, MC高-MC底+1)`，道士同式取 SC；火炬 `GetRPow` 见 `Magic.pas:442-448`。治疗术与群体治愈为 `GetAttackPower(GetPower(MPow)+SC底*2, (SC高-SC底)*2+1)`（火炬 `Magic.pas:708-711/:725-728`）。
- `SOURCE` **魔法对动物存在蓝本冲突**：火炬延迟魔法结算在 `target.RaceServer >= RC_ANIMAL` 时执行 `magpwr := Round(magpwr * 1.2)`（`ObjBase.pas:7403-7405`）；GameOfMir 旁支对应位置是 `Round(nPower / 1.2)`（`ObjBase.pas:4577-4578`）。本服对齐基准应记火炬 **×1.2**；当前采用哪个分支属于实现/定制状态，见 `docs/handoff/archive-2026-12-a.md` §232。
- `SOURCE` **魔法 PvP**：火炬施法闸门只有 `IsProperTarget`，没有 Monster-only 过滤；敌我判定由目标规则决定。魔法命中条件 `target.AntiMagic <= Random(10)` 见火炬 `Magic.pas:552/:612/:861`。
- `SOURCE` **魔法飞行队列**：火炬火球(1)/大火球(5) 延迟 600ms（`Magic.pas:563`），雷电(11)/灭天火(35) 600ms（`:627`），灵魂火符(13) 1200ms（`:871`）。结算为伤害门槛→记仇→动物倍率→逐轴 ±2 坐标复核→伤害（`ObjBase.pas:7392-7410`）。这里“MISS 也记仇”仅指走位导致坐标复核不命中；AntiMagic 在施法时闪避的分支不产生这次记仇。
- `SOURCE` **红毒/绿毒**：红毒不是降 AC，而是受击伤害与装备磨损均 ×1.2（火炬 `ObjBase.pas:3477-3484`）；绿毒每 2500ms 一跳并清回血 tick（火炬 `ObjBase.pas:7895-7908`）。
- `SOURCE` 骷髅、神兽、诱惑怪共用 `SlaveList`（火炬 `ObjBase.pas:5985`）；骷髅与神兽上限均 1（火炬 `Magic.pas:916/:960`）。**火炬诱惑上限是 `2+shocklevel`，即随技能等级为 2～5**（`Magic.pas:109`）；GameOfMir 的固定配置 5 是旁支差异。本服当前选择见 `docs/handoff/archive-2026-12-a.md` §230。
- `SOURCE` 火炬 2003-04 版中灭天火的 MagicId 是 **35**，37 是气功波；未检出 GameOfMir 新技能结冰掌(44)。不同蓝本的技能 ID 不得混写，当前复刻缺口见 `HANDOFF-PYSERVER.md`。
- `INFERRED` **社区实测倍率，非 Delphi 权威**（L8，仅供调优假设，禁止据此硬改）：战士刺杀 40/60/80/100%、半月 15/23/30/38%、烈火 1.4/1.8/2.2/2.6（`docs/GAME_DATA_REFERENCE/BILIBILI-BV1LwrCYdEFJ…md`）；法师雷电 24-31…40-67 +100% 魔法力、生物 83%/不死 125%（`BILIBILI-BV1xE4F65Efa…md:22-29`）；道士治愈 4-6…14-21、火符 13-16…24-35 +96% 道术（`BILIBILI-BV1YFxv6nEsC…md:22-27`）。视频口径为 996 引擎/官服，绿毒机制与官服不同。
- `SOURCE` MP 消耗原式为 `Round(Spell/(MaxTrainLevel+1)*(lv+1)) + DefSpell`（火炬 `ObjBase.pas:7080-7084`）；把分母固定写成 4 必须先证明模板 `MaxTrainLevel+1=4`（本地加载写死 `MaxTrainLevel := 3`，`LocalDB.pas:276`，条件成立）。熟练度施法 +1~3；技能学习等级与样例数值见 L7 `Magic.csv`，当前实现状态见 HANDOFF。
- `SOURCE` **战士剑术挥刀 MP**：半月/刺杀/狂风斩开关不扣 MP（`ClientSpellXY` case 分支只翻 `BoAllow*Hit` 布尔并互斥切换，火炬 `ObjBase.pas:9408-9441`）；但**每次挥击**先扣蓝再结算——`HitHit` 入口处 `HM_WIDEHIT` 且已学半月时，`MP > 0` 则 `DamageSpell(GetSWSpell + DefSpell)` 并 `HealthSpellChanged`，`MP = 0` 时本刀降级 `RM_HIT` 普通攻击（火炬 `ObjBase.pas:5610-5617`；`GetSWSpell` 同 GetSpellPoint 公式，`:5604-5607`；狂风斩 `HM_CROSSHIT` 同式 `:5623-5627`；`DamageSpell` 下限 0，`:3606-3610`）。扣蓝点在命中判定之前，挥空（`HitHit(nil, …)`）与未命中同样扣蓝（`:9320` 空挥也进 `HitHit`）。挥刀模式由客户端按状态选择消息（`CM_WIDEHIT`/`CM_POWERHIT`/`CM_FIREHIT` 互斥；客户端预检 MP：烈火≥7、半月≥3、狂风斩≥6，`ClMain.pas:2417-2433`），烈火蓄力施法时一次性扣 MP（`:9444-9446`）。**攻杀是服务端预约制**：每次挥刀递减 `AttackSkillCount`（命中与否，`:9327-9337`），命中阈值置 `BoAllowPowerHit` 并发 `+PWR` 通知客户端下一刀用攻杀；烈火/攻杀预约在有目标的挥刀中无条件解除（`_Attack` 开头 `:5364-5385`，命中与否）。待定武器升级鉴定也在有目标挥刀入口、命中判定前执行（`:5629-5634`）。

### 4.5 物品与装备

- `SOURCE` 装备属性区间：DC/MC/SC/AC/MAC 的 Min/Max 参与掷骰；幸运/诅咒影响 `GetAttackPower`（见 4.3）。
- `SOURCE` 技能书学习门槛取 Magic 表的首个 `NeedLevel`，不是 StdItems 的 `NeedLevel`（火炬 `ObjBase.pas:7051-7078`，判断在 `:7061`）。技能书是否被本服自动清理属于当前实现规则，见 `HANDOFF-PYSERVER.md`。
- `SOURCE` 火炬商店价格：普通买入为 `Round(Price/100*PriceRate)`；城堡管理商人卖给本行会成员时，先把费率改为 `max(60, Round(PriceRate*0.8))` 再乘物品价格（`ObjNpc.pas:1931-1944`）。玩家卖物的通用入口是 `GetBuyPrice = Round(Price/2)`（`:1946-1949`），再按物品类型/耐久走后续调整。**max(60,…) 是折扣费率下限，不是卖价下限**。脚本 `PriceRate >=55` 才生效的解析门槛见 `LocalDB.pas:1715-1721`。
- `SOURCE` 两套蓝本均有挖肉磨损 `5+Random(16)`、每刀耐久 `100+Random(201)`；火炬 `ObjBase.pas:13431-13435`，GameOfMir 对应 `:17476-17479`。掉落散布 `GetDropPosition` 见火炬 `:6577` 与 GameOfMir `:1534`。
- `INFERRED` 快捷栏 `ItemArr[0..5]` 不持久化及原版键位来自 L3 二手记录，尚需回查火炬客户端；本服当前键位与快捷栏持久化状态见 `HANDOFF-PYSERVER.md`。
- `SOURCE（GameOfMir 旁支）` 丢弃规则：物品 `DropItemDown` 半径 1，`GetItemEx` 不排除脚下格，8 邻格全占才叠放，`AddToMap` 5 件硬上限；金币 `DropGoldDown` 半径 3（`ObjBase.pas:16265→:1620`、`Envir.pas:1276-1310`）。火炬待复核，本服修复历史见 HANDOFF。
- `SOURCE（GameOfMir 旁支）` 地面物品存活 1 小时（`ObjBase.pas:1784`）；火炬待复核，当前实现常数不在本文复制。
- `UNKNOWN` 原版消耗品使用间隔与解捆规则尚未按火炬逐项复核；本服当前间隔与解捆实现见 `HANDOFF-PYSERVER.md`。
- `SOURCE（GameOfMir 旁支）` 装备参数映射：`ApplyItemParameters` 跳过 `Dura<=0`（`ObjBase.pas:2943-2948`）；武器 AC→幸运、MAC→诅咒，`MAC2>10` 时增加 `HitSpeed`，否则减少（`ItmUnit.pas:556-579`）；人物幸运为 `btLuck-btUnLuck`。火炬待复核。
- `SOURCE` 火炬受击耐久先取 `wdam = Random(10)+5`（`ObjBase.pas:3477`）；耐久 ≤0 时衣服及其他槽位的删装备代码均被注释，活代码只将 `Dura` 置 0、保留装备并重算属性（`:3487-3518/:3527-3569`）。GameOfMir 旁支启用了归零消失（`ObjBase.pas:22483-22506`），两者不得混写。掉落耐久 `(DuraMax/100)*(20+Random(80))` 目前只有 GameOfMir `UsrEngn.pas:1581` 旁证，火炬待核；其随机数上界不含 100%。
- `SOURCE（GameOfMir 旁支）` 怪物掉落判定 `Random(MonItem.MaxPoint) <= MonItem.SelPoint`（`UsrEngn.pas:1549-1581`、`LocalDB.pas:1387/:1415-1416`）；MonItems 行格式、金币数量与耐久细节有 L3 二手记录，火炬待逐项复核。
- `SOURCE` 样例怪物（L7 `Monster.csv:7/9`）：稻草人 Lv10/EXP36/HP25/DC1-2；沃玛战士 Lv30/EXP780/HP265/DC14-28。样例物品（L7 `StdItems.csv:3-8`）：金创药(小量) HP+20、魔法药(小量) MP+30、布衣 AC2-2/MAC0-1、木剑 DC2-5；药品 AC=HP、MAC=MP（`docs/GAMEDATA_GUIDE.md:187-198`）。
- `SOURCE` 火炬玩家死亡背包按 `Random(3)=0` 逐件判掉，`PKLevel>=2` 时 `boDropall` 允许全掉（`ObjBase.pas:2395-2398/:2424`）。丢金币允许全丢的火炬依据见 `ObjBase.pas:6794-6804`；GameOfMir 的拒绝全丢属于旁支差异。
- `SOURCE` 火炬 NPC 普通修理：入口 `CM_USERREPAIRITEM` → `TUserHuman.ServerGetUserRepairItem`（校验同图且 NPC 距离 ≤15 格，火炬 `ObjBase.pas:12195-12197/:13592/:13606`）→ `TMerchant.UserRepairItem`（火炬 `ObjNpc.pas:2746-2811`）。修理价 `cost := Round((price div 3) / DuraMax * (DuraMax - Dura))`，DuraMax=0 时取整价（`:2766-2779`）；StdMode 43（矿石）不可修（`:2775`）；城主商人收 5% 税（`:2784-2785`）。修理本体为 `DuraMax -= (DuraMax-Dura) div 30; Dura := DuraMax`（`:2800-2801`）——**普通修理单调减小持久上限，永不恢复**。GameOfMir 同式（其 `ObjNpc.pas:2483-2484`），除数可配置 `nRepairItemDecDura`（默认 30），且满持久直接 FAIL 不扣钱（`:2453`）；火炬无此检查但 (0) div 30=0 等效无损耗。
- `SOURCE` 火炬特殊修理（`LatestNpcCmd='@s_repair'`）：修理价 ×3，且**仅允许武器（StdMode 5/6）**，非武器特修按作弊拦截并记 'SRepair Bug Try'（`ObjNpc.pas:2767-2773`）；修理只 `Dura := DuraMax` 补满、不动上限（`:2787-2791`，`:2789-2790` 留有更狠的减上限公式但已注释停用）。GameOfMir 旁支不限定 StdMode，靠脚本能力头 `m_boS_repair` 控制（其 `ObjNpc.pas:2431-2438/:2476-2480`），两者不得混写。
- `SOURCE` 火炬修理油经 `TCreature.UseScroll` 分派（`ObjBase.pas:3203-3214`）：修复油 Shape 9 → `RepaireWeaponNormaly`（`:3279-3294`）取 `repair = Min(5000, DuraMax-Dura)`，`DuraMax -= repair div 30`、`Dura += repair`——上限照样降、单次最多补 5000；特殊修复油 Shape 10 → `RepaireWeaponPerfect`（`:3296-3305`）`Dura := DuraMax` 上限无损。两者均直修当前佩戴武器、不经 NPC。
- `SOURCE` 原版恢复/增大 DuraMax 的玩法机制只有两条：武器升级高纯度矿石（见下条）与掉落极品随机升级（4.7，Dura 与 DuraMax 同加）。GM 命令 `ChangeWeaponDura` 直接设 `DuraMax := n*1000` 属工具非玩法（`ObjBase.pas:11631-11638`）；NPC 脚本命令与 AniCount/SpecialPwr 均无修改持久的证据（grep 无 `DuraMax :=` 的脚本分支、无 AniCount/SpecialPwr 与 Dura 的交互）。
- `SOURCE` 火炬武器升级的**持久分支**：矿石纯度换算 durapoint（取纯度最高的 5 块，`ObjNpc.pas:2230-2237`）经 `PrepareWeaponUpgrade` 记录（`:2295`），取回时按 durapoint 调整上限（`:2341-2363`）：`0..8` → `DuraMax>3000` 减 3000 否则减半（`n := _MAX(3000, DuraMax div 2)` 计算但未使用的死变量）；`9..15` → `Random(durapoint)<6` 时减 1000；16..17 为 case 缺口、上限不变；**`18..255` → `Random(durapoint-18)` 命中 `1..4/+1000`、`5..7/+2000`、`8..255/+4000`——高纯度矿石可增大上限**。该分支独立于升级成败（成败只改 Desc[10] 的 DC/MC/SC，`:2366-2379`）。GameOfMir 对应段未逐行比对。武器升级成败对 DC/MC/SC 的完整掷骰公式仍为 `UNKNOWN`。

### 4.6 成长机制

- `SOURCE` 火炬经验表前 10 级为 `100,200,300,400,600,900,1200,1700,2500,6000`，完整 `NEEDEXPS[1..101]` 固定表见 `M2Share.pas:71-72`。GameOfMir 旁支另提供 `Exps.ini` 覆盖和 `MAXUPLEVEL=65535`（其 `M2Share.pas:5145-5155/:91`），不得混入火炬固定表口径。
- `SOURCE` **等级上限存在蓝本差异**：火炬 `MAXLEVEL=101`、写死 `NEEDEXPS[1..101]`（`M2Share.pas:71-72`）；GameOfMir `Common/Grobal2.pas:1086` 为 `MAXLEVEL=500`。本服原版对齐以火炬 101 为基准，500 仅作异版记录。
- `INFERRED` 职业初始属性 Lv1 的完整表目前来自本服 wiki 二手整理，不能单独标 `SOURCE`；其中 HP/MP 可由下节火炬成长公式代入 Lv1 复算，其余字段仍需火炬构造/初始化代码佐证。本服当前成长差异见 `HANDOFF-PYSERVER.md`。
- `SOURCE（GameOfMir 旁支）` 经验溢出只加 1 级并增加 2000 HP/MP（`ObjBase.pas:1851-1871`）；火炬对应逻辑尚未定位，不能提前视为两版一致。
- `SOURCE` 火炬成长曲线（`ObjBase.pas:4157-4203`；GameOfMir 对应段 `ObjBase.pas:1881-1936`、`M2Share.pas:2195-2201`）：
  - 道：HP `14+Round((lv/6+2.5)*lv)`、MP `13+Round((lv/8)*2.2*lv)`
  - 法：HP `14+Round((lv/15+1.8)*lv)`、MP `13+Round((lv/5+2)*2.2*lv)`
  - 战：HP `14+Round((lv/4+4.5+lv/20)*lv)`、MP `11+Round(3.5*lv)`；DC/SC 按 `lv div 7` 或 `div 5`
  - 本服当前曲线与差异见 `HANDOFF-PYSERVER.md`，不在本文复制。
- `SOURCE` 火炬手动属性点位于 `{$IFDEF FOR_ABIL_POINT}` 分支且未启用（`ObjBase.pas:4084`；GameOfMir 对应段 `:1950-1973`）。本服是否有点数系统属于实现状态，见 HANDOFF。
- `SOURCE` 火炬召唤上限：骷髅 1、神兽 1、诱惑为 `2+技能等级`（2～5，见 4.4）；GameOfMir 固定 5 为旁支差异。

### 4.7 掉落与经济

- `SOURCE` 原版掉落使用 MonItems 配置；项目当前文件编码、局部倍率与调整历史见 `HANDOFF-PYSERVER.md`，不作为原版概率证据。
- 黄圈/绿圈精英、周末双倍及两者互斥策略均为**本服定制**，当前数值和实现状态只维护在 `HANDOFF-PYSERVER.md`，本文不跟踪。
- `SOURCE` 火炬掉落极品入口：生成地面物品时 `if Random(10)=0 then UserEngine.RandomUpgradeItem(pu)`（火炬 `ObjBase.pas:9729-9730`），`TUserEngine.RandomUpgradeItem` 见火炬 `UsrEngn.pas:594`；武器分支（火炬 `ItmUnit.pas:81-85`）`Random(3)<2` 时 `n=(1+up)*2000`，Dura 与 DuraMax **同加**、封顶 65000，衣服/首饰等其余类别有同类公式（火炬 `ItmUnit.pas:122/:156/:189/:222/:247/:280/:313`）。GameOfMir 旁支为「每条适用掉落独立 `Random(10)=0`」（其 `UsrEngn.pas:1578-1589`），点数由 `GetRandomRange` 的 n 次 Bernoulli 生成（其 `ItmUnit.pas:183-369`）；两蓝本触发粒度是否一致未逐行比对。本服实现见 HANDOFF §239。
- `UNKNOWN` 火炬僵尸系技能书的原始概率尚未与当前 MonItems 逐文件比对。Git 回滚只能证明恢复本服历史数据，不能单独证明“逐字节恢复原版”；调整历史见 HANDOFF。
- `SOURCE（GameOfMir 旁支）` 商店存在 `List20.Delete(ii)` 扣库存路径；火炬库存/动态价格需结合 `Market_Saved`、`Market_Prices` 另行复核。本服是否扣库存见 HANDOFF 已知缺陷。

### 4.8 NPC、任务与交互

- `INFERRED` NPC 脚本存在 `#IF/#ACT/#SAY/#ELSEACT/ELSESAY` 等指令，但本服解析器不能作为原版证据；完整条件算子及火炬行号待核。
- `UNKNOWN` 原版 MapQuest 事件链尚未与火炬逐项核对；本服当前实现不在本文标记为原版行为。

### 4.9 PK、安全区与地图规则

- `SOURCE` 非法攻击灰名 60 秒：火炬 `AddPkHiter` 见 `ObjBase.pas:2824-2837`，60 秒超时常量在 `CheckTimeOutPkHiterList`（`:2866-2870`）；正当防卫 `IsGoodKilling` 见 `:2894` 附近。
- `SOURCE` 火炬 `PKLevel = PlayerKillingPoint div 100`（`ObjBase.pas:3863-3866`），杀 1 人 +100（`:2707-2720`）。守卫视野 7（`ObjGuard.pas:33`），攻击 `PKLevel>=2` 玩家与怪物的条件见 `:86-92`。装备掉落阈值 `PKLevel>2` 时除数从 30 降为 15（火炬 `ObjBase.pas:2547-2551`）。`m_boAttackPet` 是 GameOfMir 字段命名，不能当火炬依据。
- `SOURCE` PK 点在线每 2 分钟 -1，变量名 `time10min` 是历史遗留（火炬 `ObjBase.pas:7719-7724`）；离线不衰减。
- `SOURCE` 火炬安全区 `InSafeZone` 为：`PEnvir.Lawfull`，或位于红名回家点，或位于任一 `StartPoints` 的 x/y 各 ±10 范围（`ObjBase.pas:3818-3839`）。**10 是写死常量**，GameOfMir 的可配置 `nSafeZoneSize` 不属火炬口径。
- `SOURCE` 火炬换图后 3 秒禁止攻击且不被攻击（`ObjBase.pas:7937-7939`，`MapMoveTime<3000`）；出生点来自 `StartPoints`。
- `SOURCE` 火炬竞技场 FIGHT/FIGHT3 有杀人零 PK 点、死亡零掉落/不扣运气、互砍不挂灰名等结算豁免（`ObjBase.pas:2674/:2729-2768/:2830` 附近）。不能绝对写成“`IsProperTarget` 通篇无 FIGHT 检查”：nonPK 服的 `GetNonPKServerRule` 内含 FIGHT 例外（`:7949-7950`）。本服当前未实现项见 HANDOFF §234，不在本文跟踪。

### 4.10 本服特有功能（非原版，明确隔离）

以下为本服新增，**不得当作原版行为**：在线托管 AutoPilot（`autopilot.py`）、离线修炼 AFK（`afk.py`）、AI Bot 玩家（`bots.py`）、限时活动（`weekend.py`）、mod 内容包（`mods.py`）。
例如托管近掉落豁免（≤3 格先捡再打，`docs/handoff/archive-2026-12-a.md` §235）是本服策略，与原版无关。

## 5. Entities

- **Player**：账号 → 角色（名/性别/发型/职业）→ 地图坐标/方向/动作/属性/背包/装备/技能/行会/PK 状态。
- **Monster**：由怪物模板与 MonGen 配置生成；火炬按 race 派发 AI 类的代码在 `UsrEngn.pas:757-952`，不是 GameOfMir 的 `:1831`。
  - `SOURCE` 火炬 `TATMonster` 搜索间隔为 `1500+Random(1500)`，即 1.5～3 秒（`ObjMon.pas:527` 等多个构造分支）。race 51/52/80 是否全部“不主动搜敌”尚未逐类核完，暂不下绝对结论。
  - `SOURCE` 火炬守卫视野 7、攻击 `PKLevel>=2` 与怪物的证据见 4.9；GameOfMir 的 `m_boAttackPet` 开关只作旁支记录。
  - `SOURCE` 火炬存在鹿 1/30 `TChickenDeer` 变种（`UsrEngn.pas:757-760`）。`THighRiskSpider` 未在火炬检出，若引用 GameOfMir `ObjMon3.pas` 必须标旁支；本服是否实现由 HANDOFF 跟踪。
- **NPC / 守护兽**：NPC 由脚本驱动；召唤物（骷髅/神兽/诱惑怪/宝宝）有 `master_id`/`master_name`，共用奴隶池。
- **GroundItem**：金币堆与物品堆同池（`world_extra.py:672`，`GroundItem.gold>0` 即金币）。

## 6. Rules & Formulas

本表只收录有原版代码或原始数据依据的规则；本服当前公式不在这里维护，统一见 `HANDOFF-PYSERVER.md`。标 GameOfMir 的条目是旁支证据，不能覆盖火炬冲突结论。

| 规则 | 原版公式 / 常量 | 蓝本与证据 |
|---|---|---|
| 物理攻击掷骰 | `base + Random(nPower+1)`，幸运上界/诅咒下界分支 | GameOfMir `ObjBase.pas:2416`；火炬待复核 |
| 魔法攻击掷骰 | `GetAttackPower(GetPower(MPow)+MC底, MC高-MC底+1)` | 火炬 `Magic.pas:442-448` |
| 治疗量 | `GetAttackPower(GetPower+SC底*2, (SC高-SC底)*2+1)` | 火炬 `Magic.pas:708-711/:725-728` |
| 近战命中 | `Random(target.SpeedPoint) < attacker.HitPoint`；职业系数见 4.3 | GameOfMir `ObjBase.pas:21978/:22243-22247`；火炬待复核 |
| 魔法命中 | `Random(10) >= AntiMagic` | 火炬 `Magic.pas:552/:612/:861` |
| 魔法对动物 | 火炬 `Round(magpwr*1.2)`；GameOfMir `Round(nPower/1.2)` | 火炬 `ObjBase.pas:7403-7405`；GameOfMir `:4577-4578` |
| 红毒 | 受击伤害与装备磨损 ×1.2 | 火炬 `ObjBase.pas:3477-3484` |
| 绿毒 | 每 2500ms 一跳，清回血 tick | 火炬 `ObjBase.pas:7895-7908` |
| 经验惩罚 | `exp - Round((exp/15)*(玩家等级-(怪等级+10)))`，下限 1 | GameOfMir `ObjBase.pas:2250-2261`；火炬待复核 |
| HP 自然回复 | 每 6000ms `MaxHP div 75 + 1` | GameOfMir `ObjBase.pas:7548-7577`；火炬待复核 |
| MP 自然回复 | 每 16000ms `MaxMP div 18 + 1` | 同上；火炬待复核 |
| 走/跑回血延迟 | 走 -200ms；跑 -1200ms，另扣 spell tick 200 | GameOfMir `ObjBase.pas:8995/:9049` |
| PK 点 | 杀 1 人 +100；灰名 60s；红名阈值 200；装备掉率阈值 300 | 火炬 `ObjBase.pas:2707-2720/:2866-2870/:3863-3866/:2547-2551` |
| PK 衰减 | 在线每 2 分钟 -1 | 火炬 `ObjBase.pas:7719-7724` |
| 移动步长 | 走 1 格；跑 2 格；GameOfMir 骑马 3 格 | 火炬 `ObjBase.pas:6202-6244/:6270-6345`；GameOfMir `:9369-9500` |
| 移动间隔 | 走/跑默认均 600ms | GameOfMir `M2Share.pas:2119-2120`；火炬待复核 |
| 攻击间隔 | `Max(0, 900-HitSpeed*25)` | GameOfMir `ObjBase.pas:8774`；火炬待复核 |
| 安全区 | `Lawfull` 或红名点/StartPoints 的 x/y 各 ±10；换图 3s 禁 PK | 火炬 `ObjBase.pas:3818-3839/:7937-7939` |
| 地面物品 TTL | 3600000ms（1 小时） | GameOfMir `ObjBase.pas:1784`；火炬待复核 |
| 尸体消失 | 死亡后 3 分钟 | GameOfMir `ObjBase.pas:3769`；火炬待复核 |
| 经验表 | 前 10 级 100/200/300/400/600/900/1200/1700/2500/6000；**等级上限 101** | 火炬 `M2Share.pas:71-72`；GameOfMir 500 仅异版记录 |
| 原版服务器 tick | 1ms 轮询、20ms 累加回复的现有引用待换轨 | GameOfMir `svMain.pas:1648-1671`；火炬待复核 |

**Java 数值语义铁律**（L5 `util.py`）：整数除法向零截断（`java_div`）、`Math.round = floor(x+0.5)`（`java_round`，但 Delphi `Round` 是银行家舍入，§232 专门用 `delphi_round`）、`getShort() & 0xFFFF` 无符号（struct 用 `H` 不用 `h`）。

## 7. Maps & World

- `SOURCE` `.map` 格式：52 字节头 + tile，列优先 `i = x*height + y`，`0x8000` 阻挡；12/14 字节 tile 变体 + 66 张活动图带尾块，统一 `map_tile_stride()`。
- `SOURCE` `MiniMap.txt` 索引 **1-based**（取图 `index - 1`）。
- `SOURCE` `MapInfo.txt` 由火炬 `M2Server\LocalDB.pas:355 LoadMapFiles` 两遍解析：`[图号 标题] 标志…` 行取 `]` 后标志段（`:403-513`，`GetValidStr3` 空白/逗号/Tab 分隔，标志名 `CompareText`/`CompareLStr` **大小写不敏感**，唯一例外进图等级 `L<等级>` 必须大写 `L`（`:478`）；传送行 `图号 x,y -> 目标图 x,y`（`:518-537`）；图号 `UpperCase` 入表（`:483`）；`.map` 缺失则整行作废（`Envir.pas:1106-1112`）。火炬解析 17 族 token 入 `TEnvirnoment`（`Envir.pas:96-110`）：SAFE(:446)/DARK(:447)/FIGHT(:448)/FIGHT3(:449)/DAY(:450)/QUIZ(:451)/NORECONNECT(图)(:452-456)/CHECKQUEST(:457-460)/NEEDSET_ON/OFF(:461-470)/NEEDHOLE(:471)/NORECALL(:472)/NORANDOMMOVE(:473)/NODRUG(:474)/MINE(:475)/MINE2(:476)/NOPOSITIONMOVE(:477)/L<等级>(:478)。本轮核验 GAME.md 旧引用：火炬 FIGHT/FIGHT3 确在 `:448-449`，GameOfMir 的 `:584/:589` 属旁支行号，不可混用。逐标志效果与本服实现状态表见 wiki 地图页「MapInfo 地图标志」（`scripts/gen_website.py::MAPINFO_FLAGS`）。
- `SOURCE` SAFE 标志使全图即安全区，且**只拦玩家↔玩家**：`DirectAttack`（`ObjBase.pas:5250`）与 `CheckAttackRule2`（:7922-7924）以双方 RC_USERHUMAN 为条件，打怪、怪物攻击玩家、怪物进图与 MonGen 刷怪均不受影响；安全区内攻击他人判定直接 FALSE，**无额外惩罚**。`InSafeZone`（:3818-3839）除 SAFE 图外还认红名村（BADMANHOMEMAP）与任一 StartPoints ±10 格（写死常量），与 §6「安全区」行一致；`InGuildWarSafeZone` 半径 ±60（:3842-3855）。
- `SOURCE` FIGHT3 除共享 FIGHT 全部结算豁免外，另有行会战专用行为：进出名字变色（同会蓝/异会紫，`ObjBase.pas:3906-3911`）、战场死亡计数 ≤3（:2763-2775）、重连 HP≤0 满血随机复活（UsrEngn.pas:1795-1805）、仅战场图可开行会比赛命令（:10186）。DARK/DAY 经 SM_NEWMAP/SM_CHANGEMAP/SM_DAYCHANGING 第 5 参数下发（:12287/:12325/:12342）；SAFE/FIGHT 区域角标经 SM_AREASTATE=708 位掩码下发（:11763-11772；AREA_FIGHT=$01/AREA_SAFE=$02，`Grobal2.pas:587-589/:784`），其余标志纯服务端。
- `SOURCE（GameOfMir 旁支，非本服蓝本）` GOM 的 `TMapFlag` 扩展标志 MUSIC/EXPRATE/PKWIN*/DECHP*/RUNHUMAN/RUNMON/NOGUILDRECALL/NODEARRECALL/NOMASTERRECALL/NOTHROWITEM/NODROPITEM/NOHORSE/NOCHAT（[GOM] `LocalDB.pas:633-815`）火炬没有；且 GOM `:810` 解析 NOHORSE 时误写 `boNOPOSITIONMOVE`（蓝本自身 bug）。本服数据怪癖：`NOREBONNECT`×2 为原包笔误（匹配不到、无效果）；`DARKNORECALL`×1 连写经前缀匹配只命中 DARK。
- `SOURCE` 火炬「未知暗殿」（M001）为官方隐藏地图：`[M001 未知暗殿] NORECALL NORECONNECT(E603)`（火炬 `MapInfo.txt:1529`），无门行、入口只有 NPC 两条——①E603 老人仅周六/日 20 点时段开放（脚本 `dayofweek`+`hour` 条件，火炬 `Market_Def/9Equ-E603.txt:90-101`），须「山洞凭证」（山洞蝙蝠/尸王3 掉），`checkhum M001 200` 限 200 人、`TimeRecall 180` 限 3 小时（`:124-134`；TimeRecall 引擎支持 `LocalDB.pas:1487`、`ObjNpc.pas:1252`、超时强制送回 `ObjBase.pas:11825-11828`）；②传送员 20000 金币 + 未知暗殿凭证随时直送（火炬 `Npc_Def/传送员-0.txt:309-316`，凭证由沃玛统领/骷髅统领 1/50、蚁系 1/500 等掉落）。殿内 MonGen 22 行为「普通怪 × 同名+1 削弱版变体」混编（沃玛教主1×400、白野猪1×100、尸王1×24 等）；变体共性：HP 大减、DC 变 0~X 单发爆发、攻速 3000ms（沃玛教主 HP2200/DC35-60 → 沃玛教主1 HP100/DC0-20；鹿 HP25/DC2-4 → 鹿1 HP1200/DC0-100），变体专属掉「神秘」任务系列。NORECALL 消费于群体召回指令（`ObjBase.pas:11041/11067`），NORECONNECT 消费于重登进图送回回程图（`:8798-8800`）。**本服已整体移除该机制**（2026-12-08 用户拍板：M001 进内容策略地图黑名单 + 老人 NPC 剥离 + 传送员 M001 分支删除；实现与本服定制登记见 `HANDOFF-PYSERVER.md` 与 wiki「本服差异」页）。
- `SOURCE` 「幻境」不是原版概念：火炬与 GameOfMir 两套蓝本全树检索「幻境」零命中；幻境十层（H0xx）与幻境凭证属 Gee 引擎私服/后期版本（证据仅在本仓 176 私服对照包，见 `docs/handoff/archive-2026-11-e.md` 的定性）。原版 T 系为具名普通地图（T0002 桃源之门、T0005 相思墓穴、T0008 静寂神庙等，火炬 `MapInfo.txt:2928-2962`），部分也刷「+1」系变体怪（白野猪1/尸王1/邪恶蝎蛇1 在 T0008），与幻境无关。本服无幻境地图。
- 多地图、门、复活与重生的当前实现状态见 HANDOFF。
- 本服刷怪密度、洞门开关及资源目录运维规则不属于稳定原版规格，分别见 `HANDOFF-PYSERVER.md` 与 `CLAUDE.md`，本文不复制。

## 8. UI & Interaction

- `SOURCE` 原版客户端为 800×600 DirectX 7，包含登录、选角、游玩场景；GUI 使用大量透明自绘控件和不规则命中区域，控件线索见 `docs/CLIENT_ANALYSIS.md`，关键行为仍须回查火炬。
- `INFERRED` 等距 tile 48×32 与部分动作帧表已有复刻侧资料，但本轮未逐项定位火炬常量；当前 Web 的缓存、插值、DOM 覆盖层、键位和触屏手势均不是原版证据，详见 `HANDOFF-PYSERVER.md`。
- `SOURCE` 火炬客户端存在 `CanNextAction/CanNextHit` 动作闸门（`Client/ClMain.pas:342-343/:3553/:3564`）；完整动作帧表和鼠标键位清单仍需从原版客户端逐项提取。
- `SOURCE` 火炬小地图对可见、未死亡且名字不含 `(` 的普通 Actor 使用 249 红点（`Client/PlayScn.pas:668-675`）；252 在 `ViewList` 绘制路径（`:690-703`），不能解释为“自家宝宝蓝点”。名字含括号是奴隶/宝宝识别线索。
- `SOURCE（GameOfMir 旁支）` `FilterShowName` 名字截断函数仅在 GameOfMir 检出，火炬零命中；不得把它当火炬原版函数。当前 Web 的宝宝命名、小地图与自动攻击策略见 HANDOFF。

## 9. Assets

- WIL/WIX 8 位调色板图库（`frontend/gfx/wil.mjs` 解码），WZL/WZX 加密格式解不了（12 周年后客户端不支持）。
- 地图 `.map`、音效 Wav、NPC/怪物 sprite 帧号：**1:1 对齐原版**是项目目标；特效帧号与协议语义权威参考 `HANDOFF.md`（永不编辑）。
- `SOURCE` 原版三段施法音：`Start=10000+serial*10`、`Fire=+1`、`Explosion=+2`（火炬 `Client/Actor.pas:1878-1880`；GameOfMir 旧引用 `Actor.pas:2319-2321`）。`Start` 在 `SM_SPELL` 播，飞行弹道命中再播 Explosion；当前资源缺音与静默策略见 HANDOFF。
- `INFERRED` 特效帧号的二手锚点来自 `HANDOFF.md` 与客户端分析，未逐项回查火炬前不统一标 `SOURCE`。后续取证必须定位 `magiceff.pas EffectBase/HitEffectBase`、`clEvent.pas FIREBURNBASE`、`PlayScn.pas MagExplosionBase` 等原版符号；现有数值清单与本服对齐状态见 HANDOFF，避免本文维护重复副本。
- `SOURCE` 飞行/爆炸帧公式：`EffectBase + FLYBASE + Dir16×10 + curframe` / `EffectBase + EXPLOSIONBASE + curframe`（L3 `docs/CLIENT_ANALYSIS.md:366-369`）。
- `SOURCE` 协议常量（L1/L3）：`CM_BUTCH=1007`、`SM_BUTCH=637`、`SM_DEATH=32`、`SM_SKELETON=33`、`RC_ANIMAL=50`、`RC_MONSTER=80`、`RC_ARCHERGUARD=112`（`DELPHI_SOURCE_TORCH_VS_GAMEOFMIR.md:64`，两版同值）。
- 素材版权不分发；`client_original/`（1.7G 安装包）非项目产物，不入微云备份。

## 10. Multiplayer / 网络模型

- **原版（L1）**：Delphi 客户端 ↔ M2Server，TCP + 6bit 编码，数字协议号（`Common/Grobal2.pas`）。
- **本复刻（L5/L6）**：WS TextFrame + UTF-8 JSON，`{"type": "..."}` 字符串消息类型（**非原版数字协议号**）。
- 服务端权威：命中/伤害/掉落/经验全部服务端结算；客户端只提交行动意图、播放表现。HP 走 `stats` 单播（与原版 `HealthSpellChanged()` 一致，原版 `SM_STRUCK` 里的 HP 更新被注释掉）。
- 方向常量 0..7（见 4.2）。本服当前消息类型数量、覆盖清单与 `PENDING_TYPES` 状态不在本文固化，分别查 `pyserver/service.py` 和 `HANDOFF-PYSERVER.md`。
- 原版协议历史清单见 `HANDOFF.md` §7；本服新增消息及每轮协议变化只记 `HANDOFF-PYSERVER.md`。

## 11. Verification

**已执行验证（本复刻，非原版）**：
- 双栈对照：`scripts/compare_stacks.py --java-port 8080 --py-port 8081 --full`，`golden/protocol_baseline_full.json` 可离线回放。
- 回归：`test_pyserver.py`、`test_all_messages.py --live`、`test_tick_systems.py`、`test_skill_official_values.py`、多套专项探针，详见 `HANDOFF-PYSERVER.md` 各轮次记录。
- 活服实测：`D:/Python310/python.exe -m pyserver` + 多 WS 会话 + Playwright（`D:/Python39/python.exe`），§229–§237 每轮均附断言与截图。

**原版行为验证方法（尚未执行）**：
1. 起原版 M2Server + 1.80 客户端，用 Cheat Engine/调试器读 `GetAttackPower`、命中、经验惩罚的实际取值，对照第 6 节公式。
2. 逐帧录制技能施放，核对 600/1200ms 飞行延迟、±2 坐标复核、三段音时序（L1 `Magic.pas`/`Actor.pas`）。
3. 实测 PK/灰名/红名/竞技场与守卫目标选择，对照 §4.9 各阈值。
4. 对照 L1 逐行复核 `docs/GAME_DATA_REFERENCE/` 中标记为非权威的社区数值。

**注意**：CLAUDE.md 强制工作规则 1 推荐「修 bug 本地起服务实测，未实测须标注」，与本文档 `VERIFIED=0`（原版实机未验证）是两件事——前者是本复刻的运行验证，后者是原版行为验证，不可互相替代。

## 12. Known Issues & Unknowns

**复刻差异的维护位置**：当前未实现项、等待拍板项、UI 简化、本服定制与修复进度统一见 `HANDOFF-PYSERVER.md` 的已知边界和各轮记录，不在本文保留易变清单。社区资料 `docs/GAME_DATA_REFERENCE/` 为 996/官服实测，非 Delphi 原版，禁止据此硬改。

**UNKNOWN / 待调查**：
1. 装备套装特殊属性（复活/护身/吸血）的火炬触发概率；GameOfMir 麻痹概率行号 `ObjBase.pas:22265-22268` 仅作旁支线索。
2. 火炬 NPC 脚本全部条件算子与 MapQuest 事件链。
3. 1.76 与 1.80 客户端在 sprite 帧号/动作表上的差异（`docs/CLIENT_176_VS_180_DIFF.md` 只有初步记录）。
4. 火炬玩家暴击公式；目前只有怪物 `TDoubleCriticalMonster` 等旁支线索，不得推导出玩家暴击。
5. 火炬武器升级公式、经验溢出升级回复、普通极品入口与掉落耐久公式。
6. 火炬命中/幸运/诅咒、魔法盾、物理/魔法减伤、自然回复、攻击间隔、经验惩罚、地面物品与尸体时长等公式；GameOfMir 已有线索不等于火炬已核实。
7. 原版实机逐帧验证（`VERIFIED` 为零的根因）。

**已由火炬直接取证、不再列为 UNKNOWN**：走 1 格/跑 2 格与斜向无 √2 归一化；魔法对动物 ×1.2；诱惑上限 `2+技能等级`；装备耐久归零保留；火球/雷电/火符延迟队列；治疗公式；红绿毒；共奴隶池；101 级经验表与三职业成长曲线；属性点分支未启用；安全区与换图 3 秒保护；PK 点阈值与衰减；小地图 249/252 绘制路径；三段施法音。GameOfMir 单独核实的公式仍须标旁支，不能混入此清单。

**已知蓝本/文档冲突**：
- 等级上限：火炬 `MAXLEVEL=101`；GameOfMir 为 500 → 本服对齐以火炬为准。
- 魔法对动物：火炬 ×1.2；GameOfMir ÷1.2 → 原版栏分别记录，本服当前选择见 HANDOFF §232。
- 诱惑上限：火炬 `2+技能等级`；GameOfMir 固定配置 5 → 本服当前选择见 HANDOFF §230。
- 耐久归零：火炬保留装备；GameOfMir 删除装备 → 不得合并成一条共同“原版”规则。
- `docs/GAMEDATA_GUIDE.md:476` 仍把 GameOfMir 写作权威路径 → 按 `DELPHI_SOURCE_TORCH_VS_GAMEOFMIR.md` 以火炬为准。
- 开门动画：GameOfMir 10 帧×300ms vs 火炬 230ms（`DELPHI_SOURCE_TORCH_VS_GAMEOFMIR.md:102-107`），属于蓝本差异。

**调查覆盖率（按本文档条目计，非原版机制全集）**：
`SOURCE` 集中于已直接核对的战斗/成长/PK/协议与客户端常量；`INFERRED` 集中于二手 UI/特效锚点与社区资料；`UNKNOWN` 集中于尚未换轨到火炬的战斗公式、套装、NPC/任务与实机验证。**未运行原版实机，`VERIFIED` 为 0，不能声称已完成原版行为验证。**
