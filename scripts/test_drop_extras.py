#!/usr/bin/env python3
"""掉落专项回归（Python 3.10，离线零第三方依赖）。

覆盖：
- GetRandomRange 二项分布语义（ItmUnit.pas:88-95）；
- 局部倍率 local 规则（game_rates.json）：rate=1 等价原表、局部生效、
  与周末 boost 相乘一次封顶、重叠/非法规则整份拒绝；
- 怪物掉落普通极品（UsrEngn.pas:1588 1/10 入口 + ItmUnit.pas:183-369
  属性表）：1/10 掷点、各 StdMode 属性映射到上限侧、耐久叠加与 65000 封顶、
  通用 new_item_instance 不产极品；
- drop_loot 与 roll_butch_loot 同规则接入（std_mode 传入 hit）；
- recompute / instance_json / 出售价三处一致；JSON 往返不丢字段。
    D:/Python310/python.exe scripts/test_drop_extras.py
"""
from __future__ import annotations

import io
import json
import random
import sys
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver import world as world_mod  # noqa: E402
from pyserver import world_extra  # noqa: E402
from pyserver.drop_rates import DropRates, LocalRule, load_drop_rates  # noqa: E402

P = F = 0


def check(name, cond, detail=""):
    global P, F
    ok = bool(cond)
    if ok:
        P += 1
    else:
        F += 1
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))


class FakeRandom:
    """替身 random：randrange 按队列出队，random() 固定值。队列空时用 fallback。"""

    def __init__(self, seq=(), fallback=0, random_value=0.0):
        self.seq = list(seq)
        self.fallback = fallback
        self.random_value = random_value

    def randrange(self, n):
        return self.seq.pop(0) if self.seq else self.fallback

    def random(self):
        return self.random_value


def make_template(index=1, name="测试武器", std_mode=5, dura_max=1000):
    return SimpleNamespace(index=index, name=name, stdMode=std_mode, duraMax=dura_max)


# ---------------------------------------------------------------- A. GetRandomRange

print("[A] GetRandomRange 语义（ItmUnit.pas:88-95）")
old_random = world_extra.random
try:
    world_extra.random = FakeRandom(seq=[0, 1, 0])
    check("3 次 Random(15) 命中 2 次", world_extra.get_random_range(3, 15) == 2)
    world_extra.random = FakeRandom(fallback=1)
    check("全不命中 = 0", world_extra.get_random_range(12, 15) == 0)
    world_extra.random = FakeRandom(fallback=0)
    check("全命中 = n", world_extra.get_random_range(12, 15) == 12)
finally:
    world_extra.random = old_random
random.seed(20261203)
trials = [world_extra.get_random_range(12, 15) for _ in range(20000)]
mean = sum(trials) / len(trials)
check("统计均值≈12/15", abs(mean - 12 / 15) < 0.05, f"mean={mean:.3f}")
check("取值范围 0..12", min(trials) >= 0 and max(trials) <= 12)

# ---------------------------------------------------------------- B. local 倍率

print("[B] local 局部倍率")
ZOMBIES = ["僵尸1", "僵尸10", "尸王"]
rule = LocalRule("僵尸技能书", tuple(ZOMBIES), (4, 41), 2.0)
base = DropRates()
with_local = DropRates(local=(rule,))
rule1 = LocalRule("僵尸技能书", tuple(ZOMBIES), (4, 41), 1.0)
with_one = DropRates(local=(rule1,))
check("rate=1 等价无规则",
      with_one.probability("僵尸1", "冰咆哮", std_mode=4)
      == base.probability("僵尸1", "冰咆哮", std_mode=4))
check("rate=2 目标怪+StdMode4 生效",
      with_local.probability("僵尸1", "冰咆哮", std_mode=4) == 2.0)
check("rate=2 目标怪+StdMode41 生效",
      with_local.probability("僵尸1", "疾光电影", std_mode=41) == 2.0)
check("非目标怪不生效",
      with_local.probability("鹿", "冰咆哮", std_mode=4) == 1.0)
check("非目标 StdMode 不生效",
      with_local.probability("僵尸1", "裁决之杖", std_mode=5) == 1.0)
check("金币条目（无 std_mode）不命中",
      with_local.probability("僵尸1", "金币") == 1.0)
check("local 与周末 boost 相乘一次",
      with_local.probability("僵尸1", "冰咆哮", boost=2.0, std_mode=4) == 4.0)
