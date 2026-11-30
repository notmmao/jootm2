# 尸王殿入口机制调研与本服出入（2026-11-30）

> 触发：用户在比奇矿区（D401 系）挖矿/走路时「莫名其妙被传进尸王殿秒杀」。
> 本文为取证报告：原版机制 → 本服现状 → 差异 → 优化方向。
> **实施状态（2026-11-30）**：方案 A+B 已实现并实机验证（见 §5）；方案 C 已按用户要求
> 以配置落地 `world.spawnRates` 加 `"Q004":0.25`（对齐沃玛大殿 D024 观感）。

## 0. 结论摘要

- **根因**：原版 `Q004 尸王殿` 带 `NEEDHOLE` 标志——通往它的 24 个暗门格子**只有当该格上存在
  「僵尸出土洞」（ET_DIGOUTZOMBI 事件，出土后仅持续 5 分钟）时才会传送**；本服 pyserver 的
  过门逻辑（`service.py:576` → `world.gate_at` `world.py:1851-1853`）只按坐标匹配、
  **不查任何地图标志**，也不存在洞事件的概念。于是矿洞里这些格子变成**永久、必触发、零提示**
  的隐形陷阱，挖矿走位踩中即入殿。
- 殿内刷怪（`MonGen.txt:2434-2436`）：尸王2×28 + 尸王3×1 + 尸王×2 共 **31 只**，
  中心 (15,15)，而入口落点 (14,14) **正落在怪堆中心**；尸王系 40-50 级、DC 18-36、
  攻速 2800ms（`Monster.csv:36-39`），矿区常见的 20-30 级玩家被数只围住几秒致死。
- 原版还有两条本服缺失的保险丝：① `NORECONNECT(D406)`——**掉线重登会把你随机扔回南部矿区**
  （原版 `ObjBase.pas:16607-16608`），本服 `_do_enter`（`service.py:455-466`）按存档原坐标恢复，
  在殿里掉线重登还回殿里，比原版更糟；② 出土洞有可见的持久 hole 贴图（原版
  `clEvent.pas:102-105`），本服 `digUp` 只画一帧尘土，没有「洞还在」的视觉提示。

## 1. 原版机制（Delphi 源码 + 数据取证）

### 1.1 数据层：入口是矿区里的隐藏坐标

`gamedata/Mir200/Envir/MapInfo.txt`（UTF-8 转换后，内容与原版一致）：

- 行 1535：`[Q004 尸王殿] NEEDHOLE NORECALL NORECONNECT(D406)`
- 入口共 **6 图 × 每图 4 格 = 24 格**，全部落款 → `Q004 (14,14)`：

| 源图 | 地图名（行 385-441，均带 `MINE` 采矿标志） | 入口坐标 |
|---|---|---|
| D401 | 比奇矿区 | (148,88)(149,88)(148,89)(149,89) |
| D402 | 东部矿区 | (137,107)(138,107)(137,108)(138,108) |
| D403 | 废矿区一层 | (106,182)(107,182)(106,183)(107,183) |
| D406 | 南部矿区 | (60,132)(61,132)(60,133)(61,133) |
| D421 | 毒蛇矿区一层 | (141,346)(142,346)(141,347)(142,347) |
| D422 | 毒蛇矿区二层 | (239,68)(240,68)(239,69)(240,69) |

- 另有两组被注释掉的 D401/D406 备用坐标（行 1542-1545、1562-1565），不生效。
- **MapInfo 全文没有任何 `Q004 →` 回程门**：尸王殿是单向往返靠「死/脱出道具/掉线」的险地。

### 1.2 代码层：NEEDHOLE = 踩门必须有「洞」

- 事件常量：`Common/Grobal2.pas:98` `ET_DIGOUTZOMBI = 1`。
- 过门判定（这是用户遭遇的直接对照点）——`M2Server/ObjBase.pas:20237`：

  ```pascal
  if (not TEnvirnoment(GateObj.DEnvir).Flag.boNEEDHOLE) or
     (g_EventManager.GetEvent(m_PEnvir, m_nCurrX, m_nCurrY, ET_DIGOUTZOMBI) <> nil) then
    ... EnterAnotherMap(GateObj.DEnvir, GateObj.nDMapX, GateObj.nDMapY) ...
  ```

  即：目标图带 NEEDHOLE 时，**玩家当前格上必须存在 ET_DIGOUTZOMBI 事件**才放行传送，否则踩了等于没踩。
- 标志解析：`LocalDB.pas:743-745`（MapInfo 尾部 `NEEDHOLE` → `MapFlag.boNEEDHOLE`）；
  `ObjBase.pas:12106-12113` 支持 NPC 脚本动态开关。
