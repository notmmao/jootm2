# -*- coding: utf-8 -*-
"""0版精英怪（黄圈）数据层+标记回归（Python 3.10）。

设计原则（用户 2026-11-27 定、2026-11-29 补互斥）：
- ×10 爆率**只写在 MonItems txt 数据层**（概率分母÷10，封顶 1/1），
  程序不改任何掉落倍率——黄圈怪在掉落计算里与普通怪一样。
- 程序侧只做两件事：① brief_json 按 is_rare_mob_name（RARE_MOBS 名单 + X0 系，
  排除 content_policy high_drop.reset）下发 rare 标记，前端画脚下金色光环；
  ② _is_rare_variant 把黄圈怪排除出 5% 精英
  掷骰（防 elite.dropMult 叠乘 10×50=50 倍，即 item18 根因）。
- 绿圈 = 程序 5% 精英（test_elite_monster.py 覆盖），两圈互斥。

运行: D:/Python310/python.exe scripts/test_rare_mob.py
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "pyserver"))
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

# ---- 1) 掉落表数据层：8 只已烘焙（条目=基线、分母=基线÷10）；5 只未动 ----
from pyserver.world_extra import load_drop_tables
t = load_drop_tables(Path("gamedata/Mir200/Envir"))

def den_of(tbl):
    """每条目的有效分母（n/m 概率 → m/n 的期望步数，n>1 时按比例折算）。"""
    return [e.max_point / max(1, e.sel_point + 1) for e in tbl]

KEY = lambda tbl: [(e.item_name, e.max_point, e.sel_point) for e in tbl]

for r, b in (("骷髅0", "骷髅"), ("骷髅战士0", "骷髅战士"), ("掷斧骷髅0", "掷斧骷髅"),
             ("僵尸10", "僵尸1"), ("僵尸20", "僵尸2"), ("僵尸30", "僵尸3"),
             ("僵尸40", "僵尸4"), ("僵尸50", "僵尸5")):
    base_den, rare_den = den_of(t.get(b, [])), den_of(t.get(r, []))
    same_items = [e.item_name for e in t.get(r, [])] == [e.item_name for e in t.get(b, [])]
    # ×10 烘焙：den 期望 ÷10；原概率≥1/10 的条目封顶 1/1 必掉（如 1/3 金币）。
    # den 是期望步数（越小概率越高），封顶概率1 → den 下限 1 → max 而非 min。
    ratio10 = all(abs(rd - max(bd / 10, 1.0)) < 0.51
                  for rd, bd in zip(rare_den, base_den))
    check(f"txt {r} 条目={b} 且爆率×10", same_items and ratio10 and len(rare_den) > 0,
          f"n={len(rare_den)} vs {len(base_den)}")
for r, b in (("白野猪", "白野猪0"), ("红野猪0", "红野猪"), ("黑野猪0", "黑野猪"),
             ("黑锷蜘蛛0", "黑锷蜘蛛"), ("黑色恶蛆0", "黑色恶蛆")):
    check(f"txt {r} 保持原表(≠{b},待filter换表)", KEY(t.get(r, [])) != KEY(t.get(b, [])))

# ---- 2) 程序侧仅标记+互斥，不改掉落：无 rare_mob 模块、无 rareMob 配置、无 rare 属性字段 ----
import pyserver.config as cfg_mod
check("pyserver 无 rare_mob 模块", not (ROOT / "pyserver" / "rare_mob.py").exists())
check("config DEFAULTS 无 rareMob.*", not any(str(k).startswith("rareMob") for k in cfg_mod.DEFAULTS))

from pyserver.config import load
c2 = load()
check("config 实例无 rare_mob_drop_mult", not hasattr(c2, "rare_mob_drop_mult"))

from pyserver.world import Monster, RARE_MOBS, GameWorld
m = Monster(id=1, name="骷髅0", x=0, y=0, dir=4, hp=10, max_hp=10, mp=0, max_mp=0,
            level=1, race=1, race_img=1, appr=1, template=None, spawn_x=0, spawn_y=0)
check("Monster 无 rare 实例字段（出口按名单判定）", "rare" not in m.__dataclass_fields__)
b = m.brief_json()
check("brief_json 下发 rare=True 且保留 elite",
      b.get("rare") is True and "elite" in b)
m2 = Monster(id=2, name="稻草人", x=0, y=0, dir=4, hp=10, max_hp=10, mp=0, max_mp=0,
             level=1, race=1, race_img=1, appr=1, template=None, spawn_x=0, spawn_y=0)
check("普通怪 brief_json rare=False", m2.brief_json().get("rare") is False)

# 2026-11-29 新增名单成员（骷髅战将0 补录、骷髅精灵自定义高爆）
check("RARE_MOBS 含骷髅战将0/骷髅精灵",
      {"骷髅战将0", "骷髅精灵"} <= set(RARE_MOBS))

# _is_rare_variant：名单外但 X0 系且基名有模板 → 也判稀有（防精英叠乘）
_gw = GameWorld.__new__(GameWorld)
_gw.monster_templates = {"骷髅战将": object(), "僵尸1": object()}
check("_is_rare_variant 名单命中", _gw._is_rare_variant("骷髅精灵"))
check("_is_rare_variant X0 系（基名存在）", _gw._is_rare_variant("僵尸10"))
check("_is_rare_variant 尾0 基名不存在 → False",
      not _gw._is_rare_variant("稻草人0"))
check("_is_rare_variant 普通怪 → False", not _gw._is_rare_variant("稻草人"))

# 前端：rare 画黄圈、elite 画绿圈、精英名无前缀
amap = (ROOT / "frontend/map/MapActor.mjs").read_text(encoding="utf-8")
check("MapActor rare 黄圈/elite 绿圈",
      "e.rare" in amap and "e.elite" in amap and "#ffd24a" in amap and "#3ecf6a" in amap)
check("MapActor 精英名前无「精英·」拼接", "精英·${" not in amap)

# ---- 3) 高爆黑名单仍为 5 条（骷髅/僵尸系已移出）----
import json
policy = json.load(open(ROOT / "config" / "content_policy.json", encoding="utf-8"))
hl = policy.get("high_drop", {}).get("reset", {})
check("黑名单 5 条", set(hl) == {"白野猪", "红野猪0", "黑野猪0", "黑锷蜘蛛0", "黑色恶蛆0"},
      str(sorted(hl)))

print(f"\n结果：{passed} PASS / {failed} FAIL")
sys.exit(0 if failed == 0 else 1)
