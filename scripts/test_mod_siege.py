#!/usr/bin/env python3
"""怪物攻城 mod 回归（Python 3.10）。

运行: D:/Python310/python.exe scripts/test_mod_siege.py

覆盖：mod 逻辑加载器（异常隔离/路径越界）、窗口判定、批次刷怪、守卫锁定、
GM 命令、结束清场、TXT 坏配置容错；预告/倒计时阶段机、到点传送（含死亡
玩家排除、托管路径复位）、轮询结算统计、通用事件消息与 mod 自有 JSONL 日志。
不写库、不联网、不改线上（日志只写临时目录）。
"""
from __future__ import annotations

import importlib.util
import json
import sys
import time
import tempfile
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from pyserver.mod_logic import ModLogic  # noqa: E402
from pyserver.mods import Mod, ModSet  # noqa: E402
from pyserver.world import Monster, now_ms  # noqa: E402
from pyserver.util import GUARD_RACES  # noqa: E402
from test_autopilot import FakeSession as RealSession, login, make_service  # noqa: E402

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
log=0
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
loaded_logic_ids = {m[0] for m in srv.mod_logic.modules}
check("纯数据 mod 不加载逻辑",
      not ({"ddtl-sample", "chenchen", "chenchen5", "wagon", "shiwang-gate"} & loaded_logic_ids),
      str(sorted(loaded_logic_ids)))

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
check("预告默认 5 分钟", siege.cfg["notice_lead_min"] == 5)
check("倒计时默认 60 秒", siege.cfg["countdown_sec"] == 60)
check("BGM 默认留空（坑）", siege.cfg["bgm"] == "")
check("传送默认开启 + 比奇城中心落点",
      siege.cfg["teleport"] and siege.cfg["teleport_map"] == "0"
      and (siege.cfg["teleport_x"], siege.cfg["teleport_y"]) == (334, 266))
check("复活点避让默认关闭（活动期临时复活点替代）", siege.cfg["spawn_safe_radius"] == 0,
      str(siege.cfg["spawn_safe_radius"]))
check("活动复活点默认开启=比奇南门（289,618）",
      siege.cfg["revive"] is True and siege.cfg["revive_map"] == "0"
      and (siege.cfg["revive_x"], siege.cfg["revive_y"]) == (289, 618),
      str((siege.cfg["revive"], siege.cfg["revive_map"],
           siege.cfg["revive_x"], siege.cfg["revive_y"])))
revive_opt = s.Siege(srv, write_cfg(tmp / "c-revive", BASE_SCHEDULE
    + "revive=0\nreviveMap=3\nreviveX=845\nreviveY=674\n", BASE_WAVES))
check("活动复活点自定义/关闭解析",
      revive_opt.cfg["revive"] is False and revive_opt.cfg["revive_map"] == "3"
      and (revive_opt.cfg["revive_x"], revive_opt.cfg["revive_y"]) == (845, 674),
      str(revive_opt.cfg))
revive_bad = s.Siege(srv, write_cfg(tmp / "c-revive-bad", BASE_SCHEDULE
    + "revive=maybe\nreviveX=99999\nreviveY=abc\n", BASE_WAVES))
check("坏复活点配置回落/钳制", revive_bad.cfg["revive"] is True
      and revive_bad.cfg["revive_x"] == 1000 and revive_bad.cfg["revive_y"] == 618,
      str(revive_bad.cfg))
opt_cfg = write_cfg(tmp / "c1b", BASE_SCHEDULE
                    + "noticeLeadMinutes=12\ncountdownSeconds=90\n"
                      "teleport=0\nteleportMap=3\nteleportX=845\nteleportY=674\n"
                      "spawnSafeRadius=0\nbgm=siege_theme.mp3\nsfx=0\nlog=0\n", BASE_WAVES)
opt = s.Siege(srv, opt_cfg)
check("新增配置解析", opt.cfg["notice_lead_min"] == 12
      and opt.cfg["countdown_sec"] == 90 and opt.cfg["teleport"] is False
      and opt.cfg["teleport_map"] == "3" and opt.cfg["bgm"] == "siege_theme.mp3"
      and opt.cfg["sfx"] == 0 and opt.cfg["spawn_safe_radius"] == 0, str(opt.cfg))
bad_opt = s.Siege(srv, write_cfg(tmp / "c2b", BASE_SCHEDULE
                                 + "noticeLeadMinutes=999\ncountdownSeconds=abc\n"
                                   "teleport=maybe\nbgm=<script>alert(1)</script>\n"
                                   "sfx=-5\nlog=0\n", BASE_WAVES))
check("坏预告分钟钳制", bad_opt.cfg["notice_lead_min"] == 120)
check("坏倒计时回落默认", bad_opt.cfg["countdown_sec"] == 60)
check("坏传送开关回落默认", bad_opt.cfg["teleport"] is True)
check("坏 BGM 文件名被拒", bad_opt.cfg["bgm"] == "")
check("坏音效号钳制", bad_opt.cfg["sfx"] == 0)   # -5 → 下界 0
for raw, want in (("99", 20), ("-5", 0), ("abc", 0)):  # 坏值回落默认 0（避让已废弃）
    alt = s.Siege(srv, write_cfg(tmp / f"safe{raw}", BASE_SCHEDULE
                                 + f"spawnSafeRadius={raw}\n", BASE_WAVES))
    check(f"避让半径{raw}钳制", alt.cfg["spawn_safe_radius"] == want,
          str(alt.cfg["spawn_safe_radius"]))