- 洞的产生（唯一来源）= race 95 怪出土：
  - `M2Share.pas:161` `MONSTER_DIGOUTZOMBI = 95`；工厂 `UsrEngn.pas:1884` → `TDigOutZombi`。
  - 名单（本服数据）：**僵尸2、僵尸20、石墓尸王**（`Monster.csv`，Race=95）。
  - `ObjMon.pas` TDigOutZombi：`Create` 即 `m_boFixedHideMode := True`（埋地不可见，视野 7）；
    `Run` 中发现 ≤3 格活目标 → `sub_4AA8DC`：

    ```pascal
    Event := TEvent.Create(m_PEnvir, m_nCurrX, m_nCurrY, 1, 5 * 60 * 1000, True);
    g_EventManager.AddEvent(Event);          // 洞 = 该格事件，存续 5 分钟
    SendRefMsg(RM_DIGUP, ..., Integer(Event), '');   // 出土广播，Event 句柄随消息给客户端
    ```

  - 洞开在**怪当时所站的格子**上；僵尸2 在矿区分布极密（如 `MonGen.txt` `D401 100 100 僵尸2 100 75 10`，
    列序 map/x/y/name/**range/count/interval**，与 `LocalDB.pas:1229-1236` nRange→nCount 一致），
    所以「挖矿时僵尸在脚边拱出地面→若恰好是门格→5 分钟窗口内踩洞入殿」是原版的偶遇式设计。
  - **挖矿动作本身不产洞**：原版 `TPlayObject.MakeMine`（`ObjBase.pas:24351-24474`）只出矿石/磨损，
    无事件/僵尸相关代码（已 grep 证实零命中）。
- 客户端表现：`RM_DIGUP` → `AxeMon.pas:766/794` 建 `TClEvent(ET_DIGOUTZOMBI)`；
  `clEvent.pas:102-105` 每帧叠画 **WEventEffectImages 洞贴图** + mon6 尘土
  （`ZOMBIDIGUPDUSTBASE=420+dir`）——洞存在期间地面有**常驻的可视化黑洞**，不是隐形陷阱。

### 1.3 尸王殿内：怪与逃生

- 刷怪（`MonGen.txt:2434-2436`，range/count/interval 列序）：

  | 怪 | 数量 | 等级 | HP | DC | 经验 | 备注 |
  |---|---|---|---|---|---|---|
  | 尸王2 | 28 | 50 | 500 | 18-36 | 2400 | 技能书主要产出（基础书 33.3%，见 HANDOFF §212） |
  | 尸王3 | 1 | 40 | 500 | 18-36 | 2400 | |
  | 尸王 | 2 | 40 | 500 | 18-36 | 240 | |

  （属性行 `Monster.csv:36-39`；全部 Undead=1，尸王2 落点散布半径仅 5，聚集在 (15,15)。）
- 逃生路径（原版）：
  1. **回城卷/随机传送卷照用不误**——`EatUseItems`（`ObjBase.pas:23518-23560`）shape 2/3
     只检查 `boNORANDOMMOVE`，Q004 未配 NORANDOMMOVE，可正常脱出。
  2. **NORECALL 只禁「记忆系统」类魔法**（拉人/拉宝宝：`ObjBase.pas:12950/12969/13066`），
     不影响玩家自己用卷轴跑路。
  3. **掉线重登兜底**：登录时若所在图 `boNORECONNECT` → `MapRandomMove(sNOReConnectMap, 0)`
     （`ObjBase.pas:16607-16608`）→ 随机落到 D406 南部矿区。
  4. 以上都不做 = 死在殿里回城复活。
- 设计意图：高风险高回报的隐藏秘境——洞短暂、有视觉提示、需要自备脱出卷轴，
  组队清尸王捡书才是正道；单人裸进必死，但**正常情况下你根本碰不到门**（除非恰好有僵尸
  在门格出土且你踩着洞走）。

## 2. 本服现状与出入（逐条对照）

| # | 项 | 原版 | 本服 pyserver 现状 | 后果 |
|---|---|---|---|---|
| 1 | 过门条件 | NEEDHOLE 门要求脚下有 5 分钟洞事件（ObjBase.pas:20237） | `world.py:1851 gate_at` 只比坐标；`service.py:576-588` 命中即换图，**不查 map_flags** | 24 格隐形门永久生效、必触发——用户遭遇的直接根因 |
| 2 | NEEDHOLE 标志 | TMapFlag.boNEEDHOLE | `gamedata.py:145-157` 已解析进 `map_flags`（`world.py:1442`），但全仓 grep `NEEDHOLE` 无任何消费点（同标志先例：NODRUG 在 `handlers_items.py:116` 有消费） | 数据在、逻辑断 |
| 3 | 洞事件 | g_EventManager，TEvent 5min，随 RM_DIGUP 把句柄发客户端持久画洞 | `world.py:2884-2902` race95 出土 AI 已保真（埋地→≤3 格→digUp 广播+1s 停顿），**但不落任何事件/时间戳**；前端 `PlayScene.mjs:2528-2533` 只画一帧尘土 | 「洞」概念整体缺失；玩家失去唯一预警信号 |
| 4 | NORECONNECT(D406) | 登录时按标志把玩家随机挪到 D406（ObjBase.pas:16607） | 未实现（grep `NORECONNECT` 零命中）；`service.py:455-466 _do_enter` 按存档 map/x/y 原样恢复 | **殿内掉线重登仍回殿内**，比原版更绝境；「挂机在尸王殿被围杀」风险被放大 |
| 5 | NORECALL | 只拦记忆系魔法，卷轴不受限 | 本服未实装记忆系魔法（无 recall handler）；`world_extra.py:1187 use_scroll` 行为恰与原版一致（只查 NORANDOMMOVE） | 无出入——逃生卷本来就可用 |
| 6 | 入殿提示 | 洞本身可见（常驻 hole 贴图）；无系统消息 | changeMap 静默，无「你掉进了尸王殿」类消息；Q004 尺寸 30×30 < 100，按 `world.py:1454-1460` 判据也**不会在大地图上标入口** | 玩家在无任何信息的情况下换图、被杀 |
| 7 | 殿内怪 | 同上表 | `spawn_monsters`（`world.py:1589-1618`）按 MonGen 原样刷 31 只；`world_spawn_rates` 未给 Q004 配倍率 | 落点即怪堆中心，秒杀体验与原版一致甚至更凶（原版玩家知道有洞才会进） |
| 8 | 托管/离线连带 | — | `afk.py:262-289 supply_gate_route` 把门当 BFS 边——Q004 无回程门，不会进补给路线（安全）；但矿区打怪的在线托管/离线角色同样会踩隐形门（同 #1） | 托管玩家在用户看不见时也会被送进去死 |

> 概率对比：原版入殿需「race95 恰好在 4 个门格出土 + 玩家 5 分钟内踩洞」的小概率偶遇；
> 本服是「走过该 4 格 = 100% 传送」。D401 门格 (148,88) 处于矿区中部走道上，日常挖矿/绕怪
> 极易踩中——这不是原版体验。

## 3. 优化方向（按推荐顺序）

### 方案 A：保真还原「洞开」机制（推荐，主修）

1. 服务端加最小事件格子表（如 `world.tile_events: dict[(map,x,y), until_ms]`，
   出土时写 `now + 5*60_000`，与原版 TEvent 存活期一致；无过期即删）。
2. `service.py` 过门处：目标图 `map_flags` 含 `NEEDHOLE` 时，要求脚下格有未过期洞，
   否则跳过传送（对应 ObjBase.pas:20237 的 or 条件，改动约 5 行）。
3. 登录落点补 `NORECONNECT`：`_do_enter` 读存档图若带 `NORECONNECT(x)` → 随机落图 x
   （原版 MapRandomMove；可复用 `world.random_walk_pos`）。
4. 前端（可选增强）：`digUp` 消息带上洞到期时间，洞存续期间常驻画 hole 贴图，对齐原版
   clEvent 的可预测性；不做也不影响正确性（洞不再是隐形陷阱已由 1+2 保证，但视觉提示缺失）。
- 验证（本地起服，遵守工作规则 1）：走到 D401(148,88) 不触发；手动注入洞事件后踩门→入殿；
  洞过期→再踩无效；殿内断开重登→落 D406。
- 效果：完全对齐原版「偶遇式」风险；矿区日常走位不再踩雷。

### 方案 B：低成本可读性补丁（与 A 叠加，偏离极小）

- 经洞入殿瞬间发系统消息：「地面塌陷，你掉进了尸王殿！」（含回城卷提示）；
  重登回 D406 时同样提示。原版无此消息，但本服地图名 HUD 有限，一句话能消除
  「我在哪/发生了什么」的懵圈感。
- 可选：race95 在**门格**出土时追加一条本地提示「脚下的泥土陷出一个黑洞……」，
  给懂行玩家捡漏机会（原版靠贴图传达同样的信息）。

### 方案 C：若判断对本休闲服仍然过狠（旋钮，全部不动代码/可回滚）

- 殿内密度：`config/server.properties` 的 `world.spawnRates` 给 Q004 配 <1 倍率
  （机制现成，`world.py:1590-1616`，保底逻辑不会抹光唯一 boss）。
- 加回程门 `Q004 14,14 → D401 150,90` 之类（私服常见改法，**偏离原版**，慎选）。
- 直接把 MapInfo 六组入口注释掉/在 gate 装载处黑名单 Q004 目的地（等于移除秘境，损失
  尸王2 技能书来源的可达性——尸王系是高级书的重要掉落，见 docs/MODS-REPORT.md）。
- 等级门槛（如 <35 级踩洞不传送并提示）——原版无，属纯体验改动。

### 推荐组合

**A（1+2+3）+ B 的第一条**。A 把「必死隐形陷阱」还原成「偶发但可预见的原版秘境」，
同时修掉殿内掉线重登回殿里的比原版更糟行为；B 消除信息黑洞；C 留作用户实测后的降压旋钮。
改动集中在 `service.py`（过门、登录）、`world.py`（事件表、digUp），不碰 gamedata，
与 `test_pyserver.py`/`test_all_messages.py` 回归兼容，完成后按惯例更新 HANDOFF-PYSERVER.md 新章节。

## 4. 已知未覆盖点

- 原版过门前还有 `Envir.ArroundDoorOpened`（地图门开关状态，ObjBase.pas:20235）——MapInfo
  的 Q004 门不涉及地图门数据，未纳入对比范围。
- 石墓尸王（race95，HP 15000）在未知暗殿 M001 等图同样产洞，但那些目的地无 NEEDHOLE，互不影响。
- 本服未实装记忆系魔法，NORECALL 实际无消费场景（表中 #5）。

## 5. 实施记录（2026-11-30，A+B+C，未部署）

### 改动

| 文件 | 内容 |
|---|---|
| `pyserver/world.py` | ① 模块常量 `HOLE_DIGUP_MS = 5*60_000`（原版 TEvent 存活期）；② `GameWorld.hole_state: dict[(map,x,y)→到期ms]`；③ race95 出土块写洞（对应 `ObjMon.pas:1214 AddEvent`）；④ 新方法 `map_flags_of`（大小写不敏感标志查询）/`hole_at`（过期顺带清除）/`gate_open`（NEEDHOLE 门=脚下必须有洞；GM 免检为本服调试约定，原版无对应物）/`noreconnect_target`（解析 `NORECONNECT(x)`）；⑤ tick 新增 `_expire_holes`（事件到点消失）。 |
| `pyserver/service.py` | ① `_move` 过门：`gate is not None and not world.gate_open(...)` 即 return（**隐形必踩门 → 原版偶遇式洞门**）；经 NEEDHOLE 门入殿补系统消息「地面塌陷，你掉进了尸王殿！可用回城卷/随机传送卷离开。」。② `_do_enter`：登录图带 `NORECONNECT(x)` → `random_walk_pos` 改投 x（原版 `ObjBase.pas:16607` 语义），提示「你离开了尸王殿，出现在南部矿区。」；死亡回城分支优先于改投（地图对不上时不报错误提示）。 |
| `config/server.properties` | `world.spawnRates` 追加 `"Q004":0.25`（尸王2 28→7、尸王3 1→1、尸王 2→1 保底；对齐沃玛大殿 D024=0.25 观感，含逐图注释）。 |
| `scripts/test_hole_gate.py`（新增） | 洞门语义离线回归 15 项。 |

gamedata（MapInfo/MonGen/Monster）**零改动**；前端零改动。

### 验证（本地实机，遵守工作规则 1）

- 离线：`test_hole_gate.py` 15 PASS；`test_pyserver.py` 132 PASS；`test_spawn_rate.py`
  13 PASS；`test_autopilot.py` 51 PASS；`test_tick_systems.py` 189 PASS/1 FAIL
  （「洞蛆1 文件名尾随空格」既有失败，stash 前后复跑一致，与本次无关）。
- 实机 E2E（`data/shiwang_e2e.py`，进程内 pyserver:8104 + 真实 WS 客户端，非 GM 账号）
  **17 PASS / 0 FAIL**，走完整因果链：
  1. 非 GM 玩家踩 D401(148,88) → **不传送**（修复前 100% 跳殿，即用户投诉点）；
  2. 门格埋 race95 僵尸2 → 玩家 3 格内触发 `digUp` → `hole_state` 登记、存续 300s；
  3. 怪被清走后洞仍在（对齐原版事件独立于怪）→ 再踩门 → 传送 Q004 (14,14)，
     标题=尸王殿，「地面塌陷」消息到达；
  4. 殿内（存活状态）断线 → 落库 map=Q004 → 重登随机落 **D406** + 改投提示。
- 密度对比截图（探针实例 8101，GM 免战只影响探针进程）：见
  `data/shiwang_shots/Q004_before.png / Q004_after.png / D024_before.png`；
  Q004 可见怪 31 → 0.25 倍后约 9，观感对齐沃玛大殿。

### 未部署

未跑 `scripts/deploy_image.sh`、未 scp；线上不变，等用户白天实测后另行部署指令。
