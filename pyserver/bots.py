"""AI Bot 玩家（活跃气氛的假人）：docs/OFFLINE-AFK-PLAN.md §4。

与离线修炼共用 AutoPilot 决策内核（打怪型 Bot 走 safe 档 + ``avoid_real_targets``
决不抢真人目标锁），城内 Bot 只做「漫游 + 台词」。特点：

* **不落库**：Bot 是虚构角色，重启按 ``gamedata/bots.json`` 重建。
* **氛围优先，效率靠后**：打得慢、说话随机，像真人新手，不做任何加速。
* **与真人交互边界**：可被 PK（走正常规则，死亡回城复活继续）、不回应交易/组队；
  聊天是纯规则触发（定时 + 随机台词库），不接 LLM。
"""
from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from .afk import NullSession
from .autopilot import (AutoPilot, POTION_INTERVAL_MS, WALK_INTERVAL_MS,
                        _find_potion, _walkable, attack_interval_ms,
                        normalize_preset)
from .handlers_combat import skill_level, spell_cost
from .world import (SIGHT_RANGE, Monster, Player, direction_delta,
                    direction_toward, now_ms)

DEFAULT_CHAT_EVERY = (180, 420)      # 台词间隔区间（秒）
REVIVE_DELAY_MS = 10_000             # Bot 死亡后躺尸几秒再回城复活
# 漫游节奏：连续走几步就歇一下，像真人在城里挂机发呆，而不是 540ms 一步永动。
# 两个值都可由 bots.json 覆盖（int 或 [lo, hi]，单位：步 / 毫秒）。
DEFAULT_WANDER_STEPS = (4, 10)
DEFAULT_WANDER_REST_MS = (3_000, 9_000)
# AutoPilot 刚驱动过移动的这段时间里，打怪 Bot 的漫游不再插手——
# 两套逻辑共用同一格移动，叠加发出就是「Bot 一直走」的观感来源。
AUTOPILOT_MOVE_MEMORY_MS = 2_000
# 挨打反击（用户 2026-11-30：Bot 被怪/被玩家砍不还手）：受击后这段时间内
# 持续反击；追人上限小于追怪上限——「不要追着玩家打，只追一小段」。
DEFEND_SIGHT = 8               # 找攻击者的扫描半径（格）
DEFEND_MEMORY_MS = 6_000       # 掉血后保持反击姿态的时长
CHASE_MONSTER_TILES = 6        # 追怪离开受击点的最大格数
CHASE_PLAYER_TILES = 3         # 追真人离开受击点的最大格数
# 站定面向真人（用户 2026-11-30 反馈：城里话痨 Bot「总是背对着玩家」——
# 取证：面向矩阵里真人绕到 Bot 西侧时 dir 冻结在上一次漫游方向，偏差 4）：
# chat 型 Bot 站着发呆且附近有真人时转身面对，像真人看路人；走路/反击中不抢方向权。
FACE_RANGE = 2                 # 真人离 Bot 不超过这么多格才回头
FACE_THINK_MS = 1_500          # 转身检查最小间隔，防玩家跑动时 Bot 来回抽风
# pilot 在此窗口内出过刀/施过法/迈过步 = 正在驱动，防反逻辑对怪不插手，
# 避免同一 Bot 两套逻辑双重出手（双倍攻速）。
PILOT_DRIVING_MS = 1_200
# ---- 通用「入侵者」行为（活动由 mod 配置，这里不含任何活动名）-------------
# 与「氛围 Bot」相反：主动找真人打架、只用背包里有限的药、药尽后不再进攻。
# 不挂 AutoPilot——那套内核 avoid_real_targets=True 且会自动补给/捡装备。
INVADER_DEFAULT_REVIVE_MS = 300_000       # 5 分钟躺尸
INVADER_DEFAULT_DETECT = 8                # 搜寻半径（客户端视野 12）
INVADER_DEFAULT_POTION_HP = 0.45          # 低于此血量比例才喝药
INVADER_SCAN_MS = 500                     # 目标扫描节流，避免每 100ms 全图扫
INVADER_EVENT_SAY_MS = 6_000              # 同一类台词的最小间隔


def _span(value: Any, default: tuple[int, int]) -> tuple[int, int]:
    """把配置项解析成 (lo, hi)，支持 int / [lo, hi] / 缺省。"""
    if value is None:
        return default
    try:
        if isinstance(value, (list, tuple)) and len(value) >= 2:
            lo, hi = int(value[0]), int(value[1])
        else:
            lo = hi = int(value)
    except (TypeError, ValueError):
        return default
    lo, hi = max(1, lo), max(1, hi)
    return (lo, hi) if lo <= hi else (hi, lo)


def _rand(span: tuple[int, int]) -> int:
    return random.randint(span[0], span[1])


def _span_int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


def _span_float(value: Any, default: float) -> float:
    try:
        f = float(value)
        return f if 0 < f < 1 else default
    except (TypeError, ValueError):
        return default