world_extra.random = FakeRandom(random_value=0.9)
check("boost×local 封顶 100%：p=2×2÷2=2≥1 恒命中",
      with_local.hit("僵尸1", "冰咆哮", 1, 2, boost=2.0, std_mode=4))
world_extra.random = old_random

# 非法配置整份拒绝（含全局倍率一并回退 1.0）
tmp_cfg = ROOT / "data" / "_tdrop_local_bad.json"
good_body = {
    "gold": 2.0, "item": 1.5,
    "local": [{"name": "r1", "monsters": ["僵尸1"], "stdModes": [4], "rate": 1.0}],
}
cases = {
    "重叠规则": {"local": [
        {"name": "a", "monsters": ["僵尸1"], "stdModes": [4, 41], "rate": 1.0},
        {"name": "b", "monsters": ["僵尸1"], "stdModes": [41], "rate": 2.0}]},
    "monsters 空列表": {"local": [{"name": "a", "monsters": [], "stdModes": [4]}]},
    "monsters 非列表": {"local": [{"name": "a", "monsters": "僵尸1", "stdModes": [4]}]},
    "rate 负数": {"local": [{"name": "a", "monsters": ["僵尸1"], "stdModes": [4], "rate": -1}]},
    "rate 非数字": {"local": [{"name": "a", "monsters": ["僵尸1"], "stdModes": [4], "rate": "x"}]},
}
for label, extra in cases.items():
    body = dict(good_body)
    body.update(extra)
    tmp_cfg.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    buf = io.StringIO()
    with redirect_stdout(buf):
        rates = load_drop_rates(tmp_cfg)
    rejected = (rates.gold == 1.0 and rates.item == 1.0 and not rates.local)
    check(f"{label} → 整份回退 1.0", rejected, buf.getvalue().strip()[:80])
tmp_cfg.unlink()

# 合法 local 配置加载 + 缺省 rate=1
tmp_cfg.write_text(json.dumps({
    "local": [{"name": "r", "monsters": ["僵尸1"], "stdModes": [4]}],
}, ensure_ascii=False), encoding="utf-8")
rates = load_drop_rates(tmp_cfg)
check("缺省 rate=1 可加载", len(rates.local) == 1 and rates.local[0].rate == 1.0)
tmp_cfg.unlink()

# 真实 game_rates.json 里的僵尸规则
rates = load_drop_rates(ROOT / "config" / "game_rates.json")
zrule = next((r for r in rates.local if r.name == "僵尸技能书"), None)
check("game_rates.json 含僵尸技能书规则 rate=1",
      zrule is not None and zrule.rate == 1.0
      and set(zrule.monsters) == set(
          [f"僵尸{i}" for i in (1, 2, 3, 4, 5, 10, 20, 30, 40, 50)] + ["尸王"])
      and set(zrule.std_modes) == {4, 41})

# ---------------------------------------------------------------- C. monster_drop_instance

print("[C] 普通极品掷点与属性映射（forced random 全命中）")


def make_drop_world():
    """最小 world 桩：只实现 monster_drop_instance 链路。"""
    fw = SimpleNamespace(_make_seq=iter(range(1, 10**6)))
    fw.next_item_make_index = lambda: next(fw._make_seq)
    fw.new_item_instance = lambda t, dura=None: \
        world_mod.GameWorld.new_item_instance(fw, t, dura)
    fw.monster_drop_instance = lambda t: \
        world_mod.GameWorld.monster_drop_instance(fw, t)
    return fw


