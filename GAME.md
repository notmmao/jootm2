# GAME.md — 《热血传奇》（Mir 2 / 1.80 风格）原版行为规格

> 本文档记录**原版游戏实际如何运行**，作为 jootm2 复刻开发的行为依据与验证标尺。它不是策划案、技术架构或任务列表。
> 建立日期：2026-12-03。证据盘点截止：2026-12-03。
>
> **重要前提**：本项目**未运行原版客户端/服务端做实机逐帧验证**，故 `VERIFIED` 条目目前为零。
> 但与其他复刻项目不同，本项目拥有**原版 Delphi 源码**这一最高权威来源，因此 `SOURCE` 证据 unusually 充分——
> 所有数值/公式均可通过 `.pas` 文件与行号回溯。静态源码证据充分**不等于**实机验证，两条不可混淆。

---

## 证据等级

每项原版行为必须标注其一：

| 标记 | 含义 | 本项目现状 |
|---|---|---|
| `VERIFIED` | 通过原版实际运行和逐帧测试确认 | 当前无（未起原版实机） |
| `SOURCE` | 从原版代码、数据或资源确认 | **主体来源**：Delphi `.pas` 源码、`.map`/`.wil` 资源、配置文本 |
| `INFERRED` | 依据间接证据推断，未完全验证 | 部分条目（社区资料、实测反推） |
| `UNKNOWN` | 尚未调查或无法确定 | 见第 12 节 |

**实现状态与证据等级正交**，另行标注：`[实现: 已接入]` / `[实现: 近似]` / `[实现: 未实现]` / `[实现: 本服定制]`。
原版规格描述**原版行为**；`[实现: …]` 描述**浏览器版本当前状态**。二者不得互相覆盖。

## 证据来源分层（本项目特有，按权威性排序）

| 层级 | 来源 | 地位 |
|---|---|---|
| L1 | 原版 Delphi 源码 `D:\work\me\game\传奇\MIR2\GameOfMir`（GBK）：`M2Server/`（服务端）、`MirClient/`（客户端）、`Common/Grobal2.pas`（协议常量） | **原版行为最高权威**。修玩法/数值 bug 必须先对照具体 `.pas` 行号/常量（CLAUDE.md 铁律 3）。**蓝本优先级：火炬源码 > GameOfMir 副本**（`docs/DELPHI_SOURCE_TORCH_VS_GAMEOFMIR.md:0/3-13`）；冲突时以火炬为准、GameOfMir 仅作旁证 |
| L2 | `client_original/传奇1.76客户端`、`client_original/传奇1.80客户端`、`jootm2-base.apk` | 原版客户端安装包，**素材/协议参考**，不入 git（版权） |
| L3 | `HANDOFF.md`（远澜原版 Java 交接，**永不编辑**） | Java 时代权威基线：玩法数值、协议语义、特效帧号 |
| L4 | `HANDOFF-PYSERVER.md`（当前主交接，§N 轮次） | 用户拍板结论与保真还原证据的活文档；`docs/handoff/archive-*` 为只读历史 |
| L5 | `pyserver/`（Python 3.10 当前实现）、`src/`（Java 对照，不再演进） | **重制版实现**，非原版事实；可用于定位差异，不可反向当原版依据 |
| L6 | `frontend/`（原生 Canvas 2D 客户端） | 重制版客户端表现层 |
| L7 | `gamedata/mud2/DB/*.csv`（StdItems/Monster/Magic 模板，UTF-8）、`gamedata/Mir200/Envir/`（GBK 配置/脚本） | 模板与配置数据，字段语义源自 L1 的 `LocalDB.pas` |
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

**tick 周期**：`game.tickMs=100`（config/server.properties:18，L5）；原版 tick 单位 20ms（`ObjBase.pas` TCreature.Run，见 `util.py:17-24` 注释）。

## 3. Game States

**角色状态**：在线/离线、当前地图与坐标、方向（0–7）、动作（stand/walk/run/rush/attack/spell/struck/die）、HP/MP、PK 状态（灰名/黄名/红名）、是否托管/离线修炼（本服功能）。

**状态互斥与转换（L1 取证）**：
- 移动中攻击/施法会中断移动动作（客户端 `_action` 切换，见 L6 `ActorSprite.mjs`）。
- 死亡 → 复活（回城或原地，取决于道具/技能）→ 清除部分状态。
- 灰名（非法攻击白名）持续 60 秒（`ILLEGAL_ATTACK_MS=60_000`，`util.py:61`；原版 `ObjBase.pas:2824-2837`）。
- 红名判定：`PKLevel = pk_point div 100`（`ObjBase.pas:2236`），杀 1 人 +100（`PK_POINT_PER_KILL=100`，`util.py:63`）。

**客户端场景状态**：LoginScene → SelectCharScene → NoticeScene → PlayScene（须回 `noticeOk` 才进游戏，见 `HANDOFF-PYSERVER.md` §236 探针坑）；`PlayScene` 内叠加背包/装备/技能/商店/交易/行会等 DOM 窗口。

## 4. Core Mechanics

### 4.1 角色、职业与属性

- **属性字段**（L3/L7）：HP/MP、AC/MAC（物防/魔防）、DC/MC/SC（攻击/魔法/道术，均有 Min/Max 区间）、Hit（准确）、Speed（敏捷）、Luck（幸运）、等级、经验、背包 46 格（`BAG_SIZE=46`，`util.py:29`）、装备 13 槽（`EQUIP_SLOTS=13`，`util.py:36`）。
- 模板数据表头（L7，实测 2026-12-03）：
  - `StdItems.csv`：24 列 `Idx,Name,StdMode,Shape,Weight,AniCount,SpecialPwr,ItemDesc,Looks,DuraMax,AcMin,AcMax,MacMin,MacMax,DcMin,DcMax,McMin,McMax,ScMin,ScMax,Need,NeedLevel,Price,Stock`（388 行数据）。
  - `Monster.csv`：22 列 `Name,Race,RaceImg,Appr,Level,Undead,CoolEye,Exp,HP,MP,AC,MAC,DC,DCMax,MC,SC,Speed,Hit,WalkSpeed,WalkStep,WalkWait,AttackSpeed`（249 行）。
  - `Magic.csv`：19 列 `MagId,MagName,EffectType,Effect,Spell,Power,MaxPower,DefSpell,DefPower,DefMaxPower,Job,NeedL1,L1Train,NeedL2,L2Train,NeedL3,L3Train,Delay,Descr`（33 行）。
  - ⚠️ Magic 列序 ≠ 文件顺序：`DelayTime = Delay*10`；`NeedLevel` 是学习门槛（施放不检查）；`Spell` 是 MP 消耗（`HANDOFF.md` §10，源自 L1 `LocalDB.pas`）。

