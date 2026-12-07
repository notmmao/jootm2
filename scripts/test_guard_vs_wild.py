#!/usr/bin/env python3
"""弓箭守卫 vs **野怪**（怪物攻城 mod 回归，2026-12-07）。

原版依据（火炬源码+配套服务端/Source/M2Server/ObjMon2.pas，GB18030）：
- ``TArcherGuard.Run`` :852-885 —— 每拍扫 VisibleActors（视野 12），
  对 ``IsProperTarget(cret)`` 取最近者 SelectTarget，冷却到就 ShotArrow；
- ``TGuardUnit.IsProperTarget`` 非城堡分支 :795-803 —— ①LastHiter=对象
  ②对象 TargetCret.RaceServer=RC_ARCHERGUARD(112) ③PKLevel>=2 → TRUE，
  sysop/stone/self → FALSE。**没有 m_Master 排除项**，所以攻城野怪也适用；
- ``TAnimalObject.Struck(hiter)`` → SetTargetCreat(hiter) 见 docs/handoff/
  archive-2026-11-b.md:250 —— 挨打记仇才能触发上面第①条。

本服缺口：``_resolve_target`` 候选只有玩家 + 有主召唤物（野怪 master_id<0
被整体排除）；怪打怪命中不写 ``last_hiter_id``/``target_id``。结果攻城怪
能打掉守卫血、守卫却永远不还手。本脚本用离线 World.tick 链路钉死这四条：
锁定/打过/静止野怪的选敌判定 + 真实飞矢与扣血。

用法：
    D:/Python310/python.exe scripts/test_guard_vs_wild.py
"""
from __future__ import annotations

import csv
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from test_all_messages import build_world, prepare  # noqa: E402
from pyserver.util import GUARD_RACES, SUPER_GUARD_RACES  # noqa: E402