ALL_HIT = FakeRandom(fallback=0)   # randrange 恒 0：入口 1/10 命中、属性全命中
try:
    world_extra.random = ALL_HIT
    fw = make_drop_world()
    # 武器 5：DC/MC/SC=GetRandomRange(12,15)+1=13；准确/Source=12//2+1=7；
    # 攻速 nIncp=(12+1)//3=4，Random(3)=0 → 4+10=14；耐久 (12+1)*2000=26000
    it = fw.monster_drop_instance(make_template(std_mode=5, dura_max=1000))
    check("武器 addDcMax=13", it.get("addDcMax") == 13)
    check("武器 addMcMax=13", it.get("addMcMax") == 13)
    check("武器 addScMax=13", it.get("addScMax") == 13)
    check("武器 addAcMax(准确)=7", it.get("addAcMax") == 7)
    check("武器 addMacMax(攻速)=14（1/3 分支 nIncp+10）", it.get("addMacMax") == 14)
    check("武器 addSource=7", it.get("addSource") == 7)
    # 初值耐久按 20%~100% 随机（random=0 → 20% = 200），极品只抬上限与同量
    # 绝对耐久，上限 1000+26000=27000、当前 200+26000=26200（两者不相等）。
    check("武器耐久上限 1000+26000=27000", it["durabilityMax"] == 27000
          and it["durability"] == 26200)

    # 衣服 10：AC/MAC=GetRandomRange(6,15)+1=7；DC/MC/SC=GetRandomRange(6,20)+1=7
    it = fw.monster_drop_instance(make_template(std_mode=10, dura_max=1000))
    check("衣服 addAcMax=7", it.get("addAcMax") == 7)
    check("衣服 addMacMax=7", it.get("addMacMax") == 7)
    check("衣服 addDcMax/addMcMax/addScMax=7",
          (it.get("addDcMax"), it.get("addMcMax"), it.get("addScMax")) == (7, 7, 7))
    check("衣服耐久上限 1000+14000=15000", it["durabilityMax"] == 15000
          and it["durability"] == 14200)

    # 项链 19：AC/MAC 各 1/40 值 7；耐久 (6,10)+1 *1000
    it = fw.monster_drop_instance(make_template(std_mode=19, dura_max=1000))
    check("项链19 addAcMax/addMacMax=7",
          (it.get("addAcMax"), it.get("addMacMax")) == (7, 7))
    check("项链19 耐久 (6+1)*1000=7000 → 8000", it["durabilityMax"] == 8000)

    # 手镯 20：AC/MAC 各 1/60 值 GetRandomRange(6,30)+1=7；耐久 (6,12)*1000
    it = fw.monster_drop_instance(make_template(std_mode=20, dura_max=1000))
    check("手镯20 addAcMax/addMacMax=7",
          (it.get("addAcMax"), it.get("addMacMax")) == (7, 7))
    check("手镯20 耐久 (6+1)*1000 → 8000", it["durabilityMax"] == 8000)

    # 戒指 26：AC/MAC 各 1/20 值 7
    it = fw.monster_drop_instance(make_template(std_mode=26, dura_max=1000))
    check("戒指26 addAcMax/addMacMax=7",
          (it.get("addAcMax"), it.get("addMacMax")) == (7, 7))
    # 戒指 22：无 AC/MAC
    it = fw.monster_drop_instance(make_template(std_mode=22, dura_max=1000))
    check("戒指22 无 AC/MAC 有 DC/MC/SC",
          "addAcMax" not in it and "addMacMax" not in it
          and (it.get("addDcMax"), it.get("addMcMax"), it.get("addScMax")) == (7, 7, 7))
    # 头盔 15：AC 1/40、MAC 1/30
    it = fw.monster_drop_instance(make_template(std_mode=15, dura_max=1000))
    check("头盔15 addAcMax/addMacMax=7",
          (it.get("addAcMax"), it.get("addMacMax")) == (7, 7))

    # 65000 封顶
    it = fw.monster_drop_instance(make_template(std_mode=5, dura_max=50000))
    check("耐久上限封顶 65000", it["durabilityMax"] == 65000)
finally:
    world_extra.random = old_random

# 90% 白板：入口掷点非 0 → 无 add 字段、耐久只做 20%~100% 初值
world_extra.random = FakeRandom(fallback=1)
fw = make_drop_world()
it = fw.monster_drop_instance(make_template(std_mode=5, dura_max=1000))
check("入口未命中 → 白板（无 add*）",
      not any(k.startswith("add") for k in it)
      and it["durabilityMax"] == 1000)
# 非参与 StdMode（技能书 4）即使命中 1/10 也不掷属性
world_extra.random = FakeRandom(fallback=0)
it = fw.monster_drop_instance(make_template(std_mode=4, dura_max=10, name="冰咆哮"))
check("StdMode 4 不产极品", not any(k.startswith("add") for k in it))
world_extra.random = old_random
# 攻速 2/3 分支：入口(1)+DC判定(1)+DC取值12次+攻速判定(1)+攻速取值12次
# = 前 27 次 randrange 后，第 28 次是 Random(3)；置 1 → nIncp(=4) 分支
world_extra.random = FakeRandom(seq=[0] * 27 + [1], fallback=0)
it = fw.monster_drop_instance(make_template(std_mode=5, dura_max=1000))
check("攻速 2/3 分支 addMacMax=4", it.get("addMacMax") == 4)
world_extra.random = old_random