### 4.2 移动机制

- `SOURCE` 八方向，常量 0上 1右上 2右 3右下 4下 5左下 6左 7左上（`HANDOFF.md:581`，对应 Java `game/common/Direction.java`；原版 L1 `Common/Grobal2.pas`）。
- `SOURCE` 阻挡判定：`.map` 瓦片 `0x8000` 位为阻挡（`HANDOFF.md:613`；L5 `gamedata.py:393` `obj & 0x8000 → flag=2`、`:395` bng/mid 同判 → flag=1，`:279 can_walk = flag==0`）；地图 52 字节头 + tile，列优先 `i = x*height + y`；12/14 字节变体与 66 张带尾块活动图统一用 `map_tile_stride()`。
- `SOURCE` 移动执行顺序（L5 `world.py:2034 try_move`）：门 → `can_walk` → 占位检查；换图 350ms 短锁（`:1984`），期间在途 `move` 被丢弃（`service.py:570`）。`[实现: 近似]` 未找到原版「格/秒速度」字段，L5 的 `speed`/`hitSpeed` 仅为战斗属性。
- `SOURCE` 八方向常量 L1 `Common/Grobal2.pas:19-26`（`DR_UP=0…DR_UPLEFT=7`）；`WalkTo` 每步 x/y 各 ±1（`ObjBase.pas:1995-2035`）。`GetNextPosition` 按方向对 x/y 同时 ±nFlag，并校验 `sny>nFlag-1`、`sny<Header.wHeight-nFlag`、`snx<Header.wWidth-nFlag` 越界则不动（`Envir.pas:1110-1153`）。**斜向 x/y 各走同样格数，源码无 √2 归一化**（`SOURCE`）。
- `SOURCE` 跑步 `nFlag=2`、骑马 `nFlag=3` 按连续格检查（`ObjBase.pas:9384-9489`）；移动间隔走/跑均默认 **600ms**（`M2Share.pas:2119-2120`，`ObjBase.pas:9521-9525/9604-9608`），`POISON_STONE` 禁止走跑（`:9510/:9594`）。
- `SOURCE` 阻挡：`CanWalk` 要求 `chFlag=0` 且目标格无未死亡/未隐藏的 `OS_MOVINGOBJECT`（`Envir.pas:392-427`）；`CanSafeWalk` 另拒绝伤害 >0 的 `OS_EVENTOBJECT`（`:1157-1175`）。
- `SOURCE` 走路/跑步差异（L1 `ObjBase.pas:8995/:9049`，L5 `util.py:23-26`）：走步 `-200ms` 回血延迟、跑步 `-1200ms`；**每步位移均为 1 格**，跑步仅改变动画节拍与回血惩罚。
- `SOURCE` 地图门/传送：门开 5 秒后关闭（`DOOR_OPEN_MS=5000`，`util.py:34`）；瞬息移动传送后需给施法者下发 `changeMap` 快照重置镜头，否则客户端相机停在旧坐标（`HANDOFF-PYSERVER.md` §229 #7）。
- `INFERRED` 原版客户端点地寻路：L6 `frontend/map/pathfind.mjs` 实现点击寻路，原版细节需 L1 `PlayScn.pas` 逐行复核。

### 4.3 战斗：命中与伤害

**命中（L1 `ObjBase.pas:22240-22247`，L5 `handlers_combat.py:189-196`）**
- `SOURCE` 完全服务端掷骰；玩家命中点 = `5 + 准确 div 职业tick + 剑术技能加成`，怪物直接取 `Monster.csv` 的 `Hit`/`Speed` 字段。
- `SOURCE` 魔法命中闸门 `Random(10) >= m_nAntiMagic`（`handlers_combat.py:150-156`，L1 `Magic.pas` 各分支）：怪物 AntiMagic 恒 1 → 90%；玩家戴魔法躲避项链按项链值降低。**MAC 只减伤，不闪避**（旧实现 `1 + MAC//5` 属自造规则，已弃）。
- `[实现: 近似]` PvP 近战**无独立命中判定（永不 miss）**——L5 承自 Java 基线的已知边界，与原版不符但长期保留（CLAUDE.md 已知边界）。

**物理伤害（L1 `ObjBase.pas:2416` `GetAttackPower`，L5 `handlers_combat.py:107-120/159-175`）**
- `SOURCE` 掷骰 `base + Random(nPower+1)`；幸运 >0 时 `Random(10 - min(9,luck)) == 0` 取上界（幸运 1 → 1/9，幸运 7 → 1/3）；幸运 <0 时 `Random(10 - max(0,-luck)) == 0` 取下界。诅咒分支旧实现曾完全缺失，已补。
- `SOURCE` 近战伤害保底 `max(1, …)`（L5 `handlers_combat.py:407` PvE、`:504` PvP）；**魔法对玩家无此保底**（魔防高就是 0，L5 `world.py:1428/1435 max(0,…)`，`HANDOFF-PYSERVER.md` §231）。
- `SOURCE` 命中公式（L1 `ObjBase.pas:21978/22243-22247`）：`Random(AttackTarget.m_btSpeedPoint) < m_btHitPoint` 否则伤害归零。`m_btHitPoint = DEFHIT(5) + Bonus.Hit/BonusTick.Hit`（`ObjBase.pas:18563-18568`），`DEFSPEED=15`、道士 +3（`M2Share.pas:128-129`）；职业系数 **战 Hit20/Speed35、法 25/35、道 30/30**（`M2Share.pas:1725-1727`）。L5 实现见 `world.py:176/1356/1375/1398`（剑术 3:9/3、4:8/3、7:3/3）。
- `SOURCE` 减伤（L1 `ObjBase.pas:22414-22458`）：物理 `armor = AClo + Random(AChi-AClo+1)`，`damage = Max(0, damage-armor)`；魔法用 MAC 同理。魔法盾伤害 `×(Level+2)*8/100` 并扣盾（`:22432-22435/:24331-24347`）；护身戒指 `nSpdam=Round(damage*1.5)` 转 MP（`:2455-2467`）。麻痹概率 `Random(m_btAntiPoison+5)=0`，默认 5 秒（`:22265-22268`）。
- `SOURCE` 攻击间隔 `Max(0, 900 - m_nHitSpeed*25)`（L1 `ObjBase.pas:8774`，`M2Share.pas:2117/2170`）。玩家暴击公式**未找到**；仅怪物 `TDoubleCriticalMonster` 双次攻击（`ObjMon.pas:233/776-804`）。
- `[实现: 近似]` L5 魔法盾按官服 15/30/45/60%，与原版 `(Level+2)*8/100`（16/24/32/40%）口径不同（`world.py:1431`）。

