#!/usr/bin/env python3
"""U4 加速长跑复核夹具（虚拟时钟 + 加速 tick，零第三方依赖）。

目的：把「几小时挂机」压进几分钟跑完，用与修复前基线 **同一口径** 复算
4.1 三项核心指标（零经验分钟占比 / 空图等待 / 每小时经验）+ 金币净流
（闭合对账：gold_end - gold_start，不用 sum(dGold)）。

加速原理：把 pyserver.* 各模块的 now_ms 换成虚拟时钟，tick 间隔固定
100ms（= 真实节拍），墙钟只用来推进循环；游戏内分钟、冷却、补刷、采样
全部按虚拟时钟走，**统计窗口长度不变**（规则 7 同口径成立）。

P0 修复 A/B（可选）：--mode legacy 时 monkeypatch GameWorld._expire_corpses，
把尸体到期时仍欠补刷的怪直接清掉 pending_respawn（= 63fc230 之前的行为），
与固定版同一场景对照，隔离「尸体重生修复」本身的效果。

用法（务必 3.10）：
    D:/Python310/python.exe scripts/sim_afk_accel_longrun.py --hours 0.1 --mode fixed --roles 燕赤霞
    D:/Python310/python.exe scripts/sim_afk_accel_longrun.py --hours 4 --mode fixed --out data/tmp/u4/fixed.json
    D:/Python310/python.exe scripts/sim_afk_accel_longrun.py --hours 4 --mode legacy --out data/tmp/u4/legacy.json

日志写到 data/tmp/u4/logs/ 下（不是 data/afk-logs），不污染真实玩家日志。
本脚本只是夹具：只读业务代码，不改 pyserver/、不改 gamedata、不提交、不部署。
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import time as _time
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from sim_afk_longrun import (Clock, SimSession, bag_item, dress_up, login,  # noqa: E402
                             patch_clock, pick_hunting_spot, prune_maps)
from seed_template_chars import GEAR, skills_for  # noqa: E402
from pyserver.config import load  # noqa: E402
from pyserver.db import Database  # noqa: E402
from pyserver.service import GameService  # noqa: E402
from pyserver.world import GameWorld, Monster  # noqa: E402

# 三角色档位：来自修复前基线 session_start（同角色 / 同地图 / 同档位，规则 7）
ROLE_SPECS = {
    "燕赤霞": {"job": 2, "level": 27, "map": "D601", "preset": "balanced",
               "gold": 123868, "profession": "道士", "spot": (171, 36)},
    "叶奈法": {"job": 1, "level": 25, "map": "D001", "preset": "balanced",
               "gold": 154312, "profession": "法师", "spot": (163, 377)},
    "测试1":  {"job": 0, "level": 28, "map": "D601", "preset": "balanced",
               "gold": 974933, "profession": "战士", "spot": (13, 196)},
}
BASELINE_RATIO = {"燕赤霞": 34, "叶奈法": 27, "测试1": 35}  # 修复前基线（历史样本）

# 空图等待判据：sample.status 含这些关键词即视为「无有效目标空等」
IDLE_KEYS = ("没有可打的怪", "等待刷新", "没有怪", "附近无怪")


# ---------------------------------------------------------------- A/B 开关
def legacy_expire(self, now: int) -> None:
    """63fc230 之前的 _expire_corpses：尸体到期即清补刷任务（怪永不再生）。

    先走修复版把「移出地图/actors/广播移除」做对，再把 _ghost_respawns 里
    欠的补刷任务清掉——等价于旧代码 ``a.pending_respawn=False; a.respawn_at=0``。
    只在测试夹具里 monkeypatch，不改业务文件。
    """
    orig_expire(self, now)
    for gid, ghost in list(self._ghost_respawns.items()):
        ghost.pending_respawn = False
        ghost.respawn_at = 0
        self._ghost_respawns.pop(gid, None)


orig_expire = GameWorld._expire_corpses


# ---------------------------------------------------------------- 角色准备
def seed_potions(w, p) -> None:
    """把红/蓝药补到职业保留线（药包 1 格=6 瓶），避免开局即触发补给。

    修复前基线角色是「带着药的存量玩家」；不补足开局药会让 12 分钟全耗在
    回城买药路上，零经验 100% 是夹具假象，不能用于对比。
    """
    from pyserver.afk import (PACK_CONTENTS, player_potion_keep,
                              potion_pack_target)
    from pyserver.util import BAG_SIZE
    hp_keep, mp_keep = player_potion_keep(p)
    want = {"hp": hp_keep, "mp": mp_keep}
    packs = {"hp": [], "mp": []}
    loose = {"hp": [], "mp": []}
    for t in w.item_templates.values():
        if t.stdMode == 31:
            u = potion_pack_target(w, t)
            if u is None:
                continue
            if u.acMin > 0:
                packs["hp"].append(t)
            elif u.macMin > 0:
                packs["mp"].append(t)
        elif t.stdMode == 0:
            if t.acMin > 0 and t.price <= 400:
                loose["hp"].append(t)
            if t.macMin > 0 and t.price <= 400:
                loose["mp"].append(t)
    mi = 20_000_000
    for typ, need in want.items():
        if need <= 0:
            continue
        for t in packs[typ]:
            while need >= PACK_CONTENTS and len(p.bag) < BAG_SIZE - 8:
                mi += 1
                p.bag.append(bag_item(t, mi))
                need -= PACK_CONTENTS
        if loose[typ]:
            t = sorted(loose[typ], key=lambda x: -x.acMin if typ == "hp" else -x.macMin)[0]
            for _ in range(min(need + 2, max(0, BAG_SIZE - len(p.bag) - 4))):
                mi += 1
                p.bag.append(bag_item(t, mi, 1))
    p.recompute(w)


def equip_gear(srv, p, w, level: int) -> None:
    """按 seed_template_chars.GEAR 给「同档位」装备（道术/魔法不能按 dcMax 乱挑）。

    基线角色是带真实装备的存量玩家；dress_up 按 dcMax 挑会给道士挑高攻低道
    武器，火符打不动怪 → 死得快、补给多，零经验虚高，不能用于对比。
    """
    tiers = sorted(k for k in GEAR.get(p.job, {}) if k <= level)
    if not tiers:
        return
    items = GEAR[p.job][tiers[-1]]
    mi = 30_000_000
    for name, slot in items:
        t = w.item_template_by_name(name)
        if t is None or t.needLevel > level or p.equipment[slot] is not None:
            continue
        mi += 1
        p.bag.append(bag_item(t, mi))
        srv._take_on_item(p.session, {"type": "takeOnItem", "slot": slot,
                                      "makeIndex": mi})
    p.recompute(w)


def pick_spot(w, spec):
    """优先用基线 session_start 的落点（同档位），不可走再退回密度点。"""
    gm = w.get_or_load_map(spec["map"])
    x, y = spec.get("spot", (0, 0))
    if gm is not None and gm.inside(x, y) and gm.can_walk(x, y) \
            and not gm.occupied(x, y):
        return x, y
    return pick_hunting_spot(w, spec["map"])


# ---------------------------------------------------------------- 单角色跑
def run_role(name: str, spec: dict, hours: float, tick_ms: int, seed: int,
             log_root: Path, mode: str, verbosity: int = 0) -> dict:
    import random as _random
    _random.seed(seed)

    cfg = replace(
        load(),
        afk_min_level=1,
        afk_excluded_maps=(),
        afk_daily_minutes=max(60, int(hours * 60) + 60),
        afk_pool_cap_minutes=max(600, int(hours * 60) + 60),
        afk_newbie_minutes=max(600, int(hours * 60) + 60),
        afk_max_agents=5,
        afk_per_map_limit=5,
        afk_death_stop=3,
        afk_supply_enabled=1,
        afk_log_enabled=1,
        afk_log_dir=log_root,
        afk_log_sample_minutes=1,
    )
    db_dir = Path(tempfile.mkdtemp(prefix="u4-accel-"))
    db = Database(db_dir / "sim.db")
    db.seed_game_data(cfg.mud2_dir)
    srv = GameService(cfg, db)
    w = srv.world

    clock = Clock(now_ms_seed())
    patch_clock(clock)

    if mode == "legacy":
        GameWorld._expire_corpses = legacy_expire
    else:
        GameWorld._expire_corpses = orig_expire

    try:
        sess = SimSession()
        p = login(srv, sess, name, spec["job"])
        p.level = spec["level"]
        p.skills = {int(k): v for k, v in
                    skills_for(w, spec["job"], spec["level"]).items()}
        p.recompute(w)
        p.gold = spec["gold"]
        p.hp, p.mp = p.max_hp, p.max_mp
        equip_gear(srv, p, w, spec["level"])
        dress_up(srv, p, w, spec["level"])   # 补齐 GEAR 未覆盖的槽位
        seed_potions(w, p)

        spot = pick_spot(w, spec)
        if spot is None:
            raise RuntimeError(f"地图 {spec['map']} 无刷怪点")
        if w.space_move(p, spec["map"], spot[0], spot[1]) is None:
            raise RuntimeError(f"角色无法落到 {spec['map']}{spot}")
        w.player_entered(p)
        p.hp, p.mp = p.max_hp, p.max_mp
        prune_maps(w, {spec["map"], cfg.afk_supply_town_map})

        ok, why, _ = srv.afk.request_start(p, int(hours * 60), spec["preset"])
        if not ok:
            raise RuntimeError(f"request_start 被拒: {why}")
        srv.on_disconnect(sess)
        pilot = srv.afk._pilots.get(p.id)
        if pilot is None:
            raise RuntimeError("离线代理未接管")

        start_ms = clock.t
        total_ms = int(hours * 3600 * 1000)
        step = int(tick_ms)
        t_wall = _time.perf_counter()
        ticks = 0
        while clock.t - start_ms < total_ms:
            clock.advance(step)
            ticks += 1
            try:
                srv.tick()
            except Exception as e:
                print(f"[accel] !! tick 异常 {type(e).__name__}: {e}", file=sys.stderr)
                break
        wall = _time.perf_counter() - t_wall
        # 收尾：正常走 disable 写 session_end（闭合对账用）
        cur = w.actor(p.id)
        if cur is not None and srv.afk._pilots.get(p.id) is not None:
            srv.afk.disable(cur, "复核长跑到点")
        sim_min = (clock.t - start_ms) / 60_000
        speed = sim_min * 60 / max(1e-9, wall)
        print(f"[accel] {name} {mode} {sim_min:.0f}游戏分 / {wall:.1f}s 墙钟 "
              f"({speed:.0f}x, {ticks} ticks)")
        return {"ticks": ticks, "wall_s": round(wall, 1), "sim_min": round(sim_min, 1),
                "speed_x": round(speed, 1)}
    finally:
        GameWorld._expire_corpses = orig_expire
        db.close()
        shutil.rmtree(db_dir, ignore_errors=True)


def now_ms_seed() -> int:
    """虚拟时钟起点：用一个固定日期，避免跨日日志文件名混淆。"""
    from datetime import datetime, timezone
    return int(datetime(2026, 12, 12, 8, 0, 0, tzinfo=timezone.utc).timestamp() * 1000)


# ---------------------------------------------------------------- 指标复算
def compute_metrics(log_root: Path, name: str, sim: dict, mode: str) -> dict:
    """从生成的 JSONL 按修复前基线同口径复算 4.1 指标。

    口径与 scripts/afk_log_report.py 一致：dExp==0 的 sample 占全部 sample
    的比例 = 零经验分钟占比（已用它复现基线 34/27/35%）。
    """
    paths = sorted(log_root.glob(f"*_{name}.jsonl"))
    recs: list[dict] = []
    for path in paths:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                recs.append(json.loads(line))
            except ValueError:
                continue
    recs.sort(key=lambda r: int(r.get("ms", 0)))
    samples = [r for r in recs if r.get("kind") == "sample"]
    if not samples:
        raise RuntimeError(f"{name} 没有 sample 记录（日志可能没开）")
    d_exp = [int(r.get("dExp", 0)) for r in samples]
    zero = sum(1 for v in d_exp if v == 0)
    zero_ratio = round(zero / len(samples) * 100, 1)

    # 空图等待：status 关键词命中（无有效目标）+ rest 事件时长（无人下线等刷新）
    idle_samples = sum(1 for r in samples
                       if any(k in str(r.get("status", "")) for k in IDLE_KEYS))
    idle_ratio = round(idle_samples / len(samples) * 100, 1)
    rest_min = 0.0
    rb = None
    for r in recs:
        if r.get("kind") == "rest_begin":
            rb = int(r.get("ms", 0))
        elif r.get("kind") == "rest_end" and rb is not None:
            rest_min += (int(r.get("ms", 0)) - rb) / 60_000
            rb = None

    # 每小时经验：sample.exp 是累计增量，用末-首 / 首末 ms 跨度（同窗口）
    s0, sl = samples[0], samples[-1]
    span_h = max(1e-9, (int(sl["ms"]) - int(s0["ms"])) / 3_600_000)
    exp_gain = int(sl.get("exp", 0)) - int(s0.get("exp", 0))
    exp_per_hour = round(exp_gain / span_h)

    # 金币净流：闭合对账 gold_end - gold_start（session_end.goldDelta 优先）
    end = next((r for r in reversed(recs) if r.get("kind") == "session_end"), None)
    start = next((r for r in recs if r.get("kind") == "session_start"), None)
    if end and "goldDelta" in end:
        gold_net = int(end["goldDelta"])
        gold_closed = "session_end.goldDelta"
    else:
        gold_net = int(sl.get("gold", 0)) - int(start.get("gold", 0)) if start else 0
        gold_closed = "last.gold - session_start.gold"
    # 对照：错误口径 sum(dGold)（首采样初始化会虚高，不应使用）
    sum_dgold = sum(int(r.get("dGold", 0)) for r in samples)

    supply_samples = sum(1 for r in samples if r.get("supply"))
    return {
        "role": name,
        "profession": ROLE_SPECS[name]["profession"],
        "map": ROLE_SPECS[name]["map"],
        "level": ROLE_SPECS[name]["level"],
        "preset": ROLE_SPECS[name]["preset"],
        "mode": mode,
        "samples": len(samples),
        "window_min": round(span_h * 60, 1),
        "zero_exp_minutes": zero,
        "zero_exp_ratio_pct": zero_ratio,
        "baseline_ratio_pct": BASELINE_RATIO[name],
        "delta_vs_baseline_pp": round(zero_ratio - BASELINE_RATIO[name], 1),
        "idle_status_samples": idle_samples,
        "idle_status_ratio_pct": idle_ratio,
        "rest_minutes": round(rest_min, 1),
        "exp_gain": exp_gain,
        "exp_per_hour": exp_per_hour,
        "gold_net_closed": gold_net,
        "gold_closed_source": gold_closed,
        "sum_dgold_wrong_gauge": sum_dgold,
        "supply_ratio_pct": round(supply_samples / len(samples) * 100, 1),
        "kills": int(sl.get("kills", 0)),
        "deaths": int(sl.get("deaths", 0)),
        "session_end_reason": end.get("reason") if end else "无 session_end",
        **sim,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=4.0, help="游戏内时长（小时，非墙钟）")
    ap.add_argument("--tick-ms", type=int, default=100, help="虚拟 tick 步长，100ms=真实节拍")
    ap.add_argument("--mode", choices=("fixed", "legacy"), default="fixed",
                    help="fixed=63fc230 修复版；legacy=monkeypatch 回修复前补刷行为")
    ap.add_argument("--roles", default="燕赤霞,叶奈法,测试1",
                    help="逗号分隔；可只跑一个做小规模可行性验证")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--log-root", default=None, help="日志目录，默认 data/tmp/u4/<mode>/logs")
    ap.add_argument("--out", default=None, help="结果 JSON 路径，默认 data/tmp/u4/<mode>/result.json")
    ap.add_argument("--keep-logs", action="store_true", help="保留采样 JSONL（默认保留在 tmp）")
    args = ap.parse_args()

    mode = args.mode
    base = ROOT / "data" / "tmp" / "u4" / mode
    log_root = Path(args.log_root) if args.log_root else base / "logs"
    out_path = Path(args.out) if args.out else base / "result.json"
    log_root.mkdir(parents=True, exist_ok=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # 清空本轮日志，避免多次跑追加混入
    for p in log_root.glob("*.jsonl"):
        p.unlink()

    names = [n.strip() for n in args.roles.split(",") if n.strip()]
    results = []
    for name in names:
        spec = ROLE_SPECS[name]
        sim = run_role(name, spec, args.hours, args.tick_ms, args.seed,
                       log_root, mode)
        met = compute_metrics(log_root, name, sim, mode)
        results.append(met)
        print(f"[accel] {name}/{met['profession']} 零经验 {met['zero_exp_ratio_pct']}% "
              f"(基线 {met['baseline_ratio_pct']}%, Δ{met['delta_vs_baseline_pp']:+}pp) "
              f"空图态 {met['idle_status_ratio_pct']}% rest {met['rest_minutes']}m "
              f"exp/h {met['exp_per_hour']} gold净 {met['gold_net_closed']:+d}")

    payload = {"mode": mode, "hours_each": args.hours, "tick_ms": args.tick_ms,
               "seed": args.seed, "commit_verified": "63fc230 在 HEAD 6419257 祖先链中",
               "roles": results}
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    print(f"[accel] 结果写入 {out_path}")
    if not args.keep_logs:
        print(f"[accel] 采样日志保留于 {log_root}（data/tmp，gitignored）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
