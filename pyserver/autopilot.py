"""在线托管 AutoPilot（一期）。

设计约束见 ``docs/AUTOPILOT-PLAN.md``：

* **绑真人会话**：实例只存在于 ``GameService`` 的内存字典里，绝不写
  ``characters`` 表；``on_disconnect`` 是唯一清理点，重登必须显式再点一次。
* **不加速**：走路 540ms / 跑 360ms、攻速 ``1400 - min(370, level*14)`` ms，
  与手动客户端完全一致；所有动作都走既有 handler（``_move`` / ``_attack`` /
  ``_pickup`` / ``_use_item`` / ``_cast_magic``），不绕过任何距离、时间锁与
  伤害校验。长距离移动按前端 ``RUN_INTERVAL`` 发 ``run: True`` 跑过去。
* **主动拾取**：掉落物不再只在路过时顺手捡，按价值/距离选目标主动走过去。
* **寻路**：8 方向 A*，与 ``world.try_move`` 用同一套阻挡判定；找不到路就
  把目标列入短时黑名单换目标，绝不退化成「朝墙直线撞」。
* **手动优先**：手动游戏消息在 ``GameService.on_message`` 处立即暂停托管。
* **单 loop 友好**：纯内存同步逻辑，无线程、无 IO、无阻塞；每 tick 最多
  一次扫描 + 一个动作。

本模块不注册 WS 消息类型（由 service.py 统一注册），也不落库。
"""
from __future__ import annotations

import heapq
import time
from dataclasses import dataclass, field
from typing import Any

from .world import (BAG_SIZE, Monster, Player, direction_delta,
                    direction_toward, now_ms)
from .handlers_combat import spell_cost, skill_level, direction_from
from .util import (U_ARMRINGL, U_ARMRINGR, U_BUJUK, U_DRESS, U_HELMET,
                   U_NECKLACE, U_RINGL, U_RINGR, U_WEAPON, slot_accepts)


def npc_really_repairs(npc) -> bool:
    """这个商人**确实**能修装备（脚本真声明了修理能力）。

    为什么不能直接用 ``srv._repair_allowed``：那个函数给玩家点链接用，
    对没有能力头的 1.80 老脚本做了「是商人就允许」的宽松兜底
    （handlers_npc.py:290-297）。机器人用它挑目标时，比奇省的
    「彩票员」「仓库保管员」都会被判成能修（彩票员只卖彩票、仓库只存取），
    走过去照样修不成——实测（2026-11-24）代理就是这样选了彩票员，
    结果流程空转、装备脱不下来。
    这里只认硬证据：脚本头 ``(@repair)`` / ``(@s_repair)``，
    或者脚本里存在 ``[@repair]`` / ``[@s_repair]`` 段（1.80 老写法）。

    离线补给（OfflinePilot._supply_repair_npc）与在线一键维护
    （MaintenanceFlow）共用此判定。
    """
    script = getattr(npc, "script", None)
    if script is None:
        return False
    abilities = getattr(script, "abilities", None) or set()
    if abilities:
        return "repair" in abilities or "s_repair" in abilities
    for sec in ("repair", "s_repair"):
        if script.section(sec) is not None:
            return True
    return False

# ---- 节拍（与前端 PlayScene.mjs 一致）------------------------------------
WALK_INTERVAL_MS = 540           # PlayScene.mjs:26 WALK_INTERVAL
RUN_INTERVAL_MS = 360            # PlayScene.mjs:27 RUN_INTERVAL（右键跑）
RUN_MIN_DIST = 3                 # 距离 >=3 格用跑，贴身逼近仍用走
PICKUP_INTERVAL_MS = 300
POTION_INTERVAL_MS = 1000
# 解捆节流：一次拆 6 瓶，失败时别每 100ms tick 刷一条 useItem
UNBIND_INTERVAL_MS = 3000
STATE_PUSH_MS = 1500
STUCK_MS = 180_000              # 零经验熔断：大图从城里走到野外可能要 1~2 分钟，
                                # 设太短会把「正在赶路」误判成卡死
PATH_MAX_NODES = 15000          # 兼容旧常量（一次性寻路的节点上限）
PATH_TIME_BUDGET_MS = 30        # 兼容旧常量（一次性寻路的时间预算）
PATH_HEURISTIC_WEIGHT = 2       # 加权 A*：路径略绕（~6%）但节点数少一个量级。
                                # 实测 1000×800 图上 600 步跨图路线：w=1 需 890ms /
                                # 11 万节点，w=2 只需 20ms / 1.6k 节点。游戏寻路
                                # 不需要最优解，「能稳定走到」比「少走两步」重要。
PATH_PLAN_BUDGET_MS = 20        # 跨 tick 续算：每次 tick 最多算 20ms
PATH_PLAN_MAX_NODES = 5000      # 每次 tick 最多展开 5000 个节点
PATH_PLAN_TOTAL_NODES = 300000  # 单次规划总节点上限（超大图兜底，超了先走近点
                                # 再重算，不至于把服务端算崩）
_DELTAS = tuple(direction_delta(d) for d in range(8))
_INF = 1 << 30
LOOT_LOCK_MS = 8000             # 拾取目标锁定时长，避免多件掉落间来回抖动
# 近处掉落豁免（用户 2026-12-01：怪在 10 格外、金币在 2 格也不捡）：杀怪优先
# 闸门生效时，≤3 格的掉落（不含脚下格，脚下归 _pickup 顺手捡）仍先捡再去打。
# 3 格 ≈ 跑两步走一步，全程 <2.5s，代价可控；再远就维持 #11 的「先清怪」。
LOOT_NEAR_DIST = 3
# 敌对怪逼近到近战位（≤2，与 KITE_TRIGGER_DIST 同口径）时豁免失效——
# 战斗中转身捡东西会断出手、还会被打背身震荡，此刻一律打怪优先。
CLOSE_FIGHT_DIST = 2

# ---- 战士 AFK/托管优化（用户 2026-12-13 #16，docs/WARRIOR-AFK-OPT-PLAN-20261213.md）
# ① 半月弯刀按需开关：身边只有 1 只怪时半月扫不到第二只，每刀仍按原版
#    ``_wide_hit_mp_gate`` 扣蓝 = 纯浪费（用户「身边 1 怪别开半月」）。
#    ≤CLOSE_FIGHT_DIST(2) 格敌对活怪 ≥2 只才开，≤1 只就关（toggle 再发一次即关）。
#    切换冷却 2s：边界 1↔2 只抖动时不反复开关浪费动作节拍（与 POTION_INTERVAL 同族）。
WIDE_NEIGHBOR_DIST = CLOSE_FIGHT_DIST   # 半月统计半径（复用近战位口径）
WIDE_TOGGLE_INTERVAL_MS = 2_000
# ② 怪堆边缘等待：近战不再一股脑往怪堆里钻（用户「靠近后等它们来攻击」），
#    仅当目标 CROWD_SCAN_DIST(3) 格内敌对活怪 ≥CROWD_TRIGGER_COUNT(4) 只时触发
#    （「超过 3 只」）。走位到距目标 CROWD_WAIT_DIST(4) 格的最近可站立邻格停下等怪
#    上门，出手仍按原 dist≤1 逻辑；等待超过 CROWD_WAIT_TIMEOUT_MS 还没有怪逼近到
#    ≤CLOSE_FIGHT_DIST 格（目标可能是被动怪不主动攻击）→ 回退原直钻逻辑，防死等。
CROWD_SCAN_DIST = 3
CROWD_TRIGGER_COUNT = 4
CROWD_WAIT_DIST = 4
CROWD_WAIT_TIMEOUT_MS = 10_000
BUTCH_LOCK_MS = 15_000          # 挖肉尸体锁定（一只动物要挖 3~10 次 × 600ms）
BUTCH_INTERVAL_MS = 700         # 挖肉动作节奏（服务端校验 600ms，留余量防无效连点）
UNREACHABLE_MS = 10_000         # 不可达目标黑名单时长（怪会移动，不能永久拉黑）
BLOCKED_LIMIT = 4               # 连续被挡几步就换目标，别原地磨墙
# ---- 拾取绕障振荡（用户 2026-12-13 #18「拾取目标和玩家中间有障碍
# （弓箭守卫/召唤物），玩家就会陷入循环（来回跑）」）----------------------
# 根因（实测 data/tmp/_lootloop_probe12.py / _lootloop_probe16.py）：
# `_step_to_impl` 的拉黑只有三个入口——blocked_steps ≥ BLOCKED_LIMIT、
# A* failed、规划扫描超限。障碍**会换位**（守卫巡逻 / 召唤物跟随踱步的
# 主人）时，A* 每拍都还有解（绕开它就是通路），绕行**每一步都有位移**
# → blocked_steps 每拍被 :610/:675 清零 → loot 永不拉黑；障碍一换位，
# 绕行侧就翻转，玩家在 2~3 格之间来回跑，永远踩不上物品格。
OSC_WINDOW = 14                 # 位移环形缓冲（拍）：14 × 540ms ≈ 7.5s
OSC_MIN_MOVES = 6               # 缓冲内同一目标至少 6 次位移才判周期
OSC_MAX_CELLS = 3               # 「来回跑」的格子数上限（超过视为在逼近）
OSC_MIN_FLIPS = 3               # 方向折返 ≥3 次（即来回 ≥3 趟）才算振荡
OSC_BAN_MS = 30_000             # 首次命中：拉黑 30s（长于 UNREACHABLE_MS）
OSC_BAN_REPEAT_MS = 90_000      # 同一件反复振荡：让位窗口升到 90s
OSC_STREAK_FRESH_MS = 300_000   # 超过 5 分钟没再振荡，升级计数归零
# 自动解困（用户 2026-11-29）：物理卡死走 GM 同款落点传送；长时间零进展
# 先尝试用卷轴脱身，仍无进展才保留原 3 分钟熔断。检测节流避免每 100ms 读图。
RESCUE_CHECK_MS = 2_000
RESCUE_COOLDOWN_MS = 60_000
ESCAPE_STALL_MS = 90_000        # STUCK_MS 的一半：给卷轴脱身留一次机会
ESCAPE_MAX_TRIES = 2
ESCAPE_INTERVAL_MS = 30_000     # 两次卷轴之间至少隔半分钟，别连烧
BUTCH_BAG_RESERVE = 8           # 挖肉至少留 8 格空位；填太满就停挖，别把托管逼回城
CLEAN_INTERVAL_MS = 2_000       # 背包整理（丢最差品质的肉）检查间隔
MEAT_KEEP = 6                   # 背包常留多少份肉卖钱，超出部分按需丢最差的
EQUIP_CHECK_INTERVAL_MS = 1_000 # 武器/护身符自动补戴检查间隔

# 原版客户端施法输入节拍（MirClient/ClMain.pas:2040/2421-2428）：
# 500ms(ClientConf.wSpellTime，MShare.pas:415 默认 500) + 200ms(施法硬直)
# + 技能自身 Delay。托管直接调服务端 _cast_magic，绕过了客户端这层节流，
# 会比真人快一截。注意项目 MagicTemplate.delay 已把 DB 的 Delay ×10 转成
# 毫秒（templates.py:162，火球 60→600ms），而原版公式用的是 DB 原值，
# 所以还原成 t.delay / 10；实际间隔取「服务端技能 CD」与「客户端节拍」
# 的较大值。2026-11-18 用户反馈施法仍偏快，基础节拍 700→1100：
# 火球 max(600,1100+6)=1106≈1.2s；雷电 max(1000,1100+10)=1110≈1.2s。
SPELL_INPUT_BASE_MS = 1100

# 攻击/施法后的动作锁：原版 SendActMsg/SendSpellMsg 发出即置
# ActionLock=TRUE（ClMain.pas:3581/3592），CanNextAction 要求 IsIdle
# （:3975），动作未落地前不能移动。托管把「出刀/施法时刻」记进
# last_attack_at / last_cast_at，_step_to 在动作未完成时拒绝移动。
# 施法看 last_cast_at，近战看 last_attack_at，取各自原版节拍（毫秒）。

# 法师单体输出技能优先级：雷电术(11) > 大火球(5) > 火球术(1)。
# 三招都是 ``_resolve_magic`` 里对单目标生效的 RM_DELAYMAGIC（Magic.pas:279/407），
# 均不吃护身符；按「已学 + 有蓝 + 不在冷却」从高到低挑第一招。
MAGE_ATTACK_SKILLS = (11, 5, 1)
# 道士耗蓝吃饭技能：治愈术(2)、灵魂火符(13)——补蓝判据只看这两招
# （毒系(4/15 等)施放同耗蓝，纳入会让「最低耗蓝」更宽松，无害）。
TAOIST_MP_SKILLS = (2, 13)
# 道士自动辅助技能（用户 2026-11-29）：召唤骷髅(17)、幽灵盾(14, 魔防)、
# 神圣战甲术(15, 物防)。都是自身/宝宝增益，不参与选怪，只在挂机空档释放。
TAOIST_SUMMON_SKILL = 17
TAOIST_BUFF_SKILLS = (14, 15)          # 先魔防后物防，一个 tick 最多放一个
SUPPORT_CHECK_MS = 1_000               # 辅助检查节流（不占 100ms tick）
SUMMON_RETRY_MS = 10_000               # 宝宝死后的重召间隔，防空蓝/空符连烧
BUFF_REFRESH_MS = 15_000               # buff 剩余不足这个时长才续

# 法师放风筝：被「强怪」贴身时不站着硬扛，先拉开到约 4 格再施法。
# 这是托管策略（原版无托管，玩家手动走位），不是原版对齐项，数值为可调经验值。
KITE_TRIGGER_DIST = 2          # 怪贴到 2 格内才考虑走位（切比雪夫）
KITE_SAFE_DIST = 4             # 拉开到 4 格就停手重新施法（仍在 8 格射程内）
KITE_STEP_MS = RUN_INTERVAL_MS   # 回退按跑步节拍发 run:True（用户 2026-11-30 #11：
                                 # 走路撤太慢，贴着怪永远拉不到安全距离）；
                                 # 代价是跑动多扣回血进度（RUN_REGEN_PENALTY_MS）
# 回蓝期被盯上时的「偷跑」：法师没蓝可放时绝不站桩挨打，也不朝怪走近，
# 拉开到施法半径（8 格）外再停；与放风筝共用动作锁/走位节拍但不共用目标锁。
FLEE_TRIGGER_DIST = 8          # 被 8 格内的怪锁定（或刚掉血）就撤
FLEE_SAFE_DIST = 10            # 拉到 10 格（怪的仇恨半径外）才停
FLEE_LOCK_MS = 5_000           # 同一次偷跑的最长持续，防来回横跳
FLEE_HURT_MEMORY_MS = 2_000    # 掉血后即使怪暂时丢了目标，也认这段时间内受击
# 强怪判定（满足任一）：攻击上限够疼 或 血量够厚，避免对鸡/稻草人无脑后退
KITE_STRONG_MAXDC = 12
KITE_STRONG_HP = 200
# 补刀优先（2026-11-29 用户反馈：战士放着 5 血的怪不打，去打后面的满血怪）。
# 选怪评分按「已掉血比例」加权；同时一旦目标已受伤就短时锁定，直到它死、
# 走远、被拉黑或（Bot）被真人抢走。两者都是为了别在多怪陆续进场时反复换手。
FINISH_WOUNDED_BONUS = 4.0        # score *= 1 + bonus*(1 - hp/max_hp)
FINISH_FOCUS_MS = 6_000           # 受伤目标锁定时长，每次续选刷新

# ---- 唯一策略档（2026-12-05 用户拍板：三档收敛为一档）--------------------
# 保留 balanced 的参数（原默认档）：允许高 3 级怪、血线 55% 喝药、会挖肉。
# 旧的 safe/efficient 只作为别名归一，不再出现在前端档位选择与状态回包中，
# 老存档/旧消息里的档位名仍可加载，不会被 KeyError 打断。
PRESETS: dict[str, dict] = {
    "balanced": {
        "name": "均衡", "level_delta": 3, "sight": 12, "loot_sight": 8,
        "potion_hp": 0.55, "retreat_hp": 0.28,
        "max_target_dc": 18,
        "pickup_min_price": 0, "thrust": True, "butch": True,
        "desc": "唯一档：允许高 3 级的怪，血线 55% 喝药、法师蓝不够放技能才喝，顺手挖肉赚钱",
    },
    # AI Bot 专用内部档：不出现在前端选择/状态回包，避免本次单档收敛
    # 悄悄改变机器人玩家的行为（Bot 使用 safe 参数已稳定运行多周）。
    "safe": {
        "name": "安全", "level_delta": 0, "sight": 9, "loot_sight": 6,
        "potion_hp": 0.70, "retreat_hp": 0.42,
        "max_target_dc": 12,
        "pickup_min_price": 0, "thrust": False, "butch": True,
        "hidden": True,
        "desc": "内部档：AI Bot 专用，玩家不可选",
    },
}
DEFAULT_PRESET = "balanced"
PRESET_ALIASES = {"安全": "balanced", "均衡": "balanced", "效率": "balanced",
                  "safe": "balanced", "balanced": "balanced", "efficient": "balanced"}

# ---- 动态 DC 容忍线（2026-11-29）----------------------------------------
# 旧版 max_target_dc 是写死硬线：红野猪 DC18 刚好能打，黑野猪 DC20 在任何等级
# 都被挡在门外；路线命中时的 +10 只对部分等级段生效，口径互相打架。改为按角色
# 真实承压能力（血量 / 防御 / 是否有回血药）算出 dc_cap，参数按档可调。
# config/server.properties 的 autopilot.dcTuning 可用 JSON 覆盖任一档任一系数：
#   autopilot.dcTuning={"balanced":{"base":18,"hpFactor":0.04,"hi":32}}
DC_TUNING: dict[str, dict] = {
    "balanced": {"base": 18, "hp_ref": 150, "hp_factor": 0.040,
                 "ac_factor": 0.2, "potion_bonus": 2, "lo": 18, "hi": 32},
    "safe": {"base": 14, "hp_ref": 150, "hp_factor": 0.020,
             "ac_factor": 0.1, "potion_bonus": 1, "lo": 12, "hi": 20},
}


def _has_heal_potion(w, p) -> bool:
    """背包里有回血药（StdMode 0 且 AC>0）——与 afk.count_potions 同口径。

    这里不直接 import afk（afk 反过来 import autopilot，会形成循环导入）。
    只看背包，不看仓库：托管当前能喝到的才算数。
    """
    templates = getattr(w, "item_templates", None)
    if templates is None:
        return False
    for it in getattr(p, "bag", ()) or ():
        t = templates.get(int(it.get("index", 0)))
        if t is not None and t.stdMode == 0 and t.acMin > 0:
            return True
    return False


def dynamic_dc_cap(p, preset: str, srv=None, w=None) -> float:
    """当前角色能容忍的怪物攻击下限（怪模板 dc 字段，不是玩家 DC）。"""
    params = dict(DC_TUNING.get(preset) or DC_TUNING[DEFAULT_PRESET])
    cfg = getattr(getattr(srv, "config", None), "autopilot_dc_tuning", None)
    if isinstance(cfg, dict) and isinstance(cfg.get(preset), dict):
        alias = {"hpref": "hp_ref", "hpfactor": "hp_factor",
                 "acfactor": "ac_factor", "potionbonus": "potion_bonus"}
        for k, v in cfg[preset].items():
            key = alias.get(str(k).lower(), k)
            if key in params:
                params[key] = v
    try:
        base = float(params["base"])
        hp_ref = float(params["hp_ref"])
        hp_factor = float(params["hp_factor"])
        ac_factor = float(params["ac_factor"])
        potion_bonus = float(params["potion_bonus"])
        lo, hi = float(params["lo"]), float(params["hi"])
        max_hp = int(getattr(p, "max_hp", 0) or 0)
        combat = getattr(p, "combat", None) or {}
        ac = int(combat.get("acMax", 0) or 0)
        bonus = potion_bonus if _has_heal_potion(w, p) else 0.0
        cap = base + max(0, max_hp - hp_ref) * hp_factor + ac * ac_factor + bonus
        return max(lo, min(hi, cap))
    except (TypeError, ValueError, KeyError, AttributeError):
        return float(DC_TUNING.get(preset, DC_TUNING[DEFAULT_PRESET])["base"])