**经验惩罚（L1 `ObjBase.pas:2250-2261`，L5 `util.py:74-90`）**
```
if player_level < mon_level + 10:  exp
else:                              exp - Round((exp/15) * (player_level - (mon_level+10)))
下限 1；g_Config.boHighLevelKillMonFixExp 默认 False（M2Share.pas:2141），故惩罚默认生效
```

### 4.4 技能与魔法

- `SOURCE` 法师/道士魔法伤害掷点（`handlers_combat.py:123-132`）：
  - 法师 `GetAttackPower(GetPower(MPow) + MC底, MC高-MC底+1)`（L1 `Magic.pas:247 GetRPow`）
  - 道士同式但取 SC。
  - 治疗术（`:135-142`，L1 `Magic.pas:308/:533`）：`GetAttackPower(GetPower(MPow) + SC下限*2, (SC上限-SC下限)*2+1)`。
- `SOURCE` **魔法对动物 ÷1.2**（L1 `ObjBase.pas:4577-4578 Round(nPower/1.2)`，L5 `handlers_combat.py:1310-1335`、`world.py:3215-3239`）：AOE/直发均无 race 系数，全库仅 `_delayed_magic` 与 `_resolve_boss_magic` 两处。2026-12-01 用户拍板按原版从 ×1.2 改回 ÷1.2（`HANDOFF-PYSERVER.md` §232）；本服 `Monster.csv` 除卫士系(race=11)外全部 race≥51，故几乎全部怪受影响。
- `SOURCE` **魔法 PvP**（L1 `Magic.pas:282/408/438`、`MagBigExplosion:1182` 的闸门只有 `IsProperTarget`，无 race 过滤）：2026-12-01 用户拍板还原原版，移除了原 `isinstance(target, Monster)` 闸门（`HANDOFF-PYSERVER.md` §231）。敌我判定在 `IsAttackTarget/IsProtectTarget`（`ObjBase.pas:21308-21513`）。施毒术可毒玩家（L1 `Magic.pas:357-378`）。
- `SOURCE` **魔法飞行队列**（L1 `Magic.pas:292/414/443 SendDelayMsg`，`ObjBase.pas:4565-4581`）：火球/大火球/雷电延迟 600ms，灵魂火符 1200ms；结算顺序 门槛→**记仇（MISS 也记仇）**→÷1.2→逐轴 ±2 坐标复核（走位可躲）→伤害。2026-12-01 已按原版实装（`HANDOFF-PYSERVER.md` §233）。
- `SOURCE` **红毒/绿毒语义**（L1 `ObjBase.pas:22472-22475/:4255-4263`，`HANDOFF-PYSERVER.md` §231）：
  - 红毒 `POISON_DAMAGEARMOR` **不是降 AC**，而是受击伤害（含装备磨损）×1.2。
  - 绿毒每 2500ms 一跳并清 `m_nHealthTick/m_nSpellTick` → **禁回血是绿毒**，非红毒。
- `SOURCE` 奴隶池（L1 `ObjBase.pas:7159/7165/7181`、`Magic.pas:853`、`M2Share.pas:2062/2066/2084`）：骷髅/神兽/诱惑共用单一 `m_SlaveList`；骷髅上限 1、神兽上限 1、诱惑固定 5（注释 `(nMagicLevel+2)` 是旧版残留，代码读固定配置）。2026-12-01 用户拍板还原共池（`HANDOFF-PYSERVER.md` §230）。
- `[实现: 未实现]` 装备 `btUndead` 对不死系加伤（L5 功能缺口）；大火球击退仍施法瞬间执行（原版独立 `RM_DELAYPUSHED` 600ms）；灭天火(45)/群体雷电(37)/结冰掌(44) 原版也走飞行队列，本服仍直结（§233 遗留）。
- `INFERRED` **社区实测倍率，非 Delphi 权威**（L8，仅供调优假设，禁止据此硬改）：战士刺杀 40/60/80/100%、半月 15/23/30/38%、烈火 1.4/1.8/2.2/2.6（`docs/GAME_DATA_REFERENCE/BILIBILI-BV1LwrCYdEFJ…md`）；法师雷电 24-31…40-67 +100% 魔法力、生物 83%/不死 125%（`BILIBILI-BV1xE4F65Efa…md:22-29`）；道士治愈 4-6…14-21、火符 13-16…24-35 +96% 道术（`BILIBILI-BV1YFxv6nEsC…md:22-27`）。视频口径为 996 引擎/官服，绿毒机制与官服不同。
- `SOURCE` MP 消耗（L3 `HANDOFF.md:85-87`）：`Round(Spell/4*(lv+1)) + DefSpell`；熟练度施法 +1~3；初始技能战士基本剑术 3、法师火球 1、道士治愈 2。样例（L7 `Magic.csv`）：火球术 Spell4/Power8-8/NeedL1=7，雷电术 Spell12/Power14-28/NeedL1=17。

### 4.5 物品与装备

