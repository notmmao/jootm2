# 准确（精确度）属性对齐原版核对报告

> 日期：2026-11-30 ｜ 性质：先只读核对出本报告，后按结论**修正显示**（见第六节状态更新）。
> 用户问题：① 战士 24 级准确才 2；② 装备加准确似乎没显示；③ 升级和技能加的准确是不是也没显示/计算。
> 蓝本：`D:\work\me\game\传奇\火炬源码+配套服务端\Source`（GB18030）；本项目 `pyserver` + `frontend`。
> **修复结果**（两轮）：一轮改显示口径（两处下发改 `hit_point()/speed_point()`、tooltip 补准确+N）；二轮修套装口径（吸血套三件套 +2 准确、战士套攻速修正、五项抗性/恢复补下发）。详见 `HANDOFF-PYSERVER.md` §220/§221。

---

## 一、结论速览

| # | 用户疑问 | 结论 |
|---|---|---|
| 1 | 24 级战士准确才 2 | **显示口径错了，不是数值没算。** 界面"精确度"取的是"纯装备加值"（用户恰好穿了 +2 装备），把原版必有的**基础 5 + 剑术技能加成**全丢了。实战命中其实算对了（该角色实战命中点是 16）。 |
| 2 | 装备加准确没显示 | **数值进了属性页，但悬浮说明没显示。** 用户看到的"2"正是装备加值（recompute 已累加）；但装备 tooltip 完全没有「准确+N」这一行（原版有）。 |
| 3 | 升级/技能的准确没显示或计算 | **升级不加准确是对的（原版如此）；技能加成算了但没显示。** 技能加成进了实战命中点 `hit_point()`，却没进界面 `stats.hit`。 |

**根因一句话**：原版只有一个"准确值"`AccuracyPoint`（基础+技能+装备），界面显示与战斗判定共用；本项目把它拆成了两套——**界面显示的是残缺的"装备加值"，战斗用的是完整的"基础+装备+技能"**。用户看到的"2"是残缺值的典型表现。

---

## 二、原版（火炬 Delphi）权威链路

### 2.1 `AccuracyPoint` 的组成 —— 一个值，三处来源

`M2Server/ObjBase.pas`：

```
:15      DEFHIT = 5;                              // 基础命中点
:964     AccuracyPoint := DEFHIT;                 // 初始化
:4236    AccuracyPoint := DEFHIT + BonusAbil.Hit; // 基础 + 可分配加点
:4257    AccuracyPoint := AccuracyPoint + Round(9/3 * pum.Level);  // 基本剑术(3) Lv×3
:4264    AccuracyPoint := AccuracyPoint + Round(3/3 * pum.Level);  // 攻杀剑术(7) Lv×1
:4296    AccuracyPoint := AccuracyPoint + Round(8/3 * pum.Level);  // 精神力战法(4) Lv×8/3
:4788    AccuracyPoint := AccuracyPoint + AddAbil.HIT;             // + 装备准确
```

其中装备准确来自 `ApplyItemParameters`（`ObjBase.pas:4893-4953`）：

```
:4905    aabil.HIT := aabil.HIT + Hibyte(std.AC);   // 武器(5/6) AC 高字节
:4922    aabil.HIT := aabil.HIT + Hibyte(std.AC);   // 项链(20)/手镯(24) AC 高字节
:4688    AddAbil.HIT := AddAbil.HIT + 2;             // 吸血套(虹魔)戒指+手镯+项链 +2
```

即：**准确 = 5（基础）+ 可分配加点 + 剑术技能 + 装备 AC 高字节（含吸血套三件套）**。

> **归因更正（2026-11-30 二轮核对）**：初版报告把 `:4688` 的 `+2` 误标为「记忆套」。实际查常量定义（`ObjBase.pas:61-76`）：
> - shape 122-125 = `RING_CHUN/NECKLACE_GI/ARMRING_HAP/HELMET_IL_ITEM` 才是**记忆套**，原版只把 `cghi[0..3]` 置位开「天地合一」传送（`:4596/4544/4630/4664/4677`），**不加准确**；
> - `+2` 来自 `sh_ring/sh_bracelet/sh_necklace`（`:4687`），对应 shape 136/137/138 `RING/BRACELET/NECKLACE_OF_SUCKHEALTH` 即**吸血套（虹魔套）**；
> - 本项目 `:880` 的 `c["hit"] += 1` 挂的是 shape 153/154/155 的**战士套（圣战）**，原版该处（`:4713-4717`）加的是 `HitSpeed +1`（攻击速度）也不是准确。两处都是初版归因错误。