def _dc_over(cfg: dict, dc: float) -> bool:
    """怪模板攻击下限 dc 是否超过容忍线。

    勾选「无视保护」（内部字段沿用 ``ignore_monster_dc``，2026-12-07 用户
    拍板改名与扩义）后恒 False：怪模板 dc 不再过滤，Boss/血牛也照打。
    选怪/威胁判定/补刀锁/追击共用这一处口径。「守卫/练功师永久豁免」
    （``_name_avoided``）与「血牛+高等级」（``_too_beefy``）另有两处判定，
    同样随这个开关放开；拉黑、不可达与 Bot 不抢真人目标仍照常生效。
    """
    if bool(cfg.get("ignore_monster_dc")):
        return False
    try:
        cap = float(cfg.get("dc_cap", cfg.get("max_target_dc", 0)))
    except (TypeError, ValueError):
        return False
    return float(dc or 0) > cap


def _ignore_protection(cfg: dict) -> bool:
    """「无视保护」开关是否勾选（字段名 ``ignore_monster_dc`` 保持不变）。"""
    return bool(cfg.get("ignore_monster_dc"))


def _name_avoided(cfg: dict, name: str) -> bool:
    """怪名是否命中当前避让名单（四处选怪/威胁判定共用同一口径）。

    * 未勾选「无视保护」：守卫 + BOSS 全部跳过（2026-11 起原语义）；
    * 勾选后：只跳过 ``GUARD_AVOID``（守卫/练功师永久豁免），BOSS 放行。
    """
    keys = GUARD_AVOID if _ignore_protection(cfg) else AVOID_NAMES
    return any(k in name for k in keys)


def _too_beefy(cfg: dict, t, p) -> bool:
    """「血牛 + 高等级」打不动项：HP > max(120, 5×自身 HP) 且等级差 > 10。

    勾选「无视保护」后该条失效（用户 2026-12-07 拍板：什么怪都打）。
    """
    if _ignore_protection(cfg):
        return False
    return t.hp > max(120, p.max_hp * 5) and max(1, t.level) > p.level + 10


# 按等级段的练级路线：只用于选怪加权与 HUD 建议，不做跨图自动导航
# （一期保持简单：托管只打当前地图，买卖/换图仍由玩家自己做）。
ROUTES: tuple[dict, ...] = (
    {"until": 7, "map": "0", "monsters": ("鸡", "鹿", "羊", "狼", "稻草人",
                                        "多钩猫", "钉耙猫"), "note": "比奇城外 · 鸡鹿稻草人"},
    {"until": 12, "map": "0", "monsters": ("稻草人", "多钩猫", "钉耙猫",
                                         "森林雪人", "半兽人"), "note": "比奇野外 · 猫与雪人"},
    {"until": 18, "map": "3", "monsters": ("僵尸", "洞蛆", "蜈蚣", "爬地僵尸"),
     "note": "矿区 · 僵尸洞蛆"},
    {"until": 26, "map": "3", "monsters": ("僵尸", "黑色恶蛆", "钳虫", "蝎蛇"),
     "note": "矿区深处 · 恶蛆钳虫"},
    {"until": 35, "map": "4", "monsters": ("红野猪", "黑野猪", "蝎蛇", "角蝇"),
     "note": "石墓 · 野猪蝎蛇"},
    {"until": 101, "map": "*", "monsters": (), "note": "按当前地图就近选怪"},
)

# 安全区守卫 / 练功师：**永久豁免**，不随「无视保护」开关放开。
# （勾选后连守卫都打 = 托管的角色会被卫士围杀、或在练功师身上空转）
GUARD_AVOID = ("弓箭护卫", "虎卫", "鹰卫", "刀卫", "练功师", "卫士", "恶魔弓箭手")
# 明显的高级 BOSS：默认跳过（托管把自己送掉），勾选「无视保护」后才打。
BOSS_NAMES = ("教主", "沃玛教主", "祖玛教主", "赤月恶魔", "触龙神")
# 未开「无视保护」时的完整避让名单（守卫 + BOSS），保持旧语义不变。
AVOID_NAMES = GUARD_AVOID + BOSS_NAMES

MANUAL_TYPES = frozenset({
    "move", "attack", "dirAttack", "castMagic", "pickup", "useItem", "butch",
    "drop", "takeOnItem", "takeOffItem", "moveItem",
    "npcTalk", "npcSelect", "buyItem", "sellItem", "querySellPrice",
    "storageOpen", "storageStore", "storageTake",
    "tradeRequest", "tradeAccept", "tradeCancel", "tradeAddItem",
    "tradeAddGold", "tradeConfirm",
    # quickSlot 不在名单内（§171）：前端收到 bagUpdate 后会自动把新捡的
    # 药水填进快捷空位（原版 AddItemBag 行为，非玩家手势），托管每捡一瓶
    # 金创药就被这条消息「手动接管」暂停——玩家反馈「捡东西时莫名其妙
    # 暂停」的根因。真正的快捷栏拖动在前端也不走接管路径，口径一致。
})


def normalize_preset(value: Any, allow_internal: bool = False) -> str:
    """玩家输入一律归一到唯一公开档；Bot 内部调用可显式保留隐藏档。"""
    raw = str(value).strip() if value is not None else None
    if allow_internal and raw in PRESETS:
        return raw
    return PRESET_ALIASES.get(raw) or DEFAULT_PRESET


def route_for(level: int) -> dict:
    for r in ROUTES:
        if level <= r["until"]:
            return r
    return ROUTES[-1]


def attack_interval_ms(level: int) -> int:
    """对齐前端 ``_canNextHit()``：1400 - min(370, level*14)。"""
    return max(0, 1400 - min(370, max(1, level) * 14))


def _walkable(game_map, x: int, y: int) -> bool:
    """必须与 ``world.try_move`` 完全一致：inside + can_walk + 无活物占位。

    旧实现给「can_walk=False 但 is_door=True」开了例外，可 try_move 开门后
    仍会因 can_walk=False 拒绝移动 —— 寻路以为有路、实际走不动，正是
    「隔着墙卡住」的一个来源。
    """
    return (game_map is not None and game_map.inside(x, y)
            and game_map.can_walk(x, y) and not game_map.occupied(x, y))


class PathPlanner:
    """可跨 tick 续算的加权 A*（8 方向）。

    为什么需要它：离线挂机要从大图深处走到跨图门点（1000×800 图上 400~700 步），
    一次性 A* 要么吃满 tick（w=1 时 890ms / 11 万节点），要么被预算截断后
    返回一小段路径、下一拍重新规划——在两堵墙之间就会来回横跳，补给永远走不到
    （实测 2 小时里 95% 时间都在路上打转）。

    现在把搜索状态挂在 pilot 上**跨 tick 续算**：每 tick 最多算 20ms / 5000 节点，
    算完再走；期间人物原地不动（观感就是停下来看了看路）。规划一旦完成就是
    **整条路线**，中途不再重规划，不会左右摇摆。

    加权：启发式乘 2，路径长约绕 6%，但节点数少一个量级（1.6k vs 11 万）。
    游戏寻路不需要最优解，「稳定走到」比「少走两步」重要。
    """

    __slots__ = ("key", "map", "start", "goal", "exact", "tol", "width",
                 "height", "dist", "prev", "heap", "best_h",
                 "best_node", "frontier", "scanned", "reached", "h0")

    def __init__(self, game_map, sx: int, sy: int, tx: int, ty: int,
                 exact: bool = False):
        self.key = (id(game_map), sx, sy, tx, ty, bool(exact))
        self.start = (sx, sy)
        self.goal = (tx, ty)
        self.exact = bool(exact)
        self.tol = 0 if exact else 1
        self.width = game_map.width
        self.height = game_map.height
        self.map = game_map
        node = sy * self.width + sx
        self.h0 = max(abs(sx - tx), abs(sy - ty))
        self.dist = {node: 0}
        self.prev = {}
        self.heap = [(self.h0 * PATH_HEURISTIC_WEIGHT, 0, node)]
        self.best_h, self.best_node = self.h0, node
        self.frontier = node
        self.scanned = 0
        self.reached = None

    # -- 内部 ---------------------------------------------------------
    def _ok(self, x: int, y: int) -> bool:
        """单点可走判定（与 advance 内联逻辑同口径），外部校验用。"""
        if x < 0 or y < 0 or x >= self.width or y >= self.height:
            return False
        gm = self.map
        if not gm.walk_bits_map()[x * gm.grid.height + y]:
            return False
        lst = gm.by_pos.get((x, y))
        return not lst or not any(a.alive for a in lst)

    def _h(self, x: int, y: int) -> int:
        return max(abs(x - self.goal[0]), abs(y - self.goal[1]))

    # -- 外部 ---------------------------------------------------------
    def advance(self, budget_ms: int = PATH_PLAN_BUDGET_MS,
                max_nodes: int = PATH_PLAN_MAX_NODES) -> str:
        """推进一段搜索。返回 ``running`` / ``done`` / ``failed``。

        热循环内联（2026-11-25 CPU 优化）：旧实现每邻居一次 ``_ok`` 函数调用，
        可走判定走 can_walk→flag→inside 三层 Python 调用 + 每 plan 重建
        walkable 缓存 dict；剖析里 600 tick 调了 1800 万次。现在：
        * 地形 = 图级位图 ``walk_bits``（0 可走→1，一次 C 层 translate 生成），
          bytearray 下标直取，越界显式挡（位图本身会环绕，必须先判界）；
          位图按 **列优先** ``x*height+y``（与 .map / MapGrid.flag 同构），
          节点号是行优先 ``y*width+x``，两者换算只在起点做一次；
        * 占用 = 只在「地形可走」的格上才查 by_pos（大多数邻居是墙，直接短路），
          语义与旧 ``_ok`` 完全一致；
        * 启发式、终判全部内联，循环内零函数调用。
        """
        if self.reached is not None:
            return "done"
        tx, ty = self.goal
        tol, width, height = self.tol, self.width, self.height
        gm = self.map
        bits = gm.walk_bits_map()
        by_pos = gm.by_pos
        deadline = time.perf_counter() + budget_ms / 1000.0
        n = 0
        while self.heap:
            _, g, node = heapq.heappop(self.heap)
            if g > self.dist.get(node, _INF):
                continue
            n += 1
            self.scanned += 1
            if n > max_nodes or (not n & 0x1FF and time.perf_counter() > deadline):
                return "running"
            if self.scanned > PATH_PLAN_TOTAL_NODES:
                # 超大图兜底：先走到「最靠近目标的前沿」，走完再重算
                self.reached = (self.best_node if self.best_h < self.h0
                                else self.frontier)
                return "done" if self.reached != self.start_node else "failed"
            self.frontier = node
            cy, cx = divmod(node, width)
            hh = cx - tx
            if hh < 0:
                hh = -hh
            hv = cy - ty
            if hv < 0:
                hv = -hv
            if hh > hv:
                hv = hh
            if hv < self.best_h:
                self.best_h, self.best_node = hv, node
            for d in range(8):
                dx, dy = _DELTAS[d]
                nx, ny = cx + dx, cy + dy
                if nx < 0 or ny < 0 or nx >= width or ny >= height:
                    continue
                # 位图是列优先：下标 = x*height + y（见 docstring）
                if not bits[nx * height + ny]:
                    continue
                lst = by_pos.get((nx, ny))
                if lst:
                    busy = False
                    for a in lst:
                        if a.alive:
                            busy = True
                            break
                    if busy:
                        continue
                nnode = ny * width + nx
                ng = g + 1
                if ng >= self.dist.get(nnode, _INF):
                    continue
                self.dist[nnode] = ng
                self.prev[nnode] = (d, node)
                hx = nx - tx
                if hx < 0:
                    hx = -hx
                hy = ny - ty
                if hy < 0:
                    hy = -hy
                if hx > hy:
                    hy = hx
                if hy <= tol:
                    self.reached = nnode
                    self.heap.clear()
                    return "done"
                heapq.heappush(self.heap,
                               (ng + hy * PATH_HEURISTIC_WEIGHT, ng, nnode))
        # 队列搜空：目标所在连通块里到不了
        self.reached = None
        return "failed"

    @property
    def start_node(self) -> int:
        return self.start[1] * self.width + self.start[0]

    def build(self) -> list[int]:
        """把已达节点回溯成方向序列（未达返回空）。"""
        if self.reached is None or self.reached == self.start_node:
            return []
        out: list[int] = []
        cur = self.reached
        while cur != self.start_node:
            d, parent = self.prev[cur]
            out.append(d)
            cur = parent
        out.reverse()
        return out


def bfs_path(game_map, sx: int, sy: int, tx: int, ty: int,
             exact: bool = False) -> list[int]:
    """一次性寻路（短距离 / 测试 / 调试用）：跑完整次规划再返回。

    真正的托管移动走 ``PathPlanner`` 跨 tick 续算（见 ``_step_to``）；
    这里保留同签名方便脚本和排障调用。
    """
    if game_map is None or max(abs(sx - tx), abs(sy - ty)) <= (0 if exact else 1):
        return []
    plan = PathPlanner(game_map, sx, sy, tx, ty, exact)
    while True:
        state = plan.advance(budget_ms=PATH_TIME_BUDGET_MS,
                             max_nodes=PATH_MAX_NODES)
        if state != "running":
            break
    return plan.build() if state == "done" else []


def _step_to_impl(self, srv, w, p, tx: int, ty: int, key: tuple,
                label: str, now: int, exact: bool = False) -> bool:
    """走到目标点（默认相邻即可，``exact=True`` 要求踏上目标格——
    捡拾原版必须站在物品所在格上，ObjBase.pas:1696）；返回 False =
    目标不可达、已换目标。

    距离 >=3 格按前端 ``RUN_INTERVAL`` 发 ``run: True`` 跑过去；逼近时
    仍用走。路径 A* 与 ``try_move`` 共用阻挡判定，找不到路**绝不退化成
    direction_toward 朝墙直线撞**，而是短时拉黑目标重新选。

    动作锁：原版 ``CanNextAction`` 要求 ``IsIdle``（ClMain.pas:3975），
    ``SendActMsg/SendSpellMsg`` 发出即置 ``ActionLock=TRUE``（:3581/:3592），
    出刀/施法动作未落地前不接受移动。托管刚出刀或施法的一拍内原地不动，
    等动作完成再走；但「走向拾取物」也走这里，锁只挡移动、不放弃目标。
    """
    if self._action_busy(p, now):
        return True                  # 动作未落地：本 tick 保持站位，目标不变
    dist = max(abs(p.x - tx), abs(p.y - ty))
    if dist <= (0 if exact else 1):
        return True
    # 近距离贪心降级（2026-11-25 CPU 优化）：追一只游走的怪时目标坐标
    # 每拍都在变，path_key 每拍失效 → 每拍整场 A* 重搜（剖析里 advance
    # 调用次数的绝对大头）。dist<=6 时先看「正对目标的方向格」是否可走
    # （位图+占用直查，与寻路同一判据），可走就一步到位；被挡仍走下面
    # 的 A*（墙后目标照旧「规划失败→拉黑」，不撞墙）。
    if dist <= 6:
        d = direction_toward(p.x, p.y, tx, ty, p.dir)
        dx, dy = direction_delta(d)
        nx, ny = p.x + dx, p.y + dy
        gm = p.map
        if (gm is not None and gm.inside(nx, ny)
                and gm.walk_bits_map()[nx * gm.height + ny]
                and not gm.occupied(nx, ny)
                and now - self.last_move_at >= WALK_INTERVAL_MS
                and now_ms() - getattr(p, "map_change_at", 0) >= 350):
            self.path = []
            self.path_key = ()
            self.plan = None
            before = (p.x, p.y, p.map.name if p.map else "")
            self.last_move_at = now
            self.last_move_dur = WALK_INTERVAL_MS
            srv._move(p.session, {"type": "move", "dir": d, "run": False})
            after = (p.x, p.y, p.map.name if p.map else "")
            self.set_status(f"{label} · {dist}格", now)
            if before[2] != after[2]:
                self.target_id = 0
                self.loot_id = 0
            elif before[:2] == after[:2]:
                self.blocked_steps += 1
                if self.blocked_steps >= BLOCKED_LIMIT:
                    self.blocked_steps = 0
                    _give_up_target_impl(self, key, now)
                    self.set_status("寻路受阻 · 换目标", now)
                    return False
            else:
                self.blocked_steps = 0
                if _note_loot_step(self, key, after[:2], now):
                    return False
            return True
    running = dist >= RUN_MIN_DIST or len(self.path) >= 2
    interval = RUN_INTERVAL_MS if running else WALK_INTERVAL_MS
    if now - self.last_move_at < interval:
        return True
    if now_ms() - getattr(p, "map_change_at", 0) < 350:
        return True                      # 与手动共用换图短锁
    # 缓存只绑「目标 + 坐标 + 所在图」，不绑玩家坐标：路径是一串方向，
    # 走一步 pop 一步；目标移动 / 换图 / 被挡才重算。
    path_key = key + (tx, ty, p.map.name if p.map else "", exact)
    if not self.path or self.path_key != path_key:
        # 跨 tick 续算：大图远距离绕墙时一次算不完，先原地「看路」，
        # 算完整条路线再走（旧实现每拍重算一小段，会在墙角左右横跳）。
        plan = self.plan
        if plan is None or plan.key != (id(p.map), p.x, p.y, tx, ty, exact):
            plan = self.plan = PathPlanner(p.map, p.x, p.y, tx, ty, exact)
        state = plan.advance()
        if state == "running":
            # 规划迟迟算不完：近距离目标（怪/掉落）不该这样，基本可以判定
            # 「目标在墙后/河对岸」——按不可达处理，别把 tick 全耗在算路上。
            if plan.scanned > max(6000, dist * 400):
                self.plan = None
                self.path = []
                self.path_key = ()
                _give_up_target_impl(self, key, now)
                self.set_status("目标不可达 · 换目标", now)
                return False
            self.set_status(f"{label} · 规划路线", now)
            return True
        self.plan = None
        self.path_key = path_key
        if state == "failed":
            self.path = []
            self.path_key = ()
            _give_up_target_impl(self, key, now)
            self.set_status("目标被墙挡住 · 换目标", now)
            return False
        self.path = plan.build()
        if not self.path:
            self.path_key = ()
            _give_up_target_impl(self, key, now)
            self.set_status("目标被墙挡住 · 换目标", now)
            return False
    d = self.path.pop(0)
    before = (p.x, p.y, p.map.name if p.map else "")
    self.last_move_at = now
    self.last_move_dur = interval
    srv._move(p.session, {"type": "move", "dir": d, "run": running})
    after = (p.x, p.y, p.map.name if p.map else "")
    self.set_status(f"{label} · {dist}格{' · 跑' if running else ''}", now)
    if before[2] != after[2]:
        self.path.clear()            # 踩门换图：旧路径失效，重新选怪
        self.path_key = ()
        self.target_id = 0
        self.loot_id = 0
    elif before[:2] == after[:2]:
        self.path.clear()            # 被占格 / 墙挡住，下个节拍重算
        self.blocked_steps += 1
        if self.blocked_steps >= BLOCKED_LIMIT:
            self.path_key = ()
            _give_up_target_impl(self, key, now)
            self.set_status("寻路受阻 · 换目标", now)
            return False
    else:
        self.blocked_steps = 0
        if _note_loot_step(self, key, after[:2], now):
            return False
    return True