- `SOURCE` 装备属性区间：DC/MC/SC/AC/MAC 的 Min/Max 参与掷骰；幸运/诅咒影响 `GetAttackPower`（见 4.3）。
- `SOURCE` 技能书：`StdMode` 4/41；学习门槛 = `Magic.TrainLevel[0]`（L1 `ObjBase.pas:23457 ReadBook`），**不是** StdItems 的 `NeedLevel`（书表全 0，原版客户端靠 `DuraMax` 编码书等级 `FState.pas:4185-4207`，本服数据不适用）。技能书在任何自动清包/卖货路径绝不卖绝不丢（CLAUDE.md 已知边界）。
- `SOURCE` 商店定价（L1 旁证 `DELPHI_SOURCE_TORCH_VS_GAMEOFMIR.md:73-80`）：买入 = `Price × 脚本 rate%`；卖出 = `max(60, PriceRate×0.8)`。
- `[实现: 近似]` 挖肉磨损 `5+Random(16)`、每刀耐久 `100+Random(201)`、掉落散布半径 1（L1 旁证 `DELPHI_SOURCE_TORCH_VS_GAMEOFMIR.md:59-63`）。
- `SOURCE` 快捷栏 `ItemArr[0..5]` 原版**不持久化**（`HANDOFF.md:526-532`）；原版无 Space 攻击，F9 背包、F10 状态（`:287/:519`）。
- `SOURCE` 丢弃规则（L1 `ObjBase.pas:16265→:1620`、`Envir.pas:1276-1310`）：物品 `DropItemDown` 半径 1，`GetItemEx` **不排除脚下格** → 落邻格第一块空格（扫描序 `(x-1,y-1)` 起），8 邻格全占才叠放，`AddToMap` 5 件硬上限；金币 `DropGoldDown` 半径 3。2026-11-30 已按原版修正（`HANDOFF-PYSERVER.md` §229 #5），修正前存在「满包拒绝时物品凭空消失」的 bug。
- `SOURCE` 地面物品存活 1 小时（L1 `ObjBase.pas:1784`，L5 `GROUND_ITEM_TTL_MS=60*60*1000`）；旧值 60s 是拍脑袋。
- `SOURCE` 消耗品使用间隔 300ms（`USE_ITEM_INTERVAL_MS=300`，`util.py:35`）；魔法药按类型解捆（§229 #12）。
- `SOURCE` 装备参数映射（L1 `ObjBase.pas:2943-2948`，逐格 `ApplyItemParameters` 且跳过 `Dura<=0`）：武器 AC→幸运、MAC→诅咒，`MAC2>10` 时 `HitSpeed += MAC2-10`，否则 `-= MAC2`（`ItmUnit.pas:556-579`）；人物幸运 = `AddAbil.btLuck - btUnLuck`（`ObjBase.pas:3401-3402`）。武器被诅咒逐级减 luck/加 unluck（≤10，`:2393-2407`）。
- `SOURCE` 受击耐久：`nDam = Random(10)+5` 扣除，≤0 装备消失（L1 `ObjBase.pas:22470-22503`）；掉落耐久 = `(DuraMax/100)*(20+Random(80))`（`UsrEngn.pas:1581`）。
- `SOURCE` 怪物掉落判定：`Random(MonItem.MaxPoint) <= MonItem.SelPoint`（L1 `UsrEngn.pas:1549-1581`、`LocalDB.pas:1387/1415-1416`）；MonItems 行格式 `n/m 物品名 [数量]`，金币 `count/2 + Random(count)`、耐久 20~100%（L3 `HANDOFF.md:80`）。
- `SOURCE` 样例怪物（L7 `Monster.csv:7/9`）：稻草人 Lv10/EXP36/HP25/DC1-2；沃玛战士 Lv30/EXP780/HP265/DC14-28。样例物品（L7 `StdItems.csv:3-8`）：金创药(小量) HP+20、魔法药(小量) MP+30、布衣 AC2-2/MAC0-1、木剑 DC2-5；药品 AC=HP、MAC=MP（`docs/GAMEDATA_GUIDE.md:187-198`）。
- `SOURCE` 玩家死亡背包：非红名 `Random(3)=0` 逐件判掉，红名可全掉（L1 `ObjBase.pas:26660-26675`）。`[实现: 差异]` L5 `world_extra.drop_gold` 自 2026-11-26 起按火炬口径允许全丢，`test_death_drop.py` 20/9 FAIL 即测试仍按 GameOfMir `nGold>=m_nGold` 拒绝（§239 记录为既有不一致）。
- 武器升级：L5 `pyserver/weapon_upgrade.py`（公式见第 6 节）；L1 逐行依据待核。

### 4.6 成长机制

- `SOURCE` 经验表前 10 级 `100,200,300,400,600,900,1200,1700,2500,6000`（L1 `M2Share.pas:2216-2226`），可由 `Exps.ini` 的 `Exp\LevelN` 覆盖（`:5145-5155`）；`MAXUPLEVEL=65535`（`M2Share.pas:91`）。L5 `world.py:187-202 NEED_EXPS` 共 101 级（1 级 100 → 101 级 2,140,000,000）。
- ⚠️ **等级上限存在两版口径冲突**：火炬源码 `MAXLEVEL=101`、写死 `NEEDEXPS[1..101]`（L1 旁证，`docs/DELPHI_SOURCE_TORCH_VS_GAMEOFMIR.md:66-71`），**与本服 101 级一致**；GameOfMir 副本 `Common/Grobal2.pas:1086` 为 `MAXLEVEL=500`。按 L1 分级规则「**火炬权威、GameOfMir 仅旁证**」（`DELPHI_SOURCE_TORCH_VS_GAMEOFMIR.md:0/3-13`），本规格以 **101** 为准，500 仅作异版记录。
- `SOURCE` 职业初始属性 Lv1（wiki 原版表，`data/website/index.html:19-20`）：战士 HP19/MP15/DC1-1；法师 HP16/MP18/DC0-1/MC0-1；道士 HP17/MP13/DC0-1/SC0-1/MAC0-1；三者负重 50/穿戴 15/腕力 12。⚠️ 本服当前 HP/MP 为 +3/+2 线性近似、攻魔道不随级增长，与原版表不一致（`docs/handoff/archive-2026-11-j.md:74`），记为 `[实现: 近似]`。
- `SOURCE` 经验溢出**只加 1 级并回 2000 HP/MP**（L1 `ObjBase.pas:1851-1871`）；L5 `world_extra.py:1063-1078` 一次加经验最多升一级，但**升级不回满 HP/MP**（与 L1 的 +2000 不同，记为 `[实现: 近似]`）。
- `SOURCE` 成长曲线（L1 `ObjBase.pas:1881-1936`、`M2Share.pas:2195-2201`）：
  - 道：HP `14+Round((lv/6+2.5)*lv)`、MP `13+Round((lv/8)*2.2*lv)`
  - 法：HP `14+Round((lv/15+1.8)*lv)`、MP `13+Round((lv/5+2)*2.2*lv)`
  - 战：HP `14+Round((lv/4+4.5+lv/20)*lv)`、MP `11+Round(3.5*lv)`；DC/SC 按 `lv div 7` 或 `div 5`
  - L5 曲线见 `world.py:123-156`。
- `SOURCE` **原版手动属性点分支在 `{$IFDEF FOR_ABIL_POINT}` 内且宏未定义，不生效**（L1 `ObjBase.pas:1950-1973`）；L5 `world.py:175` 明写「本项目没有升级加点系统（`m_BonusAbil` 恒 0）」——**此处与原版一致，非缺口**。
- `SOURCE` 道士召唤上限：骷髅 1、神兽 1、诱惑固定 5（见 4.4）。

### 4.7 掉落与经济

