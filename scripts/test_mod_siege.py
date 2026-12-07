#!/usr/bin/env python3
"""怪物攻城 mod 回归（Python 3.10）。

运行: D:/Python310/python.exe scripts/test_mod_siege.py

覆盖：mod 逻辑加载器（异常隔离/路径越界）、窗口判定、批次刷怪、守卫锁定、
GM 命令、结束清场、TXT 坏配置容错。不写库、不联网、不改线上。
"""
from __future__ import annotations

import importlib.util
import sys
import tempfile
from dataclasses import replace
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from pyserver.mod_logic import ModLogic  # noqa: E402
from pyserver.mods import Mod, ModSet  # noqa: E402
from pyserver.world import Monster, now_ms  # noqa: E402
from pyserver.util import GUARD_RACES  # noqa: E402
from test_autopilot import make_service  # noqa: E402

PASS = 0
FAIL = 0
TOTAL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name} {detail}")


def load_siege(config_dir: Path):
    path = ROOT / "mods" / "monster-siege" / "logic" / "siege.py"
    spec = importlib.util.spec_from_file_location(f"siege_test_{TOTAL}", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def write_cfg(d: Path, schedule: str, waves: str) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    (d / "schedule.txt").write_text(schedule, encoding="utf-8")
    (d / "waves.txt").write_text(waves, encoding="utf-8")
    return d


BASE_SCHEDULE = """\
; 注释行
enabled=1
days=6,7
start=14:00
end=16:00
map=0
maxAlive=8
cleanup=1
announce=0
force=0
"""
BASE_WAVES = """\
; 注释
wave=0 沃玛战士 3 330 270 6
wave=1000 沃玛勇士 2 331 271 6
"""

# ---- 1) 加载器 ----------------------------------------------------------
print("[loader]")
cfg, db, _db_path, srv = make_service()
check("基线 service 构造成功", srv.world is not None)
check("mod_logic 已挂载", isinstance(getattr(srv, "mod_logic", None), ModLogic))
check("纯数据 mod 不加载逻辑", len(srv.mod_logic.modules) == 0,
      str([m[0] for m in srv.mod_logic.modules]))

tmp = Path(tempfile.mkdtemp())
bad = tmp / "bad.py"
bad.write_text("raise RuntimeError('boom')\n", encoding="utf-8")
good = tmp / "good.py"
good.write_text("CALLED = []\n" "def setup(s): CALLED.append('setup')\n"
                "def on_tick(n): CALLED.append('tick')\n"
                "def on_gm(p,a): CALLED.append('gm'); return True\n", encoding="utf-8")
ml = ModLogic()
mods = ModSet((Mod("bad", tmp, {"logic": "bad.py"}),
               Mod("good", tmp, {"logic": "good.py"})))
ml.load(mods, srv)
check("坏 mod 不阻断加载", len(ml.modules) == 1, str(len(ml.modules)))
ml.on_tick(now_ms())
good_mod = sys.modules["_modlogic_good"]
check("on_tick 正常调用", "tick" in good_mod.CALLED)
check("on_gm 返回值透传", ml.on_gm(None, ["x"]) is True)

esc = ModSet((Mod("escape", tmp, {"logic": "../evil.py"}),))
ml2 = ModLogic()
ml2.load(esc, srv)
check("路径越界被拒绝", ml2.modules == [])

# ---- 2) 配置解析 --------------------------------------------------------
print("[config]")
s = load_siege(tmp)
siege = s.Siege(srv, write_cfg(tmp / "c1", BASE_SCHEDULE, BASE_WAVES))
check("开关解析", siege.cfg["enabled"] is True)
check("星期解析", siege.cfg["days"] == (6, 7), str(siege.cfg["days"]))
check("时段解析", siege.cfg["start_min"] == 840 and siege.cfg["end_min"] == 960)
check("上限解析", siege.cfg["max_alive"] == 8)
check("批次解析", len(siege.waves) == 2 and siege.waves[0].name == "沃玛战士")
check("批次延迟排序", siege.waves[0].delay_ms == 0 and siege.waves[1].delay_ms == 1000)

bad_cfg = write_cfg(tmp / "c2", "enabled=maybe\ndays=9,0\nstart=99:99\nmaxAlive=abc\nforce=0\n",
                    "wave=oops 怪 1 0 0\nnonsense\nwave=0 沃玛战士 2 330 270 6\n")
siege_bad = s.Siege(srv, bad_cfg)
check("坏 enabled 回落默认", siege_bad.cfg["enabled"] is True)
check("坏 days 回落默认", siege_bad.cfg["days"] == (6, 7))
check("坏时段回落默认", siege_bad.cfg["start_min"] == 840)
check("坏上限回落默认", siege_bad.cfg["max_alive"] == 160)
check("坏批次跳过", len(siege_bad.waves) == 1, str(len(siege_bad.waves)))

# ---- 3) 时间窗口 --------------------------------------------------------
print("[window]")
sat = datetime(2026, 12, 5, 14, 30)     # 周六 14:30
sun = datetime(2026, 12, 6, 15, 59)     # 周日 15:59
mon = datetime(2026, 12, 7, 15, 0)      # 周一
early = datetime(2026, 12, 5, 13, 59)
late = datetime(2026, 12, 5, 16, 0)
check("周六窗口内", siege.in_window(sat))
check("周日窗口内", siege.in_window(sun))
check("周一不开", not siege.in_window(mon))
check("提前不开", not siege.in_window(early))
check("到点结束", not siege.in_window(late))
cross = s.Siege(srv, write_cfg(tmp / "c3", BASE_SCHEDULE.replace("end=16:00", "end=02:00"), BASE_WAVES))
check("跨午夜窗口", cross.in_window(datetime(2026, 12, 5, 23, 0))
      and cross.in_window(datetime(2026, 12, 6, 1, 0))
      and not cross.in_window(datetime(2026, 12, 6, 3, 0)))

# ---- 4) 批次刷怪 --------------------------------------------------------
print("[spawn]")
svc2 = None
cfg2, db2, _p2, svc2 = make_service()
w = svc2.world
gm = w.get_or_load_map("0")
check("比奇省地图可加载", gm is not None)
siege2 = s.Siege(svc2, write_cfg(tmp / "c4", BASE_SCHEDULE, BASE_WAVES))
t0 = now_ms()
siege2._start(t0, forced=True)
siege2._spawn_due_waves(t0 + 1)
check("首批刷出 3 只", siege2._alive_count() == 3, str(siege2._alive_count()))
siege2._spawn_due_waves(t0 + 1001)
check("次批追加 2 只", siege2._alive_count() == 5, str(siege2._alive_count()))
siege2._spawn_due_waves(t0 + 5000)
check("批次不重复刷", siege2._alive_count() == 5 and siege2.wave_index == 2)
check("活动怪不重生", all((m := w.actor(mid)) is not None and m.no_respawn
                         and m.respawn_interval_ms == -1
                         for mid in siege2.spawned_ids))

# ---- 5) 守卫锁定 --------------------------------------------------------
print("[guard]")
tpl = w.monster_templates.get("大刀守卫") or w.monster_templates.get("弓箭守卫")
guard = None
for cand in w.monster_templates.values():
    if cand.race in GUARD_RACES and cand.hp > 0:
        tpl = cand
        break
check("找到守卫模板", tpl is not None, getattr(tpl, "name", ""))
if tpl is not None:
    guard = w._spawn_monster(gm, tpl, 330, 272, respawn_interval_ms=-1, allow_elite=False)
    siege2.guard_ids = {guard.id}
    raider = w.actor(next(iter(siege2.spawned_ids)))
    raider.x, raider.y = 330, 273
    raider.target_id = -1
    siege2._assign_guards()
    check("攻城怪锁定守卫", raider.target_id == guard.id,
          f"{raider.target_id} vs {guard.id}")
    guard.hp = 0
    guard.alive = False
    siege2._assign_guards()
    check("守卫死亡不锁", raider.target_id != guard.id)

# ---- 5b) 攻城怪打守卫的保底伤害（P2）------------------------------------
print("[guard dmg]")
check("保底伤害默认 3", siege2.cfg.get("guard_min_damage") == 3,
      str(siege2.cfg.get("guard_min_damage")))
check("活动怪带保底标记", all((m := w.actor(mid)) is not None
                              and m.siege_min_damage == 3
                              for mid in siege2.spawned_ids))
for name, raw, want in (("上限", "99", 20), ("下限", "0", 1), ("坏值", "abc", 3)):
    alt = s.Siege(srv, write_cfg(tmp / f"cmd{raw}", BASE_SCHEDULE
                                 + f"guard_min_damage={raw}\n", BASE_WAVES))
    check(f"保底伤害{name}钳制", alt.cfg["guard_min_damage"] == want,
          str(alt.cfg["guard_min_damage"]))

g2 = w._spawn_monster(gm, tpl, 340, 275, respawn_interval_ms=-1, allow_elite=False)
marked = w.actor(next(iter(siege2.spawned_ids)))
for _ in range(40):                     # 攻城怪贴脸砍守卫 40 拍
    marked.next_attack_at = 0
    marked.x, marked.y = 340, 276
    marked.target_id = g2.id
    w._monster_ai(marked, now_ms() + _ * 400)
check("攻城怪打守卫掉血（保底生效）", g2.hp <= 2000 - 3, f"{g2.hp}")
check("保底即 _ranged_damage 下界",
      min(w._ranged_damage(marked, g2) for _ in range(20)) >= 3,
      str([w._ranged_damage(marked, g2) for _ in range(3)]))

plain = w._spawn_monster(gm, marked.template, 340, 277,
                         respawn_interval_ms=-1, allow_elite=False)
plain.no_respawn = True
check("野怪默认不带保底标记", plain.siege_min_damage == 0)
hp_before = g2.hp
for _ in range(40):                     # 同名未标记怪打同一守卫
    plain.next_attack_at = 0
    plain.x, plain.y = 340, 277
    plain.target_id = g2.id
    w._monster_ai(plain, now_ms() + _ * 400)
check("未标记同名怪打守卫仍 0 伤", g2.hp == hp_before, f"{hp_before} -> {g2.hp}")

nf = w._spawn_monster(gm, w.monster_templates["刀卫"], 350, 280,
                      respawn_interval_ms=-1, allow_elite=False)
nf.no_respawn = True
check("非守卫目标不吃保底", nf.race not in GUARD_RACES
      and max(w._ranged_damage(marked, nf) for _ in range(20)) <= 0)
for mid in (g2.id, plain.id, nf.id):
    w.remove_actor(mid)

# ---- 6) 清场 / GM -------------------------------------------------------
print("[cleanup+gm]")
siege2._stop(now_ms())
check("清场后无存活活动怪", siege2._alive_count() == 0)
check("清场后 id 清空", siege2.spawned_ids == set())

class FakeSession:
    def __init__(self):
        self.sent = []
    def send_json(self, msg):
        self.sent.append(msg)

class FakePlayer:
    def __init__(self):
        self.session = FakeSession()

p = FakePlayer()
check("非攻城命令不接管", siege2.on_gm(p, ["帮助"]) is False)
check("攻城命令接管", siege2.on_gm(p, ["攻城", "start"]) is True)
check("GM start 强制开启", siege2.phase == "running" and siege2.forced)
siege2.on_gm(p, ["攻城", "status"])
check("status 有回复", any("状态=" in str(m.get("text", "")) for m in p.session.sent))
check("重复 start 被拦", siege2.on_gm(p, ["siege", "start"]) is True)
siege2.on_gm(p, ["攻城", "stop"])
check("GM stop 结束并抑制", siege2.phase == "idle" and siege2.suppress)
siege2.last_tick_ms = 0
siege2.on_tick(now_ms())
check("抑制期不自动重开", siege2.phase == "idle")
siege2.on_gm(p, ["攻城", "reload"])
check("reload 可热重载", len(siege2.waves) == 2)

# ---- 7) 端到端钩子 ------------------------------------------------------
print("[e2e]")
modpath = ROOT / "mods" / "monster-siege"
manifest = __import__("json").loads((modpath / "mod.json").read_text(encoding="utf-8"))
check("mod.json 声明 logic", manifest.get("logic") == "logic/siege.py")
ml3 = ModLogic()
ml3.load(ModSet((Mod("monster-siege", modpath, manifest),)), svc2)
check("真实 mod 逻辑加载成功", len(ml3.modules) == 1, str(len(ml3.modules)))
ml3.on_tick(now_ms())
ml3.on_gm(FakePlayer(), ["攻城", "stop"])
check("真实 mod GM 不抛异常", True)
ml3.shutdown()

db.close()
db2.close()
print(f"\n结果: {PASS} PASS / {FAIL} FAIL")
sys.exit(1 if FAIL else 0)
