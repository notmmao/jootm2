# 战士 AFK / 托管优化（#16）方案

> 状态：已实现（2026-12-13，jootm2-fix 落地，单测 47/0，见 HANDOFF §311）。
> 范围：`pyserver/autopilot.py`（在线托管与离线 AFK 共用 `AutoPilot._tick_combat`，OfflinePilot 继承复用，一处改动两侧生效）。

## 一、需求（用户 2026-12-13）

1. 身边只有 1 只怪时不要开启半月弯刀（省蓝）。
2. 不要一股脑往怪堆里钻；可以靠近怪物后等它们来攻击——仅在怪堆超过 3 只以上触发。

## 二、口径细则（PM 拟定默认，验收可调）

### 1. 半月按需开关

- 现状：`_warrior_switches`（autopilot.py:1379）学了技能 25 就**常驻开启**，每刀挥击扣蓝（`_wide_hit_mp_gate`）。1 对 1 时半月扫不到第二只，蓝纯浪费。
- 新逻辑：每次 tick 统计玩家 **≤2 格内敌对活怪数**（口径同 `_close_combat`：`alive`、`master_id < 0`，用 `CLOSE_FIGHT_DIST=2`）：
  - ≥2 只且未开启 → 开（走既有 `srv._cast_magic` magicId 25）；
  - ≤1 只且开启中 → 关（同指令再发即 toggle 关闭）；
  - 未学技能 25 / 非战士（job≠0）：不动作。
- **切换冷却 2 秒**（`WIDE_TOGGLE_INTERVAL_MS=2000`）：边界 1↔2 只抖动时不反复开关浪费动作节拍；与 POTION_INTERVAL 同族节流。
- 动作仍走既有 handler，不绕过门禁；关闭动作占用本 tick（`self.acted = True`），避免同 tick 再出手。

### 2. 怪堆边缘等待（仅近战职业，job==0 战士）

- 触发条件：当前目标 **3 格内活怪 ≥4 只**（"超过 3 只"；敌对口径：`alive`、`master_id < 0`）。
- 行为：近战分支不再 `_step_to` 直走到贴身，改为走到**距目标 CROWD_WAIT_DIST=4 格**的可站立邻格后停下（等怪主动锁我上门，怪 AI 索敌自然逼近），出手仍按原 dist≤1 逻辑（怪贴上来才打）。
- **防死等**：进入等待后 `CROWD_WAIT_TIMEOUT_MS=10000`，超时无任何怪逼近到 ≤2 格（目标可能是被动怪不主动攻击）→ 放弃等待，回退为原有直钻逻辑打这一只。
- 等待期间状态：`set_status("怪堆观望 · 等待怪靠近", now)`，可见可诊断。
- 距离/状态记账放 pilot 实例字段（`crowd_wait_target_id` / `crowd_wait_until`），目标切换即失效。
- 道士/法师不受影响（远程本就不贴脸；道士近战兜底保持原逻辑）。

## 三、实现要点

- 常量区（`CLOSE_FIGHT_DIST` 附近）新增：`WIDE_NEIGHBOR_DIST`（复用 2）、`WIDE_TOGGLE_INTERVAL_MS`、`CROWD_SCAN_DIST=3`、`CROWD_TRIGGER_COUNT=4`、`CROWD_WAIT_DIST=4`、`CROWD_WAIT_TIMEOUT_MS`。
- `_warrior_switches` 重写为按需开关（保留原 docstring 出处注释）；新增辅助 `count_close_monsters(w, p, dist)` 返回敌对活怪数。
- `_fight` 近战分支（`else: self._step_to(...)` 之前）插入怪堆判定：
  - 计数 ≥4 → 走边缘等待（含已等待时续状态、超时回退）；否则原逻辑。
  - 等待落点选择：目标周围 8 邻格取距玩家最近、可行走、未被占的格（复用 `_walkable`/既有落格工具），走到 `dist(target)<=CROWD_WAIT_DIST 且 >1` 即停。
- 离线 AFK：已核对（afk.py:1441）`OfflinePilot._fight` 仅拦漫游段、其余原样 `AutoPilot._fight`；`_warrior_switches` 未覆写。**改 autopilot.py 一处，在线托管与离线挂机两侧同时生效**，afk.py 无需改动。

## 四、验收

1. 单测（扩展 `scripts/test_autopilot.py` 或新建 `scripts/test_warrior_afk_opt.py`）：
   - 身边 1 怪：半月保持关闭；2 怪：开；1 怪且开启中：关；2 秒冷却内不重复 toggle。
   - 目标周围 3 怪：直钻贴身（旧行为）；4 怪：停在 4 格边缘不钻；10 秒无怪逼近：回退直钻；目标切换：等待态失效。
2. 回归：`test_autopilot*.py` 全绿、`test_pyserver.py` 全绿；`py_compile`、`git diff --check` 通过。
3. 文档：HANDOFF 追加 §311；REQ-BACKLOG 登记 #16。
