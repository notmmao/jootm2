# 离线挂机问题修复方案（2026-12-10 三角色线上复盘）

> 状态：执行中（本文档为会话目标锚点，暂停/续跑以此为准）。
> 证据源：线上 `data/afk-logs/2026-12-10_{叶奈法,燕赤霞,测试1}.jsonl`（已拉到本地 `data/tmp_analysis/`）。

## 一、背景与根因（已取证，勿重复分析）

| # | 现象 | 根因 |
|---|------|------|
| ① | 法师叶奈法明明很多怪却卡 stall_grace 不动 | 远追震荡：追 40+ 格外远怪，目标移动致路径反复失效，多目标拔河，净位移≈0；宽限 3 次用尽即 rest 下线 15 分钟 |
| ② | 进图（D011）后要先走一段到锚点才开打，途中被围殴 | `remote_start` 落点用全图随机点，常落荒区；锚点=该随机点 |
| ③ | 清包把魔法药(大)包卖掉（每包买 3608 卖 1804，4h 倒亏 21648 金） | StdItems 药包 **stdMode=31** 不在卖货/丢弃保护名单 `(0,3,25,4,41)` |
| ④ | 打不了几只就回城，路上浪费时间 | 法师蓝 keep=18 封顶（每次仅 3 包 18 瓶），12~20 分钟/趟 |
| ⑤ | 显示「出售给仓库管理员」 | 卖货按「谁肯出价且最近」选商人，仓库 NPC 也登记为 merchant。功能正常，用户拍板**不用管** |
| ⑥ | 道士燕赤霞挂 D601 却跑盟重省打怪（527 次丢弃+39 次修理白烧） | 无「猎场忠诚」：死亡/rest 重登/重启 resume 只回 home/存档点；16:03 部署重启瞬间存档位恰在盟重 |
| ⑦ | 战士测试1「出售重盔甲(男)+4475」 | 只卖背包不碰身上，属「专程进城全清」正常折金；用户要求改为保货规则（见 P2-8） |

## 二、目标（本轮全部达成）

### P0 必修 bug
- **P0-1 药包保护** ✅：卖货两处 + 丢弃链路加 stdMode 31 保护。验收：进城买 3 包，出城仍 3 包。
- **P0-2 猎场忠诚** 🔄：`OfflinePilot.target_map`（=会话表 map_name/计划猎场）。死亡复活、rest 重登、重启 resume 后人若漂到猎场外 → tick 帧首传送回猎场怪堆落点（血量<50% 不传送，交给补给链先回血）。杜绝⑥及其派生浪费。

### P1 效率
- **P1-3 stall 震荡修复** ⏳：覆盖 `_nearest_monster` 实现粘追同一远怪；同目标 CHASE_STALL_MS(2min) 内无实质逼近 → 拉黑该怪 10min + 就近漫游换区 45~70 格（ROAM_MS 单程）；stall_grace 事件补 target/dKills 字段。
- **P1-4 法师续航** ✅：POTION_KEEP 法师蓝 18→36（6 包 6 格），买药封顶 24→48。目标 30+ 分钟/趟。
- **P1-5 进图即开打** ⏳：`remote_start` 落点改 `monster_dense_pos`（怪堆中心，已在做）；用户补充指示「进门就可以立刻开打，不用锚点跋涉」；GOTO_ANCHOR 被围殴加主动还手（放宽 `_defend_blocker` 判据为被攻击即清）。

### P2 用户拍板项
- **P2-6**：仓库管理员收货**不用管**（用户明示）。
- **P2-7 跨门修理** ⏳：盟重省修理商在子图（铁匠铺/武器铺 0151、项链店 0154），用户指正「有修理商人，需要进门，你要加入」。修理寻商要跨门链路（复用 supply_gate_route）。注意：进城修完须回到补给城再买药，防 BUY 在无货架子图空转。
- **P2-8 高价值装备保货** ⏳：用户规则——商店货架**有售**的可卖；货架**没有**的（稀有掉落装备）优先**存仓库**；仓库满（39 格）则**保留**不卖不丢。判定只针对真装备 stdMode（5/6/10/11/15/19~24/26），蝎子尾巴等 stdMode 42 材料照卖。

### 收尾
- **任务 #17**：离线回归四件套（test_afk_dash_afk 45 / test_afk_supply 43 / test_afk_offline 57 / test_afk_log 47）全绿 + REST E2E（test_afk_dashboard）+ 浏览器 E2E 带截图（test_afk_dash_adv_ui --shots，CLAUDE.md 规则6）→ 提交（分标签，不 push 除非用户说）→ **等用户说部署再部署**。

## 三、当前进度快照（2026-12-11 10:36 暂停点）

- 已完成任务：#9 取证、#10 P0-1、#13 P1-4。
- 进行中 #11 P0-2：`target_map` 字段+三入口接线（resume 已从会话表读）、`_relocate_off_hunting_ground`（含血量门槛、10s 冷却、标题状态）、`hunting_landing`/`monster_dense_pos` 落点助手已写，py_compile 通过。**未完成**：tick 帧首挂钩的最终核对、rest 重登路径、`_supply_begin` 锚点优先猎场的收尾验证。
- 已写未验证：#12 P1-3 的字段（chase_*/roam_*）、常量、`_RoamTarget` 伪目标、`_nearest_monster` 覆盖主体——**尚未跑回归**。
- 未开始：#14 P1-5 的围殴还手部分（落点部分已做）、#15 P2-7、#16 P2-8（字段 maint_dest/supply_store_* 已加，逻辑未写；`goods_shelf_idx`/`is_rare_equip`/`warehouse_npc_on_map`/`npc_can_store` 助手已建，探针数据已齐）。
- 工作区：`pyserver/afk.py`、`pyserver/world_extra.py` 有未提交改动；三个临时探针 `scripts/_tmp_probe_{gates,mapkeys,rare}.py` 用完即删，不入库。
- 关键取证事实：仓库保管员在 map 0/0140/0145/2/D002/11；`@storage` 脚本在 Market_Def/6Bwh-仓库保管员-0.txt；storage 由 5 分钟周期 persist 落库；复活 HP=max_hp//10。

## 四、执行纪律（用户既有约定）

- Python 一律 `D:/Python310/python.exe`；提交只显式 `git add` 文件、单笔单标签（[离线]/[修复]/[调整]/[文档]…）、commit 需用户明说；HANDOFF.md 零改动，进展续写 `HANDOFF-PYSERVER.md`（从 §296 起）。
- 改 afk.py 行为必须同步补离线回归断言；UI 有感知变化才需要 Playwright 截图。
