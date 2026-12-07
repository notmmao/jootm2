# 外服入侵 mod 设计与实施计划

> 状态：实施完成且**本地端到端实测通过**（2026-12-07，独立端口/独立库）；用户已授权线上启用并部署，本次 `deploy_image.sh` 生效。活文档——后续调整参数、扩展积分玩法都更新本文件。
> 交接落点：`HANDOFF-MODS.md` §11（实现细节与坑）；本文保留设计意图、决策依据与待办。

## 1. 核心目标

不是「加几个会打架的假人」，而是做一个**可反复运营的低风险 PvP 事件场**：

1. 外部势力（光头帮）成建制入侵比奇省，玩家有动机应战、围观、围剿。
2. 战斗有输赢节奏：有限药水、会死、会躺尸、会在据点复活——不是无限站桩。
3. 事后有话题：全服击杀播报、积分、结算战报、垃圾话与嘲讽。
4. 运维可控：周排期 + GM 手动开停 + 持久日志，玩家装备与掉落风险在可接受范围。

## 2. 用户已确认的决策（2026-12-07）

| # | 决策 | 说明 |
|---|---|---|
| 1 | 掉装备沿用原版 PvP | 玩家被入侵者杀死照常掉装备；入侵者**不拾取**，掉落留原地可捡回 |
| 2 | 设置积分 | 只记录与结算展示，积分后续如何兑换/惩罚**暂不处理** |
| 3 | 复活补满药水 | 每命有限库存，复活时恢复到初始配置量，避免后半场全是残血靶子 |
| 4 | 自动周排期 + GM 手动 | 直接做自动排期；用户自行用 GM 命令开停测试 |
| 5 | 全服击杀播报 | 玩家被入侵者击杀时全服 `systemMessage`，不再只本地喊话 |

补充要求：**药水规格不能写死小量**（`金创药(小量)` 回血 20 太少）；**药水与装备都做成 mod 可配置项**。

## 3. 架构决策

沿用上次怪物攻城确立的纪律：**引擎只提供通用能力，mod 承载活动语义**。

- **引擎侧** `pyserver/bots.py`：新增通用 `mode="invader"` 行为模式（主动搜寻真人、有限药、药尽撤退、可配复活延迟/据点/补装补药）与 `BotManager.spawn/despawn`。不含「外服入侵」「光头帮」等活动名。
- **mod 侧** `mods/foreign-invasion/`：排期、生成 bot 配置、GM `@入侵`、垃圾话文案、积分统计、全服播报、结算、JSONL 日志。
- **完全复用**：`world.pvp_block_reason`、`kill_player` 掉落与灰名/正当防卫判定、`broadcast_around` 同城喊话、`§10` 通用事件通道（`eventNotice`/`eventCountdown`/`eventBgm`）、`SiegeLog` 式 JSONL 范式。
- **零改动**：核心玩法函数、协议基线、前端（无新增素材、无新消息类型）。

关键机制：入侵者先动手 → `wear_struck` 调 `mark_illegal_attack` 给 bot 标灰名 → 玩家反击击杀它是正当防卫，**不加 PK 点**（原版 `IsGoodKilling`，非本 mod 自造）。

## 4. 战斗循环

```text
据点漫游 → 视野内锁定真人 → 近身攻击 + 低血量喝自带药
        → 药尽撤退并嘲讽 → 倒地 5 分钟 → 据点随机点复活（补满血/药/装）→ 回到漫游
```

- 感知 8 格（客户端视野 12 格），漫游半径 18–25；不进三个复活点半径 12 的禁区。
- 攻击走 `srv._attack(p.session, ...)`，移动走 `_walkable` + `srv._move`，喝药走 `srv._use_item`。
- **不挂 AutoPilot**：`BotPilot.avoid_real_targets=True` 且会主动补给/捡物，与「有限药、不拾取」冲突。

## 5. 默认配置（全部可由 mod 配置覆盖）