- `SOURCE` 爆率表：`gamedata/Mir200/Envir/` MonItems（GBK），按怪物基名查表。
- `[实现: 本服定制]` **黄圈精英**：MonItems 按基名 ×10（名单 `world.py RARE_MOBS`：骷髅0/骷髅战士0/掷斧骷髅0/骷髅战将0/僵尸10-50 + 骷髅精灵），名字外观同普通怪，前端金色光环 + 服务端下发 `rare`。
- `[实现: 近似]` **绿圈精英**：程序生成 5%（`elite.rate=0.05`），HP×2/DC×1.5/经验×3/爆率×5，绿色光环+绿名，**名字不带「精英·」前缀**（2026-11-29 起口径）。旧文档 `docs/ELITE_MONSTER_DESIGN.md:11` 写的「前缀『精英·』+绿色」「掉落不加倍」已被 `config/server.properties:79 dropMult=5` 与 CLAUDE.md 现口径取代——检索到旧文时以本节为准。
- 两者互斥：`_is_rare_variant` 把黄圈名单与「X0 系」排除出 5% 掷骰，防 10×5=50 倍叠乘（用户反馈「0版比 10 倍感觉高很多」的根因修复）。
- `[实现: 本服定制]` 周末双倍活动（`weekend.py`，概率 ×2 非数量 ×2，用户拍板）。
- `SOURCE` **怪物掉落普通极品**：每条适用掉落独立 `Random(10)=0` 后 `RandomUpgradeItem`（L1 `UsrEngn.pas:1578-1589`）；点数由 `GetRandomRange` 的 n 次 Bernoulli 生成（非均匀，L1 `ItmUnit.pas:183-369`）。2026-12-03 已实装（`HANDOFF-PYSERVER.md` §239），仅怪物掉落专用，商店/GM/任务不产极品。
- `SOURCE` 僵尸系技能书掉率：2026-11-30 曾按用户拍板 ÷3（§229 #3），**2026-12-03 已逐字节恢复原版**（§239，`e2df41e^` 的 11 个 MonItems），`config/game_rates.json` 的 `local` 规则默认 `rate=1.0`；需要再调时改配置，不再改 MonItems 文件。
- `SOURCE` 商店原版扣库存（`List20.Delete(ii)`），L5 未扣（HANDOFF-PYSERVER §0.6 已知缺陷）。

### 4.8 NPC、任务与交互

- `SOURCE` NPC 脚本 `#IF/#ACT/#SAY/#ELSEACT/ELSESAY` 直译（L5 `npc_script.py`；L1 `M2Server/Envir.pas`、L3 `HANDOFF.md`）。
- `SOURCE` MapQuest 任务触发（`world_extra.py`，L1 对应 M2Server 任务系统）；待核实点见第 12 节。

### 4.9 PK、安全区与地图规则

- `SOURCE` 非法攻击：主动攻击白名玩家后灰名 60 秒，期间对方反击属正当防卫 `IsGoodKilling`（`ObjBase.pas:2824-2910`，`util.py:59-61`）。
- `SOURCE` 红名与守卫：守卫目标条件 `PKLevel >= 2` → `pk_point >= 200`（`ObjMon2.pas:878`、`ObjGuard.pas:100`，`util.py:46-49`）；装备掉落阈值 `PKLevel > 2` → `pk_point >= 300` 从 `Random(30)` 提到 `Random(15)`（`ObjBase.pas:2547`，`util.py:50-55`）。
- `SOURCE` PK 点衰减：在线每 2 分钟 -1（变量名 `time10min` 是历史遗留，实际 2 分钟；`ObjBase.pas:7719-7724`，`util.py:56-58`）；**离线不衰减**。
- `SOURCE` 安全区定义（L1 `ObjBase.pas:21527-21561`）：地图 `Flag.boSAFE` **或**距复活点/红名点 ≤ `nSafeZoneSize`（默认 10，`M2Share.pas:1715`）；安全区内不可互 P（`:21516/:21262`）。
- `SOURCE` 传送后 3 秒禁止 PK（L1 `ObjBase.pas:21266-21328`，`M2Share.pas:1833-1834`）；复活点来自 `StartPoint` 配置（`M2Share.pas:1281/1716`）。
- `SOURCE` 竞技场 FIGHT/FIGHT3 三豁免（L1 `ObjBase.pas:20884-20885/:20983-20985/:21224-21225`，`HANDOFF-PYSERVER.md` §234）：竞技场杀人零 PK 点、死亡零掉落且不扣命运、互砍不挂灰名。`IsProperTarget` 通篇无 FIGHT 检查——靠结算豁免而非解锁敌对。
- `[实现: 未实现]` 安全区豁免与换图 3 秒保护：本服地图无标志位，近战/魔法一致未实现（L5 `world.py:2288`）。注意这两项**原版确有明确规则**（见上两条），缺口在本服而非原版未知。
- `[实现: 未实现]` FIGHT3 的 `m_nFightZoneDieCount` 计数与行会争夺（`CmdStartContest`，§234 遗留）。

### 4.10 本服特有功能（非原版，明确隔离）

以下为本服新增，**不得当作原版行为**：在线托管 AutoPilot（`autopilot.py`）、离线修炼 AFK（`afk.py`）、AI Bot 玩家（`bots.py`）、限时活动（`weekend.py`）、mod 内容包（`mods.py`）。
例如托管近掉落豁免（≤3 格先捡再打，`HANDOFF-PYSERVER.md` §235）是本服策略，与原版无关。

## 5. Entities

- **Player**：账号 → 角色（名/性别/发型/职业）→ 地图坐标/方向/动作/属性/背包/装备/技能/行会/PK 状态。
- **Monster**：由 `Monster.csv` 模板 + `MonGen` 刷怪配置生成；race 决定 AI 类派发（L1 `UsrEngn.pas:1831`）。
  - `SOURCE` 中立怪 race 51/52/80（鸡/鹿羊/奥玛）**不主动搜敌，被打才还击**；race 53 狼与 81+ 走 `TATMonster`，每 1.5–3 秒 `SearchTarget`（`util.py:64-69`，L1 `ObjMon.pas:415`）。
  - `SOURCE` 守卫 race 11/12/20/112（`util.py:40-45`）；大刀守卫视野 7，主动攻击怪物/红名/`m_boAttackPet` 时攻击召唤物。
  - `[实现: 未实现]` 天狼蜘蛛(118) 原版 `THighRiskSpider` 高风险双倍暴击；鹿 1/30 `TChickenDeer` 变种品质。
