"""游戏世界模型（对齐 Java ``GameWorld`` / ``Actor`` / ``Player`` / ``Monster``）。

所有状态只在 asyncio 单事件循环内读写，不需要 ``world.lock``。
tick 子系统（回血 / buff / 毒 / 火墙 / 飞矢 / 怪物与宠物 AI / 重生）
按 Java ``GameWorld.tick`` 的调用顺序直译。
"""
from __future__ import annotations

import itertools
import json
import random
import time
from pathlib import Path
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable

from .config import ServerConfig
from .db import Database
from .gamedata import (
    Gate, MapGrid, MapInfo, MonGen, parse_map_info, parse_mini_map,
    map_size,
    parse_mon_gen, parse_notice, parse_start_point, parse_start_points, read_map, scan_available_maps,
)
from .templates import ItemTemplate, MagicTemplate, MonsterTemplate
from .util import (
    AGGRO_RANGE, CHICKEN_DEER_RUN, CHICKEN_DEER_VIEW, DOOR_OPEN_MS, GUARD_RACES,
    HSET_SHAPES, ILLEGAL_ATTACK_MS,
    NEUTRAL_RACES,
    POISON_INTERVAL_MS, PSET_SHAPES, RANGED_ATTACK_RANGE, RANGED_CHASE_RANGE,
    RANGED_KEEP_AWAY, RANGED_RACES, RED_NAME_PK_POINT,
    HP_REGEN_TICK_MS, MP_REGEN_TICK_MS,
    WALK_REGEN_PENALTY_MS, RUN_REGEN_PENALTY_MS,
    SHAPE_MANA_TO_HP, SHAPE_PARALYSIS_WEAPON, SHAPE_REVIVAL_RING,
    SHAPE_SUCK_HEALTH, SHAPE_SUPER_STRENGTH_RING, SHAPE_TELEPORT_RING,
    SLAVE_COLORS, SLAVE_UP_EXP,
    NAME_COLOR_DEFAULT, NAME_COLOR_PK1, NAME_COLOR_PK2, NAME_COLOR_PKFLAG,
    SUPER_GUARD_RACES, SUPER_GUARD_VIEW, YSET_SHAPES,
    calc_get_exp, delphi_round, java_div, java_round, init_meat_quality, now_ms,
    slot_accepts, slot_for,
)
from .world_extra import BODY_LEATHERY, WorldExtra

SIGHT_RANGE = 12

# 房间图（max(w,h)<100）默认不在主城大图标注入口（用户约定：主城进店铺/民房
# 不标）。但这两张是洞穴系列的必经大厅——石墓入口→石墓一~五层、祖玛寺庙大殿
# → 祖玛一~七层，性质等同洞穴入口，用户要求在主城大地图上标出。
# 原版客户端大地图本无门点标注（本项目增强），故无 Delphi 依据，用显式白名单
# 精确控制，避免「房间图→cave 图」这类泛判据把 30+ 民房店铺一起放出。
BIGMAP_EXTRA_ENTRIES: frozenset[str] = frozenset({"D710", "0157"})
# 大地图不显示的入口目标图：秘密通道是地下暗道的过路点，用户要求在地图
# 标注里隐去（原版大地图本无门点标注，这是本项目增强，遵从产品决策）。
BIGMAP_HIDE_ENTRIES: frozenset[str] = frozenset({"D701"})

# 僵尸出土「洞」的存续毫秒数——原版 TDigOutZombi.sub_4AA8DC（ObjMon.pas:1214）
# TEvent.Create(..., ET_DIGOUTZOMBI, 5*60*1000)，5 分钟到点消失。
HOLE_DIGUP_MS = 5 * 60_000