def _note_loot_step(self, key, pos, now: int) -> bool:
    """记录「朝目标走了一步」的落点，检出拾取绕障振荡（用户 2026-12-13 #18）。

    `_step_to_impl` 的两条成功分支只要位移就清零 blocked_steps，因此
    「绕行方向被移动障碍反复翻转」这种**每步都有进展**的来回跑永远不会
    触发既有拉黑。这里用落点环形缓冲补上这个盲区：

    * 只统计 loot 目标（key=("loot", id)）——战斗追击/维护走位不受影响；
    * 缓冲满 OSC_WINDOW 步后判定：走过的**不同格子 ≤ OSC_MAX_CELLS** 且
      方向折返 ≥ OSC_MIN_FLIPS（即真的在两个方向间来回，而不是绕大圈逼近）
      → 认定为绕障死循环，把该 loot 拉黑（窗口随反复次数升级），返回
      True 让 `_fight` 当拍转选怪。

    MaintDriver / OfflinePilot 都复用本函数：前者 key 恒为 ("maint_npc",…)
    自然跳过，后者继承 AutoPilot 字段。
    """
    if not key or key[0] != "loot":
        return False
    tid = key[1]
    hist = getattr(self, "loot_hist", None)
    if hist is None:                 # 非 pilot 宿主（理论不会到这）：不拦截
        return False
    if getattr(self, "loot_hist_id", 0) != tid:
        self.loot_hist_id = tid
        hist.clear()
        self.blocked_steps = 0
    hist.append(pos)
    if len(hist) < OSC_WINDOW:
        return False
    # 折返统计：连续三步在 x 或 y 上反向
    flips = 0
    for i in range(2, len(hist)):
        x0, y0 = hist[i - 2]
        x1, y1 = hist[i - 1]
        x2, y2 = hist[i]
        if (x2 - x1) * (x1 - x0) < 0 or (y2 - y1) * (y1 - y0) < 0:
            flips += 1
    cells = len(set(hist))
    if not (cells <= OSC_MAX_CELLS and flips >= OSC_MIN_FLIPS):
        del hist[:len(hist) - OSC_WINDOW]      # 滚动窗口，别无限增长
        return False
    del hist[:]
    # 振荡是「确实绕不开」的强证据：窗口至少 OSC_BAN_MS，叠加升级计数
    self.unreachable[tid] = now + max(_loot_ban_window(self, tid, now),
                                      OSC_BAN_MS)
    self.plan = None
    self.path_key = ()
    if getattr(self, "path", None):
        self.path.clear()
    self.loot_id = 0
    self.loot_until = 0
    self.set_status("拾取受阻 · 绕不开换目标", now, force=True)
    return True


def _loot_ban_window(self, tid: int, now: int) -> int:
    """同一件掉落反复放弃的拉黑窗口（用户 2026-12-13 #18 死循环治理）。

    第 1 次维持原 `UNREACHABLE_MS`（怪会走开，短时拉黑是对的）；此后每次
    反复递增计数并把窗口拉长（30s / 90s），让「拉黑→转打怪→过期→又选
    同一件→又拉黑」的来回跑在几个周期内收敛为一段足够长的让路窗口。
    计数超过 ``OSC_STREAK_FRESH_MS`` 没再刷新即归零（掉落还在，说明这次
    多半是真捡不了太久；到期后仍会自然重试，不永久放弃）。
    """
    streak = getattr(self, "loot_streak", None)
    if streak is None:             # MaintDriver 等无该字段的宿主：老行为
        return UNREACHABLE_MS
    prev = streak.get(tid) or [0, 0]
    n = prev[0] + 1 if (now - prev[1]) <= OSC_STREAK_FRESH_MS else 1
    streak[tid] = [n, now]
    if len(streak) > 16:
        for oid in [k for k, v in streak.items()
                    if now - v[1] > OSC_STREAK_FRESH_MS]:
            streak.pop(oid, None)
    if n >= 3:
        return OSC_BAN_REPEAT_MS
    if n == 2:
        return OSC_BAN_MS
    return UNREACHABLE_MS


def _give_up_target_impl(self, key: tuple, now: int) -> None:
    """不可达目标短时拉黑（id 由 world.new_id() 全局唯一，怪/物品共用）。"""
    self.plan = None
    if not key:
        return
    if key[0] == "loot":
        self.unreachable[key[1]] = now + _loot_ban_window(self, key[1], now)
        # 正常放弃即结束本轮绕障观察：历史缓冲作废（防 10s 后重选同一件
        # 时被上一轮的旧轨迹误判成振荡）。
        hist = getattr(self, "loot_hist", None)
        if hist is not None:
            hist.clear()
            self.loot_hist_id = 0
        self.loot_id = 0
        self.loot_until = 0
        return
    self.unreachable[key[1]] = now + UNREACHABLE_MS
    if key[0] == "monster":
        self.target_id = 0
        if getattr(self, "focus_id", 0) == key[1]:
            self.focus_id = 0
            self.focus_until = 0
    else:
        self.loot_id = 0
        self.loot_until = 0


# ---------------------------------------------------------------- 一键维护
MAINT_ACT_MS = 600               # 卖/修动作节奏（与离线补给 SUPPLY_ACT_MS 同值）
MAINT_NPC_MAX_DIST = 120         # 本图找商人/修理商的距离预算
MAINT_TOTAL_TIMEOUT_MS = 180_000  # 整个维护流程上限（超时收尾，绝不无限挂着）
MAINT_LEG_RETRY = 3              # 单段路连续失败次数
# 一键维护修理的装备槽（用户 2026-11-26 点名：衣服、戒指、头盔、手镯、项链、武器）
MAINT_EQUIP_SLOTS = (U_WEAPON, U_DRESS, U_HELMET, U_NECKLACE,
                     U_RINGL, U_RINGR, U_ARMRINGL, U_ARMRINGR)
# 修理阈值已废除（用户 2026-12-03 拍板）：一键维护改成「一次性修全部磨损」，
# 只要 dura < durabilityMax 就修（不再有旧 MAINT_REPAIR_DURA_PCT=50 的比例线）。
# 离线补给的 50%/25% 触发线在 afk.py，与本处无关，保持不变。

MAINT_SELL = "sell"
MAINT_REPAIR = "repair"
MAINT_CLEAN = "clean"          # 「清理背包」模式的唯一阶段（item 4）


@dataclass(slots=True)
class MaintenanceFlow:
    """「一键维护」本体：原地（当前地图）卖肉 + 修理身上装备。

    **维护与托管是两回事**（用户 2026-11-26）：本状态机由独立的
    ``MaintDriver`` 驱动，不需要也不开启托管；托管开着时只做保命让路。

    与离线补给的 ``_supply_sell/_supply_maintain_equipped`` 语义一致但刻意
    独立轻量实现：

    * **不跨图**：玩家点按钮时人就在城里/挂机图，维护只找**当前地图**的
      商人；找不到（如纯猎场没修理商）就跳过该项并在状态里说明，绝不
      自作主张跑回比奇（在线玩家随时可能接管，长距离擅自移动很危险）。
    * **修理走「脱下→修→穿回」**：原版 ``ClientRepairItem`` 只认背包物品
      （ObjBase.pas:24653），流程与离线代理相同：先贴近商人（≤12 格，
      ``_npc_and_player`` 硬限 15）再卸，避免「脱了修不成」的活锁。
    * 修理范围 = ``MAINT_EQUIP_SLOTS`` 六个部位：武器、衣服、头盔、项链、
      戒指（左右）、手镯（左右）。
    * 流程结束（成功/超时/无对象）自动收尾；托管若开着则交还控制权，
      玩家任何手动动作经 MANUAL_TYPES 照常中断维护。
    """
    started_at: int
    stage: str = MAINT_SELL
    mode: str = "maint"          # "maint"=卖肉+修装备；"clean"=清理背包（item 4）
    npc_id: int = 0
    leg_try: int = 0
    last_act_at: int = 0
    sold: int = 0
    dropped: int = 0
    repaired: int = 0
    skipped: int = 0             # 没有可修商人的件数（状态文案用）
    r_slot: int = -1             # 当前修理槽（-1 = 没有进行中的件）
    r_mi: int = 0
    r_off: bool = False          # True = 已脱下待修（中断时必须穿回）
    failed_mis: set = field(default_factory=set)
    unsellable: set = field(default_factory=set)
    notes: list = field(default_factory=list)

    # ---- 主推进 ----
    def tick(self, drv, srv, w, p, now: int) -> None:
        if now - self.started_at > MAINT_TOTAL_TIMEOUT_MS:
            self._finish(drv, srv, w, p, now, "维护超时，提前收尾")
            return
        if self.mode == "clean":
            self._clean_step(drv, srv, w, p, now)
            return
        if self.r_off or self.r_slot >= 0:
            self._repair_step(drv, srv, w, p, now)
            return
        if self.stage == MAINT_SELL:
            self._sell_step(drv, srv, w, p, now)
        else:
            self._repair_pick(drv, srv, w, p, now)

    # ---- 清理背包（用户 2026-11-28 item 4：照搬离线挂机 _supply_sell /
    # _drop_junk_when_full 的判定口径，但只在**当前地图**就地交易，不跨图）----
    def _clean_step(self, drv, srv, w, p, now: int) -> None:
        from .afk import (SUPPLY_JUNK_MAX_PRICE, SUPPLY_SELL_MAX_PRICE,
                          excess_potion_cands, excess_town_scroll_cands,
                          is_dig_junk, is_dual_potion)
        # 1) 过剩药水优先（用户 2026-11-29 扩到三职业全类：超出 POTION_KEEP
        #    保留线的红/蓝逐瓶卖，弱药先出手；keep 线内保命药不动）
        cand = cand_t = None
        reason = ""
        for it, t in excess_potion_cands(w, p):
            if int(it.get("makeIndex", 0)) in self.unsellable:
                continue
            cand, cand_t, reason = it, t, "过剩药水"
            break
        # 2) 多余回城卷（用户 2026-11-29：>4 张才卖，4 张及以内是回城/保命
        #    物资绝不动；与离线「不足 2 张才补买」是相反方向的两件事）
        if cand is None:
            for it in excess_town_scroll_cands(w, p):
                if int(it.get("makeIndex", 0)) in self.unsellable:
                    continue
                cand = it
                cand_t = w.item_templates.get(int(it.get("index", 0)))
                reason = "多余回城卷"
                break
        # 3) 肉 4) 低价杂物（口径同锚点图就地卖：price≤100 才卖，
        #    药/其它卷轴/符保护；「专程进城全清」不适用于在线就地清理）
        if cand is None:
            for it in p.bag:
                t = w.item_templates.get(int(it.get("index", 0)))
                if t is None:
                    continue
                mi = int(it.get("makeIndex", 0))
                if mi in self.unsellable:
                    continue
                if is_dual_potion(t):
                    continue      # 太阳水/强效太阳水：双回应急药，清理绝不碰
                if t.stdMode == 40 or is_dig_junk(t):
                    cand, cand_t, reason = it, t, "肉" if t.stdMode == 40 else f"挖产物({t.name})"
                    break
                from .afk import may_sell_book
                if ((t.stdMode == 4 and may_sell_book(w, p, t))
                        or (t.stdMode not in (0, 3, 25, 4, 41)
                            and t.price <= SUPPLY_SELL_MAX_PRICE)):
                    # 技能书(4)：2026-12-09 三档——一档(陈家铺子)全清、
                    # 二档(流浪学者独有)留一(仓库有同名则全清)、三档全留；
                    # 命运之书(41) 绝不自动卖
                    cand, cand_t, reason = it, t, getattr(t, "name", t.stdMode)
                    break
        if cand is not None:
            npc = self._buy_back_npc(srv, w, p, cand_t, cand)
            if npc is None:
                self.unsellable.add(int(cand.get("makeIndex", 0)))
                return
            self.npc_id = npc.id
            if max(abs(p.x - npc.x), abs(p.y - npc.y)) > 12:
                if not self._walk(drv, srv, w, p, npc, now):
                    self.unsellable.add(int(cand.get("makeIndex", 0)))
                return
            if now - self.last_act_at < MAINT_ACT_MS:
                return
            self.last_act_at = now
            srv._sell_item(p.session, {"type": "sellItem", "npcId": npc.id,
                                       "makeIndex": int(cand.get("makeIndex", 0))})
            self.sold += 1
            drv.set_status(f"清理 · 卖掉{reason} {self.sold} 件", now)
            return
        # 5) 卖得掉的都清完了 → 丢商人不肯收的低价垃圾（一次一件，保护
        #    卷轴/符/肉与高价货；药水只丢超出 POTION_KEEP 保留线的过剩
        #    部分——keep 线内是保命物资；离线版只在满包时丢，在线按钮是
        #    主动清包指令，垃圾直接丢不必等满包）
        if now - self.last_act_at < MAINT_ACT_MS:
            return
        excess = {int(it.get("makeIndex", 0))
                  for it, _t in excess_potion_cands(w, p)}
        for it in list(p.bag):
            t = w.item_templates.get(int(it.get("index", 0)))
            if t is None:
                continue
            mi = int(it.get("makeIndex", 0))
            if mi not in self.unsellable:
                continue
            if is_dual_potion(t):
                continue          # 太阳水/强效太阳水：双回应急药，清理绝不碰
            if t.stdMode in (3, 25, 40, 4, 41) or t.price > SUPPLY_JUNK_MAX_PRICE:
                continue
            if t.stdMode == 0 and mi not in excess:
                continue
            self.last_act_at = now
            self.dropped += 1
            srv._drop(p.session, {"type": "drop", "makeIndex": mi})
            drv.set_status(f"清理 · 丢弃{'过剩药水' if t.stdMode == 0 else '垃圾'} {getattr(t, 'name', t.stdMode)}", now)
            return
        # 没有可卖/可丢的 → 完成
        self._finish(drv, srv, w, p, now,
                     f"背包清理完成：卖掉 {self.sold} 件，丢弃垃圾 {self.dropped} 件")

    def abort(self, drv, srv, w, p) -> None:
        """中断兜底：装备躺在背包里没穿回时，立刻穿回（防死亡掉落前裸装）。"""
        if self.r_off:
            self._reclaim(srv, w, p)

    # ---- 卖肉 ----
    def _sell_step(self, drv, srv, w, p, now: int) -> None:
        from .afk import is_dig_junk
        cand = cand_t = None
        for it in p.bag:
            mi = int(it.get("makeIndex", 0))
            if mi in self.unsellable:
                continue
            t = w.item_templates.get(int(it.get("index", 0)))
            if t is not None and (t.stdMode == 40 or is_dig_junk(t)):
                # 肉（怪物肉/鹿肉…）+ 挖产物（蝎尾/果实…，用户 2026-11-29）
                cand, cand_t = it, t
                break
        if cand is None:
            self.stage = MAINT_REPAIR
            self.leg_try = 0
            self.npc_id = 0
            self._repair_pick(drv, srv, w, p, now)
            return
        npc = self._buy_back_npc(srv, w, p, cand_t, cand)
        if npc is None:
            self.unsellable.add(int(cand.get("makeIndex", 0)))
            return
        self.npc_id = npc.id
        if max(abs(p.x - npc.x), abs(p.y - npc.y)) > 12:
            if not self._walk(drv, srv, w, p, npc, now):
                self.unsellable.add(int(cand.get("makeIndex", 0)))
            return
        if now - self.last_act_at < MAINT_ACT_MS:
            return
        self.last_act_at = now
        srv._sell_item(p.session, {"type": "sellItem", "npcId": npc.id,
                                   "makeIndex": int(cand.get("makeIndex", 0))})
        self.sold += 1
        drv.set_status(f"维护 · 卖肉 {self.sold} 块", now)

    def _buy_back_npc(self, srv, w, p, t, it):
        """本图肯收购这件肉的最近商人（口径同离线 _supply_sell_npc）。"""
        best, best_d = None, 10 ** 9
        for npc in w.npcs_by_map.get(p.map.name if p.map else "", ()):
            if not npc.merchant or npc.map is not p.map:
                continue
            if srv._sell_price(npc, t, it) <= 0:
                continue
            d = max(abs(p.x - npc.x), abs(p.y - npc.y))
            if d < best_d:
                best, best_d = npc, d
        if best is None or best_d > MAINT_NPC_MAX_DIST:
            return None
        return best

    # ---- 修装备 ----
    def _repair_pick(self, drv, srv, w, p, now: int) -> None:
        """挑下一件需要修的装备；全部处理完 → 收尾。"""
        for slot in MAINT_EQUIP_SLOTS:
            if slot >= len(p.equipment):
                continue
            it = p.equipment[slot]
            if it is None:
                continue
            mi = int(it.get("makeIndex", 0))
            if mi in self.failed_mis:
                continue
            t = w.item_templates.get(int(it.get("index", 0)))
            if t is None:
                continue
            dura = int(it.get("durability", 0) or 0)
            dmax = int(it.get("durabilityMax", 0) or 0)
            if not (dmax > 0 and dura < dmax):   # 有磨损就修（用户 2026-12-03）
                continue
            npc = self._repair_npc(srv, w, p, it, t)
            if npc is None:
                self.failed_mis.add(mi)      # 本图没人会修这件：跳过
                self.skipped += 1
                continue
            self.r_slot, self.r_mi = slot, mi
            self.npc_id = npc.id
            self.leg_try = 0
            if max(abs(p.x - npc.x), abs(p.y - npc.y)) > 12:
                drv.set_status(f"维护 · 前往{npc.name}修理", now, force=True)
                self._walk(drv, srv, w, p, npc, now)
                return
            self._repair_step(drv, srv, w, p, now)
            return
        # 没有待修装备（或全被跳过）→ 完成
        tail = f"，{self.skipped} 件本图无修理商" if self.skipped else ""
        self._finish(drv, srv, w, p, now,
                     f"维护完成：卖肉 {self.sold} 块，修理 {self.repaired} 件{tail}")

    def _repair_npc(self, srv, w, p, item, item_tpl):
        """本图**确实能修这件**的最近商人。判定与离线 _supply_repair_npc
        同源：严格能力（npc_really_repairs）+ 对该件修理价 ≥0。"""
        strict = [n for n in w.npcs_by_map.get(p.map.name if p.map else "", ())
                  if n.merchant and n.map is p.map and npc_really_repairs(n)]
        best, best_d = None, 10 ** 9
        for npc in strict:
            try:
                if srv._repair_price(npc, item_tpl, item, "repair") < 0:
                    continue
            except AttributeError:
                pass
            d = max(abs(p.x - npc.x), abs(p.y - npc.y))
            if d < best_d:
                best, best_d = npc, d
        if best is None or best_d > MAINT_NPC_MAX_DIST:
            return None
        return best

    def _repair_step(self, drv, srv, w, p, now: int) -> None:
        """推进当前件：贴近 → 脱下 → (下拍) 修理+穿回。"""
        slot, mi = self.r_slot, self.r_mi
        npc = w.npc(self.npc_id) if hasattr(w, "npc") else None
        if npc is None or npc.map is not p.map:
            self._give_up(drv, srv, w, p, now, "修理商不在了")
            return
        if max(abs(p.x - npc.x), abs(p.y - npc.y)) > 12:
            self._walk(drv, srv, w, p, npc, now)
            return
        if now - self.last_act_at < MAINT_ACT_MS:
            return
        if not self.r_off:
            it = p.equipment[slot] if slot < len(p.equipment) else None
            if it is None or int(it.get("makeIndex", 0)) != mi:
                self.r_slot = -1
                return                      # 装备没了（死亡掉落/手动卸下）：换下一件
            if len(p.bag) >= BAG_SIZE:
                self._give_up(drv, srv, w, p, now, "背包已满腾不出格子")
                return
            self.last_act_at = now
            srv._take_off_item(p.session, {"type": "takeOffItem",
                                           "slot": slot, "makeIndex": mi})
            self.r_off = True
            drv.set_status("维护 · 卸下装备准备修理", now)
            return
        # 已脱下：修 → 穿回
        it = p.bag_item(mi) if hasattr(p, "bag_item") else None
        if it is None:
            self._give_up(drv, srv, w, p, now, "装备不在背包（异常），放弃")
            return
        self.last_act_at = now
        dura_before = int(it.get("durability", 0) or 0)
        srv._repair_item(p.session, {"type": "repairItem", "npcId": npc.id,
                                     "makeIndex": mi, "mode": "repair"})
        it2 = p.bag_item(mi)
        dura_after = int(it2.get("durability", 0) or 0) if it2 is not None else 0
        if dura_after > dura_before:
            self.repaired += 1
        else:
            self.failed_mis.add(mi)         # 修不动（金币不足/价格负）：别再试
        if it2 is not None:
            srv._take_on_item(p.session, {"type": "takeOnItem",
                                          "slot": slot, "makeIndex": mi})
        self.r_slot, self.r_mi, self.r_off = -1, 0, False
        drv.set_status(f"维护 · 修理 {self.repaired} 件", now, force=True)

    def _give_up(self, drv, srv, w, p, now: int, why: str) -> None:
        if self.r_off:
            self._reclaim(srv, w, p)
        self.failed_mis.add(self.r_mi)
        self.r_slot, self.r_mi, self.r_off = -1, 0, False
        drv.set_status(f"维护 · 跳过一件（{why}）", now)

    def _reclaim(self, srv, w, p) -> None:
        """兜底穿回：装备若还在背包，立即 takeOnItem 回原槽。"""
        if hasattr(p, "bag_item") and p.bag_item(self.r_mi) is not None \
                and 0 <= self.r_slot < len(p.equipment) \
                and p.equipment[self.r_slot] is None:
            srv._take_on_item(p.session, {"type": "takeOnItem",
                                          "slot": self.r_slot,
                                          "makeIndex": self.r_mi})
        self.r_off = False

    # ---- 公共 ----
    def _walk(self, drv, srv, w, p, npc, now: int) -> bool:
        """走向商人；返回 False = 连续失败放弃。"""
        if drv._step_to(srv, w, p, npc.x, npc.y, ("maint_npc", npc.id),
                          f"维护 · 前往{npc.name}", now):
            self.leg_try = 0
            return True
        self.leg_try += 1
        if self.leg_try >= MAINT_LEG_RETRY:
            self._give_up(drv, srv, w, p, now, f"走不到 {npc.name}")
            return False
        return True

    def _finish(self, drv, srv, w, p, now: int, msg: str) -> None:
        if self.r_off:
            self._reclaim(srv, w, p)
        drv.maint = None
        drv.last_progress_at = now     # 维护不算零进展，别让熔断误停
        drv.set_status(msg, now, force=True)
        # 收尾后独立驱动器不再有用（状态已推送）；等下次点按钮重建。
        drv.manager.drop_maint(drv.player_id)
        srv.world.send_system(p, f"[维护] {msg}。")


