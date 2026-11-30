#!/usr/bin/env python3
"""尸王洞门（NEEDHOLE + ET_DIGOUTZOMBI）回归（Python 3.10）。

对照原版：ObjBase.pas:20237（NEEDHOLE 门要求脚下洞事件）、ObjMon.pas:1214
（race95 出土登记 TEvent，5 分钟）、ObjBase.pas:16607（NORECONNECT 登录改投）。

运行: D:/Python310/python.exe scripts/test_hole_gate.py
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from pyserver.world import HOLE_DIGUP_MS  # noqa: E402
from test_autopilot import make_service  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name} {detail}")


def main() -> None:
    _cfg, db, _db_path, srv = make_service()
    w = srv.world

    print("[flags 解析]")
    fl = w.map_flags_of("Q004")
    check("Q004 带 NEEDHOLE/NORECALL/NORECONNECT(D406)",
          {"NEEDHOLE", "NORECALL", "NORECONNECT(D406)"} <= fl, str(fl))
    check("大小写不敏感查询（q004）", "NEEDHOLE" in w.map_flags_of("q004"))
    check("未知图返回空标志集", w.map_flags_of("ZZZZ") == frozenset())
    check("NORECONNECT 目标=D406", w.noreconnect_target("Q004") == "D406",
          str(w.noreconnect_target("Q004")))
    check("无标志图无改投目标", w.noreconnect_target("D401") is None)

    print("[门与洞的判定]")
    gate = w.gate_at("D401", 148, 88)
    check("D401(148,88) 存在通往 Q004 的门", gate is not None and gate.dst_map == "Q004")
    player = SimpleNamespace(is_gm=False, x=148, y=88)
    now = int(time.time() * 1000)
    check("无洞踩门 = 不传送（原版 NEEDHOLE 语义）",
          not w.gate_open(player, gate, now))
    w.hole_state[("D401", 148, 88)] = now + HOLE_DIGUP_MS
    check("有洞踩门 = 可传送", w.gate_open(player, gate, now))
    check("洞存续期 = 原版 5 分钟", HOLE_DIGUP_MS == 300_000, str(HOLE_DIGUP_MS))
    check("洞到期后不可传送（并顺带清除）",
          not w.gate_open(player, gate, now + HOLE_DIGUP_MS + 1)
          and ("D401", 148, 88) not in w.hole_state)
    gm = SimpleNamespace(is_gm=True, x=148, y=88)
    check("GM 免检（本服调试约定）", w.gate_open(gm, gate, now))
    w.hole_state[("D401", 148, 88)] = now + HOLE_DIGUP_MS
    other_map = SimpleNamespace(is_gm=False, x=148, y=88)
    check("洞只认脚下格（异图不同步）",
          w.hole_at("D402", 148, 88, now) is False)
    w.hole_state.clear()

    print("[非 NEEDHOLE 门不受影响]")
    # 普通矿区层间门：无 NEEDHOLE，应永远放行。
    plain = None
    for gs in w.gates_by_src.values():
        for g in gs:
            if "NEEDHOLE" not in w.map_flags_of(g.dst_map) and g.src_map == "D401":
                plain = g
                break
        if plain:
            break
    check("存在 D401 普通门样本", plain is not None)
    if plain is not None:
        p2 = SimpleNamespace(is_gm=False, x=plain.src_x, y=plain.src_y)
        check("普通门无洞也放行", w.gate_open(p2, plain, now))

    print("[tick 过期清理]")
    w.hole_state[("D401", 1, 1)] = now - 1
    w.hole_state[("D401", 2, 2)] = now + 60_000
    w._expire_holes(now)
    check("过期洞被清、未过期保留",
          ("D401", 1, 1) not in w.hole_state and ("D401", 2, 2) in w.hole_state)
    w.hole_state.clear()
    db.close()
    print(f"\n结果: {PASS} PASS / {FAIL} FAIL")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
