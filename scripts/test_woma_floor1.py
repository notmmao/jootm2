# -*- coding: utf-8 -*-
"""沃玛寺庙一层（D022）密度口径 + 0 版怪黄圈/10 倍爆率回归（Python 3.10）。

用户反馈（2026-11-29）：
1. 怪太少 → 先按 176 放大 10 倍，用户再质疑过密，要求上网找更接近原版的密度。
   查证结论：本服原始 D022 与 Verysource 流传的经典 MonGen.txt 逐行一致；
   21cq/176 资料站数值恰好大 10 倍且无引擎签名，玩家实测一层仅 25~30 只，
   故回调到经典配置（合计 58 只），不做数量级放大。
2. 0 版精英没踩黄圈：_is_rare_variant 用「X0 系」泛化规则排除绿圈，
   但 brief_json 只查硬编码 RARE_MOBS 名单 → 沃玛 0 版既不黄也不绿。
   修法：brief_json 改走 is_rare_mob_name（名单 + X0 系），并排除
   content_policy high_drop.reset（掉落已换回普通表，不能误亮黄圈）。
3. 0 版沃玛系「保持 10 倍普通爆率规则」：原自定义高爆表（装备 1/8、药水 1/2）
   远超 10 倍，已改为普通表 ×10 烘焙，黄圈资格与爆率口径终于一致。

运行: D:/Python310/python.exe scripts/test_woma_floor1.py
"""
import csv
import os
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

passed = failed = 0


def check(label, cond, detail=""):
    global passed, failed
    tag = "PASS" if cond else "FAIL"
    print(f"  {tag} {label}" + (f" ({detail})" if detail and not cond else ""))
    if cond:
        passed += 1
    else:
        failed += 1


# ---- 1) MonGen 数据：D022 保持经典配置，不做 10 倍放大 --------------------
from pyserver.gamedata import parse_mon_gen

cur = parse_mon_gen(ROOT / "gamedata/Mir200/Envir/MonGen.txt")
ref = parse_mon_gen(ROOT / "data/gamedata/176/Mir200/Envir/MonGen.txt")
woma = [e for e in cur if e.map_id == "D022"]
ref_woma = [e for e in ref if e.map_id == "D022"]
total = sum(e.count for e in woma)
ref_total = sum(e.count for e in ref_woma)
check("D022 总量=58（经典 MonGen 口径）", total == 58,
      f"本服 {total} / 176 {ref_total}")
check("176 口径确实大 10 倍（仅作对照，不照抄）", ref_total >= total * 8,
      f"{ref_total} vs {total}")

count = Counter()
for e in woma:
    count[e.monster_name] += e.count
for name, expect in (("粪虫", 12), ("沃玛战士", 14), ("沃玛勇士", 9),
                     ("沃玛战将", 9), ("火焰沃玛", 6), ("沃玛护卫", 2),
                     ("沃玛战士0", 1), ("沃玛勇士0", 1), ("沃玛战将0", 1),
                     ("火焰沃玛0", 1), ("山洞蝙蝠0", 2)):
    check(f"{name} 数量={expect}", count.get(name, 0) == expect,
          str(count.get(name, 0)))
check("不引入 176 的普通山洞蝙蝠", count.get("山洞蝙蝠", 0) == 0)
check("沃玛护卫保留本服口径（不引入无模板的沃玛卫士）",
      count.get("沃玛护卫", 0) == 2 and count.get("沃玛卫士", 0) == 0)

# 沃玛系列四图密度全检：D022/D023/D024 本服与 Verysource 经典 MonGen
# 逐项一致（58/193/162，D024 分布略异但总量同级）；D021 是入口图，只有
# 洞蛆 8 + 蝙蝠0 1，176 版给它塞了 120 只蝙蝠属于改版口径，不照抄。
for map_id, expect in (("D021", 9), ("D022", 58), ("D023", 193), ("D024", 162)):
    entries = [e for e in cur if e.map_id == map_id]
    got = sum(e.count for e in entries)
    check(f"{map_id} 总量={expect}（经典口径，未放大）", got == expect, str(got))

# 所有 D022 引用的怪名必须有模板，否则原版 RegenMonsterByName 静默失败。
names = set()
with (ROOT / "gamedata/mud2/DB/Monster.csv").open(encoding="utf-8-sig", newline="") as f:
    for row in csv.reader(f):
        if row:
            names.add(row[0])