# ---------------------------------------------------------------- 独立维护
@dataclass(slots=True)
class MaintDriver:
    """「一键维护」的独立驱动器（用户 2026-11-26：维护与托管是两回事）。

    不依赖 AutoPilot：没开托管也能点「修装备·卖肉」，流程走完自动收尾。
    托管恰好开着时，pilot 的 tick 检测到 ``manager.maint_busy`` 会让路
    （只保命喝药，不打怪、不自动补装），双方互不抢背包槽位与移动权。

    字段刻意与 AutoPilot 的移动相关项同名，``_step_to_impl`` 直接复用
    同一套寻路/动作锁实现。
    """
    manager: "AutoPilotManager"
    player_id: int
    maint: Any = None                # 进行中的 MaintenanceFlow；None = 没在维护
    status: str = "维护中"
    pushed_status: str = ""
    last_state_at: int = 0
    last_progress_at: int = 0
    # —— _step_to_impl 所需状态（与 AutoPilot 同名）——
    last_move_at: int = 0
    last_move_dur: int = 0
    target_id: int = 0
    loot_id: int = 0
    loot_until: int = 0
    blocked_steps: int = 0
    path: list[int] = field(default_factory=list)
    path_key: tuple = ()
    plan: Any = None
    unreachable: dict[int, int] = field(default_factory=dict)

    def set_status(self, text: str, now: int, force: bool = False) -> None:
        self.status = text
        if force or (text != self.pushed_status
                     and now - self.last_state_at >= STATE_PUSH_MS):
            self.manager.push_maint(self.player_id, now, force=force)

    def _step_to(self, srv, w, p, tx: int, ty: int, key: tuple,
                 label: str, now: int, exact: bool = False) -> bool:
        return _step_to_impl(self, srv, w, p, tx, ty, key, label, now, exact)

    def _action_busy(self, p, now: int) -> bool:
        # 维护不产生出刀/施法动作（喝药由托管侧自理，不占本驱动时间线）；
        # 移动节拍由 last_move_at/last_move_dur 保证，不会连发。
        return False

    def tick(self, now: int) -> None:
        mgr = self.manager
        srv = mgr.service
        w = srv.world
        p = w.actor(self.player_id)
        if p is None or not isinstance(p, Player) or p.session is None:
            mgr.drop_maint(self.player_id)   # 离场：静默清场
            return
        if getattr(p, "dead", False) or not p.alive:
            mgr.abort_maint(p, "角色死亡，维护已中断")
            return
        flow = self.maint
        if flow is None:
            return
        try:
            flow.tick(self, srv, w, p, now)
        except Exception as e:
            print(f"[maint] {p.name} 维护异常: {type(e).__name__}: {e}")
            try:
                flow.abort(self, srv, w, p)
            except Exception:
                pass
            self.maint = None
            mgr.drop_maint(self.player_id)
            if p.session is not None:
                w.send_system(p, "[维护] 内部错误，维护已中断。")