# ---------------------------------------------------------------- E. drop_loot / roll_butch_loot

print("[E] drop_loot / roll_butch_loot 接入")


class RecordingRates:
    """记录每次 hit 的 std_mode 实参（独立桩；DropRates 是 frozen+slots，
    不能直接继承改属性）。"""

    def __init__(self):
        self.seen = []

    def hit(self, monster, item_name, num, den, boost=1.0, std_mode=None):
        self.seen.append((monster, item_name, std_mode))
        return True    # 全部命中，便于观察实例

    def amount(self, monster):
        return 1.0


class _DropLog:
    """捕获 OpsLog 掉落事件（world_extra 用 getattr(self,'drop_log')）。"""

    def __init__(self):
        self.events = []

    def event(self, kind, **fields):
        self.events.append((kind, fields))


def make_loot_world(rates):
    fw = SimpleNamespace(
        drop_tables={"僵尸1": [SimpleNamespace(item_name="裁决之杖", sel_point=0,
                                              max_point=1, count=0),
                              SimpleNamespace(item_name="金币", sel_point=0,
                                              max_point=1, count=100)]},
        drop_rates=rates, config=SimpleNamespace(weekend_enabled=0),
        dropped=[], butch=[], _make_seq=iter(range(1, 10**6)),
        templates={5: make_template(name="裁决之杖", std_mode=5, dura_max=1000)},
        drop_log=_DropLog(),
    )
    fw.new_id = lambda: next(iter([1]))
    fw.next_item_make_index = lambda: next(fw._make_seq)
    fw.scatter_pos = lambda game_map, x, y: (x + 1, y)
    fw.add_ground_item = lambda gi: fw.dropped.append(gi)
    fw.item_template_by_name = lambda name: fw.templates.get(5) if name == "裁决之杖" else None
    fw.new_item_instance = lambda t, dura=None: \
        world_mod.GameWorld.new_item_instance(fw, t, dura)
    fw.monster_drop_instance = lambda t: \
        world_mod.GameWorld.monster_drop_instance(fw, t)
    fw.send_stats = lambda p, extras=None: None
    fw._precious_log_fields = world_extra.WorldExtra._precious_log_fields
    fw.roll_butch_loot = world_mod.GameWorld.roll_butch_loot
    fw.drop_loot = world_mod.GameWorld.drop_loot
    return fw


rates = RecordingRates()
fw = make_loot_world(rates)
m = SimpleNamespace(template=SimpleNamespace(name="僵尸1"), elite=False,
                    map=SimpleNamespace(name="0"), x=10, y=10, race=80)
world_extra.random = FakeRandom(random_value=0.5)
fw.drop_loot(fw, m, None)
check("drop_loot 金币条目 std_mode=None",
      ("僵尸1", "金币", None) in rates.seen)
check("drop_loot 物品条目传 stdMode=5",
      ("僵尸1", "裁决之杖", 5) in rates.seen)
check("drop_loot 产出极品实例（add* 在地面物上）",
      len(fw.dropped) == 2
      and any(gi.item is not None and gi.item.get("addDcMax") == 13
              for gi in fw.dropped))
check("drop_loot 产出金币", any(gi.item is None for gi in fw.dropped))
check("drop_loot 日志记录极品（precious+add）",
      any(k == "drop" and f.get("precious") is True
          and (f.get("add") or {}).get("addDcMax") == 13
          and f.get("item") == "裁决之杖"
          for k, f in fw.drop_log.events),
      str([(k, f.get("item"), f.get("precious")) for k, f in fw.drop_log.events]))
check("drop_loot 金币条目日志无极品字段",
      all("precious" not in f for k, f in fw.drop_log.events if f.get("item") == "金币"))

rates = RecordingRates()
fw = make_loot_world(rates)
world_extra.random = FakeRandom(random_value=0.5)
pl = SimpleNamespace(gold=0, name="挖尸者")
out = fw.roll_butch_loot(fw, m, pl)
check("roll_butch_loot 物品条目传 stdMode=5",
      ("僵尸1", "裁决之杖", 5) in rates.seen)
check("roll_butch_loot 产出极品实例",
      len(out) == 1 and out[0].get("addDcMax") == 13)
