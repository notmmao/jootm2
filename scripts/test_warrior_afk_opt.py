#!/usr/bin/env python3
"""需求 #16「战士 AFK/托管优化」专项回归（离线、虚拟时钟、零第三方依赖）。

方案文档：docs/WARRIOR-AFK-OPT-PLAN-20261213.md（用户 2026-12-13 两条需求）
1. 半月弯刀按需开关：身边 ≤2 格敌对活怪 ≥2 只才开，≤1 只就关（省蓝）；
   切换冷却 2s；动作走既有 _cast_magic（toggle 语义），占用本 tick。
2. 怪堆边缘等待（仅战士 job==0 近战分支）：目标 3 格内敌对活怪 ≥4 只时不直钻
   贴身，停在距目标 ≤4 格的边缘等怪上门；10s 内无怪逼近到 ≤2 格则回退原直钻；
   目标切换即清等待态。

在线托管与离线挂机共用 AutoPilot._tick_combat / _fight（OfflinePilot._fight
只拦漫游段、_warrior_switches 未覆写），故本脚本对 OfflinePilot 各测一条「同效」
断言。

用法（务必用 3.10）：
    D:/Python310/python.exe scripts/test_warrior_afk_opt.py
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver.afk import OfflinePilot  # noqa: E402
from pyserver.autopilot import (CLOSE_FIGHT_DIST, CROWD_SCAN_DIST,  # noqa: E402
                                CROWD_TRIGGER_COUNT, CROWD_WAIT_DIST,
                                CROWD_WAIT_TIMEOUT_MS, PRESETS,
                                WIDE_NEIGHBOR_DIST, WIDE_TOGGLE_INTERVAL_MS,
                                AutoPilot)
from pyserver.config import load  # noqa: E402
from pyserver.db import Database  # noqa: E402
from pyserver.service import GameService  # noqa: E402
from pyserver.world import Monster, now_ms  # noqa: E402

PASS = 0
FAIL = 0


def check(label: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {label}" + (f"  {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  FAIL  {label}" + (f"  {detail}" if detail else ""))


class FakeSession:
    def __init__(self):
        self.messages: list[dict] = []
        self.account_id = 0
        self.account_name = ""
        self.player_name = ""

    def send_json(self, obj: dict) -> None:
        self.messages.append(obj)

    def send_text(self, text: str) -> None:
        self.messages.append(json.loads(text))

    def close(self) -> None:
        pass


def make_service():
    cfg = load()
    db_path = Path(tempfile.mkdtemp()) / "warrior-afk-opt16.db"
    db = Database(db_path)
    db.seed_game_data(cfg.mud2_dir)
    return cfg, db, db_path, GameService(cfg, db)


def login(srv, name, job=0):
    sess = FakeSession()
    for msg in ({"type": "register", "username": name, "password": "test12345"},
                {"type": "login", "username": name, "password": "test12345"},
                {"type": "createCharacter", "name": name, "sex": 0,
                 "hair": 1, "job": job},
                {"type": "enterGame", "name": name},
                {"type": "noticeOk", "name": name}):
        srv.on_message(sess, json.dumps(msg, ensure_ascii=False))
    p = srv.find_by_session(sess)
    assert p is not None, "登录链路失败"
    return p, sess


def clear_monsters(srv, p):
    w = srv.world
    for a in list(p.map.actors.values()):
        if isinstance(a, Monster):
            p.map.remove(a.id)
            w.actors.pop(a.id, None)


def move_monster(w, m, x: int, y: int) -> None:
    """测试内搬怪（模拟怪主动逼近）：走 reposition 以保持 by_pos 索引一致。"""
    m.map.reposition(m, x, y)


def reset_player(p, ox: int, oy: int) -> None:
    p.x, p.y = ox, oy
    p.map.reposition(p, ox, oy)
    p.map_change_at = 0


def spawn(srv, p, dx, dy, hp=400, name="稻草人"):
    w = srv.world
    t = w.monster_templates.get(name) or next(iter(w.monster_templates.values()))
    m = Monster(id=w.new_id(), name=t.name, x=p.x + dx, y=p.y + dy, hp=hp,
                max_hp=max(hp, t.hp), level=t.level, exp=t.exp, race=t.race,
                race_img=t.raceImg, appr=t.appr, template=t,
                spawn_x=p.x + dx, spawn_y=p.y + dy, spawn_map=p.map)
    w.add_actor(m, p.map)
    return m


def despawn(srv, p, *ms) -> None:
    for m in ms:
        p.map.remove(m.id)
        srv.world.actors.pop(m.id, None)


def crowd_near(w, p, x: int, y: int, dist: int) -> int:
    """指定坐标周围 dist 格内的敌对活怪数（与 _crowd_wait_step 同口径）。"""
    n = 0
    for a in w.nearby(p.map, x, y, dist):
        if isinstance(a, Monster) and a.alive and a.master_id < 0:
            n += 1
    return n


class CastSpy:
    """记录 srv._cast_magic 调用并**照常执行原 handler**（toggle 语义不绕过）。"""

    def __init__(self, srv):
        self.srv = srv
        self.calls: list[int] = []
        self.msgs: list[dict] = []
        self._orig = srv._cast_magic

    def __enter__(self):
        self.srv._cast_magic = self._hook
        return self

    def __exit__(self, *exc):
        self.srv._cast_magic = self._orig
        return False

    def _hook(self, session, msg):
        if msg.get("type") == "castMagic":
            self.calls.append(int(msg.get("magicId", -1)))
            self.msgs.append(dict(msg))
        self._orig(session, msg)


class AttackSpy:
    """记录 srv._attack 次数（判断「本拍有没有出手」）。"""

    def __init__(self, srv):
        self.srv = srv
        self.attacks = 0
        self.moves = 0
        self._orig_attack = srv._attack
        self._orig_move = srv._move

    def __enter__(self):
        self.srv._attack = self._attack_hook
        self.srv._move = self._move_hook
        return self

    def __exit__(self, *exc):
        self.srv._attack = self._orig_attack
        self.srv._move = self._orig_move
        return False

    def _attack_hook(self, session, msg):
        self.attacks += 1
        self._orig_attack(session, msg)

    def _move_hook(self, session, msg):
        self.moves += 1
        self._orig_move(session, msg)


def new_fighter(srv, sess, skills=(25,)):
    """造一个挨打不死的战士：清场、技能按需学、半月状态清零。"""
    p = srv.find_by_session(sess)
    assert p is not None
    clear_monsters(srv, p)
    p.job = 0
    p.level = 20
    p.hp = p.max_hp = 4000
    p.mp = p.max_mp = 500
    p.skills = {3: {"level": 0, "train": 0, "key": 0}}
    for mid in skills:
        p.skills[mid] = {"level": 0, "train": 0, "key": 0}
    p.wide_hit_on = False
    p.map_change_at = 0
    return p


def main() -> int:
    cfg, db, db_path, srv = make_service()
    try:
        w = srv.world

        # ================= 0. 常量与字段口径（方案 §三）=================
        print("\n=== 0. 常量与字段口径 ===")
        check("半月统计半径复用 CLOSE_FIGHT_DIST=2",
              WIDE_NEIGHBOR_DIST == CLOSE_FIGHT_DIST == 2,
              f"WIDE_NEIGHBOR_DIST={WIDE_NEIGHBOR_DIST}")
        check("半月切换冷却 2000ms", WIDE_TOGGLE_INTERVAL_MS == 2000)
        check("怪堆常量 3 / 4 / 4 / 10000",
              (CROWD_SCAN_DIST, CROWD_TRIGGER_COUNT, CROWD_WAIT_DIST,
               CROWD_WAIT_TIMEOUT_MS) == (3, 4, 4, 10_000))
        check("新字段已在 AutoPilot.__slots__ 声明（slots dataclass 必须）",
              all(n in AutoPilot.__slots__ for n in
                  ("last_wide_toggle_at", "crowd_wait_target_id",
                   "crowd_wait_until", "crowd_wait_closed")))
        check("OfflinePilot 继承到同名字段（漏加即 AttributeError）",
              all(hasattr(OfflinePilot(srv.afk, -1), n) for n in
                  ("last_wide_toggle_at", "crowd_wait_target_id",
                   "crowd_wait_until", "crowd_wait_closed")))

        # ================= 1. 半月按需开关 =================
        print("\n=== 1. 半月按需开关（#16-1）===")
        p1, sess1 = login(srv, "Warr16A", job=0)
        p1 = new_fighter(srv, sess1)
        pilot1 = AutoPilot(srv.autopilot, p1.id, preset="balanced")
        cfg1 = pilot1.adjust_cfg(PRESETS["balanced"])

        # 1.1 身边 0 怪：不开（旧行为是「学了就常驻开」）
        with CastSpy(srv) as cs:
            pilot1._warrior_switches(srv, w, p1, now_ms())
        check("0 怪不开半月（旧常驻行为已改）",
              cs.calls == [] and p1.wide_hit_on is False, f"calls={cs.calls}")

        # 1.2 身边 1 怪：保持关闭
        mA = spawn(srv, p1, 1, 0, hp=30)
        with CastSpy(srv) as cs:
            pilot1._warrior_switches(srv, w, p1, now_ms() + 1000)
        check("身边 1 怪保持关", cs.calls == [] and p1.wide_hit_on is False,
              f"calls={cs.calls}")
        check("1 怪时不占用本 tick", pilot1.acted is False)

        # 1.3 第 2 只进入 ≤2 格：开启
        mB = spawn(srv, p1, 2, 0, hp=30)
        with CastSpy(srv) as cs:
            pilot1._warrior_switches(srv, w, p1, now_ms() + 2000)
        check("2 怪开半月", cs.calls == [25] and p1.wide_hit_on is True,
              f"calls={cs.calls} on={p1.wide_hit_on}")
        check("开关动作占用本 tick（acted=True）", pilot1.acted is True)
        check("动作走既有 toggle 指令（仅 magicId=25，不带 targetId）",
              cs.msgs == [{"type": "castMagic", "magicId": 25}], f"{cs.msgs}")
        t_opened = pilot1.last_wide_toggle_at

        # 1.4 冷却内不重复 toggle（2 怪变 1 怪，2s 内不该关）
        despawn(srv, p1, mB)
        with CastSpy(srv) as cs:
            pilot1._warrior_switches(srv, w, p1, t_opened + 500)
        check("2s 冷却内不重复 toggle",
              cs.calls == [] and p1.wide_hit_on is True, f"calls={cs.calls}")

        # 1.5 冷却过后 1 怪 → 关闭
        with CastSpy(srv) as cs:
            pilot1._warrior_switches(srv, w, p1,
                                     t_opened + WIDE_TOGGLE_INTERVAL_MS)
        check("冷却后 1 怪关闭半月",
              cs.calls == [25] and p1.wide_hit_on is False,
              f"calls={cs.calls} on={p1.wide_hit_on}")
        check("关闭发的是同一条 magicId=25（toggle 语义）",
              cs.msgs == [{"type": "castMagic", "magicId": 25}], f"{cs.msgs}")
        p1.wide_hit_on = False

        # 1.6 已开着且 2 怪：不重复发（去重）
        p1.wide_hit_on = True
        mC = spawn(srv, p1, 2, 1, hp=30)
        mD = spawn(srv, p1, 2, -1, hp=30)
        with CastSpy(srv) as cs:
            pilot1._warrior_switches(srv, w, p1, t_opened + 20_000)
        check("2 怪且已开：不重复发开关", cs.calls == [], f"calls={cs.calls}")

        # 1.7 未学技能 25：完全不响应
        p1.skills.pop(25)
        with CastSpy(srv) as cs:
            pilot1._warrior_switches(srv, w, p1, t_opened + 30_000)
        check("未学 25 不动作（开着也不关）",
              cs.calls == [] and p1.wide_hit_on is True, f"calls={cs.calls}")
        p1.skills[25] = {"level": 0, "train": 0, "key": 0}

        # 1.8 非战士（法师会 25 也不碰开关）
        p1.job = 1
        with CastSpy(srv) as cs:
            pilot1._warrior_switches(srv, w, p1, t_opened + 40_000)
        check("非战士不动作", cs.calls == [], f"calls={cs.calls}")
        p1.job = 0

        # 1.9 召唤物不计入敌对活怪口径（宝宝贴主人不该触发）
        despawn(srv, p1, mA, mC, mD)
        p1.wide_hit_on = False
        slave = spawn(srv, p1, 1, 0, hp=30)
        slave.master_id = p1.id
        with CastSpy(srv) as cs:
            pilot1._warrior_switches(srv, w, p1, t_opened + 50_000)
        check("召唤物不算敌对活怪（1 宝宝不开半月）",
              cs.calls == [] and p1.wide_hit_on is False, f"calls={cs.calls}")
        slave.master_id = -1
        despawn(srv, p1, slave)

        # 1.10 统计半径边界：3 格外的怪不算（口径 = CLOSE_FIGHT_DIST）
        mE = spawn(srv, p1, 3, 0, hp=30)
        mF = spawn(srv, p1, 3, 3, hp=30)
        with CastSpy(srv) as cs:
            pilot1._warrior_switches(srv, w, p1, t_opened + 60_000)
        check("统计半径 ≤2 格（3 格外的 2 只不算）",
              cs.calls == [] and p1.wide_hit_on is False,
              f"count={AutoPilot.count_close_monsters(w, p1, 2)}")
        despawn(srv, p1, mE, mF)

        # 1.11 整轮 _tick_combat：开关那一拍不再出刀
        p1.wide_hit_on = False
        pilot1.last_wide_toggle_at = 0
        pilot1.acted = False
        g1 = spawn(srv, p1, 1, 0, hp=30)
        g2 = spawn(srv, p1, 2, 0, hp=30)
        stamp = now_ms() + 100_000
        with CastSpy(srv) as cs, AttackSpy(srv) as asp:
            pilot1._tick_combat(srv, w, p1, cfg1, stamp)
        check("同 tick 只做一个动作（开半月那拍不出刀）",
              cs.calls == [25] and asp.attacks == 0,
              f"casts={cs.calls} attacks={asp.attacks}")
        despawn(srv, p1, g1, g2)

        # 1.12 离线代理同效（OfflinePilot 未覆写 _warrior_switches）
        p2, sess2 = login(srv, "Warr16B", job=0)
        p2 = new_fighter(srv, sess2)
        off2 = OfflinePilot(srv.afk, p2.id, preset="balanced")
        h1 = spawn(srv, p2, 1, 0, hp=30)
        h2 = spawn(srv, p2, 1, 1, hp=30)
        with CastSpy(srv) as cs:
            off2._warrior_switches(srv, w, p2, now_ms() + 200_000)
        check("离线挂机同样按需开半月",
              cs.calls == [25] and p2.wide_hit_on is True, f"calls={cs.calls}")
        with CastSpy(srv) as cs:
            off2._warrior_switches(srv, w, p2, now_ms() + 200_000)
        check("离线去重（已开不重复发）", cs.calls == [], f"calls={cs.calls}")
        off2.last_wide_toggle_at = 0
        despawn(srv, p2, h2)
        with CastSpy(srv) as cs:
            off2._warrior_switches(srv, w, p2, now_ms() + 210_000)
        check("离线 1 怪也会关闭半月",
              cs.calls == [25] and p2.wide_hit_on is False, f"calls={cs.calls}")
        despawn(srv, p2, h1)

        # ================= 2. 怪堆边缘等待 =================
        print("\n=== 2. 怪堆边缘等待（#16-2）===")
        p3, sess3 = login(srv, "Warr16C", job=0)
        p3 = new_fighter(srv, sess3, skills=())      # 本组只测走位，半月不参与
        pilot3 = AutoPilot(srv.autopilot, p3.id, preset="balanced")
        cfg3 = pilot3.adjust_cfg(PRESETS["balanced"])
        ox, oy = p3.x, p3.y

        def pin(pilot, keep, others):
            """钉住选怪结果（测走位而不是测选怪）。

            ``unreachable`` 只影响 ``_choose_target``，不影响 #16 的怪堆计数
            （``_crowd_wait_step`` 统计目标周围**全部**敌对活怪），所以被拉黑的
            陪衬怪仍然算进「4 只怪堆」。
            """
            for m in others:
                pilot.unreachable[m.id] = now_ms() + 10 ** 9
            pilot.target_id = keep.id

        def drive(pilot, cfg, p, t0: int, ticks: int, keep=None, others=(),
                  step: int = 600) -> int:
            """虚拟时钟驱动 _fight（怪物 AI 不参与，怪不会自己移动）。"""
            t = t0
            for _ in range(ticks):
                t += step
                if keep is not None:
                    pilot.unreachable.pop(keep.id, None)
                    pin(pilot, keep, others)
                pilot._fight(srv, w, p, cfg, t)
                p.map_change_at = 0
            return t

        # 2.1 目标及周边共 3 只 → 旧行为：直钻贴身并出刀
        tgt = spawn(srv, p3, 6, 0)
        k1 = spawn(srv, p3, 7, -3)
        k2 = spawn(srv, p3, 6, 3)
        check("场景自检：目标周围 3 只（未达 CROWD_TRIGGER_COUNT）",
              crowd_near(w, p3, tgt.x, tgt.y, CROWD_SCAN_DIST) == 3,
              f"n={crowd_near(w, p3, tgt.x, tgt.y, CROWD_SCAN_DIST)}")
        t_end = drive(pilot3, cfg3, p3, now_ms() + 300_000, 14, tgt, (k1, k2))
        check("3 只怪堆仍直钻贴身（旧行为不变）",
              p3.distance_to(tgt) <= 1 and pilot3.crowd_wait_target_id == 0,
              f"dist={p3.distance_to(tgt)} crowd={pilot3.crowd_wait_target_id}")
        despawn(srv, p3, tgt, k1, k2)
        pilot3.unreachable.clear()

        # 2.2 目标及周边共 4 只 → 停在边缘不钻（驱动 4.8s，未触超时）
        reset_player(p3, ox, oy)
        # 陪衬怪摆位：都在目标 3 格内（凑满 4 只触发），但都离「边缘停步位」
        # (ox+2, oy) 超过 CLOSE_FIGHT_DIST，否则会被 2.3 的「怪已上门」口径正当撤销。
        tgt = spawn(srv, p3, 6, 0)
        k1 = spawn(srv, p3, 7, -3)
        k2 = spawn(srv, p3, 9, 0)
        k3 = spawn(srv, p3, 6, 3)
        pilot3.path = []
        pilot3.path_key = ()
        check("场景自检：目标周围 4 只（达 CROWD_TRIGGER_COUNT）",
              crowd_near(w, p3, tgt.x, tgt.y, CROWD_SCAN_DIST)
              >= CROWD_TRIGGER_COUNT,
              f"n={crowd_near(w, p3, tgt.x, tgt.y, CROWD_SCAN_DIST)}")
        t_end = drive(pilot3, cfg3, p3, now_ms() + 400_000, 8, tgt,
                      (k1, k2, k3))
        d = p3.distance_to(tgt)
        check("4 只怪堆不钻到 ≤1 贴身", d >= 2, f"dist={d}")
        check("4 只怪堆停在 CROWD_WAIT_DIST 边缘内",
              d <= CROWD_WAIT_DIST, f"dist={d} ≤{CROWD_WAIT_DIST}")
        check("等待态绑定当前目标并记 10s 超时",
              pilot3.crowd_wait_target_id == tgt.id
              and pilot3.crowd_wait_until > t_end,
              f"tid={pilot3.crowd_wait_target_id} until-t={pilot3.crowd_wait_until - t_end}")
        check("等待期间状态可诊断",
              pilot3.status == "怪堆观望 · 等待怪靠近", f"status={pilot3.status}")
        with AttackSpy(srv) as asw:
            t_end = drive(pilot3, cfg3, p3, t_end, 6, tgt, (k1, k2, k3))
        check("等待期间不出手也不继续贴近",
              asw.attacks == 0 and p3.distance_to(tgt) >= 2,
              f"attacks={asw.attacks} dist={p3.distance_to(tgt)}")

        # 2.3 有怪逼近到 ≤CLOSE_FIGHT_DIST → 撤销等待（直调，排除选怪换手干扰）
        move_monster(w, k3, p3.x + 2, p3.y)
        ret = pilot3._crowd_wait_step(srv, w, p3, tgt, t_end + 600)
        check("怪逼近 ≤2 格当拍撤销等待（返回 False 交回原逻辑）",
              ret is False and pilot3.crowd_wait_closed is True,
              f"ret={ret} closed={pilot3.crowd_wait_closed} "
              f"p-close={AutoPilot.count_close_monsters(w, p3, CLOSE_FIGHT_DIST)}")
        check("撤销后本目标不再重启等待",
              pilot3._crowd_wait_step(srv, w, p3, tgt, t_end + 1200) is False
              and pilot3.crowd_wait_closed is True
              and pilot3.crowd_wait_target_id == tgt.id,
              f"tid={pilot3.crowd_wait_target_id}")
        # 逼近的那只留在原地（closed=True 对本目标持续生效），驱动应直接贴上去打
        with AttackSpy(srv) as asp:
            t_end = drive(pilot3, cfg3, p3, t_end, 12, tgt, (k1, k2, k3))
        check("怪上门后恢复进攻（贴身出刀）",
              asp.attacks > 0 and p3.distance_to(tgt) <= 1,
              f"attacks={asp.attacks} dist={p3.distance_to(tgt)}")
        move_monster(w, k3, ox + 6, oy + 3)     # 归位：2.5 要重新演「无怪逼近」

        # 2.4 超时保护（直调三段：窗口内 / 到点判超时 / 超时后持续回退）
        reset_player(p3, ox, oy)
        pilot3.path = []
        pilot3.path_key = ()
        t = now_ms() + 500_000
        pilot3.crowd_wait_target_id = tgt.id
        pilot3.crowd_wait_closed = False
        pilot3.crowd_wait_until = t + CROWD_WAIT_TIMEOUT_MS
        check("窗口内仍守边缘（返回 True 占用本 tick）",
              pilot3._crowd_wait_step(srv, w, p3, tgt, t) is True
              and pilot3.crowd_wait_until == t + CROWD_WAIT_TIMEOUT_MS,
              f"until-t={pilot3.crowd_wait_until - t}")
        ret = pilot3._crowd_wait_step(srv, w, p3, tgt,
                                      t + CROWD_WAIT_TIMEOUT_MS)
        check("第 10 秒无怪逼近即判超时并落放弃哨兵",
              ret is False and pilot3.crowd_wait_until == 0
              and pilot3.status == "怪堆观望超时 · 直接进攻",
              f"ret={ret} until={pilot3.crowd_wait_until} status={pilot3.status}")
        check("超时后同一目标持续回退直钻（不再等待）",
              pilot3._crowd_wait_step(srv, w, p3, tgt,
                                      t + CROWD_WAIT_TIMEOUT_MS + 600) is False
              and pilot3.crowd_wait_until == 0,
              f"until={pilot3.crowd_wait_until}")

        # 2.5 集成：进入等待 → 8.4s 不贴 → 越过 10s 后回退直钻贴身
        reset_player(p3, ox, oy)
        pilot3.path = []
        pilot3.path_key = ()
        pilot3.crowd_wait_target_id = 0
        pilot3.crowd_wait_until = 0
        pilot3.crowd_wait_closed = False
        pilot3.last_attack_at = 0
        t_mid = drive(pilot3, cfg3, p3, now_ms() + 600_000, 14, tgt,
                      (k1, k2, k3))
        check("等待期（约 8.4s）不越贴越近", p3.distance_to(tgt) >= 2,
              f"dist={p3.distance_to(tgt)}")
        drive(pilot3, cfg3, p3, t_mid, 20, tgt, (k1, k2, k3))
        check("越过 10s 超时后回退直钻贴身",
              pilot3.crowd_wait_until == 0 and p3.distance_to(tgt) <= 1,
              f"until={pilot3.crowd_wait_until} dist={p3.distance_to(tgt)}")
        despawn(srv, p3, tgt, k1, k2, k3)
        pilot3.unreachable.clear()

        # 2.6 目标切换清态（旧目标的放弃/撤销都不带走）
        reset_player(p3, ox, oy)
        n1 = spawn(srv, p3, 8, 4)
        n2 = spawn(srv, p3, 9, 4)
        n3 = spawn(srv, p3, 8, 6)
        n4 = spawn(srv, p3, 7, 5)
        pilot3.crowd_wait_target_id = 999_999      # 假目标（已死/已换）
        pilot3.crowd_wait_until = 0                # 放弃态
        pilot3.crowd_wait_closed = True
        t = now_ms() + 700_000
        check("换新目标即重开 10s 窗口并清放弃标记",
              pilot3._crowd_wait_step(srv, w, p3, n1, t) is True
              and pilot3.crowd_wait_target_id == n1.id
              and pilot3.crowd_wait_until == t + CROWD_WAIT_TIMEOUT_MS
              and pilot3.crowd_wait_closed is False,
              f"tid={pilot3.crowd_wait_target_id} "
              f"until-t={pilot3.crowd_wait_until - t} closed={pilot3.crowd_wait_closed}")
        despawn(srv, p3, n4)
        check("怪降到 3 只即清等待态回旧行为",
              pilot3._crowd_wait_step(srv, w, p3, n1, t + 600) is False
              and pilot3.crowd_wait_target_id == 0
              and pilot3.crowd_wait_until == 0,
              f"tid={pilot3.crowd_wait_target_id} until={pilot3.crowd_wait_until}")
        despawn(srv, p3, n1, n2, n3)

        # 2.7 非战士豁免（道士近战兜底保持原逻辑）
        p4, sess4 = login(srv, "Warr16D", job=2)
        p4 = new_fighter(srv, sess4, skills=())
        p4.job = 2
        pilot4 = AutoPilot(srv.autopilot, p4.id, preset="balanced")
        cfg4 = pilot4.adjust_cfg(PRESETS["balanced"])
        q1 = spawn(srv, p4, 6, 0)
        q2 = spawn(srv, p4, 7, -3)
        q3 = spawn(srv, p4, 9, 0)
        q4 = spawn(srv, p4, 6, 3)
        check("道士怪堆判定直接豁免（非 job==0，而怪堆计数已 ≥4）",
              pilot4._crowd_wait_step(srv, w, p4, q1, now_ms() + 800_000) is False
              and pilot4.crowd_wait_target_id == 0
              and crowd_near(w, p4, q1.x, q1.y, CROWD_SCAN_DIST)
              >= CROWD_TRIGGER_COUNT,
              f"tid={pilot4.crowd_wait_target_id} "
              f"n={crowd_near(w, p4, q1.x, q1.y, CROWD_SCAN_DIST)}")
        t4 = now_ms() + 800_000
        with AttackSpy(srv) as a4:
            for _ in range(20):
                t4 += 600
                pilot4.unreachable.pop(q1.id, None)
                pin(pilot4, q1, (q2, q3, q4))
                pilot4._fight(srv, w, p4, cfg4, t4)
                p4.map_change_at = 0
        check("道士仍按原逻辑上前进攻（未因怪堆停手）",
              p4.distance_to(q1) <= 1 and a4.attacks > 0,
              f"dist={p4.distance_to(q1)} attacks={a4.attacks}")
        despawn(srv, p4, q1, q2, q3, q4)

        # 2.8 离线代理同效（OfflinePilot._fight 拦完漫游即调父类）
        p5, sess5 = login(srv, "Warr16E", job=0)
        p5 = new_fighter(srv, sess5, skills=())
        off5 = OfflinePilot(srv.afk, p5.id, preset="balanced")
        ro5 = off5.adjust_cfg(PRESETS["balanced"])
        r1 = spawn(srv, p5, 6, 0)
        r2 = spawn(srv, p5, 7, -3)
        r3 = spawn(srv, p5, 9, 0)
        r4 = spawn(srv, p5, 6, 3)
        t5 = drive(off5, ro5, p5, now_ms() + 1_100_000, 8, r1, (r2, r3, r4))
        d5 = p5.distance_to(r1)
        check("离线挂机同样停在怪堆边缘",
              2 <= d5 <= CROWD_WAIT_DIST and off5.crowd_wait_target_id == r1.id,
              f"dist={d5} tid={off5.crowd_wait_target_id}")
        check("离线等待状态文案一致",
              off5.status == "怪堆观望 · 等待怪靠近", f"status={off5.status}")
        drive(off5, ro5, p5, t5, 26, r1, (r2, r3, r4))
        check("离线超时同样回退直钻贴身",
              off5.crowd_wait_until == 0 and p5.distance_to(r1) <= 1,
              f"until={off5.crowd_wait_until} dist={p5.distance_to(r1)}")
        despawn(srv, p5, r1, r2, r3, r4)
        check("离线实例新字段可读写（slots 已声明）",
              isinstance(off5.last_wide_toggle_at, int)
              and isinstance(off5.crowd_wait_closed, bool),
              f"toggle_at={off5.last_wide_toggle_at}")
    finally:
        db.close()
        for suffix in ("", "-wal", "-shm"):
            q = Path(str(db_path) + suffix)
            if q.exists():
                q.unlink()

    print(f"\n结论: {PASS} PASS / {FAIL} FAIL")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