# ---------------------------------------------------------------- 实例
@dataclass(slots=True)
class AutoPilot:
    manager: "AutoPilotManager"
    player_id: int
    preset: str = DEFAULT_PRESET
    no_butch: bool = False          # 用户独立开关：勾选后任何档位都不挖肉
    ignore_monster_dc: bool = False # 用户独立开关「无视保护」（2026-12-07 改名扩义）：
                                    # 勾选后 dc 下限、BOSS 名单与血牛+高等级都不再过滤，
                                    # 什么怪都打；守卫/练功师仍永久豁免。
                                    # 字段名与消息字段 ignoreDc 保持不变（兼容
                                    # 既有 localStorage 偏好与 afk plan 存档）。
    bag_full_stop_override: int | None = None  # 满包停机覆写：None=按配置；
                                               # 离线代理固定 1（v1 回退停机）
    active: bool = True
    reason: str = ""
    status: str = "托管已开启"
    started_at: int = 0
    kills: int = 0
    last_exp: int = 0
    last_progress_at: int = 0
    last_move_at: int = 0
    last_move_dur: int = 0          # 上一步的动作时长（走 540 / 跑 360）：移动→动作锁
    last_attack_at: int = 0
    last_cast_at: int = 0           # 上次施法：原版客户端 500+200+Delay 节拍
    last_cast_beat: int = 0         # 上次施法对应的动作锁时长（ms）
    kite_until: int = 0             # 放风筝走位目标锁过期时刻（避免来回抖动）
    kite_target_id: int = 0         # 正在放风筝拉开的那只怪
    flee_until: int = 0             # 偷跑目标锁过期时刻（回蓝期被打）
    flee_target_id: int = 0         # 正在躲的那只怪
    last_hp_seen: int = 0           # 上一 tick 的 HP：掉血即认为「被打」
    last_damage_at: int = 0         # 最近一次观测到掉血的时刻
    last_pickup_at: int = 0
    last_potion_at: int = 0
    last_mp_potion_at: int = 0
    last_unbind_at: int = 0         # 药水解捆节流（与离线补给同判据）
    last_scan_at: int = 0
    last_threat_scan_at: int = 0   # Bot 换手检查节流（nearby 是 O(全图 actor)）
    last_state_at: int = 0
    pushed_status: str = ""
    target_id: int = 0
    # 补刀锁定：只对「已经掉血」的目标生效，避免把满血但暂时打不死的怪锁死。
    focus_id: int = 0
    focus_until: int = 0
    loot_id: int = 0
    loot_until: int = 0
    butch_id: int = 0              # 正在挖的尸体 id
    butch_until: int = 0           # 挖肉目标锁过期时刻
    last_butch_at: int = 0
    last_bag: int = 0              # 背包数快照：挖肉/拾取得手也是「进展」信号
    last_gold: int = 0
    acted: bool = False            # 本 tick 已做过「主动动作」（治愈术/召唤/盾），跳过攻击
    last_support_at: int = 0       # 上次道士辅助检查时刻
    # 战士半月按需开关（用户 2026-12-13 #16）：上次 toggle 动作时刻（2s 冷却）
    last_wide_toggle_at: int = 0
    # 战士怪堆边缘等待（用户 2026-12-13 #16）：等待中的目标 id / 超时时刻 /
    # 本次等待期间是否已有怪逼近到 ≤CLOSE_FIGHT_DIST（逼近即撤销超时回退）
    crowd_wait_target_id: int = 0
    crowd_wait_until: int = 0
    crowd_wait_closed: bool = False
    last_summon_at: int = 0        # 上次召唤骷髅时刻（死后重召节流）
    last_clean_at: int = 0         # 上次背包整理（丢低品质肉）时刻
    cleaning_meat: bool = False    # 已进入清肉模式：降到 MEAT_KEEP 份才退出
    last_equip_at: int = 0         # 上次自动补戴检查时刻
    unreachable: dict[int, int] = field(default_factory=dict)  # 怪 id → 黑名单过期时刻
    # 拾取绕障振荡（用户 2026-12-13 #18）：走向 loot 的落点环形缓冲 +
    # 同一件掉落的反复放弃计数（拉黑窗口逐级变长）。见 _note_loot_step。
    loot_hist: list = field(default_factory=list)       # [(x, y)] 最近 OSC_WINDOW 步落点
    loot_hist_id: int = 0                               # 缓冲对应的 loot id（换目标即清）
    loot_streak: dict = field(default_factory=dict)     # loot id → [拉黑次数, 最近时刻]
    # 自动解困：上次检测/传送/用卷时刻，以及本次停滞已尝试脱身几次（有进展即清零）
    last_rescue_check_at: int = 0
    last_rescue_at: int = 0
    last_escape_at: int = 0
    escape_tries: int = 0
    path: list[int] = field(default_factory=list)
    path_key: tuple = ()
    plan: Any = None                # 跨 tick 续算中的 PathPlanner（算完即清空）
    blocked_steps: int = 0
    # AI Bot 专用：选怪时跳过已被真人玩家锁定的怪（§4.1 决不抢怪）。
    avoid_real_targets: bool = False

    # ---- 状态回包 -------------------------------------------------------
    def set_status(self, text: str, now: int, force: bool = False) -> None:
        self.status = text
        if force or (text != self.pushed_status
                     and now - self.last_state_at >= STATE_PUSH_MS):
            self.manager.push(self.player_id, now, force=force)

    def adjust_cfg(self, cfg: dict) -> dict:
        """按当前角色承压能力注入 ``dc_cap``（离线/AI Bot 在此基线上再微调）。"""
        adjusted = dict(cfg)
        srv = self.manager.service
        try:
            adjusted["dc_cap"] = dynamic_dc_cap(
                srv.world.actor(self.player_id), self.preset, srv, srv.world)
        except Exception:
            adjusted["dc_cap"] = float(cfg.get("max_target_dc", 0))
        # 开关随 cfg 下发到全部选怪判定，避免逐个调用点改签名。
        adjusted["ignore_monster_dc"] = self.ignore_monster_dc
        return adjusted

    def on_disabled(self, reason: str) -> None:
        """停机回调钩子：在线托管无操作；离线代理用它结算报告。"""

    # ---- 主循环 ---------------------------------------------------------
    def tick(self, now: int) -> None:
        mgr = self.manager
        srv = mgr.service
        w = srv.world
        p = w.actor(self.player_id)
        if p is None or not isinstance(p, Player) or p.session is None:
            mgr.discard(self.player_id)      # 角色已离场：静默清场
            return
        if not self.active:
            return
        if getattr(p, "dead", False) or not p.alive:
            mgr.handle_death(p, self)
            return
        if self._auto_rescue_if_stuck(srv, w, p, now):
            return
        # 受击侦测：服务端有多条扣血路径（普攻/魔法/毒），不逐处打标记，
        # 用相邻 tick 的 HP 差即可覆盖；涨血（喝药/回血池）不算挨打。
        if self.last_hp_seen and p.hp < self.last_hp_seen:
            self.last_damage_at = now
        self.last_hp_seen = p.hp

        cfg = self.adjust_cfg(PRESETS[self.preset])
        # 维护与托管是两回事（用户 2026-11-26）：维护由 MaintDriver 独立
        # 驱动；托管若恰好开着，这里只让路——继续保命喝药，不打怪、
        # 不做自动补装（会和「脱下待修」抢背包槽位），也不走零进展熔断。
        if self.manager.maint_busy(self.player_id):
            self.last_progress_at = now   # 维护占用期间顺延熔断，别维护完即误停
            try:
                self._survive(srv, w, p, cfg, now)
            except Exception as e:
                print(f"[autopilot] {p.name} 维护让路异常: {type(e).__name__}: {e}")
            return
        # 熔断：长时间一点进展都没有（经验/背包/金币都不变），说明卡住 /
        # 打不到怪 / 断在奇怪状态。挖肉不涨经验但会进肉、捡钱也只动金币，
        # 都要算进展，否则新手纯挖肉赚钱 3 分钟就被误停。
        if self._tick_progress(p, now):
            return
        self._tick_combat(srv, w, p, cfg, now)

    def _tick_progress(self, p, now: int) -> bool:
        """经验/背包/金币零变化熔断。返回 True = 已停机，本 tick 结束。"""
        progress = (p.exp != self.last_exp or len(p.bag) != self.last_bag
                    or p.gold != self.last_gold)
        if progress:
            # 只有「真进展」才重置卷轴脱身次数：喝药/用卷导致的背包 -1 不算，
            # 否则一次停滞可以无限烧随机卷（用户 2026-11-29 自动解困）。
            if (p.exp > self.last_exp or p.gold > self.last_gold
                    or len(p.bag) > self.last_bag):
                self.escape_tries = 0
            self.last_exp = p.exp
            self.last_bag = len(p.bag)
            self.last_gold = p.gold
            self.last_progress_at = now
            return False
        if now - self.last_progress_at >= STUCK_MS:
            self.manager.disable(p, "长时间没有获得经验，托管已停止")
            return True
        return False

    # ---- 自动解困（用户 2026-11-29：托管无人值守，不能靠玩家手动 @解卡）----
    def _reset_navigation_after_teleport(self, p, now: int) -> None:
        """传送后清掉旧地图的寻路/目标锁，并按当前位置重置熔断快照。"""
        self.path.clear()
        self.path_key = ()
        self.plan = None
        self.target_id = 0
        self.focus_id = 0
        self.focus_until = 0
        self.loot_id = 0
        self.loot_until = 0
        self.butch_id = 0
        self.butch_until = 0
        self.blocked_steps = 0
        self.unreachable.clear()
        self.last_exp = p.exp
        self.last_bag = len(p.bag)
        self.last_gold = p.gold
        self.last_progress_at = now

    def _auto_rescue_if_stuck(self, srv, w, p, now: int) -> bool:
        """自动解困，返回 True 表示本 tick 已处理（不再做战斗决策）。

        两层兜底：

        1. **物理卡死**（地图不存在/坐标落在不可走格）：直接复用 GM @解卡
           的落点选择 + ``_rescue_online`` 传送/广播/落库链路，60 秒冷却，
           避免落点万一不合适时每分钟来回弹。
        2. **逻辑停滞**（经验/金币/背包长时间不动）：先给 90 秒自然恢复窗口，
           再用随机传送卷/地牢逃脱卷脱身，最多 2 次、间隔 30 秒。卷轴用完或
           仍无进展，才交给原 3 分钟熔断停机。

        检测按 ``RESCUE_CHECK_MS`` 节流；任何异常都吞掉并返回 False，解困
        本身绝不能把托管搞停（此前半成品调用曾导致 AttributeError）。
        """
        if not getattr(srv.config, "autopilot_rescue", 1):
            return False
        if now - self.last_rescue_check_at < RESCUE_CHECK_MS:
            return False
        self.last_rescue_check_at = now
        try:
            map_name = p.map.name if p.map is not None else ""
            reason = srv._is_stuck(map_name, p.x, p.y)
            if (reason is not None
                    and now - self.last_rescue_at >= RESCUE_COOLDOWN_MS):
                dmap, dx, dy = srv._rescue_dest(p.home_map, p.home_x, p.home_y)
                srv._rescue_online(p, dmap, dx, dy, label="[托管]")
                self.last_rescue_at = now
                self._reset_navigation_after_teleport(p, now)
                self.escape_tries = 0
                self.set_status(f"自动解困 · 传送至{dmap}", now, force=True)
                return True

            if not getattr(srv.config, "autopilot_escape_scroll", 1):
                return False
            stall = now - self.last_progress_at
            if (stall < ESCAPE_STALL_MS
                    or self.escape_tries >= ESCAPE_MAX_TRIES
                    or now - self.last_escape_at < ESCAPE_INTERVAL_MS):
                return False
            scroll = _find_escape_scroll(w, p)
            if scroll is None:
                return False
            self.last_escape_at = now
            self.escape_tries += 1
            self._reset_navigation_after_teleport(p, now)
            srv._use_item(p.session, {"type": "useItem",
                                      "makeIndex": int(scroll.get("makeIndex", 0))})
            self.set_status("自动解困 · 卷轴脱身", now, force=True)
            return True
        except Exception as e:
            print(f"[autopilot] {p.name} 自动解困异常: {type(e).__name__}: {e}")
            return False

    def _tick_combat(self, srv, w, p, cfg, now: int) -> None:
        """常规决策循环（装备维护 → 生存 → 拾取 → 战斗）。

        拾取分两层：脚下物品的顺手捡（``_pickup``，不占移动权）与主动
        走向掉落物（``_fight`` 里的 loot 锁）；后者在视野内有贴身/可打
        怪时被 ``_nearby_threat`` 冻结——杀怪优先（用户 2026-11-30 #11），
        但 ≤3 格的近处掉落豁免（用户 2026-12-01；怪逼近近战位则豁免失效）。

        独立成方法是为了让离线代理（OfflinePilot）能在补给状态下替换
        _fight 段，同时完整复用装备维护与生存逻辑。
        """
        try:
            self.acted = False
            self._ensure_equipment(srv, w, p, now)   # 武器/符损毁后自动补戴
            self._maybe_unbind(srv, w, p, now)       # 缺药时自动拆药水捆
            self._survive(srv, w, p, cfg, now)
            if not self.active:
                return
            self._taoist_support(srv, w, p, now)     # 召唤骷髅 / 幽灵盾 / 神圣战甲
            if not self.active:
                return
            self._warrior_switches(srv, w, p, now)   # 战士自动开半月弯刀
            self._pickup(srv, w, p, cfg, now)
            self._fight(srv, w, p, cfg, now)
        except Exception as e:  # 单个 pilot 出错不能拖垮 100ms tick
            print(f"[autopilot] {p.name} 异常: {type(e).__name__}: {e}")
            self.manager.disable(p, "内部错误，托管已停止")
            return
        self.set_status(self.status, now)

    # ---- 药水捆自动解包（用户 2026-11-29：在线托管要与离线挂机一致）----
    def _warrior_switches(self, srv, w, p, now: int) -> None:
        """战士半月弯刀按需开关（用户 2026-12-08 自动开启 → 2026-12-13 #16 改为按需）。

        开关本身不扣 MP（原版 ClientSpellXY case 分支，ObjBase.pas:9423-9441），
        每刀挥击扣蓝在近战结算 ``_wide_hit_mp_gate`` 里按原版收取；蓝耗尽时
        挥刀自动降级普通攻击，不需要托管额外喝蓝。动作走既有 ``_cast_magic``
        handler（本文件头注释：所有动作不绕过既有门禁）。

        #16 口径：≤2 格（``WIDE_NEIGHBOR_DIST``）敌对活怪 **≥2 只才开**，
        **≤1 只就关**（同一 magicId 再发即 toggle 关闭）——1 对 1 时半月扫不到
        第二只，常驻开启等于每刀白扣 3 点蓝。切换有 ``WIDE_TOGGLE_INTERVAL_MS``
        冷却，开关动作占用本 tick（``self.acted``）。
        """
        if p.job != 0 or 25 not in p.skills or p.map is None:
            return
        # 用户 2026-12-13 #16：半月从「学了就常驻开」改为按需开关。
        # 敌对活怪口径与 _close_combat 一致（alive、master_id<0，召唤物不算）。
        close = self.count_close_monsters(w, p, WIDE_NEIGHBOR_DIST)
        if close >= 2 and not p.wide_hit_on:
            want = True                      # 身边 ≥2 只：开半月一刀扫多只，值
        elif close <= 1 and p.wide_hit_on:
            want = False                     # 只剩 1 只（或没怪）：关掉省蓝
        else:
            return
        if now - self.last_wide_toggle_at < WIDE_TOGGLE_INTERVAL_MS:
            return                           # 2s 切换冷却：边界抖动不反复开关
        self.last_wide_toggle_at = now
        self.acted = True                    # 开关动作占本 tick，避免同拍再出手
        srv._cast_magic(p.session, {"type": "castMagic", "magicId": 25})
        self.set_status("半月弯刀 · 开" if want else "半月弯刀 · 关", now)

    @staticmethod
    def count_close_monsters(w, p, dist: int) -> int:
        """距玩家 ≤dist 格的敌对活怪数量（用户 2026-12-13 #16）。

        敌对口径同 ``_close_combat``：``Monster``、``alive``、``master_id < 0``
        （召唤物不算——宝宝贴着主人是常态）。
        """
        n = 0
        for a in w.nearby(p.map, p.x, p.y, dist):
            if isinstance(a, Monster) and a.alive and a.master_id < 0:
                n += 1
        return n

    def _maybe_unbind(self, srv, w, p, now: int) -> bool:
        """**同类散药喝空**且该资源确有缺口时，才拆对应类型的药捆（StdMode31 → 6 瓶）。

        用户 2026-11-29「解捆必须保守」：原先按职业保留线（战士红<20 等）
        判缺药，背包还剩十几瓶散药就拆捆，1 格换 6 格迅速撑爆背包；
        但「任一散药在手就不拆」（旧 has_drinkable_potion）矫枉过正——
        法师攥着散装红药、蓝只剩捆时永远拆不了（用户 2026-11-30 #12）。
        现与离线共用 ``afk.unbind_need`` + ``unbind_candidate(need=...)``：
        红蓝各自独立触发，同类散药（含双回药）为 0 且 hp/mp 未满才拆。
        UnbindList 目标仍须是药水，满包跳过。
        """
        if not getattr(srv.config, "autopilot_unbind", 1):
            return False
        if now - self.last_unbind_at < UNBIND_INTERVAL_MS:
            return False
        if len(p.bag) + 5 > BAG_SIZE:
            return False
        from .afk import unbind_candidate, unbind_need
        need = unbind_need(w, p)
        if not need:
            return False
        cand = unbind_candidate(w, p, need=need)
        if cand is None:
            return False
        self.last_unbind_at = now
        srv._use_item(p.session, {"type": "useItem",
                                  "makeIndex": int(cand.get("makeIndex", 0))})
        self.set_status("药水解捆", now)
        return True

    # ---- 生存：喝药 / 血线 / 背包满 ------------------------------------
    def _survive(self, srv, w, p, cfg, now: int) -> None:
        max_hp = max(1, p.max_hp)
        # stdMode 0 的普通药水是「回血池」，不是即时加血，必须算进有效血量，
        # 否则会在回血生效前连喝、把药一次耗光。
        pool = int(getattr(p, "inc_health", 0) or 0)
        ratio = (p.hp + pool) / max_hp
        potion = _find_potion(w, p)
        if ratio <= cfg["retreat_hp"] and potion is None:
            # 没药的道士还能靠治愈术自救（有蓝就不停机，治愈冷却中才熔断）
            if not self._taoist_heal(srv, w, p, now):
                self._on_danger_no_potion(srv, w, p, now)
            return
        if ratio <= cfg["potion_hp"]:
            # 道士优先治愈术回血（Magic.pas:301-317：不吃符、目标为空默认
            # 自己）；没学 / 没蓝 / 冷却中 → 喝药兜底（药效即时，保命优先）。
            if self._taoist_heal(srv, w, p, now):
                return
            if (potion is not None
                    and now - self.last_potion_at >= POTION_INTERVAL_MS
                    and now_ms() - getattr(p, "last_use_item_at", 0) >= 300):
                self.last_potion_at = now
                srv._use_item(p.session, {"type": "useItem",
                                          "makeIndex": int(potion.get("makeIndex", 0))})
                self.set_status("喝药中", now)
        # 法师没有治愈术，蓝见底就只能站桩挨打；道士没蓝则治愈/火符全哑
        # （用户 2026-11-26：施法没蓝就要补蓝药）；战士会半月/烈火后每刀
        # 耗蓝（用户 2026-12-08）。喝蓝改为「空蓝才喝」：
        # 当前蓝量（含 inc_spell 回蓝池）连最便宜的一招都放不出来时才补，
        # 不再按固定蓝线 35% 一掉就灌（用户 2026-11-18 反馈太激进）。
        need = _min_spell_cost(w, p)
        if need is not None:
            available = p.mp + int(getattr(p, "inc_spell", 0) or 0)
            if available < need:
                mana = _find_mana_potion(w, p)
                if (mana is not None
                        and now - self.last_mp_potion_at >= POTION_INTERVAL_MS
                        and now_ms() - getattr(p, "last_use_item_at", 0) >= 300):
                    self.last_mp_potion_at = now
                    srv._use_item(p.session, {"type": "useItem",
                                              "makeIndex": int(mana.get("makeIndex", 0))})
                    self.set_status("补充魔法值", now)
        # 背包压力：满包不再直接回城停机。先停挖肉（肉占格、金币不占），
        # 再按品质从差到好丢弃多余的肉，保住「挖肉赚钱」又避免打一会就回城。
        # 实在塞满（全是装备/药水等非肉物品）才退回原行为：回城并停机。
        if len(p.bag) >= BAG_SIZE - BUTCH_BAG_RESERVE or self.cleaning_meat:
            self._clean_meat(srv, w, p, now)
        if len(p.bag) >= BAG_SIZE:
            self._on_bag_full(srv, w, p, now)
            return

    # ---- 熔断钩子（在线托管默认停机；离线代理覆写为补给闭环）----------
    def _on_danger_no_potion(self, srv, w, p, now: int) -> None:
        """血线危险且无药可喝、又无法治愈 —— 有回城卷先保命回城再停机。

        用户 2026-11-18 要求：「快死了要回城（如果有回城券）」。回城后
        托管停止，避免角色在城里又自动跑回危险地图反复送死；玩家补药后
        重新按 P 即可。没券时维持旧行为（直接停机）。
        """
        scroll = _find_town_scroll(w, p)
        if scroll is not None and p.map is not None:
            srv._use_item(p.session, {"type": "useItem",
                                      "makeIndex": int(scroll.get("makeIndex", 0))})
            self.set_status("血量过低 · 回城保命", now, force=True)
            self.manager.disable(p, "血量过低，已用回城卷回城保命；补药后再开启托管")
            return
        self.manager.disable(p, "血量过低且没有药水，托管已停止")

    def _on_bag_full(self, srv, w, p, now: int) -> None:
        """背包完全填满 —— 默认**不停机**：暂停拾取继续打怪（金币不占格照捡）；
        ``autopilot.bagFullStop=1`` 保留旧行为（回城卷回城后停机）。

        用户 2026-11-18 反馈：沃玛森林爆一堆装备就把托管停了，再按 P 还停
        （满包→拾取→再满→再停的循环）。拾取循环本来就跳过非金币物品
        （_pickup / _choose_loot 的 BAG_SIZE 检查），所以只要不停机就是
        稳定的「满包打怪」状态，不需要回城。
        离线代理（OfflinePilot）补给关闭的 v1 回退仍固定停机（bag_full_stop_
        override=1）——没有补给闭环，满包继续打只会原地站桩。"""
        stop = self.bag_full_stop_override
        if stop is None:
            stop = int(getattr(srv.config, "autopilot_bag_full_stop", 0))
        if stop:
            scroll = _find_town_scroll(w, p)
            if scroll is not None:
                srv._use_item(p.session, {"type": "useItem",
                                          "makeIndex": int(scroll.get("makeIndex", 0))})
                self.manager.disable(p, "背包已满，已用回城卷回城；补给后再开启托管")
            else:
                self.manager.disable(p, "背包已满且没有回城卷，请清理背包")
            return
        self.set_status("背包已满 · 停止拾取继续打怪", now)

    # ---- 背包整理：挖肉限流 + 丢最差品质的肉 --------------------------
    def _clean_meat(self, srv, w, p, now: int) -> None:
        """背包吃紧时丢掉品质最低的肉，保住最值钱的 MEAT_KEEP 份。

        肉的耐久即 ``m_nMeatQuality``（service.py:_butch 写入，卖价正比于品质，
        handlers_npc._user_item_price 的 StdMode 40 分支），所以「丢最差的、
        留最好的」既不亏经济，又能腾出格子继续挖/捡。走既有 ``_drop``
        handler（和手动丢弃同一条协议，不绕过校验）；一次只丢一件、间隔
        2s，避免 100ms tick 内把背包瞬间清空或刷屏。
        """
        if not self._butch_enabled(p) or now - self.last_clean_at < CLEAN_INTERVAL_MS:
            return
        meats = []
        for it in p.bag:
            t = _template(w, it)
            if t is not None and t.stdMode == 40:       # StdMode 40 = 肉/鸡肉
                meats.append((int(it.get("durability", 0) or 0), it))
        if len(meats) <= MEAT_KEEP:
            self.cleaning_meat = False
            return
        self.cleaning_meat = True
        meats.sort(key=lambda pair: pair[0])             # 品质差的排前
        worst = meats[0][1]
        self.last_clean_at = now
        srv._drop(p.session, {"type": "drop",
                              "makeIndex": int(worst.get("makeIndex", 0))})
        self.set_status("整理背包 · 丢弃低品质肉", now)

    def _butch_enabled(self, p) -> bool:
        """挖肉总开关：用户「不挖肉」勾选优先，再看预设、背包余量。"""
        return (not self.no_butch and bool(PRESETS[self.preset].get("butch"))
                and len(p.bag) < BAG_SIZE)

    # ---- 装备维护：武器/护身符损毁后从背包自动补戴 --------------------
    def _ensure_equipment(self, srv, w, p, now: int) -> None:
        """耐久归零的槽位自动从背包找同类补上，走 ``takeOnItem`` handler。

        原版 ``do_damage_weapon`` / ``_use_amulet`` 把耐久耗尽直接清槽， Clearing
        后玩家得手动从背包穿。托管期间无人值守，这里按「可用 + 耐久最高」
        自动补戴：

        * 武器槽（U_WEAPON，StdMode 5/6）—— 坏一把换下一把；
        * 护身符/毒粉槽（U_BUJUK 与 U_ARMRINGL，StdMode 25）—— 施法前补符，
          避免灵魂火符因为「没符在身上」一直回落近战。
        ``_take_on_slot`` 内部仍会校验槽位/等级/重量/回收旧装备，这里只做
        候选筛选，不绕过任何规则。检查按秒节流，不占满 100ms tick。
        """
        if now - self.last_equip_at < EQUIP_CHECK_INTERVAL_MS:
            return
        self.last_equip_at = now
        if p.equipment[U_WEAPON] is None:
            cand = _best_wearable(w, p, U_WEAPON, lambda t: t.stdMode in (5, 6))
            if cand is not None:
                srv._take_on_item(p.session, {
                    "type": "takeOnItem", "slot": U_WEAPON,
                    "makeIndex": int(cand.get("makeIndex", 0))})
                self.set_status("武器损毁 · 自动换装", now)
        self._ensure_amulet(srv, w, p, now)

    def _ensure_amulet(self, srv, w, p, now: int) -> None:
        """护身符（kind=1，Shape=5）/ 毒粉（kind=2，Shape<=2）即时补戴。

        原版 CheckAmulet 只认 U_BUJUK / U_ARMRINGL 两个槽，故只往这两处放。
        ``_taoist_fire`` 施法前也会调它，避免刚用完一张符就回落近战。
        """
        for kind, accept in ((1, lambda t: t.shape == 5),
                             (2, lambda t: t.shape <= 2)):
            if srv._find_amulet(p, kind, 1) is not None:
                continue
            for slot in (U_BUJUK, U_ARMRINGL):
                # 只补空槽：已在戴的槽不能覆盖，否则毒粉会把护身符顶回背包
                # （两者都属 StdMode 25、两槽都能放），越补越乱。
                if p.equipment[slot] is not None:
                    continue
                cand = _best_wearable(w, p, slot,
                                      lambda t, a=accept: t.stdMode == 25 and a(t))
                if cand is not None:
                    srv._take_on_item(p.session, {
                        "type": "takeOnItem", "slot": slot,
                        "makeIndex": int(cand.get("makeIndex", 0))})
                    self.set_status("符药耗尽 · 自动补充", now)
                    break

    # ---- 拾取：只捡值钱/有用的，垃圾留在地上 ---------------------------
    def _pickup(self, srv, w, p, cfg, now: int) -> None:
        if now - self.last_pickup_at < PICKUP_INTERVAL_MS:
            return
        for gi in list(w.ground_items.values()):
            # 原版 ClientPickUpItem（ObjBase.pas:1696）必须站在物品格上才能捡
            if gi.map is not p.map or (p.x, p.y) != (gi.x, gi.y):
                continue
            if not _want_pickup(w, gi, cfg):
                continue
            if not w._can_pick_owner(p, gi):
                continue        # 别人的掉落（2 分钟归属内），别反复尝试
            if not gi.is_gold() and len(p.bag) >= BAG_SIZE:
                continue
            self.last_pickup_at = now
            srv._pickup(p.session, {"type": "pickup", "itemId": gi.id})
            if gi.id == self.loot_id:      # 捡完立刻释放拾取目标锁
                self.loot_id = 0
                self.loot_until = 0
                self.loot_hist.clear()     # 目标已达成，绕障轨迹作废（#18）
                self.loot_hist_id = 0
            self.set_status("拾取中", now)
            return

    def _spell_ready(self, t, now: int) -> bool:
        """原版客户端施法输入节拍：500ms(ClientConf.wSpellTime) + 200ms 硬直
        + 技能自身 Delay（MirClient/ClMain.pas:2040/2421-2428）。

        服务端 ``_cast_magic`` 只查技能表 Delay（项目里已是毫秒），那是
        原版 M2 的口径；客户端那层 500+200 的输入节流原本由真人点击
        天然满足，托管代发必须自己补，间隔取两者较大值。"""
        client_beat = SPELL_INPUT_BASE_MS + t.delay / 10
        return now - self.last_cast_at >= max(t.delay, client_beat)

    def _taoist_heal(self, srv, w, p, now: int) -> bool:
        """道士治愈术回血（原版 SKILL_HEALLING，Magic.pas:301-317）：
        目标为空默认施给自己、**不吃护身符**。返回 False = 当前不可施
        （非道士 / 没学 / 没蓝 / 冷却中），调用方回落喝药。
        MP 不足提示会刷屏，必须先自查（冷却拦截 :986 是静默的）。"""
        if p.job != 2 or 2 not in p.skills:
            return False
        t = w.magic_templates.get(2)
        if t is None:
            return False
        if now_ms() - p.skill_cooldown.get(2, 0) < t.delay:
            return False
        if p.mp < spell_cost(t, skill_level(p, 2)):
            return False
        if self._step_busy(now):
            return False                 # 上一步没落地：本 tick 回落喝药/下拍再放
        exp_before = p.exp
        srv._cast_magic(p.session, {"type": "castMagic", "magicId": 2,
                                    "targetId": 0, "targetX": p.x,
                                    "targetY": p.y})
        self.acted = True            # 一个 tick 一个主动动作（原版节拍）
        self.last_cast_at = now      # 治愈术也占客户端施法节拍，别紧接火符
        self.last_cast_beat = max(t.delay, int(SPELL_INPUT_BASE_MS + t.delay / 10))
        self.set_status("治愈术中", now)
        if p.exp != exp_before:
            self.last_exp = p.exp
            self.last_progress_at = now
        return True

    def _cast_support(self, srv, p, t, magic_id: int, now: int, label: str) -> bool:
        """代发自身/宝宝增益技能，统一占一个 tick 与原版施法节拍。"""
        srv._cast_magic(p.session, {"type": "castMagic", "magicId": magic_id,
                                    "targetId": 0, "targetX": p.x, "targetY": p.y})
        self.acted = True
        self.last_cast_at = now
        self.last_cast_beat = max(t.delay, int(SPELL_INPUT_BASE_MS + t.delay / 10))
        self.set_status(label, now)
        return True

    def _taoist_support(self, srv, w, p, now: int) -> bool:
        """道士自动召唤骷髅 + 幽灵盾/神圣战甲（用户 2026-11-29）。

        都是「不打架时顺手放」的辅助：治愈/喝药在 ``_survive`` 里先行，
        本方法只在还空着一个动作时出手；每个 tick 最多放一招，复用
        ``_spell_ready`` 的客户端输入节拍与服务端技能 CD 双重节流。
        没学 / 没蓝 / 没符 / 冷却中一律静默跳过，绝不刷「魔法值不足」。
        """
        if p.job != 2 or self.acted:
            return False
        if not getattr(srv.config, "autopilot_taoist_support", 1):
            return False
        if now - self.last_support_at < SUPPORT_CHECK_MS:
            return False
        self.last_support_at = now
        if self._step_busy(now):
            return False
        stamp = now_ms()
        # 1) 召唤骷髅：任意存活宝宝（含诱惑之光抓的怪）都不再重复召唤。
        #    原版 MakeSlave 在宝宝活着时也会先消耗符再返回 False，务必自查。
        if TAOIST_SUMMON_SKILL in p.skills \
                and now - self.last_summon_at >= SUMMON_RETRY_MS:
            t = w.magic_templates.get(TAOIST_SUMMON_SKILL)
            if (t is not None
                    and stamp - p.skill_cooldown.get(TAOIST_SUMMON_SKILL, 0) >= t.delay
                    and self._spell_ready(t, now)
                    and p.mp >= spell_cost(t, skill_level(p, TAOIST_SUMMON_SKILL))
                    and srv._find_amulet(p, 1, 1) is not None
                    and not any((a := w.actor(sid)) is not None and a.alive
                                for sid in p.summon_ids)):
                self.last_summon_at = now
                return self._cast_support(srv, p, t, TAOIST_SUMMON_SKILL, now,
                                          "召唤骷髅")
        # 2) 防御类 buff：幽灵盾(魔防) / 神圣战甲术(物防)，各自独立计时，
        #    临近到期才续。原版两个 STATE 并存（ObjBase.pas:4811-4819）。
        for magic_id in TAOIST_BUFF_SKILLS:
            if magic_id not in p.skills:
                continue
            t = w.magic_templates.get(magic_id)
            if t is None:
                continue
            until_attr = ("mac_buff_until" if magic_id == 14 else "ac_buff_until")
            if getattr(p, until_attr) - stamp >= BUFF_REFRESH_MS:
                continue
            if stamp - p.skill_cooldown.get(magic_id, 0) < t.delay:
                continue
            if not self._spell_ready(t, now):
                continue
            if p.mp < spell_cost(t, skill_level(p, magic_id)):
                continue
            if srv._find_amulet(p, 1, 1) is None:
                continue
            return self._cast_support(srv, p, t, magic_id, now, f"{t.name} · 自我强化")
        return False

    def _taoist_fire(self, srv, w, p, target, now: int) -> bool:
        """道士远程灵魂火符（原版 SKILL_FIRECHARM？13，每次 1 张符）。

        返回 True = 本 tick 已被远程攻击占用（已施放 / 冷却中保持站位）；
        False = 不可用（非道士 / 没学 / 没蓝 / 没符），调用方回落近战。
        冷却自查按真实时钟与 ``_cast_magic`` 首行拦截（:986，静默）同源。"""
        if p.job != 2 or 13 not in p.skills:
            return False
        t = w.magic_templates.get(13)
        if t is None:
            return False
        if now_ms() - p.skill_cooldown.get(13, 0) < t.delay:
            self.set_status(f"打怪中 · {target.name}", now)
            return True
        if not self._spell_ready(t, now):
            self.set_status(f"施法间隔 · {target.name}", now)
            return True
        if p.mp < spell_cost(t, skill_level(p, 13)):
            return False
        if _magic_los_blocked(srv, p, target):
            # 火符与火球同源（原版 Magic.pas:859 也走 MagCanHitTarget）：
            # 视线被挡就拉黑目标回落近战，别把符打在树上。
            self.unreachable[target.id] = now + 3000
            self.set_status(f"视线受阻 · {target.name}", now)
            return False
        if srv._find_amulet(p, 1, 1) is None:
            # 符用光了：先即时从背包补一张（同一 tick 内生效，避免空放一次
            # 火符后被判定「没符」白回落近战）；补不到才回落近战。
            self._ensure_amulet(srv, w, p, now)
            if srv._find_amulet(p, 1, 1) is None:
                return False
        if self._step_busy(now):
            self.set_status(f"火符 · {target.name}", now)
            return True                  # 上一步没落地：保持远程意图，下一拍再放
        srv._cast_magic(p.session, {"type": "castMagic", "magicId": 13,
                                    "targetId": target.id,
                                    "targetX": target.x, "targetY": target.y})
        self.last_attack_at = now
        self.last_cast_at = now
        self.last_cast_beat = max(t.delay, int(SPELL_INPUT_BASE_MS + t.delay / 10))
        self.set_status(f"火符 · {target.name}", now)
        return True

    def _mage_fire(self, srv, w, p, target, now: int) -> bool:
        """法师远程单体输出：已学 + 有蓝 + 冷却好的最高优先级技能。

        返回 True = 本 tick 已被远程施法占用（含冷却中保持站位）；
        False = 一招都放不出（没学 / 没蓝），调用方**不再贴身砍怪**——
        法师物理攻击极低，近战等于送死，改为等回蓝 / 走近至射程。

        ``_cast_magic`` 会再次校验 MP、冷却、8 格半径（Magic.pas:266），
        这里自查只是为了避免刷「魔法值不足」提示和空耗一个 tick。
        """
        if p.job != 1 or not target.alive:
            return False
        stamp = now_ms()
        for magic_id in MAGE_ATTACK_SKILLS:
            if magic_id not in p.skills:
                continue
            t = w.magic_templates.get(magic_id)
            if t is None:
                continue
            if stamp - p.skill_cooldown.get(magic_id, 0) < t.delay:
                self.set_status(f"打怪中 · {target.name}", now)
                return True             # 技能冷却中保持站位，不贴身
            if not self._spell_ready(t, now):
                self.set_status(f"施法间隔 · {target.name}", now)
                return True             # 客户端节拍未到：不连发，也别贴身
            if p.mp < spell_cost(t, skill_level(p, magic_id)):
                continue                # 这招没蓝，试下一招
            if magic_id in (1, 5) and _magic_los_blocked(srv, p, target):
                # 原版 MagCanHitTarget 会拦下的场景：目标躲在树/高墙后，
                # 朝它放火球只会打在树上（用户 2026-11-18 反馈）。拉黑目标
                # 3 秒换一只/走近绕开，不再对着障碍白放。
                self.unreachable[target.id] = now + 3000
                self.set_status(f"视线受阻 · {target.name}", now)
                return False
            if self._step_busy(now):
                self.set_status(f"{t.name} · {target.name}", now)
                return True             # 上一步没落地：保持站位意图，下一拍再放
            srv._cast_magic(p.session, {"type": "castMagic",
                                        "magicId": magic_id, "targetId": target.id,
                                        "targetX": target.x, "targetY": target.y})
            self.last_attack_at = now
            self.last_cast_at = now
            self.last_cast_beat = max(t.delay, int(SPELL_INPUT_BASE_MS + t.delay / 10))
            self.set_status(f"{t.name} · {target.name}", now)
            return True
        return False

    def _kite_worthy(self, w, target) -> bool:
        """是否值得为这只怪放风筝。弱鸡（鸡/鹿/稻草人）一发就秒，后退纯
        浪费输出；只有攻击够疼或血够厚的怪贴身才有走位价值。
        判定只读模板字段（maxDc/hp），不估算技能伤害，稳定可预期。

        追加（用户 2026-11-25「法师被怪物近身要学会风筝」）：怪**正在锁定
        攻击我**（target_id == 自己）时一律撤——强怪阈值（maxDc≥12/hp≥200）
        是按骷髅洞/僵尸洞数值拍的，沃玛/祖玛系杂兵够不着阈值但群殴法师
        照样掉血，挨打本身就证明「不该站桩」，不再等模板数值达标。"""
        if int(getattr(target, "target_id", -1)) == self.player_id:
            return True
        t = target.template
        if t is None:
            return False
        return int(getattr(t, "maxDc", 0) or 0) >= KITE_STRONG_MAXDC \
            or int(getattr(t, "hp", 0) or 0) >= KITE_STRONG_HP

    def _kite_step(self, srv, w, p, target, now: int) -> bool:
        """被强怪贴身时**跑步**后撤一步，拉开到 KITE_SAFE_DIST 再恢复施法。

        跑一步仍只走一格（``world.try_move`` 对 run 只改回血/回蓝消耗），
        快的是节拍（540→360ms），与没蓝偷跑 ``_flee_step`` 同款模式；
        拉开判定按格数收敛（每步恰好 +1 格距离），不会过冲抖动。

        返回 True = 本 tick 已被走位占用（含「该走但还在硬直/走位节拍未到」
        的等待），调用方不要再施法；False = 已拉开到安全距离 / 无路可退，
        回落正常施法。方向从 8 邻格挑「可走且离怪更远」的最佳一格；若所有
        方向都拉不开（墙角被堵），放弃走位硬扛，绝不原地抖动。
        """
        dist = p.distance_to(target)
        if dist >= KITE_SAFE_DIST:
            self.kite_until = 0
            self.kite_target_id = 0
            return False
        # 走位目标锁：期限内持续为这只怪拉开，避免怪晃一下就换目标来回横跳。
        if self.kite_target_id != target.id and now < self.kite_until:
            return False
        # 施法/出刀硬直期不能移动（对齐原版 ActionLock）；但保留走位意图，
        # 下一 tick 硬直落地再撤。设置状态方便玩家看懂「为何Stand住」。
        if self._action_busy(p, now):
            self.set_status("放风筝 · 等待动作落地", now)
            return True
        if now - self.last_move_at < KITE_STEP_MS:
            return True                      # 走位节拍未到，保持占位不施法
        gm = p.map
        if gm is None or now_ms() - getattr(p, "map_change_at", 0) < 350:
            return True
        # 挑离怪最远的可走邻格；同距离时偏好不超出射程、且与上次方向一致。
        best_dir, best_dist = -1, dist
        for d in range(8):
            dx, dy = direction_delta(d)
            nx, ny = p.x + dx, p.y + dy
            if not _walkable(gm, nx, ny):
                continue
            nd = max(abs(nx - target.x), abs(ny - target.y))
            if nd > best_dist:
                best_dir, best_dist = d, nd
        if best_dir < 0:
            # 被墙角堵死，拉不开：放弃走位，回落施法（站桩硬扛好过原地抖）
            self.kite_until = 0
            self.kite_target_id = 0
            return False
        self.kite_target_id = target.id
        self.kite_until = now + 6_000
        self.last_move_at = now
        self.last_move_dur = KITE_STEP_MS
        srv._move(p.session, {"type": "move", "dir": best_dir, "run": True})
        self.set_status(f"放风筝 · 跑开拉开到 {KITE_SAFE_DIST} 格", now)
        return True

    def _flee_threat(self, w, p, now: int, cfg: dict | None = None):
        """回蓝期找要躲的怪：锁定玩家的（或刚让咱掉血的）最近一只。

        只看 ``Monster.target_id``（服务端 _acquire_target 每 600ms 刷新），
        避免用「HP 比上 tick 低」误判中毒/回血池结算；掉血记忆仅作兜底。
        避让口径同 ``_name_avoided``：勾选「无视保护」后 Boss 也算威胁（连它
        都要躲），但守卫/练功师仍忽略不计。``cfg`` 省略（测试/内部直接调）
        = 开关关闭的原语义（按 ``AVOID_NAMES`` 全跳过）。
        """
        if cfg is None:
            cfg = {}
        gm = p.map
        if gm is None:
            return None
        best, best_d = None, 10 ** 9
        for a in gm.actors.values():
            if not isinstance(a, Monster) or not a.alive or a.master_id >= 0:
                continue
            if _name_avoided(cfg, a.name):
                continue
            d = p.distance_to(a)
            if d > FLEE_TRIGGER_DIST or d >= best_d:
                continue
            if a.target_id == p.id or (now - self.last_damage_at < FLEE_HURT_MEMORY_MS
                                       and d <= KITE_TRIGGER_DIST):
                best, best_d = a, d
        return best

    def _flee_step(self, srv, w, p, target, now: int) -> bool:
        """法师没蓝时偷跑：往离怪最远的可走邻格跑，拉开到安全距离再停。

        返回 True = 本 tick 已用于走位；False = 无需/无法后撤，调用方照常
        等回蓝。与放风筝一样受原版动作锁约束（刚施完法要等落地才能走）。
        """
        gm = p.map
        if gm is None:
            return False
        dist = p.distance_to(target)
        if dist >= FLEE_SAFE_DIST:
            self.flee_target_id = 0
            self.flee_until = 0
            return False
        if self.flee_target_id != target.id and now < self.flee_until:
            return False                    # 正在躲另一只，别来回横跳
        if self._action_busy(p, now):
            self.set_status("偷跑 · 等待动作落地", now)
            return True
        if now - self.last_move_at < RUN_INTERVAL_MS:
            return True                     # 跑动节拍未到
        if now_ms() - getattr(p, "map_change_at", 0) < 350:
            return True
        best_dir, best_dist = -1, dist
        for d in range(8):
            dx, dy = direction_delta(d)
            nx, ny = p.x + dx, p.y + dy
            if not _walkable(gm, nx, ny):
                continue
            nd = max(abs(nx - target.x), abs(ny - target.y))
            if nd > best_dist:
                best_dir, best_dist = d, nd
        if best_dir < 0:
            # 墙角堵死：不原地抖动，站桩等回蓝（或被打死，交给死亡复活流程）
            self.flee_target_id = 0
            self.flee_until = 0
            return False
        self.flee_target_id = target.id
        self.flee_until = now + FLEE_LOCK_MS
        self.last_move_at = now
        self.last_move_dur = RUN_INTERVAL_MS
        srv._move(p.session, {"type": "move", "dir": best_dir, "run": True})
        self.set_status(f"偷跑 · 躲开 {target.name}", now)
        return True

    # ---- 目标决策：掉落物 → 选怪 → 寻路 → 攻击 --------------------------
    def _fight(self, srv, w, p, cfg, now: int) -> None:
        if self.acted:               # 治愈术等生存动作已占用本 tick
            return
        # 过期黑名单清理：怪会走动，不可达不能永久拉黑。
        for tid, expire in list(self.unreachable.items()):
            if expire <= now:
                del self.unreachable[tid]

        # 杀怪优先（用户 2026-11-30 #11）：视野内有贴身/能打的怪时冻结
        # 主动拾取（不设/不续 loot 锁），先清怪；清完后拾取自然恢复。
        # 例外（用户 2026-12-01）：怪还远、掉落就在 ≤3 格内时先顺路捡——
        # 但怪已逼近到近战位（_close_combat）则豁免失效，绝不中断战斗。
        threat = self._nearby_threat(w, p, cfg, now)
        loot = None
        if threat:
            if not self._close_combat(w, p, now):
                loot = self._near_loot(w, p, cfg, now)
        else:
            loot = self._choose_loot(w, p, cfg, now)
        if loot is not None:
            d = max(abs(p.x - loot.x), abs(p.y - loot.y))
            if d == 0:                       # 同格才能捡（原版 GetItem 自身坐标）
                self.set_status("拾取中", now)   # _pickup 本 tick 已跑过
                return
            label = "金币" if loot.is_gold() else "物品"
            # 关键：本 tick 的移动权已被「走向拾取物」占用，必须 return。
            # 走（540ms）与跑（360ms）共用 last_move_at 节拍，若继续往下
            # 走到选怪逻辑再 _step_to 一次，怪步总能在拾取两步之间插进来
            # ——玩家在物品格 1~2 格外来回掉头，永远踩不上物品格（实测
            # 震荡复现）。仅当 _step_to 放弃目标（False=已拉黑释放）才
            # 接着选怪，避免空耗一拍。
            if self._step_to(srv, w, p, loot.x, loot.y,
                             ("loot", loot.id), f"捡{label}", now, exact=True):
                return

        route = route_for(p.level)
        target = self._choose_target(w, p, cfg, route, now)
        if target is None:
            # 视野内没有可打的怪 → 空档期挖肉（新角色金币主要来源：鸡/鹿/羊/
            # 狼都是可挖动物，肉卖给商店换钱）。原版 Alt+左键 CM_BUTCH，
            # 距离 ≤2 就能挖（ObjBase.pas:17470），不必站上尸体格。
            if self._butch_corpses(srv, w, p, cfg, now):
                return
            far = self._nearest_monster(w, p, cfg, now, route)
            if far is None:
                self.set_status("附近没有可打的怪 · 等待刷新", now)
                return
            target = far
        self.target_id = target.id
        # 只对已掉血的怪上补刀锁：第一刀打出的那一拍还是满血，下一 tick
        # 掉血后才锁定；满血怪打不死也不会被锁住不放。
        if target.hp < target.max_hp:
            self.focus_id = target.id
            self.focus_until = now + FINISH_FOCUS_MS
        dist = p.distance_to(target)
        # 法师远程（Magic.pas:266 施法半径 8 格）：进射程优先法术，没蓝/没学
        # 不贴身砍（法师物理输出极低），原地等回蓝；超射程照常走近。
        if p.job == 1:
            # 空蓝站桩挨打是新手最容易被骂的场景（用户 2026-11-18 反馈）：
            # 没蓝可放时不朝怪走、也不原地等死，被盯上就偷跑到射程外等回蓝。
            # 有蓝能打时仍走原逻辑（贴身强怪放风筝，其余正常输出）。
            if not _mage_can_cast(w, p):
                threat = self._flee_threat(w, p, now, cfg)
                if threat is not None and self._flee_step(srv, w, p, threat, now):
                    return
            if dist <= 8:
                # 被强怪贴身：先拉开距离再施法（法师脆皮，站着硬扛会很快死）。
                # 硬直期动作锁会挡住走位，此时不施法也不动，等动作落地那一拍
                # 再撤——否则刚施完法就想跑，原版动作锁不允许（上一轮对齐项）。
                # 一旦进入放风筝（kite_target_id 锁未过期）就持续撤到 4 格，
                # 不能怪刚被拉开到 3 格就停手，否则永远贴着射程边缘挨打。
                kiting = (self.kite_target_id == target.id
                          and now < self.kite_until)
                if kiting or (dist <= KITE_TRIGGER_DIST
                              and self._kite_worthy(w, target)):
                    if self._kite_step(srv, w, p, target, now):
                        return
                if self._mage_fire(srv, w, p, target, now):
                    return
                self.set_status("法力不足 · 等待回蓝", now)
                return
            self._step_to(srv, w, p, target.x, target.y,
                          ("monster", target.id), f"前往 {target.name}", now)
            return
        # 道士远程：施法半径 8 格内（Magic.pas:266）优先灵魂火符，
        # 没符/没蓝/没学 → 近战兜底；超射程先走近，进入射程即转远程。
        if dist <= 8 and self._taoist_fire(srv, w, p, target, now):
            return
        if dist <= 1:
            if self._step_busy(now):
                self.set_status(f"打怪中 · {target.name}", now)   # 上一步还没落地
            elif now - self.last_attack_at >= attack_interval_ms(p.level):
                self.last_attack_at = now
                srv._attack(p.session, {"type": "attack", "targetId": target.id})
                self.set_status(f"打怪中 · {target.name}", now)
            elif now - self.last_attack_at < 200:
                self.set_status(f"打怪中 · {target.name}", now)
        else:
            # 战士怪堆边缘等待（用户 2026-12-13 #16）：怪太多时不直钻人堆，
            # 先站到距目标 CROWD_WAIT_DIST 格的边缘，等怪主动锁我上门再打。
            # 返回 True = 本 tick 已由走位/等待占用，不再执行直钻。
            if self._crowd_wait_step(srv, w, p, target, now):
                return
            self._step_to(srv, w, p, target.x, target.y,
                          ("monster", target.id), f"前往 {target.name}", now)

    def _crowd_wait_step(self, srv, w, p, target, now: int) -> bool:
        """近战怪堆边缘等待（用户 2026-12-13 #16，仅战士 job==0）。

        触发：目标 ``CROWD_SCAN_DIST`` 格内敌对活怪 ≥ ``CROWD_TRIGGER_COUNT`` 只
        （用户「不要一股脑往怪堆里钻，可以靠近后等它们来攻击」）。

        行为：距目标 > ``CROWD_WAIT_DIST`` 时用既有 ``_step_to`` 逼近到边缘即停
        （每拍一步，切比雪夫距离单调 -1，不会过冲贴身）；已在边缘就站着等怪上门
        ——怪 AI 索敌会自然逼近，贴到 ≤1 格后由 ``_fight`` 的原出手分支打。

        防死等：等待 ``CROWD_WAIT_TIMEOUT_MS`` 内没有任何怪逼近到
        ``CLOSE_FIGHT_DIST``（目标可能是被动怪），就放弃**这个目标**的等待、回退
        原直钻逻辑，直到目标 id 变化（``crowd_wait_until = 0`` 即「已放弃」标记）。

        返回 True = 本 tick 已被边缘走位/等待占用；False = 不触发 / 已撤销，
        调用方继续原直钻逻辑。
        """
        if p.job != 0 or p.map is None:
            return False
        gm = p.map
        crowd = 0
        for a in w.nearby(gm, target.x, target.y, CROWD_SCAN_DIST):
            if isinstance(a, Monster) and a.alive and a.master_id < 0:
                crowd += 1
        if crowd < CROWD_TRIGGER_COUNT:
            # 怪不多（或已被打死几只）：清等待态，回到原直钻行为
            if self.crowd_wait_target_id:
                self.crowd_wait_target_id = 0
                self.crowd_wait_until = 0
                self.crowd_wait_closed = False
            return False
        if self.crowd_wait_target_id != target.id:
            # 换目标即重置：新的怪堆重新给一次 10s 等待窗口
            self.crowd_wait_target_id = target.id
            self.crowd_wait_until = now + CROWD_WAIT_TIMEOUT_MS
            self.crowd_wait_closed = False
        if self.crowd_wait_closed:
            return False                    # 已有怪贴上来：撤销等待，交回原逻辑
        if self.crowd_wait_until == 0:
            return False                    # 本目标已超时放弃，直到换怪前都直钻
        if self.count_close_monsters(w, p, CLOSE_FIGHT_DIST):
            # 怪已上门（≤2 格）：等待成功，下面正常逼近/出手
            self.crowd_wait_closed = True
            return False
        if now >= self.crowd_wait_until:
            self.crowd_wait_until = 0       # 0 = 「本目标放弃等待」哨兵
            self.set_status("怪堆观望超时 · 直接进攻", now)
            return False
        dist = p.distance_to(target)
        if dist > CROWD_WAIT_DIST:
            # 还没到边缘：用既有寻路逼近（内部含动作锁/受阻换目标）
            self._step_to(srv, w, p, target.x, target.y,
                          ("monster", target.id), f"绕到 {target.name} 外围", now)
            return True
        self.set_status("怪堆观望 · 等待怪靠近", now)
        return True

    def _nearby_threat(self, w, p, cfg, now: int) -> bool:
        """身边是否有该先打的怪 —— 决定本轮是否冻结主动拾取。

        用户 2026-11-30 反馈 #11：法师身边有怪还走向金币。旧口径只挡
        「2 格内且已锁定我/贴身」的怪，怪还在逼近路上（未锁定时）金币
        锁照牵人。现改为**杀怪优先**：

        * 敌对活怪**正在锁定我**或**已贴身（≤1 格）**：一律算威胁，
          不管打不打得动——挨打本身就证明此刻不该跑去捡东西；
        * 战斗视野（cfg["sight"]）内**能打**的怪：过滤口径与
          ``_choose_target`` 的硬条件一致（模板存在、未命中 ``_name_avoided``、
          未拉黑、dc ≤ dc_cap / 未勾「无视保护」、非「血牛+高等级」打不动项；
          Bot 再排除真人锁定怪）。有能打的怪就先清，清完自然恢复拾取。

        召唤物不算威胁（宝宝贴着主人是常态，敌对玩家的宝宝也不会主动
        锁玩家）。脚下站着的掉落物仍由 ``_pickup`` 顺手捡——那不需要
        移动权，不构成「丢下怪去捡钱」。
        """
        sight = max(2, int(cfg.get("sight", 9)))
        for a in w.nearby(p.map, p.x, p.y, sight):
            if not isinstance(a, Monster) or not a.alive or a.master_id >= 0:
                continue
            d = p.distance_to(a)
            if a.target_id == p.id or d <= 1:
                return True
            t = a.template
            if t is None or _name_avoided(cfg, a.name):
                continue
            if self.unreachable.get(a.id, 0) > now:
                continue
            if self.avoid_real_targets and self._held_by_real(w, a, p):
                continue
            if _dc_over(cfg, t.dc):
                continue
            if _too_beefy(cfg, t, p):
                continue
            return True
        return False

    def _close_combat(self, w, p, now: int) -> bool:
        """敌对活怪是否已逼近到近战位 —— 决定近处掉落豁免是否失效。

        口径与 ``_nearby_threat`` 一致（活怪、非召唤物），但只看
        ``CLOSE_FIGHT_DIST`` 半径：这个距离内怪已经能打到我（走一步即贴身），
        转身捡东西等于中断出手 + 被打背身，所以战斗优先。怪还在远处
        逼近（>2 格）时不构成豁免失效——正是用户 2026-12-01 反馈的
        「怪 10 格、金币 2 格也不捡」场景。
        """
        for a in w.nearby(p.map, p.x, p.y, CLOSE_FIGHT_DIST):
            if isinstance(a, Monster) and a.alive and a.master_id < 0:
                return True
        return False

    def _near_loot(self, w, p, cfg, now: int):
        """杀怪优先闸门生效时豁免选出的近处掉落：≤LOOT_NEAR_DIST（不含脚下）。

        过滤口径与 ``_choose_loot`` 完全一致（值得捡 / 归属 / 背包位 /
        落点未被活物占 / 未被拉黑），评分同式；不设 8s 拾取锁——3 格目标
        全程不过几步，锁抖动在这个尺度没有意义，且捡完转打怪、清完怪后
        远处拾取自然回到 ``_choose_loot`` 的锁定轨道。脚下格（d=0）留给
        ``_pickup`` 顺手捡（不占移动权，不构成转身），不从这里走。
        """
        best, best_score = None, -1.0
        for gi in w.ground_items.values():
            if gi.map is not p.map or not _want_pickup(w, gi, cfg):
                continue
            if not w._can_pick_owner(p, gi):
                continue
            if self.unreachable.get(gi.id, 0) > now:
                continue
            d = max(abs(p.x - gi.x), abs(p.y - gi.y))
            if d < 1 or d > LOOT_NEAR_DIST:
                continue
            if not gi.is_gold() and len(p.bag) >= BAG_SIZE:
                continue
            if _tile_blocked_by_other(p, gi.x, gi.y):
                continue
            t = None if gi.is_gold() else _template(w, gi.item)
            value = 80 if gi.is_gold() else max(1, t.price if t else 1)
            score = value / (1.0 + d * 0.7)
            if score > best_score:
                best, best_score = gi, score
        return best

    def _butch_corpses(self, srv, w, p, cfg, now: int) -> bool:
        """空档期挖肉。返回 True = 本 tick 已被挖肉占用（走位或出刀）。

        原版 CM_BUTCH 链路（ObjBase.pas:17458-17504）：
        * 要求 ``m_boDeath and not m_boSkeleton and m_boAnimal``——尸体还在
          （corpse_until 未过）、没变骷髅、是可挖动物；
        * 距离 ≤2，两次出刀间隔 dwTurnIntervalTime（600ms 默认）；
        * 挖空一次就 ``TakeBagItems`` 一次性拿走全部产出（bag_looted）。
        只在视野里没有活怪可打时进行——有怪先清怪，挖肉不打断战斗节奏。
        """
        if self.no_butch or not cfg.get("butch"):
            return False
        # 限流：背包只剩 few 格就别再挖肉塞满，继续打怪捡金币（不占格）。
        if len(p.bag) >= BAG_SIZE - BUTCH_BAG_RESERVE:
            self.butch_id = 0
            return False
        sight = cfg.get("loot_sight", 8)
        corpse = self._choose_butch(w, p, cfg, now, sight)
        if corpse is None:
            self.butch_id = 0
            return False
        d = max(abs(p.x - corpse.x), abs(p.y - corpse.y))
        if d > 2:
            self._step_to(srv, w, p, corpse.x, corpse.y,
                          ("butch", corpse.id), f"挖肉 · {corpse.name}", now)
            return True
        if now - self.last_butch_at < BUTCH_INTERVAL_MS or self._step_busy(now):
            self.set_status(f"挖肉 · {corpse.name}", now)
            return True
        self.last_butch_at = now
        srv._butch(p.session, {"type": "butch", "actorId": corpse.id,
                               "x": corpse.x, "y": corpse.y})
        # 挖空（TakeBagItems 已给产出）或尸体被挖成骷髅/到期消失 → 释放目标
        if corpse.bag_looted or corpse.skeleton or corpse.corpse_until <= now:
            self.butch_id = 0
            self.butch_until = 0
        self.set_status(f"挖肉 · {corpse.name}", now)
        return True

    def _choose_butch(self, w, p, cfg, now: int, sight: int):
        """选挖肉尸体：视野内最近的可挖尸体，锁定 15s（一只要挖 3~10 次）。"""
        if self.butch_until > now:
            m = w.actor(self.butch_id)
            if (isinstance(m, Monster) and not m.alive and m.map is p.map
                    and not m.skeleton and not m.bag_looted
                    and m.corpse_until > now
                    and max(abs(p.x - m.x), abs(p.y - m.y)) <= sight + 2):
                return m
        best, best_d = None, 10 ** 9
        gm = p.map
        if gm is None:
            return None
        for a in gm.actors.values():
            # 注意：w.nearby 只返回活物，尸体必须直接扫地图注册表
            if (not isinstance(a, Monster) or a.alive or a.skeleton
                    or a.bag_looted or a.corpse_until <= now
                    or not w.butchable(a)):
                continue
            if max(abs(a.x - p.x), abs(a.y - p.y)) > sight:
                continue
            d = p.distance_to(a)
            if d < best_d:
                best, best_d = a, d
        if best is not None:
            self.butch_id = best.id
            self.butch_until = now + BUTCH_LOCK_MS
        return best

    def _choose_loot(self, w, p, cfg, now: int):
        """主动拾取目标：按价值/距离评分，锁定 8s 避免多件掉落间来回抖动。

        目标格被别的活物占着（怪站在金币上）时**直接跳过不追**：原版必须
        站上物品格才能捡（ObjBase.pas:1696），被占的格永远进不去，追过去
        只会「走不到→拉黑→换目标→又拉黑」来回掉头震荡。
        """
        sight = cfg.get("loot_sight", 8)
        if self.loot_until > now:
            gi = w.ground_item(self.loot_id)
            if (gi is not None and gi.map is p.map
                    and self.unreachable.get(gi.id, 0) <= now
                    and max(abs(p.x - gi.x), abs(p.y - gi.y)) <= sight + 2
                    and _want_pickup(w, gi, cfg)
                    and w._can_pick_owner(p, gi)
                    and not _tile_blocked_by_other(p, gi.x, gi.y)):
                return gi
        best, best_score = None, -1.0
        for gi in w.ground_items.values():
            if gi.map is not p.map or not _want_pickup(w, gi, cfg):
                continue
            if not w._can_pick_owner(p, gi):
                continue        # 2 分钟归属期内的别人掉落，跳过不追
            if self.unreachable.get(gi.id, 0) > now:
                continue
            d = max(abs(p.x - gi.x), abs(p.y - gi.y))
            if d > sight:
                continue
            if not gi.is_gold() and len(p.bag) >= BAG_SIZE:
                continue
            if d > 0 and _tile_blocked_by_other(p, gi.x, gi.y):
                continue        # 落点被占：等怪走开，别来回掉头
            t = None if gi.is_gold() else _template(w, gi.item)
            value = 80 if gi.is_gold() else max(1, t.price if t else 1)
            score = value / (1.0 + d * 0.7)
            if gi.id == self.loot_id:
                score *= 1.3
            if score > best_score:
                best, best_score = gi, score
        self.loot_id = best.id if best is not None else 0
        self.loot_until = now + LOOT_LOCK_MS if best is not None else 0
        return best

    def _choose_target(self, w, p, cfg, route, now: int):
        # DC 容忍线由 adjust_cfg 注入 cfg；「无视保护」开关经 _dc_over /
        # _name_avoided / _too_beefy 三处判定，直接调用（测试/内部）时用档位硬线兜底。
        # 补刀锁定只在目标仍可打时成立。怪死了/走远/被拉黑/被真人抢走
        # （Bot）就立刻解锁，不然会抱着残血目标空转。
        if self.focus_id:
            ft = w.actor(self.focus_id)
            if (not isinstance(ft, Monster) or not ft.alive or ft.master_id >= 0
                    or ft.template is None or ft.map is not p.map
                    or p.distance_to(ft) > cfg["sight"] + 2
                    or self.unreachable.get(ft.id, 0) > now
                    or _dc_over(cfg, ft.template.dc)
                    or now >= self.focus_until
                    or (self.avoid_real_targets and self._held_by_real(w, ft, p))):
                self.focus_id = 0
                self.focus_until = 0
        cached = w.actor(self.target_id)
        # Bot 被怪打必须「换手」：600ms 目标缓存不能压住正在攻击自己的怪，
        # 否则 Bot 会继续打远处高经验怪而站着挨打（用户 2026-11-18 反馈）。
        # nearby() 是 O(全图 actor)，换手检查独立节流到 600ms，避免退化成
        # 每 tick 全图扫描（此前 CPU 32% 的根因正是这类无节流扫描）。
        cached_is_attacker = (isinstance(cached, Monster)
                              and cached.target_id == p.id)
        # 600ms 缓存之外再给「已受伤目标」一段补刀锁：多怪陆续进场时，
        # 后来的满血怪就算更近也不能把正在补刀的残血目标顶掉。
        focused = (cached is not None and self.focus_id == cached.id
                   and now < self.focus_until)
        if (isinstance(cached, Monster) and cached.alive and cached.master_id < 0
                and cached.map is p.map
                and cached.template is not None and not _dc_over(cfg, cached.template.dc)
                and p.distance_to(cached) <= cfg["sight"] + 2
                and self.unreachable.get(cached.id, 0) <= now
                and (focused or now - self.last_scan_at < 600)):
            if (self.avoid_real_targets and not cached_is_attacker
                    and now - self.last_threat_scan_at >= 600):
                self.last_threat_scan_at = now
                for a in w.nearby(p.map, p.x, p.y, cfg["sight"]):
                    if (isinstance(a, Monster) and a.alive and a.master_id < 0
                            and a.target_id == p.id
                            and self.unreachable.get(a.id, 0) <= now):
                        self.target_id = a.id
                        return a
            return cached
        self.last_scan_at = now
        best, best_score = None, -1.0
        attacker = None
        for a in w.nearby(p.map, p.x, p.y, cfg["sight"]):
            if not isinstance(a, Monster) or not a.alive:
                continue
            if a.master_id >= 0:
                continue        # 召唤物（含自己的宝宝）不是打怪目标——打了
                                # 就是「道士攻击自己的召唤物」，还记仇到主人头上
            if self.unreachable.get(a.id, 0) > now:
                continue
            if self.avoid_real_targets and self._held_by_real(w, a, p):
                continue        # Bot 决不抢真人目标锁里的怪
            t = a.template
            if t is None or _name_avoided(cfg, a.name):
                continue
            lv = max(1, t.level)
            # 怪物模板 level 主要用于经验惩罚，并不代表强度（1 级新手打
            # 的就是 10 级稻草人）。危险度按攻击力/血量判，等级差只做降权，
            # 不能硬过滤——否则新手开托管会一只怪都选不到，直到熔断停机。
            # 动态 DC 线（2026-11-29）：随角色血量/防御/回血药变化，
            # 不再按等级段路线额外 +10——两套口径会互相打架。路线命中
            # 仍保留下面的 1.5 倍选怪加权。勾选「无视保护」后这里放行。
            if _dc_over(cfg, t.dc):
                continue
            if _too_beefy(cfg, t, p):
                continue
            d = p.distance_to(a)
            score = max(1, t.exp) / (1.0 + d * 0.8)
            # 补刀优先：同一群怪里，掉血越多的越该先打死，别去开新的满血怪。
            hp_ratio = max(0.0, min(1.0, a.hp / max(1, a.max_hp)))
            score *= 1.0 + FINISH_WOUNDED_BONUS * (1.0 - hp_ratio)
            if self._route_match(route, a):
                score *= 1.5
            if lv > p.level + cfg["level_delta"]:
                score *= 0.5
            if lv > p.level:
                score *= 0.8
            if a.target_id == p.id:
                score *= 1.2
                if self.avoid_real_targets and attacker is None:
                    attacker = a       # Bot 换手：正在打自己的怪优先级最高
            if score > best_score:
                best, best_score = a, score
        return attacker or best

    @staticmethod
    def _route_match(route: dict, a) -> bool:
        """怪名命中当前等级段路线推荐（选怪 DC 放宽与加权共用口径）。"""
        return bool(route["monsters"]) and any(k in a.name for k in route["monsters"])

    def _nearest_monster(self, w, p, cfg, now: int, route: dict | None = None):
        best, best_d = None, 10 ** 9
        gm = p.map
        if gm is None:
            return None
        for a in gm.actors.values():
            if not isinstance(a, Monster) or not a.alive or a.template is None:
                continue
            if a.master_id >= 0:
                continue        # 召唤物不追（见 _choose_target）
            if self.unreachable.get(a.id, 0) > now:
                continue
            if self.avoid_real_targets and self._held_by_real(w, a, p):
                continue        # Bot 决不抢真人目标锁里的怪
            if _name_avoided(cfg, a.name):
                continue
            t = a.template
            # 与 _choose_target 共用同一条动态 DC 线（route 参数保留兼容）。
            if _dc_over(cfg, t.dc):
                continue
            if _too_beefy(cfg, t, p):
                continue
            d = p.distance_to(a)
            if d < best_d:
                best, best_d = a, d
        return best

    def _step_to(self, srv, w, p, tx: int, ty: int, key: tuple,
                 label: str, now: int, exact: bool = False) -> bool:
        return _step_to_impl(self, srv, w, p, tx, ty, key, label, now,
                             exact)

    def _give_up_target(self, key: tuple, now: int) -> None:
        _give_up_target_impl(self, key, now)

    def _action_busy(self, p, now: int) -> bool:
        """原版 ``ActionLock``：出刀/施法落地前不能移动。

        两条动作时间线取其一：近战出刀看 ``last_attack_at``（节拍 =
        攻速 ``attack_interval_ms``）；远程施法看 ``last_cast_at``（节拍 =
        ``last_cast_beat`` = 500+200+Delay 与服务端 CD 取大）。两者都可能
        更新在最近一拍，取「离现在更近、且节拍未走完」的那个为准。
        注意 ``last_attack_at`` 在火符/法师施法时也会更新（同一动作），
        不能把近战节拍和施法节拍叠加，否则会锁出比原版更长的硬直。
        """
        if self.last_cast_at >= self.last_attack_at:
            beat = self.last_cast_beat
            stamp = self.last_cast_at
        else:
            beat = attack_interval_ms(p.level)
            stamp = self.last_attack_at
        return beat > 0 and 0 <= now - stamp < beat

    def _step_busy(self, now: int) -> bool:
        """移动 → 动作锁（``_action_busy`` 的反方向）。

        原版客户端 ``CanNextAction`` 要求 ``IsIdle``（ClMain.pas:3975）：走/跑
        一步的动作（HA.ActWalk 6×90 / ActRun 6×60 ms）播完之前，不接受出刀、
        施法、挖肉。托管直接调服务端 handler 绕过了这层，实测（HANDOFF §126）
        移动后 0~110ms 就出刀/挖肉，前端人物还在滑行就切成挥刀/蹲下——
        即「太空滑步」。这里要求上一步的步长走完才允许下一个原地动作。
        """
        return self.last_move_dur > 0 and 0 <= now - self.last_move_at < self.last_move_dur

    @staticmethod
    def _held_by_real(w, monster: Monster, p) -> bool:
        """这只怪是否已被**真人玩家**锁定（AI Bot 让怪专用）。

        怪的 ``target_id`` 指向它正在攻击的对象；只有当持有者是真人
        （非 Bot、真会话在线）时才算抢怪——别的 Bot / 离线代理锁的怪
        Bot 可以接手（同为代理，不存在「抢玩家怪」的观感问题）。
        """
        holder = w.actor(monster.target_id) if monster.target_id and monster.target_id > 0 else None
        if not isinstance(holder, Player) or holder is p:
            return False
        if getattr(holder, "is_bot", False):
            return False
        if getattr(holder, "afk_offline", False):
            return False        # 离线代理锁的怪，Bot 可以接手（同为代理）
        return holder.session is not None


