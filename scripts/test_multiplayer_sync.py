#!/usr/bin/env python3
"""多人同步（残影）修复的服务端离线回归（纯标准库，Python 3.10）。

覆盖用户 2026-11-28 报告的「玩家/怪物走出视野后残影不消失」根因修复：
- A1 移动广播驱动 o.seen 记账 + 走出视野定向补 entityRemove
- A2 下线/过门/传送的 remove 按 seen 定向送达（不按半径漏发）；
  传送先解析目标地图成功，失败不产生 remove
- entityAdd/digUp 同样记账，防止后续走出无人补 remove

布局：地图「0」上一条 ≥24 格横向走廊（x0..x0+23, y0），观察者 B 固定在
x0+6 站着不动（update_sight 永远不跑），其余实体全部经广播路径进出视野。

用法：D:/Python310/python.exe scripts/test_multiplayer_sync.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver.config import load  # noqa: E402
from pyserver.db import Database  # noqa: E402
from pyserver.service import GameService  # noqa: E402
from pyserver.world import Monster, SIGHT_RANGE  # noqa: E402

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


class Session:
    def __init__(self):
        self.messages: list[dict] = []

    def send_json(self, obj):
        self.messages.append(obj)

    def send_text(self, text):
        self.messages.append(json.loads(text))

    def drain(self):
        self.messages.clear()

    def close(self):
        pass

    def types(self):
        return [m.get("type") for m in self.messages]

    def removes(self, actor_id: int):
        return [m for m in self.messages
                if m.get("type") == "entityRemove" and m.get("id") == actor_id]


def make_player(service, tag: str, job: int = 0):
    sess = Session()
    name = "S" + tag
    for msg in ({"type": "register", "username": name, "password": "test12345"},
                {"type": "login", "username": name, "password": "test12345"},
                {"type": "createCharacter", "name": name, "sex": 0,
                 "hair": 1, "job": job},
                {"type": "enterGame", "name": name},
                {"type": "noticeOk", "name": name}):
        service.on_message(sess, json.dumps(msg, ensure_ascii=False))
    return service.find_by_session(sess), sess


def build():
    cfg = load()
    db_path = ROOT / "data" / "jootm2-sync-test.db"
    for suffix in ("", "-wal", "-shm"):
        f = Path(str(db_path) + suffix)
        if f.exists():
            f.unlink()
    db = Database(db_path)
    db.seed_game_data(cfg.mud2_dir)
    service = GameService(cfg, db)
    return service, db_path


def place(gm, a, x: int, y: int) -> None:
    """把 actor 挪到 gm 上的 (x,y)（重排位索引，actors 表不动）。"""
    if a.map is not None:
        a.map.remove(a.id)
    a.x, a.y = x, y
    a.alive = True
    gm.add(a)


def find_corridor(gm, run: int):
    """找一条 y 固定、横向连续 run 格全部可走且无活体 actor 的走廊。"""
    for y in range(4, gm.height - 4):
        start = None
        for x in range(1, gm.width - 1):
            occupied = any(a.alive for a in gm.by_pos.get((x, y), ()))
            if gm.can_walk(x, y) and not occupied:
                if start is None:
                    start = x
                if x - start + 1 >= run:
                    return start, y
            else:
                start = None
    return None


def cheb(a, b) -> int:
    return max(abs(a.x - b.x), abs(a.y - b.y))


def main() -> int:
    service, db_path = build()
    w = service.world
    gm0 = w.get_or_load_map(w.default_map.name)

    A, sessA = make_player(service, "A")
    B, sessB = make_player(service, "B")
    C, sessC = make_player(service, "C")
    check("三名玩家成功进图", A is not None and B is not None and C is not None)

    cor = find_corridor(gm0, 24)
    check("找到 24 格无阻挡走廊", cor is not None, f"start={cor}")
    if cor is None:
        print("无法构造场景，终止")
        return 1
    x0, y0 = cor
    BX = x0 + 6                       # B 永远站这里（不自己走，A1 全靠广播路径）
    place(gm0, B, BX, y0)
    place(gm0, A, x0 + 8, y0)
    place(gm0, C, x0 + 7, y0)

    print("\n[1] move/entityAdd 广播驱动 seen 记账（A1 前半）")
    sessB.drain()
    w.broadcast_move(A)
    check("视野内 move 送达 B", "move" in sessB.types())
    check("B.seen 记账 A（move 带 entity 现场建实体路径同样记账）", A.id in B.seen,
          f"seen={sorted(B.seen)}")
    check("B 不给自己的 id 记账", B.id not in B.seen)
    sessB.drain()
    w.broadcast_entity_add(C)
    check("entityAdd 送达 B", "entityAdd" in sessB.types())
    check("B.seen 记账 C", C.id in B.seen)

    print("\n[2] A 走出静止 B 的视野 → 定向补 remove（A1 后半，残影根修）")
    sessB.drain()
    remove_step = None
    move_steps = []
    for step in range(1, SIGHT_RANGE + 4):   # A 从距 B 2 格向东走到距 B 15 格
        if not w.try_move(A, 2):              # dir2 = (+1,0) 东
            check(f"第 {step} 步 try_move 成功", False, "走廊被阻挡")
            break
        w.broadcast_move(A)
        d = cheb(A, B)
        got_move = "move" in sessB.types()
        got_rm = len(sessB.removes(A.id))
        if d <= SIGHT_RANGE:
            move_steps.append((step, d, got_move, A.id in B.seen))
        elif remove_step is None:
            remove_step = (step, d, got_rm)
    check("视野内每步 move 都送达 B 且 seen 持续记账",
          len(move_steps) >= 9 and all(g and s for (_, _, g, s) in move_steps),
          f"steps={move_steps}")
    check("A 走出 12 格的那一步 B 恰好收到 1 条 entityRemove(A)",
          remove_step is not None and remove_step[2] == 1,
          f"step,dist,rm={remove_step}")
    check("B.seen 已摘除 A", A.id not in B.seen)
    sessB.drain()
    w.try_move(A, 2)
    w.broadcast_move(A)   # 出视野后再走一步：move/remove 都不应再发给 B
    check("出视野后继续移动不再向 B 重复发 move/remove",
          not sessB.removes(A.id) and "move" not in sessB.types())

    print("\n[3] B 自己移动路径：update_sight 差分仍正常（remove + 回视野 add）")
    place(gm0, C, x0 + 22, y0)        # 清开 B 向东的路
    place(gm0, A, x0 + 1, y0)
    w.broadcast_move(A)               # A 距 B 5 格：seen 恢复记账
    check("A 回视野后 B.seen 重新记账 A", A.id in B.seen)
    sessB.drain()
    walked = 0
    for _ in range(9):                # B 向东走，远离 A（x0+1）
        if not w.try_move(B, 2):
            break
        w.broadcast_move(B)
        w.update_sight(B)
        walked += 1
    check("B 走开后 update_sight 差分发 entityRemove(A)",
          len(sessB.removes(A.id)) == 1 and A.id not in B.seen,
          f"walked={walked} dist={cheb(A, B)}")
    sessB.drain()
    place(gm0, B, BX, y0)             # B 回位（不经 move 广播）
    w.update_sight(B)
    check("B 回到 A 视野：update_sight 补 entityAdd(A)",
          any(m.get("type") == "entityAdd"
              and (m.get("entity") or {}).get("id") == A.id for m in sessB.messages)
          and A.id in B.seen)

    print("\n[4] 下线 remove 按 seen 定向送达（A2）")
    place(gm0, A, x0 + 8, y0)
    sessB.drain()
    w.broadcast_move(A)               # 视野内，seen 记账
    sessB.drain()
    service.on_disconnect(sessA)
    check("视野内下线：B 收到 entityRemove(A)", len(sessB.removes(A.id)) == 1
          and A.id not in B.seen)

    A2, sessA2 = make_player(service, "A2")
    place(gm0, A2, BX + SIGHT_RANGE + 1, y0)         # 距 B 13 格（半径外）
    B.seen.add(A2.id)                               # 「见过但此刻在半径外」
    sessB.drain()
    service.on_disconnect(sessA2)
    check("13 格外断线但 seen 含 A2：B 定向收到 remove（不按半径漏发）",
          len(sessB.removes(A2.id)) == 1 and A2.id not in B.seen)

    print("\n[5] 跨图传送（space_move）：旧图观察者收到 remove（A2）")
    other = None
    for n in w.available_maps:
        if n.lower() == gm0.name.lower():
            continue
        m2 = w.get_or_load_map(n)
        if m2 is not None and m2 is not gm0 and m2.width > 8 and m2.height > 8:
            other = m2.name
            break
    check("存在第二张可加载地图", other is not None, f"other={other}")
    place(gm0, C, x0 + 7, y0)
    sessB.drain()
    w.broadcast_move(C)
    check("传送前 B.seen 含 C", C.id in B.seen)
    dst = w.get_or_load_map(other)
    pos = w._free_near(dst, max(2, dst.width // 2), max(2, dst.height // 2), 5)
    moved = w.space_move(C, other, pos[0], pos[1])
    check("space_move 成功返回目标图", moved is not None)
    check("跨图传送：旧图 B 收到 entityRemove(C) 且 seen 摘除",
          len(sessB.removes(C.id)) == 1 and C.id not in B.seen)
    check("跨图传送：B 也收到 spaceMoveHide（原时序保留）",
          "spaceMoveHide" in sessB.types())

    print("\n[6] 传送目标图加载失败 → 不产生任何 remove/hide（A2 失败保护）")
    place(gm0, C, x0 + 7, y0)
    sessB.drain()
    w.broadcast_move(C)
    check("回原图后 B.seen 重新含 C", C.id in B.seen)
    sessB.drain()
    bad = w.space_move(C, "ZZNOPE99", 5, 5)
    check("不存在的目标地图 → space_move 返回 None", bad is None)
    check("失败传送不产生 entityRemove", not sessB.removes(C.id))
    check("失败传送不产生 spaceMoveHide", "spaceMoveHide" not in sessB.types())
    check("失败传送后 C 仍在原图原位置且 seen 完好",
          C.map is gm0 and C.id in B.seen and (C.x, C.y) == (x0 + 7, y0))

    print("\n[7] 怪物走出静止观察者视野 → 同样补 remove（A1 通用，怪同理）")
    m = Monster(id=w.new_id(), name="鹿", x=x0 + 8, y=y0, dir=0, alive=True)
    m.hp = m.max_hp = 40
    w.actors[m.id] = m
    gm0.add(m)
    sessB.drain()
    w.broadcast_move(m)
    check("视野内怪物 move 送达 B 且记账",
          "move" in sessB.types() and m.id in B.seen)
    sessB.drain()
    mono_rm = None
    for _ in range(SIGHT_RANGE + 3):
        if not w.try_move(m, 2):
            break
        w.broadcast_move(m)
        if cheb(m, B) > SIGHT_RANGE and sessB.removes(m.id):
            mono_rm = cheb(m, B)
            break
    check("怪物走出视野：B 定向收到该怪 entityRemove", mono_rm is not None,
          f"dist={mono_rm}")
    check("B.seen 摘除怪物", m.id not in B.seen)
    sessB.drain()
    w.remove_actor(m.id)              # seen 已摘除 → 不再重复发
    check("seen 已摘除后 remove_actor 不向 B 重复发 remove",
          not sessB.removes(m.id))
    m2 = Monster(id=w.new_id(), name="鸡", x=x0 + 19, y=y0, dir=0, alive=True)
    m2.hp = m2.max_hp = 15
    w.actors[m2.id] = m2
    gm0.add(m2)
    B.seen.add(m2.id)                 # 半径外（距 13）但见过 → remove 必须定向送达
    sessB.drain()
    w.remove_actor(m2.id)
    check("半径外但 seen 记账：remove_actor 定向送达",
          len(sessB.removes(m2.id)) == 1 and m2.id not in B.seen)

    print("\n[8] 未见过 + 半径外：断开不产生任何 remove（无噪声保证）")
    D, sessD = make_player(service, "D")
    place(gm0, D, BX + SIGHT_RANGE + 3, y0)          # 距 B 15 格
    B.seen.discard(D.id)                            # 强制「B 没见过 D」
    sessB.drain()
    service.on_disconnect(sessD)
    check("未见过且半径外的 D 下线：B 零 remove", not sessB.removes(D.id))

    print("\n[9] Bot/托管同款 _move 路径回归（走 service._move 而非直调 world）")
    # A 位已被回收，重开一个 E，用真实 move 消息序列驱动（autopilot/bots
    # 都是 srv._move(p.session, {...}) 同一入口），验证记账经生产路径生效。
    E, sessE = make_player(service, "E")
    place(gm0, E, x0 + 8, y0)
    E.map_change_at = 0          # 绕过换图 350ms 短锁（enterGame 刚设过）
    sessB.drain()
    service.on_message(sessE, json.dumps({"type": "move", "dir": 2, "run": False}))
    check("_move 生产路径：B 收到 move 且记账 E",
          "move" in sessB.types() and E.id in B.seen)
    for _ in range(SIGHT_RANGE + 3):
        service.on_message(sessE, json.dumps({"type": "move", "dir": 2, "run": False}))
        if cheb(E, B) > SIGHT_RANGE and sessB.removes(E.id):
            break
    check("_move 生产路径：E 走出视野 B 收到 remove",
          len(sessB.removes(E.id)) == 1 and E.id not in B.seen)
    check("_move 的 update_sight 不会给 E 发自身 remove",
          not sessE.removes(E.id))

    print(f"\n结果: {PASS} PASS / {FAIL} FAIL")
    for suffix in ("", "-wal", "-shm"):
        f = Path(str(db_path) + suffix)
        if f.exists():
            try:
                f.unlink()
            except OSError:
                pass
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