# 自带音频 URL 下发（与外服入侵共用 HANDOFF §10.6 公共规范）
_prefix = "/resources/mods/monster-siege/assets/"
check("合法文件名生成 URL", s._asset_url("siege-v1.mp3") == _prefix + "siege-v1.mp3")
check("路径穿越被拒绝", s._asset_url("../evil.mp3") is None)
_cn_url = s._asset_url("攻城 预告.mp3")
check("中文与空格名生成 percent-encoded URL",
      s._asset_url("a b.mp3") == _prefix + "a%20b.mp3"
      and _cn_url is not None and _cn_url.startswith(_prefix)
      and "%20" in _cn_url and "%E6%94%BB" in _cn_url, str(_cn_url))
audio_cfg = write_cfg(
    tmp / "siege-audio",
    BASE_SCHEDULE.replace("announce=0", "announce=1")
    + "bgm=siege-v1.mp3\nsfx=alert-v1.mp3\nlog=0\n", BASE_WAVES)
audio_siege = s.Siege(srv, audio_cfg)
check("自带音频文件名被接受",
      audio_siege.cfg["bgm"] == "siege-v1.mp3"
      and audio_siege.cfg["sfx"] == "alert-v1.mp3", str(audio_siege.cfg))
bad_audio = s.Siege(srv, write_cfg(
    tmp / "siege-bad-audio",
    BASE_SCHEDULE + "bgm=../evil.mp3\nsfx=a?b.wav\nlog=0\n", BASE_WAVES))
check("非法音频名回落默认",
      bad_audio.cfg["bgm"] == "" and bad_audio.cfg["sfx"] == 100,
      str((bad_audio.cfg["bgm"], bad_audio.cfg["sfx"])))

_audio_events: list[dict] = []
_orig_bc = audio_siege.w.broadcast_all
audio_siege.w.broadcast_all = lambda m: _audio_events.append(dict(m))
try:
    audio_siege._event_notice("测试", "自带音效", sfx=audio_siege.cfg["sfx"])
    audio_siege._begin_countdown(now_ms(), 30)
    audio_siege._event_bgm(None, s._asset_url(audio_siege.cfg["bgm"]))
    audio_siege._event_bgm(None)
finally:
    audio_siege.w.broadcast_all = _orig_bc
check("公告 sfx 为 URL",
      any(m.get("type") == "eventNotice" and m.get("sfx") == _prefix + "alert-v1.mp3"
          for m in _audio_events), str(_audio_events))
check("倒计时下发 bgmUrl",
      any(m.get("type") == "eventCountdown"
          and m.get("bgmUrl") == _prefix + "siege-v1.mp3" for m in _audio_events))
_bgs = [m for m in _audio_events if m.get("type") == "eventBgm"]
check("开战 BGM 带 url 且 key 为空",
      len(_bgs) == 2 and _bgs[0].get("key") is None
      and _bgs[0].get("url") == _prefix + "siege-v1.mp3", str(_bgs))
check("收场回落消息无 url", "url" not in _bgs[-1], str(_bgs[-1]))

# 端到端：用户真实文件名（中文+空格+下划线）配进 schedule → eventBgm.url 必须
# 是百分号编码，且 unquote 可还原成原文件名（对应 net.py::_serve_file 的解码）。
_real_bgm = "_人类文明的征途将是星辰大海_-_S_T_A_Y_Delta Heavy Tribute__.mp3"
_real_siege = s.Siege(srv, write_cfg(
    tmp / "siege-real-bgm",
    BASE_SCHEDULE.replace("announce=0", "announce=1")
    + "bgm=" + _real_bgm + "\nlog=0\n", BASE_WAVES))
check("真实中文/空格 BGM 名被接受", _real_siege.cfg["bgm"] == _real_bgm,
      str(_real_siege.cfg["bgm"]))
_real_url = s._asset_url(_real_siege.cfg["bgm"])
_real_events: list[dict] = []
_orig_bc2 = _real_siege.w.broadcast_all
_real_siege.w.broadcast_all = lambda m: _real_events.append(dict(m))
try:
    _real_siege._event_bgm(None, _real_url)
finally:
    _real_siege.w.broadcast_all = _orig_bc2
_real_bgs = [m for m in _real_events if m.get("type") == "eventBgm"]
check("真实文件名下发 encoded url 且 unquote 还原",
      len(_real_bgs) == 1
      and _real_bgs[0].get("url", "").startswith(_prefix)
      and "%20" in _real_bgs[0].get("url", "")
      and unquote(_real_bgs[0]["url"]) == _prefix + _real_bgm,
      str(_real_bgs))