- **NPC / 守护兽**：NPC 由脚本驱动；召唤物（骷髅/神兽/诱惑怪/宝宝）有 `master_id`/`master_name`，共用奴隶池。
- **GroundItem**：金币堆与物品堆同池（`world_extra.py:672`，`GroundItem.gold>0` 即金币）。

## 6. Rules & Formulas

| 规则 | 公式 / 常量 | 证据 |
|---|---|---|
| 物理攻击掷骰 | `base + Random(nPower+1)`，幸运上界/诅咒下界分支 | L1 `ObjBase.pas:2416`；L5 `handlers_combat.py:107/159` |
| 魔法攻击掷骰 | `GetAttackPower(GetPower(MPow)+MC底, MC高-MC底+1)` | L1 `Magic.pas:247`；L5 `handlers_combat.py:123` |
| 魔法威力基础 | `mpow = Power + Random(MaxPower-Power)`（**不含上界**）；`get_power = round(n/4*(lv+1)) + DefPower + rand` | L5 `handlers_combat.py:80/:85` |
| 治疗量 | `GetAttackPower(GetPower+SC底*2, (SC高-SC底)*2+1)` | L1 `Magic.pas:308/533`；L5 `:135` |
| 近战命中 | `hit_point >= delphi_random(speed_point)`；玩家命中点 5+准确+剑术、敏捷 15+装备(+道士3) | L5 `world.py:176/1356/1375/1398` |
| 魔法命中 | `Random(10) >= m_nAntiMagic` | L1 `Magic.pas`；L5 `handlers_combat.py:150` |
| 魔法减伤 | `dmg = max(0, dmg - (macMin + Random(macMax-macMin+1)))`；魔法盾 `dmg*(15*(lv+1))/100` | L5 `world.py:1428/1431`（盾按官服 15/30/45/60%，非火炬 16/24/32/40） |
| 魔法对动物 | `Round(nPower/1.2)` | L1 `ObjBase.pas:4577-4578`；L5 §232、`handlers_combat.py:1389` |
| 战士被动/特技 | 剑术3/攻杀4/刺杀7 被动；12刺杀(除数5)、25半月(除数13)、26烈火10s冷却 `bonus=round(dam*(4+lv*4)/10)`；技能等级上限 3 | L5 `handlers_combat.py:1145-1181/:448/:452/:178`、`world.py:25` |
| 红毒 | 受击伤害 ×1.2 | L1 `ObjBase.pas:22472-22475` |
| 绿毒 | 每 2500ms 一跳，清回血 tick | L1 `ObjBase.pas:4255-4263` |
| 经验惩罚 | `exp - Round((exp/15)*(玩家等级-(怪等级+10)))`，下限 1 | L1 `ObjBase.pas:2250-2261`；L5 `util.py:74` |
| HP 自然回复 | 每 6000ms `MaxHP div 75 + 1`；heal_tick 初值 `600-min(400,Level*10)`，单次 `max(1,level//10+5)`，治愈池 5 | L1 `ObjBase.pas:11-12/:7548-7577`；L5 `util.py:21`、`world.py:2661/2664/2705` |
| MP 自然回复 | 每 16000ms `MaxMP div 18 + 1` | 同上；L5 `util.py:22`、`world.py:2711` |
| 走路/跑步回血延迟 | -200ms / -1200ms（跑步另 `spell_tick -= 200`） | L1 `ObjBase.pas:8995/9049`；L5 `util.py:25-26`、`world.py:2046` |
| 祝福油 | 先 `Random(20)==1` 5% 诅咒；随后 `<1` 必成、`<3` 1/(nRand+6)、`<7` 1/(nRand*40)、`>=7` 无效，`nRand=abs(dcMax-dcMin)//5` | L5 `handlers_items.py:284-328`（旧自造 50/30/20 已作废） |
| 武器升级 | 费用 10000、等待 1h；成功率 `min(85, 10+min(11,value)*7+bless-curse+luck)`；>63 额外 1/30、>79 额外 1/200；upDc/upMc/upSc 合计 ≥20 或 code=1 碎武器 | L5 `weapon_upgrade.py:27/29/:243/:249-251/:306-350` |
| 中毒间隔 | 2500ms | L5 `util.py:28` |
| PK 点 | 杀 1 人 +100；灰名 60s；红名阈值 200；装备掉率阈值 300 | L1 `ObjBase.pas:2709/2824/2236/2547`；L5 `util.py:49-63` |
| PK 衰减 | 在线每 2 分钟 -1 | L1 `ObjBase.pas:7719-7724`；L5 `util.py:58` |
| 移动间隔 | 走/跑均 600ms；跑步 `nFlag=2`、骑马 3 | L1 `M2Share.pas:2119-2120`；L5 未见格/秒字段 |
| 攻击间隔 | `Max(0, 900 - HitSpeed*25)` | L1 `ObjBase.pas:8774` |
| 安全区 | 地图 `boSAFE` 或距复活点 ≤10；换图 3s 禁 PK | L1 `ObjBase.pas:21527-21561/21266-21328` |
| 视野/仇恨 | 视野 12、仇恨 8、重生 15s | L5 `util.py:14-16`（`INFERRED` 与原版常量对应） |
| 背包/装备槽 | 46 / 13 | L5 `util.py:29/36` |
| 地面物品 TTL | 3600000ms（1 小时） | L1 `ObjBase.pas:1784`；L5 `util.py:33` |
| 门开启 | 5000ms | L5 `util.py:34` |
| 尸体消失 | 死亡后 3 分钟 | L1 `ObjBase.pas:3769` |
| 经验表 | 前 10 级 100/200/300/400/600/900/1200/1700/2500/6000；等级上限 500 | L1 `M2Share.pas:2216-2226`、L1 `Grobal2.pas:1086` |
| 服务器 tick | 原版引擎 1ms 轮询（20ms 累加回复）；本服 100ms | L1 `svMain.pas:1648-1671`；L5 `config/server.properties:18` |

**Java 数值语义铁律**（L5 `util.py`）：整数除法向零截断（`java_div`）、`Math.round = floor(x+0.5)`（`java_round`，但 Delphi `Round` 是银行家舍入，§232 专门用 `delphi_round`）、`getShort() & 0xFFFF` 无符号（struct 用 `H` 不用 `h`）。

## 7. Maps & World

