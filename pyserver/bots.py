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
from .autopilot import (AutoPilot, WALK_INTERVAL_MS, _walkable,
                        attack_interval_ms, normalize_preset)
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

    # ---- 漫游 ----------------------------------------------------------
    def tick(self, now: int) -> None:
        p = self.p
        if getattr(p, "dead", False) or not p.alive:
            if not self.revive_at:
                self.revive_at = now + REVIVE_DELAY_MS
            elif now >= self.revive_at:
                self.revive_at = 0
                self.manager.revive(p)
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
        for p in list(self._bots.values()):
            self.remove(p.p)
        self._bots.clear()
        defs = _load_config(self.config_path)
        w = self.service.world
        for cfg in defs:
            p = self._spawn(w, cfg)
            if p is not None:
                self._bots[p.id] = Bot(self, p, cfg)
        if defs:
            print(f"[bot] 已生成 {len(self._bots)}/{len(defs)} 个 AI Bot")

    def _spawn(self, w, cfg: dict) -> Player | None:
        name = str(cfg.get("name") or "").strip()
        gm = w.get_or_load_map(str(cfg.get("map") or "0"))
        if not name or gm is None:
            print(f"[bot] 跳过无效配置: {cfg.get('name')}")
            return None
        pos = w._free_near(gm, int(cfg.get("x") or gm.width // 2),
                           int(cfg.get("y") or gm.height // 2),
                           int(cfg.get("spawnRadius") or 6))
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
        home = w.get_or_load_map(p.home_map) or w.default_map
        p.dead = False
        p.alive = True
        p.poison_ticks = 0
        p.inc_health = p.inc_spell = 0
        p.target_id = -1
        moved = w.space_move(p, home.name, p.home_x, p.home_y)
        bot = self._bots.get(p.id)
        if bot is not None:
            self._redress(p, bot.cfg)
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
