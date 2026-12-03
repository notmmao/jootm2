#!/usr/bin/env python3
"""施法特效门控的离线回归：特效只在服务端确认时下发。

原版依据（GameOfMir）：
- ``Magic.pas:270``：RM_SPELL（施法动作）在扣完 MP、进 case 前无条件广播；
- ``ObjBase.pas:21864``：TPlayObject.DoSpell MP 不足 Exit=False → 不扣 MP；
- ``ObjBase.pas:9234-9237``：DoSpell 失败 → 广播 RM_MAGICFIREFAIL（挥手放下、
  无飞行特效）；
- ``Magic.pas:426-427/714``：case 6/13~19 ``boSpellFail:=True`` + CheckAmulet
  失败 → 不发 RM_MAGICFIRE（无特效）；护身符够但打空/抗魔 → 特效照放，
  只是 boTrain=False（:715-721 boSpellFire 默认 True）。

用法：
    python scripts/test_spell_fx.py
"""
from __future__ import annotations

import json
import sys
import time
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver.config import load  # noqa: E402
from pyserver.db import Database  # noqa: E402
from pyserver.service import GameService  # noqa: E402
from pyserver.util import U_ARMRINGL  # noqa: E402
from pyserver.world import Monster  # noqa: E402

PASS = 0
FAIL = 0