- `SOURCE` `.map` 格式：52 字节头 + tile，列优先 `i = x*height + y`，`0x8000` 阻挡；12/14 字节 tile 变体 + 66 张活动图带尾块，统一 `map_tile_stride()`。
- `SOURCE` `MiniMap.txt` 索引 **1-based**（取图 `index - 1`）。
- `SOURCE` 多地图 + 地图门 + 死亡复活 + 怪物重生（`README.md` 已实现功能）；地图标志位来自 `MapInfo.txt`（如 `[0137 竞技场] FIGHT`，L1 `LocalDB.pas:584/:589` token → `boFIGHTZone/boFIGHT3Zone` 布尔字段）。
- `SOURCE` 尸王殿（Q004）刷怪密度 0.25 且需 `NEEDHOLE` 洞门（`HANDOFF-PYSERVER.md:402-407`、`config/server.properties:68-72`）；其他密度 D022×3/D023×1.5/D024×0.25。
- 资源目录：`resources/Data|Map|Wav` 三目录齐全才会生成 `resources.json`；`gamedata/Mir200/Map` 是 NTFS junction → `resources/Map`，**绝对禁止递归删除**（CLAUDE.md 铁律 2，曾删光 656 张地图）。

## 8. UI & Interaction

- `SOURCE` 客户端 800×600 全屏 DirectX 7；三大场景（登录/选角/游玩）。
- `SOURCE` GUI 大量透明自绘控件，不规则形状命中判定 `OnInRealArea`（L1/L3 `docs/CLIENT_ANALYSIS.md`）。
- `SOURCE` 等距投影 tile **48×32**（L6 `map/MapActor.mjs:16-17`；可视区 800×445，`core/config.mjs:6-10`）；三层渲染 `bng→mid→对象/实体按行遮挡`（`MapActor.mjs:1-6/970-994`），焦点行实体 alpha=0.5 两遍绘制（`:1114-1132`），血条名字最后单独一遍（`:1138-1143`）。地面滚动缓存 `FLOOR_ALIGN=4`、四态 cells、窗口平移 self-blit（`:45/:50-51/:352-408`）。
- `SOURCE` 动作帧表 `HA(start/frame/skip/ftime)`（L6 `actor/actorData.mjs:21-34`）：stand 0/4/4/200、walk 64/6/2/90、run 128/6/2/120、hit 200/6/2/85、heavyHit 264/6/2/90、spell 392/6/2/60、struck 472/3/5/70、die 536/4/4/120；帧号 = `start + dir*(frame+skip)`，dir 0–7。玩家死亡定格末帧，怪物尸体取 die 末帧（L6 `ActorSprite.mjs:102-143`）。`SOURCE` 动作切换对齐原版 `CanNextAction/CanNextHit`（L6 `PlayScene.mjs:1816-1829`）。
- `SOURCE` 鼠标判定（L6 `PlayScene.mjs:2117-2287`）：左键走/右键跑；Alt+左键挖尸；Shift+左键强攻；Ctrl+右键查装备；左键怪 → 攻击（距离 ≤1 或 =2 且刺杀）；NPC → 对话（客户端不限距，服务端限 15 格）；同格物品 → 拾取；相邻不可走格+鹤嘴锄 → heavyHit；空地按住节流 540/360ms。命中区贴图中央 40×70（`:2332-2361`）。
- `SOURCE` 键位（L6 `PlayScene.mjs:1751-1806`）：P 托管、Tab 地图、V 小地图、G GM、Esc、F9/F10/F11、Enter/@/! 聊天、1–6 药水、方向键/PgUp/PgDn、F1–F8 按技能绑定施法（`:1584-1597`）；**Space 不绑攻击**。
- `SOURCE` 音效映射（L6 `SoundManager.mjs`）：怪物 `Appr×10+200+offset`（`:49-58/734-741`）、魔法 `10000+id*10+{0,1,2}` 三段（`:685-727`）、BGM 编号 102 每 46s 重播（`:60-69/498-522`）、金币 106/升级 101（`:743-910`）；`itemDrop` 明确静默（`:882-886`）。首次手势解锁音频（`:298-321`）。
- `[实现: 近似]` 客户端对攻击/施法/受击/坐下做本地动作预测（L6 `PlayScene.mjs:1621-1626/1823-1844`），**坐标不预测**；镜头 `_viewX/_viewY` 匀速追赶，他实体按 `_stepDur` 插值。断线行为与原版不同：原版仅停界面，Web 提示并回登录重连 6×3s（L6 `main.mjs:69-126`）。
- `SOURCE` 宝宝显示名 `FilterShowName(基名)+(主人名)`（L1 `ObjBase.pas:2654-2663`）；小地图自家宝宝 **252 蓝点**、野怪 249 红点（L1 `PlayScn.pas:852-891`）；客户端靠括号识别宝宝不自动攻击（`ClMain.pas:2870`）。
- `[实现: 近似]` 大地图/系统菜单是 DOM 覆盖层简化实现。
- 本服附加：移动端黑边手势（左滑调光照/右滑调音量，`EdgeGesture.mjs`，§237）；屏幕适配与 DPR。

## 9. Assets

- WIL/WIX 8 位调色板图库（`frontend/gfx/wil.mjs` 解码），WZL/WZX 加密格式解不了（12 周年后客户端不支持）。
- 地图 `.map`、音效 Wav、NPC/怪物 sprite 帧号：**1:1 对齐原版**是项目目标；特效帧号与协议语义权威参考 `HANDOFF.md`（永不编辑）。
- 原版三段施法音：`Start=10000+serial*10`、`Fire=+1`、`Explosion=+2`（L1 `Actor.pas:2319-2321`）；`Start` 在 `SM_SPELL` 播，飞行弹道命中再播 Explosion。本资源包 sound.lst 的 10110/10111（雷电起手音）文件缺失，缺音静默（§229 #1）。
- `SOURCE` **特效帧号**（权威锚点，不得靠 WIL 猜帧）：一律查 L1 `magiceff.pas EffectBase/HitEffectBase`、`clEvent.pas FIREBURNBASE`、`PlayScn.pas MagExplosionBase`（`HANDOFF.md:4`）。已对齐：火墙 `FIREBURNBASE=1630`、爆裂 1660、冰咆哮 3850、圣言 3930、抗拒光环 900、瞬移 1600、地狱雷光 1680、诱惑 1570（`HANDOFF.md:417-424`）；灵魂火符飞行 `1160+Dir16×10`、爆炸 1360（`:464`）；幽灵盾 1320/神圣战甲 1340（`:473-478`）；困魔咒 1380（`:487`）。
- `SOURCE` 飞行/爆炸帧公式：`EffectBase + FLYBASE + Dir16×10 + curframe` / `EffectBase + EXPLOSIONBASE + curframe`（L3 `docs/CLIENT_ANALYSIS.md:366-369`）。
- `SOURCE` 协议常量（L1/L3）：`CM_BUTCH=1007`、`SM_BUTCH=637`、`SM_DEATH=32`、`SM_SKELETON=33`、`RC_ANIMAL=50`、`RC_MONSTER=80`、`RC_ARCHERGUARD=112`（`DELPHI_SOURCE_TORCH_VS_GAMEOFMIR.md:64`，两版同值）。
- 素材版权不分发；`client_original/`（1.7G 安装包）非项目产物，不入微云备份。

