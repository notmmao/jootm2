"""离线修炼（Offline AFK）代理：docs/OFFLINE-AFK-PLAN.md 的阶段 0+1 实现。

架构要点：

* **复用在线托管内核**：决策循环直接继承 ``AutoPilot``（决策层与 session 无关，
  所有动作经 ``srv._xxx(p.session, ...)`` 调用）。离线代理把 ``p.session`` 换成
  ``NullSession``（send_* 全部吞掉），整条 handler 链路原样可用——广播照常发给
  其他在线玩家，只是没人收。
* **生命周期**：在线配置 → 下线瞬间 ``promote()`` 接管（角色留在世界继续打怪）→
  登录 ``takeover()`` 结算交还 → ``tick()`` 按分钟记账、时长耗尽/连死熔断停机结算。
* **落库**（不碰 Java 共用的 characters 表结构）：
  - ``character_afk``：时长余额 + 每日限领记账（玛法领路人令牌）；
  - ``afk_sessions``：运行中会话，每 60s 刷新 remaining_minutes，
    服务端重启按它**自动续挂**并补偿 ``afk.restartBonusMinutes``；
  - ``afk_reports``：结算报告，玩家下次登录下发。
* **资源保护**（§3.3 全部走 server.properties）：等级门槛 / 地图黑名单 /
  每图并发 / 全服上限 / 每日时长 / 经验系数（world_extra.add_exp 认
  ``afk_offline`` 旗标）/ 拾取视野减半（OfflinePilot.adjust_cfg）。
"""
from __future__ import annotations

import math
import random
import time
from collections import deque
from pathlib import Path
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from .afk_log import AfkSessionLog
from .autopilot import (CLEAN_INTERVAL_MS, DEFAULT_PRESET, PRESETS, STUCK_MS,
                        AutoPilot, _find_town_scroll, _template,
                        npc_really_repairs, attack_interval_ms, normalize_preset,
                        route_for)
from .util import (RED_NAME_PK_POINT, SLOT_NAMES, U_ARMRINGL, U_ARMRINGR,
                   U_BUJUK, U_DRESS, U_HELMET, U_NECKLACE, U_RINGL, U_RINGR,
                   U_WEAPON, direction_delta)
from .world import BAG_SIZE, Monster, Player, now_ms


def sample_equip_dura(w, p) -> dict:
    """采样事件的主力槽耐久字段（用户 2026-11-30：破魂磨到爆掉，日志里却
    还原不出磨损曲线——有这两列才能事后回答「何时跌破 25% 进城线、中间
    修过没有」）。武器/衣服各三列，未穿戴时名字空串、耐久 0。"""
    out: dict[str, Any] = {}
    eq = getattr(p, "equipment", None) or ()
    for key, slot in (("weapon", U_WEAPON), ("dress", U_DRESS)):
        it = eq[slot] if slot < len(eq) else None
        t = (w.item_templates.get(int(it.get("index", 0) or 0))
             if it is not None else None)
        out[key + "Name"] = ((t.name if t is not None
                              else str(it.get("name", "?")))
                             if it is not None else "")
        out[key + "Dura"] = int(it.get("durability", 0) or 0) if it is not None else 0
        out[key + "DuraMax"] = int(it.get("durabilityMax", 0) or 0) if it is not None else 0
    return out


# 每日额度/领取的「换日」时刻 = 早上 8 点（用户 2026-12-09：玛法领路人
# 领取事件与挂机每日额度统一 08:00 重置，不再按午夜 0 点）。凌晨仍算前一天，
# 熬夜挂机的角色不用等零点、也不会 7 点就被重置。时区跟容器走（线上
# compose 已设 TZ=Asia/Shanghai，§264；§123 记录过 UTC 误判教训）。
# 只影响记账日期键（claim_date / used_date / gold_claim_date 与 checkafk
# 脚本条件）；afk_log 的日志文件名仍按自然日，两者语义不同勿混用。
DAILY_RESET_HOUR = 8


def today() -> str:
    """额度/领取记账用的「业务日」：早 8 点前归前一天。"""
    ts = time.time()
    if time.localtime(ts).tm_hour < DAILY_RESET_HOUR:
        ts -= 86400
    return time.strftime("%Y-%m-%d", time.localtime(ts))


# ---- 补给闭环（docs/OFFLINE-AFK-PLAN.md §3.4 v2）------------------------
# 状态机：IDLE（空串）→ GOTO_TOWN → SELL → BUY → GOTO_ANCHOR → IDLE。
# 全程走既有 handler 与走/跑节拍（540/360ms），不加速不绕校验。
SUPPLY_GOTO_TOWN = "goto_town"
SUPPLY_SELL = "sell"
SUPPLY_STORE = "store"       # §296 稀有货存仓库（专程进城轮，卖/买之间执行）
SUPPLY_BUY = "buy"
SUPPLY_GOTO_ANCHOR = "goto_anchor"
# §296 P2-7 跨门修理（用户 2026-12-10：盟重/比奇的修理商人在子图里，要进门）
SUPPLY_MAINT_TRAVEL = "maint_travel"   # 补给城 → 能修这件的子图
SUPPLY_MAINT_RETURN = "maint_return"   # 子图 → 补给城（修完必须回城再买药）
SUPPLY_CHECK_MS = 10_000        # 触发判定节流（不每 tick 重算）
SUPPLY_ACT_MS = 600             # 卖/买动作节奏（对齐客户端操作间隔）
SUPPLY_LEG_RETRY = 4            # 同一段门连续寻路受阻次数上限
# §296 P1-5（用户 2026-12-10「进门就要立刻开打」）：赶路途中被怪盯上就还手，
# 但必须有上界——否则遇到打不死的怪会把补给拖成清怪专场（历史坑：20 分钟卡死）。
SUPPLY_DEFEND_WINDOW_MS = 15_000    # 单次还手窗口
SUPPLY_DEFEND_COOLDOWN_MS = 5_000   # 窗口之间的赶路冷却
SUPPLY_DEFEND_MAX_WINDOWS = 3       # 每轮补给最多开几个还手窗口
SUPPLY_RETRY_MS = 60_000        # 一次补给失败后的重试冷却（按失败次数翻倍）
SUPPLY_LONG_RETRY_MS = 30 * 60_000  # 连续失败达上限后的长冷却（不直接停挂）
SUPPLY_FAIL_RESET_MS = 15 * 60_000  # 稳定升级一段时间后清零失败计数
# 补给完成后的冷却：本地商人在3格内时，卖完买完回头1格就到锚点，
# 若背包仍 ≥触发线会每 10 秒重新补给一次，实测 20 分钟内 BEGIN/FINISH
# 循环上百次、补给占时 90%。冷却期照常打怪（满包靠 bagFullStop=0 继续
# 打怪不拾取），给背包消耗（喝药）留出时间；濒死紧急补给走 _supply_begin
# 直连，不受此冷却影响。
SUPPLY_FINISH_COOLDOWN_MS = 3 * 60_000
SUPPLY_STATE_TIMEOUT_MS = 15 * 60_000  # 单状态超时：1000×800 大图一路跑到门点
                                       # 就要 4~6 分钟，8 分钟会把「赶路中」误判成超时
SUPPLY_SELL_MAX_PRICE = 100     # 「杂物」卖价阈值：低于它的装备顺手清掉
# 挖怪产物（StdMode 42：食人树叶/食人树果实/毒蜘蛛牙齿/蝎子尾巴/蛆卵…）
# = 可卖垃圾，与肉同档处理（用户 2026-11-29：药店脚本头都列了 +42，本来就
# 收；此前只认肉 40，果实300/蛆卵500 超过就地卖阈值 price≤100 就一直占格）。
# 例外：栗子1~8 是月崕岛收集任务品（6Ywh/9Yo 按套换土产），绝不自动卖。
DIG_JUNK_QUEST_PREFIXES = ("栗子",)


def is_dig_junk(t) -> bool:
    """该模板是否「挖出来就能卖的垃圾」（StdMode 42 且非任务收集品）。"""
    return t.stdMode == 42 and not str(t.name or "").startswith(
        DIG_JUNK_QUEST_PREFIXES)


# ---- 离线挖矿模式（docs/AFK-MINING-PLAN-20261212.md，本服定制）------------
AFK_MODE_HUNT = "hunt"
AFK_MODE_MINE = "mine"
BIQI_MINE_MAPS = frozenset({
    "D401", "D402", "D403", "D404", "D405", "D406",
    "D411", "D412", "D413", "D414", "D415", "D416",
})
MINE_DIG_INTERVAL_MS = 600       # 与补给买卖动作节拍同量级，避免刷屏广播
MINE_DEFEND_WINDOW_MS = 8_000    # 单次贴身清怪窗口；到点立刻回挖矿
MINE_DEFEND_MAX = 3              # 连续被围时最多清三只，防退化成打怪
MINE_ORE_TRIGGER = 8             # 背包里矿净重达到 8 件触发变现/存仓
MINE_BLACK_IRON_TRIGGER = 3      # 黑铁矿攒 3 件就单独跑一趟仓库


def is_mine_ore(t) -> bool:
    """原版矿石统一 StdMode 43（金/银/铜/铁/黑铁）。"""
    return t is not None and int(getattr(t, "stdMode", 0) or 0) == 43


def is_black_iron(t) -> bool:
    return t is not None and str(getattr(t, "name", "") or "") == "黑铁矿石"


def parse_afk_preset(value: Any) -> tuple[str, str]:
    """把 WS/会话表里的 preset 拆成 (模式, 档位)。

    ``mine`` / ``mine:<档位>`` 是本服定制的挖矿模式编码；旧数据没有前缀，
    一律维持打怪模式，保证存量会话/前端不受影响。
    """
    raw = str(value or "").strip()
    if raw == AFK_MODE_MINE:
        return AFK_MODE_MINE, DEFAULT_PRESET
    if raw.startswith(AFK_MODE_MINE + ":"):
        return AFK_MODE_MINE, normalize_preset(raw.split(":", 1)[1])
    return AFK_MODE_HUNT, normalize_preset(raw)


def encode_afk_preset(mode: str, preset: str) -> str:
    return f"{AFK_MODE_MINE}:{preset}" if mode == AFK_MODE_MINE else preset


# ---- 技能书清包（用户 2026-12-09 拍板三档，docs/BAG-CLEAN-BOOK-PLAN.md）---
# 一档=陈家铺子老板（5Bbo，地图 0104）货架上的 7 本基础书：全清，连最后
# 一本都卖（用户 2026-12-13 缺陷 #11：旧口径「留 1 本」没落地新规则）。
# 二档=流浪学者（5Ybo）货架独有书（减去陈家铺子货架）：背包留 1 本，多余
# 清理；仓库已有同名书则背包全清。三档=不在任一货架：全留（含 StdMode 41
# 命运之书/血剑碎块）。判据始终用货架 goods 的 index，不用 _sell_price>0
# ——书店按 +4 收购一切书，稀有书会被半价误收。
BOOK_STORE_SCRIPT = "5Bbo-陈家铺子老板"
SCHOLAR_BOOK_SCRIPT = "5Ybo-流浪学者"
BOOK_KEEP_PER_NAME = 1          # 只用于二档；一档全清、三档全留
# config/content_policy.json 的 "*战甲*" 会把 StdItems.csv:95 神圣战甲术
# 从运行时模板里剥离，5Ybo 货架该行经 world.goods() 解析时会静默丢失。
# 拍板分档明确它属二档，这里按 CSV 的 index 补回（旧存档若还有这本书也能
# 按规则处理）；内容策略放开后 goods() 自己会给出同一 index，重复无副作用。
SCHOLAR_BOOK_POLICY_FILTERED_IDX = frozenset({95})


def _shelf_idx_by_script(w, script_name: str) -> set:
    """指定脚本名的 NPC 货架 goods index 集合（只走 goods，不看收购价）。"""
    idx: set = set()
    for npc in getattr(w, "npcs", {}).values():
        if str(getattr(npc, "script_name", "")) == script_name:
            try:
                for row in w.goods(npc):
                    idx.add(int(row.get("index", 0)))
            except Exception:
                continue
    return idx


def book_store_idx(w) -> set:
    """陈家铺子老板货架的物品 index 集合（按 world 实例缓存）。"""
    idx = getattr(w, "_book_store_idx", None)
    if idx is None:
        idx = _shelf_idx_by_script(w, BOOK_STORE_SCRIPT)
        w._book_store_idx = idx
    return idx


def book_scholar_idx(w) -> set:
    """流浪学者货架的物品 index 集合（按 world 实例缓存）。

    ``5Ybo-流浪学者`` 登记在 ``gamedata/Mir200/EnvirExcluded``（月崕岛，用户
    明确角色去不了），所以在线 ``w.npcs`` 里没有它——直接从同一份被排除的
    Market_Def 脚本读 [goods]，仍走 ``world.goods()`` 解析出 index，判据
    维度不变。宁可留空也不能用「_sell_price>0」兜底。
    """
    idx = getattr(w, "_book_scholar_idx", None)
    if idx is None:
        idx = _shelf_idx_by_script(w, SCHOLAR_BOOK_SCRIPT)
        if not idx:
            envir = getattr(getattr(w, "config", None), "envir_dir", None)
            if envir is not None:
                try:
                    from .npc_script import load_script
                    d = Path(envir).parent / "EnvirExcluded" / "Market_Def"
                    script = load_script(d, SCHOLAR_BOOK_SCRIPT, "5")
                    if script is not None:
                        for row in w.goods(SimpleNamespace(script=script)):
                            idx.add(int(row.get("index", 0)))
                except Exception:
                    pass          # 取不到货架就当没有二档：宁可不卖也不误卖
            idx.update(SCHOLAR_BOOK_POLICY_FILTERED_IDX)
        w._book_scholar_idx = idx
    return idx


def book_scholar_only_idx(w) -> set:
    """流浪学者货架独有书 index（流浪学者 − 陈家铺子）。"""
    return book_scholar_idx(w) - book_store_idx(w)


def book_tier(w, t) -> int:
    """技能书分档：1=陈家铺子货架全清，2=流浪学者独有留一，3=其余全留。"""
    if int(getattr(t, "stdMode", 4) or 0) == 41:
        return 3                  # 命运之书/血剑碎块永不卖、永不丢
    idx = int(getattr(t, "index", 0) or 0)
    if idx in book_store_idx(w):
        return 1
    if idx in book_scholar_only_idx(w):
        return 2
    return 3


def book_in_storage(w, p, t) -> bool:
    """仓库是否已有与 ``t`` 同名的书（二档「仓库有则背包全清」的判据）。

    接口来源：``Player.storage``（pyserver/world.py:540，人物行 storage JSON，
    db.py:452/468 落库；离线代理 promote 时同样从该字段加载）。条目和背包
    一样是 ``{"index": int, ...}``，名字统一按 ``w.item_templates`` 解析，
    兼容测试桩里直接写 name 的条目。
    """
    name = str(getattr(t, "name", "") or "")
    if not name:
        return False
    for it in getattr(p, "storage", ()) or ():
        idx = int(it.get("index", 0) if isinstance(it, dict)
                  else getattr(it, "index", 0) or 0)
        tpl = w.item_templates.get(idx)
        if tpl is not None and str(getattr(tpl, "name", "") or "") == name:
            return True
        if isinstance(it, dict) and str(it.get("name", "") or "") == name:
            return True
    return False


def may_sell_book(w, p, t) -> bool:
    """该技能书本件能否自动出售（一档全清 / 二档留一 / 三档全留）。

    判据必须用货架 goods 的 index，不能用 ``_sell_price>0``——书店脚本按 +4
    分类**收购**一切技能书（原版 GetItemPrice 第二层，探针实测），爆出的
    稀有书会被半价收走，超出授权范围。
    """
    tier = book_tier(w, t)
    if tier == 1:
        return True
    if tier == 2:
        if book_in_storage(w, p, t):
            return True
        have = sum(1 for x in p.bag if int(x.get("index", 0)) == int(t.index))
        return have > BOOK_KEEP_PER_NAME
    return False


# ---- 高价值装备保货（§296 用户 2026-12-10：测试1「重盔甲+4475 吓人」）----
# 口径：商店货架上**有售**的模板（爆件只是复制品，折金不心疼）→ 照卖；
# 货架**没有**的（稀有掉落，全服买不到）→ 优先存仓库；仓库满 → 保留不卖
# 不丢。旧口径「专程进城非物资全卖」把祖玛武器级掉落也折成了金，用户
# 拍板改成保货。判定用「全服任一商人 goods 出现过该 index」，进程内缓存。

def goods_shelf_idx(w) -> set:
    """全服所有商人货架上出现过的物品 index 集合（按 world 实例缓存）。"""
    idx = getattr(w, "_goods_shelf_idx", None)
    if idx is None:
        idx = set()
        for npcs in getattr(w, "npcs_by_map", {}).values():
            for npc in npcs:
                if not getattr(npc, "merchant", False):
                    continue
                try:
                    for row in w.goods(npc):
                        idx.add(int(row.get("index", 0)))
                except Exception:
                    continue
        w._goods_shelf_idx = idx
    return idx


def npc_can_store(npc) -> bool:
    """该 NPC 脚本是否真有仓库投放段（@storage）。``_npc_select`` 正是按这个
    段置 storage_mode，口径一致。

    注意口径比「仓库保管员」宽：2026-12-11 探针实测全服 14 个带 @storage 的
    商人里包含麦家铺子/廖家店老板/悦来客栈老板这类普通店铺（它们的脚本也
    写了 ``[@storage]``）。对离线代理无害——服务端 ``_storage_store``
    （handlers_social.py:292-312）只校验同图 + 距离 <15，**不校验** NPC 是否
    有该段，所以能存就是能存。
    """
    script = getattr(npc, "script", None)
    if script is None:
        return False
    try:
        return script.section("storage") is not None
    except Exception:
        return False


def warehouse_npc_on_map(w, map_name: str, px: int | None = None,
                         py: int | None = None):
    """该图上带 @storage 段的商人；给了坐标就取**最近**的，没有返回 None。

    探针 2026-12-11：比奇 0 有仓库保管员 (301,257) 和廖家店老板 (621,642)
    两个，0125 只有麦家铺子——「取列表第一个」会为了存货横穿半张图。
    """
    best, best_d = None, 1 << 30
    for npc in w.npcs_by_map.get(map_name, ()):
        if not getattr(npc, "merchant", False) or not npc_can_store(npc):
            continue
        if px is None or py is None:
            return npc
        d = max(abs(px - npc.x), abs(py - npc.y))
        if d < best_d:
            best, best_d = npc, d
    return best


EQUIP_STD_MODES = frozenset({5, 6, 10, 11, 15, 19, 20, 21, 22, 23, 24, 26})
# 5/6=武器 10/11/15=防具(衣/盔) 19~24/26=首饰(戒指/项链/手镯/手套)。
# 保货只针对「装备」：肉(40)/挖矿产物(42)/矿石(43)/药(0/31)/书(4)/卷(3/25)
# 都是可卖杂物或补给物资，走各自的卖货链路，不进稀有存仓库判定。


def is_equip_tpl(t) -> bool:
    return t is not None and t.stdMode in EQUIP_STD_MODES


def is_rare_equip(w, t) -> bool:
    """稀有装备 = 是装备、且全服任一商店货架都不卖它（爆出的买不到的货）。
    这类不折金卖，优先存仓库（用户 2026-12-10 测试1「重盔甲吓人」拍板）。
    蝎子尾巴等 stdMode 42 不是装备，恒返回 False（照卖）。"""
    return is_equip_tpl(t) and int(t.index) not in goods_shelf_idx(w)


def hunting_landing(w, gm) -> tuple[int, int]:
    """猎场落点：怪堆中心 + 避开门格邻域（复用 _safe_anchor 的判据：贴门
    会被 A* 穿门弹图，实测图3↔0155 双向门 90% 时间在横跳）。"""
    x, y = w.monster_dense_pos(gm)
    gates = getattr(w, "gates_by_src", {}).get(gm.name, ())
    if not gates:
        return x, y
    cells = [(g.src_x, g.src_y) for g in gates]

    def gate_dist(ax, ay):
        return min(max(abs(ax - gx), abs(ay - gy)) for gx, gy in cells)

    if gate_dist(x, y) >= 3:
        return x, y
    for ring in range(2, 8):
        for dy in range(-ring, ring + 1):
            for dx in range(-ring, ring + 1):
                if max(abs(dx), abs(dy)) != ring:
                    continue
                nx, ny = x + dx, y + dy
                if (0 <= nx < gm.width and 0 <= ny < gm.height
                        and gm.can_walk(nx, ny) and gate_dist(nx, ny) >= 3):
                    return nx, ny
    return x, y


# 卖货时只找这么近的商人：1000×800 大图上某些杂物只有几十格外的 NPC 收，
# 为几十金币跑 200 格纯属浪费挂机时间（实测补给占时 74%）。太远就不卖，
# 满包靠 bagFullStop=0 继续打怪不拾取，经验照赚。
SUPPLY_SELL_MAX_DIST = 40
# 「专门进城补给」时的距离预算：整图级。
# 与上面那 40 格语义完全不同——40 格是「就地随手卖，别为小钱绕远」；
# 而我们是**专程**从挂机图跨图跑到补给城的，比奇省落点 (42,109) 到最近的
# 商人聚落 (300,250) 就有 260 格。若这里还按 40 格判「没人收」，后果是
# 全背包物品一次性进 unsellable 黑名单 + `_supply_repair_npc` 返回 None，
# 于是背包永远 46/46 满、身上装备永远脱不下来、武器一路磨到 0 也不修
# （2026-11-24 实测：40 分钟挂机 0 次修理，武器 2200→1169）。
# 进城后走几百格是必须付的成本，不是浪费。
SUPPLY_TOWN_MAX_DIST = 1200
# 跨图补给的门段数上限。超过就不专程去补给了（继续打怪等背包满/药尽）：
# 祖玛系列（D505/D5063）到比奇省要跨 11 段门，单程 10+ 分钟，往返把整段
# 挂机时间吃光——实测 D505 补给占时 91%、每杀净亏 95 金币（2026-11-24）。
SUPPLY_MAX_ROUTE_LEGS = 6
# ---- 追击震荡治理（§296 叶奈法 D011 stall_grace 复盘）----
# 症状：3 分钟零进展触发熔断，但采样显示人在 15 格范围内来回震荡，远追
# 目标在骷髅/蝙蝠/蝎子间来回切换，距离 37~46 永远缩不到视野内——旧实现
# 每拍都取「最近远怪」，怪一晃动就换人拔河，永远走不到。
CHASE_STALL_MS = 120_000        # 粘追目标 2 分钟没实质逼近 → 判无望
# §298 P1：6~8 分钟 ZenTime 的怪死后不再重生，空图里几十~上百格外的「最近
# 怪」根本追不到（chase_ban dist=151 实测）。超过这个格距直接换区，别在
# 门口到荒区的长路上把整个修炼窗口耗光。
CHASE_MAX_CELLS = 30            # 远追上界（切比雪夫格距），超了就换区
CHASE_PROGRESS_CELLS = 10       # 「实质逼近」线：2 分钟至少要拉近 10 格
CHASE_BAN_MS = 10 * 60_000      # 无望目标拉黑时长（比寻路失败拉黑狠）
CHASE_FAIL_ROAM = 3             # 连续 3 次无望 → 换区漫游（别留在原地拔河）
CHASE_FAIL_WINDOW_MS = 10 * 60_000  # 失败计数的滚动窗口
CHASE_GAP_MS = 5_000            # 远追中断超过这么久 → 旧观察窗作废重选
ROAM_MS = 150_000               # 漫游单程时长（到点/到达即结束）
ROAM_DIST_MIN, ROAM_DIST_MAX = 45, 70  # 漫游距离（跳出震荡圈又不至于换图）
ROAM_END_DIST = 6               # 距漫游点 ≤6 格即算换区完成（不必踩点）
# 仓库容量（与 handlers_social._storage_store 的原版上限一致，:24720）
STORAGE_CAP = 39
# 跨门修理预算（§296 P2-7 用户 2026-12-10：盟重省修理商人在子图，要进门）：
# 从补给城出发最多走这么多个门段去找「能修这件」的商人（盟重3→0151铁匠
# 铺/0154首饰店都只有 1 段门）。再远就当「本图没有」跳过，别把修理变成远征。
SUPPLY_MAINT_MAX_LEGS = 2
# 稀有货存仓库后背包仍然紧张时的补给冷却（防「背包将满→进城→存不下→
# 回来→又满」每 10s 一轮的死循环）
SUPPLY_STORE_RETRY_MS = 10 * 60_000
SUPPLY_BAG_TRIGGER = 4          # 背包剩余空位 ≤4 触发补给
SUPPLY_POTION_MIN_LEVEL = 10    # 药尽触发门槛
SUPPLY_POTIONS_PER_30MIN = 6    # 按剩余修炼时长粗估的买药量（每 30 分钟）
# 装备维护（用户 2026-11-23）：补给进城时顺手修背包里低持久装备 + 拆药水捆。
SUPPLY_REPAIR_DURA_PCT = 50     # 耐久低于上限 50% 才修（省金币）
SUPPLY_UNBIND_WHEN_LOW = True   # 药水（StdMode 0）少于目标量时拆捆补货
# 身上装备维护（用户 2026-11-24）：原版 ClientRepairItem 只认背包物品
# （ObjBase.pas:24653，身上不在 m_ItemList），所以必须先脱下再修、修完穿回。
# 只在补给城内做，且同一时刻只处理一个槽（避免半途换槽把装备丢在背包里）。
SUPPLY_EQUIP_SLOTS = (U_WEAPON, U_DRESS)   # 只维护主力消耗品：武器 + 衣服
# 需求 #17（用户 2026-12-13 实测「离线挂机在盟重省项链/手镯无法修理」）：
# 上面那对槽位同时被三处判据复用——「进城后修什么」和「值不值得为修理专程
# 进城 / 跨门远征」是**两个口径**，旧实现只有一个常量，于是修首饰要么一起
# 没修（本 bug），要么让耐久耗得慢的首饰也去触发远征（补给占时暴涨）。
# 现在拆开：
#   SUPPLY_EQUIP_SLOTS        = 触发口径（武器+衣服，25% 进城线、gear
#                               长冷却、_equipment_needs_repair 腾格子判定
#                               继续用它，行为一字不改）；
#   SUPPLY_MAINT_EQUIP_SLOTS  = 执行口径（进城顺路修哪些身上槽位），与在线
#                               一键维护 autopilot.MAINT_EQUIP_SLOTS 六个
#                               部位同序同集合：武器、衣服、头盔、项链、
#                               戒指左右、手镯左右。修理阈值仍是 50%
#                               （SUPPLY_REPAIR_DURA_PCT），只是候选面变宽。
# 跨门远征（_try_cross_repair）额外只对武器/衣服开放（见该函数），首饰只在
# 本图商人（盟重 3 悦来客栈老板 item_types 为空 → 宽松回退什么都能修）修，
# 不为一条项链进门打 0154。
SUPPLY_MAINT_EQUIP_SLOTS = (U_WEAPON, U_DRESS, U_HELMET, U_NECKLACE,
                            U_RINGL, U_RINGR, U_ARMRINGL, U_ARMRINGR)
# 找**修理商**的距离下限预算（需求 #17 的第二个缺口，2026-12-13 探针）：
# 就地补给（锚点图==当前图）时 `_supply_npc_max_dist` 只有 40 格，而盟重省
# (map 3) 唯一能修首饰的悦来客栈老板在 (305,373) —— 从盟重猎场聚落
# （屠夫 355,329 / 药店 361,335）过去是 52 格，被判「太远」→ 首饰永远修不上
# （即使候选槽已纳入首饰也无济于事，`_supply_repair_npc` 直接返回 None，
# 记一条「本图无商人能修这件」）。卖货/买药维持 40 格旧口径（不为小钱绕远），
# 但修理是一件补给周期只做几次的动作，走 100 格换回一条项链/手镯的耐久是
# 划算的；上限取 120 与在线一键维护 `autopilot.MAINT_NPC_MAX_DIST` 对齐，
# 专程进城轮仍是全图预算（1200）。
SUPPLY_REPAIR_NPC_MAX_DIST = 120
# 「装备耐久过低」单独触发补给的门槛（比修理阈值 50% 更低）。
# 修理阈值决定「进城后修不修」，这里决定「值不值得为一趟修理专门进城」：
# 只有磨到 25% 才值得跑一趟，否则等背包满/药尽顺路修，避免补给占时上升。
SUPPLY_EQUIP_TRIGGER_PCT = 25
# 为「腾 1 格修身上装备」而卖高价杂物的兜底通道（用户 2026-11-24）。
# 背景：``takeOffItem`` 满包时拒绝卸下（handlers_items「背包已满，无法卸下」），
# 而身上装备必须先脱下来才能修（原版 ClientRepairItem 只认背包物品）。只要背包
# 常年 46/46，武器就永远修不上——实测 3 小时挂机磨到 44 点也一次没修。
# 这里允许「满包 + 身上确有该修装备」时，卖掉**最便宜的那件非药品**换 1 格；
# 只卖一件、只卖最便宜的，避免为修一把武器把整包战利品清空。
SUPPLY_SELL_FOR_ROOM = True
# 专程进城补给时的卖货口径（用户 2026-11-27「自动清背包」）：整包杂物全清。
# 旧口径只卖 price≤100 的低价货，实测布衣(400) 13 件全程躺在背包占格子、
# 满包后拾取停摆。专程进城一趟几百格都走了，多卖几件不亏——金币是保值的，
# 卖掉只是换了个口袋。就地顺手卖（锚点图）仍保持 ≤100 旧口径，不为高价货绕远。
# 药(0)/卷轴(3)/符(25) 永远不卖（补给物资）；肉(40) 不受此口径影响（本来就是必卖）。
# 实现上复用 _supply_npc_max_dist 的「是否专程进城」判据（p.map != anchor_map）。
# 满包压力下丢弃 unsellable 垃圾的口径：只丢 ≤ 该阈值的低价垃圾。
# 高价但无商人收的（罕见：任务物品/特殊杂物）不丢——留着进城卖或玩家自己处理。
# 肉(StdMode 40) 不在此列（交给 _clean_meat 的 MEAT_KEEP 逻辑）。
SUPPLY_JUNK_MAX_PRICE = 100
# 三职业药水保留线上限（用户 2026-11-27 错药清理 → 2026-11-29 扩到三职业
# 全类「药水太满也要清，不然捡不了装备」）：各类药超出保留线即视为过剩，
# 卖货/丢弃两条链路都清到 keep 线；买药封顶也是 keep 线（见 _supply_buy），
# 同趟进城不会先卖后买亏差价。
# 旧口径只清「战士蓝药 / 法道 4 瓶以上红药」，战士整包红药、法师整包蓝药
# 永远不清——满包时宁可停拾取也不动药，装备掉在地上捡不了。现在各类药
# 超出保留线就清（弱药先出手），卖不掉（商人拒收/无商人）则满包时丢弃。
#   战士：红=主消耗品留 36（2026-12-11 测试1 复盘：20 瓶≈4~5 分钟一趟城，
#         36 瓶=6 个大包占 6 格，续航约翻倍）；蓝=半月/烈火挥刀耗蓝留 12。
#   法师：蓝=输出命脉留 36（2026-12-10 叶奈法复盘：18 瓶≈12~20 分钟一趟城，
#         单趟含走路 4~7 分钟，补给占时过高；36 瓶=6 个大包只占 6 格，
#         续航翻倍）；红=保命底牌 6（多一个都占格）。
#   道士：灵魂火符持续耗蓝，蓝 10→36（2026-12-11 燕赤霞复盘：10 瓶只撑
#         2~3 分钟，补给后 3 分钟就因「药水不足」再回城）；红=治愈术省红，
#         10→12（2 包）留小幅安全垫。
# 三职业续航同档（2026-12-11 用户拍板「战士道士也要提高续航」）：
# 买药一律优先药包（1 格=6 瓶），36 瓶=6 格，背包 46 格预算充足。
POTION_KEEP = {0: (36, 12), 1: (6, 36), 2: (12, 36)}   # job → (红, 蓝)
# §298 P3 药费止血（线上对账：药费 421~561/分 vs 拾取+卖货 162~252/分）：
# 单次采购预算 ≤ 持有金币 30%，且买后至少留 GOLD_FLOOR；金币低于补给线
# 时不再买强效/药包（降一档、包价买不起就回退散药），避免「买不起→回城
# →再触发」把金币继续往负数推。
GOLD_FLOOR = 5_000
LOW_GOLD_LINE = 8_000
POTION_GOLD_FRACTION = 0.30
# 战士会半月(25)/烈火(26) 后挥刀/蓄力耗蓝（每刀 3 蓝 = Magic.csv defSpell=3，
# 客户端预检 MP≥3 与之一致），蓝药不再全清、保留 6 瓶（用户 2026-12-08）。
WARRIOR_MP_SKILL_KEEP = 6