| 项 | 默认值 | 配置位置 |
|---|---|---|
| 规模 | 12 名普通入侵者 + 1 名「光头帮主」（32 级，可关） | `config/invaders.txt` |
| 装备 | 普通：罗刹 + 重盔甲(男)；帮主：炼狱 + 重盔甲(男) | `config/invaders.txt` 的 `equipment=` |
| 药水 | 每人 **强效金创药 ×6**（回血 90/瓶），低血量才喝 | `config/invaders.txt` 的 `potions=`（名称×数量，可多组） |
| 刷新据点 | `(250,650)` / `(620,600)` / `(330,300)` / `(400,230)`，各 3 名 | `spawnAnchors=` |
| 复活 | 5 分钟躺尸，据点半径 12 随机点，补满血/药/装 | `reviveDelayMs` / `respawnRadius` |
| 禁区 | 三个复活点 `(289,618)` / `(650,631)` / `(334,266)` 半径 12 | `sanctuaryRadius=` |
| 排期 | 每周六 20:00–20:30（可改）；GM 可随时开停 | `config/schedule.txt` |
| 积分 | 普通击杀 +1，帮主 +5（只记录与展示） | `scoreNormal` / `scoreBoss` |
| 播报 | 击杀全服 `systemMessage`；垃圾话同城 `chat` | `announceKill=1` |

> 比奇省地图 id=`0`，尺寸 700×700；据点坐标经 `_free_near` 半径 8 校正到可走格。

## 6. 实施清单

- [x] 引擎：`Bot` 新增 `invader` 模式状态机 + 有限药/撤退/复活可配字段
- [x] 引擎：`BotManager.spawn(cfg)` / `despawn(p)`；`revive()` 支持按 bot 配置的复活点与补药；`_spawn()` 发初始药
- [x] mod：`mod.json` / `logic/invasion.py` / `config/schedule.txt` / `config/invaders.txt`
- [x] mod：排期 + GM `@入侵 start/stop/status/reload` + 事件公告/倒计时（复用 §10）
- [x] mod：积分统计（轮询法）、全服击杀播报、垃圾话/嘲讽、结算战报、JSONL 日志
- [x] 测试：`scripts/test_mod_invasion.py` (39/0) + `scripts/test_bots.py` (29/0) + `test_mod_siege.py` (81/0) + `test_pyserver.py` (152/0)
- [x] 本地端到端实测：独立服务 + 真实 WS，GM start/传送/被杀/status/stop 全链路；修复 3 个通用缺陷（详见 `HANDOFF-MODS.md` §11 坑⑥⑦）
- [x] 文档：`HANDOFF-MODS.md` §11 实现落点与坑
- [x] 部署：用户 2026-12-07 授权线上启用；`mods.server.json` 加 `foreign-invasion`，`deploy_image.sh` 一步完成镜像重建 + 按清单 scp mod + compose 重启

## 7. 明确不做 / 后续候选

1. 积分兑换、排行榜持久化、称号奖励——用户明确「后面怎么处理先不用管」，本期只统计与展示。
2. 入侵者掉落的装备归属与回收策略——本期留地面，靠原版 TTL 自然消失。
3. 跨地图追击 / 多帮派混战 / 入侵者之间结队支援——本期单图单帮派。
4. 前端新增 UI（如积分面板）——本期只用现有聊天板与横幅，零带宽增量。

## 8. 变更记录