# ---------------------------------------------------------------- 物品筛选
def _tile_blocked_by_other(p, x: int, y: int) -> bool:
    """目标格是否有**别的**活物占位（自己站在上面不算——那正是捡拾位）。

    ``GameMap.occupied`` 把玩家自己也算进去，捡拾判定必须排除自身。
    """
    gm = p.map
    if gm is None:
        return False
    lst = gm.by_pos.get((x, y))
    return any(a.alive and a is not p for a in (lst or ()))


def _template(w, it: dict | None):
    if not it:
        return None
    return w.item_templates.get(int(it.get("index", 0)))


def _magic_los_blocked(srv, p, target) -> bool:
    """原版 TCreature.MagCanHitTarget（ObjBase.pas:7144-7166）视线自查：
    沿施法方向逐格走，``CanFireFly`` 不通过（树/高墙）即无视线。

    原版火球(1/5)/灵魂火符(13) 都会被它拦下伤害（Magic.pas:550/859，
    RM_MAGICFIRE 特效照放——「隔着树打到树上」是原版表现）。托管加自查：
    无视线就不浪费 MP，把目标短暂拉黑换下一个或走近绕开。"""
    if target is None or p.map is None:
        return False
    w = srv.world
    sx, sy = p.x, p.y
    for _ in range(12):
        if sx == target.x and sy == target.y:
            return False
        d = direction_from(sx, sy, target.x, target.y)
        dx, dy = direction_delta(d)
        nx, ny = sx + dx, sy + dy
        if not w.can_fire_fly(p.map, nx, ny):
            return True
        sx, sy = nx, ny
    return False