## 10. Multiplayer / 网络模型

- **原版（L1）**：Delphi 客户端 ↔ M2Server，TCP + 6bit 编码，数字协议号（`Common/Grobal2.pas`）。
- **本复刻（L5/L6）**：WS TextFrame + UTF-8 JSON，`{"type": "..."}` 字符串消息类型（**非原版数字协议号**）。
- 服务端权威：命中/伤害/掉落/经验全部服务端结算；客户端只提交行动意图、播放表现。HP 走 `stats` 单播（与原版 `HealthSpellChanged()` 一致，原版 `SM_STRUCK` 里的 HP 更新被注释掉）。
- 方向常量 0..7（见 4.2）；`GameService` Mixin 分派 46 类消息（Python 侧 `MIGRATED_TYPES`，`PENDING_TYPES` 必须空集）。
- 协议清单见 `HANDOFF.md` §7（C→S 约 30 类：login/register/listCharacters/createCharacter/enterGame/move/say/attack/castMagic/magicKeyChange/npcTalk/npcSelect/buyItem/sellItem/pickup/useItem/takeOnItem/takeOffItem/drop/moveItem/storage*/trade*/logout/ping；S→C 约 30 类：*Result/characterList/notice/enterGame/changeMap/entityAdd/entityRemove/move/stats/attack/spellCast/fireWall/doorState/death/chat/systemMessage/itemDrop/itemRemove/bagUpdate/npcSay/npcClose/pong）。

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

**注意**：CLAUDE.md 强制规则 1 要求「修 bug 必须本地起服务实测」，与本文档 `VERIFIED=0`（原版实机未验证）是两件事——前者是本复刻的运行验证，后者是原版行为验证，不可互相替代。

## 12. Known Issues & Unknowns

**已确认的复刻差异（非原版事实，不得回写规格）**：
- PvP 近战永不 miss；魔法对玩家无 `max(1,…)` 保底；安全区豁免/换图 3 秒保护未实现。
- 大地图/系统菜单 DOM 简化；灰名 `nameColor` 不即时重发。
- 商店未扣库存；天狼蜘蛛/鹿变种未做； lig0 贴图 additive 近似非原版 `FogCopy` 逐像素 ColorLevel。
- 等待拍板：疾光电影每目标固定 ×1.5（原版累乘）；灭天火/群体雷电/结冰掌飞行队列；装备 `btUndead` 对不死系加伤； FIGHT3 行会争夺。
- 社区资料 `docs/GAME_DATA_REFERENCE/` 为 996/官服实测，非 Delphi 原版；绿毒机制与官服不同，禁止据此硬改。

**UNKNOWN / 待调查**：
1. 装备套装特殊属性（复活/护身/吸血）的完整触发概率与 L1 依据；麻痹概率已有 L1（`ObjBase.pas:22265-22268`），其余待核。
2. NPC 脚本 `#IF` 全部条件算子的 L1 语义覆盖度；`QuestDiary #CALL` 子脚本 mod 分层（§238 二期候选）。
3. 原版 MapQuest 事件链与本服实现的逐项差异。
4. 1.76 与 1.80 客户端在 sprite 帧号/动作表上的差异清单（`docs/CLIENT_176_VS_180_DIFF.md` 有初步记录）。
5. 玩家魔法飞行队列的其他技能（灭天火/群体雷电/结冰掌）的确切延迟常数。
6. 玩家暴击公式——L1 未找到（仅怪物 `TDoubleCriticalMonster` 双次攻击）。
7. 武器升级公式的 L1 逐行依据（L5 `weapon_upgrade.py` 已实现，尚未对照 `.pas`）。
8. 原版实机逐帧的行为验证（`VERIFIED` 为零的根因）。

**已由 L1 取证解决、不再列为 UNKNOWN**（供后续检索参考）：八方向与斜向无归一化、走/跑 600ms 间隔、移动边界检查、命中/敏捷职业系数、物理/魔法减伤、攻击间隔、前 10 级经验表、三职业成长曲线、升级属性点分支未启用（`{$IFDEF FOR_ABIL_POINT}`）、安全区定义与换图 3 秒保护、PK 点阈值、怪物掉落判定式、玩家死亡背包掉落、耐久扣除与掉落耐久公式、特效帧号锚点、三段施法音公式、WS 协议常量。

**已知文档冲突（检索时以本规格口径为准）**：
- 等级上限：火炬 `MAXLEVEL=101`（本服一致）vs GameOfMir 副本 500 → 以火炬为准。
- 精英怪：旧设计 `docs/ELITE_MONSTER_DESIGN.md:11` 写「前缀『精英·』+绿色」「掉落不加倍」→ 现口径无前缀、`dropMult=5`。
- 稀有怪：旧设计 `docs/RARE_MOB_SYSTEM.md:8-24` 允许 0 版怪再中 5% 精英 → 现口径黄圈名单与 X0 系互斥，书率已恢复 `rate=1.0`。
- B站法师文档 `BV1nQrkYYEM7…md:25-26` 仍写「对怪 ×1.2 / 项目 ÷1.2 P0」→ 与 §232 最终拍板相反，以 ÷1.2 为准。
- `docs/GAMEDATA_GUIDE.md:476` 仍把 GameOfMir 写作权威路径 → 按 `DELPHI_SOURCE_TORCH_VS_GAMEOFMIR.md` 以火炬为准。
- 开门动画：GameOfMir 10 帧×300ms vs 火炬 230ms（`DELPHI_SOURCE_TORCH_VS_GAMEOFMIR.md:102-107`），未定。

**调查覆盖率（按本文档条目计，非原版机制全集）**：
`SOURCE` 为主体，集中于战斗/数值/PK/Delphi 常量映射；`INFERRED` 集中于职业成长、寻路、社区资料数值；`UNKNOWN` 集中于 L1 逐行未核对的成长/套装/NPC/任务细节。**未运行原版实机，`VERIFIED` 为 0，不能声称已完成原版行为验证。**
