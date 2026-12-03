#!/usr/bin/env python3
"""按地图刷怪倍率（world.spawnRates）回归（Python 3.10）。

运行: D:/Python310/python.exe scripts/test_spawn_rate.py
"""
from __future__ import annotations

import random
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver.config import PROJECT_ROOT, load  # noqa: E402
from pyserver.gamedata import parse_mon_gen  # noqa: E402
from pyserver.world import Monster  # noqa: E402

sys.path.insert(0, str(ROOT / "scripts"))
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


def spawn_d022(rates: dict[str, float], *, respawn_one: bool = False):
    random.seed(42)  # 落点随机数固定，避免可走格/占位导致数量抖动
    cfg, db, _db_path, srv = make_service()
    w = srv.world
    w.config = replace(cfg, world_spawn_rates=rates)
    gm = w.get_or_load_map("D022")
    assert gm is not None, "D022.map 未加载"
    alive = lambda: sum(1 for a in gm.actors.values()
                        if isinstance(a, Monster) and a.alive)
    n = alive()
    if respawn_one:
        victim = next(a for a in gm.actors.values()
                      if isinstance(a, Monster) and a.alive)
        victim.pending_respawn = True
        victim.respawn_at = 0
        w._respawn_dead(int(time.time() * 1000))
        n_after = alive()
    else:
        n_after = n
    total_mon_gen = sum(e.count for e in w.mon_gen_entries
                        if e.map_id == "D022")
    db.close()
    return n, n_after, total_mon_gen


# ---- 1) 配置解析 --------------------------------------------------------
print("[config]")
# 用临时空配置验证默认态，避免与线上/本地已启用的倍率耦合。
empty_cfg = Path(tempfile.mkdtemp()) / "server.properties"
empty_cfg.write_text("\n", encoding="utf-8")
cfg = load(empty_cfg, root=PROJECT_ROOT)
check("默认无覆盖即 1 倍", cfg.world_spawn_rates == {},
      str(cfg.world_spawn_rates))

tmp = Path(tempfile.mkdtemp()) / "server.properties"
tmp.write_text(
    'world.spawnRates={"D022":3,"d405":0.5,"BAD":-1,"BAD2":"x","BAD3":99}\n',
    encoding="utf-8",
)
cfg = load(tmp, root=PROJECT_ROOT)
check("JSON 解析 + 地图 id 转小写 + 倍率转 float",
      cfg.world_spawn_rates == {"d022": 3.0, "d405": 0.5},
      str(cfg.world_spawn_rates))
check("负值/非数字/超上限被忽略",
      not any(k in cfg.world_spawn_rates for k in ("bad", "bad2", "bad3")),
      str(cfg.world_spawn_rates))

tmp.write_text("world.spawnRates={not json}\n", encoding="utf-8")
check("坏 JSON 不拖垮启动", load(tmp, root=PROJECT_ROOT).world_spawn_rates == {})

# ---- 2) 实际刷怪数量 ----------------------------------------------------
print("[spawn]")
entries = parse_mon_gen(ROOT / "gamedata/Mir200/Envir/MonGen.txt")
base = sum(e.count for e in entries if e.map_id == "D022")
check("MonGen 原值合计 58（未被改动）", base == 58, str(base))

n1, _, _ = spawn_d022({})
# 部分落点会撞墙/被占，实际生成数略低于 MonGen 合计属于原版行为。
check("默认配置按 MonGen 原值刷怪", 0.7 * base <= n1 <= base, f"{n1} vs {base}")

n3, _, _ = spawn_d022({"D022": 3})
check("D022 配 3 倍刷怪数量约 3 倍", 2.4 * n1 <= n3 <= 3.1 * n1,
      f"{n3} vs 1x={n1}")

n3lower, _, _ = spawn_d022({"d022": 3})
check("地图 id 大小写不敏感", n3lower == n3, f"{n3lower} vs {n3}")

nhalf, _, _ = spawn_d022({"D022": 0.5})
check("倍率 <1 生效（数量明显下降）", nhalf < n1 * 0.7, f"{nhalf} vs 1x={n1}")

# 其他图不受影响：与默认对比（用已加载的地图名做静态检查）
other = [e for e in entries if e.map_id == "D023"]
check("其他图配置不变（D023 仍是 MonGen 原值）",
      sum(e.count for e in other) == 193,
      str(sum(e.count for e in other)) + " (D023 原值)")