def _find_potion(w, p):
    best, best_key = None, None
    for it in p.bag:
        t = _template(w, it)
        if t is None or t.stdMode != 0 or t.acMin <= 0:
            continue
        # 普通金创药(shape 0)按回复量从小到大先喝；太阳水/强效太阳水等
        # 特殊药(shape>=1，双回+即时)值钱，压箱底最后用（用户 2026-11-18）。
        key = (0 if t.shape == 0 else 1, t.acMin)
        if best_key is None or key < best_key:
            best, best_key = it, key
    return best


def _find_mana_potion(w, p):
    """从背包挑一瓶加蓝药（StdMode 0 且 MAC>0）。

    与 `_find_potion`（血药）对称：普通魔法药(shape 0)按回复量从小到大
    先喝，太阳水等特殊药(shape>=1)压箱底；别把大蓝瓶浪费在小掉蓝上。
    蓝线判断会把 inc_spell 池算进去，所以这里拿到的药是真需要喝的。"""
    best, best_key = None, None
    for it in p.bag:
        t = _template(w, it)
        if t is None or t.stdMode != 0 or t.macMin <= 0:
            continue
        key = (0 if t.shape == 0 else 1, t.macMin)
        if best_key is None or key < best_key:
            best, best_key = it, key
    return best


def _min_spell_cost(w, p):
    """该职业「吃饭技能」里的最低耗蓝；一招都没学返回 None（无需补蓝）。

    法师 = 单体输出三招；道士 = 治愈术(2)/灵魂火符(13)——托管道士没蓝就
    没法回血没法远程输出（用户 2026-11-26 要求补蓝逻辑覆盖道士）；
    战士 = 会半月弯刀(25)/烈火剑法(26) 才有蓝耗（每刀/每次蓄力
    ``spell_cost``，Magic.csv defSpell=3/7），不学则 None 不喝蓝。
    「空蓝才喝」的判据：当前蓝量（含回蓝池）连最便宜的一招都放不出来，
    才值得喝蓝药。`spell_cost` 与 `_cast_magic` 用同一公式
    （handlers_combat.py:60），避免判据和实际扣蓝口径不一致。
    """
    if p.job == 2:
        skills = TAOIST_MP_SKILLS
    elif p.job == 1:
        skills = MAGE_ATTACK_SKILLS
    elif p.job == 0:
        skills = [s for s in (25, 26) if s in p.skills]
        if not skills:
            return None
    else:
        return None
    best = None
    for magic_id in skills:
        if magic_id not in p.skills:
            continue
        t = w.magic_templates.get(magic_id)
        if t is None:
            continue
        cost = spell_cost(t, skill_level(p, magic_id))
        if best is None or cost < best:
            best = cost
    return best