def _load_config(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return []
    return [b for b in data if isinstance(b, dict) and b.get("name")]


class BotPilot(AutoPilot):
    """打怪型 Bot 的决策循环：safe 档 + 决不抢真人目标。"""

    avoid_real_targets: bool = True     # 类级默认（slots dataclass 字段默认值）

    def adjust_cfg(self, cfg: dict) -> dict:
        adjusted = AutoPilot.adjust_cfg(self, cfg)
        adjusted["loot_sight"] = 2      # Bot 捡东西很随意（氛围优先）
        adjusted["pickup_min_price"] = 0
        return adjusted


class Bot:
    def __init__(self, manager: "BotManager", p: Player, cfg: dict):
        self.manager = manager
        self.p = p
        self.cfg = cfg
        self.mode = str(cfg.get("mode") or "chat")      # chat=城里漫游 / fight=野外打怪
        self.anchor = (p.x, p.y)
        self.wander_radius = int(cfg.get("wanderRadius") or 10)
        self.last_move_at = 0
        self.wander_steps_span = _span(cfg.get("wanderSteps"), DEFAULT_WANDER_STEPS)
        self.wander_rest_span = _span(cfg.get("wanderRestMs"), DEFAULT_WANDER_REST_MS)
        self.wander_steps_left = _rand(self.wander_steps_span)
        self.wander_rest_until = 0
        self.next_chat_at = now_ms() + random.randint(30, 120) * 1000
        self.chat_every = cfg.get("chatEvery") or DEFAULT_CHAT_EVERY
        self.lines = cfg.get("lines") or {}
        self.revive_at = 0
        self.pilot: BotPilot | None = None
        # 防反状态（_tick_defense）：HP 差判受击 + 受击点追责上限
        self.last_hp_seen = p.hp
        self.defend_until = 0
        self.defend_origin: tuple[int, int] | None = None
        self.last_defend_attack_at = 0
        self.last_defend_cast_at = 0
        self.last_defend_move_at = 0
        self.last_face_at = 0
        self.last_step_at = 0
        # 入侵者状态（mode="invader" 时才有用；其他模式零开销）
        self.origin = str(cfg.get("origin") or "config")  # mod 动态生成的 bot 不被 rebuild 清掉
        self.revive_delay_ms = _span_int(cfg.get("reviveDelayMs"),
                                         INVADER_DEFAULT_REVIVE_MS, 1_000, 3_600_000)
        self.respawn = cfg.get("respawn") if isinstance(cfg.get("respawn"), dict) else {}
        self.detect_range = _span_int(cfg.get("detectRange"),
                                      INVADER_DEFAULT_DETECT, 1, 12)
        self.potion_hp = _span_float(cfg.get("potionHp"), INVADER_DEFAULT_POTION_HP)
        self.sanctuary = [s for s in (cfg.get("sanctuary") or [])
                          if isinstance(s, dict)] if isinstance(cfg.get("sanctuary"), list) else []
        # 通用「优先活动目标」标记（mod 配 priorityEventTag，核心不含活动名）：
        # 视野内有带此 event_tag 的活动怪时优先打怪、暂停打真人，怪没了自动回落。
        self.priority_event_tag = str(cfg.get("priorityEventTag") or "")
        self.invader_target: Player | Monster | None = None
        self.invader_target_name = ""
        self.last_invader_scan_at = 0
        self.last_invader_attack_at = 0
        self.last_invader_move_at = 0
        self.last_invader_potion_at = 0
        self.retreat_until = 0
        self._say_event_at: dict[str, int] = {}

    # ---- 漫游 ----------------------------------------------------------
    def tick(self, now: int) -> None:
        p = self.p
        if getattr(p, "dead", False) or not p.alive:
            if not self.revive_at:
                self.revive_at = now + self.revive_delay_ms
            elif now >= self.revive_at:
                self.revive_at = 0
                self.manager.revive(p)
            return
        if self.mode == "invader":
            self._tick_invader(now)
            return
        if self.mode == "fight":
            self._tick_fight(now)
        if self._tick_defense(now):
            self._tick_chat(now)     # 挨打也要保持人设：台词照常
            return
        self._tick_face(now)
        self._tick_wander(now)
        self._tick_chat(now)

    # ---- 站定面向 ------------------------------------------------------
    def _tick_face(self, now: int) -> None:
        """站着发呆时转身面对附近真人（用户 2026-11-30：城里话痨 Bot 总是
        背对玩家——修复前 dir 冻结在上一次迈步方向，绕到侧面/背面 Bot 无感知）。

        边界：
        * 只 chat 型——fight 型移动/朝向归 AutoPilot，反击朝向归 _tick_defense；
        * 刚迈过步不转身（`_tick_wander` 走出去才算迈步，撞墙空拍不算），
          避免「人往前走、脸朝后」的太空步；
        * 玩家同格（direction_toward 回退原 dir）或朝向已对，都不发广播。
        """
        if self.mode != "chat":
            return
        p = self.p
        if p.map is None or now - self.last_face_at < FACE_THINK_MS:
            return
        if now - self.last_step_at < WALK_INTERVAL_MS * 2:
            return
        self.last_face_at = now
        w = self.manager.service.world
        best, best_d = None, FACE_RANGE + 1
        for a in w.nearby(p.map, p.x, p.y, FACE_RANGE):
            if (a is p or not isinstance(a, Player) or getattr(a, "is_bot", False)
                    or a.session is None or not a.alive
                    or getattr(a, "dead", False)):
                continue
            d = max(abs(p.x - a.x), abs(p.y - a.y))
            if d < best_d:
                best, best_d = a, d
        if best is None:
            return
        d = direction_toward(p.x, p.y, best.x, best.y, p.dir)
        if d != p.dir:
            p.dir = d
            w.broadcast_move(p)

    # ---- 挨打反击 ------------------------------------------------------
    def _pilot_driving(self, now: int) -> bool:
        """fight 型 Bot 的 AutoPilot 最近是否真的在下令（出刀/施法/迈步）。"""
        pilot = self.manager.service.autopilot.get(self.p)
        if pilot is None or not pilot.active:
            return False
        last = max(getattr(pilot, "last_attack_at", 0),
                   getattr(pilot, "last_cast_at", 0),
                   getattr(pilot, "last_move_at", 0))
        return 0 <= now - last < PILOT_DRIVING_MS

    def _find_attacker(self) -> Player | Monster | None:
        """找正在攻击自己的活物：服务端每条扣血链路都会把攻击者的
        ``target_id`` 指向 Bot（怪 600ms 刷新一次，玩家在 handler 里置位）。"""
        p = self.p
        if p.map is None:
            return None
        w = self.manager.service.world
        best, best_d = None, 10 ** 9
        for a in w.nearby(p.map, p.x, p.y, DEFEND_SIGHT):
            if a is p or getattr(a, "target_id", -1) != p.id:
                continue
            if isinstance(a, Monster):
                if a.master_id >= 0:
                    continue        # 宝宝贴主人是常态，不算袭击者
            elif isinstance(a, Player):
                if a is p or getattr(a, "is_bot", False) or a.session is None:
                    continue        # 只认真人；别的 Bot/已离线的锁不追
            else:
                continue
            d = max(abs(p.x - a.x), abs(p.y - a.y))
            if d < best_d:
                best, best_d = a, d
        return best

    def _defend_cast(self, now: int, a: Player | Monster) -> bool:
        """法师 Bot 的远程反击：只会火球(1)，够用且不必复制 _mage_fire
        的整套选招逻辑。返回 True = 本 tick 已被施法占用。"""
        p = self.p
        w = self.manager.service.world
        if p.job != 1 or 1 not in p.skills or max(abs(p.x - a.x), abs(p.y - a.y)) > 8:
            return False
        t = w.magic_templates.get(1)
        if t is None:
            return False
        if now - p.skill_cooldown.get(1, 0) < t.delay:
            return False
        if now - self.last_defend_cast_at < max(t.delay, 700):
            return False
        if p.mp < spell_cost(t, skill_level(p, 1)):
            return False
        self.last_defend_cast_at = now
        self.manager.service._cast_magic(p.session, {
            "type": "castMagic", "magicId": 1, "targetId": a.id,
            "targetX": a.x, "targetY": a.y})
        return True

    def _tick_defense(self, now: int) -> bool:
        """被攻击要还手（用户 2026-11-30）。返回 True = 本 tick 由反击接管
        （漫游让路），False = 没在挨打，照常漫游/打怪。

        受击检测与 AutoPilot 同款判据（`autopilot.py:1161`）：相邻 tick HP
        差，覆盖普攻/魔法/毒多条扣血路径；涨血不算挨打。追责口径：
        * 怪：追到 6 格为止——正常自卫，别被一只怪牵出半个地图；
        * 玩家：只追 3 格（「不要追着玩家打/只追一小段」）；
        * fight 型 Bot 的 pilot 正在驱动时，对**怪**不插手（防双重出手），
          只在其空转（safe 档 DC 上限把攻击者滤掉、Bot 站桩挨打，
          `autopilot.py:2147` 早于 2162 的 attacker 判定）时接管；
          对**玩家** pilot 永远不会出手（选怪只认 Monster），直接反。
        """
        p = self.p
        if p.map is None:
            return False
        if self.last_hp_seen and p.hp < self.last_hp_seen:
            if now >= self.defend_until:
                self.defend_origin = (p.x, p.y)   # 新一轮挨打：重记受击点
            self.defend_until = now + DEFEND_MEMORY_MS
        self.last_hp_seen = p.hp
        if now >= self.defend_until:
            self.defend_origin = None
            return False
        a = self._find_attacker()
        if a is None:
            return False
        limit = CHASE_MONSTER_TILES if isinstance(a, Monster) else CHASE_PLAYER_TILES
        ox, oy = self.defend_origin or (p.x, p.y)
        if max(abs(a.x - ox), abs(a.y - oy)) > limit:
            return False        # 攻击者已退出追击圈：不再追，站着也追不上
        srv = self.manager.service
        d = max(abs(p.x - a.x), abs(p.y - a.y))
        if d <= 1:
            if isinstance(a, Monster) and self._pilot_driving(now):
                return False    # pilot 正在处理这只怪
            gap = attack_interval_ms(p.level)
            if now - self.last_defend_attack_at >= gap:
                self.last_defend_attack_at = now
                srv._attack(p.session, {"type": "attack", "targetId": a.id})
            return True
        if self._defend_cast(now, a):
            return True
        if self._pilot_driving(now):
            return True         # 追击中：pilot 在动就不叠移动指令，原地锁定
        gm = p.map
        if now - self.last_defend_move_at < WALK_INTERVAL_MS:
            return True
        if now_ms() - getattr(p, "map_change_at", 0) < 350:
            return True
        d_dir = direction_toward(p.x, p.y, a.x, a.y, random.randrange(8))
        dx, dy = direction_delta(d_dir)
        if not _walkable(gm, p.x + dx, p.y + dy):
            return True
        self.last_defend_move_at = now
        srv._move(p.session, {"type": "move", "dir": d_dir, "run": False})
        return True

    # ---- 通用入侵者行为 -------------------------------------------------

    def say_event(self, event: str, **vars: Any) -> bool:
        """按事件 key 从 ``cfg.lines`` 取一句台词并同城广播（同类有冷却）。

        ``lines`` 是 mod 配置的数据，不含任何活动判断；事件名由调用方给
        （spot/low/retreat/kill/respawn…），未配置就不说话。
        """
        pool = self.lines.get(event) if isinstance(self.lines, dict) else None
        if not pool:
            return False
        now = now_ms()
        if now - self._say_event_at.get(event, 0) < INVADER_EVENT_SAY_MS:
            return False
        line = random.choice(pool)
        try:
            text = str(line).format(**vars)
        except (KeyError, IndexError, ValueError):
            text = str(line)        # 文案里写了未知占位符也不能把 tick 弄停
        self._say_event_at[event] = now
        self.manager.say(self.p.name, text[:200])
        return True

    def _in_sanctuary(self, x: int, y: int) -> bool:
        p = self.p
        if p.map is None:
            return False
        for s in self.sanctuary:
            try:
                if str(s.get("map", p.map.name)) != p.map.name:
                    continue
                r = max(0, int(s.get("r", 12)))
                if abs(int(s.get("x", -9999)) - x) <= r and abs(int(s.get("y", -9999)) - y) <= r:
                    return True
            except (TypeError, ValueError):
                continue
        return False

    def _find_invader_target(self) -> Player | Monster | None:
        p = self.p
        w = self.manager.service.world
        if p.map is None:
            return None
        # ① 活动怪优先（通用 event_tag，核心不含活动名）：视野内带指定标记的
        # 活怪优先于真人，让入侵者遇到攻城怪时「先打怪」。活动怪不受 sanctuary
        # 限制——攻城会把 bot 一起传进城中心，而那里正是配置的禁区。
        if self.priority_event_tag:
            best_m: Monster | None = None
            best_md = 10 ** 9
            for a in w.nearby(p.map, p.x, p.y, self.detect_range):
                if not isinstance(a, Monster) or not a.alive or getattr(a, "dead", False):
                    continue
                if getattr(a, "event_tag", "") != self.priority_event_tag:
                    continue
                d = max(abs(p.x - a.x), abs(p.y - a.y))
                if d < best_md:
                    best_m, best_md = a, d
            if best_m is not None:
                return best_m
        # ② 回落：真人目标（和平/同队/等级压制与 sanctuary 照原版闸门）
        best: Player | None = None
        best_d = 10 ** 9
        for a in w.nearby(p.map, p.x, p.y, self.detect_range):
            if a is p or not isinstance(a, Player):
                continue
            if getattr(a, "is_bot", False) or a.session is None or not a.alive:
                continue
            if getattr(a, "dead", False) or self._in_sanctuary(a.x, a.y):
                continue
            if w.pvp_block_reason(p, a):
                continue                    # 和平/同队/等级压制照原版闸门
            d = max(abs(p.x - a.x), abs(p.y - a.y))
            if d < best_d:
                best, best_d = a, d
        return best

    def _invader_step(self, now: int, target: Player | Monster | None = None,
                      away_from: Player | Monster | None = None) -> None:
        """走一步：8 方向按「接近/远离目标」打分后逐个试探。

        旧实现只算一个方向，前方被墙或活物占住就直接 return —— 多个 bot
        追同一玩家时后者全卡在原地，逃跑时追兵堵住正后方也永久卡死。
        打分相同（如目标在正上方时的三个方向）用随机数打散，避免所有 bot
        走同一条路互相堵。
        """
        p = self.p
        gm = p.map
        if gm is None or now - self.last_invader_move_at < WALK_INTERVAL_MS:
            return
        if now_ms() - getattr(p, "map_change_at", 0) < 350:
            return
        if away_from is not None:
            vx, vy = p.x - away_from.x, p.y - away_from.y
            # 与追兵完全重合（同格）时没有「远离」方向，退化成随机脱身。
            if vx == 0 and vy == 0:
                vx, vy = random.choice((0, 1, -1)), random.choice((0, 1, -1))
        elif target is not None:
            vx, vy = target.x - p.x, target.y - p.y
        else:
            ax, ay = self.anchor
            vx, vy = ax - p.x, ay - p.y
        candidates = sorted(
            range(8),
            key=lambda d: (-(direction_delta(d)[0] * vx
                             + direction_delta(d)[1] * vy),
                           random.random()),
        )
        if away_from is not None:
            # 逃跑优先真正拉开距离的方向；被堵死时再退回侧向/任意可走格，
            # 否则「后面有人」= 永远站着不动。
            widening = [d for d in candidates
                        if direction_delta(d)[0] * vx + direction_delta(d)[1] * vy > 0]
            if widening:
                candidates = widening
        for d in candidates:
            dx, dy = direction_delta(d)
            if not _walkable(gm, p.x + dx, p.y + dy):
                continue
            self.last_invader_move_at = now
            self.manager.service._move(p.session, {"type": "move", "dir": d, "run": False})
            return

    def _tick_invader(self, now: int) -> None:
        p = self.p
        w = self.manager.service.world
        if p.map is None:
            return
        if now - self.last_invader_scan_at >= INVADER_SCAN_MS:
            self.last_invader_scan_at = now
            t = self._find_invader_target()
            if t is not self.invader_target:
                self.invader_target = t
                if t is not None:
                    self.invader_target_name = t.name
                    # 活动怪（event_tag 命中）走 eventFight 台词事件，真人走 spot。
                    # 事件名由 mod 配置决定；没配就不说话，核心不含活动名。
                    is_event = isinstance(t, Monster) and bool(self.priority_event_tag)
                    self.say_event("eventFight" if is_event else "spot", name=t.name)
        t = self.invader_target
        if t is not None and (not t.alive or getattr(t, "dead", False)
                              or t.map is not p.map or p.distance_to(t) > self.detect_range + 4):
            self.invader_target = None
            t = None
        # 有限药：只在低血量时喝，喝完不再补给；药尽进入撤退姿态。
        if p.hp < p.max_hp * self.potion_hp:
            potion = _find_potion(w, p)
            if potion is not None and now - self.last_invader_potion_at >= POTION_INTERVAL_MS:
                self.last_invader_potion_at = now
                self.manager.service._use_item(
                    p.session, {"type": "useItem",
                                "makeIndex": int(potion.get("makeIndex", 0))})
                self.say_event("low", name=self.invader_target_name or "勇士")
            elif potion is None and self.retreat_until <= 0:
                self.retreat_until = now + 10_000
                self.say_event("retreat", name=self.invader_target_name or "勇士")
        if t is None:
            self._tick_wander(now)
            return
        if self.retreat_until > now:
            self._invader_step(now, away_from=t)
            return
        self.retreat_until = 0
        d = p.distance_to(t)
        if d <= 1:
            # 服务端 _attack 对玩家只有 dist<=1 才结算（handlers_combat.py:374-380）；
            # dist==2 需要 long_hit_on，Bot 默认关闭 —— 2 格挥刀全是空挥，
            # 表现就是「走到 2 格站着不动」。与 _tick_defense 的 d<=1 口径一致。
            if now - self.last_invader_attack_at >= attack_interval_ms(p.level):
                self.last_invader_attack_at = now
                self.manager.service._attack(p.session, {"type": "attack", "targetId": t.id})
            return
        self._invader_step(now, target=t)

    def _tick_fight(self, now: int) -> None:
        mgr = self.manager.service.autopilot
        pilot = mgr.get(self.p)
        if pilot is None or not pilot.active:
            mgr.enable(self.p, normalize_preset(self.cfg.get("preset") or "safe",
                                                allow_internal=True),
                       allow_internal=True)
            pilot = mgr.get(self.p)
            if pilot is not None:
                pilot.avoid_real_targets = True
        # 决策 tick 由 service.autopilot.tick 统一驱动（这里只负责补挂/补参数，
        # 双重 tick 会破坏 540ms 走路节拍）。

    def _tick_wander(self, now: int) -> None:
        if now < self.wander_rest_until:
            return                      # 走累了一会，原地歇着（台词照常）
        if self.mode == "fight":
            # 打怪型 Bot 的移动权归 AutoPilot：追怪/捡物/挖肉都走它的 _step_to。
            # 刚驱动过移动时漫游绝不能再插一脚，否则两处 _move 叠加 = 一直走。
            pilot = self.manager.service.autopilot.get(self.p)
            if pilot is not None and now - getattr(pilot, "last_move_at", 0) < AUTOPILOT_MOVE_MEMORY_MS:
                return
        if now - self.last_move_at < WALK_INTERVAL_MS:
            return
        p = self.p
        gm = p.map
        if gm is None or now_ms() - getattr(p, "map_change_at", 0) < 350:
            return
        self.last_move_at = now
        ax, ay = self.anchor
        dist = max(abs(p.x - ax), abs(p.y - ay))
        if dist >= self.wander_radius or (dist > 2 and random.random() < 0.35):
            d = direction_toward(p.x, p.y, ax, ay, random.randrange(8))
        else:
            d = random.randrange(8)
        dx, dy = direction_delta(d)
        if not _walkable(gm, p.x + dx, p.y + dy):
            return
        self.manager.service._move(p.session, {"type": "move", "dir": d, "run": False})
        # 只有真正走出去才算一步；撞墙空拍不消耗体力，也不算「正在走路」。
        self.wander_steps_left -= 1
        self.last_step_at = now
        if self.wander_steps_left <= 0:
            self.wander_rest_until = now + _rand(self.wander_rest_span)
            self.wander_steps_left = _rand(self.wander_steps_span)

    def _tick_chat(self, now: int) -> None:
        if now < self.next_chat_at:
            return
        lo, hi = self.chat_every[:2] if len(self.chat_every) >= 2 else DEFAULT_CHAT_EVERY
        self.next_chat_at = now + random.randint(int(lo), int(hi)) * 1000
        pool = self.lines.get("idle") if isinstance(self.lines, dict) else None
        if not pool:
            return
        line = random.choice(pool)
        # 与原版普通 Say 一致：只有同图附近的人听得到（不再全服刷屏）。
        self.manager.service.world.broadcast_around(self.p.map, {
            "type": "chat", "id": self.p.id, "name": self.p.name, "text": line[:200]},
            self.p.x, self.p.y, SIGHT_RANGE)


class BotManager:
    """Bot 池：启动按 bots.json 重建，GM @bot 命令管理，service.tick 驱动。"""

    def __init__(self, service: Any, config_path: Path):
        self.service = service
        self.config_path = config_path
        self._bots: dict[int, Bot] = {}     # key = Player.id

    # ---- 装载 / 重建 ----------------------------------------------------
    def rebuild(self) -> None:
        # mod 动态生成的 bot 不归 bots.json 管：@bot reload 不能把活动玩家清掉。
        for bot in list(self._bots.values()):
            if bot.origin == "mod":
                continue
            self.remove(bot.p)
            self._bots.pop(bot.p.id, None)
        defs = _load_config(self.config_path)
        w = self.service.world
        for cfg in defs:
            p = self._spawn(w, cfg)
            if p is not None:
                self._bots[p.id] = Bot(self, p, cfg)
        if defs:
            print(f"[bot] 已生成 {len(self._bots)}/{len(defs)} 个 AI Bot")

    def _free_spaced(self, game_map, cx: int, cy: int, radius: int,
                     spacing: int) -> tuple[int, int] | None:
        """据点半径内找空位，并与同图已有 bot 至少隔 spacing 格（切比雪夫）。

        外服入侵按据点一次刷 3 人，纯 ``_free_near`` 随机撒点会让 3 只挤在
        同一小片（视觉上像同一格）。spacing=2 即不允许相邻，仍允许同一据点
        有多只，满足「同一个地方尽量只刷一只」的观感。重试耗尽退回普通
        寻位，绝不让活动因为找不到完美落点而少人。
        """
        r = max(0, radius)
        for _ in range(80):
            x = cx + (random.randint(-r, r) if r > 0 else 0)
            y = cy + (random.randint(-r, r) if r > 0 else 0)
            if not game_map.can_walk(x, y) or game_map.occupied(x, y):
                continue
            if any(b.p.map is game_map and b.p.alive
                   and max(abs(b.p.x - x), abs(b.p.y - y)) < spacing
                   for b in self._bots.values()):
                continue
            return x, y
        return self.service.world._free_near(game_map, cx, cy, r)

    def _spawn(self, w, cfg: dict) -> Player | None:
        name = str(cfg.get("name") or "").strip()
        gm = w.get_or_load_map(str(cfg.get("map") or "0"))
        if not name or gm is None:
            print(f"[bot] 跳过无效配置: {cfg.get('name')}")
            return None
        cx = int(cfg.get("x") or gm.width // 2)
        cy = int(cfg.get("y") or gm.height // 2)
        radius = int(cfg.get("spawnRadius") or 6)
        spacing = _span_int(cfg.get("spawnSpacing"), 0, 0, 10)
        if spacing > 0:
            pos = self._free_spaced(gm, cx, cy, radius, spacing)
        else:
            pos = w._free_near(gm, cx, cy, radius)
        if pos is None:
            print(f"[bot] {name} 找不到可站立坐标（map={gm.name}）")
            return None
        job = int(cfg.get("job") or 0)
        level = max(1, int(cfg.get("level") or 10))
        # hair=0 是光头（前端只在 hair*2>1 时画头发，ActorSprite.mjs:167-173），
        # 不能用 `or 1`——0 会被 falsy 吃掉变成 1。
        hair_raw = cfg.get("hair")
        p = Player(id=w.new_id(), name=name, x=pos[0], y=pos[1], dir=4,
                   hp=1, mp=1, level=level, exp=0, account_id=0,
                   character_id=0, sex=int(cfg.get("sex") or 0),
                   hair=int(hair_raw) if hair_raw is not None else 1,
                   job=job, gold=0,
                   home_map=gm.name, home_x=pos[0], home_y=pos[1],
                   map=gm, session=NullSession(), world_ref=w,
                   is_bot=True)
        p.afk_offline = False
        w.add_player(p)
        w.player_entered(p)
        p.recompute(w)
        # 原版升级不回满，这里按「满状态生成」（Bot 是氛围道具，不必抠血条）
        p.hp, p.mp = p.max_hp, p.max_mp
        self._learn_skills(p, cfg)
        self._dress(p, cfg)
        self._restock(p, cfg)   # 生成即带配置药量；复活补满走 revive()
        w.broadcast_entity_add(p)
        return p

    def _learn_skills(self, p: Player, cfg: dict) -> None:
        """按原版 ``NeedLevel`` 给 Bot 学到当前等级能吃到的基础技能。

        Bot 是虚构角色，不走技能书/修炼流程。旧实现一个技能都不给，战士
        命中点只有 ``DEF_HIT=5``（SKILL_HIT_BONUS 全是 0），打矿区怪 3/4
        MISS —— 服务端明明在还手，玩家看上去却像站着挨打。17 级真人战士
        早就有 3 级基本剑术，这里按 Magic.csv 的 NeedLevel 补齐；配置里
        可用 ``skills`` 显式指定 ``{技能ID: 等级}`` 覆盖。
        """
        w = self.service.world
        ids = {0: (3, 7), 1: (1, 11), 2: (2, 13)}.get(p.job, ())
        override = cfg.get("skills")
        if isinstance(override, dict) and override:
            for k, v in override.items():
                try:
                    p.skills[int(k)] = {"level": max(0, min(3, int(v))),
                                        "train": 0, "key": 0}
                except (TypeError, ValueError):
                    continue
            return
        for mid in ids:
            t = w.magic_templates.get(mid)
            if t is None:
                continue
            lv = 0
            for i, need in enumerate(t.needLevel[:3]):
                if need > 0 and p.level >= need:
                    lv = i + 1
            if lv > 0:
                p.skills[mid] = {"level": lv, "train": 0, "key": 0}

    def _dress(self, p: Player, cfg: dict) -> None:
        """给 Bot 发基础装备并**全槽位**自动穿戴（用户 2026-11-18 反馈 Bot 全裸）。

        旧实现只自动穿武器，衣服躺在背包没人穿；城里 Bot 的配置甚至没配
        items。逐槽位从背包挑能穿的（等级/性别等硬门槛由 takeOnItem handler
        统一校验，穿不上就留背包，不绕过校验）。"""
        items = cfg.get("items")
        if not items:
            items = ["木剑", "布衣(男)" if p.sex == 0 else "布衣(女)"]
        w = self.service.world
        for name in items:
            w.give_item(p, str(name), 1)
        from .autopilot import _best_wearable
        for slot in range(13):
            cand = _best_wearable(w, p, slot, lambda t: True)
            if cand is not None:
                self.service._take_on_item(p.session, {
                    "type": "takeOnItem", "slot": slot,
                    "makeIndex": int(cand.get("makeIndex", 0))})

    def _redress(self, p: Player, cfg: dict) -> None:
        """复活补装：被打掉的装备槽位重新穿回（用户 2026-11-30 反馈 Bot
        光着身子游逛）。掉落规则见 ``world_extra._death_drops``：被怪杀每槽
        1/30 掉、背包 1/3 散，死几次身上就空了。

        口径：先捡背包里已有但没穿的穿上；背包里也没有（掉光/散光）才按
        bots.json 的 ``items`` 重新发一件。等级/性别门槛仍走
        ``_take_on_item`` handler 统一校验，不绕过。
        """
        w = self.service.world
        if all(it is not None for it in p.equipment):
            return
        names = cfg.get("items") or ["木剑", "布衣(男)" if p.sex == 0 else "布衣(女)"]
        owned = {str(it.get("name", "")) for it in p.bag if isinstance(it, dict)}
        worn = {str(it.get("name", "")) for it in p.equipment if isinstance(it, dict)}
        for name in names:
            name = str(name)
            if name not in owned and name not in worn:
                w.give_item(p, name, 1)
        from .autopilot import _best_wearable
        for slot in range(len(p.equipment)):
            if p.equipment[slot] is not None:
                continue
            cand = _best_wearable(w, p, slot, lambda t: True)
            if cand is not None:
                self.service._take_on_item(p.session, {
                    "type": "takeOnItem", "slot": slot,
                    "makeIndex": int(cand.get("makeIndex", 0))})

    def remove(self, p: Player) -> None:
        pilot = self.service.autopilot.get(p)
        if pilot is not None:
            self.service.autopilot.disable(p, "Bot 已移除")
        w = self.service.world
        w.broadcast_around(p.map, {"type": "entityRemove", "id": p.id},
                           p.x, p.y, getattr(w, "SIGHT_RANGE", 12))
        w.remove_player(p)

    def revive(self, p: Player) -> None:
        """Bot 死亡复活：回出生点满状态、补回被打掉的装备再继续溜达
        （已拍板「自动复活」语义；补装为用户 2026-11-30 反馈「光着身子游逛」）。"""
        w = self.service.world
        bot = self._bots.get(p.id)
        resp = getattr(bot, "respawn", {}) or {}
        home = (w.get_or_load_map(str(resp.get("map") or p.home_map))
                or w.get_or_load_map(p.home_map) or w.default_map)
        p.dead = False
        p.alive = True
        p.poison_ticks = 0
        p.inc_health = p.inc_spell = 0
        p.target_id = -1
        try:
            rx, ry = int(resp.get("x", p.home_x)), int(resp.get("y", p.home_y))
            rr = max(0, min(40, int(resp.get("radius", 6))))
        except (TypeError, ValueError):
            rx, ry, rr = p.home_x, p.home_y, 6
        pos = w._free_near(home, rx, ry, rr) or (p.home_x, p.home_y)
        moved = w.space_move(p, home.name, pos[0], pos[1])
        if bot is not None:
            self._redress(p, bot.cfg)
            self._restock(p, bot.cfg)      # 每命补满配置药量（用户拍板）
            bot.say_event("respawn")
        p.hp, p.mp = p.max_hp, p.max_mp
        p.recompute(w)
        if moved is not None:
            w.broadcast_entity_add(p)   # 补装后再广播：别人看到的是穿好衣服的你
        pilot = self.service.autopilot.get(p)
        if pilot is not None:
            pilot.last_exp = p.exp
            pilot.last_bag = len(p.bag)
            pilot.last_gold = p.gold
            pilot.last_progress_at = now_ms()
            pilot.path.clear()
            pilot.path_key = ()
            pilot.target_id = 0

    # ---- 动态生成 / 销毁（供 mod 调用）---------------------------------

    def spawn(self, cfg: dict) -> Player | None:
        """按配置生成一个 bot 并纳入池；origin=mod 的 bot 不受 rebuild 影响。"""
        c = dict(cfg)
        c.setdefault("origin", "mod")
        p = self._spawn(self.service.world, c)
        if p is None:
            return None
        self._bots[p.id] = Bot(self, p, c)
        return p

    def despawn(self, p: Player) -> None:
        self.remove(p)
        self._bots.pop(p.id, None)

    def _restock(self, p: Player, cfg: dict) -> None:
        """复活补药：只补到配置量，不在平时自动补给（有限药的核心约束）。"""
        potions = cfg.get("potions")
        if not isinstance(potions, list):
            return
        w = self.service.world
        for item in potions:
            if isinstance(item, dict):
                name, count = str(item.get("name") or ""), item.get("count", 0)
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                name, count = str(item[0]), item[1]
            else:
                continue
            try:
                count = max(0, min(24, int(count)))
            except (TypeError, ValueError):
                continue
            if not name or count <= 0:
                continue
            owned = sum(1 for it in p.bag
                        if isinstance(it, dict) and str(it.get("name", "")) == name)
            need = count - owned
            if need > 0:
                w.give_item(p, name, need)

    # ---- tick ----------------------------------------------------------
    def tick(self, now: int) -> None:
        if not self._bots:
            return
        for bot in list(self._bots.values()):
            try:
                bot.tick(now)
            except Exception as e:
                print(f"[bot] {bot.p.name} tick 异常: {type(e).__name__}: {e}")
                self.revive(bot.p)

    # ---- 查询 ----------------------------------------------------------
    def all(self) -> list[Bot]:
        return list(self._bots.values())

    def by_name(self, name: str) -> Bot | None:
        return next((b for b in self._bots.values() if b.p.name == name), None)

    def say(self, name: str, text: str) -> bool:
        bot = self.by_name(name)
        if bot is None:
            return False
        # 同上：GM 让 Bot 说话也只传同图附近，不跨图广播。
        self.service.world.broadcast_around(bot.p.map, {
            "type": "chat", "id": bot.p.id, "name": bot.p.name, "text": text[:200]},
            bot.p.x, bot.p.y, SIGHT_RANGE)
        return True