def _dedup_gate_marks(gates: list[Gate], titles: dict[str, str]) -> list[dict]:
    """每个目标图只发一个大地图标注，避免文字标签重复/重叠。

    MapInfo.txt 里一个门口写成 8~14 行相邻坐标（原版用一片坐标覆盖门口），
    且同一目标图在地图上可能有多处相距很远的入口（如毒蛇山谷回盟重省有
    (298,58)/(559,75) 两簇、回比奇省有 (413,565)/(413,547) 两簇）。只按坐标
    邻近聚类（旧算法，切比雪夫距离 <= 3）会把这些入口各画一份 → 视觉上出现
    「两份重叠」。现在改为按目标图分组，每组只取门点最密集的一簇中心作为
    唯一标注点。纯显示用途——实际踩门换图仍走完整的 ``gates_by_src``，
    不受影响；也不影响小地图/寻路。
    """
    by_dst: dict[str, list[Gate]] = {}
    for g in gates:
        if g.dst_map in BIGMAP_HIDE_ENTRIES:
            continue
        by_dst.setdefault(g.dst_map, []).append(g)

    marks: list[dict] = []
    for to, gs in by_dst.items():
        # 组内邻近聚类（门口坐标常连成一条链，跨度可达 5 格）
        clusters: list[list[Gate]] = []
        for g in gs:
            for c in clusters:
                if any(max(abs(m.src_x - g.src_x), abs(m.src_y - g.src_y)) <= 3
                       for m in c):
                    c.append(g)
                    break
            else:
                clusters.append([g])
        # 取门点最密集的一簇作为该目标图的唯一标注；同规模时取先出现的
        best = max(clusters, key=len)
        mid_x = sorted(g.src_x for g in best)[len(best) // 2]
        mid_y = sorted(g.src_y for g in best)[len(best) // 2]
        marks.append({"x": mid_x, "y": mid_y, "to": to,
                      "title": titles.get(to, to)})
    return marks
# 旁观者血条同步间隔（ms）：玩家 hp 变化后最多延迟这么久才广播给周围玩家。
# 太小会放大广播量（每次回血/中毒都要发），太大血条看起来迟滞。绑定 100ms tick 的整数倍。
HP_SYNC_MS = 400
BAG_SIZE = 46
RESPAWN_MS = 15_000
# 空图休眠：最后一名在线玩家离开超过 MON_DESPAWN_MS 就整图清怪（实测
# 12 张大图满怪 tick 一次 131ms / CPU≈65%，无人看的图纯属空转）；
# DESPAWN_CHECK_MS 是清怪巡检周期。AI 休眠（不游走）则是即时的。
MON_DESPAWN_MS = 5 * 60_000
DESPAWN_CHECK_MS = 30_000
# 怪物目标全图扫描的错峰节流：原版 TAnimalObject.Run 每 tick 重扫视野
# （Delphi 编译型无压力），Python 里 766 怪 × 10 次/秒的全图 O(N) 扫描
# 占掉 ~30% CPU（实测 profile：_resolve_target 68s 采样占 44s）。
# 有缓存目标时 O(1) 校验直接沿用，只有目标失效后才按此周期重扫。
MON_SCAN_MS = 600


def _delphi_round(x: float) -> int:
    """Delphi Round：小数部分 0.5 时向偶数舍入（银行家），否则四舍五入。

    原版 RecalcLevelAbilitys 大量 ``Round((Level/4+4.5+Level/20)*Level)``，
    Python 的 round() 与 Delphi 在 x.5 边界一致（均取偶），直接用。
    """
    return round(x)


def level_max_hp(job: int, level: int) -> int:
    """原版 ObjBase.pas:140711 RecalcLevelAbilitys 三职业 HP 二次曲线。"""
    if job == 0:
        return 14 + _delphi_round((level / 4 + 4.5 + level / 20) * level)
    if job == 1:
        return 14 + _delphi_round((level / 15 + 1.8) * level)
    return 14 + _delphi_round((level / 6 + 2.5) * level)


def level_max_mp(job: int, level: int) -> int:
    """原版同段 MaxMP：战士 11+Round(Lv*3.5)、法师/道士 13+Round(系数*2.2*Lv)。"""
    if job == 0:
        return 11 + _delphi_round(level * 3.5)
    if job == 1:
        return 13 + _delphi_round((level / 5 + 2) * 2.2 * level)
    return 13 + _delphi_round((level / 8) * 2.2 * level)


def level_dc(job: int, level: int) -> tuple[int, int]:
    """原版同段 DC（min,max）：战士按 Lv÷5，法师/道士按 Lv÷7。"""
    if job == 0:
        return max(level // 5 - 1, 1), max(1, level // 5)
    n = level // 7
    return max(n - 1, 0), max(1, n)


def level_base_ac_mac(job: int, level: int) -> tuple[tuple[int, int], tuple[int, int]]:
    """原版同段裸体 AC/MAC：战士 AC=0..Lv÷7；法师 0/0；道士 MAC 按 Lv÷6。"""
    if job == 0:
        return (0, level // 7), (0, 0)
    if job == 1:
        return (0, 0), (0, 0)
    n = _delphi_round(level / 6)
    return (0, 0), (n // 2, n + 1)


HP_GROWTH, MP_GROWTH = 3, 2
BASE_HP, BASE_MP = (26, 16, 18), (12, 20, 16)
BASE_DC, BASE_MC, BASE_SC = (2, 0, 1), (0, 2, 0), (0, 0, 2)

# ---- 命中 / 敏捷（原版 m_btHitPoint / m_btSpeedPoint）-----------------------
# 基础值：M2Share.pas:128-129 DEFHIT=5 / DEFSPEED=15。
# 玩家由两部分相加（ObjBase.pas:3394-3395 + 18563-18570 RecalcAbilitys/RecalcHitSpeed）：
#   ① 装备/套装：`m_AddAbil.wHitPoint` / `wSpeedPoint` —— ItmUnit.pas
#      ApplyItemParameters 里把物品的准确(AC2)/敏捷(MAC2) **1:1 原始累加**
#      （武器 AC2、项链/手镯/戒指 StdMode 20/22/24/41 的 AC2/MAC2）；
#   ② 可分配加点 m_BonusAbil（ClientAdjustBonus 升一级给的点数）按
#      `BonusTick.Hit / .Speed` 折算：
#      战士 20/35、法师 25/35、道士 30/30，道士再 +3 敏捷。
#   ③ 剑术技能：基本剑术 Round(9/3*lv)、精神力战法 Round(8/3*lv)、
#      攻杀剑术 Round(3/3*lv) 直接加到 m_btHitPoint。
# 怪物走 MonInitialize（UsrEngn.pas:2605-2606）：直接取 Monster.DB 的 Hit / Speed。
# 本项目没有「升级加点」系统（m_BonusAbil 恒 0），所以玩家点数 = 基础 + 装备 + 技能。
DEF_HIT, DEF_SPEED = 5, 15
# 加点折算 tick（保留说明：若后续实作加点系统要用）
BONUS_TICK_HIT = (20, 25, 30)
BONUS_TICK_SPEED = (35, 35, 30)
# 技能附加命中：3 基本剑术 9/3、4 精神力战法 8/3、7 攻杀剑术 3/3
SKILL_HIT_BONUS = ((3, 9, 3), (4, 8, 3), (7, 3, 3))

U_DRESS, U_WEAPON, U_RIGHTHAND, U_CHARM = 0, 1, 2, 12
U_BUJUK = 9   # 火炬 Grobal2.pas:1349（StruckDamage 循环 :3528 显式跳过）
EQUIP_SLOTS = 13

# 与 Java ExperienceTable.NEED_EXPS 完全一致（MAXLEVEL=101，index 0→等级1，index 100→等级101）。
# 早期移植只抄了前 65 项导致 65 级后 exp_for_level / level_for_exp 被钳到表尾（经验需求冻结、满级≈65）；
# 现补全全部 101 项，升级阈值按原版逐值推进到 101 级。
NEED_EXPS = (
    100, 200, 300, 400, 600, 900, 1200, 1700, 2500, 6000,
    8000, 10000, 15000, 30000, 40000, 50000, 70000, 100000, 120000, 140000,
    250000, 300000, 350000, 400000, 500000, 700000, 1000000, 1400000, 1800000, 2000000,
    2400000, 2800000, 3200000, 3600000, 4000000, 4800000, 5600000, 8200000, 9000000, 12000000,
    16000000, 30000000, 50000000, 80000000, 120000000, 160000000, 200000000, 250000000, 300000000, 350000000,
    400000000, 480000000, 560000000, 640000000, 740000000, 840000000, 950000000, 1070000000, 1200000000, 1500000000,
    1500000000, 1600000000, 1600000000, 1700000000, 1700000000, 1800000000, 1800000000, 1900000000, 1900000000, 2000000000,
    2000000000, 2000000000, 2000000000, 2000000000, 2000000000, 2000000000, 2000000000, 2000000000, 2000000000, 2000000000,
    2000000000, 2000000000, 2000000000, 2000000000, 2000000000, 2000000000, 2000000000, 2000000000, 2000000000, 2000000000,
    2100000000, 2100000000, 2100000000, 2100000000, 2100000000, 2100000000, 2100000000, 2100000000, 2100000000, 2100000000,
    2140000000,
)


def encode(obj: Any) -> str:
    """与 Gson ``toString()`` 等价的输出：中文不转义、无多余空格。"""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def exp_for_level(level: int) -> int:
    return NEED_EXPS[max(1, min(level, len(NEED_EXPS))) - 1]


def normalize_exp(level: int, exp: int) -> tuple[int, int]:
    """旧存档迁移：把「累计经验」换算成原版语义的「本级内经验」。

    历史实现把 ``Player.exp`` 当累计总经验用（``level_for_exp`` 按累计和反查等级），
    而原版 ``ObjBase.pas:1844 GetExp`` 的 ``m_Abil.Exp`` 是**本级内**经验，升级时
    ``Dec(Exp, MaxExp)``。两种语义混用会让客户端出现「当前经验 1183 / 升级经验 400」。

    判定：``exp < exp_for_level(level)`` 说明已经是新语义（本级内不会超过阈值），
    原样返回；否则按旧语义逐级扣减。返回 ``(等级, 本级内经验)``。
    """
    level = max(1, min(int(level), len(NEED_EXPS)))
    exp = max(0, int(exp))
    if exp < exp_for_level(level):
        return level, exp
    total, lv = 0, 1
    while lv < len(NEED_EXPS) and exp - total >= exp_for_level(lv):
        total += exp_for_level(lv)
        lv += 1
    return lv, exp - total


def now_ms() -> int:
    return int(time.time() * 1000)


def direction_delta(d: int) -> tuple[int, int]:
    """8 方向表，与 ``Direction.dx/dy`` 一致（0=上，顺时针）。"""
    dx = (0, 1, 1, 1, 0, -1, -1, -1)[d & 7]
    dy = (-1, -1, 0, 1, 1, 1, 0, -1)[d & 7]
    return dx, dy


def direction_toward(fx: int, fy: int, tx: int, ty: int, fallback: int) -> int:
    sx = (tx > fx) - (tx < fx)
    sy = (ty > fy) - (ty < fy)
    for d in range(8):
        dx, dy = direction_delta(d)
        if ((dx > 0) - (dx < 0), (dy > 0) - (dy < 0)) == (sx, sy):
            return d
    return fallback


def day_bright_for_hour(hour: int) -> int:
    """原版 ``FrnEngn.pas:85-91`` 的 ``g_nGameTime`` 分档（按真实小时）。

    1 = 白天（全亮）、3 = 深夜、0/2 = 过渡。之前是均分四段，与原版不符，
    ``DayBright()`` 的暗度计算必须建立在这张表上。
    """
    if hour in (5, 6, 7, 8, 9, 10, 16, 17, 18, 19, 20, 21, 22):
        return 1
    if hour in (11, 23):
        return 2
    if hour in (4, 15):
        return 0
    return 3


def filter_show_name(name: str) -> str:
    """原版 ``M2Share.pas:3630 FilterShowName``：名字从第一个数字/减号处截断。

    Monster.DB 里同名怪有多个变体（不同外观/命中/行走参数），转成本项目的
    Monster.csv 时为了 key 唯一加了数字后缀（僵尸/僵尸1/僵尸2/僵尸20…）；
    MonGen.txt 也用带后缀的名字索引模板。原版下发给客户端的显示名走
    ``TBaseObject.GetShowName`` → ``FilterShowName``，所以玩家看到的始终是
    「僵尸」「骷髅」「稻草人」，而不是「僵尸3」「僵尸20」。
    """
    for i, ch in enumerate(name):
        if ('0' <= ch <= '9') or ch == '-':
            return name[:i]
    return name


# 黄圈精英（用户 2026-11-27 设立，2026-11-29 定名+扩充）：掉落表已按基名 ×10
# 烘焙（或本服自定义高爆表）的稀有怪。显示名会被 FilterShowName 截成基名
# （骷髅战将0→显示「骷髅战将」），前端无法自行分辨，必须服务端下发 rare 标记
# 画脚下金色光环。**与程序 5% 精英掷骰（绿圈）互斥**——_is_rare_variant 把
# 名单和「X0 系」一并排除在精英加成外，防止 10×5 叠乘。
# 名单与 bake_rare_mob_drops.py BAKE_MAP 保持同步（骷髅精灵是 176/本服自定义
# 高爆表例外，不走烘焙脚本）；改名/换怪要两边一起改。
RARE_MOBS = frozenset({
    "骷髅0", "骷髅战士0", "掷斧骷髅0",
    "僵尸10", "僵尸20", "僵尸30", "僵尸40", "僵尸50",
    # 骷髅战将0（用户 2026-11-29）：MonItems 已重写为骷髅战将 ×10（ce60adc），
    # 同属黄圈体系；cc4c70b 当时漏加（名字不在表里，黄圈从未在它身上亮过）。
    "骷髅战将0",
    # 骷髅精灵（用户 2026-11-29 核实）：176 原表自带强效太阳水×2+1/1×3 等
    # 高爆行，本服按「boneelite」自定义重写（10 行强效太阳水/1/1、2 本技能书
    # 等），掉落口径与 0 版同级 → 黄圈标记。
    "骷髅精灵",
})


# 内容策略 high_drop.reset 里的怪已被 content_filter 把掉落表换回普通表
# （test_rare_mob.py 有断言），不能因名字带 0 就误亮黄圈、误导玩家。
def _load_rare_exclusions() -> frozenset[str]:
    p = Path(__file__).resolve().parents[1] / "config" / "content_policy.json"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return frozenset(data.get("high_drop", {}).get("reset", {}) or {})
    except (OSError, ValueError, TypeError):
        return frozenset()


RARE_MOB_EXCLUSIONS = _load_rare_exclusions()


def is_rare_mob_name(name: str) -> bool:
    """黄圈怪的**下发口径**：名单内高爆怪，或「X0 系」（尾 0 且基名非纯数字）。

    2026-11-29 沃玛寺庙一层反馈：_is_rare_variant 早已用「X0 系」泛化规则把
    沃玛战士0/勇士0/战将0/火焰沃玛0/山洞蝙蝠0 排除出绿圈精英掷骰，但
    brief_json 只查上面的硬编码名单 → 这批怪既没绿圈也没黄圈。名单与泛化
    规则必须同口径；Monster.brief_json 拿不到 world.monster_templates，
    不能复用 _is_rare_variant 的模板查询，故这里按名字规则判定（实际能刷出
    的怪必有模板，与该口径一致）。名字带数字后缀是 Monster.DB 变体编号
    （M2Share.pas:3630 FilterShowName），前端无法自行分辨，必须服务端下发。
    """
    if name in RARE_MOB_EXCLUSIONS:
        return False
    if name in RARE_MOBS:
        return True
    return name.endswith("0") and len(name) > 1 and not name[:-1].isdigit()


# Boss 名单（用户 2026-11-29：Boss 脚下红圈）。双口径：
# 1) BOSS_RACES = 火炬源码里派发到专门 Boss 怪物类的 race（UsrEngn.pas:1831
#    AddBaseObject 工厂）：92 TCowKingMonster（沃玛教主+各统领）、
#    102 TScultureKingMonster 祖玛教主、107 TCentipedeKingMonster 触龙神、
#    115 TBigHeartMonster 赤月恶魔/树妖、116 TSpiderHouseMonster 幻影蜘蛛、
#    126 TSkeletonKingMonster 骷髅之王（本服暂无数据，预留）。
# 2) BOSS_MOBS = 名字口径的个别 Boss（骷髅精灵 race 89、钉耙猫王 race 81
#    等普通 race 的经典 Boss）。
BOSS_RACES = frozenset({92, 102, 107, 115, 116, 126})
BOSS_MOBS = frozenset({
    # 骷髅精灵（race 89）、钉耙猫王（race 81）：普通 race 但属经典 Boss。
    "骷髅精灵",
    "钉耙猫王",
})


# ---------------------------------------------------------------- 地图

class GameMap:
    """``MapGrid`` 的运行时包装：阻挡网格 + 当前图上的实体 + 门开闭状态。

    ``by_pos`` / ``players`` 是两张维护索引（``add``/``remove``/``try_move``
    三个入口负责增删），用来替代把 ``occupied`` 和广播做成 O(n) 全图扫描 ——
    大图满怪时一次 ``occupied`` 要遍历上千实体，怪物每次移动都会踩。
    """

    __slots__ = ("grid", "actors", "open_doors", "by_pos", "players",
                 "summons", "walk_bits",
                 "last_active_at", "mon_spawned")

    def __init__(self, grid: MapGrid):
        self.grid = grid
        self.actors: dict[int, "Actor"] = {}
        self.open_doors: dict[tuple[int, int], int] = {}
        self.by_pos: dict[tuple[int, int], list["Actor"]] = {}
        self.players: dict[int, "Player"] = {}
        # 有主召唤物（宝宝/骷髅/诱惑怪）：怪物索敌候选集，与 players 同族。
        self.summons: dict[int, "Monster"] = {}
        # 惰性「可走位图」（1=可走），由 walk_bits() 首次使用时从 grid.flags
        # 一次性 translate 生成；寻路热循环逐格查它，不再走 can_walk 三层调用。
        self.walk_bits: bytearray | None = None
        # 空图休眠：0 = 从未有玩家进过（保持满编冷置，AI 跳过但不清怪）；
        # 否则是最后一名在线玩家离开/在图时刻，超过阈值才清怪。
        self.last_active_at = 0
        self.mon_spawned = False

    @property
    def name(self) -> str:
        return self.grid.name

    @property
    def width(self) -> int:
        return self.grid.width

    @property
    def height(self) -> int:
        return self.grid.height

    def inside(self, x: int, y: int) -> bool:
        return self.grid.inside(x, y)

    def can_walk(self, x: int, y: int) -> bool:
        return self.grid.can_walk(x, y)

    def is_high_wall(self, x: int, y: int) -> bool:
        return self.grid.is_high_wall(x, y)

    def is_door(self, x: int, y: int) -> bool:
        return (x, y) in self.grid.doors

    def is_door_open(self, x: int, y: int) -> bool:
        return (x, y) in self.open_doors

    def open_door(self, x: int, y: int, at: int) -> None:
        self.open_doors[(x, y)] = at

    def occupied(self, x: int, y: int) -> bool:
        """按位索引查询，语义与旧线性扫描一致（``a.alive`` 才算占位）。"""
        lst = self.by_pos.get((x, y))
        if not lst:
            return False
        return any(a.alive for a in lst)

    def walk_bits_map(self) -> bytearray:
        """惰性生成 1=可走 位图（flags 里 0 可走 → 取反），一次 C 层 translate。
        地图 flags 加载后静态（门不改 flags），终身有效。"""
        if self.walk_bits is None:
            self.walk_bits = self.grid.flags.translate(bytes.maketrans(b"\x00\x01\x02", b"\x01\x00\x00"))
        return self.walk_bits

    def add(self, actor: "Actor") -> None:
        self.actors[actor.id] = actor
        actor.map = self
        self.by_pos.setdefault((actor.x, actor.y), []).append(actor)
        if isinstance(actor, Player):
            self.players[actor.id] = actor
            self.last_active_at = now_ms()
        elif isinstance(actor, Monster) and actor.master_id >= 0:
            self.summons[actor.id] = actor

    def remove(self, actor_id: int) -> None:
        a = self.actors.pop(actor_id, None)
        if a is None:
            return
        lst = self.by_pos.get((a.x, a.y))
        if lst is not None:
            try:
                lst.remove(a)
            except ValueError:
                pass
            if not lst:
                self.by_pos.pop((a.x, a.y), None)
        if isinstance(a, Player):
            self.players.pop(a.id, None)
            if self.players:
                self.last_active_at = now_ms()
        elif isinstance(a, Monster):
            self.summons.pop(a.id, None)

    def reposition(self, a: "Actor", nx: int, ny: int) -> None:
        """try_move 成功后同步位索引（坐标突变只发生在 try_move / 传送）。"""
        old = (a.x, a.y)
        lst = self.by_pos.get(old)
        if lst is not None:
            try:
                lst.remove(a)
            except ValueError:
                pass
            if not lst:
                self.by_pos.pop(old, None)
        a.x, a.y = nx, ny
        self.by_pos.setdefault((nx, ny), []).append(a)


# ---------------------------------------------------------------- 实体

@dataclass(slots=True)
class Actor:
    id: int = 0
    name: str = ""
    x: int = 0
    y: int = 0
    dir: int = 4
    hp: int = 1
    max_hp: int = 1
    mp: int = 0
    max_mp: int = 0
    level: int = 1
    exp: int = 0
    race: int = 0
    race_img: int = 0
    appr: int = 0
    alive: bool = True
    running: bool = False
    map: GameMap | None = None
    seen: set[int] = field(default_factory=set)
    # 视野内地面物品 id（update_sight 差分同步：离开半径发 itemRemove，
    # 消除「前端渲染还在但服务端已删/捡不了」的残留，用户 2026-11-25 反馈）
    seen_ground: set[int] = field(default_factory=set)
    # 原版 STATE_OPENHEATH（心灵启示）：头顶血条只在被「启示」后显示一段时间
    # （DrawScrn.pas:306 的 actor.m_boOpenHealth；默认不画）。
    open_hp_until: int = 0

    def is_player(self) -> bool:
        return isinstance(self, Player)

    def distance_to(self, other: "Actor") -> int:
        """切比雪夫距离，与 Java ``Actor.distanceTo`` 一致（8 方向格距）。"""
        return max(abs(self.x - other.x), abs(self.y - other.y))

    def brief_json(self) -> dict:
        return {
            "id": self.id, "name": self.name,
            "type": "player" if self.is_player() else "monster",
            "x": self.x, "y": self.y, "dir": self.dir,
            "hp": self.hp, "maxHp": self.max_hp,
            "race": self.race, "raceImg": self.race_img,
            "appr": self.appr, "level": self.level,
            # 心灵启示到期时间（0 = 不显示血条）；客户端按此开关头顶血条
            "openHealth": self.open_hp_until if self.open_hp_until > now_ms() else 0,
        }


@dataclass(slots=True)
class Player(Actor):
    account_id: int = 0
    # 换图锁：防止换图瞬间仍在途的 move 落在新地图，踩中相邻回程门被弹回。
    map_change_at: int = 0
    character_id: int = 0
    sex: int = 0
    hair: int = 0
    job: int = 0
    gold: int = 0
    home_map: str = "default"
    home_x: int = 0
    home_y: int = 0
    # 触龙神/楔蛾毒雾的 POISON_STONE（麻痹）：原版 ObjBase.pas:5449
    # MakePoison(POISON_STONE, 5, 0)——源码唯一门禁是禁施法（DoSpell :9385），
    # 移动/普攻不受影响（WalkTo/Attack 均无 POISON_STONE 检查）。
    stone_until: int = 0
    bag: list[dict] = field(default_factory=list)
    equipment: list[dict | None] = field(default_factory=lambda: [None] * EQUIP_SLOTS)
    storage: list[dict] = field(default_factory=list)
    skills: dict[int, dict] = field(default_factory=dict)
    quick_slots: list[int] = field(default_factory=lambda: [0] * 6)
    combat: dict[str, int] = field(default_factory=dict)
    session: Any = None
    world_ref: Any = None
    long_hit_on: bool = False
    wide_hit_on: bool = False
    fire_hit_on: bool = False
    shield_until: int = 0
    shield_level: int = 0
    hide_until: int = 0
    poison_ticks: int = 0
    poison_armor_until: int = 0
    last_use_item_at: int = 0
    pk_point: int = 0
    # 原版 BoIllegalAttack / IllegalAttackTime（ObjBase.pas:2824-2837）：
    # 主动攻击白名玩家后置灰名，60 秒后清除；期间被反击属正当防卫。
    illegal_attack_until: int = 0
    # 原版 time10min（ObjBase.pas:7719）：上次减 PK 点的时刻，每 2 分钟 -1。
    pk_decay_at: int = 0
    quest_params: dict[int, int] = field(default_factory=dict)
    guild_name: str = ""
    last_attack_at: int = 0
    last_spell_at: int = 0
    last_butch_at: int = 0   # 原版 m_dwTurnTick：挖肉/转身间隔（600ms）
    # 战斗 / 技能状态（对齐 Java Player 字段）
    luck: int = 0
    # 武器升级（祈炼）：BodyLuck 是原版 TCreature.BodyLuck（ObjBase.pas:4019），
    # 只影响升级成功率与 CHECKLUCKYPOINT，和上面的装备 lucky 是两套口径。
    # upgrade_* 对应原版 UpgradingList 中该角色的一条在炼记录。
    body_luck: float = 0.0
    body_luck_level: int = 0
    upgrade_item: dict | None = None
    upgrade_ready_at: int = 0
    upgrade_materials: dict = field(default_factory=dict)
    suck_health_rate: int = 0
    mana_to_health: int = 0
    paralysis_weapon: bool = False
    revival_ring: bool = False
    teleport_ring: bool = False
    # 负重加成（原版 RecalcAbilitys 尾段）：超负载戒指 shape119 三项封顶×2
    # （ObjBase.pas:4868-4871）；记忆套 手镯+戒指 → MaxWeight+20/MaxWear+5
    # （ObjBase.pas:4739-4741）。recalc 时置位，max_* 属性读取时应用。
    super_strength_ring: bool = False
    hset_weight_pair: bool = False
    # 对应原版 m_SlaveList **共用单池**：骷髅/神兽/诱惑怪同进同出
    # （召唤上限 nSkeletonCount/nDragonCount=1，诱惑上限 nMagTammingCount=5，
    # M2Share.pas:2062/:2066/:2084；用户 2026-12-01 拍板还原原版口径）。
    summon_ids: list[int] = field(default_factory=list)
    target_id: int = -1
    inc_healing: int = 0
    # 吃药写入的回血/回蓝池：原版不吃即时血，药水的 AC/MAC 写进
    # m_nIncHealth / m_nIncSpell（ObjBase.pas:23359-23366），由 _regen 的
    # 回血 tick 按「每 tick Level div 10 + 5」慢慢消耗（ObjBase.pas:3782-3850）。
    inc_health: int = 0
    inc_spell: int = 0
    # GM 账号标记（登录时按 config.GM_ACCOUNTS 判定）。
    is_gm: bool = False
    # AI Bot 玩家标记（活跃气氛的假人，docs/OFFLINE-AFK-PLAN.md §4）：
    # 不落库、重启按 gamedata/bots.json 重建；选怪/名单等按需区分。
    is_bot: bool = False
    last_healing_at: int = 0
    # 原版每角色独立自然回血计时（TCreature.Run，ObjBase.pas:7548-7587）：
    # HealthTick/SpellTick 以 tick（20ms）为单位累加，回满一次清零；
    # 挨打置 0（:12559）、走路 -10、跑步 -60（:8995/:9049）。
    # 本项目以 ms 存储（HEALTHFILLTICK=300 → 6000ms，SPELLFILLTICK=800 → 16000ms）。
    health_tick: int = 0
    spell_tick: int = 0
    regen_prev_at: int = 0
    poison_damage: int = 0
    last_poison_at: int = 0
    ac_buff_until: int = 0
    mac_buff_until: int = 0
    ac_buff_bonus: int = 0
    mac_buff_bonus: int = 0
    # 原版 m_boUserUnLockDurg（ObjBase.pas:230，神水 Shape=2 置位）：本项目
    # 无装备绑定系统，仅作记录（无消费方）。
    user_unlock_durg: bool = False
    # 原版 m_wStatusArrValue / m_dwStatusArrTimeOutTick（ObjBase.pas:120-121，
    # EatItems Shape=12 段 :23383-23437 写入，RecalcAbilitys :3424-3451 消费，
    # Run :4194-4201 到点清零）。6 槽：DC/MC/SC/攻速/MaxHP/MaxMP。
    status_arr: list = field(default_factory=lambda: [0] * 6)
    status_until: list = field(default_factory=lambda: [0] * 6)
    # 状态栏 buffs 字段是否刚下发过非空值（send_stats 用它决定「清空一次」）
    buffs_sent: bool = False
    last_fire_hit_at: int = 0
    last_rush_rush_at: int = 0
    power_hit_count: int = 0
    power_hit_point: int = 0
    # 技能修炼进度下发节流（原版 TrainSkill 后用 SendDelayMsg(RM_MAGIC_LVEXP, 3000ms)
    # 把 CurTrain 推给客户端；技能页的「25/50」进度条靠它刷新）
    skill_lvexp_at: int = 0
    attack_mode: int = 1
    skill_cooldown: dict[int, int] = field(default_factory=dict)
    # 原版 m_boDeath：死亡后客户端停在黑白屏，不自动回城；重登时按
    # UsrEngn.pas:576-600 回出生点并给 HP=14。
    dead: bool = False
    # 脚本 TimeRecall（原版 m_boTimeRecall/m_sMoveMap/m_dwTimeRecallTick，
    # ObjBase.pas:634-638）：{"map","x","y","expire"}，到期 SpaceMove 回记录点；
    # 主动换图自动取消（ObjBase.pas:23616）。
    time_recall: dict | None = None
    # 离线修炼（docs/OFFLINE-AFK-PLAN.md）：afk_plan 是在线时配置的待生效计划
    # （下线瞬间由 OfflineAgentManager.promote 接管）；afk_offline 标记角色当前
    # 正由离线代理驱动（经验系数、离线报告都认这个旗标）。
    afk_plan: dict | None = None
    afk_offline: bool = False
    # 原版 RM_POISON 的 SetPKFlag/SetLastHiter（ObjBase.pas:4607-4611）需要一个
    # 「谁给我下的毒」的索引，本服 Player 没有 last_hiter_id 槽位，故只为毒死人
    # 的 PK 归因保留最小字段（毒跳致死时把击杀者算给下毒者，见 _apply_poison）。
    # 追加在末尾，不改动既有字段顺序。
    poison_hiter_id: int = -1
    # 最后一次击杀自己的 Player id（PvP 归因索引，kill_player 写入）。
    # 与 Monster.last_hiter_id 同用途，但 Player 在别处被当作「施害者」用
    # target_id/毒索引，不能混用；mod 的战报统计按这个字段归因最稳。
    last_killer_id: int = -1

    def bag_item(self, make_index: int) -> dict | None:
        return next((it for it in self.bag
                     if int(it.get("makeIndex", 0)) == make_index), None)

    def clear_quick_ref(self, make_index: int) -> None:
        if make_index <= 0:
            return
        for i in range(len(self.quick_slots)):
            if self.quick_slots[i] == make_index:
                self.quick_slots[i] = 0

    def quick_slot_valid(self, slot: int) -> bool:
        return (0 <= slot < len(self.quick_slots)
                and self.quick_slots[slot] > 0
                and self.bag_item(self.quick_slots[slot]) is not None)

    def wear_weight_ex(self, world: "GameWorld", exclude_slot: int) -> int:
        total = 0
        for i, it in enumerate(self.equipment):
            if i in (U_WEAPON, U_RIGHTHAND) or i == exclude_slot:
                continue
            t = self._template(world, it)
            if t is not None:
                total += t.weight
        return total

    @property
    def summon_id(self) -> int:
        """兼容视图：第一只召唤物，无则 -1（原字段语义）。

        真正的状态在 ``summon_ids``（对应原版 m_SlaveList 共用单池：
        骷髅/神兽/诱惑怪同列表，召唤上限 1、诱惑上限 5）。
        """
        return self.summon_ids[0] if self.summon_ids else -1

    @summon_id.setter
    def summon_id(self, value: int) -> None:
        if value < 0:
            self.summon_ids.clear()
        elif value not in self.summon_ids:
            self.summon_ids.append(value)

    def light_level(self) -> int:
        """原版 ObjBase.pas:3387-3392 ``RecalcAbilitys`` 末尾的 m_nLight。

        ``U_RIGHTHAND``（StdMode 30 = 蜡烛/火把/火炬，ClFunc.pas:630）装着
        且耐久 > 0 → m_nLight := 3，否则 0，并用 RM_CHANGELIGHT 通知周围。
        客户端 THumActor.Light（Actor.pas）取 max(m_nChrLight, m_nMagLight)，
        其中 m_nChrLight 来自 SM_LOGON 的 Hibyte(cdir)，默认 1 级基础微光。
        这里把两者合并成一个等级下发给前端的 m_LightMap。
        """
        it = self.equipment[U_RIGHTHAND] if len(self.equipment) > U_RIGHTHAND else None
        if it is not None and int(it.get("durability", 0)) > 0:
            return 3
        return 1

    def name_color(self) -> int:
        """头顶名字颜色的原版关系色（ObjBase.pas:19197 GetNamecolor）。

        PKLevel = pk_point // 100：>=2 深红、=1 黄；PK 标记（红名但 PKLevel<1）
        用原版 $2F 棕。普通玩家仍为白 255，和原版默认一致。增强模式打开时
        前端还会把「自己」单独染成金黄，但红名优先，避免把危险状态盖掉。
        """
        if self.pk_point >= RED_NAME_PK_POINT:
            return NAME_COLOR_PK2
        if self.pk_point >= 100:
            return NAME_COLOR_PK1
        # 灰名（原版 GetThisCharColor ObjBase.pas:3894-3898）：主动攻击白名
        # 后 60 秒内盖成索引 47（棕），比白名优先；红/黄名则不被灰名盖。
        if self.illegal_attack_until > 0:
            return NAME_COLOR_PKFLAG
        if self.pk_point > 0:
            return NAME_COLOR_PKFLAG
        return NAME_COLOR_DEFAULT

    def brief_json(self) -> dict:
        # 显式基类调用，不用零参数 super()：本类是 @dataclass(slots=True)，
        # 3.10~3.12 重建类时不会修正 __class__ cell，零参数 super() 会报
        # "super(type, obj): obj must be an instance or subtype of type"。
        o = Actor.brief_json(self)
        o.update(sex=self.sex, hair=self.hair, job=self.job,
                 dress=self.dress_looks(self.world_ref),
                 weapon=self.weapon_shape(self.world_ref),
                 light=self.light_level(), dead=self.dead,
                 nameColor=self.name_color())
        # 死亡玩家留在原地当尸体（原版 m_boDeath）：别人后进视野时靠这两个字段
        # 画 ActDie 末帧，否则会按「站立」帧画出一具站着的尸体。
        o["alive"] = self.alive
        o["corpse"] = self.dead
        return o

    def _template(self, world: "GameWorld | None", item: dict | None) -> ItemTemplate | None:
        if item is None or world is None:
            return None
        return world.item_templates.get(int(item.get("index", 0)))

    def dress_looks(self, world: "GameWorld | None" = None) -> int:
        t = self._template(world, self.equipment[U_DRESS] if self.equipment else None)
        return (t.shape if t else 0) * 2 + self.sex

    def weapon_shape(self, world: "GameWorld | None" = None) -> int:
        t = self._template(world, self.equipment[U_WEAPON] if self.equipment else None)
        return (t.shape if t else 0) * 2 + self.sex

    def distribute_items(self, world: "GameWorld") -> None:
        """落盘时带 slot 标记的物品回到装备槽，其余留在背包。"""
        # 调用方先把持久化 items 放进 bag，这里原地分流。
        self.equipment = [None] * EQUIP_SLOTS
        remain: list[dict] = []
        for it in self.bag:
            slot = int(it.get("slot", -1))
            t = self._template(world, it)
            if (t and 0 <= slot < EQUIP_SLOTS and self.equipment[slot] is None
                    and slot_accepts(slot, t.stdMode)):
                self.equipment[slot] = it
            else:
                remain.append(it)
        self.bag = remain

    def recompute(self, world: "GameWorld") -> None:
        """直译 Java ``Player.recompute``（ObjBase.pas ApplyItemParameters）。

        AC/MAC 字段按 StdMode 重载成准确 / 幸运 / 敏捷 / 回血等属性；
        套装 Shape、武器幸运、buff 与装备特殊效果都在这里重新推导。
        """
        job = 0 if self.job not in (0, 1, 2) else self.job
        c = {k: 0 for k in (
            "acMin", "acMax", "macMin", "macMax", "dcMin", "dcMax",
            "mcMin", "mcMax", "scMin", "scMax", "hit", "speed",
            "antiMagic", "antiPoison", "poisonRecover", "healthRecover",
            "spellRecover", "hitSpeed", "luck", "unluck",
        )}
        c["antiMagic"] = 1
        # ---- 等级成长基础值（原版 RecalcLevelAbilitys，ObjBase.pas:140711-140781）----
        # 先铺等级曲线底子（HP/MP 三职业二次曲线、DC/MC/SC 按 Lv÷5(战)/÷7(法道)、
        # 裸体 AC/MAC：战士 AC 0..Lv÷7、道士 MAC 按 Lv÷6），装备/套装/状态加值
        # 在下方循环与状态段里继续累加——顺序不能反，否则曲线赋值会把装备加成
        # 覆盖丢掉（2026-11-27 燕赤霞平A变弱即此因：铁剑/戒指 DC 被覆盖归零）。
        #   验证：战士1级 DC 1-1（wiki 属性表 ✓）、战士40级 7-8、法道40级 4-5。
        dc_min, dc_max = level_dc(job, self.level)
        c["dcMin"], c["dcMax"] = dc_min, dc_max
        n = self.level // 7
        if job == 1:                                   # 法师：MC=曲线、SC=0
            c["mcMin"], c["mcMax"] = max(n - 1, 0), max(1, n)
        elif job == 2:                                 # 道士：SC=曲线、MC=0
            c["scMin"], c["scMax"] = max(n - 1, 0), max(1, n)
        ac_b, mac_b = level_base_ac_mac(job, self.level)
        c["acMin"], c["acMax"] = ac_b[0], ac_b[1]
        c["macMin"], c["macMax"] = mac_b[0], mac_b[1]

        self.luck = 0
        self.suck_health_rate = 0
        self.mana_to_health = 0
        self.paralysis_weapon = False
        self.revival_ring = False
        self.teleport_ring = False
        self.super_strength_ring = False
        self.hset_weight_pair = False
        pset, hset, yset = [False] * 3, [False] * 3, [False] * 3
        # 吸血套（虹魔套）三件套：shape 136/137/138 = 戒指/手镯/项链
        # （ObjBase.pas:74-76 RING/BRACELET/NECKLACE_OF_SUCKHEALTH）；
        # 原版 :4687-4688 三件齐 → AddAbil.HIT + 2（准确 +2）。
        # 注意与「记忆套」区分：记忆套 shape 122-125 是 cghi[0..3]（天地合一），
        # 原版不加准确，本项目 time_recall 已实现其传送功能，不动。
        suck_ring = suck_bracelet = suck_necklace = False
        hp_add = mp_add = 0

        for slot, it in enumerate(self.equipment):
            t = self._template(world, it)
            if t is None:
                continue
            mode = t.stdMode
            # 怪物掉落普通极品（RandomUpgradeItem）的 add* 加值：只加**上限**
            # 侧（ItmUnit.pas GetItemAddValue :117-157 并入 HiByte），与武器
            # 升级 upDc/upMc/upSc（GetUpgradeStdItem 链路）完全分离。
            add_dc = int(it.get("addDcMax", 0) or 0)
            add_mc = int(it.get("addMcMax", 0) or 0)
            add_sc = int(it.get("addScMax", 0) or 0)
            add_ac = int(it.get("addAcMax", 0) or 0)
            add_mac = int(it.get("addMacMax", 0) or 0)
            add_ac_lo = int(it.get("addAcMin", 0) or 0)   # 武器 btValue[3] 幸运侧
            add_mac_lo = int(it.get("addMacMin", 0) or 0)  # 武器 btValue[4] 诅咒侧
            # 原版 itmunit.GetUpgradeStdItem（:543-549）：Desc[0..2] 加到
            # DC/MC/SC 的**上限**（HiByte）；武器升级成功后首次命中才写入。
            if slot == U_WEAPON:
                c["dcMax"] += int(it.get("upDc", 0) or 0)
                c["mcMax"] += int(it.get("upMc", 0) or 0)
                c["scMax"] += int(it.get("upSc", 0) or 0)
            if mode in (5, 6):                       # 武器：AC=准确/幸运，MAC=攻速/诅咒
                c["hit"] += t.acMax + add_ac         # btValue[5] 准确侧
                c["luck"] += t.acMin + add_ac_lo     # btValue[3] 幸运侧
                c["unluck"] += t.macMin + add_mac_lo
                c["hitSpeed"] += t.macMax - 10 if t.macMax > 10 else -t.macMax
                # 攻速加值（btValue[6]）按同款 macMax>10 规则折算：
                # >10（原版 1/3 写 nIncp+10）→ 命中加速；≤10 → 反向（减速）
                if add_mac:
                    c["hitSpeed"] += add_mac - 10 if add_mac > 10 else -add_mac
            elif mode == 19:                         # 项链：魔躲 / 幸运
                c["antiMagic"] += t.acMax + add_ac
                c["unluck"] += t.macMin + add_mac_lo
                c["luck"] += t.macMax + add_mac
            elif mode in (20, 24):                   # 项链 / 手镯：准确 / 敏捷
                c["hit"] += t.acMax + add_ac
                c["speed"] += t.macMax + add_mac
            elif mode == 21:                         # 回血 / 回蓝 / 攻速
                c["healthRecover"] += t.acMax + add_ac
                c["spellRecover"] += t.macMax + add_mac
                c["hitSpeed"] += (t.acMin + add_ac_lo) - (t.macMin + add_mac_lo)
            elif mode == 23:                         # 毒抗 / 解毒 / 攻速
                c["antiPoison"] += t.acMax + add_ac
                c["poisonRecover"] += t.macMax + add_mac
                c["hitSpeed"] += (t.acMin + add_ac_lo) - (t.macMin + add_mac_lo)
            elif mode == 53:                         # 宝石：HP/MP 加成
                hp_add += t.hpAdd
                mp_add += t.mpAdd
            else:                                    # 其余类型 AC/MAC 即防御
                c["acMin"] += t.acMin
                c["acMax"] += t.acMax + add_ac
                c["macMin"] += t.macMin
                c["macMax"] += t.macMax + add_mac
            # DC/MC/SC 对所有 StdMode 统一累加（极品加值同并入上限）
            c["dcMin"] += t.dcMin
            c["dcMax"] += t.dcMax + add_dc
            c["mcMin"] += t.mcMin
            c["mcMax"] += t.mcMax + add_mc
            c["scMin"] += t.scMin
            c["scMax"] += t.scMax + add_sc

            shape = t.shape
            if shape == SHAPE_PARALYSIS_WEAPON:
                self.paralysis_weapon = True
            if shape == SHAPE_TELEPORT_RING:
                self.teleport_ring = True
            if shape == SHAPE_REVIVAL_RING:
                self.revival_ring = True
            if shape in SHAPE_MANA_TO_HP:
                self.mana_to_health += t.aniCount
            if shape in SHAPE_SUCK_HEALTH:
                self.suck_health_rate += t.aniCount
                # 三件套准确 +2 的判定槽位（ObjBase.pas:74-76 的 shape 编号）
                if shape == 136:
                    suck_ring = True
                elif shape == 137:
                    suck_bracelet = True
                elif shape == 138:
                    suck_necklace = True
            if shape == SHAPE_SUPER_STRENGTH_RING:
                self.super_strength_ring = True
            for shapes, flags in ((PSET_SHAPES, pset), (HSET_SHAPES, hset),
                                  (YSET_SHAPES, yset)):
                for i, s in enumerate(shapes):
                    if shape == s:
                        flags[i] = True

        # 原版链路（ItmUnit.pas:125 GetItemAddValue + :569-570
        # ApplyItemParameters ITEM_WEAPON 段）：祝福油 btValue[3] 先并入
        # 武器 AC 低字节，然后 btLuck += AC、btUnLuck += MAC，最后
        # m_nLuck := ΣbtLuck − ΣbtUnLuck（ObjBase.pas:3401-3402）——**所有**
        # 装备统一累加，项链幸运不受「有没有武器」影响。
        # 旧口径「specialPwr 1..10 当幸运」是 Java 时代的近似（1.80 数据
        # specialPwr 全是 327xx 高位垃圾），已作废：绿玉裁决的幸运在
        # AcMin=2，正是原版 AC 低字节。油值存 weapon["lucky"]
        # （可负 = 诅咒，对应 btValue[4] 并入 MAC 低字节的语义）。
        weapon = self.equipment[U_WEAPON] if U_WEAPON < len(self.equipment) else None
        oil = int(weapon.get("lucky", 0)) if weapon is not None else 0
        self.luck = max(-10, min(10, c["luck"] + oil - c["unluck"]))

        if pset[1] and pset[2]:
            # 原版 ObjBase.pas:4713-4717：战士套装(圣战)手镯+戒指 → HitSpeed +1
            # （攻击速度），不是准确 +1。旧实现误写成 c["hit"] += 1，把攻速加成
            # 塞进了命中；按原版口径改回 hitSpeed。
            c["hitSpeed"] += 1
            if pset[0]:
                c["dcMin"] += 1
                c["dcMax"] += 3
        if suck_ring and suck_bracelet and suck_necklace:
            # 原版 ObjBase.pas:4687-4688：吸血套(虹魔)戒指+手镯+项链 → HIT +2。
            # 上一轮分析报告把这条 +2 误标成「记忆套」，实际记忆套是 shape 122-125
            # 的 cghi 标志（天地合一），不加准确；此处按原版挂回吸血套。
            c["hit"] += 2
        if hset[1] and hset[2]:
            # 记忆套 手镯+戒指：负重上限 +20、 wear 上限 +5（ObjBase.pas:4739-4741）
            self.hset_weight_pair = True
        if hset[1] and hset[2] and hset[0]:
            c["mcMin"] += 1
            c["mcMax"] += 2
        if yset[1] and yset[2] and yset[0]:
            c["scMin"] += 1
            c["scMax"] += 2

        # 原版 STATE_DEFENCEUP / STATE_MAGDEFENCEUP 是**两个独立状态**
        # （ObjBase.pas:4811-4819），两种盾可同时生效。此前共用一个
        # ac_buff_until、后放的会把先放的加成清成 0，托管连环放盾时
        # 实际只保留最后一招。
        stamp = now_ms()
        if self.ac_buff_until > stamp:
            c["acMax"] += self.ac_buff_bonus
        if self.mac_buff_until > stamp:
            c["macMax"] += self.mac_buff_bonus

        # 原版 RecalcAbilitys（ObjBase.pas:3424-3451）：状态药水按 6 槽叠加，
        # DC/MC/SC 是**上限** +2+值（MakeLong 只动 HiWord），攻速 Inc(nHitSpeed)，
        # HP/MP 是 MaxHP/MaxMP 加值（Min(65535) 钳制）。
        now = now_ms()
        sa, su = self.status_arr, self.status_until
        dc_add = sa[0] if sa[0] > 0 and su[0] > now else 0
        mc_add = sa[1] if sa[1] > 0 and su[1] > now else 0
        sc_add = sa[2] if sa[2] > 0 and su[2] > now else 0
        spd_add = sa[3] if sa[3] > 0 and su[3] > now else 0
        hp_add2 = sa[4] if sa[4] > 0 and su[4] > now else 0
        mp_add2 = sa[5] if sa[5] > 0 and su[5] > now else 0
        if dc_add:
            c["dcMax"] += 2 + dc_add
        if mc_add:
            c["mcMax"] += 2 + mc_add
        if sc_add:
            c["scMax"] += 2 + sc_add
        if spd_add:
            c["hitSpeed"] += spd_add

        self.combat = c
        # 装备/套装/状态加值已在上面累加到等级曲线上；这里只算 HP/MP 上限。
        # HP/MP 强化水走 MaxHP/MaxMP（原版 :3443/3450，65535 钳制），不是血池。
        self.max_hp = min(65535, level_max_hp(job, self.level) + hp_add + hp_add2)
        self.max_mp = min(65535, level_max_mp(job, self.level) + mp_add + mp_add2)
        self.hp = max(0, min(self.hp, self.max_hp))
        self.mp = max(0, min(self.mp, self.max_mp))

    def _rng(self, key: str) -> str:
        return f"{self.combat.get(key + 'Min', 0)}-{self.combat.get(key + 'Max', 0)}"

    def wear_weight(self, world: "GameWorld") -> int:
        total = 0
        for i, it in enumerate(self.equipment):
            if i in (U_WEAPON, U_RIGHTHAND):
                continue
            t = self._template(world, it)
            if t is not None:
                total += t.weight
        return total

    def hand_weight(self, world: "GameWorld") -> int:
        total = 0
        for i in (U_WEAPON, U_RIGHTHAND):
            t = self._template(world, self.equipment[i])
            if t is not None:
                total += t.weight
        return total

    def max_wear_weight(self) -> int:
        # 原版 ObjBase.pas:4101/4117/4131：15 + Round((Level/div)*Level)
        div = (20, 100, 50)[self.job if self.job in (0, 1, 2) else 0]
        r = 15 + int(self.level / div * self.level + 0.5)
        if self.hset_weight_pair:          # 记忆套 +5（:4740）
            r += 5
        if self.super_strength_ring:       # 超负载戒指 ×2（:4870）
            r *= 2
        return r

    def max_hand_weight(self) -> int:
        # 同上：12 + Round((Level/div)*Level)，战士 255 封顶
        div = (13, 90, 42)[self.job if self.job in (0, 1, 2) else 0]
        r = 12 + int(self.level / div * self.level + 0.5)
        if self.super_strength_ring:
            # 原版 :4870-4871：*2 超过 255 直接置 255，否则 ×2（无职业区分）
            r = 255 if r * 2 > 255 else r * 2
        return min(255, r)

    def instance_json(self, world: "GameWorld", it: dict) -> dict:
        t = self._template(world, it)
        o = {
            "makeIndex": it.get("makeIndex", 0), "index": it.get("index", 0),
            "name": t.name if t else "?", "looks": t.looks if t else 0,
            "durability": it.get("durability", 0),
            "durabilityMax": it.get("durabilityMax", 0),
        }
        if t:
            # 原版 FState.pas GetMouseItemInfo:4238-4240 武器 tooltip：
            # 幸运 = LoWord(AC)（含 GetItemAddValue 并入的 btValue[3] 油值，
            # ItmUnit.pas:125），诅咒 = LoWord(MAC)。specialPwr 在 1.80 数据
            # 里是 327xx 高位（GM 标记之类），**与幸运无关**——旧口径作废。
            # 本项目油值存实例 lucky（可负=诅咒，合并显示）。
            base_luck = t.acMin if t.stdMode in (5, 6) else 0
            # 普通极品 add*（RandomUpgradeItem）：下发合并后的实际值，
            # tooltip 与 recompute 战斗属性一致。武器 ac/mac 低字侧并入
            # 幸运/诅咒显示位，高字侧并入准确/攻速。
            add_dc = int(it.get("addDcMax", 0) or 0)
            add_mc = int(it.get("addMcMax", 0) or 0)
            add_sc = int(it.get("addScMax", 0) or 0)
            add_ac = int(it.get("addAcMax", 0) or 0)
            add_mac = int(it.get("addMacMax", 0) or 0)
            add_ac_lo = int(it.get("addAcMin", 0) or 0)
            add_mac_lo = int(it.get("addMacMin", 0) or 0)
            if t.stdMode in (5, 6):
                base_luck += add_ac_lo
                ac, ac_max = t.acMin + add_ac_lo, t.acMax + add_ac
                mac, mac_max = t.macMin + add_mac_lo, t.macMax + add_mac
            else:
                ac, ac_max = t.acMin, t.acMax + add_ac
                mac, mac_max = t.macMin, t.macMax + add_mac
            o["lucky"] = base_luck + int(it.get("lucky", 0))
            # 客户端属性框拿的是 GetUpgradeStdItem 处理后的 std（ObjBase.pas:
            # 10481），升级加点必须体现在 dcMax/mcMax/scMax 上，否则武器
            # 已升级但面板还是模板白板数值。
            up_dc = int(it.get("upDc", 0) or 0)
            up_mc = int(it.get("upMc", 0) or 0)
            up_sc = int(it.get("upSc", 0) or 0)
            o.update(stdMode=t.stdMode, shape=t.shape, weight=t.weight,
                     dc=t.dcMin, dcMax=t.dcMax + up_dc + add_dc,
                     mc=t.mcMin, mcMax=t.mcMax + up_mc + add_mc,
                     sc=t.scMin, scMax=t.scMax + up_sc + add_sc,
                     ac=ac, acMax=ac_max,
                     mac=mac, macMax=mac_max, need=t.need,
                     needLevel=self._book_need_level(world, t))
        return o

    @staticmethod
    def _book_need_level(world: "GameWorld", t: "ItemTemplate") -> int:
        """技能书需求等级：StdItems 书的 NeedLevel 恒为 0（1.80 数据口径），
        权威值在 Magic.DB 的学习等级——原版 ReadBook 门槛即
        ``Magic.TrainLevel[0]``（ObjBase.pas:23457），与本服
        ``_learn_skill_book``（handlers_items.py:205）同源。实例下发时按名字
        匹配 magic 模板填上，前端「需要等级」tip（PlayScene _itemDesc std===4）
        才有值（用户 2026-11-30 #6）。StdMode 41 里无同名 magic 模板的物品
        （命运之书等任务书）保持模板原值。"""
        if t.stdMode in (4, 41):
            mt = world.magic_template_by_name(t.name)
            if mt is not None and mt.needLevel:
                return int(mt.needLevel[0])
        return t.needLevel

    def items_json(self, world: "GameWorld") -> list[dict]:
        out = [self.instance_json(world, it) for it in self.bag]
        for slot, it in enumerate(self.equipment):
            if it is not None:
                e = self.instance_json(world, it)
                e["slot"] = slot
                out.append(e)
        return out

    def skills_json(self, world: "GameWorld") -> dict:
        out: dict[str, dict] = {}
        for mid, s in self.skills.items():
            mt: MagicTemplate | None = world.magic_templates.get(int(mid))
            lv = int(s.get("level", 0))
            # 原版 TClientMagic 同时下发 CurTrain（已修炼点数）与 Magic.Def.MaxTrain，
            # 客户端技能页按「CurTrain/MaxTrain[level]」显示修炼进度
            # （MirClient/FState.pas:3114-3118）。没有 train/maxTrain 就只剩一个等级数字，
            # 玩家无法感知「打了多少刀才升一级」。
            max_train = mt.maxTrain[lv] if mt and lv < len(mt.maxTrain) else 0
            out[str(mid)] = {
                "name": mt.name if mt else str(mid),
                "level": lv, "key": s.get("key", 0),
                "train": int(s.get("train", 0)), "maxTrain": max_train,
                "effectType": mt.effectType if mt else 0,
                "effect": mt.effect if mt else 0,
            }
        return out

    @property
    def max_exp(self) -> int:
        """本级升级所需经验（原版 ``m_Abil.MaxExp = GetLevelExp(Level)``）。

        用 property 而不是字段：等级一变就自动跟着变，不会像旧实现那样在
        ``to_player_json`` 里算一次、之后永远停在登录时的旧值。
        """
        return exp_for_level(self.level)

    def bag_weight(self, world: "GameWorld") -> int:
        """背包总重量（原版 ``m_Abil.Weight``，只统计背包不含身上装备）。"""
        total = 0
        for it in self.bag:
            t = self._template(world, it)
            if t is not None:
                total += t.weight
        return total

    @property
    def max_weight(self) -> int:
        """最大负重（原版 ``m_Abil.MaxWeight``：战士 /3、法师 /5、道士 /4）。

        原版 ObjBase.pas:4101/4117/4131 是 ``50 + Round((Level/div)*Level)``
        （Delphi Round 四舍五入、远离零），旧代码用整除导致中低等级系统性偏严
        ——14 级法师魔法头盔被误判「过重」即由此而起。正数统一 +0.5 取整。
        """
        div = (3, 5, 4)[self.job if self.job in (0, 1, 2) else 0]
        r = 50 + int(self.level / div * self.level + 0.5)
        if self.hset_weight_pair:          # 记忆套 +20（ObjBase.pas:4739）
            r += 20
        if self.super_strength_ring:       # 超负载戒指 ×2（:4869）
            r *= 2
        return r

    def to_player_json(self, world: "GameWorld") -> dict:
        return {
            "id": self.id, "name": self.name, "type": "player",
            "sex": self.sex, "hair": self.hair, "job": self.job,
            "level": self.level, "exp": self.exp, "x": self.x, "y": self.y,
            "dir": self.dir, "hp": self.hp, "maxHp": self.max_hp,
            "mp": self.mp, "maxMp": self.max_mp, "gold": self.gold,
            "race": self.race, "appr": self.appr,
            "nameColor": self.name_color(),
            # GM 标记必须随快照下发：前端 changeMap 用 msg.player 整体替换
            # this.self，缺这个字段的话 GM 传送一次就丢 gm 标记（大地图传送、
            # GM 辅助菜单全消失，表现为「传送后没有 GM 权限，要重登」）。
            "gm": self.is_gm,
            "dress": self.dress_looks(world), "weapon": self.weapon_shape(world),
            "light": self.light_level(), "dead": self.dead,
            "ac": self._rng("ac"), "mac": self._rng("mac"),
            "dc": self._rng("dc"), "mc": self._rng("mc"), "sc": self._rng("sc"),
            "maxExp": self.max_exp, "weight": self.bag_weight(world),
            "maxWeight": self.max_weight,
            "wearWeight": self.wear_weight(world), "maxWearWeight": self.max_wear_weight(),
            "handWeight": self.hand_weight(world), "maxHandWeight": self.max_hand_weight(),
            # 原版 SM_SUBABILITY 下发的 AccuracyPoint/SpeedPoint = 基础 + 装备 + 技能，
            # 界面「精确度/敏捷度」与战斗掷骰共用同一个值（ObjBase.pas:12362/5253）。
            # 这里必须发 hit_point()/speed_point()（与 melee_hit 同源），不能发
            # combat["hit"]（只有装备加值）——否则面板显示 2、实战命中却是 16。
            "hit": hit_point(self), "speed": speed_point(self),
            # 原版 SM_SUBABILITY（ObjBase.pas:12362）另带 AntiMagic/AntiPoison/
            # PoisonRecover/HealthRecover/SpellRecover 五项，FState.pas:2582-2595
            # 界面按 ×10% 显示。此前 recompute 算了这五项、前端面板也读了，但
            # 服务端两处下发都没有它们 → 面板五项恒显 +0%（穿虎齿项链的魔躲
            # 也看不到）。与 hit/speed 同口径：把 combat 里的值下发。
            "antiMagic": self.combat.get("antiMagic", 0),
            "antiPoison": self.combat.get("antiPoison", 0),
            "poisonRecover": self.combat.get("poisonRecover", 0),
            "healthRecover": self.combat.get("healthRecover", 0),
            "spellRecover": self.combat.get("spellRecover", 0),
            "skills": self.skills_json(world), "items": self.items_json(world),
            "quickSlots": [v if v else 0 for v in self.quick_slots[:6]],
        }


@dataclass(slots=True)
class Monster(Actor):
    template: MonsterTemplate | None = None
    spawn_x: int = 0
    spawn_y: int = 0
    spawn_map: GameMap | None = None
    respawn_interval_ms: int = 0
    respawn_at: int = 0
    pending_respawn: bool = False
    target_id: int = -1
    master_id: int = -1
    # 主人名（原版 GetShowName 的「名(主人名)」后缀来源，ObjBase.pas:2660-2662）。
    # 召唤怪出生即带（spawn_summon）；诱惑怪的 master_id 在 handlers_combat 直改，
    # 由 _summon_ai 首轮补上并广播刷新（用户 2026-11-30 #9）。
    master_name: str = ""
    last_hiter_id: int = -1
    slave_exp: int = 0
    slave_exp_level: int = 0
    slave_make_level: int = 0
    slave_dc_bonus: int = 0
    transformed: bool = False
    change_face_at: int = 0
    next_move_at: int = 0
    # 原版 SM_DEATH 后 actor 不立即删除，而是保留为尸体直到 dwMakeGhostTime
    # （ObjBase.pas:3769，3 分钟）才 MakeGhost。所有怪都留尸体；重生**不复用**
    # 同一 actor（新建实例、新 id），旧尸体继续留到过期，避免 id 冲突。
    corpse_until: int = 0
    butch_count: int = 0
    skeleton: bool = False
    # 精英怪（用户 2026-11-23 新增，原版无此机制）：天然刷怪按 elite.rate 概率
    # 生成，HP/DC/经验按配置倍率加成。2026-11-29 定稿口径：绿圈精英——脚下
    # 绿色光环+绿名，**名字不带任何前缀**；与黄圈精英（RARE_MOBS，数据层
    # ×10 烘焙）互斥，0版/名单怪不参与本掷骰（_spawn_monster）。
    elite: bool = False
    # 0版精英（用户 2026-11-27）：模板名以「0」结尾的稀有怪（骷髅0/僵尸10 等 8 只，
    # 掉落表已被 bake_rare_mob_drops.py ×10 烘焙）。纯数据层方案：不改属性、不改
    # 名字，brief_json 出口按 RARE_MOBS 下发 rare 标记，前端画脚下金色光环。
    # 原版 MonGen 记录的 Area（散布半径，LocalDB.pas pz.Area）。重生落点据此在
    # 出生点 ±Area 内随机重选（UsrEngn.RegenMonsters 每次补怪都重新散布，
    # 不是原地复活）。0 = 原地重生（NPC 脚本 mongen/召唤物无记录半径）。
    spawn_area: int = 0
    # TakeBagItems 会把尸体背包清空（ObjBase.pas:20537-20556）：race ≥ 80
    # 的蜘蛛/食人花/洞蛆挖空后**不变骷髅**，尸体仍可再挖，但背包已空
    # （第二次起只报「未发现任何物品」），所以要用标记防重复掷骰。
    bag_looted: bool = False
    # 挖肉磨损（原版 m_nBodyLeathery，初值 50，每次挖 Random(16)+5）
    body_leathery: int = BODY_LEATHERY
    # 原版 m_nMeatQuality（ObjBase.pas:185）：肉品质，挖肉出肉时写进肉耐久
    # （ApplyMeatQuality:20517），卖价随品质变化。出生按 UsrEngn.pas:1835-1864
    # 初始化：鸡 3000~6500、鹿/狼 8000~16000；被打/中毒/挖肉都会降低。
    meat_quality: int = 0
    next_attack_at: int = 0
    # 下次允许做全图目标扫描的时刻（MON_SCAN_MS 错峰节流，见 _acquire_target）
    next_scan_at: int = 0
    poison_ticks: int = 0
    poison_armor_until: int = 0
    poison_damage: int = 0
    last_poison_at: int = 0
    last_move_at: int = 0
    last_attack_at: int = 0
    paralyzed_until: int = 0
    # 原版 TStickMonster.m_boFixedHideMode（ObjMon2.pas:164）：食人花潜地隐藏，
    # 目标靠近 abs<4 出土，目标离开 abs>4 潜回。隐藏时不进视野快照。
    hidden: bool = False
    # 原版 TChickenDeer（ObjMon.pas:531，race 52 鹿/羊 1/30 变种）：
    # 视野 5、见人就跑，永不攻击（UsrEngn.pas:1844）。
    chicken_deer: bool = False
    # 原版 TZilKinZombi（ObjMon.pas:1263-1313，race 96 复活僵尸）：
    # nZilKillCount —— 出生 1/3 概率为 Random(3)+1（1~3），每次死亡无条件
    # Dec；>0 时死亡会安排复活（dw558/dw560：死后 (Random(20)+4)*1000 ms）。
    zil_revives: int = 0
    zil_revive_at: int = 0
    # ---- Boss 机制（2026-11-29 按火炬源码逐 race 还原）----
    # TScultureMonster/TScultureKingMonster（ObjMon.pas:1146/1220，race 101/102）：
    # ``m_boStoneMode := True`` 出生即石像——可见、不动、不可攻击（IsProperTarget
    # :8062 排除 BoStoneMode），玩家 ``abs<=2`` 才 MeltStone 化形（RM_DIGUP）。
    stone: bool = False
    # 祖玛教主 CallFollower（ObjMon.pas:1268-1297）：DangerLevel 5→0，血量每
    # 跨一档（HP/MaxHP*5 < DangerLevel）召 6~11 只随从（childlist 上限 30）。
    danger_level: int = 5
    # TCentipedeKingMonster（ObjMon2.pas:366-478，race 107 触龙神）：潜地↔出土
    # 状态时间戳（appeartime：出土后 3s 才攻击、离目标 10s 钻回）。
    emerge_at: int = 0
    # TCowKingMonster（ObjMon.pas:846-930，race 92 沃玛/虹魔教主系）：
    # crazy_mode 0=正常 1=蓄力（8s，攻速 10000ms）2=狂暴（8s，攻 500ms/走 400ms）；
    # crazy_count=上次 7-HP/(MaxHP/7) 值（用于「跨档」跳变检测）；
    # jump_at=30s 一次的「被墙围死 5 格以上→瞬移到目标背后脱围」检查时刻。
    crazy_mode: int = 0
    crazy_count: int = 0
    crazy_until: int = 0
    jump_at: int = 0
    # 幻影蜘蛛/蜂后的产仔名单（childlist，ObjMon2.pas:74/296）与爆裂蜘蛛
    # 自爆倒计时（TExplosionSpider.maketime：出生 1 分钟自动爆炸）。
    child_ids: list = field(default_factory=list)
    explode_at: int = 0
    # 教主/幻影蜘蛛召唤的随从（原版 AddCreatureSysop 不入 MonGen 重生记录，
    # 死了就没了）：kill_monster 见此标志不排重生。
    no_respawn: bool = False
    # **mod 专用**保底伤害（原版无此机制，2026-12-05 用户拍板）：怪物攻城的
    # 攻城怪打「守卫型」目标（util.GUARD_RACES，比奇城弓箭护卫 race112 AC30）
    # 时，原版公式 ``DC掷点 − AC`` 恒 ≤ 0 → 走 noDamage 分支，守卫 2000 HP
    # 一点都掉不了，攻城永远打不动城。monster-siege mod 给自家刷的怪置
    # ``siege_min_damage = guard_min_damage``（默认 3），``_ranged_damage``
    # 只在「自己 >0 且目标是守卫」这一隔离分支里返回 ``max(该值, raw)``。
    # 默认 0 = 不开保底，野怪/召唤物/守卫互殴行为与改动前逐字节一致。
    siege_min_damage: int = 0
    # 通用「活动归属标记」（核心不含任何活动名）：mod 给自己刷的怪打上
    # event_tag = mod_id，其他系统（如 invader Bot 的 priorityEventTag）据此
    # 识别「活动怪」。默认空串 = 普通怪，行为与改动前逐字节一致。
    event_tag: str = ""

    def __post_init__(self) -> None:
        # 原版 ``m_dwFightExp`` 是**实例**字段（MonInitialize 取 Monster.DB.Exp，
        # UsrEngn.pas:2612 一带），不是模板值：race 96 复活僵尸每次原地复活都会
        # ``m_dwFightExp := m_dwFightExp div 2``（ObjMon.pas:1305）。因此杀怪结算
        # 必须读 ``m.exp``；这里在所有构造点统一初始化，避免漏赋值结算成 0。
        if self.template is not None and self.exp <= 0:
            self.exp = int(getattr(self.template, "exp", 0) or 0)

    def roll_attack(self) -> int:
        """对齐 ``Monster.rollAttack``：DC ~ max(DC,MaxDC) 上加宠物等级加成。"""
        t = self.template
        if t is None:
            return 1
        lo = t.dc + self.slave_dc_bonus
        hi = max(t.dc, t.maxDc) + self.slave_dc_bonus
        return lo + int(random.random() * (hi - lo + 1))

    def brief_json(self) -> dict:
        # 同 Player：slots dataclass 在 3.10~3.12 下禁用零参数 super()。
        o = Actor.brief_json(self)
        # 原版 GetShowName → FilterShowName：Monster.csv 的「僵尸3/僵尸20」等
        # 变体编号不能显示给玩家（M2Share.pas:3630）。
        o["name"] = filter_show_name(self.name)
        if self.master_id >= 0 and 0 <= self.slave_exp_level < len(SLAVE_COLORS):
            o["nameColor"] = SLAVE_COLORS[self.slave_exp_level]
        else:
            # 普通怪仍是原版默认白；增强模式打开时前端按这个索引着色。
            o["nameColor"] = NAME_COLOR_DEFAULT
        if self.master_id >= 0:
            # 显式下发 masterId 供前端过滤误伤（小地图自家宝宝点色同用此字段）。
            o["masterId"] = self.master_id
            if self.master_name:
                # 原版 GetShowName（ObjBase.pas:2660-2662）：基名先过
                # FilterShowName，再拼「(主人名)」——后缀不经截断过滤，主人名
                # 含数字不会被吃掉；客户端靠括号识别宝宝（ClMain.pas:2870）。
                # 诱惑怪的 master_id 由 handlers_combat 直改，master_name 由
                # _summon_ai 首轮补齐（用户 2026-11-30 #9）。
                o["name"] = o["name"] + "(" + self.master_name + ")"
        # 尸体仍要作为实体下发给客户端（原版 SM_DEATH 保留 actor，画 ActDeath 帧）
        o["alive"] = self.alive
        o["corpse"] = (not self.alive and self.corpse_until > 0)
        # 挖空变骨架（RM_SKELETON → m_boSkeleton）：重进地图/回到视野时也要恢复
        # 骨架帧（Actor.pas:2124 GetDefaultFrame 骷髅走 ActDeath.start 不带方向），
        # 否则玩家走远再回来尸体「变回」未挖状态——挖过肉的尸体重复可挖。
        o["skeleton"] = bool(self.skeleton)
        # 绿圈精英（用户 2026-11-23）：前端据此把名字染绿 + 画脚下绿色光环
        # （2026-11-29 起不再加「精英·」前缀）。
        o["elite"] = bool(self.elite)
        # 黄圈精英（用户 2026-11-27 设立，2026-11-29 沃玛一层修正口径）：
        # 不改名字不改属性，前端画脚下金色光环。判定走 is_rare_mob_name，
        # 与 _is_rare_variant 的「X0 系」排除绿圈口径一致——此前只查 RARE_MOBS
        # 名单导致沃玛 0 版怪既不亮黄圈也不参与绿圈。构造点多（spawn/respawn/
        # GM 刷怪），在出口判定比逐处设字段可靠。
        o["rare"] = is_rare_mob_name(self.name)
        # Boss 红圈（用户 2026-11-29）：race 走火炬专门 Boss 类，或名字在
        # BOSS_MOBS（骷髅精灵/钉耙猫王等普通 race 的经典 Boss）。
        o["boss"] = (int(self.race or 0) in BOSS_RACES
                     or self.name in BOSS_MOBS)
        return o


# ---- 命中 / 敏捷点数（原版 m_btHitPoint / m_btSpeedPoint）------------------

def delphi_random(n: int) -> int:
    """Delphi ``Random(n)``：0..n-1 均匀分布；``n <= 0`` 时返回 0（不抛异常）。

    原版命中判定全靠 ``Random(m_btSpeedPoint)``，怪/玩家敏捷为 0 的情况
    （例如 Monster.DB Speed 列填 0 的怪）必须按 0 处理，不能抛 ValueError。
    """
    return random.randrange(n) if n > 0 else 0


def hit_point(actor) -> int:
    """原版 ``m_btHitPoint``（准确 / 命中点）。

    玩家：``DEFHIT + 装备准确 + 剑术技能加成``（ObjBase.pas:3395 / 18563 /
    18590-18632，装备准确 1:1 原始累加，只剩可分配加点才按技能 tick 折算）。
    怪物：``Monster.DB.Hit``（UsrEngn.pas:2606）。
    """
    if isinstance(actor, Player):
        hit = DEF_HIT + int(actor.combat.get("hit", 0))
        for magic_id, num, den in SKILL_HIT_BONUS:
            lv = int(actor.skills.get(magic_id, {}).get("level", 0))
            if lv > 0:
                hit += java_round(num * lv / den)
        return hit
    if isinstance(actor, Monster):
        return int(getattr(actor.template, "hit", 0) or 0) if actor.template else 0
    return 0


def speed_point(actor) -> int:
    """原版 ``m_btSpeedPoint``（敏捷 / 闪避点）。

    玩家：``DEFSPEED + 装备敏捷``，道士额外 +3（ObjBase.pas:3394 / 18565-18570）；
    怪物：``Monster.DB.Speed``（UsrEngn.pas:2605）。
    """
    if isinstance(actor, Player):
        sp = DEF_SPEED + int(actor.combat.get("speed", 0))
        return sp + 3 if actor.job == 2 else sp
    if isinstance(actor, Monster):
        return int(getattr(actor.template, "speed", 0) or 0) if actor.template else 0
    return 0


def melee_hit(attacker, target) -> bool:
    """近战命中判定：``TBaseObject._Attack``（ObjBase.pas:22240-22247）。

    ```pascal
    if AttackTarget.m_btHitPoint > 0 then       // 目标命中点 > 0 才可能被闪避
      if m_btHitPoint < Random(AttackTarget.m_btSpeedPoint) then nPower := 0;
    ```
    命中率 = ``(min(hit+1, speed)) / speed``，即命中点 ≥ 敏捷-1 时必中。
    """
    if hit_point(target) <= 0:
        return True
    return not (hit_point(attacker) < delphi_random(speed_point(target)))


def mag_struck_damage(target, dmg: int, now: int | None = None) -> int:
    """原版 ``TBaseObject.GetMagStruckDamage``（ObjBase.pas:22441）。

    ```pascal
    n14 := LoWord(MAC) + Random(HiWord(MAC) - LoWord(MAC) + 1);
    nDamage := _MAX(0, nDamage - n14);
    if (nDamage > 0) and m_boAbilMagBubbleDefence then
      nDamage := Round((nDamage/100) * (btMagBubbleDefenceLevel+2) * 8);
    ```

    火炬源码是 16/24/32/40%（私服口径）；本项目按热血传奇**官服**
    （BV1nQrkYYEM7）取 15×（等级+1）= 15/30/45/60%。

    两条要点：**MAC 只减伤不闪避**；魔法盾只作用于魔法伤害
    —— 物理路径 ``_apply_hit_to_player`` 不过这一步。

    火墙的 ``RM_MAGSTRUCK_MINE``、火球/雷电的 ``RM_MAGSTRUCK``、
    ``RM_DELAYMAGIC`` 的门槛判定都走这里。
    """
    if now is None:
        now = now_ms()
    compat = getattr(target, "combat", None)
    if compat is not None:                    # 玩家：MAC 区间随机
        lo = int(compat.get("macMin", 0))
        hi = int(compat.get("macMax", 0))
        dmg = max(0, dmg - (lo + delphi_random(hi - lo + 1)))
        if dmg > 0 and getattr(target, "shield_until", 0) > now:
            # 官服 15/30/45/60%（BV1nQrkYYEM7）；火炬私服口径为 (lv+2)*8。
            dmg = delphi_round(dmg * 15 * (getattr(target, "shield_level", 0) + 1) / 100)
        return dmg
    tpl = getattr(target, "template", None)
    mac = getattr(tpl, "mac", 0) if tpl is not None else 0
    return max(0, dmg - int(mac or 0))


def positive_hit(attacker, target) -> bool:
    """原版**正向**写法 ``Random(目标敏捷) < 命中点`` 才命中。

    用在两处（与近战 ``melee_hit`` 的 ``命中 < Random(敏捷)`` 差 1 点容差，
    原版两处写法本来就不一致，这里分别保留）：
    - ``DirectAttack``（ObjBase.pas:21978）：刺杀/半月扫到的**副目标**；
    - 怪物远程 ``TSpitSpider.SpitAttack`` / ``TArrowMonster``（ObjMon.pas:699/829/890）。
    """
    return delphi_random(speed_point(target)) < hit_point(attacker)


# ---------------------------------------------------------------- 世界


def _collect_buffs(p, now: int) -> list[dict]:
    """收集玩家当前生效的增益/减益，供 HUD 状态栏倒计时渲染（本服功能）。

    每项 = {"k": 稳定键, "remain": 剩余毫秒}。显示名/配色由前端表观
    （StatusBars.mjs BUFF_DEFS）——服务器带宽窄（2026-11-29 约束），消息
    只带键与数值，不重复传中文文案。字段语义与服务端判定同源：
    - poison 红毒（掉血，剩余 = 剩余跳数 × POISON_INTERVAL_MS）
    - poisonArmor 绿毒（+受伤 20%）/ stone 麻痹（禁施法）
    - shield 魔法盾 / hidden 隐身 / acBuff 神圣战甲 / macBuff 幽灵盾
    - status1..6 状态药水（原版 6 槽：DC/MC/SC/攻速/MaxHP/MaxMP）
    """
    out: list[dict] = []

    def add(key: str, until: int) -> None:
        remain = int(until) - now
        if remain > 0:
            out.append({"k": key, "remain": remain})

    ticks = getattr(p, "poison_ticks", 0)
    if ticks > 0:
        # 红毒倒计时：剩余跳数 × 2.5s（_apply_poison 每跳递减 ticks）。
        add("poison", getattr(p, "last_poison_at", now) + ticks * POISON_INTERVAL_MS)
    add("poisonArmor", getattr(p, "poison_armor_until", 0))
    add("stone", getattr(p, "stone_until", 0))
    add("shield", getattr(p, "shield_until", 0))
    add("hidden", getattr(p, "hide_until", 0))
    add("acBuff", getattr(p, "ac_buff_until", 0))
    add("macBuff", getattr(p, "mac_buff_until", 0))
    sa, su = getattr(p, "status_arr", []), getattr(p, "status_until", [])
    for i in range(min(6, len(sa), len(su))):
        if sa[i] > 0:
            add(f"status{i + 1}", su[i])
    return out


class GameWorld(WorldExtra):
    def __init__(self, config: ServerConfig, db: Database):
        self.config = config
        self.db = db
        self.item_templates = db.load_item_templates()
        self.monster_templates = db.load_monster_templates()
        self.magic_templates = db.load_magic_templates()

        self.maps: dict[str, GameMap] = {}
        self.actors: dict[int, Actor] = {}
        # §298 P0：尸体 3 分钟 MakeGhost 后，MonGen 补刷（D601 6min / D001
        # 8min）还没到点的怪暂存在这里，保留 pending_respawn / respawn_at，
        # 由 _respawn_dead 到点兑现。不在 actors 里 → 不参与 AI/视野/复活僵尸。
        self._ghost_respawns: dict[int, Monster] = {}
        self.players_by_name: dict[str, Player] = {}
        # 旁观者血条同步：玩家 hp 变化时向周围广播（见 _sync_player_hp）
        self._hp_sync_cache: dict[int, tuple[int, int]] = {}
        self._hp_sync_at = 0
        self._last_despawn_check = 0
        self.ground_items: dict[int, dict] = {}
        # 挖矿矿点存量（原版 TStoneMineEvent，Event.pas:84-94）：键 (地图, x, y)
        # 值 [剩余量, 生成/补矿 tick]。存量创建时 Random(200)，挖空 10 分钟后
        # AddStoneMine 补 Random(80)。只对 MINE/MINE2 标志地图生效。
        self.mine_state: dict[tuple[str, int, int], list] = {}
        # 挖掘留下的碎石堆（原版 TPileStones / ET_PILESTONES，Event.pas:155-164）：
        # 键 (地图, x, y) → [EventParam(1..5), 到期 tick]。命中时新建或 +1，
        # 5 分钟无人再挖即消失；前端按本地计时清理，不额外发 hide 消息省带宽。
        self.pile_state: dict[tuple[str, int, int], list] = {}
        # 僵尸出土洞（原版 g_EventManager 的 ET_DIGOUTZOMBI 事件，ObjMon.pas:1214）：
        # 键 (地图, x, y) → 到期 tick(ms)。NEEDHOLE 图（尸王殿 Q004）的门只允许
        # 踩在有洞的格子上通过（ObjBase.pas:20237），洞由 race95 出土时登记。
        self.hole_state: dict[tuple[str, int, int], int] = {}
        self._id_gen = itertools.count(1)
        # 装备耐久耗尽「爆掉」回调（用户 2026-11-25 要求挂机日志记录）：
        # OfflineAgentManager 注册后，wear 归零清槽时写一条 item_broken 事件。
        # 签名 fn(player, slot:int, item:dict)；异常一律吞掉，不许影响战斗。
        self.on_item_break = None
        self._item_seq = itertools.count(max(1_000_000, db.max_item_make_index() + 1))
        self.day_bright = day_bright_for_hour(datetime.now().hour)
        self._last_day_check = 0

        sp = parse_start_point(config.envir_dir / "StartPoint.txt")
        self.start_x, self.start_y = sp.x, sp.y
        self.default_map = GameMap(read_map(sp.map_id, config.map_dir, config.mods))
        self.maps[self.default_map.name] = self.default_map
        # 全部出生点登记（原版 CheckHomePos 用：走到出生点 ±50 格内即搬家，
        # 回城卷/死亡回城回的就是这个动态家点；ObjBase.pas:13103-13121）
        self.start_points = parse_start_points(config.envir_dir / "StartPoint.txt")
        self._home_check: dict[int, int] = {}   # player_id -> 上次检查时刻
        # 活动临时复活点（通用能力，mod 通过它把参与者复活到安全区）：
        # 角色名 -> (map_id, x, y)。存在 GameWorld 而非 Player 上——玩家死亡后
        # 是重登复活、新建 Player 对象，挂在玩家身上的标记会丢。复活分支
        # （service.enterGame）优先查此表，活动结束由 mod 清除，非活动期为空
        # 则完全走原版 home 逻辑，零全局影响。
        self.event_revive_points: dict[str, tuple[str, int, int]] = {}

        # 活动状态登记表（通用能力，mod 专用，HANDOFF-MODS §10.7）：event_id ->
        # 快照 dict（id/title/phase/ends_at_ms/bgm/bgmUrl/hint/details）。
        # 只存不推：推送只发生在登录单播（push_event_status）与 mod 更新快照
        # 时的全服广播（set_event_state）；ends_at_ms 在发送时换算成 remaining
        # 秒数，客户端本地自走，绝不轮询网络。
        self.event_states: dict[str, dict] = {}

        self.available_maps = scan_available_maps(config.map_dir, config.mods)
        # 磁盘文件名大小写不统一（d710.map / D701.map），MapInfo.txt 里的
        # gate id 也不统一（D710 / D701）。Windows 文件系统不敏感所以一直
        # 没暴露，Linux 部署会整条门被丢弃（石墓 D710、地牢 D601 等）。
        # 存在性判断一律走小写集合；gate / map 的 id 本身保留 MapInfo 原始
        # 大小写，因为 map_titles / map_flags / mini_index 的 key 就是它。
        self._available_lower = {m.lower() for m in self.available_maps}
        info: MapInfo = parse_map_info(config.envir_dir / "MapInfo.txt", config.mods)
        self.map_titles = info.titles
        self.map_flags = info.flags          # DARK / DAY / MINE 等地图标志
        # 与 Java 一致：两端都没有 .map 文件的连接不生效。
        self.gates_by_src: dict[str, list[Gate]] = {}
        kept = 0
        for g in info.gates:
            if (g.src_map.lower() not in self._available_lower
                    or g.dst_map.lower() not in self._available_lower):
                continue
            self.gates_by_src.setdefault(g.src_map, []).append(g)
            kept += 1
        print(f"[world] loaded {len(info.titles)} map defs, {kept} gates")

        # 大地图入口只标「可探索区域」（洞穴/野外大图，用户约定：主城村庄
        # 进房间的入口不显示）。判据 = 目标图 max(w,h) >= 100：房间图实测
        # 最大 55（皇宫 51x55），洞穴/野外最小 200（D401 200x200），中间无
        # 过渡，阈值取 100 稳分离。尺寸只读 .map 头 4 字节。
        self.cave_maps: set[str] = set()
        for _gs in self.gates_by_src.values():
            for _g in _gs:
                if _g.dst_map not in self.cave_maps:
                    _s = map_size(_g.dst_map, config.map_dir, config.mods)
                    if _s and max(_s) >= 100:
                        self.cave_maps.add(_g.dst_map)
        # 洞穴系列必经大厅（石墓入口 / 祖玛大殿）显式纳入，见 BIGMAP_EXTRA_ENTRIES 注释。
        # 必须两端 .map 都存在才加，避免标注指向不存在的图。
        for _mid in BIGMAP_EXTRA_ENTRIES:
            if _mid.lower() in self._available_lower:
                self.cave_maps.add(_mid)

        self.map_mini_index = parse_mini_map(config.envir_dir / "MiniMap.txt", config.mods)
        print(f"[world] loaded {len(self.map_mini_index)} minimap entries")
        self.mon_gen_entries: list[MonGen] = parse_mon_gen(
            config.envir_dir / "MonGen.txt", config.mods)
        self.notice_lines = parse_notice(config.notice_file)
        self.spawn_monsters(self.default_map)
        self.init_extra()
        # 我本沉默私服内容剥离（config/content_policy.json）
        from .content_filter import ContentPolicy, filter_world
        self.content_policy = ContentPolicy.load(config.root)
        self.content_filter_stat = filter_world(self.content_policy, self)
        if self.content_policy.enabled:
            s = self.content_filter_stat
            # items/monsters 在 db 层已从源头过滤（这里为 0 是正常的，看 db 日志）
            print(f"[world] content policy: -maps={s['maps']} -spawns={s['mon_gen']} "
                  f"-npcs={s['npcs']} high_drop_reset={len(s['high_drop'])}")

    # ---- id / 生命周期 -------------------------------------------------

    def new_id(self) -> int:
        return next(self._id_gen)

    def next_item_make_index(self) -> int:
        return next(self._item_seq)

    def player(self, name: str) -> Player | None:
        return self.players_by_name.get(name)

    def players(self) -> list[Player]:
        return list(self.players_by_name.values())

    def online_count(self) -> int:
        return len(self.players_by_name)

    def monster_count(self) -> int:
        return sum(1 for a in self.actors.values() if isinstance(a, Monster) and a.alive)

    def add_actor(self, actor: Actor, game_map: GameMap | None = None) -> None:
        self.actors[actor.id] = actor
        (game_map or actor.map or self.default_map).add(actor)

    def add_player(self, p: Player) -> None:
        self.actors[p.id] = p
        self.players_by_name[p.name] = p
        if p.map is not None:
            p.map.add(p)

    def remove_player(self, p: Player) -> None:
        # 主人登出 = 原版 m_boGhost：宝宝 1 秒后 MakeGhost（ObjBase.pas:3986），
        # 不清理的话骷髅会永远留在原地，主人下次上线还带着旧的召唤 id。
        for sid in list(p.summon_ids):
            summon = self.actor(sid)
            if isinstance(summon, Monster) and summon.alive:
                self.remove_summon(summon)
        p.summon_ids.clear()
        self.actors.pop(p.id, None)
        self.players_by_name.pop(p.name, None)
        self._home_check.pop(p.id, None)
        if p.map is not None:
            p.map.remove(p.id)

    def remove_actor(self, actor_id: int) -> None:
        a = self.actors.pop(actor_id, None)
        if a is None:
            return
        if a.map is not None:
            a.map.remove(actor_id)
            self.broadcast_around(a.map, {"type": "entityRemove", "id": actor_id},
                                  a.x, a.y, SIGHT_RANGE)

    # ---- 刷怪 -----------------------------------------------------------

    def _free_near(self, game_map: GameMap, cx: int, cy: int, radius: int) -> tuple[int, int] | None:
        r = max(0, radius)
        for _ in range(50):
            x = cx + (random.randint(-r, r) if r > 0 else 0)
            y = cy + (random.randint(-r, r) if r > 0 else 0)
            if game_map.can_walk(x, y) and not game_map.occupied(x, y):
                return x, y
        return (cx, cy) if game_map.can_walk(cx, cy) else None

    def _front_near(self, game_map: GameMap, cx: int, cy: int,
                    direction: int) -> tuple[int, int] | None:
        """正前方一格（原版 ``GetFrontPosition``，ObjBase.pas:4298）。

        召唤物落点用它：``TBaseObject.MakeSlave`` 先 ``GetFrontPosition`` 再
        ``RegenMonsterByName``（7167-7168），所以骷髅总是出现在主人面朝的那一格，
        不是随机撒在周围。正前方被占/不可走时退回 ``_free_near`` 兜底。
        """
        dx, dy = direction_delta(direction)
        fx, fy = cx + dx, cy + dy
        if (game_map.inside(fx, fy) and game_map.can_walk(fx, fy)
                and not game_map.occupied(fx, fy)):
            return fx, fy
        return self._free_near(game_map, cx, cy, 2)

    def _back_near(self, game_map: GameMap, cx: int, cy: int,
                   direction: int) -> tuple[int, int] | None:
        """背后一格（原版 ``GetBackPosition``，ObjBase.pas:22583）：宝宝瞬移落点。

        背后被墙/被占时逐步扩大搜索（原版 ``SpaceMove`` 的 ``GetRandXY`` 也是
        找不到可走点就继续挪，直到 201 次），保证宝宝真能跟过来而不是留在原地。
        """
        dx, dy = direction_delta((direction + 4) & 7)
        bx, by = cx + dx, cy + dy
        if (game_map.inside(bx, by) and game_map.can_walk(bx, by)
                and not game_map.occupied(bx, by)):
            return bx, by
        for radius in (1, 2, 3, 4, 6, 8):
            for ddx in range(-radius, radius + 1):
                for ddy in range(-radius, radius + 1):
                    if max(abs(ddx), abs(ddy)) != radius:
                        continue
                    x, y = cx + ddx, cy + ddy
                    if (game_map.inside(x, y) and game_map.can_walk(x, y)
                            and not game_map.occupied(x, y)):
                        return x, y
        return None

    def spawn_monsters(self, game_map: GameMap) -> int:
        # 按地图倍率（config/server.properties 的 world.spawnRates）：只放大
        # MonGen 数量栏，不动 gamedata。死亡重生是 1 只死怪补 1 只新怪
        # （_respawn_dead），所以首刷放大后稳态密度自然保持同倍率。
        raw_rates = getattr(self.config, "world_spawn_rates", None) or {}
        # 配置解析已转小写；这里再归一化一次，兼容测试/脚本直接替换 config 的注入方式。
        rates = {str(k).lower(): v for k, v in raw_rates.items()}
        spawn_rate = max(0.0, float(rates.get(game_map.name.lower(), 1.0)))
        # 刷怪速度倍率（world.spawnSpeedRates）：>1 刷得更快 = ZenTime÷倍率。
        # 未配置即 1，下面 interval 运算完全不进入，行为与原来逐字一致。
        raw_speed = getattr(self.config, "world_spawn_speed_rates", None) or {}
        speeds = {str(k).lower(): v for k, v in raw_speed.items()}
        spawn_speed = max(0.01, float(speeds.get(game_map.name.lower(), 1.0)))
        base_total = sum(max(e.count, 0) for e in self.mon_gen_entries
                         if e.map_id == game_map.name)
        spawned = 0
        for entry in self.mon_gen_entries:
            if entry.map_id != game_map.name:
                continue
            t = self.monster_templates.get(entry.monster_name)
            if t is None:
                continue
            # 倍率为 1 时逐字沿用 MonGen 原值；>1 四舍五入、<1 向下取整但保底 1 只。
            raw_count = max(entry.count, 0)
            if spawn_rate == 1.0:
                count = raw_count
            elif spawn_rate > 1.0:
                count = int(raw_count * spawn_rate + 0.5)
            else:
                # 保底很重要：教主/守卫/0 版怪的 count 都是 1，纯向下取整会让
                # 0.5 倍就没教主、0.25 倍有 24/42 条记录完全不刷。MonGen 写了
                # 条目就代表这张图该有这种怪，降密度不该把 Boss 一起抹掉。
                count = max(1, int(raw_count * spawn_rate)) if raw_count > 0 else 0
            if count <= 0:
                continue
            # 原版 RegenMonsters（UsrEngn.pas:34055-34110）落点两分支：
            #   Random(100) < SmallZenRate → 整群先抽一个中心点，逐只 ±10 聚在其周围；
            #   否则逐只在 (X±Area, Y±Area) 独立散布。
            # 中心点按**记录级**抽一次（原版 zzx/zzy 在逐只循环外），
            # 聚堆才有「一群怪挤在一起」的效果。开图首刷与补怪共用；
            # 本服首刷一次造满（原版靠 ZenLimitTime=5ms 分帧补满，最终满编一致）。
            rate = max(min(entry.small_zen_rate, 100), 0)
            area = max(entry.range_, 0)
            cluster_at: tuple[int, int] | None = None
            if area > 0 and random.random() * 100 < rate:
                zzx = entry.x - area + random.randint(0, area * 2)
                zzy = entry.y - area + random.randint(0, area * 2)
                cluster_at = (zzx, zzy)
            for _ in range(count):
                pos = self._mon_gen_pos(game_map, entry, area, cluster_at)
                if pos is None:
                    continue
                iv = entry.interval_min * 60_000 if entry.interval_min > 0 else 0
                if iv > 0 and spawn_speed != 1.0:
                    # >1 刷得更快（间隔÷倍率）；下限 1 秒防误配把双核机器刷爆。
                    # _respawn_dead 会继承 respawn_interval_ms，一处覆盖首刷与死后补怪。
                    iv = max(1000, int(round(iv / spawn_speed)))
                self._spawn_monster(game_map, t, pos[0], pos[1], iv,
                                    spawn_area=entry.range_)
                spawned += 1
        if spawned:
            print(f"[world] map={game_map.name} {game_map.width}x{game_map.height}, "
                  f"spawned monsters={spawned}"
                  + (f" (spawnRate x{spawn_rate:g}: MonGen {base_total} -> {spawned})"
                     if spawn_rate != 1.0 else "")
                  + (f" (spawnSpeed x{spawn_speed:g}: ZenTime÷倍率)"
                     if spawn_speed != 1.0 else ""))
        game_map.mon_spawned = True
        return spawned

    def _mon_gen_pos(self, game_map: GameMap, entry, area: int,
                     cluster_at: tuple[int, int] | None) -> tuple[int, int] | None:
        """MonGen 记录的单只补怪落点（原版 RegenMonsters 两分支直译）。

        cluster_at 非 None（SmallZenRate 命中）：落点 = 群中心 ±10 聚堆；
        否则：在 Area 方形内独立散布。落点必须可走且未被占。
        """
        for _ in range(12):   # 有限尝试：找不到空位就放弃（原版 AddCreature 返回 nil 同效）
            if cluster_at is not None:
                cx = cluster_at[0] - 10 + random.randint(0, 19)
                cy = cluster_at[1] - 10 + random.randint(0, 19)
            elif area <= 0:
                cx, cy = entry.x, entry.y
            else:
                cx = entry.x - area + random.randint(0, area * 2)
                cy = entry.y - area + random.randint(0, area * 2)
            x, y = max(0, cx), max(0, cy)
            if game_map.inside(x, y) and game_map.can_walk(x, y) \
                    and not game_map.occupied(x, y):
                return x, y
        return None

    def _is_rare_variant(self, name: str) -> bool:
        """黄圈高爆怪判定（用户 2026-11-29）：RARE_MOBS 名单，或「名以 0 结尾
        且去掉尾 0 后的基名存在怪物模板」（骷髅战将0→骷髅战将、僵尸10→僵尸1、
        祖玛卫士00→祖玛卫士0）。这类怪 MonItems 已按 ×10 烘焙（或本服自定义
        高爆表），不得再叠加程序侧 5% 精英（否则 10×5=50 倍、周末再 ×2=100 倍，
        正是玩家反馈「比 10 倍感觉高很多」的根因）。"""
        if name in RARE_MOBS:
            return True
        return (is_rare_mob_name(name)
                and (name[:-1] in self.monster_templates))

    def _spawn_monster(self, game_map: GameMap, t, x: int, y: int,
                       respawn_interval_ms: int = 0, allow_elite: bool = True,
                       spawn_area: int = 0) -> Monster:
        cfg = getattr(self, "config", None)
        # 精英怪（用户 2026-11-23 新增，原版无）：天然刷怪按 elite.rate 掷骰。
        # 只作用于「有战斗力的怪」——血量<=0 / 经验<=0 的摆设怪（练功师等）
        # 变精英毫无意义，还会污染 HUD，直接跳过。
        # 0版稀有怪（用户 2026-11-29）：掉落表已按 ×10 烘焙（或 176 原表自带
        # 高爆），若再中 5% 精英会被 elite.dropMult 叠乘（10×5=50 倍，周末
        # 活动再 ×2=100 倍），爆率口径彻底失真。0版怪一律不参与精英掷骰——
        # 判定「名以 0 结尾且去 0 基名存在模板」（骷髅战将0→骷髅战将、
        # 僵尸10→僵尸1），比逐名列举可靠。
        # 守卫型怪（原版 SUPREGUARD=11 / PETSUPREGUARD=12 /
        # ARCHER_POLICE=20 / RC_ARCHERGUARD=112，见 util.GUARD_RACES）是
        # 城堡/NPC 守卫，不参与玩家向的精英机制（用户 2026-11-29：弓箭守卫
        # 不该刷出绿圈精英）。放在这里统一拦，天然刷怪/脚本 MonGen/GM
        # @刷怪 三条路径都覆盖。
        elite = bool(allow_elite and cfg and getattr(cfg, "elite_rate", 0) > 0
                     and t.hp > 0 and t.exp > 0
                     and t.race not in GUARD_RACES
                     and not self._is_rare_variant(t.name)
                     and random.random() < float(cfg.elite_rate))
        hp = t.hp
        exp = t.exp
        m = Monster(id=self.new_id(), name=t.name,
                    x=x, y=y, dir=4,
                    hp=hp, max_hp=hp, mp=t.mp, max_mp=t.mp,
                    level=t.level, race=t.race, race_img=t.raceImg, appr=t.appr,
                    template=t, spawn_x=x, spawn_y=y,
                    respawn_interval_ms=respawn_interval_ms, elite=elite,
                    spawn_map=game_map,          # 重生回原图；漏设会全刷回默认图（比奇省）
                    spawn_area=max(spawn_area, 0))
        m.exp = exp
        if elite:
            # HP/经验直接改实例值；攻击加成走 slave_dc_bonus（roll_attack 会加），
            # 复用既有字段避免给攻击结算链路再加分支。
            mult_hp = float(getattr(cfg, "elite_hp_mult", 2.0))
            mult_exp = float(getattr(cfg, "elite_exp_mult", 3.0))
            mult_dc = float(getattr(cfg, "elite_dc_mult", 1.5))
            m.max_hp = max(1, int(round(t.hp * mult_hp)))
            m.hp = m.max_hp
            m.exp = max(1, int(round(t.exp * mult_exp)))
            m.slave_dc_bonus = max(0, int(round(max(t.dc, t.maxDc) * (mult_dc - 1.0))))
        init_meat_quality(m)
        self._init_race_traits(m, t)
        self.add_actor(m, game_map)
        return m

    def regen_monster_by_name(self, map_id: str, x: int, y: int, name: str) -> bool:
        """原版 ``UserEngine.RegenMonsterByName``（NPC 脚本 MonGen / MakeSlave）：
        按名字查模板刷一只；模板或地图不存在静默失败（返回 False）。"""
        t = self.monster_templates.get(name)
        if t is None:
            return False
        game_map = self.get_or_load_map(map_id)
        if game_map is None:
            return False
        pos = None
        # 落点自指定格起环形全扫描（原版 MonGen 玩家语境下怪挤在测验小屋，
        # 随机尝试会在高密度时漏放；环形扫描保证只要还有空格就能放下）。
        for radius in range(0, 13):
            for dx in range(-radius, radius + 1):
                for dy in range(-radius, radius + 1):
                    if max(abs(dx), abs(dy)) != radius:
                        continue
                    px, py = x + dx, y + dy
                    if (game_map.inside(px, py) and game_map.can_walk(px, py)
                            and not game_map.occupied(px, py)):
                        pos = (px, py)
                        break
                if pos is not None:
                    break
            if pos is not None:
                break
        if pos is None:
            return False
        # interval=-1：一次性造怪不排重生（原版 AddCreatureSysop，ObjNpc.pas:1300）
        self._spawn_monster(game_map, t, pos[0], pos[1],
                            respawn_interval_ms=-1)
        return True

    def count_map_monsters(self, map_id: str) -> int:
        gm = self.maps.get(map_id)
        if gm is None:
            return 0
        return sum(1 for a in gm.actors.values()
                   if isinstance(a, Monster) and a.alive)

    def count_map_humans(self, map_id: str) -> int:
        return sum(1 for p in self.players_by_name.values()
                   if p.map is not None and p.map.name == map_id)

    def start_time_recall(self, p: Player, minutes: int) -> None:
        """原版 ``TPlayObject`` 脚本 ``TimeRecall``（ObjNpc.pas:7800-7806）：
        记录玩家当前 map/x/y，n 分钟后 SpaceMove 送回。取消点只有两处：
        到期执行本身、重登（新 Player 对象字段重置）；脚本 ``map`` 换图
        **不**取消（原版取消在 BaseObjectMove，回城类传送才走它）。"""
        p.time_recall = {"map": p.map.name if p.map else "",
                         "x": p.x, "y": p.y,
                         "expire": now_ms() + max(minutes, 0) * 60_000}

    def _tick_time_recall(self, p: Player, now: int) -> None:
        """原版 ObjBase.pas:6440-6443：到期 SpaceMove 回记录点。"""
        tr = p.time_recall
        if not tr or now < int(tr["expire"]):
            return
        p.time_recall = None
        if self.space_move(p, tr["map"], int(tr["x"]), int(tr["y"])) is not None:
            if p.session is not None:
                p.session.send_json(self.map_snapshot(p, "changeMap"))
                self.broadcast_entity_add(p)
                self.space_move_show(p)

    def _tick_pk(self, p: Player, now: int) -> None:
        """PK 点衰减 + 灰名到期（原版 ObjBase.pas:7719-7724 / :2866-2870）。

        - 在线每 ``config.pk_decay_interval_ms`` 毫秒 ``DecPkPoint(1)``，离线不补算。
          原版 ObjBase.pas:7719 是 2 分钟/点；用户 2026-11-22 认为偏长，主动
          偏离改默认 15 秒/点（配置 pk.decayIntervalSec，设回 120 即恢复原版）。
          ``pk_decay_at`` 为 0（读档/新角色）时以当前时刻为基准，避免一上线
          就把积攒的离线时间一次性扣掉（原版也没有离线补算）。
        - 灰名 60 秒到期清 ``BoIllegalAttack``，并通过 RM_CHANGENAMECOLOR
          刷新名字颜色（本项目广播 entityAdd 让周围重绘）。
        """
        changed = False
        if p.illegal_attack_until and now >= p.illegal_attack_until:
            p.illegal_attack_until = 0
            changed = True
        if p.pk_point > 0:
            if not p.pk_decay_at:
                p.pk_decay_at = now
            elif now - p.pk_decay_at >= self.config.pk_decay_interval_ms:
                p.pk_decay_at = now
                p.pk_point -= 1
                changed = True
        elif p.pk_decay_at and p.pk_point <= 0:
            p.pk_decay_at = 0
        if changed:
            # 名字颜色（黄→白/灰→白）要即时反映给周围玩家。
            self.broadcast_entity_add(p)

    def clear_map_monsters(self, map_id: str) -> int:
        """原版脚本 ``MonClear``（MapMonster 清怪）：直接移除活怪（无尸体无掉落）。"""
        gm = self.maps.get(map_id)
        if gm is None:
            return 0
        removed = 0
        for a in [a for a in gm.actors.values()
                  if isinstance(a, Monster) and a.alive]:
            gm.remove(a.id)
            self.actors.pop(a.id, None)
            self.broadcast_around(gm, {"type": "entityRemove", "id": a.id},
                                  a.x, a.y, SIGHT_RANGE)
            removed += 1
        # §298 P0：尸体已 MakeGhost 的待补刷怪不在 gm.actors 里，清图时同步
        # 丢弃，否则 respawn_at 到点会往已清空的图凭空补怪（双刷 / 容器泄漏）。
        for gid, ghost in list(self._ghost_respawns.items()):
            home = ghost.spawn_map or self.default_map
            if home is gm or (home is not None and home.name == map_id):
                self._ghost_respawns.pop(gid, None)
        return removed

    # ---- 地图 -----------------------------------------------------------

    FIGHT_ZONE_FLAGS = frozenset({"FIGHT", "FIGHT3"})

    def get_or_load_map(self, name: str) -> GameMap | None:
        if not name:
            return self.default_map
        if name in self.maps:
            return self.maps[name]
        if name.lower() not in self._available_lower:
            return None
        game_map = GameMap(read_map(name, self.config.map_dir, self.config.mods))
        self.maps[name] = game_map
        self.spawn_monsters(game_map)
        return game_map

    def gate_at(self, map_id: str, x: int, y: int) -> Gate | None:
        return next((g for g in self.gates_by_src.get(map_id, ())
                     if g.src_x == x and g.src_y == y), None)

    def map_flags_of(self, map_name: str) -> frozenset[str]:
        """按 MapInfo 标志集查询（地图 id 磁盘/配置大小写不一，见 __init__ 注释）。"""
        if not map_name:
            return frozenset()
        flags = self.map_flags.get(map_name)
        if flags:
            return flags
        ml = map_name.lower()
        for k, v in self.map_flags.items():
            if k.lower() == ml:
                return v
        return frozenset()

    def in_fight_zone(self, obj) -> bool:
        """原版 MapInfo ``FIGHT``/``FIGHT3`` 竞技场标志（LocalDB.pas:584/:589
        → Flag.boFIGHTZone/boFIGHT3Zone）。Die（ObjBase.pas:20884-20885/:20983-
        20985）与 SetPKFlag（:21224-21225）都以**该对象所在地图**的这两个标志
        豁免 PK 加值、死亡掉落与灰名。对象无地图（掉线瞬间等）按非竞技场处理。"""
        m = getattr(obj, "map", None)
        if m is None:
            return False
        return bool(self.FIGHT_ZONE_FLAGS & self.map_flags_of(m.name))

    def hole_at(self, map_name: str, x: int, y: int, now: int | None = None) -> bool:
        """格上是否有未过期出土洞（到期顺带清除，原理事件到点移除）。"""
        until = self.hole_state.get((map_name, x, y), 0)
        if until <= 0:
            return False
        if (now if now is not None else now_ms()) >= until:
            self.hole_state.pop((map_name, x, y), None)
            return False
        return True

    def gate_open(self, p: "Player", gate: Gate, now: int | None = None) -> bool:
        """踩门可否传送。原版 ObjBase.pas:20237：目标图 NEEDHOLE 时，脚下格必须
        存在 ET_DIGOUTZOMBI 洞（race95 出土登记，5 分钟），否则踩了等于没踩。
        GM 放行是本项目调试便利（截图/验证），原版无对应物。"""
        if "NEEDHOLE" not in self.map_flags_of(gate.dst_map):
            return True
        if getattr(p, "is_gm", False):
            return True
        return self.hole_at(gate.src_map, p.x, p.y, now)

    def noreconnect_target(self, map_name: str) -> str | None:
        """NORECONNECT(x) 标志 → x。原版 ObjBase.pas:16607-16608：登录时所在图
        带该标志则 MapRandomMove 到指定图（尸王殿掉线重登不落殿内，随机落 D406）。"""
        for f in self.map_flags_of(map_name):
            if f.startswith("NORECONNECT(") and f.endswith(")"):
                t = f[len("NORECONNECT("):-1].strip()
                return t or None
        return None

    def change_map(self, p: Player, dst_map_id: str, x: int, y: int) -> GameMap | None:
        target = self.get_or_load_map(dst_map_id)
        if target is None:
            return None
        if p.map is not None:
            p.map.remove(p.id)
        p.x, p.y = x, y
        target.add(p)
        self._follow_summons(p)
        self.player_entered(p)
        # 原版 SM_CHANGEMAP 后客户端 CancelAction 停住动作；这里用短锁拦下
        # 换图消息到达前已在网络中的 move，否则会落在新地图继续走，
        # 容易一脚踩中紧邻落点的回程门被弹回（例如 D401 (76,15) ↔ D411 (60,7)）。
        p.map_change_at = now_ms()
        return target

    # ---- 传送（SpaceMove，与过门不同：过门 EnterAnotherMap 无特效） --------

    def space_move(self, p: Player, dst_map_id: str, x: int, y: int,
                   variant: int = 0) -> GameMap | None:
        """原版 ``TBaseObject.SpaceMove``（ObjBase.pas:4359）两段传送特效。

        - 离开前 ``RM_SPACEMOVE_FIRE`` → 客户端 ``SM_SPACEMOVE_HIDE``：
          ``TScrollHideEffect.Create(250, 10, x, y, self)``（magic 库 250-259，
          10 帧 × 30ms，固定在旧坐标格）+ 音 ``s_spacemove_out(109)``
          （Client\\Actor.pas:1635）。
        - 到达后由调用方先发 changeMap 快照，再调 :meth:`space_move_show`：
          ``nInt=1 → RM_SPACEMOVE_SHOW2(1600)``, 否则 ``RM_SPACEMOVE_SHOW(260)``，
          ``TCharEffect.Create(..., 10, self)`` 10 帧 × 30ms 跟随角色 +
          音 ``s_spacemove_in(110)``（Actor.pas:1645-1658）。
        variant=1 只给瞬息移动技能与宝宝跟随（ObjMon.pas:494 等），其余
        （随机/回城卷 EatUseItems Shape1/3、GM 移动、NPC 脚本 MOVE）都是 0。

        消息顺序（对移动者本人）：spaceMoveHide → changeMap 快照 → spaceMoveShow。

        残影修复（A2）：先把目标地图解析成功，**再**发离场的 entityRemove /
        spaceMoveHide。旧实现先广播 remove 再 change_map，地图不存在/加载失败
        时人其实没走成，但周围玩家已被通知移除该实体——本人还在原地继续动，
        客户端留下一具永久残影，只能靠走动重拉视野才恢复。
        离场的 remove 走 :meth:`broadcast_around` 的 seen 定向分支，不再受
        半径过滤漏发（见过他的人一定收到，即使此刻刚好 >12 格）。
        """
        if self.get_or_load_map(dst_map_id) is None:
            return None
        self.broadcast_around(p.map, {"type": "entityRemove", "id": p.id},
                              p.x, p.y, SIGHT_RANGE)
        self.broadcast_around(p.map, {"type": "spaceMoveHide", "x": p.x, "y": p.y,
                                      "variant": variant}, p.x, p.y, SIGHT_RANGE)
        return self.change_map(p, dst_map_id, x, y)

    def space_move_show(self, p: Player, variant: int = 0) -> None:
        """SpaceMove 第二段：新地图上的现身特效（SM_SPACEMOVE_SHOW/SHOW2）。"""
        self.broadcast_around(p.map, {"type": "spaceMoveShow", "x": p.x, "y": p.y,
                                      "variant": variant}, p.x, p.y, SIGHT_RANGE)

    def try_move(self, a: Actor, direction: int) -> bool:
        dx, dy = direction_delta(direction)
        nx, ny = a.x + dx, a.y + dy
        a.dir = direction
        game_map = a.map
        if game_map is None or not game_map.inside(nx, ny):
            return False
        if game_map.is_door(nx, ny) and not game_map.is_door_open(nx, ny):
            if not isinstance(a, Player):
                return False
            game_map.open_door(nx, ny, now_ms())
            self.broadcast_around(game_map, {"type": "door", "x": nx, "y": ny, "open": True},
                                  nx, ny, SIGHT_RANGE)
        if not game_map.can_walk(nx, ny):
            return False
        if game_map.occupied(nx, ny):
            return False
        # 原版移动消耗回血进度：走一步 Dec(HealthTick,10)=200ms（__Walk
        # ObjBase.pas:8995），跑一步 Dec(HealthTick,60)=1200ms、SpellTick
        # -10（__Run :9049）。挂机来回跑图时几乎不回血，站桩才回。
        if isinstance(a, Player):
            a.health_tick = max(0, a.health_tick
                                - (RUN_REGEN_PENALTY_MS if a.running
                                   else WALK_REGEN_PENALTY_MS))
            if a.running:
                a.spell_tick = max(0, a.spell_tick - 200)
        game_map.reposition(a, nx, ny)
        return True

    # ---- 广播 / 快照 ----------------------------------------------------

    def broadcast_all(self, msg: dict) -> None:
        text = encode(msg)
        for p in self.players_by_name.values():
            if p.session is not None:
                p.session.send_text(text)

    def broadcast_around(self, game_map: GameMap | None, msg: dict,
                         x: int, y: int, radius: int = SIGHT_RANGE) -> None:
        """只遍历图上玩家（``map.players`` 索引），空图零开销直接返回。

        怪物 AI 每次移动/攻击都走这里，大图满怪时旧的「遍历全部实体 +
        isinstance 过滤」是纯浪费 —— 玩家始终是极少数。

        视野同步（残影修复 A1/A2，用户 2026-11-28 报）：对 ``move`` /
        ``entityAdd`` / ``digUp`` / ``entityRemove`` 四类实体消息顺带维护
        观察者 ``o.seen``，保证「服务端记账 == 前端实体表」：

        - ``move``：半径内收到消息的观察者补 ``seen.add(actor.id)``（前端会
          凭消息内嵌的 entity 快照现场建实体，服务端必须同样记账，否则
          seen 与前端天然失同步）；**半径外**但 ``actor.id in o.seen`` 的
          观察者——actor 走出了他的视野而本人站着不动（``update_sight``
          只在观察者自己移动时才跑）——补发一条 ``entityRemove`` 并从
          seen 摘除。这是「残影」的根修。
        - ``entityRemove``：半径外但 seen 仍含该 id 的观察者同样送达（不再
          按半径漏发），并摘除记账。下线（service.on_disconnect）、过门
          （service._move gate）、传送（space_move）、尸体过期
          （_expire_corpses / remove_actor / clear_map_monsters）、挖肉
          藏尸（afk/bots 内的直接调用）等所有走本函数的 remove 一并受益。
        - ``entityAdd`` / ``digUp``：入半径即记账，防止该实体之后走出视野
          时无人补 remove。
        纯文本广播（chat / systemMessage / attack / spell…）mode=0，除一次
        ``msg.get("type")`` 外零额外开销，行为与旧实现完全一致。
        """
        if game_map is None:
            return
        players_map = getattr(game_map, "players", None)
        if players_map is not None:
            if not players_map:
                return
            targets = players_map.values()
        else:
            # 兼容缺 players 索引的测试 shim
            targets = [a for a in game_map.actors.values() if isinstance(a, Player)]
        text = encode(msg)
        # 消息类别：0=普通 1=move 2=实体出现(entityAdd/digUp) 3=实体移除
        mtype = msg.get("type")
        mode, sid = 0, -1
        if mtype == "move":
            mid = msg.get("id")
            if isinstance(mid, int):
                src = self.actors.get(mid)
                # actor 必须仍在该图上才记账（过门/传送瞬间的旧图广播不掺和）
                if src is not None and src.map is game_map:
                    mode, sid = 1, mid
        elif mtype in ("entityAdd", "digUp"):
            ent = msg.get("entity")
            if isinstance(ent, dict) and isinstance(ent.get("id"), int):
                mode, sid = 2, ent["id"]
        elif mtype == "entityRemove":
            mid = msg.get("id")
            if isinstance(mid, int):
                mode, sid = 3, mid
        remove_text = None        # 补发的 remove 文本，惰性 encode 一次
        for o in targets:
            if o.session is None:
                continue
            if max(abs(o.x - x), abs(o.y - y)) <= radius:
                o.session.send_text(text)
                if mode in (1, 2):
                    if o.id != sid:       # 自己的 id 绝不进自己的 seen，
                        o.seen.add(sid)   # 否则 update_sight 差分给自己发 remove
                elif mode == 3:
                    o.seen.discard(sid)
            elif mode in (1, 3) and sid != o.id and sid in o.seen:
                if remove_text is None:
                    remove_text = encode({"type": "entityRemove", "id": sid})
                o.session.send_text(remove_text)
                o.seen.discard(sid)

    def broadcast_move(self, a: Actor) -> None:
        # 原版 SM_WALK / SM_RUN / SM_TURN 每条都携带 TCharDesc.feature+status
        # （ObjBase.pas:5292-5312 / 5430-5460），客户端收到未知 id 会凭 feature
        # 现场创建 actor。这里同样把实体快照附带在 move 里：怪物从视野外
        # （>12 格）走进来时，站着的玩家只收得到 move（update_sight 只在玩家
        # 自己移动时才跑）——没有 entity 就是「怪已贴身砍人（有挨打音效）
        # 但看不见、一动才出现」的直接原因。
        self.broadcast_around(a.map, {"type": "move", "id": a.id, "x": a.x, "y": a.y,
                                      "dir": a.dir, "run": a.running,
                                      "entity": a.brief_json()}, a.x, a.y)

    def broadcast_entity_add(self, a: Actor) -> None:
        self.broadcast_around(a.map, {"type": "entityAdd", "entity": a.brief_json()}, a.x, a.y)

    def send_system(self, p: Player, text: str, fg: str | None = None,
                    bg: str | None = None) -> None:
        if p.session is None:
            return
        msg = {"type": "systemMessage", "text": text}
        if fg:
            msg["fg"] = fg
        if bg:
            msg["bg"] = bg
        p.session.send_json(msg)

    def send_stats(self, a: Actor, extras: dict | None = None) -> None:
        now = now_ms()
        o: dict[str, Any] = {
            "type": "stats", "id": a.id, "hp": a.hp, "maxHp": a.max_hp,
            "mp": a.mp, "maxMp": a.max_mp, "level": a.level, "exp": a.exp,
        }
        if isinstance(a, Player):
            c = a.combat
            # 原版 SM_ABILITY 一次带全：经验/升级经验/负重/最大负重 都在这条消息里。
            # 旧实现只发 exp 不发 maxExp，客户端 no 升级后永远拿着登录时的旧 MaxExp，
            # EXP 条横竖都不准（面板会出现「当前经验 1183 / 升级经验 400」）。
            o.update(maxExp=a.max_exp,
                     gm=isinstance(a, Player) and a.is_gm,
                     weight=a.bag_weight(self), maxWeight=a.max_weight,
                     shield=a.shield_until > now, hidden=a.hide_until > now,
                     wideHit=a.wide_hit_on, longHit=a.long_hit_on, fireHit=a.fire_hit_on,
                     ac=f"{c.get('acMin', 0)}-{c.get('acMax', 0)}",
                     mac=f"{c.get('macMin', 0)}-{c.get('macMax', 0)}",
                     dc=f"{c.get('dcMin', 0)}-{c.get('dcMax', 0)}",
                     mc=f"{c.get('mcMin', 0)}-{c.get('mcMax', 0)}",
                     sc=f"{c.get('scMin', 0)}-{c.get('scMax', 0)}",
                     # 与 to_player_json 同口径：发完整命中/敏捷点（基础+装备+技能），
                     # 与 melee_hit 判定同源，避免「面板 2 / 实战 16」的割裂。
                     hit=hit_point(a), speed=speed_point(a),
                     # 原版 SM_SUBABILITY 的五项抗性/恢复：换装、吃状态药后 F10
                     # 第二页要实时刷新，不能只靠登录时的 to_player_json 快照。
                     antiMagic=c.get("antiMagic", 0), antiPoison=c.get("antiPoison", 0),
                     poisonRecover=c.get("poisonRecover", 0),
                     healthRecover=c.get("healthRecover", 0),
                     spellRecover=c.get("spellRecover", 0))
        o["poison"] = getattr(a, "poison_ticks", 0) > 0
        o["poisonArmor"] = getattr(a, "poison_armor_until", 0) > now
        if isinstance(a, Monster):
            o["paralyzed"] = a.paralyzed_until > now
        # 状态栏（本服功能 2026-12-10）：玩家侧附带全部增益/减益剩余毫秒，
        # 前端 HUD 状态栏渲染倒计时。只在**非空**时附带（省带宽——窄带服务器
        # 是最高约束），空了发一次 [] 让前端清栏；怪物广播不带（字段本就缺）。
        # remain 是服务器视角的剩余时长，前端按收到的本地时刻起倒数，下一次
        # stats（掉血/回血等本就频繁）自然校准，误差可接受。
        if isinstance(a, Player) and a.session is not None:
            buffs = _collect_buffs(a, now)
            if buffs or a.buffs_sent:
                o["buffs"] = buffs
                a.buffs_sent = bool(buffs)
        if extras:
            o.update(extras)
        if isinstance(a, Player) and a.session is not None:
            a.session.send_json(o)
        else:
            self.broadcast_around(a.map, o, a.x, a.y)

    # ---- 装备持久磨损（原版 DoDamageWeapon / StruckDamage）-----------------

    def send_bag_update(self, p: Player) -> None:
        """``GameService.sendBagUpdate``：全量背包 + 金币 + 快捷栏 + 负重。

        从 GameService 下沉到 GameWorld：装备被磨损/损毁的推送在怪物 AI
        受击路径（wear_struck）里也要发，而怪物 AI 在 world 层。"""
        if p.session is None:
            return
        p.session.send_json({
            "type": "bagUpdate", "gold": p.gold,
            "dress": p.dress_looks(self), "weapon": p.weapon_shape(self),
            "weight": p.bag_weight(self), "maxWeight": p.max_weight,
            "wearWeight": p.wear_weight(self), "handWeight": p.hand_weight(self),
            "maxWearWeight": p.max_wear_weight(), "maxHandWeight": p.max_hand_weight(),
            "quickSlots": [p.quick_slots[i] if p.quick_slot_valid(i) else 0
                           for i in range(len(p.quick_slots))],
            "items": p.items_json(self),
        })

    def send_dura_change(self, p: Player, slot: int, it: dict) -> None:
        """原版 RM_DURACHANGE → SM_DURACHANGE（Grobal2.pas:642 = 642 号消息）：
        客户端 ClientGetDuraChange（ClMain.pas:5125→6132）按装备栏 slot 原地
        更新持久显示，不重建物品。"""
        if p.session is None:
            return
        p.session.send_json({
            "type": "duraChange", "slot": slot,
            "durability": int(it.get("durability", 0)),
            "durabilityMax": int(it.get("durabilityMax", 0)),
        })

    def _report_item_break(self, p: "Player", slot: int, it: dict) -> None:
        """耐久耗尽清槽时通知离线日志（若该玩家正在挂机）。回调异常吞掉。"""
        fn = self.on_item_break
        if fn is None:
            return
        try:
            fn(p, slot, it)
        except Exception:
            pass

    def do_damage_weapon(self, p: Player, amount: int) -> None:
        """原版 ``TCreature.DoDamageWeapon``（火炬 ObjBase.pas:5187-5228）。

        - 持久扣 amount；扣到 ≤ 0 时武器**直接损毁清槽**（SendDelItems +
          ``wIndex := 0``，GameOfMir 里不是留在身上变「已破坏」）；
        - 节流：火炬 :5194/5224 用 ``Round(持久/1000)``（与衣服一致；
          GameOfMir 老版 :18975 是 /1.03，以火炬为准）。
        """
        if p.equipment is None:
            return
        it = p.equipment[U_WEAPON]
        if it is None:
            return
        old = int(it.get("durability", 0) or 0)
        old_point = delphi_round(old / 1000)
        dura = old - amount
        if dura <= 0:
            it["durability"] = 0
            p.equipment[U_WEAPON] = None
            self.send_system(p, "武器持久用完，已损毁。")
            self._report_item_break(p, U_WEAPON, it)
            self.send_bag_update(p)
            return
        it["durability"] = dura
        if delphi_round(dura / 1000) != old_point:
            self.send_dura_change(p, U_WEAPON, it)

    def pvp_block_reason(self, p: Player, target: Player) -> str:
        """玩家对玩家的攻击闸门——**近战与魔法共用这一份**（原
        ``CombatHandlers._pvp_block_reason`` 搬到这里，火墙在 world 侧 tick 也要
        用同一个口径，不能再写第二套）。

        对照原版 ``TBaseObject.IsAttackTarget`` 的 HAM_GROUP 分支
        （ObjBase.pas:21441-21450，队友不可打）与 ``IsProtectTarget``
        （:21258-21330，红名/等级压制）：
        * 和平模式（本服 ``attack_mode == 0``）→ 原版 HAM_PEACE（:21395-21399）
          ``Result := BaseObject.m_btRaceServer >= RC_ANIMAL``，玩家不是动物系
          → 一切攻击手段（含魔法）对玩家无效；
        * 同队 → False；
        * 高级红名不能打低级白名、低级白名不能打高级红名
          （:21308-21325，本服阈值沿用既有 Lv>10 / PKLevel>=2 口径）。
        安全区（:21262）与换图 3 秒保护（:21327）本项目地图无对应标志，
        与近战一致不实现。
        """
        if p is target:
            return "不能攻击自己。"          # 原版 :21341 BaseObject = Self → False
        if p.attack_mode == 0:
            return "和平模式下无法攻击玩家。"
        party = self.party_of(p.id)
        if party is not None and target.id in party.member_ids:
            return "不能攻击队友。"
        me_red = p.pk_point >= RED_NAME_PK_POINT
        tg_red = target.pk_point >= RED_NAME_PK_POINT
        if me_red and p.level > 10 and target.level <= 10 and not tg_red:
            return "对方是低级玩家，不能攻击。"
        if not me_red and p.level <= 10 and tg_red and target.level > 10:
            return "对方等级比你高，无法攻击。"
        return ""

    def mark_illegal_attack(self, attacker: Player, victim: Player, now: int) -> None:
        """原版 ``AddPkHiter``（ObjBase.pas:2824-2837）：白/黄名玩家主动攻击
        另一个白/黄名玩家时，给攻击者置 ``BoIllegalAttack`` 灰名 60 秒。

        灰名的意义：受害者反击杀死攻击者时，``IsGoodKilling``（:2894-2910）
        看到攻击者是灰名 → 判正当防卫，反击者不加 PK 点。红名双方互殴不
        置灰名（原版 `if (PkLevel<2) and (hiter.PkLevel<2)`）。
        """
        if attacker.pk_point >= RED_NAME_PK_POINT or victim.pk_point >= RED_NAME_PK_POINT:
            return
        # 原版 SetPKFlag（ObjBase.pas:21224-21225）：受击者所在图为 FIGHT/FIGHT3
        # 竞技场时不给攻击者置犯罪灰名（m_PEnvir = SetPKFlag 的接收者 = 被打者）。
        if self.in_fight_zone(victim):
            return
        # 受害者已是灰名 = 受害者先动的手，这里攻击者是反击方，不再置灰名。
        if victim.illegal_attack_until > now:
            return
        attacker.illegal_attack_until = now + ILLEGAL_ATTACK_MS

    def wear_struck(self, target: Player, damage: int,
                    attacker: "Actor | None" = None) -> None:
        """原版 ``TCreature.StruckDamage``（火炬 ObjBase.pas:3464-3575）：被击中
        且伤害 > 0 时装备磨损——先对衣服（U_DRESS）固定磨损 ``Random(10)+5``
        （:3487），再对 i=1..11 各槽 1/8 概率磨损同量（:3527：**从 1 起**，衣服
        不再二次磨损；**跳过 U_BUJUK(9)** 符不缺耐久；**不含 U_CHARM(12)**，
        原版注释「护身符是耐久没有，副利都磨不坏」即 12 不在循环内）；到 0
        Dura:=0 置 bocalc 重算能力（本项目视同损毁清槽，bagUpdate 刷外观）；
        节流 ``Round(持久/1000)``（火炬 :3489/3520；GameOfMir 老版武器用
        /1.03，以火炬为准）变化才发 SM_DURACHANGE。POISON_DAMAGEARMOR 的
        ×1.2 本项目暂无该毒状态，略。
        """
        # 原版 AddPkHiter 在 Struck（挨打）里给攻击者置灰名，不在 _Attack 里。
        # 只在实际造成伤害（damage>0）时才算「动手」，与磨损口径一致；即使
        # 没穿装备（equipment 为空）也要打标记，故放在 equipment 检查之前。
        if damage > 0 and isinstance(attacker, Player) and attacker is not target:
            self.mark_illegal_attack(attacker, target, now_ms())
        if damage <= 0 or not target.equipment:
            return
        # 原版挨打即断回血：RunMsg(RM_HIT) 里 HealthTick/SpellTick := 0
        # （ObjBase.pas:12559「嘎到就不回了」）。放在 damage>0 之后。
        target.health_tick = 0
        target.spell_tick = 0
        n_dam = random.randint(5, 14)
        self._wear_slot_struck(target, U_DRESS, n_dam)   # 3487 衣服固定磨损
        # 3527: for i := 1 to 11（跳过 9=U_BUJUK；不含 12=U_CHARM）
        for slot in range(1, 12):
            if slot == U_BUJUK:
                continue
            it = target.equipment[slot] if slot < len(target.equipment) else None
            if it is None:
                continue
            if random.randrange(8) != 0:
                continue
            self._wear_slot_struck(target, slot, n_dam)

    def _wear_slot_struck(self, target: Player, slot: int, amount: int) -> None:
        it = target.equipment[slot]
        if it is None:
            return
        old = int(it.get("durability", 0) or 0)
        old_disp = delphi_round(old / 1000)
        dura = old - amount
        if dura <= 0:
            it["durability"] = 0
            target.equipment[slot] = None
            if slot == U_DRESS:
                self.send_system(target, "衣服持久用完，已损毁。")
            self._report_item_break(target, slot, it)
            self.send_bag_update(target)
            return
        it["durability"] = dura
        if delphi_round(dura / 1000) != old_disp:
            self.send_dura_change(target, slot, it)

    def nearby(self, game_map: GameMap, x: int, y: int,
               radius: int = SIGHT_RANGE) -> list[Actor]:
        return [a for a in game_map.actors.values() if a.alive
                and not getattr(a, "hidden", False)
                and max(abs(a.x - x), abs(a.y - y)) <= radius]

    @staticmethod
    def _corpse_visible(a: Actor) -> bool:
        """未到 makeGhost 时间的尸体：原版所有死亡对象都留 3 分钟（可挖肉的动物
        只是额外允许 Alt+左键挖）。

        玩家死亡不倒计时：原版 m_boDeath 的角色一直留在地图上（`m_boGhost`
        才是登出），只有重新登录才回到出生点，所以尸体要一直可见。
        """
        if isinstance(a, Player):
            return not a.alive and a.dead
        return (isinstance(a, Monster) and not a.alive
                and a.corpse_until > now_ms())

    def _sight_actors(self, game_map: GameMap, x: int, y: int,
                      radius: int = SIGHT_RANGE) -> list[Actor]:
        """视野内下发给客户端的实体 = 活体 + 未过期尸体。

        只用于 map_snapshot / update_sight；战斗目标筛选仍用 nearby()（仅活体），
        否则怪物会攻击自己同伴的尸体。
        """
        return [a for a in game_map.actors.values()
                if (a.alive or self._corpse_visible(a))
                and not getattr(a, "hidden", False)
                and max(abs(a.x - x), abs(a.y - y)) <= radius]

    def is_underground(self, map_name: str) -> bool:
        """地下/矿区地图恒暗（视野受限）。

        原版 ``ObjBase.pas:4283 DayBright`` 只认 ``boDARKness``；本项目的
        MapInfo.txt 里比奇矿区是 ``MINE``、天然洞穴没有任何标志，但客户端
        1.76/1.80 在这些地下地图都需要火把视野。这里把 ``DARK``/``MINE``
        标志以及标题里的「洞/矿/穴/墓」并入地下判定，作为配置层近似。
        """
        flags = self.map_flags.get(map_name, ())
        if any(f.startswith("MINE") or f.startswith("DARK") for f in flags):
            return True
        title = self.map_titles.get(map_name, "")
        return any(k in title for k in ("洞", "矿", "穴", "墓", "窟"))

    def map_mine_type(self, map_name: str) -> str | None:
        """地图矿区标志（原版 ``Envir.Flag.boMINE / boMINE2``）。

        返回 ``"mine"`` / ``"mine2"`` / ``None``。本项目 MapInfo.txt 只有 24 张
        ``MINE`` 地图（比奇矿区系），没有 ``MINE2``（宝石矿区）。
        原版 svMain.pas:867-883 MakeStoneMines：对 MINE/MINE2 地图每格都建
        TStoneMineEvent；这里改为惰性登记进 ``self.mine_state``。
        """
        for f in self.map_flags.get(map_name, ()):
            fu = f.strip().upper()
            if fu == "MINE2":
                return "mine2"
            if fu == "MINE":
                return "mine"
        return None

    def dark_level(self, map_name: str, underground: bool | None = None) -> int:
        """对齐 ``DayBright()``：0 全亮 / 1 深夜 / 2 中等暗 / 3 正午。

        ``SM_NEWMAP``、``SM_CHANGEMAP`` 的第 4 参数 cdir 就是 ``DayBright()``
        （ObjBase.pas:5618/5796），客户端 ``PlayScn.pas:2388`` 收下后写入
        ``DarkLevel`` 并据此开关 ``g_boViewFog``。
        """
        if underground is None:
            underground = self.is_underground(map_name)
        flags = self.map_flags.get(map_name, ())
        if any(f.startswith("DAY") for f in flags):       # boDAYLIGHT
            return 0
        if underground:                                    # boDARKness
            return 1
        if self.day_bright == 1:
            return 0
        if self.day_bright == 3:
            return 1
        return 2

    def map_snapshot(self, p: Player, msg_type: str) -> dict:
        game_map = p.map or self.default_map
        p.seen.clear()
        p.seen_ground = set(
            gi.id for gi in self.ground_items.values()
            if gi.map is game_map
            and max(abs(gi.x - p.x), abs(gi.y - p.y)) <= SIGHT_RANGE)
        nearby = []
        for a in self._sight_actors(game_map, p.x, p.y):
            if a.id != p.id:
                nearby.append(a.brief_json())
                p.seen.add(a.id)
        return {
            "type": msg_type,
            "map": {"name": game_map.name,
                    "title": self.map_titles.get(game_map.name, game_map.name),
                    "width": game_map.width, "height": game_map.height,
                    # MapInfo.txt 的连接行（src x,y -> dst）：大地图只标
                    # 洞穴/野外大图入口（cave_maps），主城村庄进房间的
                    # 入口不显示（用户约定）。dst 标题取 [dst 名称] 定义。
                    "gates": _dedup_gate_marks(
                        [g for g in self.gates_by_src.get(game_map.name, ())
                         if g.dst_map in self.cave_maps], self.map_titles)},
            "dayBright": self.day_bright,
            "darkLevel": self.dark_level(game_map.name),
            "underground": self.is_underground(game_map.name),
            "miniMapIndex": self.map_mini_index.get(game_map.name, -1),
            "player": p.to_player_json(self),
            "nearby": nearby,
            "groundItems": self.ground_items_json(p),
        }

    def update_sight(self, p: Player) -> None:
        game_map = p.map
        if game_map is None or p.session is None:
            return
        now_seen: set[int] = set()
        for a in self._sight_actors(game_map, p.x, p.y):
            if a.id != p.id:
                now_seen.add(a.id)
                if a.id not in p.seen:
                    p.session.send_json({"type": "entityAdd", "entity": a.brief_json()})
        for actor_id in p.seen - now_seen:
            p.session.send_json({"type": "entityRemove", "id": actor_id})
        p.seen = now_seen
        # 地面物品同款差分：进入半径补 itemDrop，离开半径补 itemRemove。
        # 旧实现只在 map_snapshot（登录/换图）下发全量，走远了/被删了不发
        # 移除——前端 groundItems Map 越积越脏，出现「看得见捡不了」的幽灵
        # 掉落（用户 2026-11-25 反馈）。
        now_ground: set[int] = set()
        for gi in self.ground_items.values():
            if gi.map is not game_map:
                continue
            if max(abs(gi.x - p.x), abs(gi.y - p.y)) > SIGHT_RANGE:
                continue
            now_ground.add(gi.id)
            if gi.id not in p.seen_ground:
                t = self.item_templates.get(int(gi.item.get("index", 0))) if gi.item else None
                o = gi.to_json(t.name if t else "?", t.looks if t else 0)
                o["type"] = "itemDrop"
                p.session.send_json(o)
        for gid in p.seen_ground - now_ground:
            p.session.send_json({"type": "itemRemove", "id": gid})
        p.seen_ground = now_ground

    # ---- tick ------------------------------------------------------------

    def tick(self, now: int) -> None:
        """直译 Java ``GameWorld.tick`` 的调用顺序。

        实体状态（回血 / buff / 怪物与宠物 AI / 毒） → 昼夜 → 门 → 火墙 →
        地面物品与攻城（``tick_extra``） → 延迟飞矢 → 死亡重生。

        空图休眠：怪物 AI / 毒只在「图上有在线玩家」时跑。无人看的图里
        怪物游走是纯浪费（广播也没有收件人）；重生与尸体过期仍按时间推进。
        图上的最后一名在线玩家离开超过 :data:`MON_DESPAWN_MS` 后整图清怪，
        玩家再进图时由 :meth:`player_entered` 重新满编刷出。
        """
        active_maps = set()
        for p in self.players():
            if p.session is not None and p.map is not None:
                active_maps.add(p.map)
                p.map.last_active_at = now
        for a in list(self.actors.values()):
            # 原版死亡角色停在原地等重登，不再回血/被毒跳/被 buff tick；
            # 否则 inc_health 池会把 HP 从 0 抬起来，黑白屏却还挂着。
            if getattr(a, "dead", False):
                continue
            if isinstance(a, Player):
                self._tick_time_recall(a, now)
                self._tick_pk(a, now)
                self._regen(a, now)
                self.check_home_pos(a, now)
                self._expire_buffs(a, now)
                self._apply_poison(a, now)
            elif isinstance(a, Monster):
                if a.map in active_maps:
                    self._monster_ai(a, now)
                    self._apply_poison(a, now)
        self._tick_day_bright(now)
        self._close_timed_out_doors(now)
        self._tick_fire_walls(now)
        self._tick_pending_ranged_hits(now)
        self._tick_pending_boss_magic(now)   # Boss 地刺/毒雾延迟魔法结算
        self._tick_spider_born(now)          # 幻影蜘蛛 500ms 产仔
        self._sync_player_hp(now)
        self.tick_extra(now)          # 地面物品过期 + 攻城计时
        self._tick_zilkin_revive(now)  # race 96 复活僵尸（TZilKinZombi.Run）
        self._expire_corpses(now)     # 尸体到点移除（原版 MakeGhost）
        self._expire_holes(now)       # 出土洞到点消失（原版 g_EventManager 事件过期）
        self._respawn_dead(now)
        if now - self._last_despawn_check >= DESPAWN_CHECK_MS:
            self._last_despawn_check = now
            self._despawn_idle_maps(now)

    def _despawn_idle_maps(self, now: int) -> None:
        """玩家离开超过 ``MON_DESPAWN_MS`` 的图整图清怪（含尸体/待重生）。

        依据：实测 12 张大图满怪（1 万只）一次 tick 131ms、CPU ≈65%，而
        空图里的怪物游走没有任何观察者。``last_active_at == 0`` 的图（从未
        有人进过）不清，保持首访满编；清怪后 ``mon_spawned=False``，
        :meth:`player_entered` 会重新刷。地面物品只按自身过期时间走。
        """
        for gm in list(self.maps.values()):
            if not gm.mon_spawned or gm.last_active_at == 0:
                continue
            if now - gm.last_active_at <= MON_DESPAWN_MS:
                continue
            removed = 0
            for a in [a for a in gm.actors.values() if isinstance(a, Monster)]:
                gm.remove(a.id)
                self.actors.pop(a.id, None)
                removed += 1
            gm.mon_spawned = False
            # §298 P0：待重生容器里的怪不在 gm.actors，整图休眠时同步丢弃，
            # 否则休眠图到点会凭空冒怪，且容器条目永不回收。
            for gid, ghost in list(self._ghost_respawns.items()):
                home = ghost.spawn_map or self.default_map
                if home is gm or (home is not None and home.name == gm.name):
                    self._ghost_respawns.pop(gid, None)
            print(f"[world] map={gm.name} idle >{MON_DESPAWN_MS // 1000}s, "
                  f"despawned monsters={removed}")

    def player_entered(self, p: Player) -> None:
        """玩家进图钩子：休眠过的图重新满编刷怪（等价 get_or_load_map 首刷）。"""
        gm = p.map
        if gm is not None and not gm.mon_spawned:
            self.spawn_monsters(gm)

    def _sync_player_hp(self, now: int) -> None:
        """把玩家血量变化同步给周围玩家，否则旁观者看到的血条永远不动。

        原版依据：``Actor.pas:1550`` 里 ``SM_STRUCK`` 的 HP 字段被注释掉了，
        自己的血量走 ``SM_HEALTHSPELLCHANGED``（只发给本人）。多人时别人的血条
        在原版也是靠 ``SM_STRUCK`` 的 hp 才更新的，这里补一条只带血量的轻量消息
        （``entityHp``），按 ``HP_SYNC_MS`` 合批，避免每次扣血都广播。
        """
        if now - self._hp_sync_at < HP_SYNC_MS:
            return
        self._hp_sync_at = now
        cache = self._hp_sync_cache
        alive: set[int] = set()
        for p in self.players():
            if p.session is None:
                continue
            aid = p.id
            alive.add(aid)
            key = (p.hp, p.max_hp)
            if cache.get(aid) == key:
                continue
            cache[aid] = key
            self.broadcast_around(p.map, {"type": "entityHp", "id": aid,
                                          "hp": p.hp, "maxHp": p.max_hp}, p.x, p.y)
        for aid in [k for k in cache if k not in alive]:
            cache.pop(aid, None)

    # -- 活动临时复活点（通用能力，mod 专用）------------------------------

    def set_event_revive(self, name: str, map_id: str, x: int, y: int) -> None:
        """给角色设活动复活点；死亡重登时 service.enterGame 优先用它。

        不涉及存档、不影响 home 字段：活动结束 ``clear_event_revive`` 后
        该角色下一次死亡立即回到原版 home 逻辑。
        """
        self.event_revive_points[name] = (str(map_id), int(x), int(y))

    def clear_event_revive(self, name: str) -> None:
        self.event_revive_points.pop(name, None)

    def clear_all_event_revives(self) -> int:
        n = len(self.event_revive_points)
        self.event_revive_points.clear()
        return n

    def event_revive_point(self, name: str) -> tuple[str, int, int] | None:
        return self.event_revive_points.get(name)

    # -- 活动状态登记表（通用能力，mod 专用，HANDOFF-MODS §10.7）------------

    @staticmethod
    def _event_status_msg(snapshot: dict) -> dict:
        """快照 → eventStatus 消息：ends_at_ms 换算成 remaining 秒（发送时刻）。"""
        msg = {k: v for k, v in snapshot.items()
               if k in ("id", "title", "phase", "bgm", "bgmUrl", "hint",
                        "details") and v is not None}
        msg["type"] = "eventStatus"
        end = snapshot.get("ends_at_ms")
        msg["remaining"] = max(0, int((end - now_ms()) / 1000)) if end else 0
        return msg

    def set_event_state(self, event_id: str, snapshot: dict | None) -> None:
        """mod 注册/更新活动快照（snapshot=None 注销并通知前端收掉指示器）。

        每次调用都全服广播一条 eventStatus——调用方必须只在状态真变化时调
        （phase 转变、批次推进、存活数变化），不得每 tick 调。
        """
        event_id = str(event_id)
        if snapshot is None:
            if self.event_states.pop(event_id, None) is not None:
                self.broadcast_all({"type": "eventStatus", "id": event_id,
                                    "active": False})
            return
        snap = dict(snapshot)
        snap["id"] = event_id
        self.event_states[event_id] = snap
        self.broadcast_all(self._event_status_msg(snap))

    def push_event_status(self, p) -> None:
        """登录/重连时把当前全部活动快照单发给该玩家（旧前端静默忽略）。"""
        for snap in list(self.event_states.values()):
            try:
                p.session.send_text(encode(self._event_status_msg(snap)))
            except Exception:
                pass   # 会话刚建立时的偶发失败不值得中断登录流程

    # -- 玩家状态：回血 / buff / 毒 ---------------------------------------

    def check_home_pos(self, p: Player, now: int) -> None:
        """原版 TUserHuman.CheckHomePos（ObjBase.pas:13103-13121，Run 循环
        每 3s 调一次）：玩家站在 StartPoint.txt 登记的出生点地图、且坐标在
        登记点 ±50 格内时，把「家」搬到那里——回城卷（StdMode 3 Shape 3
        → UserSpaceMove(HomeMap, HomeX, HomeY)，ObjBase.pas:3174）回的就
        是这个动态家点。无登记匹配则保持原值（建号出生点）。"""
        last = self._home_check.get(p.id, 0)
        if now - last < 3000:
            return
        self._home_check[p.id] = now
        map_name = p.map.name if p.map else ""
        for sp in self.start_points:
            if sp.map_id != map_name:
                continue
            if abs(p.x - sp.x) <= 50 and abs(p.y - sp.y) <= 50:
                # 原版逐个比对不 break（同图多点时后匹配的覆盖），照搬
                p.home_map, p.home_x, p.home_y = sp.map_id, sp.x, sp.y

    def _regen(self, p: Player, now: int) -> None:
        """HP/MP 自然回复 + 药水/治愈术回血池（``ObjBase.pas:3782-3850``）。

        原版把「药水回血」「回蓝」「治愈术」三个池子合在**同一个** tick：
        间隔 dwInChsTime = 600 - min(400, Level*10) ms，每 tick 每池消耗
        m_nPerHealth / m_nPerSpell = Level div 10 + 5、m_nPerHealing = 5；
        HP 满时清空 inc_health/inc_healing，MP 满时清空 inc_spell。
        """
        changed = False
        healed = 0
        heal_tick = 600 - min(400, p.level * 10)
        if (p.inc_health > 0 or p.inc_spell > 0 or p.inc_healing > 0) \
                and now - p.last_healing_at >= heal_tick:
            per = max(1, p.level // 10 + 5)      # m_nPerHealth / m_nPerSpell
            hp_add = min(p.inc_health, per)
            mp_add = min(p.inc_spell, per)
            heal_add = min(p.inc_healing, 5)     # m_nPerHealing 恒 5
            p.inc_health -= hp_add
            p.inc_spell -= mp_add
            p.inc_healing -= heal_add
            if hp_add or heal_add:
                before = p.hp
                p.hp = min(p.max_hp, p.hp + hp_add + heal_add)
                # 本拍真正回到 HP 上的数值（药池 + 治愈池），供前端绿色飘字。
                # 自然回复（每 2s 1 点）不算——原版 HealGauge 只在治愈/药水
                # 生效时出现（ObjBase.pas:3782-3850 的 IncHealth/IncHealing 池）。
                healed = p.hp - before
            if mp_add:
                p.mp = min(p.max_mp, p.mp + mp_add)
            if p.hp >= p.max_hp:
                p.inc_health = 0
                p.inc_healing = 0
            if p.mp >= p.max_mp:
                p.inc_spell = 0
            p.last_healing_at = now
            changed = True
        # ---- 自然回血（原版 TCreature.Run，ObjBase.pas:7548-7587）----
        # 每角色独立 HealthTick/SpellTick（ms 计），到点回一次并清零：
        #   HP：6000ms 回 MaxHP div 75 + 1（HEALTHFILLTICK=300 ×20ms）
        #   MP：16000ms 回 MaxMP div 18 + 1（SPELLFILLTICK=800）
        # 旧实现是 GameWorld.last_regen_at 全服共享 + 固定 1 点/2s——多个
        # 在线/离线角色互相抢窗口，后 tick 的玩家整帧被饿死（用户反馈
        # 「战士站着不动不回血」的根因），且速率与原版差两个数量级。
        if p.regen_prev_at == 0:
            p.regen_prev_at = now
        dt = now - p.regen_prev_at
        if dt > 0:
            p.regen_prev_at = now
            p.health_tick += dt
            p.spell_tick += dt
        if p.health_tick >= HP_REGEN_TICK_MS:
            # :7586 到点即清（血满时空转清零，掉血后不会突然连回）
            p.health_tick = 0
            if p.hp < p.max_hp:
                plus = p.max_hp // 75 + 1        # :7556
                p.hp = min(p.max_hp, p.hp + plus)
                changed = True
        if p.spell_tick >= MP_REGEN_TICK_MS:
            p.spell_tick = 0
            if p.mp < p.max_mp:
                plus = p.max_mp // 18 + 1        # :7565
                p.mp = min(p.max_mp, p.mp + plus)
                changed = True
        if changed:
            self.send_stats(p, extras={"healed": healed} if healed else None)

    def _expire_buffs(self, p: Player, now: int) -> None:
        buff_expired = False
        if 0 < p.ac_buff_until <= now:
            p.ac_buff_until = 0
            p.ac_buff_bonus = 0
            buff_expired = True
        if 0 < p.mac_buff_until <= now:
            p.mac_buff_until = 0
            p.mac_buff_bonus = 0
            buff_expired = True
        if buff_expired:
            p.recompute(self)
            self.send_stats(p)
        if 0 < p.shield_until <= now:
            p.shield_until = 0
            self.send_stats(p)
        # 麻痹毒到期：清 stone_until（唯一效果是解禁施法，见 _cast_magic）。
        if 0 < p.stone_until <= now:
            p.stone_until = 0
            self.send_stats(p)
        # 原版 Run（ObjBase.pas:4194-4220）：m_wStatusArrValue 到点清零并
        # RecalcAbilitys——状态药水（Shape=12）的 DC/MC/SC/攻速/HP/MP 加成
        # 到期要在这里主动重算，否则 MaxHP 加成一值永远挂着。
        if any(v > 0 and su <= now for v, su in zip(p.status_arr, p.status_until)):
            expired = [i for i, (v, su) in enumerate(zip(p.status_arr, p.status_until))
                       if v > 0 and su <= now]
            for i in expired:
                p.status_arr[i] = 0
            p.recompute(self)
            self.send_stats(p)

    def _apply_poison(self, a: Actor, now: int) -> None:
        """红毒每 2500ms 一跳；绿毒到期清除；毒死走正常死亡流程。"""
        if not a.alive:
            return
        ticks = getattr(a, "poison_ticks", 0)
        if ticks > 0 and now - getattr(a, "last_poison_at", 0) >= POISON_INTERVAL_MS:
            a.last_poison_at = now
            before = a.hp
            a.hp = max(0, a.hp - getattr(a, "poison_damage", 0))
            # 中毒掉血飘字（用户 2026-11-25）：本跳真实扣血量随 stats 下发，
            # 前端紫色飘字。原版毒跳只有 HealthSpellChanged 无飘字，本项目
            # 用飘字统一表达持续伤害（同治愈池回血口径）。
            poison_dmg = before - a.hp
            a.poison_ticks = ticks - 1
            if a.poison_ticks <= 0:
                a.last_poison_at = 0
                if isinstance(a, Player):
                    a.poison_hiter_id = -1  # 毒已跳完，不再归因下毒者
            if isinstance(a, Player):
                # 原版绿毒每跳 `m_nHealthTick := 0; m_nSpellTick := 0`
                # （ObjBase.pas:4262-4263）——中毒期间自然回血/回蓝计时清零，
                # 与挨打断回血（:12559，本项目 wear_struck）同一口径。
                a.health_tick = 0
                a.spell_tick = 0
            # 原版 ObjBase.pas:4255-4260：绿毒每跳对 m_boAnimal 还扣
            # m_nMeatQuality 1000——中毒打死的动物肉品质很低。
            if isinstance(a, Monster) and a.meat_quality > 0:
                a.meat_quality = max(0, a.meat_quality - 1000)
            self.send_stats(a, extras={"poisonDamage": poison_dmg}
                            if poison_dmg else None)
            if a.hp <= 0:
                if isinstance(a, Monster):
                    self.kill_monster(a, now, None)
                elif isinstance(a, Player):
                    # 毒死人归因下毒者（原版 Die 用 m_LastHiter，RM_POISON
                    # :4611 SetLastHiter；本服 Player 无该槽，用 poison_hiter_id）。
                    # 被野怪毒死时该字段是 -1 → killer=None，不加 PK 点。
                    hiter = self.actor(getattr(a, "poison_hiter_id", -1))
                    self.kill_player(a, hiter if isinstance(hiter, Player) else None)
                return
        until = getattr(a, "poison_armor_until", 0)
        if 0 < until <= now:
            a.poison_armor_until = 0
            self.send_stats(a)

    # -- 场景计时：昼夜 / 门 / 火墙 / 飞矢 / 重生 --------------------------

    def _tick_day_bright(self, now: int) -> None:
        if now - self._last_day_check < 60_000:
            return
        self._last_day_check = now
        bright = day_bright_for_hour(datetime.now().hour)
        if bright == self.day_bright:
            return
        self.day_bright = bright
        # darkLevel 用「非地下地图」口径下发，地下地图由客户端按 underground 覆盖成恒暗。
        dl = 0 if bright == 1 else (1 if bright == 3 else 2)
        self.broadcast_all({"type": "dayChanging", "dayBright": bright, "darkLevel": dl})

    def _close_timed_out_doors(self, now: int) -> None:
        for game_map in self.maps.values():
            for (x, y), opened_at in list(game_map.open_doors.items()):
                if now - opened_at > DOOR_OPEN_MS:
                    del game_map.open_doors[(x, y)]
                    self.broadcast_around(game_map, {"type": "doorState", "x": x,
                                                     "y": y, "open": False}, x, y)

    def _tick_fire_walls(self, now: int) -> None:
        walls = self.combat_state.setdefault("fire_walls", [])
        if not walls:
            return
        keep = []
        for f in walls:
            if now >= f["expire"]:
                continue
            keep.append(f)
            # 原版 TFireBurnEvent.Run（Event.pas:239-245）：每 **3 秒** 结算一次，
            # 且伤害走 RM_MAGSTRUCK_MINE → GetMagStruckDamage（要扣 MAC）。
            if now - f.get("last_tick", 0) < 3000:
                continue
            f["last_tick"] = now
            gm = f["map"]
            owner = self.actor(f["owner"])
            for a in list(gm.actors.values()):
                if not a.alive or a.id == f["owner"]:
                    continue
                # 原版 TFireBurnEvent.Run（Event.pas:255）的过滤条件是
                # m_OwnBaseObject.IsProperTarget(对象)——**没有** race 闸门，
                # 站在火墙上的玩家同样烧（RM_MAGSTRUCK_MINE 与打怪同一条结算）。
                # 玩家的敌我判定复用近战 PvP 那一套闸门（pvp_block_reason）。
                if isinstance(a, Player):
                    if not isinstance(owner, Player):
                        continue
                    if self.pvp_block_reason(owner, a):
                        continue
                elif not isinstance(a, Monster):
                    continue
                if a.x != f["x"] or a.y != f["y"]:
                    continue
                dmg = mag_struck_damage(a, f["damage"], now)
                if dmg <= 0:
                    continue
                a.hp = max(0, a.hp - dmg)
                if isinstance(a, Player):
                    # 原版 RM_MAGSTRUCK → StruckDamage（ObjBase.pas:22461-22560）：
                    # 扣血同时磨装备、断回血回蓝、攻击者是玩家则置灰名。
                    self.wear_struck(a, dmg, attacker=owner)
                self.broadcast_around(gm, {"type": "attack", "attackerId": f["owner"],
                                           "targetId": a.id, "damage": dmg,
                                           "magicId": 22, "x": a.x, "y": a.y},
                                      a.x, a.y)
                self.send_stats(a)
                if a.hp <= 0:
                    if isinstance(a, Player):
                        # 火墙烧死人走近战同一死亡链路（PK 点/掉落/尸体）；
                        # 原版玩家杀人不给经验（boKillHumanWinExp 默认 False，
                        # M2Share.pas:1781）。
                        self.kill_player(a, owner if isinstance(owner, Player) else None)
                        continue
                    self.kill_monster(a, now, owner)
                    if isinstance(owner, Player):
                        t = a.template
                        # 原版火墙/宝宝击杀同样走主人的 CalcGetExp（ObjBase.pas:20848）；
                        # 经验取怪物实例值（复活僵尸会 div 2）
                        exp = calc_get_exp(owner.level, t.level if t else 1, a.exp)
                        self.add_exp(owner, self.kill_exp(
                            t.name if t else a.name, exp))
        self.combat_state["fire_walls"] = keep

    def _tick_pending_ranged_hits(self, now: int) -> None:
        queue = self.combat_state.get("pending_ranged") or []
        if not queue:
            return
        keep = []
        for h in queue:
            if now < h["at"]:
                keep.append(h)
                continue
            m = self.actor(h["monster"])
            t = self.actor(h["target"])
            if (isinstance(m, Monster) and m.alive and m.map is not None
                    and t is not None and t.alive and m.map is t.map):
                if isinstance(t, Player):
                    self._apply_hit_to_player(m, t, h["damage"])
                elif isinstance(t, Monster) and (t.master_id >= 0
                                                 or t.race in GUARD_RACES
                                                 or m.race in GUARD_RACES):
                    # 召唤物/守卫吃远程伤害：通用怪打怪结算。守卫放开
                    # master_id 限制——攻城怪（master_id<0）的延迟飞矢
                    # 必须能打到弓箭守卫并记仇，否则守卫永远不还击。
                    # 反向同理：弓箭守卫射出的飞矢（m.race in GUARD_RACES）
                    # 落地必须能扣攻城野怪的血，否则只看到箭、守卫打不死人。
                    # 只对守卫相关的两条路径放开，野怪互殴／普通怪打野怪
                    # 仍维持原状（master_id<0 的怪不吃远程伤害）。
                    t.hp = max(0, t.hp - h["damage"])
                    self._send_hits(m, t, h["damage"])
                    if t.race in GUARD_RACES:
                        # TAnimalObject.Struck(hiter) → SetTargetCreat(hiter)
                        # （ObjBase.pas:2795，docs/handoff/archive-2026-11-b.md:250）
                        t.last_hiter_id = m.id
                        t.target_id = m.id
                    if t.hp <= 0:
                        self.kill_monster(t, now, None)
        self.combat_state["pending_ranged"] = keep

    def _expire_holes(self, now: int) -> None:
        """清理到期的出土洞（数量级 = 活跃 race95 出土次数，逐键扫可接受）。"""
        for k, until in list(self.hole_state.items()):
            if now >= until:
                self.hole_state.pop(k, None)

    def _expire_corpses(self, now: int) -> None:
        """尸体到 ``corpse_until`` 后移除并广播（原版 ``MakeGhost`` → RM_DISAPPEAR）。

        以前非动物怪出生即从视野剔除却**不发移除消息**，客户端会一直挂着那具
        「不动、血条为空」的尸体，直到玩家走动重新拉视野才消失。

        §298 P0：尸体视觉/碰撞到期（3 分钟）与 MonGen 补刷（6~8 分钟）是两条
        独立时间线。旧实现在这里顺手清 ``pending_respawn/respawn_at``，导致
        补刷时刻永远等不到 → 怪死后永不再生。现在只做 MakeGhost（移出地图/
        actors/客户端视野），把仍有补刷任务的怪转入 ``_ghost_respawns``，
        保留 ``respawn_at`` 由 ``_respawn_dead`` 到点兑现。
        """
        for a in list(self.actors.values()):
            if not isinstance(a, Monster) or a.alive:
                continue
            if a.corpse_until <= 0 or now < a.corpse_until:
                continue
            a.corpse_until = 0
            if a.map is not None:
                a.map.remove(a.id)
            self.actors.pop(a.id, None)
            if a.map is not None:
                self.broadcast_around(a.map, {"type": "entityRemove", "id": a.id},
                                      a.x, a.y, SIGHT_RANGE)
            # 只留「还欠一次 MonGen 补刷」的野怪。召唤物/.no_respawn 怪的
            # pending_respawn 本就是 False，随尸体一起消失，不进容器。
            if a.pending_respawn and a.master_id < 0:
                self._ghost_respawns[a.id] = a

    def _respawn_dead(self, now: int) -> None:
        """重生 = 新建一个 actor（原版每次重生都是新对象、新 id）。

        旧尸体保持在 ``actors`` 里直到 ``_expire_corpses`` 收走，这样「尸体留
        3 分钟」和「15 秒重生」可以同时成立，不会互相顶掉。

        §298 P0：补刷时刻晚于 3 分钟尸体的怪（D601/D001）已被 ``_expire_corpses``
        转入 ``_ghost_respawns``，这里一并扫描，兑现后清空容器条目。
        """
        # 尸体仍在 actors 里的短重生怪（respawn_at < corpse_until）：原路径。
        for a in list(self.actors.values()):
            self._respawn_one(a, now)
        # 尸体已 MakeGhost、补刷时刻才到的怪（respawn_at > corpse_until）。
        for a in list(self._ghost_respawns.values()):
            self._respawn_one(a, now)

    def _respawn_one(self, a, now: int) -> None:
        """兑现单个待补刷怪：到点新建同类活怪（原版 MonGen RegenMonsters）。"""
        if not isinstance(a, Monster) or not a.pending_respawn \
                or a.master_id >= 0 or now < a.respawn_at:
            # 兜底：任何带主人的怪都不许被野怪化重生（原版 SlaveList
            # 死亡出池，MakeGhost；重生体 master_id=-1 是本服曾有的 bug）。
            return
        a.pending_respawn = False
        a.respawn_at = 0
        # 兑现后从待重生容器清掉（仍在 actors 里的短重生怪本就不在容器内）。
        self._ghost_respawns.pop(a.id, None)
        t = a.template
        if t is None:
            return
        home = a.spawn_map or self.default_map
        # 原版 RegenMonsters 每次补怪在记录 Area 内重新散布，不原地复活
        # （UsrEngn.pas:34055-34110 两分支落点）。spawn_area>0 时在出生点
        # ±Area 内随机找可走空格；找不到或 Area=0 才原地重生。
        rx, ry = a.spawn_x, a.spawn_y
        if a.spawn_area > 0 and home is not None:
            area = a.spawn_area
            for _ in range(12):
                x = a.spawn_x - area + random.randint(0, area * 2)
                y = a.spawn_y - area + random.randint(0, area * 2)
                if home.inside(x, y) and home.can_walk(x, y) \
                        and not home.occupied(x, y):
                    rx, ry = x, y
                    break
        m = Monster(id=self.new_id(), name=t.name,
                    x=rx, y=ry, dir=4,
                    hp=t.hp, max_hp=t.hp, mp=t.mp, max_mp=t.mp,
                    level=t.level, race=t.race, race_img=t.raceImg, appr=t.appr,
                    template=t, spawn_x=rx, spawn_y=ry,
                    spawn_map=home,
                    respawn_interval_ms=a.respawn_interval_ms,
                    spawn_area=a.spawn_area)
        m.exp = t.exp
        init_meat_quality(m)
        self._init_race_traits(m, t)
        self.add_actor(m, home)
        self.broadcast_entity_add(m)

    # -- 怪物 / 宠物 AI ----------------------------------------------------

    @staticmethod
    def _init_race_traits(m: Monster, t) -> None:
        """按 race 初始化出生特例（spawn / respawn 两处共用）。

        - 85 食人花 / 95 TDigOutZombi：``m_boFixedHideMode := True`` 潜地；
        - 96 TZilKinZombi（ObjMon.pas:1265-1276）：``nZilKillCount := 0``，
          ``if Random(3) = 0 then nZilKillCount := Random(3) + 1``（1/3 概率
          可复活 1~3 次）。
        - 101/102 TScultureMonster/King（ObjMon.pas:1146/1220）：出生石像态
          （BoStoneMode），教主原版还固定 ``Dir := 5``；
        - 107 TCentipedeKingMonster（ObjMon2.pas:366）：出生潜地；
        - 92/115/116/117 的时间戳（脱围/自爆/出土计时）在各自 AI 里懒初始化，
          避免出生时刻与 AI 虚拟时钟脱节。
        """
        if t.race in (85, 95):
            m.hidden = True
        if t.race == 96:
            m.zil_revives = random.randint(1, 3) if random.random() < 1 / 3 else 0
        if t.race in (101, 102):
            m.stone = True
            if t.race == 102:
                m.dir = 5
        if t.race == 107:
            m.hidden = True

    def _tick_zilkin_revive(self, now: int) -> None:
        """race 96 复活僵尸（TZilKinZombi.Run，ObjMon.pas:1296-1313）。

        原版复活条件（逐条对齐）：
        ``m_boDeath and (not m_boGhost) and (nZilKillCount >= 0)
        and (m_wStatusTimeArr[POISON_STONE] = 0)
        and (m_VisibleActors.Count > 0) and (到时 dw560)``；
        满足后 ``MaxHP := MaxHP shr 1``、``m_dwFightExp := m_dwFightExp div 2``、
        HP 拉满、``ReAlive``（广播 RM_ALIVE）、``m_dwWalkTick := +1000``。

        本项目对应：pending_respawn=True 表示尸体还没被重生补刷（原版
        not m_boGhost + 未走 MonGen 重刷）；石化状态未实作，恒通过；
        m_VisibleActors 近似为 SIGHT_RANGE 内有活玩家。
        """
        for m in list(self.actors.values()):
            if not isinstance(m, Monster) or m.alive:
                continue
            if not m.zil_revive_at or now < m.zil_revive_at:
                continue
            if not m.pending_respawn:
                continue    # 已被 _respawn_dead 补了新怪（原版 m_boGhost / 已重刷）
            t = m.template
            if t is None or int(t.race) != 96:
                m.zil_revive_at = 0
                continue
            if m.corpse_until <= 0 or now >= m.corpse_until:
                continue    # 尸体已过期（m_boGhost），不再复活
            if not any(p.map is m.map and p.alive and p.hide_until <= now
                       and abs(p.x - m.x) <= SIGHT_RANGE
                       and abs(p.y - m.y) <= SIGHT_RANGE
                       for p in self.players()):
                continue    # m_VisibleActors.Count = 0：附近没有观察者，下轮再试
            m.zil_revive_at = 0
            m.max_hp = max(1, m.max_hp // 2)      # MaxHP shr 1
            m.exp = m.exp // 2                    # m_dwFightExp div 2（实例值，见 __post_init__）
            m.hp = m.max_hp
            m.alive = True
            m.pending_respawn = False             # 原地复活，不再补新怪
            m.respawn_at = 0
            m.next_move_at = now + 1000           # m_dwWalkTick := GetTickCount + 1000
            self.broadcast_around(
                m.map,
                {"type": "alive", "entity": m.brief_json(),
                 "x": m.x, "y": m.y, "dir": m.dir},
                m.x, m.y, SIGHT_RANGE)

    def _walk_toward(self, m: Monster, tx: int, ty: int) -> bool:
        """原版 ``TAnimalObject.GotoTargetXY``（ObjBase.pas:2709-2759）：
        先朝目标方向走一格；被挡则按 ``n20 = Random(3)`` 决定的旋转方向
        （2/3 顺时针 / 1/3 逆时针）依次重试相邻方向，最多 7 次——**每 tick
        最多走一格**（循环只在还没挪动时继续，一旦走成功立即结束）。
        之前只试一个方向，被树/墙/其他怪挡住就原地站桩，这是「怪物容易
        卡住」的直接原因。"""
        base = direction_toward(m.x, m.y, tx, ty, m.dir)
        m.dir = base
        if self.try_move(m, base):
            return True
        cw = random.random() < 2 / 3
        for k in range(1, 8):
            d = (base + (k if cw else -k)) & 7
            if self.try_move(m, d):
                return True
        return False

    def _monster_ai(self, m: Monster, now: int) -> None:
        if m.pending_respawn or not m.alive or m.template is None:
            return
        if 0 < m.paralyzed_until <= now:
            m.paralyzed_until = 0
            self.send_stats(m)
        if now < m.paralyzed_until:
            return
        if m.master_id >= 0:
            self._summon_ai(m, now)
            return
        t = m.template
        is_guard = t.race in GUARD_RACES
        walk_ms = max(200, t.walkSpeed or 800)
        attack_ms = max(300, t.attackSpeed or 1000)
        if t.race == 85:
            self._stick_ai(m, now, attack_ms)
            return
        if t.race == 95 and m.hidden:
            # TDigOutZombi（ObjMon.pas:1193-1260，race 95 僵尸2/僵尸20/石墓尸王）：
            # 刷出即 ``m_boFixedHideMode := True`` 埋在地下；视野内有活目标
            # ``abs<=3`` 才 ComeOut（RM_DIGUP + 脚下尘土事件），出土后走
            # TMonster 基础 AI，**不会**再钻回去（与食人花 ComeDown 不同）。
            for p in self.players():
                if p.map is not m.map or not p.alive or p.hide_until > now:
                    continue
                if abs(m.x - p.x) <= 3 and abs(m.y - p.y) <= 3:
                    m.hidden = False
                    m.dir = direction_toward(m.x, m.y, p.x, p.y, m.dir)
                    self.broadcast_around(
                        m.map,
                        {"type": "digUp", "entity": m.brief_json(),
                         "x": m.x, "y": m.y, "dir": m.dir},
                        m.x, m.y, SIGHT_RANGE)
                    m.next_move_at = now + 1000   # 原版 m_dwWalkTick := +1000
                    # 洞开在出土格上（ObjMon.pas:1214 AddEvent，5 分钟）：
                    # 尸王殿等 NEEDHOLE 门的唯一通行凭证。
                    self.hole_state[(m.map.name, m.x, m.y)] = now + HOLE_DIGUP_MS
                    break
            return
        if m.chicken_deer:
            self._chicken_deer_ai(m, now, walk_ms)
            return
        # ---- Boss 专用机制派发（2026-11-29，逐 race 对齐火炬源码）----
        # 这些 race 在原版 UsrEngn.pas:1831 工厂里实例化成专门类，攻击/移动
        # 逻辑与通用 TMonster 完全不同；此前全走通用近战分支 → 用户反馈的
        # 「赤月恶魔贴膜不对」正是站桩全屏地刺怪被当成追击近战怪。
        if t.race == 115:            # TBigHeartMonster 赤月恶魔/千年树妖
            self._bigheart_ai(m, now, attack_ms)
            return
        if t.race == 116:            # TSpiderHouseMonster 幻影蜘蛛
            self._spider_house_ai(m, now, walk_ms, attack_ms)
            return
        if t.race == 107:            # TCentipedeKingMonster 触龙神
            self._centipede_king_ai(m, now, walk_ms, attack_ms)
            return
        if t.race in (101, 102):     # TScultureMonster/King 祖玛雕像/教主
            self._sculpture_ai(m, now, walk_ms, attack_ms, king=(t.race == 102))
            return
        if t.race == 92:             # TCowKingMonster 沃玛教主/虹魔教主/各统领
            self._cow_king_ai(m, now, walk_ms, attack_ms)
            return
        if t.race == 117:            # TExplosionSpider 爆裂蜘蛛（幻影蜘蛛产仔）
            self._explosion_spider_ai(m, now, attack_ms)
            return
        target = self._acquire_target(m, now)

        if target is not None:
            d = m.distance_to(target)
            if isinstance(target, Monster):
                # 大刀守卫打怪（TSuperGuard.AttackTarget，ObjGuard.pas:31-66）：
                # RM_HIT 挥刀 + _Attack 结算；守卫**不移动**（Run 无 Walk 分支），
                # 目标跑出视野后下一轮扫描不再锁定（_resolve_target 返回 None）。
                # 守卫杀怪：m_ExpHitter 是守卫（非玩家无主人）→ 无经验
                # （ObjBase.pas:20804-20854 分支），掉落照常。
                if (t.race in SUPER_GUARD_RACES and d <= 2
                        and now >= m.next_attack_at):
                    m.next_attack_at = now + attack_ms
                    m.dir = direction_toward(m.x, m.y, target.x, target.y, m.dir)
                    if not melee_hit(m, target):
                        # 原版守卫也走 _Attack：未命中只有 RM_HIT（挥刀），无伤害
                        self.broadcast_around(
                            m.map, {"type": "attack", "attackerId": m.id,
                                    "targetId": target.id, "damage": 0,
                                    "noDamage": True, "dir": m.dir,
                                    "x": target.x, "y": target.y},
                            m.x, m.y, SIGHT_RANGE)
                        return
                    dmg = max(1, m.roll_attack()
                              - (target.template.ac if target.template else 0))
                    target.hp = max(0, target.hp - dmg)
                    self.broadcast_around(
                        m.map, {"type": "attack", "attackerId": m.id,
                                "targetId": target.id, "damage": dmg,
                                "dir": m.dir,
                                "x": target.x, "y": target.y}, m.x, m.y, SIGHT_RANGE)
                    self.send_stats(target)
                    if target.hp <= 0:
                        self.kill_monster(target, now, None)
                if t.race in SUPER_GUARD_RACES:
                    return      # 守卫站桩：走完上面分支即止
                # 普通怪打召唤物继续走下方通用近战/远程分支（原版 TMonster 的
                # AttackTarget 对宠物/骷髅同样 _Attack 结算，ObjBase.pas:22240）
            if t.race == 94:
                # 电僵尸 TLightingZombi.Run（ObjMon.pas:957-996）：abs<6 才
                # 放闪电（本服 AGGRO_RANGE=8、RANGED_ATTACK_RANGE=7 均比
                # 原版的 5 格宽，这里按原版手写 5，不放飞斧）。冷却沿用
                # attackSpeed；走位仍复用远程怪的保持距离逻辑。
                if d <= 5:
                    if now >= m.next_attack_at:
                        m.next_attack_at = now + attack_ms
                        self._monster_lightning_attack(m, target, now)
                    if (not is_guard and d <= RANGED_KEEP_AWAY
                            and now >= m.next_move_at and random.random() < 0.33):
                        m.next_move_at = now + walk_ms
                        if self.try_move(m, (m.dir + 4) & 7):
                            self.broadcast_move(m)
                elif (not is_guard and d <= RANGED_CHASE_RANGE
                      and now >= m.next_move_at):
                    m.next_move_at = now + walk_ms
                    if self._walk_toward(m, target.x, target.y):
                        self.broadcast_move(m)
                return
            if t.race in RANGED_RACES:
                if d <= RANGED_ATTACK_RANGE:
                    if now >= m.next_attack_at:
                        m.next_attack_at = now + attack_ms
                        m.dir = direction_toward(m.x, m.y, target.x, target.y, m.dir)
                        self._ranged_attack(m, target, now)
                    if (not is_guard and d <= RANGED_KEEP_AWAY
                            and now >= m.next_move_at and random.random() < 0.33):
                        m.next_move_at = now + walk_ms
                        if self.try_move(m, (m.dir + 4) & 7):
                            self.broadcast_move(m)
                elif (not is_guard and d <= RANGED_CHASE_RANGE
                      and now >= m.next_move_at):
                    m.next_move_at = now + walk_ms
                    if self._walk_toward(m, target.x, target.y):
                        self.broadcast_move(m)
                return
            if d == 1:
                if now >= m.next_attack_at:
                    m.next_attack_at = now + attack_ms
                    m.dir = direction_toward(m.x, m.y, target.x, target.y, m.dir)
                    dmg = self._ranged_damage(m, target)
                    if not melee_hit(m, target):
                        # 原版 TBaseObject.Attack → _Attack（ObjBase.pas:22240）：
                        # 命中点 < Random(目标敏捷) 时 nPower := 0，SM_HIT 照发
                        # 但不出伤害消息——客户端只看到挥击动作，不播受击。
                        self.broadcast_around(m.map, {"type": "attack", "attackerId": m.id,
                                                      "targetId": target.id, "damage": 0,
                                                      "noDamage": True,
                                                      "dir": m.dir,
                                                      "x": target.x, "y": target.y},
                                              m.x, m.y)
                    elif dmg <= 0:
                        # 原版：RM_HIT 照发（有挥击动作），但 StruckDamage 因
                        # nDamage<=0 直接返回 —— 目标不播受击动作、不掉血、不飘字。
                        self.broadcast_around(m.map, {"type": "attack", "attackerId": m.id,
                                                      "targetId": target.id, "damage": 0,
                                                      "noDamage": True,
                                                      "dir": m.dir,
                                                      "x": target.x, "y": target.y},
                                              m.x, m.y)
                    else:
                        if isinstance(target, Player):
                            self._apply_hit_to_player(m, target, dmg)
                        else:
                            # 召唤物/守卫挨打：原版通用怪打怪结算（守卫分支同款）
                            target.hp = max(0, target.hp - dmg)
                            self._send_hits(m, target, dmg)
                            if isinstance(target, Monster) and target.race in GUARD_RACES:
                                # 野怪近战打中守卫同样走 Struck → SetTargetCreat：
                                # 攻城怪贴脸砍弓箭守卫后，守卫下一拍 IsProperTarget
                                # 第①条命中，射箭还击（ObjMon2.pas:795 / :881）。
                                target.last_hiter_id = m.id
                                target.target_id = m.id
                            if target.hp <= 0:
                                self.kill_monster(target, now, None)
            elif (now >= m.next_move_at and not is_guard):
                # 原版守卫不追击：TGuardUnit.Run / TSuperGuard.Run 都没有 Walk
                # 分支，目标跑出视野即放弃（ObjMon2.pas:924-980 / ObjGuard.pas:87）。
                # 追击走 GotoTargetXY（被挡重试相邻方向）。
                m.next_move_at = now + walk_ms
                if self._walk_toward(m, target.x, target.y):
                    self.broadcast_move(m)
        elif not is_guard and now >= m.next_move_at:
            # 原版 TAnimalObject.Wondering（ObjBase.pas:22723-22728）：
            # 每 walk tick Random(20)=0（5%）才动，其中 Random(4)=1（1/4）
            # 只转向（TurnTo），其余沿当前方向继续走一格——不是每次随机换向。
            m.next_move_at = now + walk_ms
            if random.random() < 0.05:
                if random.random() < 0.25:
                    m.dir = int(random.random() * 8)
                elif self.try_move(m, m.dir):
                    self.broadcast_move(m)

    # ---- Boss 专用 AI（2026-11-29 逐 race 对齐火炬源码）----

    def _proper_targets_around(self, m: Monster, cx: int, cy: int, r: int,
                               now: int) -> list:
        """原版 ``VisibleActors`` + ``IsProperTarget`` 遍历语义：同图合法目标 =
        活玩家（非隐身）+ 有主召唤物（非潜地/非石像——IsProperTarget 尾部
        ``target.BoStoneMode → FALSE``，ObjBase.pas:8062）。方块距离
        ``abs(dx)<=r and abs(dy)<=r``（原版逐轴判定，不是切比雪夫圆）。"""
        out = []
        for a in m.map.actors.values():
            if a is m or not getattr(a, "alive", False):
                continue
            if isinstance(a, Monster):
                if a.master_id < 0:
                    # 攻城 mod 刷的怪（siege_min_damage>0）打守卫时必须把
                    # 守卫纳入溅射目标：原版 IsProperTarget 没有 m_Master
                    # 排除项，弓箭护卫 race112 是合法目标（ObjMon.pas:865
                    # TCowKingMonster.Attack → HitHit2）。守卫同样 master_id<0，
                    # 旧实现在这里被整体过滤，教主连溅射列表都进不去。
                    # 只对 mod 攻城怪放开守卫，其他 Boss / 野怪互殴逐字节不变。
                    if not (getattr(m, "siege_min_damage", 0) > 0
                            and a.race in GUARD_RACES):
                        continue
                if a.hidden or a.stone:
                    continue
            elif not isinstance(a, Player):
                continue
            if isinstance(a, Player) and a.hide_until > now:
                continue
            if max(abs(a.x - cx), abs(a.y - cy)) > r:
                continue
            out.append(a)
        return out

    def _boss_targets(self, m: Monster, now: int, range_: int):
        """Boss 视野方块索敌（TBigHeart/TCentipede 的 AttackTarget 口径）。"""
        return self._proper_targets_around(m, m.x, m.y, range_, now)

    def _boss_magic_hit(self, m: Monster, target, pwr: int, now: int,
                        delay_ms: int = 0, magic_id: int = 0,
                        range_: int = 1) -> None:
        """原版 ``RM_DELAYMAGIC``（ObjBase.pas:4565-4581，TBaseObject.Operate，
        Boss 发送点 ObjMon2.pas:504/623）：**入队延迟 200/600ms，全部两步结算
        在消息处理时执行**——门槛 GetMagStruckDamage>0 → 对 ``race >= RC_ANIMAL``
        的目标 ``Round(pwr / 1.2)`` **减伤**（:4577-4578）→ 校验目标仍在施法
        坐标 ±range → RM_MAGSTRUCK 再扣 MAC 出伤。
        施放时掷 MAC 是错的（掷两次、且掷早了）。"""
        if delay_ms > 0:
            self.combat_state.setdefault("pending_boss_magic", []).append(
                {"at": now + delay_ms, "attacker": m.id, "target": target.id,
                 "pwr": pwr, "magic_id": magic_id,
                 "tx": target.x, "ty": target.y, "range": range_})
            return
        self._resolve_boss_magic(m, target, pwr, now, magic_id)

    def _resolve_boss_magic(self, m: Monster, target, pwr: int, now: int,
                            magic_id: int) -> None:
        if target is None or not getattr(target, "alive", False):
            return
        # 原版 :4573 第一步门槛（独立掷 MAC，可能直接归零不继续）
        if mag_struck_damage(target, pwr, now) <= 0:
            return
        # 原版 :4577-4578：目标 race>=RC_ANIMAL 时 Round(pwr/1.2) **减伤**
        # （玩家 race=0 不折；与 handlers_combat._resolve_player_magic 同一口径）
        if getattr(target, "race", 0) >= 50:
            pwr = delphi_round(pwr / 1.2)
        dmg = mag_struck_damage(target, pwr, now)
        if dmg <= 0:
            return
        if isinstance(target, Player):
            target.hp = max(0, target.hp - dmg)
            self.wear_struck(target, dmg, attacker=m)
            self.broadcast_around(m.map, {"type": "attack", "attackerId": m.id,
                                          "targetId": target.id, "damage": dmg,
                                          "magicId": magic_id or None,
                                          "noAttackAnim": True,
                                          "x": target.x, "y": target.y},
                                  m.x, m.y, SIGHT_RANGE)
            self.send_stats(target)
            if target.hp <= 0:
                self.kill_player(target, m)
        else:
            target.hp = max(0, target.hp - dmg)
            self.broadcast_around(m.map, {"type": "attack", "attackerId": m.id,
                                          "targetId": target.id, "damage": dmg,
                                          "magicId": magic_id or None,
                                          "noAttackAnim": True,
                                          "x": target.x, "y": target.y},
                                  m.x, m.y, SIGHT_RANGE)
            self.send_stats(target)
            if target.hp <= 0:
                self.kill_monster(target, now, None)

    def _tick_pending_boss_magic(self, now: int) -> None:
        # 玩家弹道魔法的同款队列在 combat_state["pending_player_magic"]，
        # 结算体在 CombatHandlers（需 _grant_exp 等服务侧依赖），由
        # GameService.tick 调 _tick_pending_player_magic 消费。
        queue = self.combat_state.get("pending_boss_magic") or []
        if not queue:
            return
        keep = []
        for h in queue:
            if now < h["at"]:
                keep.append(h)
                continue
            m = self.actor(h["attacker"])
            t = self.actor(h["target"])
            if (isinstance(m, Monster) and m.alive and m.map is not None
                    and t is not None and getattr(t, "alive", False)
                    and m.map is t.map
                    and abs(h["tx"] - t.x) <= h["range"]
                    and abs(h["ty"] - t.y) <= h["range"]):
                self._resolve_boss_magic(m, t, h["pwr"], now, h["magic_id"])
        self.combat_state["pending_boss_magic"] = keep

    def _bigheart_ai(self, m: Monster, now: int, attack_ms: int) -> None:
        """TBigHeartMonster（ObjMon2.pas:484-540，race 115 赤月恶魔/千年树妖）：

        站桩全屏地刺 Boss。原版要点：
        - Run 里**没有任何 Walk 分支**（继承 TAnimal.Run 只回血）——永不移动、
          永不追击；WalkSpeed=0 只是数据表象，机制在类结构；
        - ViewRange=16；每 ``NextHitTime``（AttackSpeed=2000ms）对视野方块
          ``abs(dx)<=16 and abs(dy)<=16`` 内**每一个**合法目标发
          ``RM_DELAYMAGIC(pwr, 目标坐标, range=1, 200ms)`` +
          ``RM_NORMALEFFECT(NE_HEARTPALP, 目标坐标)``——地刺在**目标脚下**
          爆出，不是 Boss 身上；
        - 伤害走魔法路径（GetMagStruckDamage，扣 MAC/魔法盾），非近战命中
          判定（无 melee_hit）；
        - HitMotion(RM_HIT)：Boss 播攻击帧（MA30 attack 段=本体鼓动动画）。
        """
        if now < m.next_attack_at:
            return
        targets = self._boss_targets(m, now, 16)
        if not targets:
            return
        m.next_attack_at = now + attack_ms
        pwr = m.roll_attack()
        self.broadcast_around(m.map, {"type": "attack", "attackerId": m.id,
                                      "targetId": targets[0].id, "damage": 0,
                                      "noDamage": True, "dir": m.dir,
                                      "x": targets[0].x, "y": targets[0].y},
                              m.x, m.y, SIGHT_RANGE)
        for t in targets:
            self.broadcast_around(m.map, {"type": "heartSpike",
                                          "x": t.x, "y": t.y}, m.x, m.y, SIGHT_RANGE)
            self._boss_magic_hit(m, t, pwr, now, delay_ms=200)

    def _spider_house_ai(self, m: Monster, now: int, walk_ms: int,
                         attack_ms: int) -> None:
        """TSpiderHouseMonster（ObjMon2.pas:760-830，race 116 幻影蜘蛛）：

        - ``StickMode := True`` + WalkSpeed=0：站桩巢穴；
        - 每 NextHitTime：MonsterNormalAttack（索敌）+ 有目标则 MakeChildSpider
          ——RM_HIT（产仔动作）+ 500ms 后在 ``CY+1`` 生一只爆裂蜘蛛
          （childlist 上限 15）；
        - 本服 Monster.csv 无爆裂蜘蛛（176/火炬原表有 race 117），按火炬权威
          行补数据；爆裂蜘蛛 = TExplosionSpider：贴脸自爆（DoSelfExplosion：
          ±1 方块物理+魔法各半）或出生 60s 自动引爆。
        """
        if now < m.next_attack_at:
            return
        target = self._acquire_target(m, now)
        if target is None:
            return
        m.next_attack_at = now + attack_ms
        m.dir = direction_toward(m.x, m.y, target.x, target.y, m.dir)
        self.broadcast_around(m.map, {"type": "attack", "attackerId": m.id,
                                      "targetId": target.id, "damage": 0,
                                      "noDamage": True, "dir": m.dir,
                                      "x": target.x, "y": target.y},
                              m.x, m.y, SIGHT_RANGE)
        # RM_ZEN_BEE 500ms 后产仔（SendDelayMsg(..., 500)）
        self.combat_state.setdefault("pending_spider_born", []).append(
            {"at": now + 500, "parent": m.id})

    def _tick_spider_born(self, now: int) -> None:
        queue = self.combat_state.get("pending_spider_born") or []
        if not queue:
            return
        keep = []
        for b in queue:
            if now < b["at"]:
                keep.append(b)
                continue
            parent = self.actor(b["parent"])
            if (not isinstance(parent, Monster) or not parent.alive
                    or parent.template is None or parent.template.race != 116):
                continue
            alive = [cid for cid in parent.child_ids
                     if (a := self.actor(cid)) is not None and a.alive]
            parent.child_ids = alive
            if len(alive) >= 15:
                continue
            # 原版落点 CX, CY+1（RunMsg RM_ZEN_BEE），被占则就近找空格
            t = self.monster_templates.get("爆裂蜘蛛")
            gm = parent.map
            if t is None or gm is None:
                continue
            pos = None
            for dx, dy in ((0, 1), (1, 1), (-1, 1), (1, 0), (-1, 0), (0, 0)):
                x, y = parent.x + dx, parent.y + dy
                if (gm.inside(x, y) and gm.can_walk(x, y)
                        and not gm.occupied(x, y)):
                    pos = (x, y)
                    break
            if pos is None:
                continue
            child = self._spawn_monster(gm, t, pos[0], pos[1],
                                        respawn_interval_ms=-1,
                                        allow_elite=False)
            child.no_respawn = True
            parent.child_ids.append(child.id)
            self.broadcast_entity_add(child)
        self.combat_state["pending_spider_born"] = keep

    def _explosion_spider_ai(self, m: Monster, now: int, attack_ms: int) -> None:
        """TExplosionSpider（ObjMon2.pas:655-740，race 117 爆裂蜘蛛）：
        追击目标，进入攻击距离即**自爆**（DoSelfExplosion：自己 HP=0，
        ±1 方块所有合法目标吃 (物理+魔法)/2 各半）；60 秒倒计时到也自爆。"""
        if m.explode_at == 0:
            m.explode_at = now + 60_000
        if now >= m.explode_at:
            self._self_explode(m, now)
            return
        target = self._acquire_target(m, now)
        if target is None:
            if now >= m.next_move_at:
                m.next_move_at = now + max(200, m.template.walkSpeed or 500)
                # Wondering（原版 TMonster 基础 AI 乱走）
                if random.random() < 0.05 and self.try_move(m, m.dir):
                    self.broadcast_move(m)
            return
        d = m.distance_to(target)
        if d <= 1:
            self._self_explode(m, now)
            return
        if now >= m.next_move_at:
            m.next_move_at = now + max(200, m.template.walkSpeed or 500)
            if self._walk_toward(m, target.x, target.y):
                self.broadcast_move(m)

    def _self_explode(self, m: Monster, now: int) -> None:
        """DoSelfExplosion（ObjMon2.pas:668-697）：pwr=DC 掷点，±1 方块
        目标各吃 ``GetHitStruckDamage(pwr/2) + GetMagStruckDamage(pwr/2)``，
        然后自己死亡（不走掉落——原版 WAbil.HP:=0 后 Die 正常掉，本服保留
        正常掉落：幻影蜘蛛巢被拆时小蜘蛛爆一地是原版体验）。"""
        pwr = m.roll_attack()
        for a in list(m.map.actors.values()):
            if a is m or not getattr(a, "alive", False):
                continue
            if not isinstance(a, (Player, Monster)):
                continue
            if isinstance(a, Monster) and a.master_id < 0:
                continue
            if max(abs(a.x - m.x), abs(a.y - m.y)) > 1:
                continue
            half = pwr // 2
            if isinstance(a, Player):
                d1 = max(0, half - int(a.combat.get("acMax", 0)))
                d2 = mag_struck_damage(a, half, now)
                dmg = d1 + d2
                if dmg > 0:
                    a.hp = max(0, a.hp - dmg)
                    self.wear_struck(a, dmg, attacker=m)
                    self.send_stats(a)
                    if a.hp <= 0:
                        self.kill_player(a, m)
            else:
                d1 = max(0, half - (a.template.ac if a.template else 0))
                d2 = max(0, half - (a.template.mac if a.template else 0))
                dmg = d1 + d2
                if dmg > 0:
                    a.hp = max(0, a.hp - dmg)
                    self.send_stats(a)
                    if a.hp <= 0:
                        self.kill_monster(a, now, None)
        self.kill_monster(m, now, None)

    def _centipede_king_ai(self, m: Monster, now: int, walk_ms: int,
                           attack_ms: int) -> None:
        """TCentipedeKingMonster（ObjMon2.pas:366-478，race 107 触龙神）：

        - 出生潜地（HideMode）；10 秒后视野方块 abs<=4 有目标才 ComeOut
          （RM_DIGUP + **HP 回满**）；
        - 出土后每 NextHitTime 对视野 abs<=6 内**全部**目标发
          RM_DELAYMAGIC(range=2, 600ms)（魔法伤害）；1/4 概率附加毒：
          3/4 掉血毒 60s、1/4 石化（麻痹）5 分钟；
        - 攻击后 3 秒内不吃 inherited Run（原版结构）；离目标 >6 或 10 秒
          无目标 ComeDown 潜回（entityRemove，玩家看到「钻地」）。"""
        if m.emerge_at == 0:
            m.emerge_at = now
        if m.hidden:
            if now - m.emerge_at < 10_000:
                return
            targets = self._boss_targets(m, now, 4)
            if targets:
                m.hidden = False
                m.emerge_at = now
                m.hp = m.max_hp       # ComeOut override：HP 拉满
                m.dir = direction_toward(m.x, m.y, targets[0].x, targets[0].y, m.dir)
                self.broadcast_around(
                    m.map, {"type": "digUp", "entity": m.brief_json(),
                            "x": m.x, "y": m.y, "dir": m.dir},
                    m.x, m.y, SIGHT_RANGE)
            return
        targets = self._boss_targets(m, now, 6)
        if not targets:
            # 原版：无目标时走 TMonster.Run 尾分支 Wondering 乱走；出土/潜回
            # 满 10 秒才 ComeDown（3 秒门只挡外层显式攻击，尾 inherited Run
            # 的 virtual AttackTarget 不受其限——攻击始终按 HitTime 冷却）。
            if now - m.emerge_at > 10_000:
                m.hidden = True
                m.emerge_at = now
                self.broadcast_around(m.map, {"type": "entityRemove", "id": m.id},
                                      m.x, m.y, SIGHT_RANGE)
            elif now >= m.next_move_at:
                m.next_move_at = now + walk_ms
                if random.random() < 0.05 and self.try_move(m, m.dir):
                    self.broadcast_move(m)
            return
        if now < m.next_attack_at:
            return
        m.next_attack_at = now + attack_ms
        m.dir = direction_toward(m.x, m.y, targets[0].x, targets[0].y, m.dir)
        pwr = m.roll_attack()
        self.broadcast_around(m.map, {"type": "attack", "attackerId": m.id,
                                      "targetId": targets[0].id, "damage": 0,
                                      "noDamage": True, "dir": m.dir,
                                      "x": targets[0].x, "y": targets[0].y},
                              m.x, m.y, SIGHT_RANGE)
        for t in targets:
            self._boss_magic_hit(m, t, pwr, now, delay_ms=600, range_=2)
            if random.random() < 0.25:
                if random.random() < 2 / 3:
                    self._apply_sting_poison(t, now)
                else:
                    self._apply_sting_stone(t, now)
        m.target_id = targets[0].id

    def _apply_sting_poison(self, t, now: int) -> None:
        """触龙神掉血毒 POISON_DECHEALTH 60s lv3（MakePoison 语义：取较长时间）。"""
        ticks = max(1, java_round(60 * 1000 / POISON_INTERVAL_MS))
        if getattr(t, "poison_ticks", 0) < ticks:
            t.poison_ticks = ticks
        t.poison_damage = 3
        self.send_stats(t)

    def _apply_sting_stone(self, t, now: int) -> None:
        """触龙神石化 POISON_STONE 5 分钟（原版 sec=5「小时?」注释=5*60s 档；
        MakePoison 取较长值）。玩家：禁施法；怪物：paralyzed_until 全停。"""
        if isinstance(t, Player):
            t.stone_until = max(t.stone_until, now + 300_000)
        else:
            t.paralyzed_until = max(t.paralyzed_until, now + 300_000)
        self.send_stats(t)

    def _hit_hit2_splash(self, m: Monster, target, hitpwr: int, magpwr: int,
                         now: int) -> None:
        """原版 ``HitHitEx2``（ObjBase.pas:5695-5722）：目标格 ±1 方块全部
        合法目标吃 ``GetHitStruckDamage(hitpwr) + GetMagStruckDamage(magpwr)``
        ——无命中判定（溅射必中）、无 RM_DELAYMAGIC 两步（单步结算）。
        祖玛教主 Attack=HitHit2(target,0,pwr)（纯魔法）、
        沃玛教主 Attack=HitHit2(target,pwr/2,pwr/2)（物理+魔法各半）。"""
        for a in self._proper_targets_around(m, target.x, target.y, 1, now):
            d1 = d2 = 0
            if hitpwr > 0:
                if isinstance(a, Player):
                    d1 = max(0, hitpwr - int(a.combat.get("acMax", 0)))
                else:
                    d1 = max(0, hitpwr - (a.template.ac if a.template else 0))
            if magpwr > 0:
                d2 = mag_struck_damage(a, magpwr, now)
            dmg = d1 + d2
            # 攻城怪打守卫的保底（与 _ranged_damage 同款隔离分支）：沃玛教主
            # 走 HitHit2(pwr/2, pwr/2)，两段各自减 AC30/MAC30 恒 ≤0，原本
            # 完全绕过 _ranged_damage 的 siege_min_damage，导致保底调到 20
            # 教主仍打不动弓箭护卫。只对 mod 刷的怪（字段>0）+ 守卫生效，
            # 野怪互殴/祖玛教主/玩家伤害逐字节不变。原版对半拆保持不变。
            floor = int(getattr(m, "siege_min_damage", 0) or 0)
            if (floor > 0 and isinstance(a, Monster)
                    and a.race in GUARD_RACES):
                dmg = max(floor, dmg)
            if dmg <= 0:
                continue
            if isinstance(a, Player):
                a.hp = max(0, a.hp - dmg)
                self.wear_struck(a, dmg, attacker=m)
                self.broadcast_around(m.map, {"type": "attack",
                                              "attackerId": m.id,
                                              "targetId": a.id, "damage": dmg,
                                              "noAttackAnim": True,
                                              "x": a.x, "y": a.y},
                                      a.x, a.y, SIGHT_RANGE)
                self.send_stats(a)
                if a.hp <= 0:
                    self.kill_player(a, m)
            else:
                a.hp = max(0, a.hp - dmg)
                self.send_stats(a)
                if a.hp <= 0:
                    self.kill_monster(a, now, None)

    def _sculpture_ai(self, m: Monster, now: int, walk_ms: int,
                      attack_ms: int, king: bool) -> None:
        """TScultureMonster / TScultureKingMonster（ObjMon.pas:1146/1220，
        race 101/102 祖玛雕像·卫士 / 祖玛教主）：

        - 出生石像态（stone=True）：可见、不可攻击、不动；
        - 合法目标进入 ``abs<=2`` 方块 → MeltStone 化形（RM_DIGUP）：
          雕像触发**周围 7 格全部雕像一起**化形（MeltStoneAll）；
          教主化形时脚下挂 ET_SCULPEICE 事件（火炬源码只创建不处理，忽略）；
        - 化形后走普通怪逻辑（教主 HitHit2=溅射魔法伤害、雕像普通近战）；
        - 教主每掉一档血（DangerLevel 5→0）CallFollower：召 6~11 只
          祖玛卫士/雕像/弓箭手（childlist 上限 30）；满血重置 5。"""
        if m.stone:
            for t in self._boss_targets(m, now, 2):
                m.stone = False
                m.dir = direction_toward(m.x, m.y, t.x, t.y, m.dir)
                self.broadcast_around(
                    m.map, {"type": "digUp", "entity": m.brief_json(),
                            "x": m.x, "y": m.y, "dir": m.dir},
                    m.x, m.y, SIGHT_RANGE)
                if not king:
                    # MeltStoneAll：周围 7 格石像同伴一起醒
                    for a in self.nearby(m.map, m.x, m.y, 7):
                        if (isinstance(a, Monster) and a is not m and a.stone
                                and a.template is not None
                                and a.template.race == 101):
                            a.stone = False
                            self.broadcast_around(
                                m.map, {"type": "digUp", "entity": a.brief_json(),
                                        "x": a.x, "y": a.y, "dir": a.dir},
                                a.x, a.y, SIGHT_RANGE)
                m.next_move_at = now + 1000 if not king else now + 2000
                break
            if m.stone:
                return
        if king:
            # CallFollower：血量每跌一档召一次随从。原版判定
            # `if (HP/MaxHP*5) < DangerLevel and DangerLevel > 0 then Dec + 召唤`
            # ——HP/MaxHP*5 是 0~5 的浮点档（火炬 ObjMon.pas:1317），满血=5。
            tier = m.hp / m.max_hp * 5 if m.max_hp > 0 else 5
            if tier < m.danger_level and m.danger_level > 0:
                m.danger_level -= 1
                self._zuma_call_follower(m, now)
            if m.hp >= m.max_hp:
                m.danger_level = 5
        # 化形后：教主走溅射攻击（HitHit2 物理0+魔法pwr，目标±1 全吃），
        # 雕像/卫士走普通近战。
        target = self._acquire_target(m, now)
        if target is None:
            return
        d = m.distance_to(target)
        if king and d <= 1 and now >= m.next_attack_at:
            m.next_attack_at = now + attack_ms
            m.dir = direction_toward(m.x, m.y, target.x, target.y, m.dir)
            pwr = m.roll_attack()
            self.broadcast_around(m.map, {"type": "attack", "attackerId": m.id,
                                          "targetId": target.id, "damage": 0,
                                          "noDamage": True, "dir": m.dir,
                                          "x": target.x, "y": target.y},
                                  m.x, m.y, SIGHT_RANGE)
            # Attack 覆写 = HitHit2(target, 0, pwr, TRUE)：目标格 ±1 全体纯魔法
            self._hit_hit2_splash(m, target, 0, pwr, now)
            return
        self._monster_ai_generic(m, now, walk_ms, attack_ms)

    def _zuma_call_follower(self, m: Monster, now: int) -> None:
        """CallFollower（ObjMon.pas:1258-1297）：count=6+Random(6)，正前方落点，
        随从名 4 选 1（火炬 ini Names Zuma1~4；本服数据用 卫士/雕像/弓箭手 系），
        childlist 上限 30。"""
        pool = ["祖玛卫士", "祖玛雕像", "祖玛弓箭手", "祖玛卫士"]
        count = 6 + random.randint(0, 5)
        gm = m.map
        if gm is None:
            return
        m.child_ids = [cid for cid in m.child_ids
                       if (a := self.actor(cid)) is not None and a.alive]
        for _ in range(count):
            if len(m.child_ids) >= 30:
                break
            name = random.choice(pool)
            t = self.monster_templates.get(name)
            if t is None:
                continue
            pos = self._front_near(gm, m.x, m.y, m.dir)
            if pos is None:
                continue
            child = self._spawn_monster(gm, t, pos[0], pos[1],
                                        respawn_interval_ms=-1,
                                        allow_elite=False)
            child.no_respawn = True
            m.child_ids.append(child.id)
            self.broadcast_entity_add(child)

    def _cow_king_ai(self, m: Monster, now: int, walk_ms: int,
                     attack_ms: int) -> None:
        """TCowKingMonster（ObjMon.pas:846-930，race 92 沃玛教主/虹魔教主/统领）：

        - 30 秒一次：目标存在且脚下 8 邻居 ≥5 格不可走（被墙/坑围死）→
          SpaceMove 到目标背后格（GetBackPosition），落点不可走则随机；
        - 血量跨档（CrazyCount = 7 - HP//(MaxHP/7)，掉到 ≥2 档触发一次）：
          蓄力 8 秒（攻速 10000ms）→ 狂暴 8 秒（攻 500ms/走 400ms）→ 还原；
        - 其余走普通近战（沃玛教主本身是近战怪，「闪电」是客户端表现误传，
          源码只有 HitHit2 溅射给虹魔教主？——虹魔教主 race 92 同样近战）。"""
        if m.jump_at == 0:
            m.jump_at = now + 30_000
        target = self.actor(m.target_id) if m.target_id >= 0 else None
        if target is None or not target.alive or target.map is not m.map:
            target = None
        if target is not None and now >= m.jump_at:
            m.jump_at = now + 30_000
            blocked = 0
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    if dx == 0 and dy == 0:
                        continue
                    x, y = m.x + dx, m.y + dy
                    if not (m.map.inside(x, y) and m.map.can_walk(x, y)):
                        blocked += 1
            if blocked >= 5:
                pos = self._back_near(m.map, target.x, target.y, target.dir)
                if pos is None:
                    pos = self._free_near(m.map, target.x, target.y, 4)
                if pos is not None:
                    self._monster_space_move(m, pos)
                    return
        # 血量档位（原版 7 档：CrazyCount = 7 - HP div (MaxHP div 7)）
        seg = max(1, m.max_hp // 7)
        cc = 7 - m.hp // seg
        if 2 <= cc != m.crazy_count and m.crazy_mode == 0:
            m.crazy_mode = 1
            m.crazy_until = now + 8_000
        m.crazy_count = cc
        if m.crazy_mode == 1 and now >= m.crazy_until:
            m.crazy_mode = 2
            m.crazy_until = now + 8_000
        elif m.crazy_mode == 2 and now >= m.crazy_until:
            m.crazy_mode = 0
        if m.crazy_mode == 1:
            attack_ms = 10_000
        elif m.crazy_mode == 2:
            attack_ms, walk_ms = 500, 400
        # 原版 TCowKingMonster.Attack = HitHit2(target, pwr/2, pwr/2, TRUE)
        # ——贴身溅射（物理+魔法各半，±1 方块），不是单体近战。
        self._monster_ai_generic(m, now, walk_ms, attack_ms, splash=1)

    def _monster_space_move(self, m: Monster, pos: tuple[int, int]) -> None:
        """怪版 SpaceMove（ObjBase.pas:4359，mtype=0 → RM_SPACEMOVE_SHOW）：
        旧位 spaceMoveHide → 换位 → 新位 spaceMoveShow（沃玛教主脱围瞬移）。"""
        gm = m.map
        if gm is None:
            return
        ox, oy = m.x, m.y
        self.broadcast_around(gm, {"type": "spaceMoveHide", "x": ox, "y": oy,
                                   "variant": 0}, ox, oy, SIGHT_RANGE)
        gm.remove(m.id)
        m.x, m.y = pos
        gm.add(m)
        self.broadcast_around(gm, {"type": "spaceMoveShow", "x": m.x, "y": m.y,
                                   "variant": 0}, m.x, m.y, SIGHT_RANGE)
        self.broadcast_move(m)

    def _monster_ai_generic(self, m: Monster, now: int, walk_ms: int,
                            attack_ms: int, splash: int = 0) -> None:
        """通用近战逻辑（化形祖玛/沃玛复用）：追击 + 贴身近战。

        ``splash``：0=普通单体近战；1=HitHit2(pwr/2,pwr/2)（沃玛教主）；
        2=HitHit2(0,pwr)（祖玛教主，纯魔法溅射）。溅射走目标格 ±1 方块。"""
        target = self._acquire_target(m, now)
        if target is None:
            if now >= m.next_move_at:
                m.next_move_at = now + walk_ms
                if random.random() < 0.05:
                    if random.random() < 0.25:
                        m.dir = int(random.random() * 8)
                    elif self.try_move(m, m.dir):
                        self.broadcast_move(m)
            return
        d = m.distance_to(target)
        if d == 1:
            if now >= m.next_attack_at:
                m.next_attack_at = now + attack_ms
                m.dir = direction_toward(m.x, m.y, target.x, target.y, m.dir)
                if splash:
                    pwr = m.roll_attack()
                    self.broadcast_around(m.map, {"type": "attack",
                                                  "attackerId": m.id,
                                                  "targetId": target.id,
                                                  "damage": 0, "noDamage": True,
                                                  "dir": m.dir,
                                                  "x": target.x, "y": target.y},
                                          m.x, m.y, SIGHT_RANGE)
                    if splash == 1:
                        self._hit_hit2_splash(m, target, pwr // 2, pwr // 2, now)
                    else:
                        self._hit_hit2_splash(m, target, 0, pwr, now)
                    return
                dmg = self._ranged_damage(m, target)
                if not melee_hit(m, target) or dmg <= 0:
                    self.broadcast_around(m.map, {"type": "attack",
                                                  "attackerId": m.id,
                                                  "targetId": target.id,
                                                  "damage": 0, "noDamage": True,
                                                  "dir": m.dir,
                                                  "x": target.x, "y": target.y},
                                          m.x, m.y)
                elif isinstance(target, Player):
                    self._apply_hit_to_player(m, target, dmg)
                else:
                    target.hp = max(0, target.hp - dmg)
                    self._send_hits(m, target, dmg)
                    if target.hp <= 0:
                        self.kill_monster(target, now, None)
        elif now >= m.next_move_at:
            m.next_move_at = now + walk_ms
            if self._walk_toward(m, target.x, target.y):
                self.broadcast_move(m)

    def _chicken_deer_ai(self, m: Monster, now: int, walk_ms: int) -> None:
        """原版 ``TChickenDeer``（ObjMon.pas:531-598，鹿/羊 1/30 变种）：

        - ``Create`` 设 ``m_nViewRange := 5``（比普通鹿的默认视野更近）；
        - ``Run`` 遍历 ``m_VisibleActors`` 找**最近**的合法目标，找到就
          ``m_boRunAwayMode := True`` 并记为目标；``TMonster.Run`` 的逃跑分支
          （ObjMon.pas:447）**跳过 AttackTarget**，所以这种鹿/羊永不攻击；
        - 目标 ``abs <= 6`` 才起步逃跑，走位点由 ``GetNextPosition`` 取背离方向。
        这里按「朝背离目标的方向走一格」实现，走不通就试相邻两个方向；目标
        离开视野后恢复 ``Wondering``（原版同款随机乱走）。
        """
        nearest = None
        nd = CHICKEN_DEER_VIEW + 1
        for p in self.players():
            if p.map is not m.map or not p.alive or p.hide_until > now:
                continue
            d = p.distance_to(m)
            if d <= CHICKEN_DEER_VIEW and d < nd:
                nearest, nd = p, d
        if nearest is None:
            m.target_id = -1
            if now >= m.next_move_at:
                m.next_move_at = now + walk_ms
                if random.random() < 0.35:
                    m.dir = int(random.random() * 8)
                    if self.try_move(m, m.dir):
                        self.broadcast_move(m)
            return
        m.target_id = nearest.id
        if nd > CHICKEN_DEER_RUN or now < m.next_move_at:
            return
        m.next_move_at = now + walk_ms
        away = direction_toward(nearest.x, nearest.y, m.x, m.y, m.dir)
        for delta in (0, 1, -1, 2, -2):
            d = (away + delta) & 7
            if self.try_move(m, d):
                self.broadcast_move(m)
                return

    def _stick_ai(self, m: Monster, now: int, attack_ms: int) -> None:
        """原版 TStickMonster（ObjMon2.pas:154-297，race 85 食人花）：

        - ``m_boStickMode := True``：**永不移动**（Run 里没有任何 WalkTo）；
        - ``m_boFixedHideMode := True``：默认潜地隐藏，``CheckComeOut`` 有
          活目标 ``abs<4``（nComeOutValue）才 ComeOut（RM_DIGUP），
          目标死亡/无/``abs>4``（nAttackRange）就 ComeDown（RM_DIGDOWN）；
        - 出土后只 ``GetAttackDir`` 打相邻格，够不着也**不会**走过去。

        隐藏态不进视野快照（_sight_actors/nearby 过滤 hidden），出土广播
        entityAdd、潜回广播 entityRemove，客户端即出现/消失。
        """
        target = self._acquire_target(m, now)
        if m.hidden:
            if target is not None and m.distance_to(target) < 4:
                m.hidden = False
                # 原版 TStickMonster.ComeOut（ObjMon2.pas:203）也是 RM_DIGUP，
                # 不是单纯的实体出现 —— 客户端要播 ActDeath 出土动画 + 尘土。
                self.broadcast_around(
                    m.map,
                    {"type": "digUp", "entity": m.brief_json(),
                     "x": m.x, "y": m.y, "dir": m.dir},
                    m.x, m.y, SIGHT_RANGE)
            return
        if target is None or m.distance_to(target) > 4:
            m.hidden = True
            self.broadcast_around(m.map, {"type": "entityRemove", "id": m.id},
                                  m.x, m.y)
            return
        if m.distance_to(target) == 1 and now >= m.next_attack_at:
            m.next_attack_at = now + attack_ms
            m.dir = direction_toward(m.x, m.y, target.x, target.y, m.dir)
            dmg = self._ranged_damage(m, target)
            if not melee_hit(m, target):
                # 原版 TStickMonster 攻击同样走 TBaseObject._Attack：未命中只发
                # RM_HIT（张嘴动作），不结算伤害。
                self.broadcast_around(m.map, {"type": "attack", "attackerId": m.id,
                                              "targetId": target.id, "damage": 0,
                                              "noDamage": True,
                                              "dir": m.dir,
                                              "x": target.x, "y": target.y},
                                      m.x, m.y)
            elif dmg <= 0:
                self.broadcast_around(m.map, {"type": "attack", "attackerId": m.id,
                                              "targetId": target.id, "damage": 0,
                                              "noDamage": True,
                                              "dir": m.dir,
                                              "x": target.x, "y": target.y},
                                      m.x, m.y)
            else:
                if isinstance(target, Player):
                    self._apply_hit_to_player(m, target, dmg)
                else:
                    # 食人花够得着的也可能是道士宝宝（Monster，master_id>=0）；
                    # 和 _monster_ai 近战 / _tick_pending_ranged_hits 同款走通用
                    # 怪打怪结算。此前直接调 _apply_hit_to_player 会读
                    # target.mana_to_health（仅 Player 有）抛 AttributeError，
                    # 让这一轮 tick 后面的逻辑全被跳过（GM-ANALYSIS §0.1）。
                    target.hp = max(0, target.hp - dmg)
                    self._send_hits(m, target, dmg)
                    if target.hp <= 0:
                        self.kill_monster(target, now, None)

    def _summon_ai(self, m: Monster, now: int) -> None:
        """宠物跟随 / 协助攻击 / 神兽变身 / 升级（``GameWorld.summonAi``）。"""
        master = self.actor(m.master_id)
        if not isinstance(master, Player) or not master.alive:
            return
        if m.master_name != master.name:
            # 诱惑成功的怪 master_id 就地改写（handlers_combat._tamming），
            # 客户端此前收到的 entityAdd 没有主人信息 → 首轮补名并重播
            # entityAdd，名字「(主人名)」后缀与小地图蓝点即时生效
            # （原版靠 GetShowName 括号，ObjBase.pas:2660-2662）。
            m.master_name = master.name
            self.broadcast_entity_add(m)
        # 原版 TSlave.Run（ObjMon.pas:489-495）：主人换图、或拉开超过 20 格时
        # ``SpaceMove(master.map, backX, backY, 1)`` 直接瞬移跟过去（不是留在原地）。
        if (master.map is not m.map
                or abs(master.x - m.x) > 20 or abs(master.y - m.y) > 20):
            self._slave_space_move(m, master)
            return
        hit_interval = max(500, 3000 - m.slave_make_level * 600)
        walk_interval = max(200, 1200 - m.slave_make_level * 250)
        enemy = None
        mt = self.actor(master.target_id) if master.target_id >= 0 else None
        if (isinstance(mt, Monster) and mt.alive and mt.map is m.map
                and mt.master_id < 0 and m.distance_to(mt) <= 11):
            enemy = mt
        if enemy is None:
            enemy = self._nearest_enemy(master, m)

        if m.race == 113:
            if enemy is not None:
                if not m.transformed:
                    m.transformed = True
                    m.race_img = 55
                    m.appr = 171
                    self.send_stats(m)
                m.change_face_at = now
            elif m.transformed and now - m.change_face_at > 60_000:
                m.transformed = False
                m.race_img = 54
                m.appr = 170
                self.send_stats(m)

        if enemy is not None:
            d = m.distance_to(enemy)
            ranged = m.race == 113 and m.transformed
            if d <= (2 if ranged else 1):
                if now >= m.next_attack_at:
                    m.next_attack_at = now + hit_interval
                    m.dir = direction_toward(m.x, m.y, enemy.x, enemy.y, m.dir)
                    if not melee_hit(m, enemy):
                        # 宝宝攻击也走 _Attack 的命中判定
                        self.broadcast_around(enemy.map,
                                              {"type": "attack", "attackerId": m.id,
                                               "targetId": enemy.id, "damage": 0,
                                               "noDamage": True, "dir": m.dir,
                                               "x": enemy.x, "y": enemy.y},
                                              enemy.x, enemy.y)
                        return
                    dmg = max(1, m.roll_attack()
                              - (enemy.template.ac if enemy.template else 0))
                    enemy.hp = max(0, enemy.hp - dmg)
                    self._send_hits(m, enemy, dmg)
                    # 原版 TAnimalObject.Struck(hiter) → SetTargetCreat(hiter)：
                    # 被打的怪记仇，怪转头打宝宝（这就是道士宝宝顶怪的仇恨来源）
                    enemy.last_hiter_id = m.id
                    enemy.target_id = m.id
                    if enemy.hp <= 0:
                        self.kill_monster(enemy, now, master)
                        t = enemy.template
                        # 宝宝击杀：主人按 CalcGetExp（ObjBase.pas:20845-20852），
                        # 经验取怪物实例值（复活僵尸会 div 2）
                        exp = calc_get_exp(master.level, t.level if t else 1,
                                           enemy.exp)
                        self.add_exp(master, self.kill_exp(
                            t.name if t else enemy.name, exp))
                        self._gain_slave_exp(m, enemy)
            elif now >= m.next_move_at:
                m.next_move_at = now + walk_interval
                if self._walk_toward(m, enemy.x, enemy.y):
                    self.broadcast_move(m)
        elif m.distance_to(master) > 2 and now >= m.next_move_at:
            m.next_move_at = now + walk_interval
            if self._walk_toward(m, master.x, master.y):
                self.broadcast_move(m)

    def _slave_space_move(self, m: Monster, master: Player, front: bool = False) -> None:
        """宝宝瞬移（原版 ``TBaseObject.SpaceMove(..., 1)``，ObjMon.pas:494）。

        原版 ``nInt=1`` → ``RM_SPACEMOVE_SHOW2``（magic 1600，10 帧×30ms），
        离开时还有 ``RM_SPACEMOVE_FIRE`` → ``SM_SPACEMOVE_HIDE2``（magic 1590）。
        本项目沿用玩家传送的两段消息（``spaceMoveHide``/``spaceMoveShow`` +
        ``variant=1``），旧地图先移除实体、新地图重新下发快照。

        front=False：宝宝跟随跟随落主人**背后**一格（``GetBackPosition``）；
        front=True：召唤召回（原版 ``RecallSlave``，ObjBase.pas:21940-21958）
        落主人**面前**一格（``GetFrontPosition``），召唤神兽宝宝存活期间
        再施放走这条路（Magic.pas:1382-1384）。
        """
        if master.map is None:
            return
        if front:
            pos = self._front_near(master.map, master.x, master.y, master.dir)
        else:
            pos = self._back_near(master.map, master.x, master.y, master.dir)
        if pos is None:
            return
        old_map, ox, oy = m.map, m.x, m.y
        self.broadcast_around(old_map, {"type": "spaceMoveHide", "x": ox, "y": oy,
                                        "variant": 1}, ox, oy, SIGHT_RANGE)
        moved_map = old_map is not master.map
        if moved_map:
            if old_map is not None:
                old_map.remove(m.id)
            self.broadcast_around(old_map, {"type": "entityRemove", "id": m.id},
                                  ox, oy, SIGHT_RANGE)
        m.x, m.y = pos
        m.dir = master.dir
        if moved_map:
            master.map.add(m)
            self.broadcast_entity_add(m)
        else:
            master.map.reposition(m, pos[0], pos[1])
        self.broadcast_around(m.map, {"type": "spaceMoveShow", "x": m.x, "y": m.y,
                                      "variant": 1}, m.x, m.y, SIGHT_RANGE)

    def _follow_summons(self, p: Player) -> None:
        """主人过门/传送后，宝宝立刻跟过去（原版下一次 TSlave.Run 才动，
        但本项目空图不跑 AI，必须在这里主动搬）。"""
        for a in list(self.actors.values()):
            if (isinstance(a, Monster) and a.alive and a.master_id == p.id
                    and a.map is not p.map):
                self._slave_space_move(a, p)

    def _nearest_enemy(self, master: Player, self_m: Monster) -> Monster | None:
        if master.map is None:
            return None
        best, best_d = None, 6
        for a in self.nearby(master.map, master.x, master.y, 6):
            if (isinstance(a, Monster) and a.alive and a.id != self_m.id
                    and a.master_id < 0):
                d = self_m.distance_to(a)
                if d < best_d:
                    best, best_d = a, d
        return best

    def _gain_slave_exp(self, slave: Monster, killed: Monster) -> None:
        lv = slave.slave_exp_level
        more = SLAVE_UP_EXP[lv] if 0 <= lv < len(SLAVE_UP_EXP) else 0
        # 火炬 ObjBase.pas:3676 `Result := 100 + (Abil.Level * 15) + more`：
        # 基数是召唤兽**自身固有等级**（模板 Lv，本服 slave.level），不是被杀怪
        # 等级。2026-12-07 按用户拍板还原；改前用 killed.level 属本服差异。
        next_exp = 100 + slave.level * 15 + more
        slave.slave_exp += killed.level
        if slave.slave_exp > next_exp:
            slave.slave_exp -= next_exp
            if slave.slave_exp_level < slave.slave_make_level * 2 + 1:
                slave.slave_exp_level += 1
                self._apply_slave_level(slave)

    def _apply_slave_level(self, slave: Monster) -> None:
        lv = slave.slave_exp_level
        base_hp = slave.template.hp if slave.template else slave.max_hp
        # 原版 ApplySlaveLevelAbilitys 特殊分支是 RC_WHITESKELETON(100) /
        # RC_ELFMON(113) / RC_ELFWARRIORMON(114)（ObjBase.pas:3699-3702，
        # Grobal2.pas:1282/1294/1295）。本服召唤骷髅正是 race=100；原先写成
        # (86,113) 把 86=RC_SKELETON（普通野怪骷髅）当成召唤兽，真正的白骷髅
        # 反而落进通用公式，DC/HP 成长偏低。
        if slave.race in (100, 113, 114):
            slave.slave_dc_bonus = java_round(3 * (0.3 + lv * 0.1) * lv)
            # 原版取整时点：Round(base*(0.3+lv*0.1)) 后再乘 lv（:3705/:3709）。
            slave.max_hp = base_hp + java_round(base_hp * (0.3 + lv * 0.1)) * lv
        else:
            slave.slave_dc_bonus = 2 * lv
            slave.max_hp = min(base_hp + 60 * lv,
                               base_hp + java_round(base_hp * 0.15) * lv)
        slave.hp = min(slave.hp, slave.max_hp)
        # 原版 GainSlaveExp 升级即 ChangeNameColor → SM_CHANGENAMECOLOR 即时广播
        #（ObjBase.pas:3687/3873-3875/12755-12760）。brief_json 的 nameColor
        # 只在 entityAdd 时下发，stats 不带就得到下次出视野再进才变色——
        # 玩家体感就是「宝宝不升级」。extras 已在 send_stats 支持（:2198-2199）。
        color = (SLAVE_COLORS[lv] if 0 <= lv < len(SLAVE_COLORS)
                 else NAME_COLOR_DEFAULT)
        self.send_stats(slave, {"nameColor": color})

    def fill_slave_spawn_hp(self, slave: Monster) -> None:
        """造宝宝瞬间按原版补一半当前血（MakeSlave，ObjBase.pas:5994-5996）。

        召唤流程是 spawn_summon（HP=模板值）→ _apply_slave_level（抬 MaxHP，
        不碰 HP）→ 本方法。原版在 RecalcAbilitys 之后紧跟：
            if mon.WAbil.HP < mon.WAbil.MaxHP then
               mon.WAbil.HP := mon.WAbil.HP + (mon.WAbil.MaxHP - mon.WAbil.HP) div 2
        故 lv2 白骷髅（模板 60、抬到 120）= 60 + (120-60)/2 = **90/120**，
        既非满血也非半血。此步只在召唤瞬间一次——战斗中 GainSlaveExp 升级
        走纯 RecalcAbilitys（:3686）不再补，所以绝不能并进 _apply_slave_level。
        """
        if slave.hp < slave.max_hp:
            slave.hp += (slave.max_hp - slave.hp) // 2
            self.send_stats(slave)

    def _acquire_target(self, m: Monster, now: int) -> Actor | None:
        """目标获取（带全图扫描节流），管理 ``m.target_id`` 并返回当前目标。

        - 缓存目标有效（存活/同图/未隐身/未隐遁/仇恨半径内）→ O(1) 直接沿用，
          攻击与追击行为与逐 tick 重扫完全一致；
        - 目标失效 → 到 ``next_scan_at`` 才做一次全图重扫（``_resolve_target``），
          其余 tick 返回 None（怪原地游走——原版扫不到目标也是同样表现），
          扫描时刻按 ``m.id % 5`` 错峰，避免全图怪同 tick 集体重扫；
        - 被打时 Struck 逻辑直接写 ``m.target_id``，下一 tick 即被当作缓存
          目标沿用，仇恨响应不受节流影响（原版 SetTargetCreat 语义）。
        """
        cur = self.actor(m.target_id) if m.target_id >= 0 else None
        if (cur is not None and cur.alive and cur.map is m.map
                and m.distance_to(cur) <= AGGRO_RANGE
                and not getattr(cur, "hidden", False)
                and (not isinstance(cur, Player) or cur.hide_until <= now)):
            return cur
        if now < m.next_scan_at:
            if m.target_id >= 0 and self.actor(m.target_id) is None:
                m.target_id = -1    # 目标实体已被移除（尸体清掉），别悬挂
            return None
        m.next_scan_at = now + MON_SCAN_MS + (m.id % 5) * 100
        t = self._resolve_target(m, now)
        m.target_id = t.id if t is not None else -1
        return t

    def _resolve_target(self, m: Monster, now: int) -> Actor | None:
        t = m.template
        is_guard = t is not None and t.race in GUARD_RACES
        if t is not None and t.race in SUPER_GUARD_RACES:
            # 大刀守卫 TSuperGuard.Run（ObjGuard.pas:87-126）：每攻击冷却扫视野
            # (m_nViewRange=7)，目标条件 = PKLevel>=2 的玩家 或 race>=RC_MONSTER(80)
            # 且非任务怪的**任何对象（含玩家召唤物）**，取扫描到的第一个锁定。
            # race 12 TPetSuperGuard（m_boAttackPet=False）不打有主的召唤物，
            # 除非它正以自己为目标（ObjGuard.pas:108-119）。守卫不移动，站桩打。
            for a in list(m.map.actors.values()) if m.map is not None else ():
                if a is m or not getattr(a, "alive", False):
                    continue
                if not isinstance(a, (Monster, Player)):
                    continue    # NPC 不参与（原版 race<RC_MONSTER 不满足目标条件）
                if a.distance_to(m) > SUPER_GUARD_VIEW:
                    continue
                if isinstance(a, Player):
                    if a.pk_point >= RED_NAME_PK_POINT:
                        return a
                    continue
                if isinstance(a, Monster) and a.template is not None and a.race >= 80:
                    if t.race == 12 and a.master_id >= 0 and a.target_id != m.id:
                        continue
                    return a
            return None
        if t is not None and t.race in NEUTRAL_RACES:
            # 中立怪（鸡/鹿/羊/奥玛）在原版是 TMonster：Run 里没有 SearchTarget，
            # 只 Wondering 乱走，唯一的目标来源是被打时 TAnimalObject.Struck →
            # SetTargetCreat(hiter)。所以这里**不搜索**，只沿用已被打出仇恨的目标，
            # 目标死亡/隐身/跑出视野后自然放弃，回到闲逛。召唤物打它同样走
            # Struck（SetTargetCreat），所以目标可以是玩家也可以是有主的召唤物。
            cur = self.actor(m.target_id) if m.target_id >= 0 else None
            if (isinstance(cur, Player) and cur.alive and cur.hide_until <= now
                    and cur.map is m.map and cur.distance_to(m) <= AGGRO_RANGE):
                return cur
            if (isinstance(cur, Monster) and cur.master_id >= 0 and cur.alive
                    and cur.map is m.map and cur.distance_to(m) <= AGGRO_RANGE):
                return cur
            return None
        cur = self.actor(m.target_id) if m.target_id >= 0 else None
        if (isinstance(cur, Player) and cur.alive and cur.hide_until <= now
                and cur.map is m.map and cur.distance_to(m) <= AGGRO_RANGE
                and (not is_guard or self._guard_hostile(m, cur))):
            return cur
        if (isinstance(cur, Monster) and cur.master_id >= 0 and cur.alive
                and cur.map is m.map and cur.distance_to(m) <= AGGRO_RANGE
                and (not is_guard or self._guard_hostile_summon(m, cur))):
            # 召唤物也在仇恨名单里（原版 TAnimalObject.SearchTarget 的
            # IsProperTarget 含宠物/骷髅——道士宝宝顶怪时怪会转火宝宝）。
            # 弓箭守卫（GUARD_RACES 的 112/20 系）额外过敌我判定，对应原版
            # TArcherGuard.Run 每拍重扫时逐个 IsProperTarget（ObjMon2.pas:862-870）。
            return cur
        # 候选集 = 同图玩家 + 有主召唤物（+ 弓箭守卫的敌对野怪，见下方）。
        # 旧实现每扫描复制整图实体列表（800+ 项）再逐个 isinstance：剖析里
        # 6 万次调用复制了 5000 万项。现在常规候选走 GameMap.players/summons
        # 索引，恒为个位数；野怪只在守卫扫描时按距离过滤后遍历 actors。
        # 大刀守卫的「打怪」分支在函数开头 SUPER_GUARD_RACES 独立段，不走这里。
        best, best_d = None, 1 << 30
        gm = m.map
        if gm is None:
            return None
        aggro2 = AGGRO_RANGE * AGGRO_RANGE
        for a in gm.players.values():
            if a.hide_until > now or not a.alive:
                continue
            if is_guard and not self._guard_hostile(m, a):
                continue
            d = a.distance_to(m)
            if d <= AGGRO_RANGE and d < best_d:
                best, best_d = a, d
        for a in gm.summons.values():
            # 召唤物也在仇恨名单里（原版 SearchTarget 的 IsProperTarget
            # 含宠物/骷髅——道士宝宝顶怪时怪会转火宝宝）
            if not a.alive:
                continue
            if is_guard and not self._guard_hostile_summon(m, a):
                continue
            d = a.distance_to(m)
            if d <= AGGRO_RANGE and d < best_d:
                best, best_d = a, d
        if is_guard:
            # 弓箭守卫（race 20/112；大刀守卫已在函数开头独立返回）的候选
            # 还包括**无主野怪**：TArcherGuard.Run 扫的是全部 VisibleActors
            # （ObjMon2.pas:862-870），IsProperTarget 非城堡分支没有 m_Master
            # 排除项（:795-803），攻城怪（master_id=-1，mod 刷的野怪）打过
            # 守卫或锁定守卫后必须能被选中。
            # 2026-12-08 用户拍板（与原版不一致，见 HANDOFF-MODS.md）：
            # 守卫改为**主动攻击视野内有威胁的无主野怪**，不用等挨打/被锁定。
            # 原版三条件仍保留为 OR 分支（还击行为不退化），但静止的攻城怪
            # 也会被主动锁定。排除项：
            #   - 有主召唤物（gm.summons 分支，仍按原版三条件，避免城里的
            #     守卫主动打玩家宝宝）；
            #   - race<80 的非怪实体、GUARD_RACES（守卫同类 + race112 的
            #     栗子树摆设）、exp<=1 的摆设（练功师/沙巴克城门城墙）；
            #   - 潜地/石化目标。
            # 只走 _resolve_target 的 MON_SCAN_MS 节流路径，且先用距离过滤
            # 再判敌我；守卫数量少（比奇城几只），不在每 tick 的
            # _acquire_target 里全图扫。
            for a in gm.actors.values():
                if a is m or not isinstance(a, Monster) or not a.alive:
                    continue
                if a.master_id >= 0:
                    continue            # 有主召唤物已由 gm.summons 覆盖
                d = a.distance_to(m)
                if d > AGGRO_RANGE or d >= best_d:
                    continue
                if self._guard_hostile_summon(m, a):
                    best, best_d = a, d
                    continue
                at = a.template
                if (at is None or a.race < 80 or a.race in GUARD_RACES
                        or a.hidden or a.stone or at.hp <= 0 or at.exp <= 1):
                    continue
                best, best_d = a, d
        return best

    @staticmethod
    def _guard_hostile(m: Monster, p: Player) -> bool:
        # TGuardUnit.IsProperTarget（ObjMon2.pas:795-803）：①m_LastHiter=对象
        # ②其当前目标指向 112 守卫（简化为还击）③PKLevel>=2 —— PKLevel =
        # PkPoint div 100（ObjBase.pas:2236），>=2 即深红名 pk_point>=200。
        return p.id == m.last_hiter_id or p.pk_point >= RED_NAME_PK_POINT

    def _guard_hostile_summon(self, m: Monster, a: Monster) -> bool:
        """弓箭守卫对**有主召唤物 / 无主野怪**的敌我判定。

        原版 TArcherGuard.Run 扫全部 VisibleActors（ObjMon2.pas:862-870），
        对召唤怪和野怪同样走 TGuardUnit.IsProperTarget 非城堡分支
        （:795-803），没有 m_Master 排除项。逐条对照：
        ① :795 ``m_LastHiter = BaseObject`` → 对象打过守卫，守卫还击；
        ② :798-800 ``BaseObject.m_TargetCret.m_btRaceServer = 112`` →
           对象当前锁定弓箭守卫（RC_ARCHERGUARD=112，Common/Grobal2.pas:1106）；
        ③ :802 ``BaseObject.PKLevel >= 2`` → 对召唤物/野怪永不成立：原版杀人记
           PK 时把 m_LastHiter 改指向主人（ObjBase.pas:20894-20899），召唤物自身
           PkPoint 恒 0，本服 Monster 亦无 pk_point 字段；
        ④ :806 ``m_boStoneMode`` → 石化/潜地（hidden，如卡住地形的食人花
           潜地态）不是目标。
        结论：守卫**不会主动攻击静止的召唤物/野怪**（与原版一致，用户问题里的
        "当前不会"本身符合原版），但被打、或被锁定、或主动锁守卫的对象
        会被还击——此前本服扫描分支把召唤物和野怪整体排除（``not is_guard``
        / ``master_id<0``），攻城怪打掉守卫血也永远不还手。
        """
        if a.hidden or a.stone:
            return False
        if a.id == m.last_hiter_id:
            return True
        t = self.actor(a.target_id) if a.target_id >= 0 else None
        return isinstance(t, Monster) and t.race == 112

    def _ranged_damage(self, m: Monster, target) -> int:
        """怪物攻击的原始伤害（DC 掷点 − AC），可能 <= 0。

        原版 ``TBaseObject.AttackDir`` 的伤害结算在 ``nDamage <= 0`` 时直接 Exit
        （``ObjBase.pas:22470 StruckDamage``），``TSpitSpider.SpitAttack`` 也先
        ``if nDamage <= 0 then Exit`` 才发飞矢。旧实现套了 ``max(1, …)``，让
        DC=1 的鸡也能稳定打掉 1 点血，看起来就是「鸡会攻击人」。

        **唯一的例外**（mod 专用，非原版）：``m.siege_min_damage > 0`` 且目标是
        守卫型怪（``util.GUARD_RACES``）时保底 ``siege_min_damage``。原版弓箭
        护卫 race112 AC30、HP2000，而攻城怪 DC 上限 15~28，公式恒 ≤ 0 →
        攻城怪一只都打不动守卫。保底只对本服攻城活动刷出的怪生效（字段默认 0），
        野怪、召唤物、守卫打怪、玩家伤害公式全部不受影响。
        """
        if isinstance(target, Player):
            ac = target.combat.get("acMax", 0)
        else:
            ac = target.template.ac if target is not None and target.template else 0
        raw = m.roll_attack() - ac
        if (m.siege_min_damage > 0 and isinstance(target, Monster)
                and target.race in GUARD_RACES):
            return max(int(m.siege_min_damage), raw)
        return raw

    def _monster_lightning_attack(self, m: Monster, target: Actor,
                                  now: int) -> None:
        """电僵尸（race 94）专用：原版 ``TLightingZombi.LightingAttack``。

        ``ObjMon.pas:938-955``：发 ``RM_LIGHTING`` 闪电特效，然后沿朝向
        1..9 格调 ``MagPassThroughMagic(sx,sy,tx,ty,dir,pwr,TRUE)``：逐格
        ``GetMovingObject``、命中闸门 ``Random(10) >= m_nAntiMagic``、伤害
        走 ``GetMagStruckDamage``（只减 MAC 不除 1.2），undeadattack=TRUE
        让每个目标固定 ×1.5（不是累乘）。本服此前所有远程怪共用
        ``flyAxe`` 飞斧 + 单体延迟 DC−AC，特效与伤害模型都与原版不符。
        """
        d = direction_toward(m.x, m.y, target.x, target.y, m.dir)
        m.dir = d
        self.broadcast_around(
            m.map, {"type": "lightning", "attackerId": m.id,
                    "dir": d, "x": m.x, "y": m.y},
            m.x, m.y, SIGHT_RANGE)
        dx, dy = direction_delta(d)
        pwr = delphi_round(m.roll_attack() * 1.5)   # 每个目标同一 pwr，不累乘
        for step in range(1, 10):
            x, y = m.x + dx * step, m.y + dy * step
            if not (m.map.inside(x, y) and m.map.can_walk(x, y)):
                break
            a = None
            for cand in self.nearby(m.map, x, y, 0):
                if cand is m or not cand.alive or not isinstance(cand, (Monster, Player)):
                    continue
                # 与 _find_target_at 同口径：同格有怪优先怪，玩家兜底。
                # 否则同格玩家会挡住后面的怪，测试与实战都表现为「漏打」。
                if isinstance(cand, Monster):
                    a = cand
                    break
                if a is None:
                    a = cand
            if a is None:
                continue
            anti = int(a.combat.get("antiMagic", 1)) if isinstance(a, Player) else 1
            if random.randrange(10) < anti:
                continue
            dmg = mag_struck_damage(a, pwr)
            if dmg <= 0:
                continue
            a.hp = max(0, a.hp - dmg)
            self._send_hits(m, a, dmg)
            if isinstance(a, Monster) and a.race in GUARD_RACES:
                # 原版 Struck → SetTargetCreat，守卫挨打后还击
                a.last_hiter_id = m.id
                a.target_id = m.id
            if a.hp <= 0:
                if isinstance(a, Player):
                    self.kill_player(a, m)
                else:
                    self.kill_monster(a, now, None)

    def _ranged_attack(self, m: Monster, target: Actor, now: int) -> None:
        """广播飞矢，按距离延迟结算伤害（原版 SendDelayMsg）。"""
        dmg = self._ranged_damage(m, target)
        if dmg <= 0:
            return                      # 原版 SpitAttack：伤害不足不发飞矢
        self.broadcast_around(m.map, {"type": "flyAxe", "attackerId": m.id,
                                      "targetId": target.id, "dir": m.dir,
                                      "x": target.x, "y": target.y}, m.x, m.y)
        if not positive_hit(m, target):
            # 原版 SpitAttack / ArrowMonster（ObjMon.pas:699/829/890）：RM_HIT
            # 先发（箭矢照飞），命中判定不过就不 StruckDamage —— 落地无伤害。
            return
        delay = 600 + max(abs(m.x - target.x), abs(m.y - target.y)) * 50
        self.combat_state.setdefault("pending_ranged", []).append(
            {"at": now + delay, "monster": m.id, "target": target.id, "damage": dmg})

    def _apply_hit_to_player(self, m: Monster, target: Player, dmg: int) -> None:
        """魔法盾 / 绿毒 / 护身减伤后扣血，死亡走 ``killPlayer``。"""
        if not target.alive:
            return                      # 尸体不再挨打（原版 m_boDeath 目标清空）
        now = now_ms()
        # 魔法盾（STATE_BUBBLEDEFENCEUP）只折减**魔法**伤害（GetMagStruckDamage，
        # ObjBase.pas:22451）；物理伤害在 StruckDamage 里不过这条，以前在这
        # 里统一 ×0.7 是错的。
        if target.poison_armor_until > now:
            dmg = java_round(dmg * 1.2)
        if target.mana_to_health > 0 and target.mp > 0:
            mp_cost = min(target.mp, dmg)
            target.mp -= mp_cost
            dmg -= mp_cost
        target.hp = max(0, target.hp - max(0, dmg))
        self.wear_struck(target, dmg)   # 原版 StruckDamage（ObjBase.pas:22261）
        self._send_hits(m, target, dmg)
        # 原版 TSpitSpider.SpitAttack（ObjMon.pas:706-712）：m_boUsePoison 的
        # 吐毒蜘蛛命中后 Random(m_btAntiPoison + 20) = 0 即 POISON_DECHEALTH
        # 30 秒。构造里 m_boUsePoison := True 的：TSpitSpider（race 82 毒蜘蛛/
        # 剧毒蜘蛛/沙虫等）与 TBigPoisionSpider（race 119 花吻蜘蛛）；
        # THighRiskSpider（118 天狼蜘蛛）显式 := False，不毒。
        t = m.template
        if t is not None and t.race in (82, 119) and target.alive:
            anti = int(target.combat.get("antiPoison", 0))
            if random.randint(0, anti + 19) == 0:
                sec = 30
                target.poison_ticks = max(
                    target.poison_ticks,
                    max(1, java_round(sec * 1000 / POISON_INTERVAL_MS)))
                target.poison_damage = 1
                target.last_poison_at = now_ms()
                self.send_stats(target)
        if target.hp <= 0:
            self.kill_player(target, m)

    def _send_hits(self, attacker: Actor, target: Actor, damage: int) -> None:
        # dir 对齐原版 SM_HIT 的 wParam = m_btDirection（ObjBase.pas:5322-5327）：
        # 客户端播放挥击动作时按该朝向选帧——玩家轻微位移后怪物的下一次
        # 挥击必须转向玩家（原版 Attack(m_TargetCret, btDir) 每刀都带新朝向）。
        self.broadcast_around(target.map, {"type": "attack", "attackerId": attacker.id,
                                           "targetId": target.id, "damage": damage,
                                           "dir": attacker.dir,
                                           "x": target.x, "y": target.y},
                              target.x, target.y)
        self.send_stats(target)