def check(label: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {label}" + (f"  {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  FAIL  {label}" + (f"  {detail}" if detail else ""))


class Session:
    def __init__(self):
        self.messages: list[dict] = []

    def send_json(self, obj: dict) -> None:
        self.messages.append(obj)

    def send_text(self, text: str) -> None:
        self.messages.append(json.loads(text))

    def types(self) -> list[str]:
        return [m.get("type", "?") for m in self.messages]

    def drain(self) -> None:
        self.messages.clear()


def build():
    cfg = load()
    db_path = ROOT / "data" / "jootm2-spell-fx-test.db"
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(db_path) + suffix)
        if p.exists():
            p.unlink()
    db = Database(db_path)
    db.seed_game_data(cfg.mud2_dir)
    service = GameService(cfg, db)
    sess = Session()
    tag = str(int(time.time()) % 100000)
    name = "S" + tag
    for msg in ({"type": "register", "username": name, "password": "test12345"},
                {"type": "login", "username": name, "password": "test12345"},
                {"type": "createCharacter", "name": name, "sex": 1,
                 "hair": 1, "job": 2},
                {"type": "enterGame", "name": name},
                {"type": "noticeOk", "name": name}):
        service.on_message(sess, json.dumps(msg, ensure_ascii=False))
    p = service.find_by_session(sess)
    assert p is not None, "登录链路失败"
    w = service.world
    gm = p.map or w.default_map
    p.x = min(max(20, p.x), gm.width - 20)
    p.y = min(max(20, p.y), gm.height - 20)
    return w, p, sess, service


def equip_amulet(w, p, count: int) -> None:
    """U_ARMRINGL（slot 5）戴 StdMode=25 Shape=5 护身符（每张 100 点耐久）。"""
    base = next(iter(w.item_templates.values()))
    idx = 900000 + len(w.item_templates)
    t = replace(base, index=idx, stdMode=25, shape=5, duraMax=count * 100)
    w.item_templates[idx] = t
    p.equipment[U_ARMRINGL] = {
        "makeIndex": 800001, "index": idx, "durability": count * 100,
        "durabilityMax": count * 100, "lucky": 0, "slot": -1}


def learn(p, magic_id: int, lv: int = 0) -> None:
    p.skills[magic_id] = {"level": lv, "train": 0, "key": 0}


def cast(service, sess, p, magic_id: int, target_id: int = 0):
    p.skill_cooldown.clear()
    sess.drain()
    service._cast_magic(sess, {"type": "castMagic", "magicId": magic_id,
                               "targetX": p.x + 1, "targetY": p.y,
                               "targetId": target_id})


def main() -> int:
    print("== 施法特效门控回归 ==")
    w, p, sess, service = build()
    p.equipment = [None] * 13

    # 学火球(1)/治愈(2)/灵魂火符(13)/诱惑之光(20)，便于直接驱动 _cast_magic
    learn(p, 1)
    learn(p, 2)
    learn(p, 13)
    learn(p, 20)

    print("\n[1] 没蓝：广播 spellFail、不扣 MP、无 magicFire")
    p.mp = 0
    cast(service, sess, p, 1)
    check("收到 spellFail", any(m.get("type") == "spellFail" for m in sess.messages),
          f"types={sess.types()}")
    check("无 magicFire", not any(m.get("type") == "magicFire" for m in sess.messages))
    check("不扣 MP", p.mp == 0)

    print("\n[2] 灵魂火符没护身符：spellCast(动作) + spellFail，无 magicFire，MP 照扣")
    p.mp = 500
    cast(service, sess, p, 13)
    check("收到 spellCast（动作照播，对齐 RM_SPELL）",
          any(m.get("type") == "spellCast" for m in sess.messages),
          f"types={sess.types()}")
    check("收到 spellFail", any(m.get("type") == "spellFail" for m in sess.messages))
    check("无 magicFire", not any(m.get("type") == "magicFire" for m in sess.messages))
    check("MP 已扣（原版 DoSpell 先 DamageSpell）", p.mp < 500, f"mp={p.mp}")

    print("\n[3] 灵魂火符有护身符：spellCast + magicFire")
    equip_amulet(w, p, 5)
    cast(service, sess, p, 13)
    check("收到 magicFire（特效照放）",
          any(m.get("type") == "magicFire" and m.get("magicId") == 13
              for m in sess.messages),
          f"types={sess.types()}")
    check("无 spellFail", not any(m.get("type") == "spellFail" for m in sess.messages))

    print("\n[4] 火球空挥（无目标）：软失败特效照放（原版 boSpellFire 默认 True）")
    cast(service, sess, p, 1, target_id=-1)
    check("收到 magicFire",
          any(m.get("type") == "magicFire" and m.get("magicId") == 1
              for m in sess.messages),
          f"types={sess.types()}")
    check("无 spellFail", not any(m.get("type") == "spellFail" for m in sess.messages))

    print("\n[5] 魔法命中广播带 noAttackAnim（施法动作不被挥砍覆盖，RM_MAGSTRUCK 不给攻击者发挥击）")
    t = w.monster_templates.get("稻草人") or next(iter(w.monster_templates.values()))
    mob = Monster(id=w.new_id(), name=t.name, x=p.x + 1, y=p.y, hp=max(20, t.hp),
                  max_hp=max(20, t.hp), level=t.level, exp=t.exp,
                  race=t.race, race_img=t.raceImg, appr=t.appr, template=t,
                  spawn_x=p.x + 1, spawn_y=p.y, spawn_map=p.map)
    w.add_actor(mob, p.map)
    p.skill_cooldown.clear()
    sess.drain()
    service._cast_magic(sess, {"type": "castMagic", "magicId": 1,
                               "targetX": p.x + 1, "targetY": p.y,
                               "targetId": mob.id})
    # §232 留案①还原（用户 2026-12-01 拍板「232 按原版」）：火球走
    # RM_DELAYMAGIC 弹道队列，attack 在 600ms 后到点才下发（Magic.pas:292、
    # ObjBase.pas:4565-4581）。本段测「命中广播字段」不测时序，直接推进队列。
    service._tick_pending_player_magic(int(time.time() * 1000) + 1300)
    hits = [h for h in sess.messages if h.get("type") == "attack"]
    check("魔法命中 attack 广播已下发", any(h.get("targetId") == mob.id for h in hits),
          f"types={sess.types()}")
    check("命中广播带 noAttackAnim（前端不再把 spell 覆盖成砍怪动作）",
          any(h.get("targetId") == mob.id and h.get("noAttackAnim") for h in hits),
          f"hits={hits}")

    print("\n[6] magicFire 可选 targetId：有目标带、无目标不带，伤害/耗蓝不变"
          "（原版特效绑 TargetActor，PlayScn.pas:1459-1466）")
    mob.hp = max(mob.max_hp, 3000)   # 防止连发火球把靶怪打死，影响后续断言
    # 有目标：诱惑之光命中怪 → magicFire 带 targetId（前端特效跟随目标用）
    cast(service, sess, p, 20, target_id=mob.id)
    fires20 = [m for m in sess.messages
               if m.get("type") == "magicFire" and m.get("magicId") == 20]
    check("诱惑之光 magicFire 已下发", len(fires20) == 1, f"fires={fires20}")
    check("诱惑之光 magicFire 带 targetId==目标 id",
          fires20 and fires20[0].get("targetId") == mob.id, f"{fires20}")
    check("诱惑之光耗蓝 > 0（不改耗蓝）", p.mp < 500, f"mp={p.mp}")
    # 无目标空挥：火球 magicFire 不带 targetId 字段（纯增量可选，不污染老消息）
    p.mp = 500
    cast(service, sess, p, 1, target_id=-1)
    fires1 = [m for m in sess.messages
              if m.get("type") == "magicFire" and m.get("magicId") == 1]
    check("火球空挥 magicFire 已下发", len(fires1) == 1, f"fires={fires1}")
    check("无目标 magicFire 不带 targetId 字段",
          fires1 and "targetId" not in fires1[0], f"{fires1}")
    # 伤害不变：带目标火球推进延迟队列，命中 attack 的 damage 仍 > 0
    p.mp = 500
    cast(service, sess, p, 1, target_id=mob.id)
    fires1b = [m for m in sess.messages
               if m.get("type") == "magicFire" and m.get("magicId") == 1]
    check("火球带目标 magicFire 带 targetId",
          fires1b and fires1b[0].get("targetId") == mob.id, f"{fires1b}")
    service._tick_pending_player_magic(int(time.time() * 1000) + 1300)
    hits = [h for h in sess.messages if h.get("type") == "attack"
            and h.get("targetId") == mob.id]
    check("火球命中伤害仍 > 0（targetId 不影响伤害）",
          any(h.get("damage", 0) > 0 for h in hits), f"hits={hits}")

    # 2026-12-03 用户第 5 项：守卫(race112 弓箭手)不作法术目标，服务端权威兜底
    guard = Monster(id=w.new_id(), name="弓箭护卫", x=p.x + 1, y=p.y,
                    hp=2000, max_hp=2000, race=112)
    w.add_actor(guard)
    p.mp = 500
    p.skill_cooldown.clear(); sess.drain()
    service._cast_magic(sess, {"type": "castMagic", "magicId": 1,
                               "targetX": guard.x, "targetY": guard.y,
                               "targetId": guard.id})
    guard_fires = [m for m in sess.messages
                   if m.get("type") == "magicFire" and m.get("magicId") == 1]
    check("守卫目标作废：magicFire 不带 targetId",
          guard_fires and "targetId" not in guard_fires[0], f"{guard_fires}")
    check("守卫不被写入 p.target_id", p.target_id != guard.id, f"target={p.target_id}")

    # 2026-12-03 用户第 4 项：瞬息移动失败不吞 CD，且给 spellFail 反馈
    import pyserver.handlers_combat as hc
    learn(p, 21, 3)
    orig_rand = hc.random.randrange
    hc.random.randrange = lambda n: 10 if n == 11 else orig_rand(n)
    try:
        p.mp = 500
        p.skill_cooldown.clear(); sess.drain()
        service._cast_magic(sess, {"type": "castMagic", "magicId": 21,
                                   "targetX": p.x, "targetY": p.y, "targetId": -1})
        fails = [m for m in sess.messages if m.get("type") == "spellFail"]
        check("瞬移失败广播 spellFail 给施法者", len(fails) >= 1, f"{fails}")
        check("瞬移失败不吞 CD（可立即重试）", 21 not in p.skill_cooldown,
              f"cd={p.skill_cooldown.get(21)}")
        sess.drain()
        service._cast_magic(sess, {"type": "castMagic", "magicId": 21,
                                   "targetX": p.x, "targetY": p.y, "targetId": -1})
        retried = [m for m in sess.messages if m.get("type") == "spellCast"
                   and m.get("magicId") == 21]
        check("失败后立刻重试能再次施法", len(retried) == 1, f"{sess.messages}")
    finally:
        hc.random.randrange = orig_rand

    print(f"\n结果: PASS={PASS} FAIL={FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
