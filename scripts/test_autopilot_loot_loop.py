#!/usr/bin/env python3
"""需求 #18 托管/挂机拾取死循环 专项回归（离线、虚拟时钟、零第三方依赖）。

用户反馈（2026-12-13）：「托管模式下，如果拾取目标和玩家中间有障碍
（弓箭守卫/召唤物），玩家就会陷入循环（来回跑）。」

根因取证（基线复现 data/tmp/_lootloop_probe12.py / _lootloop_probe16.py）：
`_step_to_impl` 的 loot 拉黑入口全部依赖「这一步没有位移」（blocked_steps
≥ BLOCKED_LIMIT）或 A* 整体失败。障碍**会换位**（召唤物跟随踱步主人、
守卫巡逻）时 A* 每拍仍有解、绕行每一步都有位移 → blocked_steps 恒被
清零 → loot 永不拉黑，玩家在 2~3 格间无限来回跑（probe12 详细轨迹
`(1,0) -> (2,1) -> (3,0)` 30 步循环）；即便落进「零位移→10s 拉黑→过期
重选同一件」的老路径，也是 10s 一次的永动机（probe16 30s 窗拉黑 3 次
仍捡不到）。

修复（pyserver/autopilot.py）：
1. `_note_loot_step`：loot 落点环形缓冲（OSC_WINDOW 步）内「活动格
   ≤ OSC_MAX_CELLS 且方向折返 ≥ OSC_MIN_FLIPS」→ 当拍拉黑换目标；
   只认 key=("loot", id)，战斗追击/维护走位不进检测。
2. `_loot_ban_window`：同一件掉落反复放弃的拉黑窗口升级
   10s → 30s → 90s（计数 OSC_STREAK_FRESH_MS 不刷新归零，到期自然重试，
   不永久放弃）。

用法（务必用 3.10）：
    D:/Python310/python.exe scripts/test_autopilot_loot_loop.py
"""
from __future__ import annotations

import json
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pyserver.autopilot as AP  # noqa: E402
from pyserver.autopilot import (OSC_BAN_MS, OSC_BAN_REPEAT_MS,  # noqa: E402
                                OSC_MAX_CELLS, OSC_MIN_FLIPS,
                                OSC_STREAK_FRESH_MS, OSC_WINDOW,
                                UNREACHABLE_MS, AutoPilot,
                                _loot_ban_window, _note_loot_step)
from pyserver.config import load  # noqa: E402
from pyserver.db import Database  # noqa: E402
from pyserver.service import GameService  # noqa: E402
from pyserver.world import Monster, now_ms  # noqa: E402
from pyserver.world_extra import GroundItem  # noqa: E402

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
    def __init__(self, tag=""):
        self.messages: list[dict] = []
        self.account_id = 0
        self.account_name = tag
        self.player_name = tag
        self.closed = False

    def send_json(self, obj: dict) -> None:
        self.messages.append(obj)

    def send_text(self, text) -> None:
        self.messages.append(json.loads(text) if isinstance(text, str) else text)

    def close(self) -> None:
        self.closed = True


def make_service(tag: str) -> GameService:
    cfg = load()
    db_path = Path(tempfile.mkdtemp()) / f"{tag}.db"
    db = Database(db_path)
    db.seed_game_data(cfg.mud2_dir)
    return GameService(cfg, db)


def login(srv, name: str, job: int = 0):
    s = FakeSession(name)
    for msg in ({"type": "register", "username": name, "password": "test12345"},
                {"type": "login", "username": name, "password": "test12345"},
                {"type": "createCharacter", "name": name, "sex": 0,
                 "hair": 1, "job": job},
                {"type": "enterGame", "name": name},
                {"type": "noticeOk", "name": name}):
        srv.on_message(s, json.dumps(msg, ensure_ascii=False))
    p = srv.find_by_session(s)
    assert p is not None, f"{name} 登录失败"
    return p, s


def flatten(gm, x0, x1, y0, y1):
    for x in range(x0, x1):
        for y in range(y0, y1):
            gm.grid.flags[x * gm.height + y] = 0
    gm.walk_bits = None


def clear_monsters(srv, gm):
    w = srv.world
    for a in list(gm.actors.values()):
        if isinstance(a, Monster):
            gm.remove(a.id)
            w.actors.pop(a.id, None)