bad_cfg = write_cfg(tmp / "c2", "enabled=maybe\ndays=9,0\nstart=99:99\nmaxAlive=abc\nforce=0\nlog=0\n",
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

# ---- 4b) 复活点避让（2026-12-07 用户实测「上线在比奇复活点又被秒」）------
# 死亡登录 HP=14、落点 home±2；home 由 StartPoint 搬到 (334,266)。老配置
# 波次中心 (330,270) 距它仅 4 格，刷怪贴脸。现按本图全部登记复活点 +
# 传送落点避让 spawnSafeRadius（默认 8，= AGGRO_RANGE）。
print("[spawn-safe-radius]")
svc6 = None
cfg6, db6, _p6, svc6 = make_service()
w6 = svc6.world
gm6 = w6.get_or_load_map("0")
safe6 = siege2._safe_points("0")
check("避让点含比奇三处复活点", all(p in safe6 for p in
      ((289, 618), (650, 631), (334, 266))), str(safe6))
check("避让点含传送落点", (334, 266) in safe6, str(safe6))
check("避让点按图过滤（不含盟重复活点）",
      (503, 483) not in safe6 and (330, 330) not in safe6, str(safe6))
check("异图避让点为空", siege2._safe_points("999") == [])

# 中心压在复活点旁边 + 半径足够大 → 避让必须把怪推到 8 格外
safe_waves = "wave=0 沃玛战士 12 334 266 16\n"
siege6 = s.Siege(svc6, write_cfg(tmp / "c-safe", BASE_SCHEDULE
    + f"spawnSafeRadius=8\nlog=1\nlogDir={(tmp / 'safe-log').as_posix()}\n", safe_waves))
t6 = now_ms()
siege6._start(t6, forced=True)
siege6._spawn_due_waves(t6 + 1)
spawned6 = [w6.actor(mid) for mid in siege6.spawned_ids]
spawned6 = [m for m in spawned6 if isinstance(m, Monster)]
check("贴脸波次仍能刷出怪", len(spawned6) > 0, str(len(spawned6)))
check("刷出的怪全部避开复活点 8 格",
      all(max(abs(m.x - px), abs(m.y - py)) > 8
          for m in spawned6 for px, py in safe6),
      str([(m.x, m.y) for m in spawned6][:6]))
siege6.log.flush()
_wave_logs6 = [json.loads(x) for x in
               (siege6.log.path.read_text(encoding="utf-8").splitlines()
                if siege6.log.path else []) if x.strip()
               and json.loads(x).get("kind") == "wave_spawn"]
check("避让计数与刷出数一致",
      len(_wave_logs6) == 1
      and _wave_logs6[0].get("avoided") == _wave_logs6[0].get("spawned")
      and _wave_logs6[0].get("safe_radius") == 8, str(_wave_logs6))
siege6._stop(now_ms())
db6.close()

# 关闭避让（spawnSafeRadius=0）→ 允许贴着复活点刷，作为对照
svc7 = None
cfg7, db7, _p7, svc7 = make_service()
siege7 = s.Siege(svc7, write_cfg(tmp / "c-nosafe",
    BASE_SCHEDULE + "spawnSafeRadius=0\n", safe_waves))
t7 = now_ms()
siege7._start(t7, forced=True)
siege7._spawn_due_waves(t7 + 1)
near7 = sum(1 for mid in siege7.spawned_ids
            if isinstance((m := svc7.world.actor(mid)), Monster)
            and max(abs(m.x - 334), abs(m.y - 266)) <= 8)
check("关闭避让可贴复活点刷（对照）", near7 > 0, str(near7))
siege7._stop(now_ms())
db7.close()

# 半径太小、整圈都在安全区 → 回退普通刷怪，避免整批刷不出（教主波靠此兜底）
svc8 = None
cfg8, db8, _p8, svc8 = make_service()
siege8 = s.Siege(svc8, write_cfg(tmp / "c-tiny",
                                BASE_SCHEDULE + "spawnSafeRadius=8\n",
                                "wave=0 沃玛战士 5 334 266 1\n"))
t8 = now_ms()
siege8._start(t8, forced=True)
siege8._spawn_due_waves(t8 + 1)
check("安全区覆盖整圈时回退普通刷怪", siege8._alive_count() == 5,
      str(siege8._alive_count()))
siege8._stop(now_ms())
db8.close()

# 真实 waves.txt：主战场波次中心必须靠近传送落点 (334,266)，玩家传送后能看到怪
# （2026-12-07 用户拍板废弃避让，复活保护改由满血+无敌承担）。
import re as _re
_tele = (334, 266)
_main_waves = 0
for line in (ROOT / "mods" / "monster-siege" / "config" / "waves.txt").read_text(
        encoding="utf-8").splitlines():
    mt = _re.match(r"\s*wave=\d+\s+\S+\s+\d+\s+(\d+)\s+(\d+)\s+(\d+)", line)
    if not mt:
        continue
    wx, wy, wr = (int(mt.group(i)) for i in (1, 2, 3))
    d_tele = max(abs(wx - _tele[0]), abs(wy - _tele[1]))
    # 东门那一波 (649,646) 是「另一路涌入」，允许远离；其余必须在落点视野内
    if d_tele > 100:
        continue
    _main_waves += 1
    check(f"主战场波次中心 ({wx},{wy}) 距传送落点 ≤12 格（可见）",
          d_tele <= 12, f"距落点{d_tele} 半径{wr}")
check("主战场波次数 ≥4（东门波除外）", _main_waves >= 4, str(_main_waves))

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
# 2026-12-07 用户实测：GM start 直接跳 running 看不到倒计时。现在先走
# countdown 阶段，下发 eventCountdown，倒计时到点才开局并撑过窗口。
gm_events = []
orig_gm_bc = siege2.w.broadcast_all
orig_announce = siege2.cfg["announce"]
siege2.cfg["announce"] = 1            # BASE_SCHEDULE 默认 0，临时开以验广播
siege2.w.broadcast_all = lambda m: gm_events.append(dict(m))
try:
    check("攻城命令接管", siege2.on_gm(p, ["攻城", "start"]) is True)
finally:
    siege2.w.broadcast_all = orig_gm_bc
    siege2.cfg["announce"] = orig_announce
check("GM start 先进入倒计时", siege2.phase == "countdown"
      and siege2.gm_pending_start and siege2.countdown_until > now_ms())
check("GM start 下发一条 eventCountdown",
      sum(1 for m in gm_events if m.get("type") == "eventCountdown") == 1,
      str([m.get("type") for m in gm_events]))
_cd = next((m for m in gm_events if m.get("type") == "eventCountdown"), {})
check("倒计时常驻 hint 说明传送落点",
      "比奇城战场" in str(_cd.get("hint", ""))
      and f"{siege2.cfg['teleport_x']},{siege2.cfg['teleport_y']}" in str(_cd.get("hint", "")),
      str(_cd.get("hint")))
# 用户实测：GM 强制开启后下一拍就被非窗口分支清场结算。强制场次必须靠
# forced_until 撑过一个完整窗口时长；这里强制 in_window=False 复现该场景。
orig_in_window = siege2.in_window
siege2.in_window = lambda *a, **k: False
try:
    siege2.last_tick_ms = 0
    siege2.on_tick(now_ms())
    check("倒计时期间窗口外不提前开局、不清场", siege2.phase == "countdown"
          and siege2.forced_until > now_ms())
    # 把倒计时截止拨到过去，下一拍应真正开局（forced 保留）
    siege2.countdown_until = now_ms() - 1
    siege2.last_tick_ms = 0
    siege2.on_tick(now_ms())
    check("倒计时到点 forced 开局", siege2.phase == "running"
          and siege2.forced and siege2.forced_until > now_ms())
finally:
    siege2.in_window = orig_in_window
siege2.on_gm(p, ["攻城", "status"])
check("status 有回复", any("阶段=" in str(m.get("text", ""))
                      or "状态=" in str(m.get("text", "")) for m in p.session.sent))
check("重复 start 被拦", siege2.on_gm(p, ["siege", "start"]) is True)
siege2.on_gm(p, ["攻城", "stop"])
check("GM stop 结束并抑制", siege2.phase == "idle" and siege2.suppress)
siege2.last_tick_ms = 0
siege2.on_tick(now_ms())
check("抑制期不自动重开", siege2.phase == "idle")
siege2.on_gm(p, ["攻城", "reload"])
check("reload 可热重载", len(siege2.waves) == 2)

# ---- 6b) 怪全灭自动结算 + BGM 回落 -------------------------------------
print("[auto-settle-on-clear]")
svc4 = None
cfg4, db4, _p4, svc4 = make_service()
siege4 = s.Siege(svc4, write_cfg(
    tmp / "c-auto-settle",
    BASE_SCHEDULE.replace("announce=0", "announce=1") + "bgm=siege-v1.mp3\n",
    BASE_WAVES))
w4 = svc4.world
auto_events: list[dict] = []
orig_auto_bc = w4.broadcast_all
w4.broadcast_all = lambda m: auto_events.append(dict(m))
orig_auto_window = siege4.in_window
siege4.in_window = lambda *a, **k: True
try:
    t0a = now_ms()
    siege4._start(t0a, forced=True)
    siege4._spawn_due_waves(t0a + 5000)   # 两批全部刷出
    check("自动结算前置：两批已刷完且有怪",
          siege4.wave_index == 2 and siege4._alive_count() > 0)
    # 第一批未刷完时杀光不应结算
    siege4.wave_index = 1
    for mid in list(siege4.spawned_ids):
        m4 = w4.actor(mid)
        if isinstance(m4, Monster):
            m4.alive = False
    siege4.last_tick_ms = 0
    siege4.on_tick(now_ms())
    check("批次未刷完不提前结算", siege4.phase == "running")
    # 刷完最后一批，再全灭
    siege4.wave_index = 2
    siege4.last_tick_ms = 0
    siege4.on_tick(now_ms())
    check("怪全灭自动收场", siege4.phase == "idle" and siege4.suppress)
    results4 = [m for m in auto_events if m.get("type") == "eventNotice"
                and m.get("level") == "result"]
    check("自动收场发结算通报", len(results4) == 1, str(results4))
    bgms4 = [m for m in auto_events if m.get("type") == "eventBgm"]
    check("自动收场 BGM 回落 play",
          len(bgms4) == 2 and bgms4[0].get("url")
          and bgms4[-1].get("key") is None and "url" not in bgms4[-1],
          str(bgms4))
finally:
    siege4.in_window = orig_auto_window
    w4.broadcast_all = orig_auto_bc
    siege4.log.close()
    db4.close()

# ---- 6c) 活怪满 5 分钟不得被索引回收 / 清场兜底 ------------------------
# 2026-12-07 用户实测「怪没杀完就出战报」：_poll_stats 旧代码不判 alive，
# 活怪刷出满 300s 即被踢出 spawned_ids → _alive_count 误报 0 提前结算，
# 且 _cleanup 只遍历索引导致活怪永久残留。
print("[stale-index-live-monster]")
svc5 = None
cfg5, db5, _p5, svc5 = make_service()
siege5 = s.Siege(svc5, write_cfg(tmp / "c-stale-index", BASE_SCHEDULE, BASE_WAVES))
w5 = svc5.world
try:
    t0b = now_ms()
    siege5._start(t0b, forced=True)
    siege5._spawn_due_waves(t0b + 100)
    ids5 = list(siege5.spawned_ids)
    check("索引回收前置：已刷出活动怪", len(ids5) > 0,
          f"ids={len(ids5)}")
    # 把所有活动怪的刷出时间伪造成 6 分钟前，模拟「满 5 分钟」。
    for mid in ids5:
        siege5._spawned_at[mid] = t0b - 360_000
    siege5._poll_stats(t0b + 10)
    check("活怪满 5 分钟仍在索引内",
          all(mid in siege5.spawned_ids for mid in ids5)
          and siege5._alive_count() == len(ids5),
          f"alive={siege5._alive_count()} expect={len(ids5)}")
    # 全批次刷完 + 活怪满 5 分钟，仍不得提前结算。
    siege5.wave_index = len(siege5.waves)
    siege5.last_tick_ms = 0
    siege5.on_tick(t0b + 20)
    check("活怪在场时不提前结算", siege5.phase == "running")
    # 索引异常丢失一只活怪，清场仍须按 event_tag 扫地图清掉实体。
    lost = ids5[0]
    siege5.spawned_ids.discard(lost)
    survivor = w5.actor(lost)
    check("清场前置：丢失索引的怪仍是活实体",
          isinstance(survivor, Monster) and survivor.alive)
    removed5 = siege5._cleanup()
    # remove_actor 只从实体表移除、不改 alive 字段，故按 actor 查询判定。
    check("清场兜底覆盖索引丢失的活怪",
          removed5 >= len(ids5) and w5.actor(lost) is None,
          f"removed={removed5} ids={len(ids5)} in_world={w5.actor(lost) is not None}")
finally:
    siege5.log.close()
    db5.close()

# ---- 7) 预告 / 倒计时 / 传送 / 结算 / 日志 ------------------------------
print("[notice-countdown-teleport-settle-log]")


class FakeDatetime(datetime):
    """可冻结的 datetime：Siege 内部 now() 与构造函数都走它。"""

    _fixed: datetime | None = None

    @classmethod
    def now(cls, tz=None):
        return cls._fixed if cls._fixed is not None else datetime.now(tz)


s.datetime = FakeDatetime
try:
    cfg3, db3, _p3, svc3 = make_service()
    w3 = svc3.world
    logdir = tmp / "siege-log"
    cfg3_dir = write_cfg(
        tmp / "c8",
        BASE_SCHEDULE.replace("announce=0", "announce=1")
        .replace("log=0", f"log=1\nlogDir={logdir.as_posix()}\nbgm=siege_test.mp3\n"),
        BASE_WAVES,
    )
    siege3 = s.Siege(svc3, cfg3_dir)
    events: list[dict] = []
    orig_broadcast = w3.broadcast_all
    w3.broadcast_all = lambda m: events.append(dict(m))

    hero = login(svc3, RealSession(), "SiegeHero")
    idle = login(svc3, RealSession(), "SiegeIdle")
    pilot_p = login(svc3, RealSession(), "SiegePilot")
    opted = login(svc3, RealSession(), "SiegeOptOut")
    gm3 = w3.get_or_load_map("0")
    hero.x, hero.y = 500, 500          # 离落点足够远，便于断言发生了传送
    idle.x, idle.y = 400, 400
    idle.alive = False                 # 死亡玩家不得被传送
    pilot_p.x, pilot_p.y = 450, 450    # 托管角色：不弹窗也不传送（需求 #13）
    opted.x, opted.y = 420, 420        # 选了不参与：本场不传送
    x0, y0 = idle.x, idle.y
    px0, py0 = pilot_p.x, pilot_p.y
    ox0, oy0 = opted.x, opted.y
    # 在线托管代理（autopilot.get 按 p.id 取）：需求 #13 起托管角色一律不传送，
    # 因此「换图后清旧路径」在本场景不再触发（保留 _reset_pilot_path 作兜底）。
    from types import SimpleNamespace
    pilot_stub = SimpleNamespace(path=[1, 2, 3], path_key=("old",),
                                 target_id=99, last_progress_at=0)
    svc3.autopilot._pilots[pilot_p.id] = pilot_stub

    def step(dt: datetime, at: int) -> None:
        FakeDatetime._fixed = dt
        siege3.last_tick_ms = 0
        siege3.on_tick(at)

    step(datetime(2026, 12, 5, 13, 55, 0), now_ms())
    notices = [m for m in events if m.get("type") == "eventNotice"]
    check("T-5 进入预告阶段", siege3.phase == "notice"
          and len(notices) == 1 and "分钟" in notices[0]["text"],
          f"{siege3.phase}/{len(notices)}")

    step(datetime(2026, 12, 5, 13, 59, 30), now_ms())
    cds = [m for m in events if m.get("type") == "eventCountdown"
           and not m.get("cancel")]
    step(datetime(2026, 12, 5, 13, 59, 30), now_ms())
    cds2 = [m for m in events if m.get("type") == "eventCountdown"
            and not m.get("cancel")]
    check("T-60 进入倒计时且只广播一条", siege3.phase == "countdown"
          and len(cds) == 1 and len(cds2) == 1
          and cds[0]["seconds"] == 30, f"{len(cds)}/{len(cds2)}")
    check("倒计时携带 BGM URL（倒计时即播）",
          cds[0].get("bgmUrl") == "/resources/mods/monster-siege/assets/siege_test.mp3",
          str(cds[0]))

    # ---- 需求 #13：倒计时阶段的「参加 / 不参与」选择框 ---------------------
    def chooser(p, mode: str | None = None) -> list[dict]:
        return [m for m in p.session.messages
                if m.get("type") == "eventChoice"
                and (mode is None or m.get("mode") == mode)]

    eq_hero = chooser(hero, "prompt")
    check("倒计时向在线未托管玩家弹选择框（含回传类型/选项/截止秒数）",
          len(eq_hero) == 1
          and eq_hero[0].get("replyType") == "siegeChoice"
          and [o["id"] for o in eq_hero[0].get("options", [])] == ["join", "skip"]
          and int(eq_hero[0].get("seconds") or 0) > 0,
          str(eq_hero[:1]))
    check("倒计时说明补充「可选择不参与，托管角色不参与」",
          "可选择不参与" in str(cds[0].get("hint", ""))
          and "托管" in str(cds[0].get("hint", "")), str(cds[0].get("hint")))
    check("托管角色不弹选择框", chooser(pilot_p) == [], str(chooser(pilot_p)))
    check("死亡角色不弹选择框", chooser(idle) == [], str(chooser(idle)))

    # 选「不参与」：走真实 WS 入口（核心 on_message → mod 自己挂上的 handler），
    # 顺带验证 handler 已在首拍挂上核心分派表。
    check("mod 自有选择消息已挂到核心分派表",
          svc3._handlers.get("siegeChoice") is not None)
    svc3.on_message(opted.session, json.dumps(
        {"type": "siegeChoice", "id": "monster-siege",
         "choiceId": eq_hero[0].get("choiceId"), "option": "skip"},
        ensure_ascii=False))
    check("选不参与记入本场选择", siege3.choice.get(opted.id) is False,
          str(siege3.choice))
    ack = [m for m in opted.session.messages if m.get("type") == "eventChoiceResult"]
    check("选不参与有回执文案",
          bool(ack) and ack[-1].get("ok") is True
          and "不参与" in str(ack[-1].get("text", "")), str(ack[-1:]))
    check("选不参与后挂「参加攻城」中途加入按钮",
          len(chooser(opted, "join")) == 1, str(chooser(opted, "join")))

    step(datetime(2026, 12, 5, 14, 0, 5), now_ms())
    bgms = [m for m in events if m.get("type") == "eventBgm"]
    check("到点转 running 并切 BGM", siege3.phase == "running"
          and any(m.get("url") == "/resources/mods/monster-siege/assets/siege_test.mp3"
                  for m in bgms),
          f"{siege3.phase}/{bgms}")
    check("传送活玩家到比奇城中心落点 ±8",
          abs(hero.x - 334) <= 8 and abs(hero.y - 266) <= 8,
          f"({hero.x},{hero.y})")
    cd_stage = next((m for m in events if m.get("type") == "eventCountdown"
                     and not m.get("cancel")), {})
    check("倒计时说明写明传送落点",
          "334,266" in str(cd_stage.get("hint", "")), str(cd_stage.get("hint")))
    check("死亡玩家不被传送", (idle.x, idle.y) == (x0, y0)
          and not idle.alive, f"({idle.x},{idle.y})")
    check("托管角色不被传送（需求 #13）",
          (pilot_p.x, pilot_p.y) == (px0, py0) and pilot_stub.path == [1, 2, 3]
          and pilot_stub.target_id == 99, f"({pilot_p.x},{pilot_p.y})")
    check("选择不参与者不被传送（需求 #13）",
          (opted.x, opted.y) == (ox0, oy0) and opted.id not in siege3._joined,
          f"({opted.x},{opted.y})")
    # 活动期临时复活点：只给被传送的活人登记，死亡玩家不登记。
    check("传送玩家登记活动复活点（默认比奇南门 289,618）",
          w3.event_revive_point(hero.name) == ("0", 289, 618)
          and w3.event_revive_point(idle.name) is None,
          str(w3.event_revive_point(hero.name)))
    check("不参与者/托管角色不登记活动复活点",
          w3.event_revive_point(opted.name) is None
          and w3.event_revive_point(pilot_p.name) is None,
          f"{w3.event_revive_point(opted.name)}/{w3.event_revive_point(pilot_p.name)}")
    check("活动开始有横幅", any(m.get("type") == "eventNotice"
                            and m.get("title") == "怪物攻城" for m in events))

    # ---- 需求 #13：running 阶段中途加入 ------------------------------------
    svc3.on_message(opted.session, json.dumps(
        {"type": "siegeChoice", "id": "monster-siege", "option": "join"},
        ensure_ascii=False))
    check("中途加入被传送到落点 ±8",
          abs(opted.x - 334) <= 8 and abs(opted.y - 266) <= 8,
          f"({opted.x},{opted.y})")
    check("中途加入计入参与者并登记活动复活点",
          opted.id in siege3.stats["participants"]
          and w3.event_revive_point(opted.name) == ("0", 289, 618),
          f"{opted.id in siege3.stats['participants']}/"
          f"{w3.event_revive_point(opted.name)}")
    ack2 = [m for m in opted.session.messages if m.get("type") == "eventChoiceResult"]
    check("中途加入有成功回执", bool(ack2) and ack2[-1].get("ok") is True,
          str(ack2[-1:]))

    victim = w3.actor(next(iter(siege3.spawned_ids)))
    victim.last_hiter_id = hero.id
    victim.alive = False
    step(datetime(2026, 12, 5, 14, 0, 6), now_ms() + 1000)
    check("轮询统计击杀归玩家", siege3.stats["kills"] == 1
          and siege3.stats["by_player"].get(hero.id) == 1,
          str(siege3.stats["by_player"]))

    fallen = login(svc3, RealSession(), "SiegeFallen")
    fallen.alive = False
    step(datetime(2026, 12, 5, 14, 0, 7), now_ms() + 2000)
    check("轮询统计阵亡人次", siege3.stats["deaths"] == 1
          and hero.id in siege3.stats["participants"],
          str(siege3.stats["deaths"]))

    step(datetime(2026, 12, 5, 16, 0, 1), now_ms() + 3000)
    results = [m for m in events if m.get("type") == "eventNotice"
               and m.get("level") == "result"]
    check("窗口结束发结算通报", siege3.phase == "idle" and len(results) == 1
          and "击杀 1" in results[0]["text"], str(results))
    check("活动结束清除临时复活点（之后死亡回原版 home）",
          not w3.event_revive_points, str(w3.event_revive_points))
    bgms_after = [m for m in events if m.get("type") == "eventBgm"]
    check("结算后 BGM 回落 play",
          bgms_after[-1].get("key") is None and len(bgms_after) == 2,
          str(bgms_after))
    # ---- 需求 #13：本场选择一次性，活动结束即清 ---------------------------
    check("活动结束清空本场选择（下一场默认参与）",
          not siege3.choice and not siege3._joined and not siege3._asked,
          f"{siege3.choice}/{siege3._joined}/{siege3._asked}")
    check("活动结束收掉选择弹窗与「参加攻城」按钮",
          any(m.get("type") == "eventChoice" and m.get("cancel") for m in events),
          str([m for m in events if m.get("type") == "eventChoice"]))

    siege3.log.close()
    w3.broadcast_all = orig_broadcast
    lines = [json.loads(x) for x in
             (logdir / f"{time.strftime('%Y-%m-%d')}.jsonl").read_text(
                 encoding="utf-8").splitlines() if x.strip()]
    kinds = {r["kind"] for r in lines}
    check("mod 日志覆盖全事件",
          {"config_load", "notice", "countdown_start", "teleport",
           "wave_spawn", "kill", "player_death", "settle", "stop",
           "opt_out", "opt_in", "opt_skip"} <= kinds,
          str(sorted(kinds)))
    opt_events = [r for r in lines if r["kind"] in ("opt_out", "opt_in")]
    check("opt_out / opt_in 事件带玩家与阶段",
          any(r["kind"] == "opt_out" and r.get("player") == "SiegeOptOut"
              and r.get("phase") == "countdown" for r in opt_events)
          and any(r["kind"] == "opt_in" and r.get("player") == "SiegeOptOut"
                  and r.get("live") is True for r in opt_events),
          str(opt_events))
    tele = [r for r in lines if r["kind"] == "teleport"]
    check("teleport 日志记录跳过人数（托管/不参与）",
          bool(tele) and tele[-1].get("count") == 1
          and tele[-1].get("skipped_pilot") == 1
          and tele[-1].get("opted_out") == 1, str(tele[-1:]))
    broken = s.SiegeLog(tmp / "good.py" / "nested")  # 父路径是文件 → 必失败
    broken.event("gm")
    check("日志 IO 失败静默降级", not broken.enabled and bool(broken.error))
    db3.close()
finally:
    FakeDatetime._fixed = None
    s.datetime = datetime

# ---- 8) 端到端钩子 ------------------------------------------------------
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

# ---- 9) 核心 GM 分发必须把命令词一并交给 mod ---------------------------
print("[gm-dispatch]")
received: list[list[str]] = []


class RecordingModLogic:
    def on_gm(self, player, args):
        received.append(list(args))
        return True


_orig_logic = srv.mod_logic
srv.mod_logic = RecordingModLogic()
try:
    _sess = RealSession()
    _p = login(srv, _sess, "GmProbe")
    _p.is_gm = True
    srv._say(_sess, {"type": "say", "text": "@攻城 start"})
    check("核心 mod GM 参数含命令词", received == [["攻城", "start"]], str(received))
    check("mod 接管后不再回未知命令",
          not any("未知命令" in str(m.get("text", "")) for m in _sess.messages))
finally:
    srv.mod_logic = _orig_logic

# ---- 10) 活动状态快照：登录恢复 + 指示器（HANDOFF-MODS §10.7）----------
print("[event-status]")
FakeDatetime._fixed = datetime(2026, 12, 5, 14, 30, 0)   # 周六窗口内，路径确定
cfg9, db9, _p9, svc9 = make_service()
w9 = svc9.world
cfg10_dir = write_cfg(
    tmp / "c10",
    BASE_SCHEDULE.replace("announce=0", "announce=1")
    .replace("log=0", f"log=1\nlogDir={logdir.as_posix()}\nbgm=siege_test.mp3\n"),
    BASE_WAVES,
)
siege10 = s.Siege(svc9, cfg10_dir)
ev9: list[dict] = []
_bc9 = w9.broadcast_all
w9.broadcast_all = lambda m: ev9.append(dict(m))
try:
    t0 = now_ms()
    siege10._begin_countdown(t0, 60)
    snap = w9.event_states.get("monster-siege")
    check("倒计时注册快照", snap is not None and snap["phase"] == "countdown"
          and snap.get("bgmUrl") == "/resources/mods/monster-siege/assets/siege_test.mp3",
          str(snap))
    check("倒计时快照广播 eventStatus",
          any(m.get("type") == "eventStatus" and m.get("phase") == "countdown"
              for m in ev9), str(ev9[-1:]))
    ev9.clear()
    siege10._start(t0 + 61_000, forced=True)
    siege10.on_tick(t0 + 61_000)
    check("running 快照带批次/存活明细与 BGM",
          w9.event_states.get("monster-siege", {}).get("phase") == "running"
          and isinstance(w9.event_states["monster-siege"].get("details"), list)
          and w9.event_states["monster-siege"].get("bgmUrl")
          == "/resources/mods/monster-siege/assets/siege_test.mp3",
          str(w9.event_states.get("monster-siege")))
    sess10 = RealSession()
    login(svc9, sess10, "SiegeLate")
    st10 = [m for m in sess10.messages if m.get("type") == "eventStatus"]
    check("活动进行中登录单播恢复", len(st10) == 1
          and st10[0].get("phase") == "running"
          and st10[0].get("remaining", 0) > 0
          and any(d.get("label") == "批次" for d in st10[0].get("details", [])),
          str(st10))
    # 存活变化 → 下一拍广播新快照；无变化不重复广播（签名比对）
    # 时刻推进注意 500ms 节流与批次 2 的 1000ms 延迟，都在 61s 基准上取
    ev9.clear()
    siege10.on_tick(t0 + 61_500)
    check("无变化不重复广播",
          not any(m.get("type") == "eventStatus" for m in ev9),
          str([m for m in ev9 if m.get("type") == "eventStatus"]))
    victim = next((mid for mid in siege10.spawned_ids
                   if isinstance((mv := w9.actor(mid)), Monster) and mv.alive), None)
    ev9.clear()
    if victim is not None:
        w9.remove_actor(victim)
        siege10.on_tick(t0 + 62_100)
    sts2 = [m for m in ev9 if m.get("type") == "eventStatus"]
    check("存活变化触发快照更新", victim is None or len(sts2) == 1, str(sts2))
    ev9.clear()
    siege10._stop(now_ms())
    check("结束注销快照并广播收态",
          "monster-siege" not in w9.event_states
          and any(m.get("type") == "eventStatus" and m.get("active") is False
                  for m in ev9), str(ev9[-2:]))
    sess11 = RealSession()
    login(svc9, sess11, "SiegeAfter")
    check("结束后登录无 eventStatus",
          not any(m.get("type") == "eventStatus" for m in sess11.messages))
finally:
    w9.broadcast_all = _bc9
    db9.close()

db.close()
db2.close()
print(f"\n结果: {PASS} PASS / {FAIL} FAIL")
sys.exit(1 if FAIL else 0)