### 2.2 界面显示与战斗判定共用同一个 `AccuracyPoint`

- **下发显示**：`ObjBase.pas:12362` / `:12780`
  `SendDefMessage(SM_SUBABILITY, ..., MakeWord(AccuracyPoint, SpeedPoint), ...)`
- **客户端接收**：`Client/ClMain.pas:4459` `MyHitPoint := Lobyte(msg.Param);`
- **界面绘制**：`Client/FState.pas:2577` `TextOut(..., '精确度', IntToStr(MyHitPoint))`
  （另一处 `:5956` 加点窗口：`MyHitPoint + (BonusAbil.Hit+...)/BonusTick.Hit`）
- **战斗判定**：`ObjBase.pas:5253` / `:5428` `if Random(target.SpeedPoint) < AccuracyPoint then ...`

> 原版"精确度"面板显示的数字，**就是**战斗拿来掷骰的那个 `AccuracyPoint`。二者不可能不一致。

### 2.3 原版装备悬浮说明会显示「准确+N」

`Client/FState.pas`：

```
:3629    line3 := line3 + '准确+' + IntToStr(Hibyte(MouseItem.S.AC)) + ' ';
:3737    line2 := line2 + '准确+' + IntToStr(Hibyte(MouseItem.S.AC)) + ' ';
```

武器/项链/手镯的 AC 高字节，在悬浮说明里明确写成「准确+N」。

### 2.4 升级本身不加准确

升级只增加可分配点数 `BonusPoint`（`FState.pas:5960`），玩家**手动分配**到"准确"才按 `BonusTick.Hit`（战 20）折算进 `AccuracyPoint`（`:5956`）。本项目没有加点系统，故 `BonusAbil` 恒 0 与原版"未分配点数"状态一致——**升级不自动加准确不是 bug**。

---

## 三、本项目当前实现（问题定位）

### 3.1 存在两套准确值 —— 这是分歧根源

**A. 界面显示值（残缺）** —— `pyserver/world.py`

```
:1095   "hit": c.get("hit", 0)          # map_snapshot 里的 hit
:2032   hit=c.get("hit", 0)             # send_stats 下发的 hit
```

`c["hit"]` 在 `recompute()`（`:758`）里**只由装备累加**（`:812` 武器 AC 高字节、`:821` 项链/手镯 AC 高字节；`:880` 旧误标为「记忆套 +1」，实为战士套装的 `HitSpeed+1` 被错写进命中，二轮已改回 `hitSpeed`），**不含基础 5，不含技能**。

**B. 实战命中值（完整）** —— `pyserver/world.py:1262`

```python
def hit_point(actor):
    hit = DEF_HIT + int(actor.combat.get("hit", 0))       # 5 + 装备
    for magic_id, num, den in SKILL_HIT_BONUS:            # + 剑术技能
        lv = actor.skills.get(magic_id, {}).get("level", 0)
        if lv > 0: hit += java_round(num * lv / den)
    return hit
```

`handlers_combat.py:192-193` 的命中判定走 `world.hit_point / speed_point`，即战斗用的是完整的 B 值。

**前端**：`frontend/scene/PlayScene.mjs:2404` `e.hit = msg.hit`，`:4847` 属性页把 `p.hit`（= A 值）画成"精确度"。

→ 原版 A==B；本项目 A（装备）≠ B（5+装备+技能）。**界面显示的就是那个缺了基础 5 和技能的 A**。

### 3.2 装备 tooltip 缺「准确+N」