def potion_keep(job: int) -> tuple[int, int]:
    """该职业的红/蓝药保留线上限（超出即为可清的过剩药）。"""
    return POTION_KEEP.get(job, POTION_KEEP[0])


def player_potion_keep(p) -> tuple[int, int]:
    """按玩家技能修正的保留线：战士会半月/烈火 → 蓝药保留线提到 6。

    清包（excess_potion_cands）、补给触发（_supply_check_trigger）、
    补给买药（_supply_buy）三条链路统一走这里，口径一致——不会出现
    「一边按 6 保留、一边按 0 清光」的分裂。其余职业与基准表相同。
    """
    hp_keep, mp_keep = potion_keep(p.job)
    if p.job == 0 and (25 in p.skills or 26 in p.skills):
        mp_keep = max(mp_keep, WARRIOR_MP_SKILL_KEEP)
    return hp_keep, mp_keep


def is_dual_potion(t) -> bool:
    """双回药（StdMode 0 且 AC/MAC 均 >0：太阳水/强效太阳水/万年雪霜/雪莲）。

    一瓶同时补红补蓝、价格高，是应急压箱底物资（在线喝药也特意排最后，
    见 autopilot._find_potion/_find_mana_potion）。清包永不选中它；但
    ``count_potions`` 仍把它同时计入红/蓝保留线——身上有太阳水就不该被
    判定「缺红缺蓝」而反复进城买药。
    """
    return bool(t is not None and t.stdMode == 0
                and t.acMin > 0 and t.macMin > 0)


def _pick_potion_grade(offers, max_stat: int):
    """按 max_stat 的 40% 目标恢复量选药档（用户 2026-12-03）。

    offers 为 [(npc, goods行, 模板)]（已按红/蓝分类），返回目标档的
    goods index；调用方把货源过滤到该档后再走 ``_supply_pick_offer``，
    价格/距离/锁定商人都只在同档货源内生效，不会串档。双回药不参与
    档位选择（应急物资，清包规则管）。规则：
      * 目标恢复量 = max_stat × 0.40；整数运算判 rec×5 ≥ max_stat×2，
        避免浮点误差把「恰好 30」错判进下一档；
      * 有 ≥目标的档 → 选其中最小档（够用就好，不浪费金币）；
      * 全部 <目标 → 选最强可用档（缺大药时宁可贵也要续航）。
    无候选（只卖双回药/空列表）返回 None。
    """
    cands = [o for o in offers if not is_dual_potion(o[2])]
    if not cands:
        return None

    def rec(o):
        t = o[2]
        return max(t.acMin, t.macMin)

    above = [o for o in cands if rec(o) * 5 >= max_stat * 2]
    if above:
        best = min(above, key=rec)      # 够用就好：≥目标的最小档
    else:
        best = max(cands, key=rec)      # 缺大药：最强可用档兜底
    return int(best[1]["index"])


def excess_potion_cands(w, p) -> list:
    """按 ``POTION_KEEP`` 保留线列出全部**过剩**药水，弱药排前。

    返回 [(item, tpl), ...]，已按出手优先级排序（先职业最不在乎的药类，
    同类先弱药）。卖货/丢弃两条链路共用（口径必须一致，否则一边算过剩
    一边当物资保着）。``count_potions`` 把双回药各计入红/蓝一份，因此
    ``have - keep`` 就是**纯红/纯蓝**该出手的瓶数；双回药本身不进池
    （用户 2026-11-29：太阳水/强效太阳水不许清，一瓶顶两瓶用）。
    """
    hp_keep, mp_keep = player_potion_keep(p)
    hp_have, mp_have = count_potions(w, p)
    hp_pool, mp_pool = [], []      # (回复量小=先出手, item, tpl)
    for it in p.bag:
        t = w.item_templates.get(int(it.get("index", 0)))
        if t is None or t.stdMode != 0 or is_dual_potion(t):
            continue
        if t.acMin > 0:
            hp_pool.append((t.acMin, it, t))
        if t.macMin > 0:
            mp_pool.append((t.macMin, it, t))
    hp_pool.sort(key=lambda c: c[0])
    mp_pool.sort(key=lambda c: c[0])
    # 过剩部分 = 每类从弱端起数 (含双回药的 have - keep) 瓶，只从纯色池取。
    # 例：战士 keep 红 20，背包 18 红 + 5 太阳水 → have=23，卖 3 瓶纯红，
    # 留 15 红 + 5 太阳水（仍够 20 瓶红），太阳水一瓶不动。
    hp_excess = hp_pool[:max(0, hp_have - hp_keep)]
    mp_excess = mp_pool[:max(0, mp_have - mp_keep)]
    # 药类出手优先级：战士蓝最无用、法师红冗余 → prio 小先丢
    job_hp_prio = {1: 0, 2: 1, 0: 2}[p.job]
    job_mp_prio = 0 if p.job == 0 else 1
    merged = [(job_hp_prio, w_, it, t) for w_, it, t in hp_excess] \
        + [(job_mp_prio, w_, it, t) for w_, it, t in mp_excess]
    merged.sort(key=lambda c: (c[0], c[1]))
    return [(it, t) for _, _, it, t in merged]


# 回城卷清理保留线（用户 2026-11-29）。**与补券是两件事**：
# 清理只卖「超过 4 张的部分」（保留线内一张不动），补给买券仍是「不足 2 张
# 才补买」——见 _supply_buy_town_scroll；两条链路互不引用，别把保留线改成
# 买券目标，也别让清包把保命券卖光。
TOWN_SCROLL_KEEP = 4


def is_town_scroll(t) -> bool:
    """精确识别**回城卷**（StdMode 3 / Shape 3）。

    不能按名字模糊匹配「卷」：随机卷/逃脱卷是逃命物资，行会回城卷(Shape 5)
    落点不同、回城卷包(StdMode 31)是可拆捆包，都不属于这里的清理对象。
    """
    return bool(t is not None and t.stdMode == 3
                and getattr(t, "shape", -1) == 3)


def excess_town_scroll_cands(w, p, keep: int = TOWN_SCROLL_KEEP) -> list:
    """背包里超出保留线的回城卷（按背包顺序卖多出来的前几张）。

    在线「清理背包」按钮与离线补给卖货共用同一判据（口径必须一致）：
    ≤keep 张返回空列表，绝不动保命/回城用的那几张。
    """
    scrolls = []
    for it in p.bag:
        t = _template(w, it)
        if is_town_scroll(t):
            scrolls.append(it)
    return scrolls[:max(0, len(scrolls) - max(0, keep))]


def amulet_sheets(w, p) -> int:
    """身上+背包的护身符总片数（1 片 = 100 耐久 = 1 次施法）。

    原版 `CheckAmulet` 按 `durability // 100` 计张数（handlers_combat.py:1058），
    这里沿用同口径，避免「身上一张满耐久护身符却判成 0 张」而反复进城采购。
    """
    total = 0
    for it in list(p.equipment) + list(p.bag):
        t = _template(w, it)
        if t is not None and t.stdMode == 25 and getattr(t, "shape", -1) == 5:
            total += int(it.get("durability", 0) or 0) // 100
    return total


def unbind_candidate(w, p, skip_mi=frozenset(), need: str = ""):
    """背包里第一件能拆出**所需类型药水**的捆包（StdMode31 + UnbindList 目标 StdMode0）。

    在线托管与离线补给共用同一判据（用户 2026-11-29），避免一边能拆一边
    把捆包当杂物卖掉；`skip_mi` 是本轮已试过但没拆成的 makeIndex。
    ``need``（用户 2026-11-30 #12）："" = 任意药捆（旧行为）；"hp"/"mp" = 只拆
    目标能补该资源的捆（双回目标两边都算）；"both" = 目标补红或补蓝皆可。
    与 ``count_potions`` 同口径：按目标模板 acMin/macMin 分类。
    """
    for it in p.bag:
        mi = int(it.get("makeIndex", 0))
        if mi in skip_mi:
            continue
        t = w.item_templates.get(int(it.get("index", 0)))
        if t is None or t.stdMode != 31:
            continue
        target_name = w.unbind_item_name(t.shape)
        if not target_name:
            continue
        target_t = w.item_template_by_name(target_name)
        if target_t is None or target_t.stdMode != 0:
            continue
        if need == "hp" and target_t.acMin <= 0:
            continue
        if need == "mp" and target_t.macMin <= 0:
            continue
        if need == "both" and target_t.acMin <= 0 and target_t.macMin <= 0:
            continue
        return it
    return None


def pick_excess_potion(w, p, skip_mi=frozenset()) -> tuple | None:
    """过剩药水挑第一件可出手的（makeIndex 不在 ``skip_mi`` 黑名单）。"""
    for it, t in excess_potion_cands(w, p):
        if int(it.get("makeIndex", 0)) not in skip_mi:
            return it, t
    return None


def supply_gate_route(gates_by_src: dict, src_map: str,
                      dst_map: str) -> list[tuple[str, int, int, str]] | None:
    """跨图门序列求解：对 ``world.gates_by_src`` 做图级 BFS。

    返回 [(src_map, 门x, 门y, dst_map), ...]——逐段用图内 ``bfs_path`` 走到
    门坐标，踩门由 move handler 自动换图；``src == dst`` 返回 []；
    图链路不通返回 None（调用方熔断停机，报告写明「无可达补给点」）。
    门是单向边（MapInfo.txt 的 src → dst），原版地图都有回程门，BFS 按
    有向图处理即可还原真实路线。
    """
    if src_map == dst_map:
        return []
    prev: dict[str, tuple[str, int, int] | None] = {src_map: None}
    queue = deque([src_map])
    while queue:
        cur = queue.popleft()
        for g in gates_by_src.get(cur, ()):
            nxt = g.dst_map
            if nxt in prev:
                continue
            prev[nxt] = (cur, g.src_x, g.src_y)
            if nxt == dst_map:
                legs: list[tuple[str, int, int, str]] = []
                node = nxt
                while prev[node] is not None:
                    pm, gx, gy = prev[node]
                    legs.append((pm, gx, gy, node))
                    node = pm
                legs.reverse()
                return legs
            queue.append(nxt)
    return None


def count_potions(w, p) -> tuple[int, int]:
    """背包里的血药 / 蓝药数量（StdMode 0 且 AC/MAC > 0）。"""
    hp = mp = 0
    for it in p.bag:
        t = w.item_templates.get(int(it.get("index", 0)))
        if t is None or t.stdMode != 0:
            continue
        if t.acMin > 0:
            hp += 1
        if t.macMin > 0:
            mp += 1
    return hp, mp


# 药包（StdMode31）解开瓶数：与 handlers_items._unbundle_item 的 count 一致。
PACK_STD_MODE = 31
PACK_CONTENTS = 6


def potion_pack_target(w, t):
    """药包模板 → 解出的药水模板；非药包或目标不是药水返回 None。

    与 ``unbind_candidate`` / ``_unbundle_item`` 同源（UnbindList shape→名字）。
    """
    if t is None or t.stdMode != PACK_STD_MODE:
        return None
    name = w.unbind_item_name(t.shape)
    if not name:
        return None
    u = w.item_template_by_name(name)
    if u is None or u.stdMode != 0:
        return None
    return u


def count_packed_potions(w, p) -> tuple[int, int]:
    """背包里**尚未解开**的药包折合成的血/蓝药瓶数（每包 ×6）。

    补给触发与买入目标都按「散药 + 包内药」计，避免只带包时被误判缺药而
    反复回城；实际喝药仍走散药，缺药时 ``AutoPilot._maybe_unbind`` 现拆。
    """
    hp = mp = 0
    for it in p.bag:
        u = potion_pack_target(w, w.item_templates.get(int(it.get("index", 0))))
        if u is None:
            continue
        if u.acMin > 0:
            hp += PACK_CONTENTS
        if u.macMin > 0:
            mp += PACK_CONTENTS
    return hp, mp


def unbind_need(w, p) -> str:
    """当前该拆**哪类**药捆："hp" / "mp" / "both" / ""（= 什么都不该拆）。

    用户 2026-11-29「解捆必须保守」的本意是**同类散装药没喝完不拆**
    （拆一捆 1 格换 6 格，反复拆会撑爆背包）；旧实现用
    ``hp>0 or mp>0`` 一刀切，副作用（用户 2026-11-30 #12）：法师背包
    有散装红药、MP 已空、蓝药只剩捆 → 永远不拆蓝捆 → 没蓝停手。
    现改为按类型枯竭触发：

    * 红：同类散药（补红的 StdMode0，含双回药）为 0 **且** hp < max_hp；
    * 蓝：同类散药（补蓝的 StdMode0，含双回药）为 0 **且** mp < max_mp；
    * 两类都枯竭 → "both"。

    口径与 ``count_potions`` / ``unbind_candidate`` 一致，不做职业过滤
    （战士没有散装蓝药也不会因"mp"去拆——只有 mp 确有缺口时才触发）。
    在线托管 ``AutoPilot._maybe_unbind`` 与离线补给
    ``OfflinePilot._supply_maintain`` 共用本判据。
    """
    hp_loose, mp_loose = count_potions(w, p)
    need_hp = hp_loose == 0 and p.hp < p.max_hp
    need_mp = mp_loose == 0 and p.mp < p.max_mp
    if need_hp and need_mp:
        return "both"
    if need_hp:
        return "hp"
    if need_mp:
        return "mp"
    return ""


def claim_gift(world, p) -> tuple[bool, str]:
    """玛法领路人令牌领取（docs/OFFLINE-AFK-PLAN.md §3.6，已拍板机制）。

    规则全部走 server.properties 配置：每日限领 ``afk.claimPerDay`` 次、
    每次 +``afk.claimMinutes`` 分钟、余额上限 ``afk.poolCapMinutes``。
    记账走 ``character_afk`` 表——NPC 脚本的 [n] 标记重登归零（db.py 已知坑），
    绝不能用于限领。
    """
    cfg = world.config
    db = world.db
    afk = db.get_afk(p.character_id)
    t = today()
    claim_count = afk["claim_count"] if afk["claim_date"] == t else 0
    if claim_count >= max(1, cfg.afk_claim_per_day):
        return False, f"今天已领过 {claim_count} 次修炼补助，明天再来。"
    if afk["balance"] >= cfg.afk_pool_cap_minutes:
        return False, f"修炼时长余额已满（{afk['balance']} 分钟），先用掉一些。"
    balance = min(cfg.afk_pool_cap_minutes, afk["balance"] + cfg.afk_claim_minutes)
    db.save_afk(p.character_id, balance, t, claim_count + 1,
                afk["used_date"], afk["used_minutes"])
    return True, (f"领取 {cfg.afk_claim_minutes} 分钟修炼时长，"
                  f"当前余额 {balance} 分钟（每日可领 {cfg.afk_claim_per_day} 次）。")


def claim_gold(world, p) -> tuple[bool, str]:
    """玛法领路人每日金币补助（用户 2026-11-18：金币紧张，新增）。

    每日 1 次、金额 ``afk.goldPerDay``（默认 5000，设 0 关闭）；记账与修炼
    时长同表 ``character_afk``（gold_claim_date 列）——NPC 脚本的 [n] 标记
    重登归零（db.py 已知坑），绝不能用于限领。"""
    cfg = world.config
    amount = max(0, int(cfg.afk_gold_per_day))
    if amount <= 0:
        return False, "金币补助已关闭。"
    db = world.db
    t = today()
    afk = db.get_afk(p.character_id)
    if afk["gold_claim_date"] == t:
        return False, "今天的金币补助已经领过了，明天再来。"
    db.save_afk(p.character_id, afk["balance"], afk["claim_date"],
                afk["claim_count"], afk["used_date"], afk["used_minutes"], t)
    p.gold += amount
    world.send_stats(p)
    return True, f"领取 {amount} 金币补助（每日 1 次）。"


class NullSession:
    """离线代理的假会话：吞掉所有下行消息，其余属性对齐 net.py 的 WsSession。

    handler 链路用 ``find_by_session``（按对象身份查玩家）和
    ``session.send_json/send_text``（广播）——身份匹配对 NullSession 照常生效，
    下行消息进黑洞，其他在线玩家看到的广播不受影响。
    """

    def __init__(self, account_id: int = 0, account_name: str = ""):
        self.account_id = int(account_id)
        self.account_name = str(account_name)
        self.player_name = ""

    def send_json(self, msg: Any) -> None:      # noqa: ARG002 - 有意吞包
        pass

    def send_text(self, text: str) -> None:    # noqa: ARG002
        pass

    async def close(self) -> None:
        pass


