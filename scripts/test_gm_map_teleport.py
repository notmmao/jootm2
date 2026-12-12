#!/usr/bin/env python3
"""GM 大地图看人 + 在线列表传送：服务端离线回归（Python 3.10）。

覆盖 docs/GM-MAP-TELEPORT-PLAN-20261212.md 的规则清单：
- GM 打开大地图一次快照仅含当前图玩家名/x/y；非 GM 构造请求被拒且不拿到坐标；
- GM「传送」落到目标 3~5 格内可通行、未被占、不与目标重叠的格子；
- 复用 @移动 链路，GM 操作进 gm 审计；非 GM 构造传送请求被拒且位置不变；
- 跨图沿用既有 @移动 能力；目标是自己时明确拒绝；自己行不显示按钮由 UI 测试覆盖。

用法：D:/Python310/python.exe scripts/test_gm_map_teleport.py
"""
from __future__ import annotations

import json
import sys
import time
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver.config import load  # noqa: E402
from pyserver.db import Database  # noqa: E402
from pyserver.service import GameService  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: object = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {name}" + (f"  · {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  FAIL  {name}" + (f"  · {detail}" if detail else ""))


class Session:
    def __init__(self):
        self.messages: list[dict] = []
        self.account_id = 0
        self.account_name = ""

    def send_json(self, obj):
        self.messages.append(obj)

    def send_text(self, text):
        self.messages.append(json.loads(text))

    def drain(self):
        self.messages.clear()

    def close(self):
        pass


def make_player(service, account: str, name: str):
    sess = Session()
    steps = (
        {"type": "register", "username": account, "password": "test12345"},
        {"type": "login", "username": account, "password": "test12345"},
        {"type": "listCharacters"},
        {"type": "createCharacter", "name": name, "sex": 0, "hair": 1, "job": 0},
        {"type": "enterGame", "name": name},
        {"type": "noticeOk", "name": name},
    )
    for step in steps:
        service.on_message(sess, json.dumps(step, ensure_ascii=False))
    return service.find_by_session(sess), sess


def pick_open_spot(game_map, ox: int, oy: int, service):
    """在 (ox,oy) 附近找一个 3 格环有可站落点的格子，避免依赖具体地图数据。"""
    for r in range(2, 40):
        for dx, dy in ((r, 0), (0, r), (-r, 0), (0, -r), (r, r), (-r, -r)):
            x, y = ox + dx, oy + dy
            if not game_map.inside(x, y) or not game_map.can_walk(x, y):
                continue
            landing = service._gm_landing_near(game_map, x, y)
            if landing and landing[2] == 3:
                return x, y
    return ox, oy


def audit_rows(log_path: Path) -> list[dict]:
    if not log_path.exists():
        return []
    return [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main() -> int:
    tmp = ROOT / "data" / "tmp" / f"_gm_teleport_{int(time.time())}"
    tmp.mkdir(parents=True, exist_ok=True)
    cfg = replace(load(), ops_log_dir=str(tmp / "logs"), ops_gm_log_enabled=1)
    db = Database(tmp / "test.db")
    db.seed_game_data(cfg.mud2_dir)
    service = GameService(cfg, db)
    w = service.world

    print("\n[0] 准备 GM / 普通玩家 / 同图目标 / 跨图目标")
    gm, gm_sess = make_player(service, "player", "GMHero")
    target, target_sess = make_player(service, "gm_t_normal", "MapTarget")
    other, other_sess = make_player(service, "gm_t_other", "CrossTarget")
    check("GM 账号按 config.GM_ACCOUNTS 识别", bool(gm and gm.is_gm),
          f"is_gm={getattr(gm, 'is_gm', None)}")
    check("普通账号无 GM 权限", bool(target and not target.is_gm))
    if not (gm and target and other):
        return 1

    home = w.get_or_load_map("0")
    tx, ty = pick_open_spot(home, w.start_x + 12, w.start_y, service)
    w.change_map(target, home.name, tx, ty)
    check("同图目标落点可走", home.can_walk(tx, ty), f"({tx},{ty})")

    far_map = w.get_or_load_map("D401")
    fx, fy = pick_open_spot(far_map, 76, 14, service)
    w.change_map(other, far_map.name, fx, fy)
    check("跨图目标落点可走", far_map.can_walk(fx, fy), f"D401({fx},{fy})")
    gm_sess.drain(); target_sess.drain(); other_sess.drain()

    print("\n[1] 大地图快照：GM 只看当前图玩家，不暴露坐标给普通玩家")
    service.on_message(gm_sess, json.dumps({"type": "gmMapPlayers"}))
    snap = [m for m in gm_sess.messages if m.get("type") == "gmMapPlayers"]
    check("GM 收到快照", bool(snap and snap[-1].get("ok")), str(snap[-1:] and snap[-1].get("ok")))
    rows = (snap[-1].get("players") if snap else []) or []
    names = {r.get("name") for r in rows}
    check("快照含同图目标", "MapTarget" in names, str(names))
    check("快照排除 GM 自己", "GMHero" not in names, str(names))
    check("快照排除跨图玩家", "CrossTarget" not in names, str(names))
    check("快照字段最小集 name/x/y",
          all(set(r) == {"name", "x", "y"} for r in rows), str(rows[:2]))
    check("快照坐标与目标一致",
          any(r["name"] == "MapTarget" and r["x"] == tx and r["y"] == ty for r in rows))

    other_sess.drain()
    service.on_message(other_sess, json.dumps({"type": "gmMapPlayers"}))
    denied = [m for m in other_sess.messages if m.get("type") == "gmMapPlayers"]
    check("非 GM 快照请求被拒",
          bool(denied and denied[-1].get("ok") is False and not denied[-1].get("players")),
          str(denied[-1:] or denied))
    check("非 GM 无法拿到坐标字符串",
          "MapTarget" not in json.dumps(denied, ensure_ascii=False))

    print("\n[2] 非 GM 构造 gmTeleportTo：拒绝且不移动")
    before = (other.map.name, other.x, other.y)
    other_sess.drain()
    service.on_message(other_sess, json.dumps(
        {"type": "gmTeleportTo", "name": "MapTarget"}, ensure_ascii=False))
    tp_denied = [m for m in other_sess.messages if m.get("type") == "gmTeleportTo"]
    check("非 GM 传送被拒",
          bool(tp_denied and tp_denied[-1].get("ok") is False), str(tp_denied[-1:] or tp_denied))
    check("非 GM 位置未变", (other.map.name, other.x, other.y) == before,
          f"{(other.map.name, other.x, other.y)}")

    print("\n[3] GM 同图传送：3~5 格可通行、不重叠、复用 @移动")
    gm_sess.drain()
    service.on_message(gm_sess, json.dumps(
        {"type": "gmTeleportTo", "name": "MapTarget"}, ensure_ascii=False))
    acks = [m for m in gm_sess.messages if m.get("type") == "gmTeleportTo"]
    check("GM 收到传送回执", bool(acks and acks[-1].get("ok")), str(acks[-1:] or acks))
    ack = acks[-1] if acks else {}
    dist = max(abs(gm.x - target.x), abs(gm.y - target.y))
    check("落点距目标 3~5 格", 3 <= dist <= 5, f"dist={dist}, ack={ack}")
    check("落点与目标不重叠", (gm.x, gm.y) != (target.x, target.y), f"GM=({gm.x},{gm.y})")
    check("落点可通行", gm.map.can_walk(gm.x, gm.y), f"({gm.x},{gm.y})")
    check("落点非闭门格", not (gm.map.is_door(gm.x, gm.y)
                          and not gm.map.is_door_open(gm.x, gm.y)))
    check("GM 视角收到 changeMap 快照",
          any(m.get("type") == "changeMap" and m.get("player", {}).get("id") == gm.id
              for m in gm_sess.messages))
    check("回执坐标与角色实际坐标一致",
          (ack.get("x"), ack.get("y")) == (gm.x, gm.y), str(ack))
    check("落点另有占位者（传送后自己）不算重叠目标",
          not (gm.map.occupied(target.x, target.y) and dist == 0))

    print("\n[4] 跨图沿用 @移动 + 目标为自己时拒绝")
    gm_sess.drain()
    service.on_message(gm_sess, json.dumps(
        {"type": "gmTeleportTo", "name": "CrossTarget"}, ensure_ascii=False))
    cross_ack = [m for m in gm_sess.messages if m.get("type") == "gmTeleportTo"]
    check("跨图传送成功（既有 @移动 能力）",
          bool(cross_ack and cross_ack[-1].get("ok")
               and cross_ack[-1].get("map") == "D401"), str(cross_ack[-1:] or cross_ack))
    cross_dist = max(abs(gm.x - other.x), abs(gm.y - other.y))
    check("跨图落点不与目标重叠", (gm.x, gm.y) != (other.x, other.y)
          and gm.map.can_walk(gm.x, gm.y), f"dist={cross_dist}")
    gm_sess.drain()
    service.on_message(gm_sess, json.dumps(
        {"type": "gmTeleportTo", "name": "GMHero"}, ensure_ascii=False))
    self_ack = [m for m in gm_sess.messages if m.get("type") == "gmTeleportTo"]
    check("传送自己被明确拒绝",
          bool(self_ack and self_ack[-1].get("ok") is False
               and self_ack[-1].get("reason") == "目标是自己"), str(self_ack[-1:] or self_ack))

    print("\n[5] GM 审计：既有 gm 命令日志 + 传送目标事件 + 非 GM 拒绝")
    service.gm_log.flush()
    logs = audit_rows(service.gm_log.path) if service.gm_log.path else []
    check("gm 审计含 @移动 命令",
          any(r.get("kind") == "gm" and r.get("cmd") == "移动" for r in logs),
          str([r.get("command") for r in logs if r.get("kind") == "gm"][-3:]))
    check("gm 审计含传送目标",
          any(r.get("kind") == "gm_teleport_to" and r.get("target") in ("MapTarget", "CrossTarget")
              for r in logs),
          str([r for r in logs if r.get("kind") == "gm_teleport_to"][-2:]))
    check("gm 审计含非 GM 拒绝",
          any(r.get("kind") == "gm_denied" and r.get("command") in ("gmMapPlayers", "gmTeleportTo")
              for r in logs),
          str([r.get("command") for r in logs if r.get("kind") == "gm_denied"]))

    print("\n" + "=" * 64)
    print(f"结果: {PASS} PASS / {FAIL} FAIL")
    print("=" * 64)
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