# ---- 3) 重生保持倍率 ----------------------------------------------------
print("[respawn]")
_, n_after, _ = spawn_d022({"D022": 3}, respawn_one=True)
check("死一只补一只（3 倍稳态不衰减）", n_after == n3 + 1,
      f"{n_after} vs {n3}+1")

# ---- 4) 低倍率保底：Boss 不能被向下取整抹掉 ----------------------------
print("[low-rate floor]")
random.seed(123)
cfg, db, _db_path, srv = make_service()
w = srv.world
w.config = replace(cfg, world_spawn_rates={"D024": 0.25})
hall = w.get_or_load_map("D024")
assert hall is not None, "D024.map 未加载"
alive = [a for a in hall.actors.values() if isinstance(a, Monster) and a.alive]
db.close()
boss_count = sum(1 for a in alive if a.name == "沃玛教主")
check("0.25 倍仍刷出沃玛教主（count=1 保底不归零）", boss_count >= 1,
      f"怪物 {len(alive)} 只 / 教主 {boss_count}")
check("0.25 倍大殿密度明显低于原值", 20 <= len(alive) <= 60,
      f"{len(alive)} vs MonGen 162")

# ---- 5) 按地图刷怪速度倍率（world.spawnSpeedRates）--------------------
print("[speed]")
check("速度倍率默认空字典（=全部 1 倍）",
      load(empty_cfg, root=PROJECT_ROOT).world_spawn_speed_rates == {})

tmp.write_text(
    'world.spawnSpeedRates={"D022":2,"d405":0.5,"BAD":-1,"BAD2":"x","BAD3":99,"ZERO":0}\n',
    encoding="utf-8",
)
speed_cfg = load(tmp, root=PROJECT_ROOT)
check("速度倍率 JSON 解析 + 地图 id 转小写",
      speed_cfg.world_spawn_speed_rates == {"d022": 2.0, "d405": 0.5},
      str(speed_cfg.world_spawn_speed_rates))
check("速度倍率 0/负/非数字/超上限被忽略",
      not any(k in speed_cfg.world_spawn_speed_rates
              for k in ("bad", "bad2", "bad3", "zero")),
      str(speed_cfg.world_spawn_speed_rates))
tmp.write_text("world.spawnSpeedRates={not json}\n", encoding="utf-8")
check("速度倍率坏 JSON 不拖垮启动",
      load(tmp, root=PROJECT_ROOT).world_spawn_speed_rates == {})


def intervals_with_speed(rates, map_id="D022"):
    """取该图所有存活怪的 respawn_interval_ms 集合（含 0 哨兵）。"""
    random.seed(42)
    cfg, db, _db_path, srv = make_service()
    w = srv.world
    w.config = replace(cfg, world_spawn_speed_rates=rates)
    gm = w.get_or_load_map(map_id)
    assert gm is not None, f"{map_id}.map 未加载"
    vals = {a.respawn_interval_ms for a in gm.actors.values()
            if isinstance(a, Monster) and a.alive}
    db.close()
    return vals


iv1 = intervals_with_speed({})
iv2 = intervals_with_speed({"D022": 2})
iv_slow = intervals_with_speed({"D022": 0.5})
nonzero1 = {v for v in iv1 if v > 0}
check("未配置时逐字沿用 MonGen ZenTime", len(nonzero1) > 0, str(sorted(iv1)))
check("倍率 2 = 间隔减半（刷得更快）",
      {v for v in iv2 if v > 0} == {max(1000, int(round(v / 2))) for v in nonzero1},
      f"1x={sorted(iv1)} 2x={sorted(iv2)}")
check("倍率 <1 = 间隔放慢",
      {v for v in iv_slow if v > 0} == {int(round(v / 0.5)) for v in nonzero1},
      f"1x={sorted(iv1)} 0.5x={sorted(iv_slow)}")
check("ZenTime<=0 的 0 值不被倍率改写", (0 in iv1) == (0 in iv2),
      f"1x 有0={0 in iv1}, 2x 有0={0 in iv2}")

d23_1 = intervals_with_speed({}, "D023")
d23_2 = intervals_with_speed({"D022": 2}, "D023")
check("只配 D022 时 D023 间隔完全不变", d23_1 == d23_2,
      f"{sorted(d23_1)} vs {sorted(d23_2)}")

print(f"\n结果: {PASS} PASS / {FAIL} FAIL")
sys.exit(1 if FAIL else 0)