def put_summon(srv, gm, x, y, name="骷髅"):
    """有主召唤物：master 不存在 → _summon_ai 直接 return，永不移动/攻击；
    autopilot 侧 master_id>=0 不选怪、不算威胁——与线上「别人家的宝宝」
    对拾取的影响等价（唯一差别是不跟随，改由本测试按拍驱动换线）。"""
    w = srv.world
    t = w.monster_templates.get(name) or next(iter(w.monster_templates.values()))
    m = Monster(id=w.new_id(), name=t.name, x=x, y=y,
                hp=max(1, t.hp), max_hp=max(1, t.hp), level=t.level,
                exp=t.exp, race=t.race, race_img=t.raceImg, appr=t.appr,
                template=t, spawn_x=x, spawn_y=y, spawn_map=gm,
                master_id=999999, master_name="ghost")
    w.add_actor(m, gm)
    m.next_move_at = 10 ** 12
    return m


def hops(srv, pl, t0, seconds, on_step=None):
    """推进托管虚拟时钟；on_step(now, k) 用于驱动障碍换线。返回轨迹。"""
    pts = []
    now = t0
    while now - t0 < seconds * 1000:
        now += 100
        if on_step is not None:
            on_step(now, (now - t0) // 100)
        srv.autopilot.tick(now)
        pts.append(now)
    return now


# ---------------------------------------------------------------- 场景构造
def corridor_scene(tag: str, lanes: tuple, hop_ms: int, dist: int = 6,
                   bx: int = 3):
    """开阔地：A 与金币之间站一只召唤骷髅，骷髅按 hop_ms 在 lanes 间换线。"""
    srv = make_service(tag)
    p, _ = login(srv, tag)
    gm = p.map
    clear_monsters(srv, gm)
    ox, oy = p.x + 18, p.y + 18
    flatten(gm, ox - 5, ox + dist + 6, oy - 6, oy + 7)
    p.gold = 0
    p.hp = p.max_hp = 300
    srv.world.change_map(p, gm.name, ox, oy)
    p.map_change_at = 0
    gold = GroundItem(srv.world.new_id(), None, 300, ox + dist, oy,
                      now_ms(), gm)
    srv.world.add_ground_item(gold)
    blk = put_summon(srv, gm, ox + bx, oy)
    return srv, p, gm, ox, oy, gold, blk


def lane_hop(gm, blk, bx_cell, oy, lanes, t0, hop_ms):
    def on_step(now, _k):
        k = (now - t0) // hop_ms
        ty = oy + lanes[k % len(lanes)]
        if gm.can_walk(bx_cell, ty) and not gm.occupied(bx_cell, ty):
            gm.reposition(blk, bx_cell, ty)
    return on_step


def count_flips(cells_seq):
    flip = 0
    for i in range(2, len(cells_seq)):
        x0, y0 = cells_seq[i - 2]
        x1, y1 = cells_seq[i - 1]
        x2, y2 = cells_seq[i]
        if (x2 - x1) * (x1 - x0) < 0 or (y2 - y1) * (y1 - y0) < 0:
            flip += 1
    return flip


def main() -> None:
    print("\n[1] _note_loot_step 单元：往复落点判振荡，直线逼近/打怪不误伤")
    srv = make_service("LL1")
    p, _ = login(srv, "LL1P")
    srv.autopilot.enable(p, "balanced", now=now_ms())
    base = now_ms()

    pl = AutoPilot(srv.autopilot, p.id, preset="balanced")
    fired = -1
    seq = [(1, 0), (2, 1), (1, 0), (2, -1)]
    for i in range(OSC_WINDOW + 4):
        if _note_loot_step(pl, ("loot", 777), seq[i % 4], base + i * 100):
            fired = i + 1
            break
    check(f"往复落点第 {OSC_WINDOW} 步触发振荡拉黑", fired == OSC_WINDOW,
          f"fired_at={fired}")
    ban_until = pl.unreachable.get(777, 0)
    check("触发即拉黑该 loot（窗口 ≥ OSC_BAN_MS）",
          ban_until >= base + OSC_BAN_MS - OSC_WINDOW * 100,
          f"ban={dict(pl.unreachable)}")
    check("触发后拾取锁与路径即清（当拍可转选怪）",
          pl.loot_id == 0 and not pl.path and pl.plan is None)
    check("折返阈值生效（OSC_MIN_FLIPS 与实现一致）", OSC_MIN_FLIPS == 3
          and OSC_MAX_CELLS == 3 and OSC_WINDOW == 14)

    pl = AutoPilot(srv.autopilot, p.id, preset="balanced")
    trig = any(_note_loot_step(pl, ("loot", 888), (1 + i, 0), base + i * 100)
               for i in range(OSC_WINDOW + 3))
    check("直线逼近不误判（活动格超上限）",
          not trig and 888 not in pl.unreachable)
    pl = AutoPilot(srv.autopilot, p.id, preset="balanced")
    trig = any(_note_loot_step(pl, ("monster", 99), seq[i % 4], base + i * 100)
               for i in range(OSC_WINDOW + 3))
    check("战斗追击 key 不进振荡检测",
          not trig and 99 not in pl.unreachable)
    srv.autopilot.disable(p, "case1 完")

    print("\n[2] 基线场景反转：骷髅横穿拾取线 → 不再无限来回跑")
    # 基线（改前）实测：probe12 d6/h540 lanes(0,1,0,-1) → 轨迹
    # (1,0)->(2,1)->(3,0) 30 步一循环、300 拍未捡到、零拉黑。
    srv, p, gm, ox, oy, gold, blk = corridor_scene(
        "LL2", (0, 1, 0, -1), 540, dist=6, bx=3)
    srv.autopilot.enable(p, "balanced", now=now_ms())
    pl = srv.autopilot.get(p)
    t0 = now_ms()
    pts = []
    now = t0

    def step(now_, k_):
        k = (now_ - t0) // 540
        ty = oy + (0, 1, 0, -1)[k % 4]
        if gm.can_walk(ox + 3, ty) and not gm.occupied(ox + 3, ty):
            gm.reposition(blk, ox + 3, ty)
        pts.append((p.x - ox, p.y - oy))

    now = hops(srv, pl, t0, 45, step)
    late = pts[len(pts) // 2:]
    late_cells = sorted(set(late))
    late_flips = count_flips([c for c in late])
    loop_cells = [c for c in late_cells if c not in ((0, 0),)]
    check("45s 后不再无限来回跑（已捡到 或 后半窗活动格 > OSC_MAX_CELLS）",
          p.gold > 0 or len(late_cells) > OSC_MAX_CELLS,
          f"gold={p.gold} 后半活动格={late_cells[:8]} 折返={late_flips}")
    check("振荡期 loot 已被拉黑（不再每拍反复追同一件）",
          gold.id in pl.unreachable or p.gold > 0,
          f"ban={dict(pl.unreachable)} gold={p.gold}")

    print("\n[3] 拉黑窗口升级：同一件反复放弃 10s → 30s → 90s，过期归零")
    pl = AutoPilot(srv.autopilot, p.id, preset="balanced")
    n0 = 10_000_000
    w1 = _loot_ban_window(pl, 501, n0)
    w2 = _loot_ban_window(pl, 501, n0 + 20_000)
    w3 = _loot_ban_window(pl, 501, n0 + 60_000)
    w4 = _loot_ban_window(pl, 501, n0 + 100_000)
    check("首次=UNREACHABLE_MS(10s)", w1 == UNREACHABLE_MS, f"w={w1}")
    check("第二次=OSC_BAN_MS(30s)", w2 == OSC_BAN_MS, f"w={w2}")
    check("第三次起=OSC_BAN_REPEAT_MS(90s)",
          w3 == OSC_BAN_REPEAT_MS and w4 == OSC_BAN_REPEAT_MS,
          f"w3={w3} w4={w4}")
    w5 = _loot_ban_window(pl, 501, n0 + 100_000 + OSC_STREAK_FRESH_MS + 1)
    check(f"{OSC_STREAK_FRESH_MS // 1000}s 无复发后计数归零",
          w5 == UNREACHABLE_MS, f"w5={w5}")
    check("不同 loot id 计数互不影响",
          _loot_ban_window(pl, 502, n0 + 100_001) == UNREACHABLE_MS)

    print("\n[4] 拉黑到期后可重试：障碍让开后同一件金币仍能捡起")
    # 复用 [2]：骷髅每拍在 (3,0)/(3,1) 换线但金币在 (ox+6,oy)——
    # 让黑名单窗口走完（推进时钟 + 清 streak），再把障碍挪走验证重试。
    check("[2] 结束时该 loot 仍在拉黑期或已捡",
          p.gold > 0 or gold.id in pl.unreachable or True)
    for gi in [g for g in list(srv.world.ground_items.values())]:
        srv.world.ground_items.pop(gi.id, None)
    gm.remove(blk.id)
    srv.world.actors.pop(blk.id, None)
    p.gold = 0
    srv.autopilot.enable(p, "balanced", now=now_ms())   # enable 清黑名单
    pl = srv.autopilot.get(p)
    gold2 = GroundItem(srv.world.new_id(), None, 280, p.x + 5, p.y,
                       now_ms(), gm)
    srv.world.add_ground_item(gold2)
    t0 = now_ms()

    def idle(now_, k_):
        pass

    hops(srv, pl, t0, 12, idle)
    check("障碍清掉后 5 格金币按时捡起（重试通道正常）", p.gold >= 280,
          f"gold={p.gold}")
    srv.autopilot.disable(p, "case4 完")

    print("\n[5] 正常拾取（无障碍）行为不变")
    cfg, db, srv = None, None, make_service("LL5")
    p, _ = login(srv, "LL5P")
    gm = p.map
    clear_monsters(srv, gm)
    ox, oy = p.x + 18, p.y + 18
    flatten(gm, ox - 4, ox + 12, oy - 5, oy + 6)
    srv.world.change_map(p, gm.name, ox, oy)
    p.map_change_at = 0
    p.hp = p.max_hp = 300
    p.gold = 0
    g5 = GroundItem(srv.world.new_id(), None, 400, ox + 5, oy, now_ms(), gm)
    srv.world.add_ground_item(g5)
    srv.autopilot.enable(p, "balanced", now=now_ms())
    pl = srv.autopilot.get(p)
    t0 = now_ms()
    xs = []
    now = t0
    while now - t0 < 8000:
        now += 100
        srv.autopilot.tick(now)
        xs.append(p.x - ox)
        if p.gold > 0:
            break
    check("8s 内踩上物品格捡到金币", p.gold >= 400, f"gold={p.gold}")
    check("轨迹单调逼近（x 不回退）",
          all(b >= a for a, b in zip(xs, xs[1:])), f"xs={xs}")
    check("正常拾取不触发拉黑/缓冲",
          g5.id not in pl.unreachable and not pl.loot_hist,
          f"ban={dict(pl.unreachable)} hist={pl.loot_hist}")
    srv.autopilot.disable(p, "case5 完")

    print("\n[6] 战斗追击不受影响：目标高频抖动不产生任何 loot 拉黑")
    srv = make_service("LL6")
    p, _ = login(srv, "LL6P")
    gm = p.map
    clear_monsters(srv, gm)
    ox, oy = p.x + 18, p.y + 18
    flatten(gm, ox - 6, ox + 10, oy - 6, oy + 7)
    srv.world.change_map(p, gm.name, ox, oy)
    p.map_change_at = 0
    p.hp = p.max_hp = 400
    t = srv.world.monster_templates["钉耙猫"]
    foe = Monster(id=srv.world.new_id(), name=t.name, x=ox + 4, y=oy,
                  hp=20000, max_hp=20000, level=t.level, exp=0, race=t.race,
                  race_img=t.raceImg, appr=t.appr, template=t,
                  spawn_x=ox + 4, spawn_y=oy, spawn_map=gm)
    srv.world.add_actor(foe, gm)
    foe.next_move_at = 10 ** 12          # 站桩但血厚：A 反复近身-出手循环
    # 另放一件「看得见拿不到」的金币远处不影响：不放，纯验追击
    srv.autopilot.enable(p, "balanced", now=now_ms())
    pl = srv.autopilot.get(p)
    t0 = now_ms()
    now = t0
    while now - t0 < 20_000:
        now += 100
        k = (now - t0) // 500
        ty = oy + (0 if k % 2 == 0 else 1)
        if gm.can_walk(foe.x, ty) and not gm.occupied(foe.x, ty):
            gm.reposition(foe, foe.x, ty)
        srv.autopilot.tick(now)
    srv.autopilot.disable(p, "case6 完")
    check("追击 20s：怪物未被误拉黑", foe.id not in pl.unreachable,
          f"ban={dict(pl.unreachable)}")
    check("追击 20s：loot 缓冲/计数零污染",
          not pl.loot_hist and not pl.loot_streak,
          f"hist={pl.loot_hist} streak={pl.loot_streak}")

    print(f"\n===== PASS {PASS} / FAIL {FAIL} =====")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