`frontend/scene/PlayScene.mjs:5025-5046` 的装备悬浮说明只列：重量/持久/幸运/攻击/魔法/道术/防御/魔御/需要等级，**没有"准确"行**。原版 FState.pas:3629/3737 有。→ 装备加准确在悬浮说明里看不到。

### 3.3 数值本身是有累加的（排除"完全没算"）

- `StdItems.csv`：每件物品有 `AcMin/AcMax` 两列；`AcMax` 非零的装备共 115 件，其中武器/首饰如破魂 `AcMax=2`、银蛇 `1`、夏普儿手镯 `2`、灵魂项链 `2`、祈祷之刃 `3` 等。
- `recompute()` 按 StdMode 正确把 `AcMax` 累加到 `c["hit"]`（`:812`/`:821`）。
- 换装/卸装 `handlers_items.py:429-430, 454-455` 会 `recompute` + `send_stats`，所以**属性页数值会实时刷新**（用户看到的"2"就是这次累加的结果）。
- 技能升级 `handlers_combat.py:823-827` 会 `send_stats`，但只带 `skills`，`hit` 仍是 A 值 → 技能提升后"精确度"面板数字**不会变**。

---

## 四、定量验证（真实数据 + 真实代码）

用本项目 `D:/Python310` 实例化角色、跑 `recompute()` 与 `hit_point()`，对比"界面显示值"与"实战命中点"：

| 场景（24 级战士，基本剑术 Lv3、攻杀剑术 Lv2） | 界面显示 `stats.hit` | 实战 `hit_point()` | 差值 |
|---|---|---|---|
| 裸装 | **0** | **16** | 15 |
| 穿破魂（武器 AcMax=2） | **2** | **18** | 16 |
| 穿银蛇（武器 AcMax=1） | **1** | **17** | 16 |

实战 16 = 基础 5 + 基本剑术 9（Round(9/3×3)）+ 攻杀 2（Round(3/3×2)）+ 装备 0。
界面显示值 = 装备加值，与用户"24 级准确才 2"完全吻合（说明该角色穿了约 +2 准确的装备）。

> 也就是说：**用户看到的"2"就是那件 +2 装备；基础 5 和 11 点技能加成一样都没显示，但实战都生效了。**

---

## 五、线上核对说明

线上实例 `http://139.224.24.88:8080` 可达。用公开测试账号 `player/123456` 只读登录，选角列表只有 `GmHero`（战士 40 级）与 `DropProbe`（战士 1 级），**没有 24 级战士**，因此无法直接读取用户那个角色的存档。结论以本地真实数据 + 真实代码的等价定量验证为准（上表）。未对线上做任何写操作。

---

## 六、差异汇总与修复方向（第 1、2、3 点已修正，见末尾状态）

| 差异点 | 原版 | 本项目 | 影响 |
|---|---|---|---|
| 界面"精确度"口径 | `AccuracyPoint` = 基础5+技能+装备 | `c["hit"]` = 仅装备 | 面板少算基础 5 与全部剑术加成（用户问题 1、3） |
| 界面值与实战值 | 同一个值 | 界面 A、实战 B 两套 | 面板数字与真实命中能力脱节 |
| 装备 tooltip「准确+N」 | 有（`FState.pas:3629/3737`，AC 高字节） | 无 | 装备加准确看不见（用户问题 2） |
| 升级加准确 | 不自动加，靠可分配点 | 无加点系统，不加 | 对齐，非 bug |
| 吸血套(虹魔) +2 准确 | `AddAbil.HIT+2`（shape 136/137/138 三件齐，`:4687`） | 初版完全缺失；战士套shape 153/154/155 误加 `hit+1` | 二轮已修：补吸血套三件套 `hit+2`，战士套的 `hit+1` 改回原版 `HitSpeed+1` |
| 五项抗性/恢复显示 | `SM_SUBABILITY` 下发，面板 ×10% | recompute 算了但两处下发都没有 → 恒显 +0% | 二轮已修：`to_player_json`/`send_stats` 补下发五项，前端 stats handler 补接收 |

**建议的修复方向**（供后续决策，本次不实施）：