- 2026-12-07：初版设计，用户确认 5 项决策与「药水/装备可配」；完成引擎通用 invader 模式、mod 全量实现与四套回归。
- 2026-12-07：本地端到端实测揪出并修复 3 个通用缺陷（GM 分发参数、强制场次被排期清场、击杀归因）。
- 2026-12-07：用户明确「提交，然后 scp 到阿里云并重新打包部署」；`mods.server.json` 启用本 mod，随本次镜像部署上线。
- 2026-12-07（本地实测）：独立端口 8081 + 独立库拉起服务，真实 WS 验证 13 人生成/垃圾话/击杀嘲讽/全服播报/阵亡入账/清场结算；修复核心 GM 参数分发、强制开始被窗口终止、PvP 击杀归因三个通用缺陷，并补回归。日志样本 `data/invasion-logs/2026-12-07.jsonl`。
- 2026-12-07（自带音频）：用户要求素材放 mod 目录而非 `resources/Audio/`；新增 §10.6 公共能力（静态路由 + 前端 URL 直传），本 mod 与怪物攻城同步改造并在 `assets/` 挖坑。配置 `bgm=` 从编号 key 改为 assets 文件名，两 mod 版本升至 0.1.1 / 0.2.1。
- 2026-12-07（用户实测四问题）：①同据点扎堆 → 引擎 `spawnSpacing` 最小间距（默认 0，本 mod `invaders.txt` 配 2）；②③靠近 2 格就停、多 bot 只有一只贴身打 → 根因是服务端对玩家只有 1 格才结算而 bot 在 2 格空挥，`_tick_invader` 改 `d<=1` 出手、2 格继续贴近；④逃跑后方被堵卡死 → `_invader_step` 由单方向改为 8 方向打分逐个试探。回归 `test_bots.py` 39/0（新增 10 条），其余套件 50/0·90/0·152/0。
- 2026-12-07（扎堆根治 + 音频中文名）：用户反馈间距参数仍可能两只相邻 → `invaders.txt` 从 4 据点×3 人、半径 8 改为 **12 据点×1 人、半径 3**，实测 13 只全生成、最小间距 6 格、零同格零相邻（坐标已逐一验证可走）。BGM 中文/空格文件名被 `_asset_url()` ASCII 白名单拒绝 → 两 mod 同构改 `quote(safe="")` 编码（静态路由本就 `unquote`），真实文件名端到端断言覆盖。回归 `test_mod_invasion.py` 52/0、`test_mod_siege.py` 93/0。
- 2026-12-07（攻城守卫还击）：攻城怪能打掉弓箭护卫的血但守卫不还击 → 核心 `pyserver/world.py` 对齐原版 `TArcherGuard.Run`/`TGuardUnit.IsProperTarget`：`_resolve_target` 增守卫专用野怪分支（复用三条件、距离过滤、600ms 节流）、远程/近战命中守卫写 `last_hiter_id/target_id`。新测 `scripts/test_guard_vs_wild.py` 11/0。视野口径差异（原版 12 / 本服 `AGGRO_RANGE=8`）留案未改全局常量。
- 2026-12-07（光头帮遇活动怪先打怪）：用户要「遇到怪物入侵先攻击怪，再说『咱们的事先放一放』」。核心加通用 `Monster.event_tag`（攻城刷怪置 mod id）；invader bot 加 `priorityEventTag`（视野内带标记的怪优先打、绕过 sanctuary 禁区，切目标喊 `eventFight`，怪没了回落真人）；`invaders.txt` 配 `priorityEventTag=monster-siege` + `line.eventFight=咱们的事先放一放，先收拾了这些怪物再说！`。坑：配置 key 全 `.lower()` 把 `line.eventFight` 变 `eventfight`，与 `say_event("eventFight")` 对不上→台词永不播，解析器对已知驼峰名做还原映射。回归 `test_bots` 43/0、`test_mod_invasion` 56/0。
- 2026-12-07（守卫太强 + 教主 0 伤 + GM 倒计时 + 清场结算）：`guard_min_damage` 3→12（40 场推演 12 点时守卫 28 秒倒下、怪存活 17.8 只）；沃玛教主 `HitHit2(pwr/2,pwr/2)`（ObjMon.pas:865 原版明文）两段减 AC/MAC30 恒 0 且绕过保底 → `_hit_hit2_splash` 加同构保底、并对 mod 攻城怪放开守卫进溅射列表；`@攻城 start` 改走完整倒计时；怪全灭自动 `_stop()` 结算回落 BGM。另有电僵尸 race94 还原为原版 `RM_LIGHTING` + 贯穿魔法（新增 `lightning` 消息与前端 jgdy 射线）。回归 `test_mod_siege` 100/0、`test_guard_vs_wild` 14/0、`test_lighting_zombie` 7/0。
