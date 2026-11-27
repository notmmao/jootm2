#!/usr/bin/env python3
"""预置各等级模板测试角色（Python 3.10，幂等可重复执行）。

往默认库 data/jootm2.db 建 9 个专用账号（每个恰好 2 个角色——服务端
MAX_CHARS_PER_ACCOUNT=2，一个账号塞多角色会撑爆选角界面），覆盖
1/7/17/25/35/40 级 × 三职业共 18 个模板角色，登录即可体验各阶段属性/装备/技能。

用法:
    D:/Python310/python.exe scripts/seed_template_chars.py            # 写入默认库
    D:/Python310/python.exe scripts/seed_template_chars.py --check   # 只检查不写
    D:/Python310/python.exe scripts/seed_template_chars.py --rebuild  # 删旧重建
    D:/Python310/python.exe scripts/seed_template_chars.py --db PATH # 指定库

配装/技能依据（2026-11-27 重建；用户指出旧版四问题：法/道穿战士衣、
技能错发职业、手镯项链戒指不对、武器不对）：
  - 装备按 1.76 攻略「新手装→沃玛→祖玛→赤月散件」四档，逐项与本项目
    StdItems.csv 核对存在性与 needLevel，穿不上/没数据的不配。衣服按职业
    外观分线：法=长袍系（魔法长袍/恶魔长袍），战=盔甲系（轻/中/重/战神），
    道=本数据集无道袍（灵魂战衣/幽灵战衣/天尊道袍均缺），取通用盔甲/
    中型盔甲过渡。
  - 技能 = Magic.csv 里本职业 needL1 <= 角色等级的全量技能（本表 needL1
    与 1.76 官方学习等级一致），等级 (lv-needL1)//8 封顶 2，演示"会用"。
  - 幂等：已存在同名角色默认跳过；--rebuild 删模板角色重建。
  - HP/MP 按 BASE+成长估算；实际属性进入游戏时由 Player.recompute 按装备重算。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver.config import load as load_config  # noqa: E402
from pyserver.db import Database, new_salt, hash_password  # noqa: E402
from pyserver.templates import dumps  # noqa: E402
from pyserver.util import (U_DRESS, U_WEAPON, U_HELMET, U_NECKLACE,  # noqa: E402
                           U_ARMRINGL, U_RINGL)
from pyserver.world import level_max_hp, level_max_mp, GameWorld  # noqa: E402

# 注意：登录窗密码框 maxLength=10（对齐原版 IntroScn.pas:270 EdPasswd
# MaxLength=10），密码必须 ≤10 字符，否则浏览器里输不全永远登不上
# （旧值 template123 长 11，已因此被用户报障）。
PASSWORD = "tpl12345"
LEVELS = (1, 7, 17, 25, 35, 40)
JOBS = (("战士", 0), ("法师", 1), ("道士", 2))
MAX_CHARS = 2   # 与 service.MAX_CHARS_PER_ACCOUNT 对齐：一个账号最多 2 角色


def account_of(index: int) -> str:
    """18 个角色按展平顺序每 2 个归一个账号：tpl1 … tpl9。"""
    return f"tpl{index // MAX_CHARS + 1}"


# ---------------------------------------------------------------- 配装表
# 每项 (物品名, 部位)。名字查不到或 needLevel>角色等级会自动跳过。
GEAR: dict[int, dict[int, list[tuple[str, int]]]] = {
    # ---- 战士：木剑→铁剑→凝霜→裁决→井中月；布衣→轻盔→重盔；沃玛/祖玛首饰 ----
    0: {
        1:  [("木剑", U_WEAPON), ("布衣(男)", U_DRESS)],
        7:  [("木剑", U_WEAPON), ("布衣(男)", U_DRESS),
             ("金项链", U_NECKLACE), ("铁手镯", U_ARMRINGL), ("古铜戒指", U_RINGL)],
        17: [("铁剑", U_WEAPON), ("轻型盔甲(男)", U_DRESS),
             ("青铜头盔", U_HELMET), ("金项链", U_NECKLACE),
             ("银手镯", U_ARMRINGL), ("牛角戒指", U_RINGL)],
        25: [("凝霜", U_WEAPON), ("重盔甲(男)", U_DRESS),
             ("魔法头盔", U_HELMET), ("幽灵项链", U_NECKLACE),
             ("死神手套", U_ARMRINGL), ("蓝色水晶戒指", U_RINGL)],
        35: [("裁决之杖", U_WEAPON), ("重盔甲(男)", U_DRESS),
             ("魔法头盔", U_HELMET), ("幽灵项链", U_NECKLACE),
             ("幽灵手套", U_ARMRINGL), ("蓝色水晶戒指", U_RINGL)],
        40: [("井中月", U_WEAPON), ("重盔甲(男)", U_DRESS),
             ("圣战头盔", U_HELMET), ("绿色项链", U_NECKLACE),
             ("骑士手镯", U_ARMRINGL), ("龙之戒指", U_RINGL)],
    },
    # ---- 法师：乌木剑→海魂→偃月→骨玉→血饮；长袍系衣服；沃玛/恶魔首饰 ----
    1: {
        1:  [("乌木剑", U_WEAPON), ("布衣(男)", U_DRESS)],
        7:  [("乌木剑", U_WEAPON), ("布衣(男)", U_DRESS),
             ("金项链", U_NECKLACE), ("铁手镯", U_ARMRINGL), ("古铜戒指", U_RINGL)],
        17: [("海魂", U_WEAPON), ("轻型盔甲(男)", U_DRESS),
             ("青铜头盔", U_HELMET), ("金项链", U_NECKLACE),
             ("银手镯", U_ARMRINGL), ("玻璃戒指", U_RINGL)],
        25: [("偃月", U_WEAPON), ("魔法长袍(男)", U_DRESS),
             ("魔法头盔", U_HELMET), ("生命项链", U_NECKLACE),
             ("黑檀手镯", U_ARMRINGL), ("红宝石戒指", U_RINGL)],
        35: [("骨玉权杖", U_WEAPON), ("恶魔长袍(男)", U_DRESS),
             ("法神头盔", U_HELMET), ("恶魔铃铛", U_NECKLACE),
             ("思贝儿手镯", U_ARMRINGL), ("紫碧螺", U_RINGL)],
        40: [("血饮", U_WEAPON), ("恶魔长袍(男)", U_DRESS),
             ("法神头盔", U_HELMET), ("恶魔铃铛", U_NECKLACE),
             ("龙之手镯", U_ARMRINGL), ("红宝石戒指", U_RINGL)],
    },
    # ---- 道士：降魔→银蛇→无极棍→龙纹剑；本库无道袍数据，衣服走通用盔甲线
    #      （不发给法师长袍/也不强穿 need46 战神）；道术首饰按灵魂套方向 ----
    2: {
        1:  [("木剑", U_WEAPON), ("布衣(男)", U_DRESS)],
        7:  [("木剑", U_WEAPON), ("布衣(男)", U_DRESS),
             ("金项链", U_NECKLACE), ("铁手镯", U_ARMRINGL), ("古铜戒指", U_RINGL)],
        17: [("铁剑", U_WEAPON), ("轻型盔甲(男)", U_DRESS),
             ("青铜头盔", U_HELMET), ("金项链", U_NECKLACE),
             ("银手镯", U_ARMRINGL), ("玻璃戒指", U_RINGL)],
        25: [("降魔", U_WEAPON), ("中型盔甲(男)", U_DRESS),
             ("天尊头盔", U_HELMET), ("灵魂项链", U_NECKLACE),
             ("心灵手镯", U_ARMRINGL), ("泰坦戒指", U_RINGL)],
        35: [("无极棍", U_WEAPON), ("重盔甲(男)", U_DRESS),
             ("天尊头盔", U_HELMET), ("灵魂项链", U_NECKLACE),
             ("三眼手镯", U_ARMRINGL), ("泰坦戒指", U_RINGL)],
        40: [("龙纹剑", U_WEAPON), ("重盔甲(男)", U_DRESS),
             ("天尊头盔", U_HELMET), ("天珠项链", U_NECKLACE),
             ("心灵手镯", U_ARMRINGL), ("珍珠戒指", U_RINGL)],
    },
}

# 背包药水按职业习惯：战只带红；法蓝耗大带足蓝；道红蓝各半
DRUGS: dict[int, list[str]] = {
    0: ["金创药(小量)"] * 4 + ["金创药(中量)"] * 4,
    1: ["魔法药(小量)"] * 4 + ["魔法药(中量)"] * 4 + ["金创药(小量)"] * 2,
    2: ["金创药(小量)"] * 4 + ["魔法药(小量)"] * 4,
}
DRUGS_HIGH = ["太阳水"] * 2   # 35 级起常备应急双回


def skills_for(world: GameWorld, job: int, level: int) -> dict:
    """本职业 needL1 <= level 的全部技能；等级按超出年资给 0~2 封顶。"""
    out: dict[str, dict] = {}
    for mid, mt in world.magic_templates.items():
        if mt.job != job:
            continue
        need = mt.needLevel[0] if mt.needLevel else 0
        if need <= 0 or level < need:
            continue
        out[str(mid)] = {"level": min(2, (level - need) // 8), "train": 0, "key": 0}
    return out


def make_rec(world: GameWorld, account_id: int, name: str, sex: int,
             job: int, level: int) -> dict:
    # 原版 RecalcLevelAbilitys 三职业曲线（world.level_max_hp/mp 直译 ObjBase.pas:140711）
    hp = min(65535, level_max_hp(job, level))
    mp = min(65535, level_max_mp(job, level))
    items = []

    def add(item_name: str, slot: int) -> bool:
        t = world.item_template_by_name(item_name)
        if t is None or t.needLevel > level:
            return False
        items.append({
            "makeIndex": world.next_item_make_index(), "index": t.index,
            "durability": t.duraMax, "durabilityMax": t.duraMax,
            "lucky": 0, "slot": slot,
        })
        return True

    missing = []
    for item_name, slot in GEAR[job][level]:
        if not add(item_name, slot):
            missing.append(item_name)

    for dn in list(DRUGS[job]) + (DRUGS_HIGH if level >= 35 else []):
        t = world.item_template_by_name(dn)
        if t is None:
            continue
        items.append({"makeIndex": world.next_item_make_index(), "index": t.index,
                      "durability": t.duraMax, "durabilityMax": t.duraMax,
                      "lucky": 0, "slot": -1})

    rec = {
        "account_id": account_id, "name": name, "sex": sex, "hair": 1,
        "job": job, "level": level, "exp": 0,
        "map_name": world.default_map.name, "x": world.start_x, "y": world.start_y,
        "dir": 4, "hp": hp, "mp": mp, "gold": 5000 + level * 1000,
        "home_map": world.default_map.name, "home_x": world.start_x, "home_y": world.start_y,
        "items": items, "storage": [], "quick_slots": [0] * 6,
        "skills": dumps(skills_for(world, job, level)),
        "created_at": int(time.time() * 1000),
    }
    return rec, missing


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只检查，不写入")
    ap.add_argument("--rebuild", action="store_true",
                    help="删除已存在的模板角色后按新配装/技能重建")
    ap.add_argument("--db", default="", help="指定 db 路径（默认 config 的 db）")
    args = ap.parse_args()

    cfg = load_config()
    db_path = Path(args.db) if args.db else cfg.db_file
    db = Database(db_path)
    db.seed_game_data(cfg.mud2_dir)
    world = GameWorld(cfg, db)

    print(f"库: {db_path}")
    print(f"账号: tpl1..tpl9 / {PASSWORD}（每账号 {MAX_CHARS} 角色，共 "
          f"{len(LEVELS) * len(JOBS)} 个模板角色）")

    # 旧方案（单账号 template 塞 18 角色）残留提示
    legacy = db.find_account("template")
    if legacy is not None:
        lc = db.list_characters(legacy.id)
        if lc:
            print(f"注意：旧账号 template 下还有 {len(lc)} 个角色（超过 "
                  f"{MAX_CHARS} 个上限的旧方案残留），建议手工清理。")

    # 重建模式：先删掉 18 个模板角色名（无论哪个账号下）
    if args.rebuild and not args.check:
        for level in LEVELS:
            for job_name, _ in JOBS:
                nm = f"模板{job_name}{level}"
                c = db.find_character(nm)
                if c is not None:
                    db.conn.execute("DELETE FROM characters WHERE id = ?", (c["id"],))

    combos = [(level, job_name, job) for level in LEVELS for job_name, job in JOBS]
    acc_cache: dict[str, int] = {}
    existing_names: set[str] = set()
    made = skipped = 0
    for i, (level, job_name, job) in enumerate(combos):
        acc_name = account_of(i)
        name = f"模板{job_name}{level}"
        if acc_name not in acc_cache:
            acc = db.find_account(acc_name)
            if acc is None and not args.check:
                acc = db.register(acc_name, PASSWORD)
            if acc is not None and not args.check:
                # 幂等重置密码（公用测试号；覆盖旧密码超输入框上限的历史遗留）
                salt, now = new_salt(), int(time.time() * 1000)
                with db.conn:
                    db.conn.execute(
                        "UPDATE accounts SET password_hash = ?, salt = ?, last_login = ?"
                        " WHERE id = ?",
                        (hash_password(salt, PASSWORD), salt, now, acc.id))
            acc_cache[acc_name] = acc.id if acc else 0
            existing_names = ({c["name"] for c in db.list_characters(acc.id)}
                              if acc else set())
        if name in existing_names and not args.rebuild:
            print(f"  跳过（已存在）: {acc_name}/{name}")
            skipped += 1
            continue
        rec, missing = make_rec(world, acc_cache[acc_name], name, 0, job, level)
        if not args.check:
            db.insert_character(rec)
            # 赠送离线修炼时长，方便直接试离线挂机
            db.ensure_afk_row(db.find_character(name)["id"], gift_minutes=240)
            existing_names.add(name)
        nskill = len(json.loads(rec["skills"]))
        worn = sum(1 for it in rec["items"] if it["slot"] >= 0)
        tail = f"  缺:{','.join(missing)}" if missing else ""
        print(f"  {'[check] ' if args.check else '✓ '}{acc_name}/{name}  "
              f"Lv{level} {job_name}  HP{rec['hp']} MP{rec['mp']}  "
              f"穿戴{worn}件  技能{nskill}门{tail}")
        made += 1

    db.conn.close()
    print(f"\n完成: 处理 {made}，跳过 {skipped}"
          + ("（--check 未写入）" if args.check else ""))
    if not args.check:
        print("生效：角色不在线时下次登录即生效；已在线的需重新登录。"
              "登录 tpl1..tpl9 / tpl12345 即可看到对应角色。")


if __name__ == "__main__":
    main()