check("roll_butch_loot 日志记录极品（precious+add）",
      any(k == "butch" and f.get("precious") is True
          and (f.get("add") or {}).get("addDcMax") == 13
          for k, f in fw.drop_log.events),
      str([(k, f.get("item"), f.get("precious")) for k, f in fw.drop_log.events]))

# 白板（入口 1/10 未命中）不应带 precious 字段
rates = RecordingRates()
fw = make_loot_world(rates)
world_extra.random = FakeRandom(fallback=1)     # randrange 恒 1 → 极品掷点不中
fw.drop_loot(fw, m, None)
check("白板掉落日志无 precious 字段",
      not any(f.get("precious") for k, f in fw.drop_log.events),
      str([(k, f.get("item"), f.get("precious")) for k, f in fw.drop_log.events]))
world_extra.random = old_random

# 通用 new_item_instance 恒白板（商店/GM/任务路径）
fw = make_loot_world(DropRates())
it = world_mod.GameWorld.new_item_instance(fw, make_template(std_mode=5, dura_max=100))
check("new_item_instance 不产极品", not any(k.startswith("add") for k in it))

# ---------------------------------------------------------------- F. 真实服务：recompute / instance_json / 出售价 / JSON 往返

print("[F] recompute / instance_json / 出售价一致性（真实模板与玩家）")
from pyserver.config import load as load_config  # noqa: E402
from pyserver.db import Database  # noqa: E402
from pyserver.service import GameService  # noqa: E402
from pyserver.handlers_npc import NpcHandlers  # noqa: E402
from pyserver.world import Player  # noqa: E402
from pyserver.util import U_DRESS, U_NECKLACE, U_WEAPON  # noqa: E402

DB_PATH = ROOT / "data" / "_tdrop_extra.db"
for suffix in ("", "-wal", "-shm"):
    q = Path(str(DB_PATH) + suffix)
    if q.exists():
        q.unlink()
cfg = load_config(ROOT)
db = Database(DB_PATH)
db.seed_game_data(cfg.mud2_dir)
service = GameService(cfg, db)
w = service.world


def pick_template(std_mode):
    for t in w.item_templates.values():
        if t.stdMode == std_mode:
            return t
    return None


wpn = pick_template(5)
armor = pick_template(10)
neck = pick_template(19)
check("真实模板可取（武器5/衣服10/项链19）",
      wpn is not None and armor is not None and neck is not None)


def solo_player():
    p = Player(name="掉落测试员", x=10, y=10)
    p.job = 0
    p.level = 40
    p.hp = p.mp = 100
    return p


