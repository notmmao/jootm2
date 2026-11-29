# 托管动态 DC 阈值（已实施，2026-11-29）

## 背景
玩家反馈「托管打红猪不打黑猪」。根因：均衡档 `max_target_dc=18` 是写死硬线，
红野猪 `DC=18` 恰好卡线能打，黑野猪 `DC=20` 越线被过滤；现有 `+10` 容忍只在
怪名命中「玩家当前等级段路线」时生效，故 18/20/25 级与 36+ 在石墓都享受不到。
`7632e9a` 的修复只覆盖了 26-35 段，条件是硬编码的、与角色实际强度无关。

## 设计原则
保留「嫌它打得疼所以不打」的保护语义，但把「疼不疼」从固定数字改为**随角色
真实承压能力变化**：血厚、防高、等级高的角色能容忍更高 DC 的怪，脆皮法师
低等级时仍受保护。危险度判据用运行时属性，不用等级段查表。

## 核心公式
```
dc_cap = clamp(
    base + (p.max_hp - hp_ref) * hp_factor
         + p.combat["acMax"] * ac_factor
         + (potion_bonus if 背包有回血药 else 0),
    lo, hi,
)
```
各档参数（初值，可调）：

| 档位 | base | hp_ref | hp_factor | ac_factor | potion_bonus | lo | hi |
|---|---|---|---|---|---|---|---|
| safe | 14 | 150 | 0.020 | 0.1 | 1 | 12 | 20 |
| balanced | 18 | 150 | 0.040 | 0.2 | 2 | 18 | 32 |
| efficient | 22 | 150 | 0.055 | 0.3 | 3 | 22 | 42 |

- `lo` 保证不低于现状：均衡档下限 18 = 今天所有角色都能打的线，杜绝回归。
- `hi` 防止越级送死：平衡档封顶 32，白野猪(30)可打、教主(45)等 BOSS 永不入选。
- `hp_factor` 分档递增：安全档几乎不成长（保守），效率档成长快（激进）。
- AC 项强化职业差异（战士穿重甲、法师布衣），与「血厚才扛得住」一致。
- 药水项：有回血药才敢越级；无药时不放宽，避免空蓝空药硬扛。

`dc_cap` 在 `adjust_cfg()` 里按当前 `p` 算出，注入 `cfg["dc_cap"]`，
`_choose_target` 与 `_nearest_monster` 统一用它替换 `max_target_dc + 路线+10`。
路线匹配不再单独给 DC 容忍（动态档已覆盖），但仍保留 `score *= 1.5` 加权。

## 实测数值（3.10 测试服 `scripts/test_autopilot_dc.py`，无药除注明）
| 角色 | cap | 黑猪(DC20) | 白猪(DC30) |
|---|---|---|---|
| Lv20 战士 HP224 | 21.8 | 可打 | 否 |
| Lv20 法师 HP77 | 18.4 | 否（保护），红猪 DC18 仍可打 | 否 |
| Lv20 法师 HP77 + 回血药 | 20.4 | 可打（有药才敢越级） | 否 |
| Lv30 道士 HP239 | 22.0 | 可打 | 否 |
| Lv30 战士 HP419 + 回血药 | 32.0（封顶） | 可打 | 可打 |
| Lv20 法师 · 安全档 | 14.2 | 否 | 否 |
| Lv20 法师 · 效率档 | 22.6 | 可打 | 否 |

原方案演算表按「无药」口径，代码里药水项会再 +2；两处已按实测统一。
低等级法师无药时仍被挡在黑猪之外（符合「脆皮别硬扛」），战士随成长解禁，
带药则提前一档。BOSS 由 `AVOID_NAMES` 名单排除，与 DC 线无关。

## 实际改动
- `pyserver/autopilot.py`：新增 `DC_TUNING` 三档参数表与 `dynamic_dc_cap()`；
  `AutoPilot.adjust_cfg` 每 tick 按当前角色算 `cfg["dc_cap"]`；
  `_choose_target`（含 600ms 目标缓存）与 `_nearest_monster` 统一用该 cap，
  删掉路线 `+10` 特例，路线命中仍保留 1.5 倍选怪加权。
- `pyserver/config.py`：新增 `autopilot.dcTuning`（JSON 对象，缺省空=用代码默认），
  可覆盖 `base / hp_ref / hp_factor / ac_factor / potion_bonus / lo / hi`，
  驼峰键也接受；坏配置忽略，不影响服务器启动。
- `OfflinePilot.adjust_cfg` / `BotPilot.adjust_cfg` 先调用 `AutoPilot.adjust_cfg`，
  再各自保留拾取视野减半 / Bot 视野 2 格（3.10 slots 子类禁用零参 `super()`）。

## 回归与验收（2026-11-29 实测）
1. 新增 `scripts/test_autopilot_dc.py`：20 PASS / 0 FAIL
   （三职业 × 等级、药水、三档、配置覆盖、离线视野、兜底索敌同口径、BOSS 排除）。
2. `scripts/test_autopilot.py` §15 改为动态 cap 口径：47 PASS / 0 FAIL。
3. 既有回归：`test_afk_maintain` 46、`test_afk_supply` 52、`test_afk_offline` 57、
   `test_afk_log` 47、`test_ops_log` 25，全部 0 FAIL（Python 3.10）。
4. 红野猪 DC18 不回归：法师无药 cap18.4 仍可打；安全档另按设计收紧。

## 开放项（未做）
- 系数暂用演算初值，可按线上托管日志再微调（配置热改需重启）。
- HUD 暂不显示「可容忍 DC」；玩家若问「为何跳过某怪」，先看档位/血量/药水。