def main() -> int:
    cfg, db, db_path, service = build_world()
    results: list[tuple[str, bool, str]] = []

    def ck(name: str, cond, detail: str = "") -> None:
        results.append((name, bool(cond), detail))

    try:
        s1, s2, p, mate, monster, npc, _, _ = prepare(service)
        w = service.world
        gm = p.map
        t_guard = w.monster_templates.get("弓箭手")
        t_wild = w.monster_templates.get("沃玛战士")  # 攻城批次实际用的怪
        ck("模板存在：弓箭手 race112 / 沃玛战士（攻城怪）",
           t_guard is not None and t_guard.race == 112 and t_guard.race in GUARD_RACES
           and t_guard.race not in SUPER_GUARD_RACES and t_wild is not None,
           f"guard_race={getattr(t_guard, 'race', None)}")
        # ---- 2026-12-08 用户拍板：守卫 AC/MAC 全归零（与原版不一致）----
        # 恶魔弓箭手可能被 content_policy 过滤掉、不进模板表，直接从 CSV
        # 原始行校验（字段顺序：Name,Race,...,MP,AC,MAC,DC,...）。
        csv_rows = {}
        with (ROOT / "gamedata/mud2/DB/Monster.csv").open(encoding="utf-8-sig") as fh:
            for row in csv.reader(fh):
                if row and row[0] in ("弓箭手", "弓箭护卫", "恶魔弓箭手"):
                    csv_rows[row[0]] = row
        for gname in ("弓箭手", "弓箭护卫", "恶魔弓箭手"):
            gt = w.monster_templates.get(gname)
            row = csv_rows.get(gname)
            csv_ok = (row is not None and len(row) >= 12
                      and row[10] == "0" and row[11] == "0")
            tmpl_ok = (gt is None or (getattr(gt, "ac", None) == 0
                                      and getattr(gt, "mac", None) == 0))
            ck(f"守卫 {gname} AC=0 且 MAC=0（去掉原版 30AC/MAC）",
               csv_ok and tmpl_ok,
               f"csv_ac={row[10] if row else '-'} csv_mac={row[11] if row else '-'} "
               f"tmpl_ac={getattr(gt, 'ac', '未加载')}")

        guard_spot = w._free_near(gm, p.x + 2, p.y, 3)
        guard = w._spawn_monster(gm, t_guard, guard_spot[0], guard_spot[1],
                                 allow_elite=False)
        guard.hp = guard.max_hp = 100000
        wild_spot = w._free_near(gm, guard.x + 2, guard.y, 2)
        wild = w._spawn_monster(gm, t_wild, wild_spot[0], wild_spot[1],
                                allow_elite=False)
        wild.hp = wild.max_hp = 100000
        guard.last_hiter_id = -1
        guard.target_id = -1
        wild.target_id = -1
        ck("攻城野怪 master_id<0（非召唤物）", wild.master_id < 0,
           f"master_id={wild.master_id}")
        now = int(time.time() * 1000)

        def scan() -> object:
            guard.next_scan_at = 0
            guard.target_id = -1
            return w._resolve_target(guard, now)

        # ---- 2026-12-08 用户拍板（与原版不一致）：守卫主动攻击有威胁的野怪 ----
        # 原版三条件都不满足的静止野怪仍会被主动锁定；排除项（玩家召唤物、
        # 守卫同类/栗子树、练功师/城门摆设）另行验证。
        wild.target_id = -1
        r_idle = scan()
        ck("静止攻击型野怪 → 守卫主动选为目标（2026-12-08 定制，非原版）",
           r_idle is wild, f"resolved={getattr(r_idle, 'id', None)}")

        # 主动攻击的排除项：摆设怪（栗子树 race112 / 练功师 exp<=1）不能被
        # 主动锁定，否则城里守卫会追着摆设打；有主召唤物走原版三条件。
        for decoy_name in ("栗子树", "练功师"):
            td = w.monster_templates.get(decoy_name)
            if td is None:
                continue
            ds = w._free_near(gm, guard.x + 1, guard.y, 2)
            decoy = w._spawn_monster(gm, td, ds[0], ds[1], allow_elite=False)
            decoy.hp = decoy.max_hp = 100000
            decoy.target_id = -1
            guard.last_hiter_id = -1
            r = scan()
            ck(f"摆设怪 {decoy_name} 不被守卫主动攻击",
               r is not decoy, f"resolved={getattr(r, 'id', None)}")
            gm.reposition(decoy, ds[0], ds[1])   # 留在场上给后续距离比较
        # 有主召唤物（骷髅）静止时不主动打（原版三条件保留，避免误伤宝宝）
        t_sk = w.monster_templates.get("骷髅") or w.monster_templates.get("变异骷髅")
        if t_sk is not None:
            sk = w.spawn_summon(p, t_sk.name)
            if sk is not None:
                ss = w._free_near(gm, guard.x + 1, guard.y, 2)
                gm.reposition(sk, ss[0], ss[1])
                sk.target_id = -1
                guard.last_hiter_id = -1
                r = scan()
                ck("静止有主召唤物不被守卫主动攻击（原版三条件保留）",
                   r is not sk, f"resolved={getattr(r, 'id', None)}")

        wild.target_id = guard.id
        r_lock = scan()
        ck("野怪锁定 112 守卫 → 守卫选它为目标（:798-800）",
           r_lock is wild, f"resolved={getattr(r_lock, 'id', None)}")

        wild.target_id = -1
        guard.last_hiter_id = wild.id
        r_hit = scan()
        ck("野怪打过守卫 → 守卫选它为目标（:795 LastHiter）",
           r_hit is wild, f"resolved={getattr(r_hit, 'id', None)}")

        # ---- 远程命中写仇恨（_tick_pending_ranged_hits）----
        guard.last_hiter_id = -1
        guard.target_id = -1
        wild.target_id = -1
        hp0 = guard.hp
        w.combat_state.setdefault("pending_ranged", []).append(
            {"at": now + 100, "monster": wild.id, "target": guard.id, "damage": 3})
        w._tick_pending_ranged_hits(now + 200)
        ck("野怪远程命中守卫 → 守卫掉血",
           guard.hp == hp0 - 3, f"hp {hp0}->{guard.hp}")
        ck("野怪远程命中守卫 → 写 last_hiter/target（Struck→SetTargetCreat）",
           guard.last_hiter_id == wild.id and guard.target_id == wild.id,
           f"last_hiter={guard.last_hiter_id} target={guard.target_id} wild={wild.id}")

        # ---- 真实 tick 链路：攻城怪贴脸打守卫，守卫射箭还击 ----
        guard.last_hiter_id = -1
        guard.target_id = -1
        guard.next_scan_at = 0
        wild.target_id = guard.id
        wild.siege_min_damage = 3          # mod 保底，非本次改动对象
        hp_wild0 = wild.hp
        hp_guard0 = guard.hp
        # 挪到相邻格让沃玛战士（近战）能打到守卫
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            nx, ny = guard.x + dx, guard.y + dy
            if gm.inside(nx, ny) and gm.can_walk(nx, ny):
                gm.reposition(wild, nx, ny)
                break
        ck("攻城怪与守卫相邻（贴脸条件成立）",
           max(abs(wild.x - guard.x), abs(wild.y - guard.y)) == 1,
           f"guard=({guard.x},{guard.y}) wild=({wild.x},{wild.y})")
        s1.messages.clear()
        s2.messages.clear()
        for _ in range(400):
            now += 100
            w.tick(now)
        fly = [m for m in s1.messages + s2.messages
               if m.get("type") == "flyAxe" and m.get("attackerId") == guard.id
               and m.get("targetId") == wild.id]
        ck("tick 链路：守卫被攻城怪打后射出 flyAxe 还击",
           len(fly) >= 1, f"flyAxe={len(fly)}")
        ck("tick 链路：守卫的箭打掉攻城怪的血",
           wild.hp < hp_wild0 or not wild.alive,
           f"hp {hp_wild0}->{wild.hp} alive={wild.alive}")
        ck("tick 链路：守卫被攻城怪打掉血（mod 保底仍生效）",
           guard.hp < hp_guard0, f"hp {hp_guard0}->{guard.hp}")

        # ---- 沃玛教主 HitHit2 两段各自减 AC/MAC → 原本绕过保底 ----
        # 原版 TCowKingMonster.Attack = HitHit2(target, pwr div 2, pwr div 2)
        # （ObjMon.pas:865）；_hit_hit2_splash 物理减 AC30、魔法减 MAC30，
        # 两段恒 0。修复后对 mod 攻城怪打守卫生效，野怪逐字节不变。
        t_boss = w.monster_templates.get("沃玛教主")
        ck("沃玛教主模板存在", t_boss is not None and t_boss.race == 92)
        if t_boss is not None:
            boss_spot = w._free_near(gm, guard.x + 1, guard.y, 3)
            boss = w._spawn_monster(gm, t_boss, boss_spot[0], boss_spot[1],
                                    allow_elite=False)
            boss.hp = boss.max_hp = 100000
            boss.siege_min_damage = 12
            hp_g2 = guard.hp
            w._hit_hit2_splash(boss, guard, 15, 15, now)
            ck("教主 HitHit2 保底 12 破守卫（原为 0）",
               guard.hp <= hp_g2 - 12, f"hp {hp_g2}->{guard.hp}")
            plain = w._spawn_monster(gm, t_wild, wild_spot[0], wild_spot[1],
                                     allow_elite=False)
            plain.hp = plain.max_hp = 100000
            hp_p0 = plain.hp
            w._hit_hit2_splash(boss, plain, 15, 15, now)
            ck("无 siege_min_damage 的怪打普通怪不受保底影响",
               plain.hp == hp_p0, f"hp {hp_p0}->{plain.hp}")
    except Exception as e:
        import traceback
        traceback.print_exc()
        ck(f"异常: {type(e).__name__}: {e}", False)
    finally:
        db.close()
        for suffix in ("", "-wal", "-shm"):
            q = Path(str(db_path) + suffix)
            if q.exists():
                q.unlink()

    print("\n=== 弓箭守卫 vs 攻城野怪 ===")
    for name, ok, detail in results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}"
              + (f"  [{detail}]" if detail else ""))
    failed = sum(1 for _, ok, _ in results if not ok)
    print(f"  守卫-野怪小计: {len(results) - failed} PASS / {failed} FAIL")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