1. **统一口径**：把 `send_stats` / `map_snapshot` 下发的 `hit` 改为 `hit_point(p)`（含基础 5 + 技能 + 装备），让面板显示与实战一致；或按原版新增独立的 `AccuracyPoint` 缓存值，在 `recompute` 与技能升级后同步刷新。
2. **补装备 tooltip**：在 `_itemDesc` 的装备分支，按 AC 高字节追加「准确+N」（对齐 `FState.pas:3629`）。
3. **连带检查敏捷度**：`speed` 同样是纯装备值（`:1095`/`:2032`），而 `speed_point()` 含 `DEF_SPEED=15` 与道士 +3，存在完全相同的显示口径问题（用户未问，但同根因）。
4. **套装口径**：核对 `:4688` 的 `AddAbil.HIT+2` 归属——二轮确认是吸血套（虹魔，shape 136/137/138）而非记忆套；记忆套（shape 122-125）原版只开天地合一不加准确，本项目 `time_recall` 已实现，无需改。

### 本次已实施（2026-11-30）

- ✅ **方向 1（统一口径）**：`send_stats` / `to_player_json` 下发的 `hit`/`speed` 改为 `hit_point()` / `speed_point()`，与战斗判定同源。定量验证：24 级战士穿破魂，修正前界面 2 / 实战 18 → 修正后下发 18（一致）；1 级裸装战士 0/0 → 5/15。
- ✅ **方向 2（装备 tooltip）**：`_itemDesc` 按原版 `FState.pas:3628/3736` 重写——武器(5/6) AC 高字节显示「准确+N」、MAC 高字节显示攻击速度；项链/手镯(20/24) 显示「准确+N」「敏捷度+N」；其余类型仍显示防御/魔御。E2E 验证武器显示「准确+2」且不再误显示防御。
- ✅ **方向 3（敏捷度同根因）**：随方向 1 一并修正（下发 `speed_point()`）。
- ✅ **方向 4（二轮，2026-11-30）**：查常量定义更正归因——`:4688 HIT+2` 属吸血套(shape 136/137/138)，非记忆套。修正三处：
  1. `recompute` 补吸血套戒指+手镯+项链三件套齐 → `c["hit"] += 2`（原版 `ObjBase.pas:4687-4688`）；
  2. `:880` 战士套(shape 153/154/155)旧 `c["hit"] += 1` 改回原版 `c["hitSpeed"] += 1`（`:4713-4717` 是攻击速度，不是命中）；
  3. 连带发现五项抗性/恢复 `antiMagic/antiPoison/poisonRecover/healthRecover/spellRecover` 服务端算了却从不下发 → 面板恒显 +0%（原版 `SM_SUBABILITY:12362` 要下发、`FState.pas:2582-2595` ×10% 显示），`to_player_json`/`send_stats` 补下发、前端 stats handler 补接收。
  - 记忆套(shape 122-125)本身不改：原版只置 `cghi[0..3]` 开天地合一，本项目 `time_recall` 已实现。
- 验证：`test_tick_systems` 189/1（FAIL 为 MonItems 尾随空格，HEAD 基线既有、与命中无关；新增吸血套+2、战士套攻速两条通过）、`node --check` 通过、定量 8/8、本地起服 E2E 5/5（`magic defense +10%` 正确显示）、`git diff --check` 干净。

---

## 附：证据文件与行号索引

- 原版：`M2Server/ObjBase.pas` 15, 964, 4236/4257/4264/4296, 4688, 4788, 4893-4953, 5253/5428, 12362/12780；`Client/ClMain.pas` 4459；`Client/FState.pas` 2577/3629/3737/5956。
- 本项目：`pyserver/world.py` 159-177, 758-880, 1095, 1262-1292, 2011-2042；`pyserver/handlers_combat.py` 192, 810-836；`pyserver/handlers_items.py` 429-430/454-455；`frontend/scene/PlayScene.mjs` 2404, 4837-4854, 5025-5046；`gamedata/mud2/DB/StdItems.csv`（AcMax 列）。
- 复现命令（Python 3.10）：实例化 24 级战士 → `p.recompute(w)` → 对比 `p.combat["hit"]` 与 `world.hit_point(p)`。