missing = sorted({e.monster_name for e in woma} - names)
check("D022 引用的怪全有 Monster.csv 模板", not missing, str(missing))

# ---- 1b) 0 版沃玛系爆率：严格「普通表 ×10」--------------------------------
from pyserver.world_extra import load_drop_tables

tables = load_drop_tables(ROOT / "gamedata/Mir200/Envir")


def den_of(tbl):
    return [e.max_point / max(1, e.sel_point + 1) for e in tbl]


def key_of(tbl):
    return [(e.item_name, e.max_point, e.sel_point) for e in tbl]


for rare, base in (("沃玛战士0", "沃玛战士"), ("沃玛勇士0", "沃玛勇士"),
                   ("沃玛战将0", "沃玛战将"), ("火焰沃玛0", "火焰沃玛"),
                   ("山洞蝙蝠0", "山洞蝙蝠")):
    bd, rd = den_of(tables.get(base, [])), den_of(tables.get(rare, []))
    same_items = [e.item_name for e in tables.get(rare, [])] == \
                 [e.item_name for e in tables.get(base, [])]
    # 概率分母 ÷10、封顶 1/1；den 是期望步数，故 rare 应 ≈ max(base/10, 1)。
    ok = (same_items and len(rd) == len(bd) and len(rd) > 0
          and all(abs(r - max(b / 10, 1.0)) < 0.51 for r, b in zip(rd, bd)))
    check(f"{rare} 爆率=普通{base}×10", ok,
          f"n={len(rd)} vs {len(bd)}")
check("烘焙映射已同步到脚本", all(
    f'"{r}": "{b}"' in (ROOT / "scripts/bake_rare_mob_drops.py").read_text(encoding="utf-8")
    for r, b in (("沃玛战士0", "沃玛战士"), ("沃玛勇士0", "沃玛勇士"),
                 ("沃玛战将0", "沃玛战将"), ("火焰沃玛0", "火焰沃玛"),
                 ("山洞蝙蝠0", "山洞蝙蝠"))))

# ---- 2) 黄圈下发口径：名单 + X0 系，黑名单排除 -----------------------------
from pyserver.world import (GameWorld, Monster, RARE_MOB_EXCLUSIONS,
                            RARE_MOBS, is_rare_mob_name)


def mob(name):
    return Monster(id=1, name=name, x=0, y=0, dir=4, hp=10, max_hp=10,
                   mp=0, max_mp=0, level=1, race=1, race_img=1, appr=1,
                   template=None, spawn_x=0, spawn_y=0)


for name in ("沃玛战士0", "沃玛勇士0", "沃玛战将0", "火焰沃玛0", "山洞蝙蝠0"):
    check(f"{name} brief_json 下发 rare=True",
          mob(name).brief_json().get("rare") is True)
for name in ("沃玛战士", "沃玛勇士", "山洞蝙蝠", "粪虫"):
    check(f"{name} brief_json rare=False",
          mob(name).brief_json().get("rare") is False)
for name in ("骷髅战将0", "骷髅精灵", "僵尸10"):
    check(f"{name} 仍是黄圈", mob(name).brief_json().get("rare") is True)
check("旧名单保留", {"骷髅0", "骷髅战将0", "骷髅精灵"} <= set(RARE_MOBS))

excluded = sorted(RARE_MOB_EXCLUSIONS)
check("内容策略黑名单已载入（高爆表已重置）", len(excluded) >= 4, str(excluded))
for name in ("红野猪0", "黑野猪0", "黑锷蜘蛛0", "黑色恶蛆0"):
    check(f"{name} 不误亮黄圈", mob(name).brief_json().get("rare") is False)
check("非数字结尾不命中", not is_rare_mob_name("沃玛战士00x"))

# 绿圈互斥口径不变：X0 系仍排除 5% 精英掷骰，避免 10×5 叠乘。
gw = GameWorld.__new__(GameWorld)
gw.monster_templates = {n: object() for n in
                        ("沃玛战士", "沃玛勇士", "沃玛战将", "火焰沃玛", "山洞蝙蝠")}
for name in ("沃玛战士0", "沃玛勇士0", "沃玛战将0", "火焰沃玛0", "山洞蝙蝠0"):
    check(f"{name} 排除绿圈精英", gw._is_rare_variant(name))
check("普通怪不排除绿圈", not gw._is_rare_variant("沃玛战士"))

print(f"\n结果：{passed} PASS / {failed} FAIL")
sys.exit(0 if failed == 0 else 1)