try:
    # 武器：add* 全部生效方向验证
    p = solo_player()
    it = {"makeIndex": 1, "index": wpn.index, "name": wpn.name,
          "durability": wpn.duraMax, "durabilityMax": wpn.duraMax,
          "lucky": 0, "slot": -1,
          "addDcMax": 5, "addAcMin": 2, "addAcMax": 3, "addMacMax": 14,
          "addMacMin": 1, "addSource": 1}
    p.equipment[U_WEAPON] = it
    p.recompute(w)
    # 对照：白板同武器
    p2 = solo_player()
    it2 = {k: v for k, v in it.items() if not k.startswith("add")}
    p2.equipment[U_WEAPON] = it2
    p2.recompute(w)
    check("武器 addDcMax → dcMax +5",
          p.combat["dcMax"] == p2.combat["dcMax"] + 5)
    # luck 净值 = combat.luck(+2) − combat.unluck(+1，同实例 addMacMin=1)
    check("武器 addAcMin → luck +2 / addMacMin → unluck +1",
          p.combat["luck"] == p2.combat["luck"] + 2
          and p.combat["unluck"] == p2.combat["unluck"] + 1
          and p.luck == p2.luck + 1)
    check("武器 addAcMax → hit +3", p.combat["hit"] == p2.combat["hit"] + 3)
    check("武器 addMacMax=14 → hitSpeed +4（14-10）",
          p.combat["hitSpeed"] == p2.combat["hitSpeed"] + 4)
    check("武器 addMacMin → unluck +1",
          p.combat["unluck"] == p2.combat["unluck"] + 1)
    o1 = p.instance_json(w, it)
    o2 = p2.instance_json(w, it2)
    check("instance_json dcMax=模板+addDcMax+up(0)",
          o1["dcMax"] == o2["dcMax"] + 5)
    check("instance_json 幸运侧 ac=lucky +addAcMin",
          o1["ac"] == o2["ac"] + 2 and o1["lucky"] == o2["lucky"] + 2)
    check("instance_json 攻速侧 macMax +14、诅咒 mac +1",
          o1["macMax"] == o2["macMax"] + 14 and o1["mac"] == o2["mac"] + 1)

    # 衣服：防御侧
    p = solo_player()
    it = {"makeIndex": 2, "index": armor.index, "name": armor.name,
          "durability": armor.duraMax, "durabilityMax": armor.duraMax,
          "lucky": 0, "slot": -1, "addAcMax": 4, "addMacMax": 3, "addDcMax": 2}
    p.equipment[U_DRESS] = it
    p.recompute(w)
    p2 = solo_player()
    p2.equipment[U_DRESS] = {k: v for k, v in it.items() if not k.startswith("add")}
    p2.recompute(w)
    check("衣服 addAcMax/addMacMax → acMax/macMax",
          p.combat["acMax"] == p2.combat["acMax"] + 4
          and p.combat["macMax"] == p2.combat["macMax"] + 3)
    check("衣服 addDcMax → dcMax", p.combat["dcMax"] == p2.combat["dcMax"] + 2)

    # 项链 19：魔躲/幸运侧
    p = solo_player()
    it = {"makeIndex": 3, "index": neck.index, "name": neck.name,
          "durability": neck.duraMax, "durabilityMax": neck.duraMax,
          "lucky": 0, "slot": -1, "addAcMax": 2, "addMacMax": 1}
    p.equipment[U_NECKLACE] = it
    p.recompute(w)
    p2 = solo_player()
    p2.equipment[U_NECKLACE] = {
        k: v for k, v in it.items() if not k.startswith("add")}
    p2.recompute(w)
    check("项链19 addAcMax → antiMagic",
          p.combat["antiMagic"] == p2.combat["antiMagic"] + 2)
    check("项链19 addMacMax → luck", p.luck == p2.luck + 1)

    # 出售价：n14 = btValue[0..7]，n10 div 5 * n14
    def price(t, inst):
        npc = SimpleNamespace()
        stub = SimpleNamespace(
            _get_item_price=lambda npc_, t_: 1000)
        return NpcHandlers._user_item_price(stub, npc, t, inst)

    white = {"makeIndex": 1, "index": wpn.index, "name": wpn.name,
             "durability": wpn.duraMax, "durabilityMax": wpn.duraMax, "lucky": 0}
    check("白板价格不受影响", price(wpn, white) == 1000)
    # 武器 n14 = b0..b7 求和 + 攻速>10 时 (值-10)*2：
    # addDcMax2+addMcMax1+addAcMin1+addAcMax1+addMacMin1+addSource1 = 7，
    # addMacMax14 → (14-10)*2 = 8 → n14=15 → n10 = 1000//5*15 = 3000
    pricy = dict(white, addDcMax=2, addMcMax=1, addAcMin=1, addAcMax=1,
                 addMacMin=1, addSource=1, addMacMax=14)
    check("武器极品价 = 1000//5*15 = 3000", price(wpn, pricy) == 3000)
    # 攻速 ≤10 计 0：n14 = 7 → 1000//5*7 = 1400
    pricy2 = dict(pricy, addMacMax=4)
    check("武器攻速≤10 不计价（n14=7 → 1400）", price(wpn, pricy2) == 1400)
    # 非武器：直接求和 b0..b7。耐久按衣服自身 duraMax（与武器不同，不能复用
    # white——_user_item_price 会按 n10/t.duraMax*dumax 折算，混用会错位）
    armor_white = {"makeIndex": 2, "index": armor.index, "name": armor.name,
                   "durability": armor.duraMax, "durabilityMax": armor.duraMax,
                   "lucky": 0}
    armor_price_white = price(armor, armor_white)
    armor_pricy = dict(armor_white, addAcMax=3, addMacMax=2)   # n14=5
    check("衣服极品价 = 1000//5*5 = 1000", price(armor, armor_pricy) == 1000)
    check("衣服白板价不变", armor_price_white == 1000)

    # JSON 往返：add* 字段不丢、recompute/instance_json 语义不变
    round_trip = json.loads(json.dumps(pricy))
    check("JSON 往返字段不丢", round_trip == pricy)
    check("往返后价格一致", price(wpn, round_trip) == 3000)
finally:
    pass

print(f"\n共 {P + F} 项：PASS {P} / FAIL {F}")
sys.exit(1 if F else 0)