def _mage_can_cast(w, p) -> bool:
    """已学技能且当前 MP 够放其中一招（偷跑判据：没蓝可放就别站桩）。"""
    for magic_id in MAGE_ATTACK_SKILLS:
        if magic_id not in p.skills:
            continue
        t = w.magic_templates.get(magic_id)
        if t is not None and p.mp >= spell_cost(t, skill_level(p, magic_id)):
            return True
    return False


def _best_wearable(w, p, slot: int, accept):
    """从背包挑一件可放进 ``slot`` 且满足 accept(t) 的装备，耐久高者优先。

    只做候选筛选（StdMode 槽位匹配 + 耐久排序）；等级/重量/性别等硬门槛
    由 ``_take_on_slot._can_take_on`` 统一校验，这里不重复也不绕过。
    """
    best, best_dura = None, -1
    for it in p.bag:
        t = _template(w, it)
        if t is None or not slot_accepts(slot, t.stdMode) or not accept(t):
            continue
        dura = int(it.get("durability", 0) or 0)
        if dura > best_dura:
            best, best_dura = it, dura
    return best


def _find_town_scroll(w, p):
    for it in p.bag:
        t = _template(w, it)
        if t is not None and t.stdMode == 3 and t.shape in (1, 2, 3, 5):
            return it
    return None


def _find_escape_scroll(w, p):
    """解困用卷只认随机卷(2)/逃脱卷(1)，绝不烧回城卷(3)/行会卷(5)。

    NORANDOMMOVE 地图（幸运房等）随机卷原版直接无效且会把物品退还，
    这里直接跳过，免得每 30 秒白发一条「无法使用」。
    """
    map_name = p.map.name if p.map is not None else ""
    flags = getattr(w, "map_flags", {}).get(map_name, ())
    shapes = ((1,) if any(str(f).startswith("NORANDOMMOVE") for f in flags)
              else (2, 1))
    for shape in shapes:
        for it in p.bag:
            t = _template(w, it)
            if t is not None and t.stdMode == 3 and t.shape == shape:
                return it
    return None


def _want_pickup(w, gi, cfg: dict) -> bool:
    if gi.is_gold():
        return True
    t = _template(w, gi.item)
    if t is None:
        return True
    # 肉（StdMode 40）/ 毒药 / 占位垃圾：肉本来就是挖肉直接进包，地上的肉
    # 多半是自己清包丢掉的，捡回来等于白清，托管一律不主动捡。
    if t.stdMode in (1, 2, 40):
        return False
    if t.stdMode == 0 and t.acMin <= 0 and t.macMin <= 0:
        return False
    return t.price >= cfg["pickup_min_price"]


# ---------------------------------------------------------------- 管理器
class AutoPilotManager:
    """只存在于服务进程内存；角色登出/断线时由 GameService 显式清理。

    「一键维护」（MaintDriver）也挂在这里统一驱动，但状态独立于托管
    （用户 2026-11-26：修装备和托管是两回事）——没开托管同样可以维护。
    """

    def __init__(self, service: Any):
        self.service = service
        self._pilots: dict[int, AutoPilot] = {}
        self._maints: dict[int, MaintDriver] = {}

    def get(self, p) -> AutoPilot | None:
        return self._pilots.get(p.id) if p is not None else None

    # ---- 维护（独立于托管）----------------------------------------------
    def maint_busy(self, player_id: int) -> bool:
        drv = self._maints.get(player_id)
        return drv is not None and drv.maint is not None

    def start_maint(self, p, mode: str = "maint") -> tuple[bool, str]:
        """启动一键维护/清理背包；返回 (ok, 说明)。不需要托管开启。

        mode="maint"（默认）= 卖肉 + 修身上装备；mode="clean" = 按离线
        挂机算法清背包（错药→肉→低价杂物→丢垃圾）。互斥：同一时刻只跑
        一种流程（同一 MaintDriver.maint 槽位）。
        """
        if p is None or p.session is None:
            return False, "角色不在线"
        if self.maint_busy(p.id):
            return False, "维护已在进行中"
        w = self.service.world
        if getattr(p, "dead", False) or not p.alive:
            return False, "角色已死亡"
        if mode == "clean":
            # 清包：背包里有可卖（肉/错药/低价杂物）或可丢（此前卖不掉的
            # 概念在流程内动态形成，这里只做「完全干净」的早退：空包）
            if not p.bag:
                return False, "背包是空的，无需清理"
            stamp = now_ms()
            drv = self._maints.get(p.id)
            if drv is None:
                drv = MaintDriver(self, p.id, last_progress_at=stamp)
                self._maints[p.id] = drv
            drv.maint = MaintenanceFlow(started_at=stamp, mode="clean")
            drv.status = "清理中"
            drv.pushed_status = ""
            drv.path.clear()
            drv.path_key = ()
            drv.plan = None
            drv.target_id = 0
            drv.loot_id = 0
            drv.blocked_steps = 0
            drv.unreachable.clear()
            pilot = self._pilots.get(p.id)
            if pilot is not None:
                pilot.path.clear()
                pilot.path_key = ()
                pilot.plan = None
                pilot.target_id = 0
                pilot.loot_id = 0
            drv.set_status(f"清理背包 · 背包 {len(p.bag)} 件", stamp, force=True)
            return True, f"开始清理背包：{len(p.bag)} 件物品（本图商人，卖不掉判垃圾丢）"
        meat = sum(1 for it in p.bag
                   if (t := w.item_templates.get(int(it.get("index", 0))))
                   is not None and t.stdMode == 40)
        worn = 0
        for slot in MAINT_EQUIP_SLOTS:
            if slot < len(p.equipment) and p.equipment[slot] is not None:
                it = p.equipment[slot]
                d, dm = int(it.get("durability", 0) or 0), int(it.get("durabilityMax", 0) or 0)
                if dm > 0 and d < dm:            # 有磨损就修（用户 2026-12-03）
                    worn += 1
        if not meat and not worn:
            return False, "背包里没有肉、身上也没有磨损装备，无需维护"
        stamp = now_ms()
        drv = self._maints.get(p.id)
        if drv is None:
            drv = MaintDriver(self, p.id, last_progress_at=stamp)
            self._maints[p.id] = drv
        drv.maint = MaintenanceFlow(started_at=stamp)
        drv.status = "维护中"
        drv.pushed_status = ""
        drv.path.clear()
        drv.path_key = ()
        drv.plan = None
        drv.target_id = 0
        drv.loot_id = 0
        drv.blocked_steps = 0
        drv.unreachable.clear()
        # 托管若开着：清掉战斗/拾取目标，避免双方同时给移动下令
        pilot = self._pilots.get(p.id)
        if pilot is not None:
            pilot.path.clear()
            pilot.path_key = ()
            pilot.plan = None
            pilot.target_id = 0
            pilot.focus_id = 0
            pilot.focus_until = 0
            pilot.loot_id = 0
        drv.set_status(f"一键维护 · 肉 {meat} 块 · 待修 {worn} 件", stamp,
                       force=True)
        return True, f"开始维护：卖 {meat} 块肉、修 {worn} 件装备（本图商人）"

    def abort_maint(self, p, reason: str = "手动操作，维护已中断") -> None:
        """中断维护（手动动作/断线/死亡）：脱下待修的装备必须穿回，
        不能留在背包里等下一次（玩家可能直接下线）。"""
        if p is None:
            return
        drv = self._maints.pop(p.id, None)
        if drv is None or drv.maint is None:
            return
        try:
            drv.maint.abort(drv, self.service, self.service.world, p)
        except Exception:
            pass
        drv.maint = None
        if p.session is not None:
            self.service.world.send_system(p, f"[维护] {reason}。")
            self.push_state(p)   # 刷新前端：maint 归位，按钮恢复可点

    def drop_maint(self, player_id: int) -> None:
        self._maints.pop(player_id, None)

    def push_maint(self, player_id: int, now: int, force: bool = False) -> None:
        """维护状态推送：复用 autopilotState 消息（带 maint 字段），
        前端一个通道同时显示托管与维护状态。"""
        w = self.service.world
        p = w.actor(player_id)
        drv = self._maints.get(player_id)
        if p is None or p.session is None or drv is None:
            return
        if not force and now - drv.last_state_at < STATE_PUSH_MS:
            return
        drv.last_state_at = now
        drv.pushed_status = drv.status
        pilot = self._pilots.get(player_id)
        state = self.state_dict(p, pilot,
                                pilot.preset if pilot else DEFAULT_PRESET,
                                now=now)
        state["maint"] = {"running": drv.maint is not None,
                          "status": drv.status,
                          "mode": drv.maint.mode if drv.maint else ""}
        p.session.send_json(state)

    def discard(self, player_id: int) -> None:
        self._pilots.pop(player_id, None)
        self._maints.pop(player_id, None)

    def on_disconnect(self, p) -> None:
        """断线即停：直接丢弃实例，不落库、不推消息（会话已不可用）。
        维护装备「脱下待修」时断线，物品已随角色存库，重登后仍在背包，
        不会丢——所以这里静默清场即可。"""
        if p is not None:
            self._pilots.pop(p.id, None)
            self._maints.pop(p.id, None)


    def handle_death(self, p, pilot: AutoPilot) -> None:
        """死亡处理钩子：在线托管停机；离线代理覆写为自动复活/熔断。"""
        self.disable(p, "角色死亡，托管已停止")

    def enable(self, p, preset=None, now: int | None = None,
               no_butch: bool | None = None,
               ignore_monster_dc: bool | None = None,
               allow_internal: bool = False) -> tuple[bool, str]:
        if p is None or p.session is None:
            return False, "角色不在线"
        if getattr(p, "dead", False) or not p.alive:
            return False, "角色已死亡，请重新登录"
        stamp = now_ms() if now is None else now
        key = normalize_preset(preset, allow_internal=allow_internal)
        pilot = self._pilots.get(p.id)
        if pilot is None:
            pilot = AutoPilot(self, p.id, preset=key, started_at=stamp,
                              last_exp=p.exp, last_progress_at=stamp)
            self._pilots[p.id] = pilot
        pilot.preset = key
        if no_butch is not None:
            pilot.no_butch = bool(no_butch)
        if ignore_monster_dc is not None:
            pilot.ignore_monster_dc = bool(ignore_monster_dc)
        pilot.active = True
        pilot.reason = ""
        pilot.path.clear()
        pilot.path_key = ()
        pilot.plan = None
        pilot.target_id = 0
        pilot.focus_id = 0
        pilot.focus_until = 0
        pilot.loot_id = 0
        pilot.loot_until = 0
        pilot.unreachable.clear()
        pilot.blocked_steps = 0
        pilot.loot_hist.clear()
        pilot.loot_hist_id = 0
        pilot.last_progress_at = stamp
        pilot.last_exp = p.exp
        pilot.last_move_at = 0
        pilot.last_move_dur = 0
        pilot.last_attack_at = 0
        pilot.last_cast_at = 0
        pilot.last_cast_beat = 0
        pilot.last_support_at = 0
        pilot.last_summon_at = 0
        pilot.kite_until = 0
        pilot.kite_target_id = 0
        self._ensure_thrust(p, key)
        pilot.set_status("托管已开启", stamp, force=True)
        self.service.world.send_system(
            p, f"[托管] 已开启 · {PRESETS[key]['name']}档；进行手动操作会自动接管。")
        return True, ""

    def _ensure_thrust(self, p, preset: str) -> None:
        """学会刺杀(12)且策略开启时，代打开关（走原版 toggle handler）。"""
        if not PRESETS[preset]["thrust"] or 12 not in p.skills or p.long_hit_on:
            return
        try:
            self.service._cast_magic(p.session, {
                "type": "castMagic", "magicId": 12,
                "targetX": p.x, "targetY": p.y, "targetId": -1})
        except Exception as e:  # 开关失败不影响托管主流程
            print(f"[autopilot] 刺杀开关失败: {type(e).__name__}: {e}")

    def pause(self, p, reason: str = "手动操作，已接管") -> None:
        pilot = self.get(p)
        if pilot is None or not pilot.active:
            return
        pilot.active = False
        pilot.reason = reason
        pilot.path.clear()
        pilot.set_status("已暂停 · 手动接管", now_ms(), force=True)

    def disable(self, p, reason: str) -> None:
        pilot = self._pilots.pop(p.id, None) if p is not None else None
        if pilot is None:
            return
        pilot.active = False
        pilot.reason = reason
        pilot.status = "已停止"
        pilot.on_disabled(reason)
        if p is not None and p.session is not None:
            p.session.send_json(self.state_dict(p, None, pilot.preset,
                                                reason=reason, now=now_ms()))
            self.service.world.send_system(p, f"[托管] {reason}。")

    def tick(self, now: int) -> None:
        for pilot in list(self._pilots.values()):
            try:
                pilot.tick(now)
            except Exception as e:  # 双保险：pilot.tick 内部已兜一层
                print(f"[autopilot] tick 异常 id={pilot.player_id}: "
                      f"{type(e).__name__}: {e}")
                self.discard(pilot.player_id)
        # 维护独立驱动（没开托管也要跑）
        for drv in list(self._maints.values()):
            try:
                drv.tick(now)
            except Exception as e:
                print(f"[maint] tick 异常 id={drv.player_id}: "
                      f"{type(e).__name__}: {e}")
                self.drop_maint(drv.player_id)

    # ---- 状态视图（WS 回包 + REST 共用）--------------------------------
    def state_dict(self, p, pilot: AutoPilot | None, preset: str,
                   reason: str = "", ok: bool = True, now: int | None = None) -> dict:
        stamp = now_ms() if now is None else now
        key = normalize_preset(preset)
        active = bool(pilot is not None and pilot.active)
        return {
            "type": "autopilotState", "ok": ok,
            "active": active,
            "paused": bool(pilot is not None and not pilot.active),
            "preset": pilot.preset if pilot else key,
            "presetName": PRESETS[pilot.preset if pilot else key]["name"],
            "noButch": bool(pilot.no_butch) if pilot else False,
            "ignoreDc": bool(pilot.ignore_monster_dc) if pilot else False,
            "status": pilot.status if pilot else ("已暂停" if reason else "未开启"),
            "reason": reason or (pilot.reason if pilot else ""),
            "kills": pilot.kills if pilot else 0,
            "elapsedMs": max(0, stamp - pilot.started_at) if pilot else 0,
            "level": p.level if p is not None else 0,
            "route": route_for(p.level if p is not None else 1)["note"],
            "presets": [{"id": k, "name": v["name"], "desc": v["desc"]}
                        for k, v in PRESETS.items() if not v.get("hidden")],
            # 维护状态（独立于托管）：前端据此渲染「修装备」「清理背包」进度。
            "maint": ({"running": drv.maint is not None, "status": drv.status,
                       "mode": drv.maint.mode if drv.maint else ""}
                      if (drv := self._maints.get(p.id if p is not None else 0))
                      is not None else None),
        }

    def push(self, player_id: int, now: int, force: bool = False) -> None:
        w = self.service.world
        p = w.actor(player_id)
        pilot = self._pilots.get(player_id)
        if p is None or p.session is None:
            return
        if pilot is None:
            return
        if not force and now - pilot.last_state_at < STATE_PUSH_MS:
            return
        pilot.last_state_at = now
        pilot.pushed_status = pilot.status
        p.session.send_json(self.state_dict(p, pilot, pilot.preset, now=now))

    def push_state(self, p, preset: str | None = None,
                   reason: str = "", ok: bool = True) -> None:
        if p is None or p.session is None:
            return
        pilot = self.get(p)
        p.session.send_json(self.state_dict(p, pilot,
                                            preset or (pilot.preset if pilot else DEFAULT_PRESET),
                                            reason=reason, ok=ok))

    def snapshot(self) -> list[dict]:
        w = self.service.world
        out = []
        for pilot in self._pilots.values():
            p = w.actor(pilot.player_id)
            if p is None:
                continue
            out.append({"name": p.name, "level": p.level, "active": pilot.active,
                        "preset": pilot.preset, "noButch": pilot.no_butch,
                        "ignoreDc": pilot.ignore_monster_dc,
                        "status": pilot.status,
                        "kills": pilot.kills, "exp": p.exp,
                        "map": p.map.name if p.map else "",
                        "x": p.x, "y": p.y, "hp": p.hp, "maxHp": p.max_hp,
                        "elapsedMs": max(0, now_ms() - pilot.started_at)})
        return out