@dataclass(slots=True)
class OfflinePilot(AutoPilot):
    """离线代理：决策内核与在线托管完全一致，只调整离线专属参数。

    注意 slots dataclass 继承的 3.10 坑：方法内**禁止零参数 super()**
    （__class__ cell 不重建），一律显式 ``AutoPilot.xxx(self, ...)``。
    """

    bag_full_stop_override: int = 1   # 补给关闭的 v1 回退固定满包停机

    exp_start: int = 0            # 开局本级经验（结算算经验增量用）
    level_start: int = 0
    max_exp_start: int = 0
    gold_start: int = 0
    restart_bonus: int = 0        # 重启续挂补偿（分钟，写进报告通知）
    deaths: int = 0
    remaining: int = 0            # 剩余修炼分钟（每 60s 递减，= afk_sessions 记账）
    # ---- 运行日志采样快照（pyserver/afk_log.py）----
    log: Any = None               # AfkSessionLog 或 None（日志关闭/打开失败）
    log_at: int = 0               # 上次采样时刻（0=还没采过）
    log_exp: int = 0              # 上次采样经验（算区间增量）
    log_kills: int = 0
    log_gold: int = 0
    log_supplies: int = 0         # 已开始的补给轮数（统计补给频率）
    log_errors: int = 0           # 异常计数（熔断阈值观察用）
    # ---- 补给闭环状态机 ----
    supply_state: str = ""        # ""=挂机中，其余见 SUPPLY_* 常量
    supply_reason: str = ""       # 本轮补给的原因（背包满/药水耗尽）
    supply_since: int = 0         # 当前状态进入时刻（超时熔断用）
    supply_fails: int = 0         # 连续补给失败次数（达上限转为长冷却，不停挂）
    supply_last_fail_at: int = 0  # 最近一次补给失败时刻（稳定升级后清零计数）
    supply_retry_until: int = 0   # 失败后的重试冷却截止
    last_supply_check_at: int = 0 # 触发判定节流
    supply_last_act_at: int = 0   # 卖/买动作节拍
    supply_leg_try: int = 0       # 当前门段/锚点段连续寻路受阻计数
    supply_npc_id: int = 0        # 当前交易 NPC（调试观察用）
    supply_scroll_used: bool = False   # 本轮 GOTO_TOWN 是否已用过回城卷（防连发）
    supply_scroll_bought: bool = False # 本轮 BUY 阶段是否已尝试补买回城卷
    supply_amulet_bought: bool = False # 本轮 BUY 阶段是否已尝试补买护身符
    supply_amulet_try: int = 0    # 走向护身符商人连续受阻计数
    supply_scroll_try: int = 0    # 走向回城卷商人连续受阻计数
    supply_return_tries: int = 0  # 补给失败后「先回锚点」的连续尝试次数
    supply_defend_since: int = 0  # 赶路清挡路怪的起始时刻（>15s 放弃，防卡死）
    supply_defend_until: int = 0  # §296 P1-5：被围殴还手窗口到点时刻
    supply_defend_windows: int = 0  # §296 P1-5：本轮补给已开过的还手窗口数
    supply_route: list = field(default_factory=list)   # 剩余门段 [(src,gx,gy,dst)]
    supply_unsellable: set = field(default_factory=set) # 无商人收购的 makeIndex
    junk_dropped: bool = False    # 最近一轮 _on_bag_full 是否丢了垃圾（状态文案用）
    supply_repaired: set = field(default_factory=set)   # 本轮已修的 makeIndex（防重复）
    supply_unbound: set = field(default_factory=set)    # 本轮已拆的卷包 makeIndex
    # ---- 身上装备「脱下→修理→穿回」（原版只认背包物品，见 _supply_repair_equipped）----
    maint_slot: int = -1          # 正在脱/穿的装备槽（-1=没有进行中的流程）
    maint_mi: int = 0             # 该装备的 makeIndex
    maint_stage: str = ""         # ""=空闲，"off"=已脱下待修，"on"=修好待穿回
    gear_no_npc_maps: set = field(default_factory=set)  # 没修理商的地图（别为修理反复跑）
    gear_retry_until: int = 0     # 「装备耐久低」触发补给的长冷却（防空转）
    supply_gear_trip: bool = False  # 本轮是否因身上装备低于修理线而升格全图距离
                                    # （§225 破魂死角：锚点图=补给城图时 40 格
                                    #  就地预算永远够不到商人，_supply_begin 定一次）
    anchor_map: str = ""          # 挂机锚点（补给出发前记忆）
    anchor_x: int = 0
    anchor_y: int = 0
    # ---- 猎场忠诚（§296 用户 2026-12-10：燕赤霞挂到盟重省复盘）----
    # 计划开挂时所在图 = 猎场。死亡复活(home)/休整重登/重启 resume 都可能
    # 把角色留在猎场外（重启瞬间恰在补给途中的存档位就是燕赤霞中招路径），
    # 之后锚点/补给全部漂到外图，527 次丢弃+39 次修理白试全在盟重烧。
    # tick 帧首检查：非补给/休整状态而人在猎场外 → 直接传送回怪堆落点。
    target_map: str = ""          # 猎场图号（promote/resume 时定）
    relocate_try_at: int = 0      # 上次回迁尝试时刻（10s 冷却防连传）
    # ---- 追击震荡（§296 叶奈法 stall_grace 复盘）----
    chase_target_id: int = 0      # 正在远追（视野外）的目标怪
    chase_since: int = 0          # 开追时刻
    chase_start_dist: int = 0     # 开追时与它的距离
    chase_seen_at: int = 0        # 上次进远追链路的时刻（中断太久即重选）
    chase_fails: int = 0          # 近期连续「追击无望」次数（≥3 触发漫游）
    chase_fails_at: int = 0       # 第 1 次失败时刻（滚动窗口起点）
    roam_until: int = 0           # >0 = 漫游换区中（到点结束）
    roam_x: int = 0
    roam_y: int = 0
    # ---- 跨门修理 / 稀有货存仓库（§296 P2-7 / P2-8）----
    maint_dest: str = ""          # 修理目标商人所在子图（""=本图）；"travel"/
                                  # "return" 子状态用它当门链目的地
    maint_crossed: bool = False   # 本轮补给已跨过一次门（不重复远征）
    supply_town_frozen: str = ""  # 本轮补给城（冻结！子图里重算会漂去别的城）
    supply_cross_gave_up: bool = False  # soft 跨图走不通（调用方自己收尾）
    supply_store_skipped: set = field(default_factory=set)  # 仓库满后不再尝试的 mi
    supply_store_block_until: int = 0  # 仓满后的存货冷却（不再为存货跑路）
    # ---- 零进展恢复（下线等刷新再上线）----
    rest_until: int = 0           # >0 = 正在休整，到点重新上线（单位 ms）
    rest_name: str = ""           # 休整中的角色名（真人登录时要结算）
    rest_player: Any = None       # 退场前的 Player 对象（结算用，不留在世界里）
    rest_count: int = 0           # 本轮已休整次数（上限 afk.stallReloginMax）
    travel_grace: int = 0         # 「正在长途奔袭」顺延熔断的次数
    # ---- 离线挖矿模式（本服定制，原版只有手动挖矿）----
    mode: str = AFK_MODE_HUNT     # hunt=打怪 / mine=挖矿
    mine_dig_at: int = 0          # 上次挥锄时刻
    mine_dig_dir: int = 0         # 轮换矿点的朝向（0~7）
    mine_digs: int = 0            # 挥锄次数（日志/状态用）
    mine_defend_until: int = 0    # 贴身清怪窗口截止
    mine_defend_left: int = MINE_DEFEND_MAX

    def adjust_cfg(self, cfg: dict) -> dict:
        # 先走 AutoPilot 的动态 DC 线（3.10 slots 子类禁用零参数 super()）。
        adjusted = AutoPilot.adjust_cfg(self, cfg)
        # 拾取视野减半：给在线玩家留捡漏空间（§3.3，可配 lootSightCut）。
        cut = float(getattr(self.manager.service.config, "afk_loot_sight_cut", 0.5))
        adjusted["loot_sight"] = max(1, int(cfg.get("loot_sight", 8) * cut))
        return adjusted

    # ---- 补给钩子覆写（在线托管行为保持不变） ----------------------------

    def _supply_enabled(self, srv) -> bool:
        return bool(int(getattr(srv.config, "afk_supply_enabled", 1)))

    def _supply_town_map(self, srv, w=None, p=None) -> str:
        """补给目标地图：本地能补给就留在当前图，否则回配置的补给城。

        原版私服习惯回比奇补给，但我们的 1000×800 大矿区（图3）自带药店老板
        （卖药）与屠夫/客栈老板（收肉收杂物），跨 3 张图来回一趟要 8~10 分钟，
        实测占掉挂机 88% 的时间、2 小时只打 55 只怪。只要当前图能「买药 + 卖货」
        就地完成，就没必要折腾回城——这也更贴合托管「少走多看」的期望。
        地图切换/标定由 ``afk.supplyTownMap`` 保留为兜底（本地不满足时生效）。

        2026-12-09 测试1 D601 复盘（§280）：跨图补给优先走 **home_map**——
        回城卷的落点就是 home（原版语义），只有补给城 == home 时「喝卷回城」
        才可用（``_supply_try_town_scroll`` 的同名校验）；补给城配成比奇而
        home 在盟重的号，从 D601 只能沿门链徒步，回锚点路上血线危险连死两次。
        盟重自带 3 家卖卷商人 + 药店老板（实测 goods 齐全），是更好的默认。
        """
        if w is not None and p is not None and p.map is not None:
            if self._can_supply_locally(srv, w, p):
                return p.map.name
            home = str(getattr(p, "home_map", "") or "")
            if home and home != "default" and home != p.map.name \
                    and supply_gate_route(w.gates_by_src, p.map.name, home) is not None:
                return home
        return str(getattr(srv.config, "afk_supply_town_map", "0") or "0")

    def _town_scroll_items(self, w, p) -> list:
        """背包里的**回城卷**（StdMode 3 / Shape 3）——注意与
        ``_find_town_scroll`` 的区别：那个连地牢逃脱卷(shape1)/随机卷(shape2)
        都算，那是「保命逃跑」口径；补给回城必须精确到回城卷，
        随机卷会把角色丢到本图随机点，越喝越远。"""
        out = []
        for it in p.bag:
            t = _template(w, it)
            if t is not None and t.stdMode == 3 and t.shape == 3:
                out.append(it)
        return out

    def _supply_try_town_scroll(self, srv, w, p, now: int, town: str) -> bool:
        """跨图回补给城优先喝回城卷（用户 2026-11-29：不该看见挂机角色
        沿门链一步步走回去）。返回 True = 本 tick 已处理。

        原版回城卷落点 = **角色回家点**（home_map，在 StartPoint 安全区驻留
        时刷新，ObjBase 语义），所以必须 home_map == 补给城才可用——否则
        卷会传回比奇老家，离药店十万八千里，比走路还糟。就地补给
        （town == 当前图）不喝卷。本轮只用一次（传送后若 home 点漂移导致
        仍在途，交给门链兜底），防连发烧卷轴。
        """
        if p.map is None or p.map.name == town:
            return False
        if self.supply_scroll_used:
            return False
        if str(getattr(p, "home_map", "")) != str(town):
            return False
        scrolls = self._town_scroll_items(w, p)
        if not scrolls:
            return False
        self.supply_scroll_used = True
        srv._use_item(p.session, {"type": "useItem",
                                  "makeIndex": int(scrolls[0].get("makeIndex", 0))})
        self.set_status(f"补给 · 回城卷返回{town}（余 {len(scrolls) - 1} 卷）",
                        now, force=True)
        self.manager._log_event(self, p, "supply_scroll", map=town,
                                left=len(scrolls) - 1)
        return True

    def _supply_town_scroll_stock(self, srv, w, p):
        """补给城卖回城卷的货源：[(npc, goods行, 模板)]，与药水 offer 同形状。"""
        offers = []
        for npc in w.npcs_by_map.get(p.map.name if p.map else "", ()):
            if not npc.merchant or npc.map is not p.map:
                continue
            for g in w.goods(npc):
                t = w.item_templates.get(int(g["index"]))
                if t is not None and t.stdMode == 3 and t.shape == 3:
                    offers.append((npc, g, t))
        return offers

    def _supply_buy_town_scroll(self, srv, w, p, now: int) -> bool:
        """回城一趟至少补 1 张回城卷（用户 2026-11-29）。

        返回 True = 仍在办这件事（走向商人/等待买，BUY 主流程让位）；
        False = 已办完或办不成（身上有卷/城不卖/没钱/包满/够 2 张），
        交回买药主流程。不熔断：回城卷是便利性采购，失败不该拖垮补给。
        目标 2 张而不是 1 张：喝 1 用 1，永远保证下一趟还有卷——否则
        「买 1 喝 1」模式下喝完这轮就归零，下轮又得沿门链走回去。

        ``supply_scroll_bought`` 只在**终态**（办完/放弃）置位：走向商人是
        跨 tick 过程，中途置位会让下一拍直接短路，路走一半就被放弃。
        """
        if self.supply_scroll_bought:
            return False
        if self.anchor_map and p.map is not None \
                and p.map.name == self.anchor_map:
            self.supply_scroll_bought = True   # 就地补给不跨图：不为补卷绕路
            return False
        if len(self._town_scroll_items(w, p)) >= 2:
            self.supply_scroll_bought = True
            return False
        offers = self._supply_town_scroll_stock(srv, w, p)
        if not offers:
            self.supply_scroll_bought = True    # 城里不卖卷：放弃
            return False
        npc, g, t = min(offers, key=lambda o: max(abs(p.x - o[0].x),
                                                  abs(p.y - o[0].y)))
        if max(abs(p.x - npc.x), abs(p.y - npc.y)) > 12:
            if self._step_to(srv, w, p, npc.x, npc.y, ("scroll_npc", npc.id),
                             "补给 · 顺路补回城卷", now):
                self.supply_scroll_try = 0
            else:
                self.supply_scroll_try += 1
                if self.supply_scroll_try >= 3:
                    self.supply_scroll_try = 0
                    self.supply_scroll_bought = True   # 够不着：放弃，不拖补给
                    return False
            return True
        if now - self.supply_last_act_at < SUPPLY_ACT_MS:
            return True
        want = 2 - len(self._town_scroll_items(w, p))
        space = BAG_SIZE - len(p.bag)
        affordable = p.gold // max(1, int(g["price"]))
        n = max(0, min(want, space, affordable))
        if n <= 0:
            self.supply_scroll_bought = True    # 买不起/没格子：放弃
            return False
        self.supply_last_act_at = now
        self.supply_scroll_bought = True
        srv._buy_item(p.session, {"type": "buyItem", "npcId": npc.id,
                                  "index": int(g["index"]), "count": n})
        self.manager._log_event(self, p, "scroll_buy", n=n,
                                price=int(g["price"]), gold=p.gold)
        return True

    @staticmethod
    def _npc_reachable(w, p, npc) -> bool:
        """这个商人**真的走得到**吗（同图 + 同连通块）。

        为什么必须校验：祖玛阁（D5063）是原版「十二个独立小房间靠传送门
        串联」的迷宫地图，房间之间**没有任何步行走廊**（实测：挂机区所在
        房间 77 格，药品小贩所在房间另 77 格，两者 BFS 互不可达）。图里
        「有药商」不等于「买得到药」——只按 npcs_by_map 判断，代理会认为
        本地能补给，于是每轮都去撞墙，走到药尽、血低，最后停机。
        判定用 PathPlanner（和真正走路同一套 A*），单次预算很小：
        8 邻域搜索下 77 格房间几十毫秒就能搜完。
        """
        if p.map is None or npc.map is not p.map:
            return False
        if max(abs(p.x - npc.x), abs(p.y - npc.y)) <= 1:
            return True
        from .autopilot import PathPlanner
        plan = PathPlanner(p.map, p.x, p.y, npc.x, npc.y, False)
        state = plan.advance(budget_ms=12, max_nodes=4000)
        return state == "done" and bool(plan.build())

    def _can_supply_locally(self, srv, w, p) -> bool:
        """当前地图是否可就地补给：有**走得到**的药商，且背包腾得出格子。

        旧判据是「至少一件背包杂物能本地卖掉」——这个判据把「卖不掉也
        不需要卖」的情况误杀了：背包里只有一根卖价 10 的蜡烛（stdMode 30）时，
        本地没有商人收蜡烛 → 判「不能本地补给」→ 跨图跑去比奇省。
        而实际需求只是买药，蜡烛占 1 格不影响（背包 14/46 远没满）。
        2026-11-24 实测后果：D5063 本图有「药品小贩」（3 种血药，最猛 +90），
        代理却跨图赶路，撞上不可达的门 D5064 连续失败 → 停在原地被怪打死 /
        血低无药停机，整组「零金币、最低 HP 31%」。

        现在的判据按**真实需求**分两类：
        * 药不够 + 背包有空位 → 就地买药，不必卖任何东西；
        * 药不够 + 背包已满   → 必须能卖掉至少一件腾格子。
        另外所有商人候选都要过连通性校验（见 ``_npc_reachable``）。
        """
        want_mp = p.job == 1
        offers = self._supply_potion_offers(srv, w, p, want_mp)
        if not offers:
            return False
        hp_ok = any(o[2].acMin > 0 and self._npc_reachable(w, p, o[0])
                    for o in offers)
        mp_ok = (not want_mp) or any(o[2].macMin > 0 and self._npc_reachable(w, p, o[0])
                                    for o in offers)
        if not (hp_ok and mp_ok):
            return False
        # 背包还有空位 → 只要有走得到的药商就能就地补给
        if len(p.bag) < BAG_SIZE:
            return True
        # 背包已满：必须有走得到的商人肯收某件非药品，否则腾不出格子买药
        for it in p.bag:
            t = w.item_templates.get(int(it.get("index", 0)))
            if t is None or t.stdMode == 0:
                continue
            for npc in w.npcs_by_map.get(p.map.name, ()):
                if npc.merchant and npc.map is p.map \
                        and srv._sell_price(npc, t, it) > 0 \
                        and self._npc_reachable(w, p, npc):
                    return True
        return False

    def _on_danger_no_potion(self, srv, w, p, now: int) -> None:
        if self.supply_state:
            # 补给途中血线危险：默认继续赶路（城里安全区）。但走到这一步
            # 意味着散药=0 且本拍拆包已试（_supply_tick_frame 先跑
            # _maybe_unbind），再硬扛就是 12-09 测试1 的 14/375 血回锚点
            # 被追死。有真·回城卷（shape3，落点 home==补给城）时喝卷保命，
            # 状态机到 home 后照常卖/买/回锚点（§280）。
            scrolls = self._town_scroll_items(w, p)
            if scrolls and not self.supply_scroll_used:
                self.supply_scroll_used = True
                srv._use_item(p.session, {"type": "useItem",
                                          "makeIndex": int(scrolls[0].get("makeIndex", 0))})
                self.manager._log_event(self, p, "emergency_scroll",
                                        item="回城卷",
                                        map=p.map.name if p.map else "",
                                        hp=p.hp, max_hp=p.max_hp,
                                        state=self.supply_state)
                self.set_status("补给途中 · 血线危险 · 喝卷保命", now, force=True)
                return
            self.set_status("补给途中 · 血线危险", now)
            return
        if self._supply_enabled(srv) and p.map is not None:
            # 离线代理有补给闭环：回城卷直接传送 + 进入补给状态买药，
            # 买完会回原锚点继续修炼；不卷则沿用旧行为（停机）。
            scroll = _find_town_scroll(w, p)
            if scroll is not None:
                self._supply_begin(srv, w, p, now, "血量过低")   # 先记原图锚点
                t_sc = _template(w, scroll)
                srv._use_item(p.session, {"type": "useItem",
                                          "makeIndex": int(scroll.get("makeIndex", 0))})
                # 12-09 测试1 复盘：这条紧急用卷链路原来不落日志，复盘时
                # 无法区分「有卷没用」与「用了没记」（§280），补一条事件。
                self.manager._log_event(self, p, "emergency_scroll",
                                        item=(t_sc.name if t_sc else "?"),
                                        map=p.map.name if p.map else "",
                                        hp=p.hp, max_hp=p.max_hp)
                return
        AutoPilot._on_danger_no_potion(self, srv, w, p, now)

    def _on_bag_full(self, srv, w, p, now: int) -> None:
        if self.supply_state:
            return          # 补给状态机正在处理背包问题（卖货腾格子）
        if self._supply_enabled(srv):
            # ⚠️ 必须尊重补给冷却。这里曾被漏掉：满包时 _survive 每 tick 都会
            # 调到本方法，而「卖无可卖 + 药已买满 + 商人就在身边」的一轮补给
            # 只需 800ms 就能走完一圈（GOTO_TOWN 已在本地 → SELL 空转 → BUY
            # 已满 → GOTO_ANCHOR 1 格 → FINISH），于是每 tick 重起一轮。
            # 2026-11-24 日志实测：90 分钟刷出 2885 轮补给、73% 时间耗在补给
            # 流程里、63% 分钟零经验——诊断手段直接抓出了一个老 bug。
            if now < self.supply_retry_until:
                self._drop_junk_when_full(srv, w, p, now)
                if not self.junk_dropped:
                    self.set_status("背包已满 · 补给冷却中，继续打怪不拾取", now)
                return
            self._supply_begin(srv, w, p, now, "背包已满")
            return
        AutoPilot._on_bag_full(self, srv, w, p, now)      # v1：回城卷/停机

    def _drop_junk_when_full(self, srv, w, p, now: int) -> None:
        """满包压力下的垃圾清理（用户 2026-11-27「自动清背包」）。

        场景：补给冷却中/卖无可卖，背包仍满 → 拾取停摆。这里丢弃
        ``supply_unsellable`` 黑名单里的**低价垃圾**（≤SUPPLY_JUNK_MAX_PRICE）
        腾格子，让拾取继续产出。走 ``_drop`` handler（和手动丢弃同一条协议，
        不绕过校验），一次一件、间隔 2s，避免 100ms tick 内刷屏清包。

        保护名单：高价物品（> 阈值——那是玩家的钱，留着进城卖或玩家自己
        处理）、卷轴/符（补给物资）、保留线内的药水（用户 2026-11-29：
        超出 POTION_KEEP 的过剩药水可丢，keep 线内保住）、**双回药**
        （太阳水/强效太阳水等一瓶顶红蓝，永不丢）、肉（交给 _clean_meat
        的 MEAT_KEEP 逻辑）、正在修理流程中的装备（maint_mi）。
        """
        if now - self.last_clean_at < CLEAN_INTERVAL_MS:
            return
        # 修理流程进行中绝不清包：待修装备正躺在背包里
        if self.maint_stage or (self.maint_slot >= 0 and self.maint_mi):
            return
        # 过剩药水集合先算好（弱药排前），与低价垃圾共用一次一件的节奏；
        # keep 线内的药水绝不白丢——那是补给刚买的保命物资。
        excess = {int(it.get("makeIndex", 0)): (it, t)
                  for it, t in excess_potion_cands(w, p)}
        for it in list(p.bag):
            t = w.item_templates.get(int(it.get("index", 0)))
            if t is None:
                continue
            mi = int(it.get("makeIndex", 0))
            if mi not in self.supply_unsellable or mi == self.maint_mi:
                continue
            if is_dual_potion(t):
                continue          # 太阳水/强效太阳水：应急双回药，永不丢
            if is_rare_equip(w, t):
                continue          # §296 P2-8：货架买不到的装备只存仓/保留，绝不丢
            if t.stdMode in (3, 25, 40, 4, 41, PACK_STD_MODE) or t.price > SUPPLY_JUNK_MAX_PRICE:
                continue          # 卷轴/符/肉/技能书/药包是物资；高价货不丢
            if t.stdMode == 0 and mi not in excess:
                continue          # 药水只丢超出三职业保留线的过剩部分
            self.last_clean_at = now
            self.junk_dropped = True
            srv._drop(p.session, {"type": "drop", "makeIndex": mi})
            self.set_status(f"背包已满 · 丢弃{'过剩药水' if t.stdMode == 0 else '垃圾'} {t.name}", now, force=True)
            self.manager._log_event(self, p, "junk_drop", name=t.name,
                                    price=t.price, gold=p.gold,
                                    bag=len(p.bag))
            return                 # 一次一件，下个 CLEAN_INTERVAL 再评估
        # 黑名单里没有可丢的低价垃圾 → 丢过剩药水（用户 2026-11-29：药水
        # 太满也要腾格捡装备）。注意过剩药通常商人肯收、走的是卖货循环，
        # 只有卖不动（商人不在/没钱收）才会漏到这里。
        for mi, (it, t) in excess.items():
            if mi == self.maint_mi:
                continue
            self.last_clean_at = now
            self.junk_dropped = True
            srv._drop(p.session, {"type": "drop", "makeIndex": mi})
            self.set_status(f"背包已满 · 丢弃过剩药水 {t.name}", now, force=True)
            self.manager._log_event(self, p, "junk_drop", name=t.name,
                                    price=t.price, gold=p.gold,
                                    bag=len(p.bag))
            return
        self.junk_dropped = False

    def _clean_meat(self, srv, w, p, now: int) -> None:
        # 补给途中不丢肉：肉正是要拿去卖钱的货，丢掉等于烧金币。
        if self.supply_state:
            return
        AutoPilot._clean_meat(self, srv, w, p, now)

    # ---- 主循环 ---------------------------------------------------------

    def tick(self, now: int) -> None:
        mgr = self.manager
        srv = mgr.service
        w = srv.world
        p = w.actor(self.player_id)
        if p is None or not isinstance(p, Player) or p.session is None:
            mgr.discard(self.player_id)
            return
        if not self.active:
            return
        if getattr(p, "dead", False) or not p.alive:
            mgr.handle_death(p, self)
            return
        cfg = self.adjust_cfg(PRESETS[self.preset])
        # 猎场忠诚（§296）：不在补给/休整流程而人漂到了计划图外（死亡复活
        # 回 home、重启 resume 按存档位拉起等路径都会造成），直接传送回猎场
        # 怪堆落点。燕赤霞 2026-12-10 复盘：重启瞬间人在盟重存档 → 整轮挂机
        # 的锚点/补给/修理全部漂到盟重，527 次丢弃+39 次修理白试。
        if not self.supply_state and self._relocate_off_hunting_ground(srv, w, p, now):
            return
        if self.supply_state:
            self._supply_tick_frame(srv, w, p, cfg, now)
            return
        # 补给赶路期间不做零进展熔断（卖/买/赶路本来就没经验），
        # 由状态超时与失败熔断兜底。
        if self._tick_progress(p, now, w):
            return
        if self._supply_check_trigger(srv, w, p, now):
            return
        if self.mode == AFK_MODE_MINE:
            self._tick_mining(srv, w, p, cfg, now)
        else:
            AutoPilot._tick_combat(self, srv, w, p, cfg, now)

    def _tick_progress(self, p, now: int, w=None) -> bool:
        """离线版零进展处理：赶路宽限 → 下线等刷新 → 才熔断停机。

        线上 16/102 轮「长时间没有获得经验」停机里，只有 5 轮末段真在
        「附近没有可打的怪 · 等待刷新」；6 轮正在往几十~几百格外的怪跑，
        4 轮在寻路/不可达。原版 MonGen 每只怪 8~23 分钟才补一次（ ours
        与线上文件一致），3 分钟熔断期间一次长跑就能误杀。所以：
        1. 明确在赶路/规划时先顺延几次；
        2. 真停滞时**退场休整**而不是结算整轮——地图空了 5 分钟会自动
           清怪，重新进图即满编刷新（world.MON_DESPAWN_MS / player_entered）。
        休整期间不扣修炼分钟，单次上限由配置给出。
        """
        progress = (p.exp != self.last_exp or len(p.bag) != self.last_bag
                    or p.gold != self.last_gold)
        if progress:
            self.last_exp = p.exp
            self.last_bag = len(p.bag)
            self.last_gold = p.gold
            self.last_progress_at = now
            self.travel_grace = 0
            return False
        cfg = self.manager.service.config
        stall_ms = max(1000, int(getattr(cfg, "afk_stall_ms", STUCK_MS)))
        if now - self.last_progress_at < stall_ms:
            return False
        if getattr(cfg, "afk_stall_relogin_enabled", 1):
            # 赶路宽限：大图跨半张图追怪 400+ 格要 2.5 分钟以上，
            # 途中一点经验/金币/格子变化都没有，不能按「卡死」算。
            grace_max = max(0, int(getattr(cfg, "afk_stall_travel_grace", 3)))
            moving = (self.plan is not None
                      or (self.last_move_at > 0 and now - self.last_move_at < 5_000)
                      or "前往" in self.status or "规划路线" in self.status)
            if moving and self.travel_grace < grace_max:
                self.travel_grace += 1
                self.last_progress_at = now
                # §296 P1-3：宽限事件必须能回答「在追谁、追了多远、这段
                # 时间到底杀没杀到东西」——2026-12-10 叶奈法复盘时只有
                # status/map，光看日志分不清是「真在长途奔袭」还是
                # 「在 15 格圈里来回拔河」。
                tid = self.target_id or self.chase_target_id
                tgt = w.actor(tid) if (w is not None and tid > 0) else None
                self.manager._log_event(
                    self, p, "stall_grace", stage="travel",
                    count=self.travel_grace, limit=grace_max,
                    status=self.status, map=p.map.name if p.map else "",
                    remaining=self.remaining,
                    target=getattr(tgt, "name", ""),
                    targetId=int(tid or 0),
                    targetDist=(p.distance_to(tgt) if tgt is not None else -1),
                    chaseFails=self.chase_fails,
                    roam=bool(self.roam_until),
                    dKills=max(0, self.kills - self.log_kills))
                self.set_status(f"长途赶路 · 熔断顺延 "
                                f"{self.travel_grace}/{grace_max}", now, force=True)
                return False
            rest_max = max(0, int(getattr(cfg, "afk_stall_relogin_max", 10)))
            if self.remaining > 1 and self.rest_count < rest_max:
                self.manager._begin_rest(self, p, now)
                return True
        self.manager.disable(p, "长时间没有获得经验，托管已停止")
        return True

    # ---- 猎场忠诚（§296）-------------------------------------------------

    def _relocate_off_hunting_ground(self, srv, w, p, now: int) -> bool:
        """人在计划猎场外 → 传送回去（返回 True = 本 tick 已占用）。

        只在**非补给状态**下跑：补给途中漂图是状态机自己的事（goto 门链），
        别抢它的方向盘。触发路径实测（燕赤霞 2026-12-10）：重启 resume 按
        存档位拉起，存档瞬间人在盟重买药 → target_map 若也丢了就永远漂着；
        所以 target_map 为空时按「当前图」补记一次（人在哪就把哪当猎场，
        至少后续死亡复活有锚可回）。传送复用 ``_do_enter`` 同款
        ``change_map``+怪堆落点原语，与 remote_start 一致。
        """
        if p.map is None:
            return False
        if not self.target_map:
            self.target_map = p.map.name
            return False
        if p.map.name == self.target_map:
            return False
        if now - self.relocate_try_at < 10_000:
            return False        # 上一拍刚试过，等传送生效
        self.relocate_try_at = now
        if p.hp < max(1, p.max_hp) * 0.5:
            # 血量不足半（死亡复活点 HP=max_hp//10，实测 handle_death）：
            # 传送进怪堆等于送死。原地喝药回血，或等补给触发链处理——
            # _supply_begin 的锚点口径已优先猎场，进城补完自然会回怪堆。
            return False
        gm = w.get_or_load_map(self.target_map)
        if gm is None:
            # 猎场图加载不出来（图号被内容策略过滤等）：放弃忠诚，别再空转
            self.target_map = p.map.name
            return False
        x, y = w.monster_dense_pos(gm)
        w.change_map(p, gm.name, x, y)
        self.path.clear()
        self.path_key = ()
        self.plan = None
        self.target_id = self.loot_id = 0
        self.unreachable.clear()
        self.chase_target_id = self.chase_since = self.chase_start_dist = 0
        self.last_progress_at = now     # 传送本身算进展，防立刻被熔断
        self.anchor_map, self.anchor_x, self.anchor_y = gm.name, x, y
        self.manager._log_event(self, p, "relocate", to=self.target_map,
                                at=[x, y], reason="不在猎场")
        title = w.map_titles.get(gm.name, gm.name)
        self.set_status(f"返回猎场「{title}」", now, force=True)
        return True

    # ---- 追击震荡治理（§296 P1-3 叶奈法 D011 stall_grace 复盘）----------

    def _fight(self, srv, w, p, cfg, now: int) -> None:
        """离线版战斗入口：漫游换区期间由本类接管，其余原样走父类。

        ⚠️ 必须显式写 ``AutoPilot._fight``：OfflinePilot 是 slots dataclass
        子类，Python 3.10~3.12 不修正零参数 super() 的 ``__class__`` cell。
        """
        if self.acted:
            return
        if self._roam_tick(srv, w, p, cfg, now):
            return
        AutoPilot._fight(self, srv, w, p, cfg, now)

    def _roam_tick(self, srv, w, p, cfg, now: int) -> bool:
        """漫游换区中 → 走向漫游点；返回 True = 本 tick 已占用。

        漫游的语义是「离开这片拔河区」，不是「去打怪」：
        * 视野内一出现可打怪就立刻收工，交给父类正常战斗（不会为了赶路
          路过怪堆而不打）；
        * 走到 ROAM_END_DIST 以内 / 超时 / 走不到（寻路放弃）即结束本段。

        为什么不用「伪目标怪」实现：父类 ``_fight`` 拿到远追目标后会按职业
        分支，法师/道士在 8 格内会**对着伪目标施法**（targetId 查无实体被
        服务端丢弃），白耗一拍动作锁；战士会对着空地出刀。所以漫游必须在
        ``_fight`` 入口拦下，自己走。
        """
        if not self.roam_until:
            return False
        if now >= self.roam_until or p.map is None:
            self.roam_until = 0
            return False
        if self._choose_target(w, p, cfg, route_for(p.level), now) is not None:
            self.roam_until = 0        # 有得打了：停止换区
            return False
        d = max(abs(p.x - self.roam_x), abs(p.y - self.roam_y))
        if d <= ROAM_END_DIST:
            self.roam_until = 0        # 到点了：换区完成
            return False
        if not self._step_to(srv, w, p, self.roam_x, self.roam_y,
                             ("roam", 0), "换区漫游", now):
            self.roam_until = 0        # 走不到（被拉黑/墙）：放弃这段漫游
        return True

    def _nearest_monster(self, w, p, cfg, now: int, route=None):
        """离线版远追：粘住同一目标，追击「逼近失效」即拉黑换区。

        父类每拍都取全图最近可打怪——D011 实测（2026-12-10 叶奈法）在
        骷髅战士/山洞蝙蝠/蝎子三个 37~46 格目标间来回切换，怪一走动
        就换人拔河，15 格圈里震荡 8 分钟零进展。这里：

        * 已有粘追目标且仍是活怪 → 不换人（哪怕别人更近）；
        * 追 CHASE_STALL_MS 没拉近 CHASE_PROGRESS_CELLS 格 → 判无望，
          该怪拉黑 CHASE_BAN_MS（比寻路失败的拉黑狠，防止它晃回来再勾）；
        * 连续 CHASE_FAIL_ROAM 次无望 → 就地漫游换区（见 ``_roam_tick``），
          别在同一片荒区死磕。

        视野内选怪链路（_choose_target）不受影响：本方法只在视野无怪时
        被调用。
        """
        if now - self.chase_seen_at > CHASE_GAP_MS:
            # 距上次远追已隔了一段时间（视野内开打 / 补给 / 传送）：旧的
            # 观察窗早过期，直接沿用会把「刚换的目标」误判成无望并拉黑。
            self.chase_target_id = 0
        self.chase_seen_at = now
        # 粘追：保留目标只要还是活野怪（未被拉黑/没死/同图）就不换人。
        # 完整过滤（dc/血牛/名字）交给父类兜底重扫，代价是可能多追一只
        # 暂时打不动的怪——由逼近失效拉黑收尾，有上界。
        keep = (w.actor(self.chase_target_id)
                if self.chase_target_id > 0 else None)
        keep_ok = (isinstance(keep, Monster) and keep.alive
                   and keep.master_id < 0 and keep.map is p.map
                   and keep.template is not None
                   and self.unreachable.get(keep.id, 0) <= now)
        if keep_ok:
            far = keep
        else:
            self.chase_target_id = 0
            far = AutoPilot._nearest_monster(self, w, p, cfg, now, route)
        if far is None:
            self.chase_target_id = 0
            return None
        d = p.distance_to(far)
        if d > CHASE_MAX_CELLS:
            # §298 P1（线上 chase_ban dist=151）：P0 重生 bug 修好后 6~8 分钟
            # 才会补刷，空窗期「最近怪」可能在半张图外。远追这种目标等于用
            # 整个修炼窗口赶路，且到点前又会被别的怪勾走 → 直接换区，离
            # 这片空圈近一点，等刷怪点自己补怪。换区失败也只本拍不追，
            # 下一拍由零进展链路兜底。
            self.chase_target_id = 0
            self.manager._log_event(
                self, p, "chase_too_far", monster=far.name, mid=far.id,
                dist=d, limit=CHASE_MAX_CELLS,
                map=p.map.name if p.map else "", remaining=self.remaining)
            if self._begin_roam(w, p, now):
                self.chase_fails = 0
            return None
        if far.id != self.chase_target_id:
            self.chase_target_id = far.id
            self.chase_since = now
            self.chase_start_dist = d
            return far
        if now - self.chase_since < CHASE_STALL_MS:
            return far
        if d <= self.chase_start_dist - CHASE_PROGRESS_CELLS:
            # 实质拉近了：重置观察窗（长距离追击合法）
            self.chase_since = now
            self.chase_start_dist = d
            return far
        # 无望：拉黑这只怪，累计失败次数决定要不要换区
        self.unreachable[far.id] = now + CHASE_BAN_MS
        if not self.chase_fails_at or now - self.chase_fails_at > CHASE_FAIL_WINDOW_MS:
            self.chase_fails, self.chase_fails_at = 0, now
        self.chase_fails += 1
        self.chase_target_id = 0
        self.manager._log_event(
            self, p, "chase_ban", monster=far.name, mid=far.id,
            at=[far.x, far.y], dist=d, fails=self.chase_fails,
            map=p.map.name if p.map else "", remaining=self.remaining)
        if self.chase_fails >= CHASE_FAIL_ROAM and self._begin_roam(w, p, now):
            self.chase_fails = 0
        return None

    def _begin_roam(self, w, p, now: int) -> bool:
        """就近换区：在当前点 45~70 格环带随机挑一个可走点走过去。

        挑「离怪堆近」的点没有意义（震荡区的怪刚被成批拉黑），目的就是
        **离开这片拔河区**。24 次极角采样，落点要求可走（±3 格螺旋找
        最近可走位，怪堆/水域边缘采样常踩墙）。全部失败返回 False，
        下一拍由零进展链路兜底（宽限→休整）。
        """
        gm = p.map
        if gm is None:
            return False
        for _ in range(24):
            ang = random.random() * math.tau
            ux, uy = math.cos(ang), math.sin(ang)
            # 按**切比雪夫**距离定标（游戏里的格距口径）：欧氏采样在 45° 方向
            # 只有 45/√2≈32 格，达不到「换区」的意图。
            scale = max(abs(ux), abs(uy)) or 1.0
            dist = ROAM_DIST_MIN + random.random() * (ROAM_DIST_MAX - ROAM_DIST_MIN)
            tx = int(p.x + ux / scale * dist)
            ty = int(p.y + uy / scale * dist)
            if not (0 <= tx < gm.width and 0 <= ty < gm.height):
                continue
            for ring in range(4):
                hit = False
                for dy in range(-ring, ring + 1):
                    for dx in range(-ring, ring + 1):
                        if max(abs(dx), abs(dy)) != ring:
                            continue
                        nx, ny = tx + dx, ty + dy
                        if 0 <= nx < gm.width and 0 <= ny < gm.height \
                                and gm.can_walk(nx, ny):
                            self.roam_x, self.roam_y = nx, ny
                            hit = True
                            break
                    if hit:
                        break
                if hit:
                    self.roam_until = now + ROAM_MS
                    self.manager._log_event(
                        self, p, "roam", to=[self.roam_x, self.roam_y],
                        map=gm.name, remaining=self.remaining)
                    return True
        return False

    # ---- 补给触发 -------------------------------------------------------

    # ---- 离线挖矿（docs/AFK-MINING-PLAN-20261212.md，本服定制）----------
    def _mine_bag_counts(self, w, p) -> tuple[int, int]:
        ores = black = 0
        for it in getattr(p, "bag", ()) or ():
            t = w.item_templates.get(int(it.get("index", 0) or 0))
            if is_mine_ore(t):
                ores += 1
                if is_black_iron(t):
                    black += 1
        return ores, black

    def _tick_mining(self, srv, w, p, cfg, now: int) -> None:
        """挖矿模式决策：装备/生存沿用挂机内核，战斗只在贴身/挡路时触发。"""
        try:
            self.acted = False
            self._ensure_equipment(srv, w, p, now)
            self._maybe_unbind(srv, w, p, now)
            self._survive(srv, w, p, cfg, now)
            if not self.active:
                return
            self._taoist_support(srv, w, p, now)
            if not self.active:
                return
            if self._mine_defend(srv, w, p, now):
                self.set_status(self.status, now)
                return
            if now - self.mine_dig_at < MINE_DIG_INTERVAL_MS:
                return
            self.mine_dig_at = now
            self._do_dig(srv, w, p, now)
        except Exception as e:  # 单 tick 异常不能拖垮整个服务
            print(f"[afk] {p.name} 挖矿 tick 异常: {type(e).__name__}: {e}")
            self.manager._log_event(self, p, "error", where="mine_tick",
                                    type=type(e).__name__, msg=str(e))
            self.manager.disable(p, "挖矿内部错误，离线修炼已停止")
            return
        self.set_status(self.status, now)

    def _do_dig(self, srv, w, p, now: int) -> None:
        """挥锄：复用手动挖矿 handler ``_pile_stones``，不另造产出规则。"""
        if p.map is None or p.map.name not in BIQI_MINE_MAPS \
                or w.map_mine_type(p.map.name) is None:
            self.set_status("当前图不是比奇矿区，无法挖矿", now, force=True)
            return
        if len(p.bag) >= BAG_SIZE:
            self.set_status("背包已满 · 等待补给处理矿石", now, force=True)
            return
        for _ in range(8):
            d = self.mine_dig_dir & 7
            dx, dy = direction_delta(d)
            tx, ty = p.x + dx, p.y + dy
            self.mine_dig_dir = (d + 1) & 7
            if not (0 <= tx < p.map.width and 0 <= ty < p.map.height):
                continue
            p.dir = d
            srv._pile_stones(p, dx, dy)
            self.mine_digs += 1
            self.set_status(f"挖矿 · 已挥锄 {self.mine_digs} 次", now)
            return

    def _mine_defend(self, srv, w, p, now: int) -> bool:
        """只清贴身/挡路怪；远处怪不追，清完立刻回挖矿。"""
        if p.map is None:
            return False
        max_pick = 2 if p.job in (1, 2) else 1
        blocker, best_d = None, 9
        for a in w.nearby(p.map, p.x, p.y, 3):
            if not isinstance(a, Monster) or not a.alive or a.master_id >= 0:
                continue
            d = p.distance_to(a)
            if d <= max_pick or (d <= 3 and a.target_id == p.id):
                if d < best_d:
                    blocker, best_d = a, d
        if blocker is None:
            return False
        if now >= self.mine_defend_until:
            if self.mine_defend_left <= 0:
                if now - self.mine_defend_until < 30_000:
                    return False
                self.mine_defend_left = MINE_DEFEND_MAX
            self.mine_defend_until = now + MINE_DEFEND_WINDOW_MS
            self.manager._log_event(self, p, "mine_defend",
                                    target=blocker.name, targetId=blocker.id,
                                    dist=best_d, map=p.map.name,
                                    remaining=self.remaining)
        if self._action_busy(p, now) or self._step_busy(now):
            return True
        if p.job == 1 and self._mage_fire(srv, w, p, blocker, now):
            self.set_status(f"挖矿 · 清理贴身 {blocker.name}", now, force=True)
            return True
        if p.job == 2 and self._taoist_fire(srv, w, p, blocker, now):
            self.set_status(f"挖矿 · 清理贴身 {blocker.name}", now, force=True)
            return True
        if best_d <= 1 and now - self.last_attack_at >= attack_interval_ms(p.level):
            self.last_attack_at = now
            srv._attack(p.session, {"type": "attack", "targetId": blocker.id})
            self.mine_defend_left -= 1
            if self.mine_defend_left <= 0:
                self.mine_defend_until = now + 30_000   # 清不动就回去挖，别打到底
            self.set_status(f"挖矿 · 清理贴身 {blocker.name}", now, force=True)
            return True
        return False

    def _supply_check_trigger(self, srv, w, p, now: int) -> bool:
        """按节流周期判定是否需要补给。返回 True = 已进入补给或已停机。"""
        if now - self.last_supply_check_at < SUPPLY_CHECK_MS:
            return False
        self.last_supply_check_at = now
        if self.supply_fails and now - self.supply_last_fail_at >= SUPPLY_FAIL_RESET_MS:
            # 稳定打了一段时间（有经验/掉落进展）→ 上次的失败不该一直记账
            self.supply_fails = 0
        if not self._supply_enabled(srv) or now < self.supply_retry_until:
            return False
        why = ""
        if self.mode == AFK_MODE_MINE:
            ores, black = self._mine_bag_counts(w, p)
            if black >= MINE_BLACK_IRON_TRIGGER or ores >= MINE_ORE_TRIGGER:
                why = "矿石处理"
        if not why:
            if len(p.bag) >= BAG_SIZE - SUPPLY_BAG_TRIGGER:
                why = "背包将满"
            elif p.level >= SUPPLY_POTION_MIN_LEVEL:
                # 按「散药 + 未拆药包×6」计：只带包不等于没药（缺散药时
                # _maybe_unbind 会现拆），否则会为拆包反复触发回城。
                hp, mp = count_potions(w, p)
                hp_pack, mp_pack = count_packed_potions(w, p)
                hp, mp = hp + hp_pack, mp + mp_pack
                # 药水不足提前补（用户 2026-11-27，2026-11-29 触发线改挂
                # POTION_KEEP）：喝光才进城太晚——回城路上可能就断药了。
                # 触发线 = 该职业该类药的保留线一半（买货封顶就是保留线，
                # 若沿用旧的时长估计一半会出现「补满仍低于触发线」的每 10s
                # 无限进城死循环——法师红 keep 6 < 旧阈值 12 即中招）。
                # 法/道任一类见底都算（蓝是输出、红是保命）；战士只看红。
                # 触发线 = min(时长目标, keep) // 2：买货封顶就是 min(est,keep)，
                # 触发线必须不高于它，否则短会话（est<keep）补满仍触发 → 死循环。
                hp_keep, mp_keep = player_potion_keep(p)
                est = self._supply_potion_target()
                hp_trig = max(2, min(est, hp_keep) // 2)
                mp_trig = max(2, min(est, mp_keep) // 2)
                if p.job in (1, 2):
                    if hp == 0 or mp == 0 or hp < hp_trig or (mp_keep and mp < mp_trig):
                        why = "药水不足"
                elif hp < hp_trig or (p.job == 0 and mp_keep and mp < mp_trig):
                    # 战士：没学半月/烈火时 mp_keep=0 只看红；学了则蓝也监控
                    # （用户 2026-12-08：挥刀耗蓝，断蓝就退化普攻）。
                    why = "药水不足"
        if not why:
            # 身上的武器/衣服磨到阈值以下也该补给一次（否则只有「背包满/药尽」
            # 才会进城，武器可能一路磨到归零才被人发现）。用更低的 25% 门槛
            # 触发，避免和背包满的常规补给抢节奏。
            #
            # ⚠️ 必须带长冷却：``_supply_maintain`` 做完会 clear ``supply_repaired``，
            # 若补给点没有修理商（如 D011 这类纯猎场），装备永远修不上、
            # ``_gear_needs_supply`` 永远为 True，就会每 10 秒触发一次补给，
            # 退化回 2885 轮空转的老坑。所以失败/做不成都要记一张长冷却。
            if (self._supply_enabled(srv) and now >= self.gear_retry_until
                    and getattr(srv.config, "afk_supply_repair", 1)
                    and self._gear_needs_supply(w, p)):
                why = "装备耐久过低"
        if not why:
            return False
        # 预检可达性：图链路不通是确定性的，别每 10 秒重算一次门序列；
        # 也不直接停机——打怪升级本身还在产出，只是这趟补给不做了。
        town = self._supply_town_map(srv, w, p)
        if p.map is not None and p.map.name != town:
            route = supply_gate_route(w.gates_by_src, p.map.name, town)
            if route is None:
                self.supply_retry_until = now + SUPPLY_LONG_RETRY_MS
                self.set_status(f"当前地图无可达补给点（{why}），继续打怪",
                                now, force=True)
                return True
            if len(route) > SUPPLY_MAX_ROUTE_LEGS:
                # 链路太长（祖玛系列要跨 11 段门才到比奇省）：单程就要
                # 10+ 分钟，来回把整段挂机时间吃光（实测 D505 补给占时 91%、
                # 每杀金币 -95 的净亏损）。这种图宁可「不补给、只打怪」，
                # 等背包满/药尽再说；装备磨损靠 25% 门槛那趟顺路修。
                self.supply_retry_until = now + SUPPLY_LONG_RETRY_MS
                self.set_status(
                    f"补给路线过长（{len(route)} 段门 / {why}），先继续打怪",
                    now, force=True)
                return True
        self._supply_begin(srv, w, p, now, why)
        return True

    def _equipment_needs_repair(self, w, p) -> bool:
        """身上武器/衣服是否低于**修理阈值**（50%，而非进城的 25%）。

        与 ``_gear_needs_supply`` 的区别：那个决定「要不要专门跑一趟补给」，
        用更低的 25% 门槛；这个决定「要不要为腾格子卖一件杂物」，用与
        背包修理一致的 50% 阈值——只要进城后该修，
        就值得卖一件腾位置。
        """
        for slot in SUPPLY_EQUIP_SLOTS:
            if slot >= len(p.equipment):
                continue
            it = p.equipment[slot]
            if it is None:
                continue
            mi = int(it.get("makeIndex", 0))
            if mi in self.supply_repaired:
                continue
            t = w.item_templates.get(int(it.get("index", 0)))
            if t is None:
                continue
            dura = int(it.get("durability", 0) or 0)
            dmax = int(it.get("durabilityMax", 0) or 0)
            if dmax > 0 and dura * 100 < dmax * SUPPLY_REPAIR_DURA_PCT:
                return True
        return False

    def _equipped_dura_low(self, w, p) -> bool:
        """身上武器/衣服是否仍低于 50% 修理线（**不看** supply_repaired 集合）。

        与 ``_equipment_needs_repair`` 的分工：那个回答「本轮还想不想修这件」
        （已尝试过的件要跳过，防同轮反复脱穿）；这个只回答「耐久到底修上去
        没有」，供 ``_supply_finish/_supply_fail`` 收尾记账。刚被
        ``_maint_reclaim`` 标记过的件，耐久没涨就是没涨——下一轮集合清空后
        仍会重选它，若此刻不给 ``gear_retry_until`` 长冷却，长途白跑就会每
        3 分钟重演（§225 破魂复盘的次生风险）。
        """
        for slot in SUPPLY_EQUIP_SLOTS:
            if slot >= len(p.equipment):
                continue
            it = p.equipment[slot]
            if it is None:
                continue
            t = w.item_templates.get(int(it.get("index", 0)))
            if t is None:
                continue
            dura = int(it.get("durability", 0) or 0)
            dmax = int(it.get("durabilityMax", 0) or 0)
            if dmax > 0 and dura * 100 < dmax * SUPPLY_REPAIR_DURA_PCT:
                return True
        return False

    def _gear_needs_supply(self, w, p) -> bool:
        """身上武器/衣服是否已磨到需要专门跑一趟补给的程度。

        与背包修理（50% 阈值）不同：这里只看身上
        两个主力槽，且用更低的 ``SUPPLY_EQUIP_TRIGGER_PCT``——进城是笔开销
        （跨图来回 3~8 分钟），只有磨得够狠才值得专门跑。同一个 makeIndex
        修过就跳过（``supply_repaired``），避免修完立刻又触发。
        """
        for slot in SUPPLY_EQUIP_SLOTS:
            if slot >= len(p.equipment):
                continue
            it = p.equipment[slot]
            if it is None:
                continue
            mi = int(it.get("makeIndex", 0))
            if mi in self.supply_repaired:
                continue
            t = w.item_templates.get(int(it.get("index", 0)))
            if t is None:
                continue
            dura = int(it.get("durability", 0) or 0)
            dmax = int(it.get("durabilityMax", 0) or 0)
            if dmax > 0 and dura * 100 < dmax * SUPPLY_EQUIP_TRIGGER_PCT:
                return True
        return False

    def _safe_anchor(self, w, p, x: int, y: int) -> tuple[int, int]:
        """锚点避开门格邻域：回锚点时若落脚贴着双向门，A* 最短路会穿过门格
        被传送到别的图，又被回程门弹回来——实测图3(666,282) 贴 3↔0155
        双向门，2 小时里 90% 时间在图3↔0155 横跳。这里就近找一个离所有
        传送门 ≥3 格的可走空格作为真实落脚点。
        """
        gm = p.map
        if gm is None:
            return x, y
        gates = getattr(w, "gates_by_src", {}).get(gm.name, ())
        gate_cells = [(g.src_x, g.src_y) for g in gates]
        if not gate_cells:
            return x, y

        def dist_to_gate(ax: int, ay: int) -> int:
            return min(max(abs(ax - gx), abs(ay - gy)) for gx, gy in gate_cells)

        if dist_to_gate(x, y) >= 3:
            return x, y
        # 半径 2~5 环内找离门 ≥3 的可走空格，优先近的
        for radius in range(2, 6):
            best, best_d = None, 1 << 30
            for dx in range(-radius, radius + 1):
                for dy in range(-radius, radius + 1):
                    if max(abs(dx), abs(dy)) != radius:
                        continue
                    nx, ny = x + dx, y + dy
                    if not gm.inside(nx, ny) or not gm.can_walk(nx, ny) \
                            or gm.occupied(nx, ny):
                        continue
                    gd = dist_to_gate(nx, ny)
                    if gd < 3:
                        continue
                    d = max(abs(dx), abs(dy))
                    if d < best_d:
                        best, best_d = (nx, ny), d
            if best is not None:
                return best
        return x, y      # 实在没有安全格，保留原位

    def _supply_begin(self, srv, w, p, now: int, why: str) -> None:
        self.supply_reason = why
        # 本轮要不要「为修装备跑远路」开局定死（§225 破魂复盘）：身上武器/
        # 衣服低于 50% 修理线、且不在 gear 长冷却里 → 即使人在锚点图，也按
        # 专程进城的距离预算找商人。轮中途不再翻转，避免「修好了→预算缩回
        # 40 格→回程/卖货找不到商人」的摇摆。
        self.supply_gear_trip = (now >= self.gear_retry_until
                                 and self._equipment_needs_repair(w, p))
        self.supply_state = SUPPLY_GOTO_TOWN
        self.supply_since = now
        self.supply_route = []
        self.supply_leg_try = 0
        self.supply_defend_since = 0
        self.supply_defend_until = 0
        self.supply_defend_windows = 0
        # §296 P2-7：补给城**开局冻结**。子图（0151/0154/0105…）零药商，
        # 在里面重算 `_supply_town_map` 会回落到 home_map/config，把人从
        # 盟重子图拉去比奇（0151→0 要 3 段门）。
        self.supply_town_frozen = self._supply_town_map(srv, w, p)
        self.maint_dest = ""
        self.maint_crossed = False
        self.supply_cross_gave_up = False
        # 卖不掉的物品（太远/没人收）在同图跨补给周期保留黑名单，别每轮重试；
        # 换图后商人变了才清空。
        # 回程目标图口径（§297：只认图，不认精确坐标）：优先猎场 target_map。
        # 出发地若已漂到外图（§296 燕赤霞：紧急喝卷进盟重后锚点全记盟重，
        # 整轮在补给城打怪+527 次丢弃），回出发地等于把漂移固化。
        # anchor_x/y 现在只作日志/面板记录，GOTO_ANCHOR 到图即收工。
        cur_map = p.map.name if p.map else ""
        new_map = cur_map
        if self.target_map and cur_map != self.target_map:
            gm = w.get_or_load_map(self.target_map)
            if gm is not None:
                new_map = self.target_map
        if new_map != getattr(self, "anchor_map", ""):
            self.supply_unsellable.clear()
        self.supply_npc_id = 0
        self.supply_return_tries = 0
        self.supply_scroll_used = False    # 本轮补给用没用过回城卷（只用一次）
        self.supply_scroll_bought = False  # 本轮是否已补买回城卷
        self.supply_amulet_bought = False  # 本轮是否已补买护身符
        self.supply_amulet_try = 0
        self.supply_scroll_try = 0
        self.anchor_map = new_map
        if new_map == self.target_map and cur_map != new_map:
            # 锚点设在猎场怪堆旁（人此刻不在猎场，只能预置落点；
            # _supply_tick 的 GOTO_ANCHOR 按图号放行、到图后再走近坐标）
            gm = w.get_or_load_map(new_map)
            self.anchor_x, self.anchor_y = (hunting_landing(w, gm)
                                            if gm is not None else (p.x, p.y))
        else:
            self.anchor_x, self.anchor_y = self._safe_anchor(w, p, p.x, p.y)
        self.log_supplies += 1
        self.manager._log_event(self, p, "supply_begin", why=why,
                                seq=self.log_supplies,
                                map=self.anchor_map,
                                anchor=[self.anchor_x, self.anchor_y],
                                gold=p.gold, bag=len(p.bag),
                                hp=p.hp, maxHp=p.max_hp,
                                fails=self.supply_fails,
                                remaining=self.remaining)
        self.set_status(f"补给开始 · {why} · 记忆锚点 {self.anchor_map}", now, force=True)

    # ---- 补给状态机骨架 -------------------------------------------------

    def _supply_tick_frame(self, srv, w, p, cfg, now: int) -> None:
        """补给期间仍做装备维护与生存（喝药/道士治愈），战斗循环由状态机接管。

        2026-12-09 测试1 D601 复盘（§280）：补给买回来的常是「金创药(大)包」，
        散药却已喝光——本帧原来不跑 ``_maybe_unbind``，角色就抱着 18 瓶血
        在回锚点路上血线 9% 裸奔连死两次。缺药时先拆包再判生存。
        """
        try:
            self._ensure_equipment(srv, w, p, now)
            self._maybe_unbind(srv, w, p, now)
            self._survive(srv, w, p, cfg, now)
            if self.active:
                self._supply_tick(srv, w, p, now)
        except Exception as e:
            print(f"[afk] {p.name} 补给异常: {type(e).__name__}: {e}")
            self.manager.disable(p, "补给状态机内部错误，离线修炼已停止")
            return
        if self.active:
            self.set_status(self.status, now)

    def _supply_tick(self, srv, w, p, now: int) -> None:
        if now - self.supply_since > SUPPLY_STATE_TIMEOUT_MS:
            self._supply_fail(srv, w, p, now, f"状态 {self.supply_state} 超时")
            return
        # 赶路被围：仅在跨图赶路（goto_town/goto_anchor）时清挡路怪。
        # 绝不能在 sell/buy 阶段用——那是城内找商人，若寻路一时受阻，
        # _defend_blocker 会盯住一只打不死的怪每 tick return，实测卡死 20 分钟。
        if self.supply_state in (SUPPLY_GOTO_TOWN, SUPPLY_GOTO_ANCHOR,
                                 SUPPLY_MAINT_TRAVEL, SUPPLY_MAINT_RETURN):
            if self.supply_leg_try > 0:
                if ((not self.supply_defend_since
                     or now - self.supply_defend_since < 15_000)
                        and self._defend_blocker(srv, w, p, now)):
                    if not self.supply_defend_since:
                        self.supply_defend_since = now
                    return
            elif self._defend_under_attack(srv, w, p, now):
                # §296 P1-5（用户 2026-12-10「进门就要立刻开打」）：进图落点
                # 已改怪堆中心，回锚点/进城的路上必然迎面撞上怪。旧口径只在
                # 「寻路已经失败」时才还手，等于先站着挨打直到 A* 算不出路。
                # 现在被怪盯上（挨打）就清，但窗口有上界，见该方法。
                return
        if self.supply_leg_try == 0:
            self.supply_defend_since = 0     # 寻路恢复：重置清怪窗口
        town = self.supply_town_frozen or self._supply_town_map(srv, w, p)
        if self.supply_state == SUPPLY_GOTO_TOWN:
            if self._supply_try_town_scroll(srv, w, p, now, town):
                return
            if self._supply_cross_map(srv, w, p, now, town):
                self.supply_state = SUPPLY_SELL
                self.supply_since = now
                # 不清 unsellable：卖不掉的东西同图跨周期保持黑名单，
                # 否则每轮补给都对同一批杂物重复跑远路找商人。
                self.set_status("补给 · 已到补给城，清理背包", now, force=True)
        elif self.supply_state == SUPPLY_SELL:
            self._supply_sell(srv, w, p, now)
        elif self.supply_state == SUPPLY_BUY:
            self._supply_buy(srv, w, p, now)
        elif self.supply_state == SUPPLY_GOTO_ANCHOR:
            # §297（用户拍板）：回到**猎场图**即结束补给，不再精确走回触发
            # 时的坐标。旧口径把 anchor 记成「上次打怪的角落」，买完药要从
            # 城门徒步几百格回那个点——线上 8 轮补给实测占单轮 74%~96%，
            # 回程经验只有正常修炼的 1/5~1/10。进图后交给下一拍正常战斗
            # 从落点就近寻怪，边走边打；万一贴门被 A* 弹回上一张图，
            # _relocate_off_hunting_ground 会把人送回猎场怪堆兜底。
            if self._supply_cross_map(srv, w, p, now, self.anchor_map):
                self._supply_land_in_hunting_ground(w, p, now)
                self._supply_finish(srv, w, p, now)
        elif self.supply_state == SUPPLY_MAINT_TRAVEL:
            # §296 P2-7：去子图修这件。走不通不判整轮失败（soft），直接放弃
            # 跨门、原地回补给城买药。
            if self._supply_cross_map(srv, w, p, now, self.maint_dest,
                                      soft=True):
                # 子图落点紧贴回程门 1 格（0151 落点 (6,22) / 门 (6,23)），
                # 先挪开门格邻域再找商人，否则 A* 可能穿门弹回补给城。
                sx, sy = self._safe_anchor(w, p, p.x, p.y)
                if (sx, sy) != (p.x, p.y) and self._step_to(
                        srv, w, p, sx, sy, ("maint_settle", 0),
                        "补给 · 离开门格", now):
                    return
                self.supply_state = SUPPLY_SELL
                self.supply_since = now
                self.supply_leg_try = 0
                self.set_status("补给 · 已进子图，修理装备", now, force=True)
            elif self.supply_cross_gave_up:
                self._abandon_cross_repair(srv, w, p, now, "跨门走不通")
        elif self.supply_state == SUPPLY_MAINT_RETURN:
            # 修完必须回**冻结的**补给城再买药：子图零货源，在里面 BUY 会
            # 静默零采购（探针实测 0151/0154/0105 散药/药包/回城卷全为 0）。
            if self._supply_cross_map(srv, w, p, now, town, soft=True):
                self.supply_state = SUPPLY_BUY
                self.supply_since = now
                self.supply_npc_id = 0
                self.supply_leg_try = 0
                self.set_status("补给 · 已回补给城，采购药水", now, force=True)
            elif self.supply_cross_gave_up:
                self._supply_fail(srv, w, p, now, "跨门修理后回不了补给城")

    def _abandon_cross_repair(self, srv, w, p, now: int, why: str) -> None:
        """跨门修理走不通：放弃本轮跨门，回补给城继续买药。

        不记 ``supply_fails``（否则修不成一件装备就能把整轮挂机停掉），
        改用 ``gear_retry_until`` 长冷却，避免每轮补给都重跑一次门链。
        """
        self.maint_dest = ""
        self.maint_crossed = True
        self.gear_retry_until = now + SUPPLY_LONG_RETRY_MS
        self.supply_state = SUPPLY_MAINT_RETURN
        self.supply_since = now
        self.supply_route = []
        self.supply_leg_try = 0
        self.manager._log_event(self, p, "cross_repair_giveup", why=why,
                                map=p.map.name if p.map else "",
                                remaining=self.remaining)
        self.set_status(f"补给 · 跨门修理放弃（{why}），回城买药", now, force=True)

    def _defend_under_attack(self, srv, w, p, now: int) -> bool:
        """赶路途中**被怪盯上**（挨打）就还手清掉，返回 True = 本 tick 已占用。

        §296 P1-5（用户 2026-12-10）：进图落点改怪堆中心后，回锚点/进城的
        路上必然撞怪。旧口径要等「寻路失败」才出手，等于先站着挨打。这里
        放宽成「被攻击即清」，但保留三条上界，防止把补给拖成清怪专场：

        * 只在 ``supply_leg_try == 0``（路还走得通）时启用——寻路已失败时
          仍走原来的 ``_defend_blocker`` 15 秒窗口；
        * 单次还手窗口 ``SUPPLY_DEFEND_WINDOW_MS``，到点强制赶路；
        * 每轮补给最多 ``SUPPLY_DEFEND_MAX_WINDOWS`` 个窗口，窗口之间留
          ``SUPPLY_DEFEND_COOLDOWN_MS`` 冷却——遇到打不死的怪也不会无限清。
        """
        if p.map is None:
            return False
        if now >= self.supply_defend_until:
            if self.supply_defend_windows >= SUPPLY_DEFEND_MAX_WINDOWS:
                return False
            if self.supply_defend_until and now - self.supply_defend_until < SUPPLY_DEFEND_COOLDOWN_MS:
                return False
            if not any(isinstance(a, Monster) and a.alive and a.master_id < 0
                       and a.target_id == p.id
                       for a in w.nearby(p.map, p.x, p.y, 3)):
                return False        # 没被盯上：不打断赶路
            self.supply_defend_until = now + SUPPLY_DEFEND_WINDOW_MS
            self.supply_defend_windows += 1
            self.manager._log_event(
                self, p, "supply_defend", state=self.supply_state,
                window=self.supply_defend_windows,
                map=p.map.name, hp=p.hp, maxHp=p.max_hp,
                remaining=self.remaining)
        return self._defend_blocker(srv, w, p, now, only_attackers=True)

    def _defend_blocker(self, srv, w, p, now: int,
                        only_attackers: bool = False) -> bool:
        """补给赶路被怪贴身堵住时先清掉一只，返回 True = 本 tick 已占用。

        背景：补给状态不主动打怪，玩家站着不动会被怪围成一圈——A* 的八个
        邻格全被 ``occupied`` 占住时连部分路径都算不出来，于是
        ``_step_to`` 立刻返回 False，四拍就计一次「门无法抵达」，两次补给
        失败直接停机（模拟里 20~30 分钟必现）。这里只在「寻路已经失败过」
        时出手，不把赶路变成清怪，节奏仍然快。

        ``only_attackers=True``（§296 P1-5）：只清**已经锁定我**的怪，不
        因为路过怪堆就停下来打——那是战斗循环的活，不是补给赶路的活。
        """
        if p.map is None:
            return False
        blocker, best_d = None, 9
        # 远程职业（法师/道士）可清 2 格走廊怪（2026-12-07 D411 复盘：矿区
        # 走廊堵路怪常在 2 格外，1 格判据清不到，4 拍弃段）；近战仍只清贴身。
        max_pick = 2 if p.job in (1, 2) else 1
        for a in w.nearby(p.map, p.x, p.y, 2):
            if not isinstance(a, Monster) or not a.alive or a.master_id >= 0:
                continue
            d = p.distance_to(a)
            hit = (a.target_id == p.id if only_attackers
                   else (d <= max_pick or a.target_id == p.id))
            if hit and d < best_d:
                blocker, best_d = a, d
        if blocker is None:
            return False
        if self._action_busy(p, now) or self._step_busy(now):
            return True
        if p.job == 1 and self._mage_fire(srv, w, p, blocker, now):
            return True
        if p.job == 2 and self._taoist_fire(srv, w, p, blocker, now):
            return True
        if best_d <= 1 and now - self.last_attack_at >= attack_interval_ms(p.level):
            self.last_attack_at = now
            srv._attack(p.session, {"type": "attack", "targetId": blocker.id})
            self.set_status(f"补给 · 清理挡路 {blocker.name}", now)
            return True
        return False

    def _supply_land_in_hunting_ground(self, w, p, now: int) -> None:
        """§298 P2：补给回程进图后，别在门点空旷处开局。

        门链落点是 MapInfo 的门位（D601 (207,236)），实测 2/5 次 rest 与
        「进门后原地无怪」重合。若落点距最近活怪 >25 格（切比雪夫），
        就地换到怪堆中心——复用 remote_start 的 hunting_landing（已避开
        门格邻域），不跨图、不重置该图的 mon_spawned，不会整图重刷。
        """
        gm = w.get_or_load_map(self.anchor_map)
        if gm is None or p.map is None or p.map.name != gm.name:
            return
        mons = [a for a in gm.actors.values()
                if isinstance(a, Monster) and a.alive and a.master_id < 0]
        nearest = min((max(abs(a.x - p.x), abs(a.y - p.y)) for a in mons),
                      default=10 ** 6)
        if nearest <= 25:
            return                    # 门点附近就有怪：不折腾，直接开打
        x, y = hunting_landing(w, gm)
        if (x, y) == (p.x, p.y):
            return
        old = (p.x, p.y)
        w.change_map(p, gm.name, x, y)
        self.path.clear()
        self.path_key = ()
        self.plan = None
        self.target_id = self.loot_id = 0
        self.unreachable.clear()
        self.chase_target_id = self.chase_since = self.chase_start_dist = 0
        self.last_progress_at = now   # 传送本身算进展，防立刻被熔断
        self.anchor_x, self.anchor_y = x, y
        self.manager._log_event(self, p, "supply_landing", to=gm.name,
                                at=[x, y], fromAt=list(old), nearest=nearest,
                                reason="落点离刷怪点超过25格")

    # ---- 跨图导航 -------------------------------------------------------
    def _supply_cross_map(self, srv, w, p, now: int, dest_map: str,
                          soft: bool = False) -> bool:
        """沿门链路逐段走到 dest_map。返回 True = 已在目标图；
        False = 仍在途中（致命失败已在内部熔断/计失败）。

        ``soft=True``（§296 P2-7 跨门修理专用）：走不通时**不**把整轮补给
        判失败（``_supply_fail`` 会累计 ``supply_fails``、达上限直接停挂），
        只返回 False 并置 ``supply_cross_gave_up=True``，由调用方把该件记进
        ``supply_repaired`` 后继续买药。
        """
        self.supply_cross_gave_up = False
        if p.map is None:
            if not soft:
                self._supply_fail(srv, w, p, now, "角色无地图状态")
            else:
                self.supply_cross_gave_up = True
            return False
        if p.map.name == dest_map:
            self.supply_route = []
            self.supply_leg_try = 0
            return True
        if not self.supply_route:
            route = supply_gate_route(w.gates_by_src, p.map.name, dest_map)
            if route is None:
                if not soft:
                    self._supply_fail(srv, w, p, now,
                                      f"{p.map.name} → {dest_map} 无门链路")
                else:
                    self.supply_cross_gave_up = True
                return False
            self.supply_route = route
            self.supply_leg_try = 0
            self.set_status(f"补给 · 规划路线 {p.map.name}→{dest_map}"
                            f"（{len(route)} 段门）", now, force=True)
        while self.supply_route:
            leg = self.supply_route[0]
            if p.map.name == leg[0]:
                break
            if p.map.name == leg[3]:
                self.supply_route.pop(0)      # 已踩门换图：这一段完成
                self.supply_leg_try = 0
                self.supply_since = now       # 超时按「每段门」算，不是整趟补给
                continue
            # 位置漂移（死亡复活等）：丢弃旧路线，下一 tick 从当前位置重算
            self.supply_route = []
            return False
        if not self.supply_route:
            return True
        leg = self.supply_route[0]
        gx, gy = leg[1], leg[2]
        if (p.x, p.y) == (gx, gy):
            return False                      # 已踩上门，等换图短锁落地
        if self._step_to(srv, w, p, gx, gy, ("supply", id(leg)),
                         "补给 · 前往门点", now, exact=True):
            self.supply_leg_try = 0
        else:
            # 门坐标固定，黑名单没意义：清掉允许重试（可能只是怪挡路）
            self.supply_leg_try += 1
            self.unreachable.pop(id(leg), None)
            if self.supply_leg_try >= SUPPLY_LEG_RETRY:
                if not soft:
                    self._supply_fail(srv, w, p, now,
                                      f"补给门 {leg[0]}({gx},{gy}) 无法抵达")
                else:
                    self.supply_cross_gave_up = True
                return False
        return False

    # ---- 跨门修理（§296 P2-7）------------------------------------------

    def _repair_submap_for(self, srv, w, p, it, tpl) -> str:
        """本图没人能修这件时，在 SUPPLY_MAINT_MAX_LEGS 段门内找能修它的子图。

        用户 2026-12-10 指正「盟重省的修理商人在子图里，要进门」；取证
        （2026-12-11）确认：
        * 盟重 3 本图靠**宽松回退**（``srv._repair_allowed`` + 空 item_types）
          的悦来客栈老板其实什么都能修，线上已实测修成；
        * 真正必须跨门的是**比奇 0 的首饰**（19~26）：本图 5 家严格修理商
          都不经营首饰，宽松回退又因为「本图有严格商人」而不生效 →
          只能进 0105/0141 杂货店（各 1 段门）。
        * 燕赤霞 39 次「本图无商人能修这件」其实是**距离预算 40 格**不够
          （``_supply_npc_max_dist``），不是本图没有——那一类由猎场忠诚
          （锚点回猎场 → 补给必进城 → 预算 1200）解决，不该触发跨门。

        只认**严格**修理商（``npc_really_repairs``）：宽松回退会让任何
        ``item_types`` 为空的店铺都「能修」，跨门判定就永远不触发。
        """
        if p.map is None or self.maint_crossed or tpl is None:
            return ""
        src = p.map.name
        gates_by_src = getattr(w, "gates_by_src", {})
        npcs_by_map = getattr(w, "npcs_by_map", {})
        # 候选：门图里 dst 出现的图，按段数升序（少的优先）
        seen, best = {src}, ""
        frontier = [src]
        for _depth in range(SUPPLY_MAINT_MAX_LEGS):
            nxt = []
            for m in frontier:
                for g in gates_by_src.get(m, ()):
                    dst = g.dst_map
                    if dst in seen:
                        continue
                    seen.add(dst)
                    nxt.append(dst)
            frontier = nxt
            for cand in nxt:
                route = supply_gate_route(gates_by_src, src, cand)
                if route is None or len(route) > SUPPLY_MAINT_MAX_LEGS:
                    continue
                for npc in npcs_by_map.get(cand, ()):
                    if not getattr(npc, "merchant", False):
                        continue
                    if not self._npc_really_repairs(npc):
                        continue
                    try:
                        if srv._repair_price(npc, tpl, it, "repair") < 0:
                            continue      # 这家店不经营这类货
                    except AttributeError:
                        pass
                    return cand       # 段数已按层升序：先命中即最短
        return best

    def _try_cross_repair(self, srv, w, p, it, tpl, now: int) -> bool:
        """本图没人能修这件 → 切到「跨门修理」。返回 True = 本 tick 已占用。

        前置条件（缺一不可）：
        * ``maint_stage == ""``——身上装备的脱/穿流程没在跑（装备还穿着，
          跨门途中不会裸装）；
        * 本图**确实没有**能修它的商人（``_map_can_repair``），不是距离
          预算不够；
        * 本轮还没跨过门（``maint_crossed``），不把一次补给变成远征。

        走不通时由 ``_supply_tick`` 的 soft 跨图收尾（``_abandon_cross_repair``
        走 ``gear_retry_until`` 长冷却），不把整轮补给判失败。
        """
        if self.maint_stage or self.maint_crossed:
            return False
        if self._map_can_repair(srv, w, p, it, tpl):
            return False        # 本图有，只是太远：不该跨门
        dest = self._repair_submap_for(srv, w, p, it, tpl)
        if not dest:
            return False
        self.maint_dest = dest
        self.maint_crossed = True
        self.supply_state = SUPPLY_MAINT_TRAVEL
        self.supply_since = now
        self.supply_route = []
        self.supply_leg_try = 0
        self.supply_npc_id = 0
        self.manager._log_event(
            self, p, "cross_repair", dest=dest,
            item=getattr(tpl, "name", "?"), mi=int(it.get("makeIndex", 0)),
            map=p.map.name if p.map else "", remaining=self.remaining)
        self.set_status(f"补给 · 本图修不了，进门去 {dest} 修理", now, force=True)
        return True

    def _ensure_equipment(self, srv, w, p, now: int) -> None:
        """覆盖父类：修理流程占用该槽时不要「自动补装」把它塞回背包去。

        父类 ``AutoPilot._ensure_equipment``（autopilot.py:584）见到空武器槽
        就无条件从背包挑一把穿上。而「脱下→修→穿回」流程中该槽**必然**是空的
        （装备正躺在背包里等着修），于是父类每 1 秒就把待修的武器穿回去，
        修理流程被反复打断 —— 实测（2026-11-24）一次脱穿后 repair 从未执行，
        装备持久照样单调下降。这里把该槽让给修理流程。
        """
        if self.maint_stage:
            slot = self.maint_slot
            if 0 <= slot < len(p.equipment) and p.equipment[slot] is None:
                # 该槽归修理流程所有：不做自动补装，也不重复扣检查节流
                return
        # ⚠️ 必须显式写 AutoPilot._ensure_equipment：OfflinePilot 是 slots
        # dataclass 子类，Python 3.10~3.12 不修正零参数 super() 的 __class__
        # cell，会抛「super(type, obj): obj must be an instance or subtype of type」
        AutoPilot._ensure_equipment(self, srv, w, p, now)

    def _wrong_potion_to_sell(self, w, p):
        """过剩药水清理（用户 2026-11-27 设立，2026-11-29 扩到三职业全类）：
        挑一件超出 ``POTION_KEEP`` 保留线的药水去卖，返回 (item, tpl) 或 None。

        * **战士**（job 0）：红药留 20，打怪爆多了也照样清——旧口径红药
          完全不动，战士捡一堆小蓝+爆的红照样满包捡不了装备。蓝药保留线
          0 → 全卖（不耗蓝）；会了半月/烈火后提到 6（player_potion_keep，
          用户 2026-12-08）。
        * **法师**（job 1）：红药超 6 瓶、蓝药超 18 瓶的部分逐瓶卖。
        * **道士**（job 2）：红蓝各超 10 瓶的部分卖。

        同类先卖**弱药**（回复量小的），把强药留在身上。只在补给卖货
        阶段调用（人在商人旁/进城路上），一次选一件，配合 SUPPLY_ACT_MS
        节拍逐瓶走协议，与卖杂物同一套寻路/交易链路。买药目标与触发线
        引用同一张表（见 _supply_buy / _supply_check_trigger），卖到 keep
        线、买到 keep 线，不会同趟先卖后买亏差价。
        """
        exc = pick_excess_potion(w, p, skip_mi=self.supply_unsellable)
        return exc

    def _supply_store(self, srv, w, p, now: int) -> bool:
        """§296 P2-8：把「货架买不到」的稀有装备存进仓库。True=本 tick 已占用。

        用户 2026-12-10 拍板（测试1「出售重盔甲(男)+4475」吓人）：
        * 商店货架**有售**的装备 → 照卖（爆件只是复制品，折金不心疼）；
        * 货架**没有**的稀有掉落 → 优先**存仓库**；
        * 仓库满（39 格，与 handlers_social.py:302 同口径）或本图没有仓库
          → **保留**，不卖也不丢（绝不进 ``supply_unsellable``，否则满包
          清理会把 price≤100 的那件当垃圾丢掉）。

        服务端入口 ``srv._storage_store``（handlers_social.py:292-312）：只
        校验同图 + 切比雪夫距离 <15，**不校验** NPC 有没有 @storage 段、也
        不要求先开仓窗；存满时回「仓库已满」且物品留在背包。所以这里自己
        判满、判距离、判成功（物品已离开背包并出现在 ``p.storage``）。
        """
        if p.map is None or now < self.supply_store_block_until:
            return False
        cands = []
        for it in p.bag:
            mi = int(it.get("makeIndex", 0))
            if mi in self.supply_store_skipped:
                continue
            t = w.item_templates.get(int(it.get("index", 0)))
            # §AFK-MINING：黑铁矿是本服定制的「只存不卖」产物，
            # 与稀有装备共用同一条仓库链路；仓满/无仓时原样留在背包。
            if is_black_iron(t) or is_rare_equip(w, t):
                cands.append((mi, it, t))
        if not cands:
            return False            # 没有稀有货：交回卖货链路
        npc = warehouse_npc_on_map(w, p.map.name, p.x, p.y)
        if npc is None or npc.map is not p.map:
            return False            # 本图没有仓库：保留，不卖不丢
        if max(abs(p.x - npc.x), abs(p.y - npc.y)) > self._supply_npc_max_dist(p):
            return False            # 仓库太远：不值得为存货横穿地图（补给占时优先）
        if max(abs(p.x - npc.x), abs(p.y - npc.y)) > 12:
            if self._step_to(srv, w, p, npc.x, npc.y, ("supply_npc", npc.id),
                             f"补给 · 前往{npc.name}存货", now):
                self.supply_leg_try = 0
            else:
                self.supply_leg_try += 1
                self.unreachable.pop(npc.id, None)
                if self.supply_leg_try >= SUPPLY_LEG_RETRY:
                    # 走不到仓库：整批标记跳过，别每轮补给都白跑一趟
                    for mi, _it, _t in cands:
                        self.supply_store_skipped.add(mi)
                    self.supply_leg_try = 0
                    self.unreachable.pop(npc.id, None)
            return True
        storage = getattr(p, "storage", None)
        if storage is None:
            return False
        if len(storage) >= STORAGE_CAP:
            # 仓满：保留不卖不丢；冷却期内不再为存货跑路（防「背包将满→
            # 进城→存不下→回来→又满」每 10 秒一轮的死循环）
            for mi, _it, _t in cands:
                self.supply_store_skipped.add(mi)
            self.supply_store_block_until = now + SUPPLY_STORE_RETRY_MS
            self.manager._log_event(self, p, "store_full", storage=len(storage),
                                    kept=len(cands), map=p.map.name,
                                    remaining=self.remaining)
            self.set_status("补给 · 仓库已满，稀有装备保留在背包", now, force=True)
            return False
        if now - self.supply_last_act_at < SUPPLY_ACT_MS:
            return True
        mi, it, t = cands[0]
        before = len(storage)
        self.supply_last_act_at = now
        self.supply_npc_id = npc.id
        srv._storage_store(p.session, {"type": "storageStore",
                                       "npcId": npc.id, "makeIndex": mi})
        after = getattr(p, "storage", ())
        ok = (len(after) > before and p.bag_item(mi) is None
              and any(int(x.get("makeIndex", 0)) == mi for x in after))
        if not ok:
            self.supply_store_skipped.add(mi)     # 本轮不再重试这件
        self.manager._log_event(self, p, "item_store", ok=ok,
                                item=getattr(t, "name", "?"), mi=mi,
                                npc=getattr(npc, "name", ""),
                                storage=len(after), bag=len(p.bag))
        return True

    def _supply_sell(self, srv, w, p, now: int) -> None:
        """逐个卖掉肉（StdMode 40）与杂物；卖空转买药。

        杂物口径分两档（用户 2026-11-27「自动清背包」）：

        * **专程进城**（p.map != anchor_map）：背包里的非物资**全卖**——
          反正几百格都走了，金币保值，卖掉只是换个口袋。否则高价货
          （布衣 400 等）永远躺在背包，满包后拾取停摆（实测 13 件布衣
          全程占格）。
        * **就地顺手卖**（锚点图）：维持旧口径 price≤100，不为高价货
          绕远（补给占时是挂机头号敌人，实测曾占 74%）。

        药(StdMode 0) 的处置走过剩药水清理（用户 2026-11-27 设立，
        2026-11-29 扩到三职业）：各类药超出 ``POTION_KEEP`` 保留线的部分
        逐瓶卖（弱药先出手），keep 线内保住——战士蓝 keep=0（没学半月/烈火）
        等于全卖，学了则 keep=6（用户 2026-12-08）。
        卷轴(3)/符(25) 是补给物资，**只有回城卷例外**（用户 2026-11-29）：
        超过 ``TOWN_SCROLL_KEEP``（4 张）的多余回城卷照卖，4 张及以内一张
        不动。这与「不足 2 张才补买」的 ``_supply_buy_town_scroll`` 是两条
        独立规则——清包只压上限，补券只兜下限，互不混淆。
        """
        # 已经脱下的装备必须**优先**修完穿回：这时它躺在背包里，若继续走卖货
        # 循环，最坏会被当杂物卖掉（备用武器 price 可能 ≤ 阈值）。所以流程
        # 一旦开始就独占，直到 _maint_reset。
        if self.maint_stage:
            self._supply_maintain_equipped(srv, w, p, now)
            return
        # §296 P2-8：稀有装备先存仓库（用户 2026-12-10 测试1「重盔甲+4475」
        # 拍板）——货架上买得到的装备照卖，买不到的掉落货存仓，仓满则保留。
        if self._supply_store(srv, w, p, now):
            return
        # 专程进城 → 全清口径；锚点图就地 → 低价口径。
        # §225：装备低于修理线的长途轮（supply_gear_trip）等同专程进城——
        # 都已经走几百格了，多卖几件只是换口袋，别再用 100 金币阈值卡死。
        in_town = ((p.map is not None and self.anchor_map
                    and p.map.name != self.anchor_map)
                   or self.supply_gear_trip)
        # ---- 错药清理（优先于杂物）：选一件该卖的药 ----
        wrong = self._wrong_potion_to_sell(w, p)
        if wrong is not None:
            cand, cand_t = wrong
            npc = self._supply_sell_npc(srv, w, p, cand_t, cand)
            if npc is None:
                self.supply_unsellable.add(int(cand.get("makeIndex", 0)))
                return
            self.supply_npc_id = npc.id
            if max(abs(p.x - npc.x), abs(p.y - npc.y)) > 12:
                if self._step_to(srv, w, p, npc.x, npc.y, ("supply_npc", npc.id),
                                 f"补给 · 前往{npc.name}", now):
                    self.supply_leg_try = 0
                else:
                    self.supply_leg_try += 1
                    self.unreachable.pop(npc.id, None)
                    if self.supply_leg_try >= SUPPLY_LEG_RETRY:
                        self._supply_fail(srv, w, p, now,
                                          f"无法走近商人 {npc.name}")
                return
            if now - self.supply_last_act_at < SUPPLY_ACT_MS:
                return
            self.supply_last_act_at = now
            gold_before = int(getattr(p, "gold", 0) or 0)
            srv._sell_item(p.session, {"type": "sellItem", "npcId": npc.id,
                                       "makeIndex": int(cand.get("makeIndex", 0))})
            # 卖货进账必须留痕（用户 2026-12-09：熊二「钱花完了」复盘——
            # potion_buy 有 cost、卖出却只有事后余额，收支对不上账）。
            self.manager._log_event(self, p, "item_sell",
                                    item=getattr(cand_t, "name", "?") if cand_t else "?",
                                    npc=getattr(npc, "name", ""),
                                    income=int(getattr(p, "gold", 0) or 0) - gold_before,
                                    gold=int(getattr(p, "gold", 0) or 0),
                                    why="wrong_potion")
            return
        cand = cand_t = None
        # 多余回城卷：与错药同优先级先出手，只有 >4 张才列候选。
        for it in excess_town_scroll_cands(w, p):
            mi = int(it.get("makeIndex", 0))
            if mi in self.supply_unsellable:
                continue
            cand, cand_t = it, w.item_templates.get(int(it.get("index", 0)))
            break
        for it in (p.bag if cand is None else ()):
            t = w.item_templates.get(int(it.get("index", 0)))
            if t is None:
                continue
            mi = int(it.get("makeIndex", 0))
            if mi in self.supply_unsellable:
                continue
            if is_black_iron(t):
                continue          # §AFK-MINING：黑铁矿只存仓，绝不卖店折金
            if is_rare_equip(w, t):
                continue          # §296 P2-8：货架买不到的装备只存仓/保留，绝不折金
            if t.stdMode == 40 or is_dig_junk(t) or (
                    t.stdMode == 4 and may_sell_book(w, p, t)) or (
                    t.stdMode not in (0, 3, 25, 4, 41, PACK_STD_MODE)
                    and (in_town or t.price <= SUPPLY_SELL_MAX_PRICE)):
                # 药包(31) 与散药(0) 同级保护（用户 2026-12-10 叶奈法复盘）：
                # 旧名单漏了 31，「专程进城全清」把刚买的魔法药(大)包当杂物
                # 卖掉——每包 3608 买入 1804 卖出，12 轮补给白扔 2.1 万金。
                # 过剩药只走 excess_potion_cands（散药口径），药包永不进池。
                # 技能书(4)：2026-12-09 三档口径——一档(陈家铺子 7 本)全清、
                # 二档(流浪学者独有 15 本)留一(仓库有同名则全清)、三档全留；
                # 命运之书(41) 走下面的 stdMode 排除，永不卖。
                cand, cand_t = it, t
                break
        if cand is None and SUPPLY_SELL_FOR_ROOM \
                and len(p.bag) >= BAG_SIZE \
                and self._equipment_needs_repair(w, p):
            # 满包 + 身上确有该修的装备 → 卖掉最便宜的非药品，换 1 格出来。
            # 只挑一件、且要求该行商人也收（_supply_sell_npc 会二次校验价格）。
            # ⚠️ 优先「就近」而非「最便宜」：为修装备腾格子只是一次性动作，
            # 走 200 格去找一个多出 3 金币的买家会把补给占时拉爆（实测补给
            # 阶段本来就占 30~50% 时间）。只在 SUPPLY_SELL_MAX_DIST 内挑。
            best, best_t, best_p = None, None, 1 << 60
            for it in p.bag:
                t = w.item_templates.get(int(it.get("index", 0)))
                if t is None or t.stdMode in (0, 3, 25, 41, PACK_STD_MODE):
                    continue          # 药品/药包/卷轴/符/命运之书不卖（§295）
                if is_black_iron(t):
                    continue          # 黑铁矿只存仓，不为腾格子卖掉
                if t.stdMode == 4 and not may_sell_book(w, p, t):
                    continue          # 技能书三档：一档全清/二档留一/三档全留
                mi = int(it.get("makeIndex", 0))
                if mi in self.supply_unsellable:
                    continue
                if is_rare_equip(w, t):
                    continue      # §296 P2-8：腾格子也不卖稀有货（宁可少修一件）
                npc_ok = self._supply_sell_npc(srv, w, p, t, it)
                if npc_ok is None:
                    continue
                d = max(abs(p.x - npc_ok.x), abs(p.y - npc_ok.y))
                price = srv._sell_price(npc_ok, t, it)
                # 就近卖：距离上限取「就地 20 格 / 专程进城半张图」。
                # 腾格子卖价不重要（本来就是要清掉），关键是别为了 3 金币
                # 多跑半个地图——所以按距离挑，不按卖价挑。
                room_d = max(20, self._supply_npc_max_dist(p) // 2)
                if price > 0 and d <= room_d and d < best_p:
                    best, best_t, best_p = it, t, d
            if best is not None:
                cand, cand_t = best, best_t
                # 只卖一件：下 tick 买卖完之后 `_supply_maintain_equipped` 才有空格可用
                self.set_status("补给 · 背包已满，卖掉一件杂物腾出修理空间", now,
                                force=True)
        if cand is None:
            # 装备维护（用户 2026-11-23）：卖空后顺手修低持久装备 + 拆药水捆，
            # 全部做完再进入买药阶段。复用现有 handler，进城补给点即可完成。
            # 身上装备（用户 2026-11-24）：先处理「脱下→修→穿回」，再管背包。
            if self._supply_maintain_equipped(srv, w, p, now):
                return
            if self._supply_maintain(srv, w, p, now):
                return
            # §296 P2-7：跨门修过装备且人还在子图 → 必须先回补给城再买药
            # （子图零货源，在里面 BUY 会静默零采购）。
            if self.maint_crossed and p.map is not None \
                    and self.supply_town_frozen \
                    and p.map.name != self.supply_town_frozen:
                self.supply_state = SUPPLY_MAINT_RETURN
                self.supply_since = now
                self.supply_route = []
                self.supply_leg_try = 0
                self.set_status("补给 · 修理完成，回补给城买药", now, force=True)
                return
            self.supply_state = SUPPLY_BUY
            self.supply_since = now
            self.supply_npc_id = 0
            self.supply_leg_try = 0
            self.set_status("补给 · 背包清理完成，采购药水", now, force=True)
            return
        npc = self._supply_sell_npc(srv, w, p, cand_t, cand)
        if npc is None:
            self.supply_unsellable.add(int(cand.get("makeIndex", 0)))
            return
        self.supply_npc_id = npc.id
        if max(abs(p.x - npc.x), abs(p.y - npc.y)) > 12:
            if self._step_to(srv, w, p, npc.x, npc.y, ("supply_npc", npc.id),
                             f"补给 · 前往{npc.name}", now):
                self.supply_leg_try = 0
            else:
                self.supply_leg_try += 1
                self.unreachable.pop(npc.id, None)
                if self.supply_leg_try >= SUPPLY_LEG_RETRY:
                    self._supply_fail(srv, w, p, now, f"无法走近商人 {npc.name}")
            return
        if now - self.supply_last_act_at < SUPPLY_ACT_MS:
            return
        self.supply_last_act_at = now
        gold_before = int(getattr(p, "gold", 0) or 0)
        srv._sell_item(p.session, {"type": "sellItem", "npcId": npc.id,
                                   "makeIndex": int(cand.get("makeIndex", 0))})
        self.manager._log_event(self, p, "item_sell",
                                item=getattr(cand_t, "name", "?") if cand_t else "?",
                                npc=getattr(npc, "name", ""),
                                income=int(getattr(p, "gold", 0) or 0) - gold_before,
                                gold=int(getattr(p, "gold", 0) or 0))

    def _supply_npc_max_dist(self, p) -> int:
        """找商人时的距离预算：挂机图上就近卖（40 格），专程进补给城走全图。

        判据是「当前图和挂机锚点是不是同一张」——不在锚点说明这趟是
        为了补给专门跑出来的，几百格也得走完；在锚点则只是顺手卖，
        绝不为了几十金币绕远（那会把补给占时拉爆）。

        第三个判据（§225 破魂死角修复）：本轮 ``supply_gear_trip``（身上
        装备低于 50% 修理线，``_supply_begin`` 开局定死）时即使在锚点图也
        升格全图预算——「就在补给城图上打猎却离商人 300+ 格」曾是永久死角：
        卖不掉、修不了、武器一路磨到爆（2026-11-29 测试1 破魂 9125→0）。
        反复长途白跑的风险由 ``gear_retry_until`` 30 分钟长冷却兜底。
        """
        if p.map is None:
            return SUPPLY_SELL_MAX_DIST
        if self.supply_gear_trip:
            return SUPPLY_TOWN_MAX_DIST
        if self.anchor_map and p.map.name != self.anchor_map:
            return SUPPLY_TOWN_MAX_DIST
        return SUPPLY_SELL_MAX_DIST

    def _supply_sell_npc(self, srv, w, p, t, it):
        """找当前地图上肯收购这件东西的最近商人（价格校验走 _sell_price）。"""
        best, best_d = None, 10 ** 9
        for npc in w.npcs_by_map.get(p.map.name if p.map else "", ()):
            if not npc.merchant or npc.map is not p.map:
                continue
            if srv._sell_price(npc, t, it) <= 0:
                continue
            d = max(abs(p.x - npc.x), abs(p.y - npc.y))
            if d < best_d:
                best, best_d = npc, d
        if best_d > self._supply_npc_max_dist(p):
            return None          # 太远：这件杂物不值得专门跑一趟
        return best

    # ---- 装备维护：修理 + 药水解捆（用户 2026-11-23）---------------------

    @staticmethod
    def _npc_really_repairs(npc) -> bool:
        """薄封装 → 模块级 npc_really_repairs（在线托管复用同一判定）。"""
        return npc_really_repairs(npc)

    def _supply_repair_npc(self, srv, w, p, item=None, item_tpl=None):
        """找当前地图上**能修这件东西**的最近商人。

        两段式筛选：
        1. 只认「真声明了修理能力」的商人（``_npc_really_repairs``）；
        2. 而且要能真的修**这一件**——原版 ``_get_item_price``
           （handlers_npc.py:162）先看商人经不经销该类货（脚本头 ``+N``
           即 ``item_types``），不经销就返回 -1 → 修理价 -1 → 原版回
           「这个物品无法修理」。
           实际踩坑：比奇省「高家店老板」脚本有 ``[@repair]`` 但
           ``item_types=[10,11,15]`` 是服装店，修不了武器（stdMode 5），
           代理却当它是最近修理商 → 跑了 12 格过去、修理被拒、白耗一轮
           （2026-11-24 实测「修理未生效 ... 高家店老板 距离 12」）。
        整张图都没有严格匹配的商人时，退回 ``srv._repair_allowed`` 的宽松
        判定（对 1.80 老脚本兼容），但**仍要求对该件修理价 ≥0**——否则
        走过去也修不成，不如直接放弃。
        """
        strict_npcs = [n for n in w.npcs_by_map.get(p.map.name if p.map else "", ())
                       if n.merchant and n.map is p.map
                       and self._npc_really_repairs(n)]
        if not strict_npcs:
            strict_npcs = [n for n in w.npcs_by_map.get(p.map.name if p.map else "", ())
                           if n.merchant and n.map is p.map
                           and srv._repair_allowed(n, "repair")]
        best, best_d = None, 10 ** 9
        for npc in strict_npcs:
            if item is not None and item_tpl is not None:
                try:
                    if srv._repair_price(npc, item_tpl, item, "repair") < 0:
                        continue      # 这家店不经营这类货：修不了
                except AttributeError:
                    pass              # 单测桩里没有该函数：按可修处理
            d = max(abs(p.x - npc.x), abs(p.y - npc.y))
            if d < best_d:
                best, best_d = npc, d
        if best is None:
            return None
        # 需求 #17：找修理商的预算不低于 SUPPLY_REPAIR_NPC_MAX_DIST（见常量
        # 注释——盟重省唯一能修首饰的悦来客栈离猎场聚落 52 格，旧的 40 格
        # 就地预算把它判成「太远」，首饰一条也修不上）。卖货/买药距离口径不变。
        if best_d > max(SUPPLY_REPAIR_NPC_MAX_DIST, self._supply_npc_max_dist(p)):
            return None
        return best

    def _map_can_repair(self, srv, w, p, item, item_tpl) -> bool:
        """本图**有没有**能修这件的商人（不看距离预算）。

        §296 P2-7 的关键判据：``_supply_repair_npc`` 返回 None 有两种原因
        ——「本图根本没有能修它的商人」和「有，但超出距离预算」。只有前者
        该触发跨门；后者（燕赤霞 2026-12-10 的 39 次失败全是这一类，40 格
        预算不够）跨门只会把「够不到」误判成「本图没有」，白跑一趟门链。
        """
        if p.map is None:
            return False
        npcs = [n for n in w.npcs_by_map.get(p.map.name, ())
                if n.merchant and n.map is p.map
                and self._npc_really_repairs(n)]
        if not npcs:
            npcs = [n for n in w.npcs_by_map.get(p.map.name, ())
                    if n.merchant and n.map is p.map
                    and srv._repair_allowed(n, "repair")]
        for npc in npcs:
            try:
                if srv._repair_price(npc, item_tpl, item, "repair") < 0:
                    continue
            except AttributeError:
                pass
            return True
        return False

    def _supply_unbind_candidate(self, w, p):
        """背包里能拆出**所需类型**药水的卷包（判据 unbind_need，与在线同口径）。"""
        need = unbind_need(w, p)
        if not need:
            return None
        return unbind_candidate(w, p, skip_mi=self.supply_unbound, need=need)

    def _log_repair(self, srv, w, p, *, where: str, ok: bool, it,
                    npc=None, dura_before: int = 0, dura_after: int = 0,
                    why: str = "", cost: int = 0) -> None:
        """一次修理动作的结果 → 挂机日志（用户 2026-11-30：「自动修理有没有
        生效」必须能从 JSONL 回答——此前修理未生效只 print 到 stdout，容器
        日志滚掉就无据可查）。``where``：equipped=身上件脱下来修 / bag=背包件。
        ``cost``=本次修理实扣金币（修理前后 gold 差，用户 2026-12-09：熊二
        「钱花完了」复盘时 repair 事件只有事后余额、对不上支出账）。
        不抛异常：_log_event 自带吞错。"""
        t = (w.item_templates.get(int(it.get("index", 0) or 0))
             if it is not None else None)
        self.manager._log_event(
            self, p, "repair", where=where, ok=ok,
            item=((t.name if t is not None else str(it.get("name", "?")))
                  if it is not None else "?"),
            mi=int(it.get("makeIndex", 0) or 0) if it is not None else 0,
            npc=getattr(npc, "name", "") if npc is not None else "",
            duraBefore=int(dura_before), duraAfter=int(dura_after),
            cost=int(cost),
            gold=int(getattr(p, "gold", 0) or 0), why=why)

    def _supply_maintain_equipped(self, srv, w, p, now: int) -> bool:
        """维护**身上**的武器/衣服：脱下 → 修理 → 穿回。返回 True=本 tick 已占用。

        为什么必须脱下来：原版 ``ClientRepairItem``（ObjBase.pas:24653-24681）
        只在 ``m_ItemList``（背包）里按 MakeIndex 找 UserItem，身上的 ``m_UseItems``
        不在其中，所以玩家在原版里修身上装备也得先卸下。离线代理此前只遍历
        ``p.bag``（``_supply_maintain``），于是**身上那件从不被修**——
        矩阵实测武器 4000 持久每分钟磨 25~38，约 105~158 分钟就归零，而
        ``do_damage_weapon`` 归零时直接把槽位置 None（不进背包、不落地），
        等于一轮 2 小时挂机就永久报废一把武器。

        流程约束（每一条都是为了避免「把玩家的装备搞丢」）：
        * **只在补给城内做**：调用方保证 ``supply_state == SUPPLY_SELL``，
          人已在城门口/商人旁，脱装期间只挨安全区的打（甚至没怪）。
        * **同时只处理一个槽**：``maint_stage`` 非空时只推进当前流程，
          绝不中途换槽——换槽会让前一件停在背包里，而补给结束的
          ``_supply_finish`` 不负责穿回。
        * **背包必须有空格**：``_take_off_item`` 在满包时会拒绝卸下
          （「背包已满，无法卸下」），所以先确认 ``len(p.bag) < BAG_SIZE``；
          这也正好是补给阶段刚卖完的状态。
        * **穿回用 takeOnItem**：走原版 ``_take_on_slot`` 全量校验（等级/重量/
          男女装），不绕过任何规则；万一穿不回（例如中途升级把负重算法变了），
          装备仍在背包里，最坏情况是「裸装打怪」而不是丢失。
        * 复制品不参与：只按 ``makeIndex`` 精确定位，避免同名装备串号。
        """
        cfg = getattr(srv, "config", None)
        if not getattr(cfg, "afk_supply_enabled", 1):
            return False
        if not getattr(cfg, "afk_supply_repair", 1):
            return False

        # ---- 已有未完成的流程：只推进它，绝不换槽 ----
        if self.maint_stage:
            return self._supply_maint_step(srv, w, p, now)

        # ---- 挑一件需要修的身上装备（需求 #17：候选含首饰，触发口径不变）----
        # 循环用 SUPPLY_MAINT_EQUIP_SLOTS（六部位，与在线一键维护同集合），
        # 顺序 = 武器→衣服→头盔→项链→戒指→手镯，低耐久件仍是主力先修。
        # ⚠️ 决定「要不要专程进城 / 跨门」的 _gear_needs_supply /
        # _equipment_needs_repair / _equipped_dura_low 仍只看
        # SUPPLY_EQUIP_SLOTS（武器+衣服），首饰不会单独把整趟补给拉成远征。
        cand_slot, cand_it, cand_t = -1, None, None
        for slot in SUPPLY_MAINT_EQUIP_SLOTS:
            if slot >= len(p.equipment):
                continue
            it = p.equipment[slot]
            if it is None:
                continue
            mi = int(it.get("makeIndex", 0))
            if mi in self.supply_repaired:
                continue
            t = w.item_templates.get(int(it.get("index", 0)))
            if t is None:
                continue
            dura = int(it.get("durability", 0) or 0)
            dmax = int(it.get("durabilityMax", 0) or 0)
            if dmax > 0 and dura * 100 < dmax * SUPPLY_REPAIR_DURA_PCT:
                cand_slot, cand_it, cand_t = slot, it, t
                break
        if cand_it is None:
            return False        # 没有要修的：交给背包那套逻辑

        mi = int(cand_it.get("makeIndex", 0))
        # 没有**能修这件**的商人在本图 → 记入黑名单（本轮不再反复尝试），
        # 交给背包逻辑。候选要传进去：服装店有 [@repair] 但修不了武器。
        npc = self._supply_repair_npc(srv, w, p, cand_it, cand_t)
        if npc is None:
            # §296 P2-7：本图**根本没有**能修它的商人（不是距离预算不够）
            # → 进门去子图修。装备此刻还穿在身上（maint_stage=""），跨门
            # 途中不会裸装。
            # 需求 #17：跨门远征只对**主力消耗件**（武器/衣服，即触发口径的
            # SUPPLY_EQUIP_SLOTS）开放。候选面扩到首饰后，一条 30% 耐久的
            # 项链不值得为它进门跑一趟子图（首饰在本图宽松商人——盟重 3
            # 悦来客栈老板 item_types 为空，什么都能修——就地就能修好）。
            # 背包件不受此限：那条链路的「比奇 0 首饰必须进 0105/0141」是
            # §296 P2-7 实测结论，本图根本没有宽松商人，改判会倒退。
            if cand_slot in SUPPLY_EQUIP_SLOTS \
                    and self._try_cross_repair(srv, w, p, cand_it, cand_t, now):
                return True
            self.supply_repaired.add(mi)
            self._log_repair(srv, w, p, where="equipped", ok=False,
                             it=cand_it, why="本图无商人能修这件")
            return False
        # 背包满 → 卸不下来。标记跳过（卖货阶段会先腾格子，下轮再来）
        if len(p.bag) >= BAG_SIZE:
            return False

        self.maint_slot, self.maint_mi = cand_slot, mi
        self.supply_npc_id = npc.id
        # 离商人太远先走过去（复用补给赶路的节流与重试计数）
        if max(abs(p.x - npc.x), abs(p.y - npc.y)) > 12:
            self.maint_stage = "off"
            if self._step_to(srv, w, p, npc.x, npc.y, ("maint_npc", npc.id),
                             f"补给 · 前往{npc.name}修理{t.name}", now):
                self.supply_leg_try = 0
            else:
                self.supply_leg_try += 1
                if self.supply_leg_try >= SUPPLY_LEG_RETRY:
                    self.maint_stage = ""
                    self.supply_repaired.add(mi)
            return True
        self.maint_stage = "off"
        return self._supply_maint_step(srv, w, p, now)

    def _supply_maint_step(self, srv, w, p, now: int) -> bool:
        """推进「脱下→修理→穿回」流程一步。"""
        slot, mi = self.maint_slot, self.maint_mi
        if slot < 0 or slot >= len(p.equipment):
            self._maint_reset()
            return False

        if self.maint_stage == "off":
            it = p.equipment[slot]
            if it is None or int(it.get("makeIndex", 0)) != mi:
                # 装备已经不在原位（死亡掉落/被换掉）→ 放弃，别穿错东西
                self._maint_reset()
                return False
            if len(p.bag) >= BAG_SIZE:
                self._maint_reset()      # 背包满：留给卖货腾格子，下轮再来
                return False
            # ⚠️ 距离校验必须在**脱下之前**：原版 takeOffItem 不校验距离，但
            # repairItem 走 `_npc_and_player` 要求 ≤15 格。若先脱下再赶路，
            # 中途一旦中断（寻路失败/补给超时）就得 reclaim 穿回，形成
            # 「脱了又穿」的活锁（2026-11-24 实测 12 分钟脱穿 8 次 нуль 修成）。
            # 先贴着商人再脱，这是唯一安全的顺序。
            npc = self._supply_repair_npc(srv, w, p, it, w.item_templates.get(
                int(it.get("index", 0))))
            if npc is None:
                self._maint_reclaim(srv, w, p)
                return False
            if max(abs(p.x - npc.x), abs(p.y - npc.y)) > 12:
                if self._step_to(srv, w, p, npc.x, npc.y, ("maint_npc", npc.id),
                                 f"补给 · 前往{npc.name}修理", now):
                    self.supply_leg_try = 0
                else:
                    self.supply_leg_try += 1
                    if self.supply_leg_try >= SUPPLY_LEG_RETRY:
                        self._maint_reclaim(srv, w, p)
                return True
            if now - self.supply_last_act_at < SUPPLY_ACT_MS:
                return True
            self.supply_last_act_at = now
            srv._take_off_item(p.session, {"type": "takeOffItem",
                                           "slot": slot, "makeIndex": mi})
            self.maint_stage = "on"     # 下一步：就地修它
            self.set_status("补给 · 卸下装备准备修理", now, force=True)
            return True

        # ---- maint_stage == "on"：找背包里这件，修，然后穿回 ----
        it = p.bag_item(mi) if hasattr(p, "bag_item") else None
        if it is None:
            # 不在背包（卖掉了/丢了）→ 放弃
            self._maint_reset()
            return False
        npc = self._supply_repair_npc(srv, w, p, it, w.item_templates.get(
            int(it.get("index", 0))))
        if npc is None:
            # 本图没有能修这件的商人：装备必须**先穿回去**（不能留在背包里裸装）
            self._maint_reclaim(srv, w, p)
            return False
        # ⚠️ 原版 `_npc_and_player`（handlers_npc.py:34）要求
        # `p.distance_to(npc) <= 15`，超距直接把请求丢弃且**不报错**。
        # 之前这里没做距离校验：跨图进城后角色落在 (42,109)、铁匠在 (302,219)，
        # 请求被静默扔掉，`before == after`、金币不变，但代码照样把该件记进
        # `supply_repaired` 并「穿回」——于是每次补给都白跑，武器一路磨到 0
        # （2026-11-24 实修 5 次全失败，就是这条）。先走过去，贴近了再修。
        if max(abs(p.x - npc.x), abs(p.y - npc.y)) > 12:
            if self._step_to(srv, w, p, npc.x, npc.y, ("maint_npc", npc.id),
                             f"补给 · 前往{npc.name}修理", now):
                self.supply_leg_try = 0
            else:
                self.supply_leg_try += 1
                if self.supply_leg_try >= SUPPLY_LEG_RETRY:
                    self._maint_reclaim(srv, w, p)      # 走不过去 → 穿回，放弃本件
                    self.supply_repaired.add(mi)
                    self._log_repair(srv, w, p, where="equipped", ok=False,
                                     it=it, npc=npc, why="走不到商人")
            return True
        if now - self.supply_last_act_at < SUPPLY_ACT_MS:
            return True
        self.supply_last_act_at = now
        dura_before = int(it.get("durability", 0) or 0)
        gold_before = int(getattr(p, "gold", 0) or 0)
        srv._repair_item(p.session, {"type": "repairItem", "npcId": npc.id,
                                     "makeIndex": mi, "mode": "repair"})
        # 修理是否真生效：耐久没涨就是失败（价格负数/金币不足/被 handler 拒），
        # 不能盲目记成「已修」——否则本轮不会重试，小事拖成整轮白跑。
        it2 = p.bag_item(mi)
        dura_after = int(it2.get("durability", 0) or 0) if it2 is not None else 0
        if dura_after <= dura_before:
            self.supply_repaired.add(mi)
            self._log_repair(srv, w, p, where="equipped", ok=False,
                             it=it2 if it2 is not None else it, npc=npc,
                             dura_before=dura_before, dura_after=dura_after,
                             cost=max(0, gold_before - int(getattr(p, "gold", 0) or 0)),
                             why="耐久未涨(价格/金币/超距)")
            print(f"[afk] 修理未生效 {p.name} {getattr(it2, 'get', lambda k, d=None: d)('index', 0)}"
                  f" mi={mi} dura {dura_before}→{dura_after} "
                  f"(npc={npc.name} 距离 {max(abs(p.x - npc.x), abs(p.y - npc.y))})")
        else:
            self.supply_repaired.add(mi)
            self._log_repair(srv, w, p, where="equipped", ok=True,
                             it=it2, npc=npc,
                             dura_before=dura_before, dura_after=dura_after,
                             cost=max(0, gold_before - int(getattr(p, "gold", 0) or 0)))
        self.set_status("补给 · 穿回修好的装备", now, force=True)
        # 修完立刻穿回（takeOnItem 会把它从背包挪回槽位）
        if hasattr(p, "bag_item") and p.bag_item(mi) is not None:
            srv._take_on_item(p.session, {"type": "takeOnItem",
                                          "slot": slot, "makeIndex": mi})
        self._maint_reset()
        return True

    def _maint_reset(self) -> None:
        self.maint_slot = -1
        self.maint_mi = 0
        self.maint_stage = ""

    def _maint_reclaim(self, srv, w, p) -> None:
        """兜底：中断（补给失败/结束/停机）时若装备还躺在背包，立刻穿回去。

        这是整套流程的最后一道保险。触发场景：修到一半补给失败转长冷却、
        状态超时熔断、停机结算——任何一种都可能让 ``maint_stage`` 停在 "on"
        而装备留在背包里。虽然背包里不会丢（死亡掉落只扫 ``equipment``），
        但「裸装去打怪」等于白挨打，所以这里尽量穿回；穿不回（等级/负重变了）
        就保持原样并清状态，至少装备还在玩家背包里。

        ⚠️ 放弃本件时要把它记进 ``supply_repaired``：否则同一件装备下一拍
        又被 ``_supply_maintain_equipped`` 选中 → 脱下 → reclaim 再穿回，
        在「能选到商人但走不过去」时形成每 tick 脱穿一次的活锁
        （2026-11-24 实测 12 分钟内脱穿 8 次、一次没修成）。
        """
        if not self.maint_stage:
            return
        slot, mi = self.maint_slot, self.maint_mi
        if 0 <= slot < len(p.equipment) and p.equipment[slot] is None \
                and hasattr(p, "bag_item") and p.bag_item(mi) is not None \
                and hasattr(srv, "_take_on_item"):
            try:
                srv._take_on_item(p.session, {"type": "takeOnItem",
                                              "slot": slot, "makeIndex": mi})
            except Exception as e:
                print(f"[afk] 穿回装备失败 {getattr(p, 'name', '?')}: "
                      f"{type(e).__name__}: {e}")
        if mi:
            self.supply_repaired.add(mi)    # 本轮不再反复脱穿这件
        self._maint_reset()

    def _supply_maintain(self, srv, w, p, now: int) -> bool:
        """做一件维护动作（修装备/拆药捆）。返回 True=本 tick 已处理，需下 tick 继续。"""
        srv_cfg = getattr(srv, "config", None)
        # 总开关沿用 afk.supplyEnabled；两项维护各自可关（默认开）。
        if not getattr(srv_cfg, "afk_supply_enabled", 1):
            return False
        do_repair = getattr(srv_cfg, "afk_supply_repair", 1)
        # 解捆保守（用户 2026-11-29）：同类散药没喝完就不拆该类的捆——
        # 拆一捆 1 格换 6 格，补给又不断买药，反复拆会迅速撑爆背包。
        # #12 起按类型触发（unbind_need）：法师攥着散装红药也要能拆蓝捆。
        do_unbind = (getattr(srv_cfg, "afk_supply_unbind", 1)
                     and SUPPLY_UNBIND_WHEN_LOW)

        cand = None
        mode = ""
        npc = None
        if do_repair:
            # 先按耐久筛出「想修的」，再逐件找**能修它**的商人（服装店有
            # [@repair] 但 item_types 只有服装，武器给它修不了）。
            for it in p.bag:
                mi0 = int(it.get("makeIndex", 0))
                if mi0 in self.supply_repaired or mi0 in self.supply_unsellable:
                    continue
                t0 = w.item_templates.get(int(it.get("index", 0)))
                if t0 is None or t0.stdMode in (0, 31, 4, 41):
                    continue          # 技能书不进修理扫描（消除假修理日志）
                dura0 = int(it.get("durability", 0) or 0)
                dmax0 = int(it.get("durabilityMax", 0) or 0)
                if dmax0 <= 0 or dura0 * 100 >= dmax0 * SUPPLY_REPAIR_DURA_PCT:
                    continue
                nn = self._supply_repair_npc(srv, w, p, it, t0)
                if nn is None:
                    # §296 P2-7：本图根本没有能修它的商人 → 进门去子图修
                    if self._try_cross_repair(srv, w, p, it, t0, now):
                        return True
                    self.supply_repaired.add(mi0)   # 没人能修这件，本轮跳过
                    self._log_repair(srv, w, p, where="bag", ok=False,
                                     it=it, why="本图无商人能修这件")
                    continue
                cand, mode, npc = it, "repair", nn
                break
        if cand is None and do_unbind:
            found = self._supply_unbind_candidate(w, p)
            if found:
                cand, mode = found, "unbind"
        if cand is None:
            # 本轮做尽：清空维护集合（下轮补给重新评估）
            self.supply_repaired.clear()
            self.supply_unbound.clear()
            return False

        mi = int(cand.get("makeIndex", 0))
        if mode == "repair":
            # 修理必须靠近能修的 NPC（原版 ClientRepairItem 校验距离）。
            if npc is None:
                self.supply_repaired.add(mi)   # 没有修理商人：本轮跳过，避免每 tick 白找
                return True
            self.supply_npc_id = npc.id
            if max(abs(p.x - npc.x), abs(p.y - npc.y)) > 12:
                if self._step_to(srv, w, p, npc.x, npc.y, ("maint_npc", npc.id),
                                 f"补给 · 前往{npc.name}修理装备", now):
                    self.supply_leg_try = 0
                else:
                    self.supply_leg_try += 1
                    if self.supply_leg_try >= SUPPLY_LEG_RETRY:
                        self.supply_repaired.add(mi)
                        self._log_repair(srv, w, p, where="bag", ok=False,
                                         it=cand, npc=npc, why="走不到商人")
                return True
        # 解捆是玩家双击物品，与 NPC 无关，就地进行（无需寻路）。
        if now - self.supply_last_act_at < SUPPLY_ACT_MS:
            return True
        self.supply_last_act_at = now
        if mode == "repair":
            dura_before = int(cand.get("durability", 0) or 0)
            gold_before = int(getattr(p, "gold", 0) or 0)
            srv._repair_item(p.session, {"type": "repairItem", "npcId": npc.id,
                                         "makeIndex": mi, "mode": "repair"})
            # 同样校验生效：耐久没涨说明被拒（价格 -1 / 金币不足 / 临时超距），
            # 别记成「已修」——否则同一件每轮都白试，还把金币账算错。
            after = p.bag_item(mi) if hasattr(p, "bag_item") else None
            dura_after = int(after.get("durability", 0) or 0) if after is not None else 0
            rep_cost = max(0, gold_before - int(getattr(p, "gold", 0) or 0))
            if after is not None and dura_after > dura_before:
                self.supply_repaired.add(mi)
                self._log_repair(srv, w, p, where="bag", ok=True, it=after,
                                 npc=npc, dura_before=dura_before,
                                 dura_after=dura_after, cost=rep_cost)
                self.set_status("补给 · 修理装备", now, force=True)
            else:
                self.supply_repaired.add(mi)   # 本轮不再重试，但日志留痕
                self._log_repair(srv, w, p, where="bag", ok=False,
                                 it=after if after is not None else cand,
                                 npc=npc, dura_before=dura_before,
                                 dura_after=dura_after, cost=rep_cost,
                                 why="耐久未涨(价格/金币/超距)")
                print(f"[afk] 背包修理未生效 {getattr(p, 'name', '?')} mi={mi} "
                      f"dura {dura_before}→{dura_after if after is not None else '丢失'} "
                      f"(npc={npc.name})")
        else:
            srv._use_item(p.session, {"type": "useItem", "makeIndex": mi})
            self.supply_unbound.add(mi)
            self.set_status("补给 · 药水解捆", now, force=True)
        return True

    # ---- 买药 -----------------------------------------------------------

    def _supply_potion_target(self) -> int:
        """按剩余修炼分钟粗估买药数量：每 30 分钟 6 瓶，限 4~36。

        上限 24→36（2026-12-10 叶奈法复盘）：法师蓝 keep 提到 36 后，
        旧封顶 24 会让「长会话也只买 24 瓶」，续航提升落空。36 瓶 =
        6 个大包 = 6 格，背包预算足够。
        """
        rem = max(0, int(self.remaining))
        return max(4, min(36, (rem + 29) // 30 * SUPPLY_POTIONS_PER_30MIN))

    def _supply_potion_offers(self, srv, w, p, want_mp: bool) -> list:
        """补给城内所有药水货源：[(npc, goods行, 模板)]，含血药（及蓝药）。"""
        offers = []
        for npc in w.npcs_by_map.get(p.map.name if p.map else "", ()):
            if not npc.merchant or npc.map is not p.map:
                continue
            for g in w.goods(npc):
                t = w.item_templates.get(int(g["index"]))
                if t is None or t.stdMode != 0:
                    continue
                if t.acMin > 0 or (want_mp and t.macMin > 0):
                    offers.append((npc, g, t))
        return offers

    def _supply_buy_amulet(self, srv, w, p, now: int) -> bool:
        """道士回城时顺手补护身符（用户 2026-11-29）。

        与回城卷同属「便利性采购」：买不到（城里不卖/没钱/包满/够用）
        就静默放弃，不熔断整轮补给。``keep`` 按**整张**算（1 张=100 次
        施法）：火符+两盾长挂一小时可烧十几张，每趟只补 1 张根本撑不到
        下一趟，默认补齐到 6 张。
        """
        if self.supply_amulet_bought:
            return False
        if p.job != 2 or not getattr(srv.config, "afk_supply_amulet", 1):
            self.supply_amulet_bought = True
            return False
        keep = max(0, int(getattr(srv.config, "afk_supply_amulet_keep", 6)))
        have_amulets = amulet_sheets(w, p) // 100
        if have_amulets >= keep:
            self.supply_amulet_bought = True
            return False
        offers = []
        for npc in w.npcs_by_map.get(p.map.name if p.map else "", ()):
            if not npc.merchant or npc.map is not p.map:
                continue
            for g in w.goods(npc):
                t = w.item_templates.get(int(g["index"]))
                if t is not None and t.stdMode == 25 and t.shape == 5:
                    offers.append((npc, g, t))
        if not offers:
            self.supply_amulet_bought = True    # 城里不卖符：放弃
            return False
        npc, g, _t = min(offers, key=lambda o: max(abs(p.x - o[0].x),
                                                   abs(p.y - o[0].y)))
        if max(abs(p.x - npc.x), abs(p.y - npc.y)) > 12:
            if self._step_to(srv, w, p, npc.x, npc.y, ("amulet_npc", npc.id),
                             "补给 · 顺路补护身符", now):
                self.supply_amulet_try = 0
            else:
                self.supply_amulet_try += 1
                if self.supply_amulet_try >= 3:
                    self.supply_amulet_try = 0
                    self.supply_amulet_bought = True   # 够不着：放弃，别拖补给
            return True
        if now - self.supply_last_act_at < SUPPLY_ACT_MS:
            return True
        space = BAG_SIZE - len(p.bag)
        affordable = p.gold // max(1, int(g["price"]))
        need = max(0, keep - amulet_sheets(w, p) // 100)
        n = max(0, min(need, space, affordable))
        if n <= 0:
            self.supply_amulet_bought = True    # 买不起/没格子：放弃
            return False
        self.supply_last_act_at = now
        self.supply_amulet_bought = True
        srv._buy_item(p.session, {"type": "buyItem", "npcId": npc.id,
                                  "index": int(g["index"]), "count": n})
        self.set_status(f"补给 · 买入护身符×{n}", now)
        return True

    def _supply_buy(self, srv, w, p, now: int) -> None:
        """按职业口径补药（用户 2026-11-27 设立，2026-11-29 统一到 POTION_KEEP）：

        各类药的**买入封顶 = min(按时长粗估的目标, 该职业保留线)**——保留线
        同时是卖货下限与买货上限，进城一趟不会先卖后买亏差价。战士蓝药
        keep=0（没学半月/烈火）→ 永不回购，学了则保留 6（用户 2026-12-08）；
        法/道红药只补到保命线（6/10），蓝是主消耗补到时长目标与 keep 的
        较小值。

        金币不够一瓶 → 熔断计失败。

        跨图回城的趟在买药前先补回城卷（用户 2026-11-29：每回一趟城至少
        手里有卷，下一趟才轮得到「卷轴优先」而不是又沿门链走路）。
        """
        if self._supply_buy_town_scroll(srv, w, p, now):
            return
        if self._supply_buy_amulet(srv, w, p, now):
            return
        hp_keep, mp_keep = player_potion_keep(p)
        want_mp = mp_keep > 0
        loose = self._supply_potion_offers(srv, w, p, want_mp)
        packs = self._supply_pack_offers(srv, w, p, want_mp)
        hp_loose = [o for o in loose if o[2].acMin > 0]
        mp_loose = [o for o in loose if want_mp and o[2].macMin > 0]
        hp_packs = [o for o in packs if o[3].acMin > 0]
        mp_packs = [o for o in packs if want_mp and o[3].macMin > 0]
        hp_have, mp_have = count_potions(w, p)
        hp_pack, mp_pack = count_packed_potions(w, p)
        # 目标与缺口都按「散药 + 包内药」计（包按 ×6 折算）。
        hp_total, mp_total = hp_have + hp_pack, mp_have + mp_pack
        est = self._supply_potion_target()
        hp_target = min(est, hp_keep) if hp_keep > 0 else 0
        mp_target = min(est, mp_keep) if want_mp else 0
        # 选档仍按自身 max_mp/max_hp 的 40% 目标恢复量；同档优先买**药包**
        # （用户 2026-12-03：法师耗药快，一包解 6 瓶、1 格换 6 瓶，减少占格
        # 与采购趟数），并按背包负重预算限购。
        if mp_total < mp_target and (mp_loose or mp_packs):
            offer, units, why = self._plan_potion_purchase(
                w, p, mp_loose, mp_packs, p.max_mp, mp_target - mp_total)
            if offer:
                if self._supply_buy_once(srv, w, p, now, offer, units):
                    return
            elif why:
                self._supply_fail(srv, w, p, now, why)
                return
        if hp_total < hp_target and (hp_loose or hp_packs):
            offer, units, why = self._plan_potion_purchase(
                w, p, hp_loose, hp_packs, p.max_hp, hp_target - hp_total)
            if offer:
                if self._supply_buy_once(srv, w, p, now, offer, units):
                    return
            elif why:
                self._supply_fail(srv, w, p, now, why)
                return
        # 买满（或无可买/金币不够）→ 收工回锚点：保持「各类至少 1 瓶或
        # 无货源」的老口径，补不满不强求（下一轮触发线会再安排进城）。
        hp_have, mp_have = count_potions(w, p)
        hp_pack, mp_pack = count_packed_potions(w, p)
        hp_total, mp_total = hp_have + hp_pack, mp_have + mp_pack
        if (hp_total > 0 or not (hp_loose or hp_packs)) \
                and (mp_total > 0 or not (mp_loose or mp_packs)):
            self.supply_state = SUPPLY_GOTO_ANCHOR
            self.supply_since = now
            self.supply_route = []
            self.supply_npc_id = 0
            self.supply_leg_try = 0
            self.set_status(f"补给 · 采购完成（血药{hp_total} 蓝药{mp_total}，含药包）",
                            now, force=True)
            return
        self._supply_fail(srv, w, p, now, "补给城没有可买的药水")

    def _supply_pack_offers(self, srv, w, p, want_mp: bool) -> list:
        """补给城内可拆成血/蓝药的药包货源：[(npc, goods行, 包模板, 内容药模板)]。"""
        out = []
        for npc in w.npcs_by_map.get(p.map.name if p.map else "", ()):
            if not npc.merchant or npc.map is not p.map:
                continue
            for g in w.goods(npc):
                t = w.item_templates.get(int(g["index"]))
                u = potion_pack_target(w, t)
                if u is None:
                    continue
                if u.acMin > 0 or (want_mp and u.macMin > 0):
                    out.append((npc, g, t, u))
        return out

    def _plan_potion_purchase(self, w, p, loose, packs, max_stat: int, short: int):
        """选本次买哪种：返回 (offer|None, 购买件数, 失败原因)。

        * 档位由 ``_pick_potion_grade`` 在「散药 + 药包内容」上按恢复量选；
        * 同档同时有散药与药包时**一律优先药包**（用户 2026-12-11：
          1 格换 6 瓶，续航优先于零头省钱；旧口径「缺口 <6 瓶就买散药」
          导致燕赤霞补给只带 5 瓶散蓝、2~3 分钟又回城）；
        * 负重放不下药包则回退同档散药；目标档都放不下时退到「放得下的
          最强散药」，仍放不下才报失败；
        * §298 P3 预算：单次预算 min(金币×30%, 金币−5000)，金币低于
          LOW_GOLD_LINE 时先降一档（强效→中量），预算不够一包就回退散药。
        """
        gold = int(getattr(p, "gold", 10 ** 9))
        budget = max(0, min(int(gold * POTION_GOLD_FRACTION),
                            gold - GOLD_FLOOR))
        affordable = lambda o: int(o[1]["price"]) <= budget
        graded = list(loose) + [(n, g, u) for (n, g, t, u) in packs]
        idx = _pick_potion_grade(graded, max_stat)
        if idx is None:
            return None, 0, ""
        if gold < LOW_GOLD_LINE:
            # 低金币降档：在可用档里挑「比原档低的最高档」，宁可多喝几瓶
            # 中药，也别把仅剩的金币一次性砸在强效/药包上。
            grades = {}
            for o in loose:
                if not is_dual_potion(o[2]):
                    grades[int(o[1]["index"])] = max(o[2].acMin, o[2].macMin)
            for (n, g, t, u) in packs:
                if not is_dual_potion(u):
                    grades[int(g["index"])] = max(u.acMin, u.macMin)
            cur = grades.get(idx)
            lower = [r for i, r in grades.items() if cur is not None and r < cur]
            if lower:
                idx = next(i for i, r in grades.items() if r == max(lower))
        unit = next((t for (n, g, t) in loose if int(g["index"]) == idx), None)
        if unit is None:
            unit = next((u for (n, g, t, u) in packs if int(g["index"]) == idx), None)
        if unit is None:
            return None, 0, ""
        room = p.max_weight - p.bag_weight(w)
        fit = lambda t: t.weight <= 0 or t.weight <= room
        same_pack = [(n, g, t, u) for (n, g, t, u) in packs
                     if u.index == unit.index and fit(t) and affordable((n, g))]
        same_loose = [o for o in loose
                      if o[2].index == unit.index and fit(o[2]) and affordable(o)]
        if same_pack:
            offer = self._supply_pick_offer(w, p, same_pack)
            units = (short + PACK_CONTENTS - 1) // PACK_CONTENTS
            units = min(units, max(1, budget // int(offer[1]["price"])))
            return offer[:3], units, ""
        if same_loose:
            offer = self._supply_pick_offer(w, p, same_loose)
            units = min(short, max(1, budget // int(offer[1]["price"])))
            return offer, units, ""
        # 目标档（含药包）都放不下/买不起：退到放得下的最强**单回**散药
        # （双回药是应急物资，不参与常规补给，与 _pick_potion_grade 同口径）
        fit_loose = [o for o in loose if fit(o[2]) and affordable(o)
                     and not is_dual_potion(o[2])]
        if fit_loose:
            best = max(fit_loose, key=lambda o: max(o[2].acMin, o[2].macMin))
            units = min(short, max(1, budget // int(best[1]["price"])))
            return self._supply_pick_offer(w, p, [best]), units, ""
        if budget <= 0:
            return None, 0, (f"金币不足无法补给（持有 {gold}，"
                             f"单次预算上限 {budget}）")
        return None, 0, "负重已满，无法购买药水"

    def _supply_pick_offer(self, w, p, offers):
        """挑最便宜、其次最近的货源；锁定已选商人，避免玩家移动导致来回换目标。"""
        cached = w.npc(self.supply_npc_id)
        if cached is not None:
            for offer in offers:
                if offer[0] is cached:
                    return offer
        best = min(offers, key=lambda o: (o[1]["price"],
                                          max(abs(p.x - o[0].x), abs(p.y - o[0].y))))
        self.supply_npc_id = best[0].id
        return best

    def _supply_buy_once(self, srv, w, p, now: int, offer, need: int) -> bool:
        """向 offer 的商人买 need 瓶；返回 True = 已下单/已处理（本 tick 结束）。"""
        npc, g, t = offer
        self.supply_npc_id = npc.id
        if max(abs(p.x - npc.x), abs(p.y - npc.y)) > 12:
            if self._step_to(srv, w, p, npc.x, npc.y, ("supply_npc", npc.id),
                             f"补给 · 前往{npc.name}", now):
                self.supply_leg_try = 0
            else:
                self.supply_leg_try += 1
                self.unreachable.pop(npc.id, None)
                if self.supply_leg_try >= SUPPLY_LEG_RETRY:
                    self._supply_fail(srv, w, p, now, f"无法走近商人 {npc.name}")
            return True
        if now - self.supply_last_act_at < SUPPLY_ACT_MS:
            return True
        self.supply_last_act_at = now
        space = BAG_SIZE - len(p.bag)
        # §298 P3：单次药费 ≤ 金币 30%，且买后留 GOLD_FLOOR——线上对账
        # 药费是净流出的 93~99%，不设上界就会「买不起→回城→再买」。
        budget = max(0, min(int(p.gold * POTION_GOLD_FRACTION),
                            p.gold - GOLD_FLOOR))
        affordable = min(p.gold, budget) // max(1, int(g["price"]))
        n = max(0, min(need, space, affordable))
        # 负重预算（原版 IsAddWeightAvailable：背包重量 + 新增 <= MaxWeight）。
        # 药包比散药重（大包 20 / 6 瓶强效共 18），必须按**包的重量**限购。
        room = p.max_weight - p.bag_weight(w)
        if t.weight > 0:
            n = min(n, max(0, room // t.weight))
        if n <= 0:
            if t.weight > 0 and room < t.weight:
                self._supply_fail(srv, w, p, now,
                                  f"负重不足（剩余 {room}，{t.name} 需 {t.weight}）")
            elif space <= 0:
                self._supply_fail(srv, w, p, now, "背包已满，无法购买药水")
            else:
                # §298 P3：药包按「包」报价，别再写成 /瓶误导经济对账。
                unit_label = "包" if t.stdMode == PACK_STD_MODE else "瓶"
                self._supply_fail(srv, w, p, now,
                                  f"金币不足无法补给（需 {g['price']} 金币/"
                                  f"{unit_label}，持有 {p.gold}，可动用 {budget}）")
            return True
        gold_before = p.gold
        srv._buy_item(p.session, {"type": "buyItem", "npcId": npc.id,
                                  "index": int(g["index"]), "count": n})
        # 运维日志（2026-12-03 用户要求）：把「回程补给了什么药」落成事件，
        # 便于事后分析选档是否合理、药费占比、职业消耗。药包（StdMode31）
        # 记包名+解出内容+单瓶恢复量，方便换算「实际补了几瓶」。
        u = potion_pack_target(w, t) or t
        rec = int(u.acMin if u.acMin > 0 else u.macMin)
        self.manager._log_event(
            self, p, "potion_buy",
            item=t.name, index=int(g["index"]), n=n,
            price=int(g["price"]), cost=n * int(g["price"]),
            goldBefore=gold_before, gold=p.gold,
            recover=rec,
            resource=("hp" if u.acMin > 0 else "mp"),
            pack=(t.stdMode == PACK_STD_MODE),
            contents=(u.name if t.stdMode == PACK_STD_MODE else t.name),
            npc=npc.name,
        )
        return True

    # ---- 补给收尾 / 失败 -------------------------------------------------

    def _supply_finish(self, srv, w, p, now: int) -> None:
        # 中断兜底：若装备还躺在背包（修理流程没走完），先穿回去再收尾
        self._maint_reclaim(srv, w, p)
        self.supply_state = ""
        self.supply_fails = 0
        self.supply_return_tries = 0
        self.supply_route = []
        self.manager._log_event(self, p, "supply_end", seq=self.log_supplies,
                                ok=True, map=p.map.name if p.map else "",
                                gold=p.gold, bag=len(p.bag),
                                hp=p.hp, maxHp=p.max_hp,
                                potions=list(count_potions(w, p)),
                                remaining=self.remaining)
        # 回锚点了：刷新进展快照，避免被零进展熔断误杀
        self.last_exp, self.last_bag, self.last_gold = p.exp, len(p.bag), p.gold
        self.last_progress_at = now
        # 关键：3 分钟冷却，防止贴商人的锚点导致「卖完立刻又补给」死循环
        self.supply_retry_until = now + SUPPLY_FINISH_COOLDOWN_MS
        # 「装备耐久低」单独触发补给时，如果这趟没修成（补给城无修理商等），
        # 也要给长冷却，否则会每轮补给都因同一条理由重跑，退化成空转。
        # §225 扩展：满包触发的 gear_trip 轮没修成同样要记——否则下一轮
        # 满包补给又重演几百格外套一圈（耐久判据用 _equipped_dura_low，
        # 不被本轮的跳过集合掩护）。
        if (self._gear_needs_supply(w, p)
                or (self.supply_gear_trip and self._equipped_dura_low(w, p))):
            self.gear_retry_until = now + SUPPLY_LONG_RETRY_MS
        self.set_status("补给完成 · 继续修炼", now, force=True)

    def _supply_fail(self, srv, w, p, now: int, why: str) -> None:
        """补给失败：退了再试，**不轻易停机**（长跑挂机最怕一次小故障全废）。

        失败计数达 ``afk.supplyMaxFails``（默认 5，0=不限）后转为 30 分钟长冷却，
        期间照常打怪；只有在「身上一瓶药都没有且血量见底」时才熔断，避免
        无药送死。稳定升级 15 分钟后失败计数自动清零（`_supply_check_trigger`）。

        另外：失败时如果人在**中转地图**（不是出发时的挂机锚点），先走回
        锚点再恢复打怪——中转图常常一只怪都没有，原地待命会被「长时间
        没有经验」熔断，这是模拟里 20 分钟就停机的主因之一。
        """
        self.supply_fails += 1
        self.supply_last_fail_at = now
        # 中断兜底：修理到一半就失败时，装备还躺在背包，先穿回去再说
        self._maint_reclaim(srv, w, p)
        self.manager._log_event(self, p, "supply_fail", why=why,
                                seq=self.log_supplies, fails=self.supply_fails,
                                state=self.supply_state,
                                map=p.map.name if p.map else "", x=p.x, y=p.y,
                                anchorMap=self.anchor_map,
                                gold=p.gold, bag=len(p.bag),
                                hp=p.hp, maxHp=p.max_hp,
                                potions=list(count_potions(w, p)))
        max_fails = max(0, int(getattr(srv.config, "afk_supply_max_fails", 5)))
        if max_fails and self.supply_fails >= max_fails:
            hp, _mp = count_potions(w, p)
            if hp == 0 and p.hp <= max(1, p.max_hp) * 0.3:
                self.manager.disable(p, f"连续 {self.supply_fails} 次补给失败"
                                        f"（{why}）且无药可喝，离线修炼已停止")
                return
            self.supply_fails = 0
            backoff = SUPPLY_LONG_RETRY_MS
            self.set_status(f"补给失败（{why}），继续打怪，30 分钟后再试",
                            now, force=True)
        else:
            backoff = SUPPLY_RETRY_MS * min(8, 2 ** max(0, self.supply_fails - 1))
            self.set_status(f"补给失败（{why}），{backoff // 60_000} 分钟后重试",
                            now, force=True)
        self.supply_retry_until = now + backoff
        # 长途装备轮没修成就败退（超时/走不到）→ 同样吃 30 分钟 gear 长冷却，
        # 防止下个满包轮再套一次长途（§225 次生风险，与 _supply_finish 同源）。
        if self.supply_gear_trip and self._equipped_dura_low(w, p):
            self.gear_retry_until = max(self.gear_retry_until,
                                        now + SUPPLY_LONG_RETRY_MS)
        on_anchor = (not self.anchor_map or p.map is None
                     or p.map.name == self.anchor_map)
        if not on_anchor and self.supply_return_tries < 4:
            self.supply_return_tries += 1
            self.supply_state = SUPPLY_GOTO_ANCHOR
            self.supply_since = now
            self.supply_route = []
            self.supply_leg_try = 0
            self.set_status(f"补给失败（{why}），先返回挂机点 {self.anchor_map}",
                            now, force=True)
            return
        self.supply_return_tries = 0
        self.supply_state = ""
        self.supply_route = []
        self.last_exp, self.last_bag, self.last_gold = p.exp, len(p.bag), p.gold
        self.last_progress_at = now


class OfflineAgentManager:
    """离线修炼代理管理器。接口面与 AutoPilotManager 对齐（AutoPilot.tick 会调
    ``manager.push/discard/disable/handle_death``），由 ``service.tick`` 驱动。"""

    def __init__(self, service: Any):
        self.service = service
        self._pilots: dict[int, OfflinePilot] = {}
        self._watchers: dict[int, set[int]] = {}   # 代理 id → 观战 GM 的 player_id
        self._last_charge_at = 0      # 分钟记账节拍
        self._last_persist_at = 0     # 周期落库节拍（降低宕机损失）
        # 装备耐久耗尽「爆掉」→ 挂机日志（用户 2026-11-25：首饰掉太快，
        # 需要实证到底是哪件、什么时候爆的）。world 侧只在有回调时调用。
        service.world.on_item_break = self._on_item_break

    def _on_item_break(self, p, slot: int, it: dict) -> None:
        pilot = self._pilots.get(getattr(p, "id", -1))
        if pilot is None or pilot.log is None:
            return                      # 不在线挂机的玩家（在线托管/手动）不记
        w = self.service.world
        t = getattr(w, "item_templates", {}).get(int(it.get("index", 0) or 0))
        self._log_event(pilot, p, "item_broken",
                        slot=slot, slotName=SLOT_NAMES[slot] if slot < len(SLOT_NAMES) else str(slot),
                        item=t.name if t else it.get("name", "?"),
                        duraMax=int(it.get("durabilityMax", 0) or 0),
                        map=p.map.name if p.map else "", x=p.x, y=p.y,
                        deaths=pilot.deaths, supply=pilot.supply_state)

    # ---- 运行日志（pyserver/afk_log.py）--------------------------------

    def _log_config(self) -> tuple[bool, Any, int]:
        cfg = self.service.config
        enabled = bool(int(getattr(cfg, "afk_log_enabled", 1)))
        log_dir = getattr(cfg, "afk_log_dir", None)
        if log_dir is None:
            log_dir = self.service.config.root / "data" / "afk-logs"
        interval = max(0, int(getattr(cfg, "afk_log_sample_minutes", 1)))
        return enabled, log_dir, interval

    def _open_log(self, p):
        """为一次修炼会话开日志；关闭或打开失败返回 None（挂机照常跑）。"""
        enabled, log_dir, _ = self._log_config()
        if not enabled:
            return None
        try:
            return AfkSessionLog(log_dir,
                                 getattr(p, "name", "") or "",
                                 getattr(p, "character_id", 0) or 0)
        except Exception as e:
            print(f"[afk] 日志打开失败 {getattr(p, 'name', '?')}: "
                  f"{type(e).__name__}: {e}")
            return None

    def _log_reject(self, p, stage: str, reason: str, cur_map: str = "",
                    plan: dict | None = None) -> None:
        """开启/续挂被拒时记一条 reject。

        ``stage`` 标明拒绝发生在哪个环节（request_start / promote / resume），
        日后可以按 reason 聚合出「哪道门槛最常挡住玩家」，作为调整
        ``afk.minLevel`` / ``excludedMaps`` / 每日额度的依据。
        被拒时没有存活会话，这里开一个一次性写入器、写完即关。
        """
        enabled, log_dir, _ = self._log_config()
        if not enabled:
            return
        try:
            log = AfkSessionLog(log_dir, getattr(p, "name", "") or "",
                                getattr(p, "character_id", 0) or 0)
            log.reject(now_ms(), stage, reason, map=cur_map or "",
                       level=getattr(p, "level", 0) or 0,
                       plan=dict(plan) if plan else None)
            log.close()
        except Exception:
            pass          # 日志问题绝不能反过来影响拒绝流程本身


    # ---- 接口面（AutoPilot 决策循环会调用） -----------------------------

    def get(self, p) -> OfflinePilot | None:
        return self._pilots.get(p.id) if p is not None else None

    def discard(self, player_id: int) -> None:
        """决策循环发现角色不在世界（已被移除）——收尾清 pilot。"""
        pilot = self._pilots.pop(player_id, None)
        if pilot is not None:
            pilot.active = False
            # 角色已不在世界，拿不到 p，只能直接关文件避免句柄泄漏
            self._log_close(pilot)

    def push(self, player_id: int, now: int, force: bool = False) -> None:
        """离线没有客户端可推，只同步 pushed_status 避免重复字符串比较；
        有 GM 观战时把状态文案实时转发过去（走 set_status 的节流，不会刷屏）。"""
        pilot = self._pilots.get(player_id)
        if pilot is not None:
            pilot.pushed_status = pilot.status
            pilot.last_state_at = now
            self._notify_watchers(player_id, pilot.status)

    # ---- GM 观战 --------------------------------------------------------

    def _notify_watchers(self, player_id: int, text: str) -> None:
        """把一条动态推给该代理的所有观战 GM；GM 已下线的顺手清掉。"""
        gids = self._watchers.get(player_id)
        if not gids:
            return
        w = self.service.world
        p = w.actor(player_id)
        prefix = f"[观战] {p.name if p is not None else '?'}: "
        for gid in list(gids):
            g = next((q for q in w.players() if q.id == gid), None)
            if g is None:
                gids.discard(gid)
            else:
                w.send_system(g, prefix + text)
        if not gids:
            self._watchers.pop(player_id, None)

    def watch_start(self, gm, name: str) -> str:
        """GM 开始实时跟踪一个离线代理的状态流。"""
        p = self.service.world.player(name)
        if p is None or p.id not in self._pilots:
            return f"角色 {name} 当前不在离线修炼中（@离线 list 查看）。"
        self._watchers.setdefault(p.id, set()).add(gm.id)
        return f"开始观战 {name}：{self._pilots[p.id].status}\n（再发一次 @离线 watch 停止）"

    def watch_stop(self, gm) -> str:
        stopped: list[str] = []
        for pid, gids in list(self._watchers.items()):
            if gm.id not in gids:
                continue
            gids.discard(gm.id)
            if not gids:
                self._watchers.pop(pid, None)
            a = self.service.world.actor(pid)
            stopped.append(a.name if a is not None else "?")
        if not stopped:
            return "当前没有观战中的离线代理。"
        return f"已停止观战：{'、'.join(stopped)}。"

    def push_state(self, p, preset: str | None = None, reason: str = "",
                   ok: bool = True) -> None:
        pass

    def disable(self, p, reason: str) -> None:
        """停机入口（决策循环熔断 / 玩家上线接管都汇到这里）。"""
        pilot = self._pilots.pop(p.id, None) if p is not None else None
        if pilot is None:
            return
        pilot.active = False
        pilot.reason = reason
        pilot.status = "已停止"
        # 停机兜底：装备若还躺在背包（修理流程被打断），结算前先穿回去，
        # 免得玩家下次登录看到自己「裸装」站着
        try:
            w2 = self.service.world
            # GameWorld.players 是**方法**（返回所有在线玩家列表），不是字典；
            # 要按 id 取就用 actor(id)。之前写成 w2.players.get(...) 会抛
            # AttributeError，被下面 except 吞掉 → 兜底穿回形同不存在。
            p2 = w2.actor(p.id) or p
            if p2 is not None:
                pilot._maint_reclaim(self.service, w2, p2)
        except Exception as e:
            print(f"[afk] 停机身装备兜底失败 id={getattr(p, 'id', '?')}: "
                  f"{type(e).__name__}: {e}")
        self._notify_watchers(p.id, f"已停止：{reason}")
        self._watchers.pop(p.id, None)
        pilot.on_disabled(reason)
        self._settle(p, pilot, reason)

    def handle_death(self, p, pilot: OfflinePilot) -> None:
        """死亡处理（已拍板：自动复活 + 连死熔断）。

        掉落已在 ``world.kill_player`` 里按原版结算；这里把角色按登录复活的
        同一规则（UsrEngn.pas:576-600：回出生点 ±2、HP=14）原地拉起继续挂。
        """
        cfg = self.service.config
        pilot.deaths += 1
        self._log_event(pilot, p, "death", deaths=pilot.deaths,
                        limit=max(1, int(cfg.afk_death_stop)),
                        level=p.level,
                        map=p.map.name if p.map else "", x=p.x, y=p.y,
                        hp=p.hp, maxHp=p.max_hp,
                        supply=pilot.supply_state, remaining=pilot.remaining)
        if pilot.deaths >= max(1, int(cfg.afk_death_stop)):
            self.disable(p, f"死亡 {pilot.deaths} 次，离线修炼已停止（防止药尽送死）")
            return
        w = self.service.world
        if p.pk_point >= RED_NAME_PK_POINT:
            home = w.get_or_load_map("3") or w.default_map
            hx, hy = 845, 674
        else:
            home = w.get_or_load_map(p.home_map) or w.default_map
            hx, hy = p.home_x, p.home_y
        x = max(0, min(home.width - 1, hx - 2 + (p.id % 5)))
        y = max(0, min(home.height - 1, hy - 2 + (p.id // 5 % 5)))
        p.dead = False
        p.alive = True
        p.poison_ticks = 0
        p.inc_health = p.inc_spell = 0
        p.target_id = -1
        if w.space_move(p, home.name, x, y) is not None:
            w.broadcast_entity_add(p)
        p.hp, p.mp = max(14, p.max_hp // 10), 0
        p.recompute(w)
        # 复活后重置熔断窗口：死亡结算本身不算「无进展」。
        pilot.last_exp = p.exp
        pilot.last_bag = len(p.bag)
        pilot.last_gold = p.gold
        pilot.last_progress_at = now_ms()
        pilot.path.clear()
        pilot.path_key = ()
        pilot.plan = None
        pilot.target_id = 0
        pilot.loot_id = 0
        pilot.loot_until = 0
        pilot.unreachable.clear()
        pilot.kite_until = 0
        pilot.kite_target_id = 0
        # 补给被死亡打断：路线作废，从复活点重算。卖/买中断回退到赶路状态
        # （复活多半已在城内，GOTO_TOWN 立即到达，接着卖/买）；赶路状态保持，
        # 状态机本来就会按当前位置重新规划门序列。
        if pilot.supply_state:
            # §296 P2-7：死亡可能打断「脱下→修理→穿回」，装备还躺在背包里
            # 裸装——先穿回再回退状态（handle_death 原本没有这一步）。
            pilot._maint_reclaim(self.service, w, p)
            pilot.supply_route = []
            pilot.supply_leg_try = 0
            pilot.supply_npc_id = 0
            if pilot.supply_state in (SUPPLY_SELL, SUPPLY_BUY,
                                      SUPPLY_MAINT_TRAVEL,
                                      SUPPLY_MAINT_RETURN):
                pilot.supply_state = SUPPLY_GOTO_TOWN
                pilot.supply_since = now_ms()
        pilot.set_status(f"死亡复活 · 剩余 {pilot.deaths}/{cfg.afk_death_stop} 次", now_ms(), force=True)

    # ---- 在线配置入口（WS `afk` 消息） ---------------------------------

    def request_start(self, p, minutes: int, preset: str,
                      ignore_dc: bool = False) -> tuple[bool, str, dict]:
        """在线时配置离线修炼计划；下线瞬间生效。

        ``preset`` 支持本服定制的 ``mine`` / ``mine:<档位>`` 编码，
        用于选择「挖矿」模式；旧前端传普通档位时行为完全不变。
        """
        cfg = self.service.config
        info = self.state_info(p)
        mode, key = parse_afk_preset(preset)
        ok, why = self._validate_start(p, info, minutes, mode)
        if not ok:
            self._log_reject(p, "request_start", why,
                             p.map.name if p.map is not None else "")
            return False, why, info
        minutes = int(minutes)
        clipped = min(minutes, info["balance"], info["dailyRemaining"])
        p.afk_plan = {"minutes": clipped, "preset": key, "mode": mode,
                      "ignoreDc": bool(ignore_dc)}
        info = self.state_info(p)
        note = ""
        if clipped < minutes:
            note = f"（原计划 {minutes} 分钟，受余额/今日额度限制缩减）"
        dc_note = "，无视保护" if ignore_dc else ""
        mode_note = "（挖矿模式）" if mode == AFK_MODE_MINE else ""
        return True, (f"已设定离线修炼计划：下线后自动修炼 {clipped} 分钟"
                      f"（{PRESETS[key]['name']}档{dc_note}）{mode_note}{note}。"), info

    def _validate_start(self, p, info: dict, minutes: int,
                        mode: str = AFK_MODE_HUNT) -> tuple[bool, str]:
        """在线配置阶段的全部门禁；返回 (ok, 拒绝原因)。

        抽成独立方法是为了让 ``request_start`` 只在返回原因处写一次日志，
        不用在六个 return 分支上各贴一行 ``_log_reject``。
        """
        cfg = self.service.config
        cur_map = p.map.name if p.map is not None else ""
        if p.map is None or cur_map in cfg.afk_excluded_maps:
            return False, (f"当前地图（{cur_map or '未知'}）禁止离线修炼，"
                           f"请换到允许的地图。")
        if mode == AFK_MODE_MINE and cur_map not in BIQI_MINE_MAPS:
            return False, "挖矿模式只能在比奇矿区（D401~D406/D411~D416）开启。"
        if p.level < cfg.afk_min_level:
            return False, (f"等级不足：当前 {p.level} 级，"
                           f"离线修炼需要 {cfg.afk_min_level} 级以上。")
        if getattr(p, "dead", False) or not p.alive:
            return False, "角色已死亡，无法开启离线修炼。"
        if int(minutes) <= 0:
            return False, "修炼时长无效（计划时长必须大于 0）。"
        balance = info["balance"]
        if balance < 10:
            return False, (f"修炼时长余额不足：仅剩 {balance} 分钟（至少 10 分钟），"
                           f"请找比奇城的玛法领路人领取。")
        if info["dailyRemaining"] < 10:
            return False, (f"今日修炼额度已用完：已用 {info['usedToday']}/"
                           f"{info['dailyLimit']} 分钟，明天再来。")
        if min(int(minutes), balance, info["dailyRemaining"]) < 10:
            # 计划值本身够 10 分钟，这里只可能是余额/额度把它压下来了
            return False, (f"可用时长不足 10 分钟：余额 {balance} 分钟、"
                           f"今日剩 {info['dailyRemaining']} 分钟。")
        return True, ""

    def request_stop(self, p) -> tuple[bool, str, dict]:
        if getattr(p, "afk_plan", None) is None:
            return False, "没有待生效的离线修炼计划。", self.state_info(p)
        p.afk_plan = None
        return True, "已取消离线修炼计划。", self.state_info(p)

    def remote_start(self, rec: dict, map_id: str, minutes: int,
                     mode: str = AFK_MODE_HUNT) -> tuple[bool, str]:
        """挂机后台免登录启动（docs/AFK-ADVANCED-PLAN.md §功能1，2026-12-10）。

        复用 ``resume_from_db`` 验证过的代理进世界路径：
        ``_do_enter(NullSession)`` → ``change_map`` 到白名单图随机可走点 →
        设定 ``afk_plan`` → ``promote()``。门禁/预扣/会话/日志全部汇到
        promote，与游戏内「下线自动开始」语义完全一致——只是触发方从
        「断线瞬间」换成「网页点击」。调用方（afk_dash）已做归属、
        白名单、VIP/等级校验；这里复检 promote 的硬条件（等级/名额/余额），
        拒绝原因即时返回，失败则把角色放回原存档位再退场，零副作用。
        """
        world, db, cfg = self.service.world, self.service.db, self.service.config
        name = rec["name"]
        if world.player(name) is not None:
            return False, "角色当前在线或已在修炼中，请先在游戏内处理。"
        if int(rec["level"]) < cfg.afk_min_level:
            return False, (f"等级不足：当前 {rec['level']} 级，离线修炼需要 "
                           f"{cfg.afk_min_level} 级以上。")
        if len(self._pilots) >= cfg.afk_max_agents:
            return False, (f"全服离线修炼名额已满：{len(self._pilots)}/"
                           f"{cfg.afk_max_agents}，稍后再试")
        if sum(1 for q in self._pilots.values()
               if q and self._pilot_map(q) == map_id) >= cfg.afk_per_map_limit:
            return False, (f"该地图名额已满（{cfg.afk_per_map_limit} 个上限），"
                           f"换张地图或稍后再试")
        afk = db.get_afk(int(rec["id"]))
        used_today = afk["used_minutes"] if afk["used_date"] == today() else 0
        daily_left = max(0, cfg.afk_daily_minutes - used_today)
        clipped = min(int(minutes), afk["balance"], daily_left)
        if clipped < 10:
            return False, (f"可用时长不足 10 分钟：余额 {afk['balance']}、"
                           f"今日剩 {daily_left}、请求 {int(minutes)}。"
                           f"可先在下方签到领取时长。")
        gm = world.get_or_load_map(map_id)
        if gm is None:
            return False, f"地图 {map_id} 不存在或无法加载。"
        if mode == AFK_MODE_MINE and map_id not in BIQI_MINE_MAPS:
            return False, "挖矿模式只能选择比奇矿区（D401~D406/D411~D416）。"
        ns = NullSession(rec["account_id"], "")
        try:
            # deliver_afk_reports=False：后台只是把角色「搬」进世界，不是登录，
            # 不能顺手把待读报告标记已投递（玩家下次真登录还要在游戏里看到）。
            self.service._do_enter(ns, name, deliver_afk_reports=False)
        except Exception as e:
            return False, f"载入角色失败：{type(e).__name__}: {e}"
        p = world.player(name)
        if p is None:
            return False, "载入角色失败（世界中找不到该角色）。"
        orig = (p.map.name if p.map else "", p.x, p.y)
        # 存档位不在目标图 → 先搬过去；已在目标图 → 保留存档位原地开挂。
        need_prep = orig[0] != gm.name
        if need_prep:
            x, y = hunting_landing(world, gm)
            world.change_map(p, gm.name, x, y)
        p.afk_plan = {"minutes": clipped, "preset": DEFAULT_PRESET,
                      "mode": mode, "ignoreDc": False, "remote": True}
        if self.promote(p):
            title = world.map_titles.get(gm.name, gm.name)
            note = ""
            # 「启动准备」（用户 2026-12-10）：角色原本不在目标区域时，先按
            # 正常挂机补给闭环回补给城清理背包/修装备/买补给，再走回猎场锚点
            # 开打——与挂中途的补给完全同一条状态机，只是触发方是网页点击。
            # 准备耗时计入修炼分钟（回城本来就是挂机成本的一部分）。
            pilot = self._pilots.get(p.id)
            if pilot is not None and need_prep and pilot._supply_enabled(self.service):
                try:
                    pilot._supply_begin(self.service, world, p, now_ms(),
                                        "远程启动准备")
                    note = "角色不在目标区域，先回城准备（清包/修装备/买补给）再开挂。"
                except Exception as e:
                    print(f"[afk] {name} 启动准备触发失败: {type(e).__name__}: {e}")
            mode_note = "（挖矿模式）" if mode == AFK_MODE_MINE else ""
            return True, f"已在「{title}」启动离线修炼 {clipped} 分钟{mode_note}。{note}"
        # promote 复检拒绝（加载瞬间的竞态）：回原位、落库、退场。
        p.afk_plan = None
        back = world.get_or_load_map(orig[0]) if orig[0] else None
        if back is not None:
            world.change_map(p, back.name, orig[1], orig[2])
        self.service.persist(p)
        world.remove_player(p)
        return False, "启动被最终校验拒绝（原因已写入修炼报告，下次登录可见）。"

    def state_info(self, p) -> dict:
        cfg = self.service.config
        db = self.service.db
        afk = db.get_afk(p.character_id)
        used_today = afk["used_minutes"] if afk["used_date"] == today() else 0
        balance = afk["balance"]
        claimable = (afk["claim_count"] < cfg.afk_claim_per_day
                     or afk["claim_date"] != today())
        plan = getattr(p, "afk_plan", None)
        pilot = self._pilots.get(p.id)
        mode = (dict(plan or {}).get("mode") or
                (pilot.mode if pilot is not None else AFK_MODE_HUNT))
        return {
            "balance": balance,
            "claimToday": afk["claim_count"] if afk["claim_date"] == today() else 0,
            "claimPerDay": cfg.afk_claim_per_day,
            "claimable": claimable,
            "claimMinutes": cfg.afk_claim_minutes,
            "poolCap": cfg.afk_pool_cap_minutes,
            "usedToday": used_today,
            "dailyLimit": cfg.afk_daily_minutes,
            "dailyRemaining": max(0, cfg.afk_daily_minutes - used_today),
            "minLevel": cfg.afk_min_level,
            "excludedMaps": list(cfg.afk_excluded_maps),
            "maxAgents": cfg.afk_max_agents,
            "perMapLimit": cfg.afk_per_map_limit,
            "running": len(self._pilots),
            "plan": dict(plan) if plan else None,
            "mode": mode,
            "active": bool(pilot),
        }

    # ---- 下线接管 / 登录交还 -------------------------------------------

    def promote(self, p) -> bool:
        """下线瞬间接管：配置了计划的角色留在世界继续打怪。

        返回 True 表示已接管（调用方跳过 persist/remove_player）。
        门禁在下线时复检：玩家可能断线前换到了黑名单图 / 等级被重置。
        """
        plan = getattr(p, "afk_plan", None)
        if not plan:
            return False
        p.afk_plan = None
        cfg = self.service.config
        reason = ""
        # 每条拒绝都要写清「卡在哪、差多少、上限多少」，玩家看报告才知道怎么改。
        # 旧文案只有「等级低于门槛」「名额已满」这类结论，玩家无法判断要升多少级、
        # 是哪个名额满了，实测反馈「拒绝原因没写好」。
        cur_map = p.map.name if p.map is not None else ""
        if p.map is None or cur_map in cfg.afk_excluded_maps:
            reason = (f"下线时所在地图（{cur_map or '未知'}）禁止离线修炼，"
                      f"请换到允许的地图再下线")
        elif p.level < cfg.afk_min_level:
            reason = (f"等级不足：当前 {p.level} 级，离线修炼要求 "
                      f"{cfg.afk_min_level} 级")
        elif len(self._pilots) >= cfg.afk_max_agents:
            reason = (f"全服离线修炼名额已满：{len(self._pilots)}/"
                      f"{cfg.afk_max_agents}，稍后再试")
        elif sum(1 for q in self._pilots.values()
                 if q and self._pilot_map(q) == cur_map) >= cfg.afk_per_map_limit:
            reason = (f"当前地图（{cur_map}）名额已满："
                      f"{cfg.afk_per_map_limit} 个上限，换张地图或稍后再试")
        mode, preset_key = parse_afk_preset(plan.get("preset", DEFAULT_PRESET))
        # 网页/WS 显式给的 mode 优先；旧计划没有该字段时按 preset 前缀判定。
        mode = str(plan.get("mode") or mode)
        if mode == AFK_MODE_MINE and cur_map not in BIQI_MINE_MAPS:
            reason = "挖矿模式只能在比奇矿区开启（当前图不符合）。"
        minutes = int(plan.get("minutes", 0))
        afk = self.service.db.get_afk(p.character_id)
        used_today = afk["used_minutes"] if afk["used_date"] == today() else 0
        daily_left = max(0, cfg.afk_daily_minutes - used_today)
        minutes = min(minutes, afk["balance"], daily_left)
        if not reason and minutes < 10:
            # 三个上限到底撞了哪个：余额 / 每日额度 / 计划值。旧实现统一报
            # 「可用修炼时长不足 10 分钟」，玩家分不清是该领取还是等明天。
            if afk["balance"] < 10:
                reason = (f"修炼时长余额不足：仅剩 {afk['balance']} 分钟，"
                          f"请找比奇城的玛法领路人领取")
            elif daily_left < 10:
                reason = (f"今日修炼额度已用完：已用 {used_today}/"
                          f"{cfg.afk_daily_minutes} 分钟，明天再来")
            else:
                reason = (f"可用时长不足 10 分钟：余额 {afk['balance']}、"
                          f"今日剩 {daily_left}、计划 {int(plan.get('minutes', 0))}")
        if reason:
            self._report(p.character_id, now_ms(), now_ms(), 0, 0, 0, 0, 0,
                         f"离线修炼未能开启：{reason}",
                         notice="未开始的计划不扣除时长，可重新设置")
            # 拒绝原因入日志：日后可统计「哪类拒绝最多」（等级/地图/名额/时长），
            # 作为调整门槛的依据。
            self._log_reject(p, "promote", reason, cur_map, plan)
            return False
        # 预扣余额 → 会话落库 → 假会话顶替真会话 → 代理开跑
        db = self.service.db
        db.save_afk(p.character_id, afk["balance"] - minutes,
                    afk["claim_date"], afk["claim_count"], afk["used_date"],
                    afk["used_minutes"])
        db.start_afk_session(p.character_id, p.map.name, p.x, p.y,
                             encode_afk_preset(mode, preset_key), minutes)
        p.session = NullSession(p.account_id, "")
        p.session.player_name = p.name
        p.afk_offline = True
        pilot = OfflinePilot(self, p.id, preset=preset_key, mode=mode,
                             ignore_monster_dc=bool(plan.get("ignoreDc", False)),
                             started_at=now_ms(),
                             exp_start=p.exp, level_start=p.level,
                             max_exp_start=p.max_exp, gold_start=p.gold,
                             last_exp=p.exp, last_bag=len(p.bag),
                             last_gold=p.gold, last_progress_at=now_ms(),
                             remaining=minutes)
        pilot.log = self._open_log(p)
        pilot.log_at = pilot.log_exp = pilot.log_kills = pilot.log_gold = 0
        pilot.target_map = p.map.name if p.map else ""   # §296 猎场=下线时的图
        self._log_event(pilot, p, "session_start",
                        preset=pilot.preset, mode=pilot.mode, plan=minutes,
                        level=p.level, exp=p.exp, gold=p.gold,
                        hp=p.hp, maxHp=p.max_hp,
                        map=p.map.name if p.map else "", x=p.x, y=p.y,
                        bag=len(p.bag))
        self._pilots[p.id] = pilot
        return True

    # ---- 零进展恢复：下线等刷新 → 定时重新上线 -------------------------
    def _begin_rest(self, pilot: OfflinePilot, p, now: int) -> None:
        """长时间无进展 → 角色退场休息，会话保持 running、时长暂停扣。

        地图在最后一名玩家离开 5 分钟后整图清怪（world.MON_DESPAWN_MS），
        重新进图时 `player_entered` 满编重刷——这是「杀太快刷太慢」的兜底：
        不改动全服刷怪表，只让卡在空图的那一个角色等刷新。
        """
        cfg = self.service.config
        minutes = max(1, int(getattr(cfg, "afk_stall_relogin_minutes", 15)))
        pilot.rest_count += 1
        pilot.rest_until = now + minutes * 60_000
        pilot.rest_name = p.name
        pilot.rest_player = p
        pilot.active = False
        # 中断中的补给/寻路状态全部作废，回来后从当前位置重新决策。
        pilot.supply_state = ""
        pilot.supply_route = []
        pilot.path.clear()
        pilot.path_key = ()
        pilot.plan = None
        pilot.target_id = pilot.loot_id = 0
        pilot.unreachable.clear()
        self._log_event(pilot, p, "rest_begin", reason="长时间没有获得经验",
                        minutes=minutes, count=pilot.rest_count,
                        status=pilot.status, map=p.map.name if p.map else "",
                        x=p.x, y=p.y, anchor=[pilot.anchor_map, pilot.anchor_x,
                                              pilot.anchor_y],
                        remaining=pilot.remaining)
        pilot.set_status(f"下线等待地图刷新 · {minutes} 分钟后继续", now, force=True)
        w = self.service.world
        self.service.persist(p)          # 保留经验/背包/坐标，重登按存档恢复
        gm = p.map
        w.remove_player(p)
        if gm is not None:
            w.broadcast_around(gm, {"type": "entityRemove", "id": p.id},
                               p.x, p.y, getattr(w, "SIGHT_RANGE", 12))
        print(f"[afk] {p.name} 零进展，下线 {minutes} 分钟等刷新"
              f"（第 {pilot.rest_count} 次，剩 {pilot.remaining} 分钟）")

    def _resume_rest(self, pilot: OfflinePilot, now: int) -> None:
        """休整计时到：重新进图继续这一轮；会话/经验/击杀全部沿用。"""
        old_pid = pilot.player_id
        name = pilot.rest_name
        old = pilot.rest_player
        ns = NullSession(getattr(old, "account_id", 0), "")
        ns.player_name = name
        try:
            self.service._do_enter(ns, name)
        except Exception as e:
            print(f"[afk] {name} 休整后上线失败: {type(e).__name__}: {e}")
            self._disable_resting(pilot, f"休整后重新上线失败：{e}")
            return
        p = self.service.world.player(name)
        if p is None:
            self._disable_resting(pilot, "休整后重新上线失败：角色不存在")
            return
        p.afk_offline = True
        self._pilots.pop(old_pid, None)
        pilot.player_id = p.id
        pilot.rest_until = 0
        pilot.rest_name = ""
        pilot.rest_player = None
        pilot.active = True
        pilot.last_exp, pilot.last_bag, pilot.last_gold = p.exp, len(p.bag), p.gold
        pilot.last_progress_at = now
        pilot.travel_grace = 0
        pilot.target_id = pilot.loot_id = 0
        pilot.path.clear()
        pilot.path_key = ()
        pilot.plan = None
        self._pilots[p.id] = pilot
        watches = self._watchers.pop(old_pid, None)
        if watches:
            self._watchers[p.id] = watches
        pilot.set_status("刷新等待结束 · 重新上线继续修炼", now, force=True)
        # 本次 tick 的分钟账期从重登时刻重新起算：休整期间的那些分钟不该
        # 一回来就被立刻扣掉（_last_charge_at 在休息期间必然已过期）。
        self._last_charge_at = now
        self._log_event(pilot, p, "rest_end", count=pilot.rest_count,
                        map=p.map.name if p.map else "", x=p.x, y=p.y,
                        remaining=pilot.remaining)
        print(f"[afk] {name} 休整结束，重新上线继续修炼（剩 {pilot.remaining} 分钟）")

    def _disable_resting(self, pilot: OfflinePilot, reason: str) -> None:
        """休整期重登失败等异常：按普通停机结算，别把会话挂成僵尸。"""
        p = pilot.rest_player
        self._pilots.pop(pilot.player_id, None)
        pilot.active = False
        pilot.reason = reason
        pilot.status = "已停止"
        pilot.rest_until = 0
        self._watchers.pop(pilot.player_id, None)
        if p is not None:
            self._settle(p, pilot, reason)
        else:
            self._settle_row_only(p)

    def takeover(self, name: str) -> bool:
        """玩家上线接管：结算正在运行的离线会话并移除离线角色。

        返回 True = 原本在线（离线代理），已清理，调用方可正常进游戏。
        休整中的角色不在世界里，也要按名字找到 pilot 结算，否则玩家一
        登录就会出现「旧会话还在后台跑、时长继续扣」的僵尸单。
        """
        p = self.service.world.player(name)
        if p is None:
            for pilot in list(self._pilots.values()):
                if pilot.rest_until and pilot.rest_name == name:
                    old = pilot.rest_player
                    self._pilots.pop(pilot.player_id, None)
                    pilot.active = False
                    pilot.reason = "角色上线，本次修炼正常结束"
                    pilot.status = "已停止"
                    pilot.rest_until = 0
                    self._watchers.pop(pilot.player_id, None)
                    if old is not None:
                        self._settle(old, pilot, pilot.reason)
                    else:
                        self._settle_row_only(old)
                    return True
            return False
        if not getattr(p, "afk_offline", False):
            return False
        pilot = self._pilots.get(p.id)
        # 玩家主动上线是**正常收工**，不是失败。reason 写「结束原因」供报告
        # 显示；旧文案「玩家上线，离线修炼结束」读起来像被拒绝，也导致
        # 结算报告里 minutes>0 的正常记录被误认为是异常。
        reason = "角色上线，本次修炼正常结束"
        if pilot is not None:
            self._pilots.pop(p.id, None)
            pilot.active = False
            pilot.reason = reason
            self._settle(p, pilot, reason)
        else:
            self._settle_row_only(p)
        return True

    # ---- 登录下发报告 ---------------------------------------------------

    def on_login(self, p) -> None:
        db = self.service.db
        reports = db.pending_afk_reports(p.character_id)
        if not reports:
            return
        db.mark_afk_reports_delivered(p.character_id)
        for rep in reports:
            minutes = int(rep["minutes"])
            if minutes <= 0:
                text = f"[离线修炼] {rep['notice'] or rep['reason']}"
            else:
                text = (f"[离线修炼] 本次修炼 {minutes} 分钟："
                        f"经验 +{rep['exp_gained']}，击杀 {rep['kills']}，"
                        f"金币 {'+' if rep['gold_delta'] >= 0 else ''}{rep['gold_delta']}，"
                        f"死亡 {rep['deaths']} 次。{rep['notice'] or rep['reason']}")
            self.service.world.send_system(p, text)
        p.session.send_json({"type": "afkReport",
                             "reports": [{k: rep[k] for k in
                                          ("started_at", "ended_at", "minutes",
                                           "exp_gained", "kills", "gold_delta",
                                           "deaths", "reason", "notice")}
                                         for rep in reports]})

    # ---- tick：分钟记账 / 周期落库 -------------------------------------

    def tick(self, now: int) -> None:
        if not self._pilots:
            return
        for pilot in list(self._pilots.values()):
            if pilot.rest_until:
                # 休整中的角色已退出世界：不跑决策、不扣时长，只等计时到点重登。
                if now >= pilot.rest_until:
                    self._resume_rest(pilot, now)
                continue
            try:
                pilot.tick(now)
            except Exception as e:
                print(f"[afk] tick 异常 id={pilot.player_id}: {type(e).__name__}: {e}")
                self._log_event(pilot, None, "error",
                                where="tick", type=type(e).__name__,
                                msg=str(e), status=pilot.status,
                                supply=pilot.supply_state,
                                remaining=pilot.remaining)
                self.discard(pilot.player_id)
        if now - self._last_charge_at < 60_000:
            return
        self._last_charge_at = now
        db = self.service.db
        for cid, pilot in list(self._pilots.items()):
            if pilot.rest_until:
                continue          # 等人下线等刷新期间不消耗玩家买的修炼分钟
            # 退回时间已记账在 settle；这里只递减剩余分钟（服务端停机期间不扣）。
            p = self.service.world.actor(pilot.player_id)
            if p is None:
                continue
            remaining = pilot.remaining - 1
            pilot.remaining = remaining
            db.update_afk_remaining(p.character_id, remaining, pilot.deaths,
                                    pilot.restart_bonus)
            # 运行日志采样：默认每分钟一条（afk.logSampleMinutes 可配，0=关）。
            _, _, sample_min = self._log_config()
            if sample_min and (not pilot.log_at
                               or now - pilot.log_at >= sample_min * 60_000):
                self._log_sample(pilot, p, self.service.world)
            if self._watchers.get(pilot.player_id):
                # 观战心跳：战斗平稳、状态不变时也能确认代理活着。
                self._notify_watchers(
                    pilot.player_id,
                    f"{p.map.name if p.map else '?'}({p.x},{p.y}) "
                    f"HP {p.hp}/{p.max_hp} 剩{remaining}分钟")
            if remaining <= 0:
                self.disable(p, "修炼时长已用完，离线修炼结束")
        if now - self._last_persist_at < 300_000:
            return
        self._last_persist_at = now
        for cid, pilot in list(self._pilots.items()):
            p = self.service.world.actor(pilot.player_id)
            if p is not None:
                self.service.persist(p)

    # ---- 重启续挂（含补偿） --------------------------------------------

    def resume_from_db(self) -> None:
        """服务端启动时拉起所有运行中的离线会话，并补偿重启损失。"""
        db = self.service.db
        bonus = int(self.service.config.afk_restart_bonus_minutes)
        for row in db.running_afk_sessions():
            rec = db.find_character_by_id(row["character_id"])
            if rec is None:
                db.settle_afk_session(row["character_id"], "orphan")
                continue
            # 真人已经在线（不可能，服务端刚启动）→ 跳过；保险起见查一下。
            if self.service.world.player(rec["name"]) is not None:
                continue
            remaining = int(row["remaining_minutes"]) + bonus
            ns = NullSession(rec["account_id"], "")
            try:
                self.service._do_enter(ns, rec["name"])
            except Exception as e:
                print(f"[afk] 续挂进图失败 {rec['name']}: {type(e).__name__}: {e}")
                db.settle_afk_session(row["character_id"], "resume_failed")
                continue
            p = self.service.world.player(rec["name"])
            if p is None:
                db.settle_afk_session(row["character_id"], "resume_failed")
                continue
            p.afk_offline = True
            mode, preset_key = parse_afk_preset(row["preset"])
            pilot = OfflinePilot(self, p.id, preset=preset_key, mode=mode,
                                 started_at=int(row["started_at"]),
                                 exp_start=p.exp, level_start=p.level,
                                 max_exp_start=p.max_exp, gold_start=p.gold,
                                 last_exp=p.exp, last_bag=len(p.bag),
                                 last_gold=p.gold, last_progress_at=now_ms(),
                                 restart_bonus=bonus, deaths=int(row["deaths"]))
            pilot.remaining = remaining
            # 猎场忠诚（§296）：会话表记的是**计划猎场图**（燕赤霞中招路径：
            # 重启瞬间存档位恰在盟重买药点，_do_enter 把人放进盟重后整轮挂机
            # 漂出猎场）。resume 一律以会话表 map_name 为猎场，tick 帧首的
            # 忠诚检查会把他传送回去。
            pilot.target_map = str(row["map_name"] or "")
            db.update_afk_remaining(p.character_id, remaining, pilot.deaths, bonus)
            pilot.log = self._open_log(p)
            self._log_event(pilot, p, "session_start", preset=pilot.preset,
                            mode=pilot.mode, resumed=True,
                            plan=remaining, bonus=bonus,
                            level=p.level, exp=p.exp, gold=p.gold,
                            hp=p.hp, maxHp=p.max_hp,
                            map=p.map.name if p.map else "", x=p.x, y=p.y,
                            bag=len(p.bag))
            self._pilots[p.id] = pilot
            notice = (f"服务器重启，离线修炼已自动续挂（剩余 {remaining} 分钟，"
                      f"含补偿 {bonus} 分钟）。") if bonus > 0 else \
                     f"服务器重启，离线修炼已自动续挂（剩余 {remaining} 分钟）。"
            db.insert_afk_report(p.character_id, int(row["started_at"]),
                                 now_ms(), 0, 0, 0, 0, 0, "服务器重启自动续挂", notice)
            print(f"[afk] 已续挂 {rec['name']}：剩余 {remaining} 分钟（补偿 {bonus}）")

    # ---- 内部 -----------------------------------------------------------

    def _pilot_map(self, pilot: OfflinePilot) -> str:
        p = self.service.world.actor(pilot.player_id)
        return p.map.name if p is not None and p.map else ""

    @staticmethod
    def _remaining_of(pilot: OfflinePilot) -> int:
        return int(pilot.remaining)

    def _exp_gained(self, w, pilot: OfflinePilot, p) -> int:
        """经验增量：本级经验 + 跨级的整级经验补齐。

        ``add_exp`` 升级时 ``Exp -= MaxExp``，本级经验不是累计值；跨级时把
        起始级剩余 + 途经整级 + 结束级已有，逐段用 ``exp_for_level`` 补齐。
        """
        from .world import exp_for_level
        if p.level == pilot.level_start:
            return max(0, p.exp - pilot.exp_start)
        if p.level < pilot.level_start:      # 不可能（经验不减级），防御
            return 0
        gained = max(0, pilot.max_exp_start - pilot.exp_start)
        for lv in range(pilot.level_start + 1, p.level):
            gained += exp_for_level(lv)
        gained += p.exp
        return gained

    def _settle(self, p, pilot: OfflinePilot, reason: str) -> None:
        """结算：退回余额、写报告、持久化角色、把角色移出世界。"""
        db = self.service.db
        afk = db.get_afk(p.character_id)
        remaining = max(0, self._remaining_of(pilot))
        planned = 0
        try:
            row = db.settle_afk_session(p.character_id)
            if row is not None:
                planned = int(row["planned_minutes"])
                remaining = min(remaining, planned)
        except Exception:
            remaining = 0
        consumed = max(0, planned - remaining)
        exp_gained = self._exp_gained(self.service.world, pilot, p)
        gold_delta = p.gold - pilot.gold_start
        # 结算收尾先记日志再动世界状态：remove_player 之后 p.map 可能已失效
        self._log_event(pilot, p, "session_end", reason=reason,
                        planned=planned, consumed=consumed,
                        remaining=remaining, expGained=exp_gained,
                        kills=pilot.kills, goldDelta=gold_delta,
                        deaths=pilot.deaths, level=p.level,
                        exp=p.exp, gold=p.gold,
                        map=p.map.name if p.map else "", x=p.x, y=p.y,
                        bag=len(p.bag), supplies=pilot.log_supplies,
                        errors=pilot.log_errors, restartBonus=pilot.restart_bonus)
        self._log_close(pilot)
        # 退回未用完的余额
        used_date = afk["used_date"] if afk["used_date"] == today() else today()
        used_minutes = (afk["used_minutes"] if afk["used_date"] == used_date else 0) + consumed
        db.save_afk(p.character_id, afk["balance"] + remaining,
                    afk["claim_date"], afk["claim_count"], used_date, used_minutes)
        notice = ("挖矿模式 · " if pilot.mode == AFK_MODE_MINE else "")
        if pilot.restart_bonus:
            notice += f"（含重启补偿 {pilot.restart_bonus} 分钟）"
        self._report(p.character_id, pilot.started_at, now_ms(), consumed,
                     exp_gained, pilot.kills, gold_delta, pilot.deaths,
                     reason, notice=notice)
        self.service.persist(p)
        self.service.world.remove_player(p)
        self.service.world.broadcast_around(
            p.map, {"type": "entityRemove", "id": p.id}, p.x, p.y,
            getattr(self.service.world, "SIGHT_RANGE", 12))
        p.afk_offline = False

    def _settle_row_only(self, p) -> None:
        """无 pilot（重启续挂后 pilot 丢失等边界）也要收掉会话行。"""
        try:
            self.service.db.settle_afk_session(p.character_id)
        except Exception:
            pass

    def _log_event(self, pilot: OfflinePilot, p, kind: str, **fields: Any) -> None:
        """安全地把一条事件写进会话日志；任何异常都吞掉（不影响挂机）。

        ``p`` 允许为 None（tick 异常那条路径角色对象可能已不可用）。
        """
        log = pilot.log
        if log is None:
            return
        try:
            log.event(kind, now_ms(), **fields)
        except Exception as e:
            pilot.log_errors += 1
            print(f"[afk] 日志写入失败 id={pilot.player_id}: "
                  f"{type(e).__name__}: {e}")

    def _log_close(self, pilot: OfflinePilot) -> None:
        log = pilot.log
        pilot.log = None
        if log is None:
            return
        try:
            log.close()
        except Exception:
            pass

    def _log_sample(self, pilot: OfflinePilot, p, w) -> None:
        """周期采样：经验/击杀/金币/等级/HP/地图/补给状态。

        字段设计目标是「事后能还原这轮挂机的运行曲线」：
        ``dExp``/``dKills``/``dGold`` 是**区间增量**（两次采样之间），
        直接聚合就能算每分钟收益；``supply``/``hpPct``/``bag`` 是瞬时状态。
        击杀明细（哪只怪、什么等级）不在这里记——每分钟一条足够定位
        「这轮为什么只打 55 只怪」，逐只记会让日志体积翻十倍。
        """
        if pilot.log is None:
            return
        exp_now = self._exp_gained(w, pilot, p)
        hp_pct = int(p.hp * 100 / max(1, p.max_hp))
        self._log_event(
            pilot, p, "sample",
            level=p.level, exp=exp_now,
            dExp=max(0, exp_now - pilot.log_exp),
            kills=pilot.kills, dKills=max(0, pilot.kills - pilot.log_kills),
            gold=p.gold, dGold=p.gold - pilot.log_gold,
            hp=p.hp, maxHp=p.max_hp, hpPct=hp_pct,
            mp=p.mp, maxMp=p.max_mp,
            map=p.map.name if p.map else "", x=p.x, y=p.y,
            bag=len(p.bag), bagFree=BAG_SIZE - len(p.bag),
            supply=pilot.supply_state, supplyFails=pilot.supply_fails,
            remaining=pilot.remaining, deaths=pilot.deaths,
            status=pilot.status,
            **sample_equip_dura(w, p),
        )
        pilot.log_at = now_ms()
        pilot.log_exp = exp_now
        pilot.log_kills = pilot.kills
        pilot.log_gold = p.gold

    def _report(self, character_id: int, started_at: int, ended_at: int,
                minutes: int, exp_gained: int, kills: int, gold_delta: int,
                deaths: int, reason: str, notice: str = "") -> None:
        self.service.db.insert_afk_report(character_id, started_at, ended_at,
                                          minutes, exp_gained, kills,
                                          gold_delta, deaths, reason, notice)

    # ---- REST 快照 ------------------------------------------------------

    def snapshot(self) -> list[dict]:
        w = self.service.world
        out = []
        for pilot in self._pilots.values():
            p = w.actor(pilot.player_id)
            if p is None:
                continue
            out.append({"name": p.name, "level": p.level, "preset": pilot.preset,
                        "status": pilot.status, "kills": pilot.kills,
                        "deaths": pilot.deaths,
                        "remaining": self._remaining_of(pilot),
                        "supply": pilot.supply_state,
                        "map": p.map.name if p.map else "",
                        "x": p.x, "y": p.y,
                        "startedAt": pilot.started_at,
                        "goldDelta": p.gold - pilot.gold_start,
                        "expGained": self._exp_gained(w, pilot, p)})
        return out

    # ---- 挂机后台（/api/dash）视图 --------------------------------------

    def dash_view(self, character_id: int, p=None) -> dict:
        """离线修炼面板数据：余额/今日用量 + 运行中实时收益 + 上次报告。

        ``p`` 是世界里找到的角色（可能是离线代理，也可能是刚下线的真人对象
        ——真人完全退场时为 None，此时余额/报告仍能从库里读，这正是本页面
        的核心场景：人不在，看挂机的账）。
        """
        cfg = self.service.config
        db = self.service.db
        afk = db.get_afk(character_id)
        used_today = afk["used_minutes"] if afk["used_date"] == today() else 0
        out = {
            "balance": afk["balance"],
            "usedToday": used_today,
            "dailyLimit": cfg.afk_daily_minutes,
            "dailyRemaining": max(0, cfg.afk_daily_minutes - used_today),
            "plan": None,
            "running": None,
            "lastReport": None,
        }
        if p is not None:
            plan = getattr(p, "afk_plan", None)
            if plan:
                out["plan"] = dict(plan)
            pilot = self._pilots.get(p.id)
            if pilot is not None:
                w = self.service.world
                out["running"] = {
                    "startedAt": pilot.started_at,
                    "preset": pilot.preset,
                    "remaining": self._remaining_of(pilot),
                    "elapsedMin": max(0, int((now_ms() - pilot.started_at) // 60_000)),
                    "kills": pilot.kills,
                    "deaths": pilot.deaths,
                    "goldDelta": p.gold - pilot.gold_start,
                    "expGained": self._exp_gained(w, pilot, p),
                    "level": p.level,
                    "status": pilot.status,
                    "supply": pilot.supply_state,
                    "map": p.map.name if p.map else "",
                    "hp": p.hp, "maxHp": p.max_hp,
                }
        rep = db.latest_afk_report(character_id)
        if rep is not None:
            out["lastReport"] = {k: rep[k] for k in
                                 ("started_at", "ended_at", "minutes", "exp_gained",
                                  "kills", "gold_delta", "deaths", "reason", "notice")}
        return out

    def dash_stop(self, p, character_id: int = 0) -> tuple[bool, str]:
        """后台「中止/取消」：运行中 → 立即结算停机；仅有待生效计划 → 取消计划。"""
        if p is None:
            # 休整期的角色已退出世界，按 charId 找得到也能中止。
            for pilot in list(self._pilots.values()):
                old = pilot.rest_player
                if (pilot.rest_until and old is not None and character_id
                        and old.character_id == character_id):
                    self._disable_resting(pilot, "后台中止离线修炼")
                    return True, "已中止休整中的离线修炼，未用完的时长已退回余额。"
            return False, "角色不在修炼中，也没有待生效计划。"
        if getattr(p, "afk_offline", False):
            if self._pilots.get(p.id) is not None:
                self.disable(p, "后台中止离线修炼")
                return True, "已中止本次修炼，未用完的时长已退回余额（报告下次登录可见）。"
        plan = getattr(p, "afk_plan", None)
        if plan is not None:
            p.afk_plan = None
            return True, "已取消待生效的离线修炼计划。"
        return False, "当前没有进行中的修炼，也没有待生效计划。"
