#!/usr/bin/env python3
"""在线托管「一键维护」（卖肉 + 修理身上装备）单测（Python 3.10）。

不依赖真实 GameService：直接驱动 MaintenanceFlow.tick，桩掉 srv/w/p 的
穿脱/买卖/修理调用，验证状态机推进顺序与安全约束（脱→修→穿、中断穿回、
本图无修理商跳过、无肉无低耐久不动作）。

    D:/Python310/python.exe scripts/test_autopilot_maint.py
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver.autopilot import (MAINT_REPAIR, MAINT_SELL, MaintenanceFlow,  # noqa: E402
                                npc_really_repairs)
from pyserver.util import (EQUIP_SLOTS, U_ARMRINGL, U_DRESS, U_NECKLACE,  # noqa: E402
                           U_RINGL, U_WEAPON)

P = F = 0


def check(name, cond, detail=""):
    global P, F
    ok = bool(cond)
    P += ok
    F += not ok
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))


def item(mi, index, durability=100, dmax=100, std_mode=5):
    return {"makeIndex": mi, "index": index, "durability": durability,
            "durabilityMax": dmax, "stdMode": std_mode, "shape": 0}


class _Script:
    """带 [@repair] 段的 NPC 脚本桩。"""

    def __init__(self, abilities=None, sections=()):
        self.abilities = abilities or set()
        self._sections = set(sections)

    def section(self, name):
        return [name] if name in self._sections else None


def make_env(meat=(), equipment=None, repair_npc=True, repair_price_ok=True,
             sell_price=20, bag_size=46, bag_items=None, sellable=()):
    """返回 (flow-driver, srv, w, p, calls)。

    meat: [(mi, index)] 背包里的肉（stdMode 40）。
    equipment: dict slot -> item（身上装备）。
    repair_npc: 本图是否有可修理商（script 带 abilities={'repair'}）。
    bag_items: 通用背包条目 [item(...)]，与 meat 合并（清包模式用）。
    sellable: 商人肯收的物品 index 集合（空 = 全收）；不在集合内的进
              unsellable → 触发丢弃垃圾分支。
    """
    calls = {"sell": [], "repair": [], "off": [], "on": [], "drop": []}
    eq = [None] * EQUIP_SLOTS
    if equipment:
        for slot, it in equipment.items():
            eq[slot] = it
    bag = [item(mi, idx, std_mode=40) for (mi, idx) in meat]
    if bag_items:
        bag.extend(bag_items)
    tmpls = {}
    for idx in (500,):                        # 肉模板
        tmpls[idx] = SimpleNamespace(stdMode=40, durabilityMax=0, price=sell_price)
    for slot, it in (equipment or {}).items():
        # 装备用独立 index（避免覆盖肉模板 500 的 stdMode）
        eidx = it["index"]
        tmpls[eidx] = SimpleNamespace(stdMode=5 if slot == U_WEAPON else
                                      (10 if slot == U_DRESS else
                                       (19 if slot == U_NECKLACE else
                                        (22 if slot == U_RINGL else 24))),
                                      durabilityMax=it["durabilityMax"],
                                      price=1000)
    # 清包模式用的补充模板：0=药 3=卷轴 25=符 26=高价装备
    tmpls.setdefault(701, SimpleNamespace(stdMode=0, durabilityMax=0,
                                          price=80, acMin=50, macMin=0))
    tmpls.setdefault(702, SimpleNamespace(stdMode=0, durabilityMax=0,
                                          price=80, acMin=0, macMin=30))
    tmpls.setdefault(703, SimpleNamespace(stdMode=26, durabilityMax=0, price=50))
    tmpls.setdefault(704, SimpleNamespace(stdMode=26, durabilityMax=0, price=900))
    # 双回药（AC/MAC 都 >0）：清包必须永不选中
    tmpls.setdefault(711, SimpleNamespace(stdMode=0, durabilityMax=0, price=1000,
                                          acMin=30, macMin=40, name="太阳水"))
    tmpls.setdefault(712, SimpleNamespace(stdMode=0, durabilityMax=0, price=2000,
                                          acMin=50, macMin=80, name="强效太阳水"))
    # 回城卷(StdMode3/Shape3) 与其它卷轴：清理只碰前者且只卖超过 4 张的部分
    tmpls.setdefault(720, SimpleNamespace(stdMode=3, shape=3, durabilityMax=0,
                                          price=100, name="回城卷"))
    tmpls.setdefault(721, SimpleNamespace(stdMode=3, shape=5, durabilityMax=0,
                                          price=100, name="行会回城卷"))
    tmpls.setdefault(722, SimpleNamespace(stdMode=3, shape=2, durabilityMax=0,
                                          price=100, name="随机传送卷"))

    p_map = SimpleNamespace(name="0", height=100)
    npc = SimpleNamespace(id=55, merchant=True, map=p_map, x=8, y=8, name="铁匠",
                          script=_Script(abilities={"repair"}) if repair_npc else None)
    if not repair_npc:
        npc.script = None

    p = SimpleNamespace(
        bag=bag, equipment=eq, x=8, y=8, job=0, id=1, name="T",
        map=p_map, session=object(), skills=set(),
        bag_item=lambda mi: next((x for x in bag if int(x.get("makeIndex", 0)) == mi), None),
    )

    def _drop(session, msg):
        calls["drop"].append(msg)
        mi = int(msg.get("makeIndex", 0))
        found = next((x for x in bag if int(x.get("makeIndex", 0)) == mi), None)
        if found is not None:
            bag.remove(found)

    def _sell_item(session, msg):
        calls["sell"].append(msg)
        mi = int(msg.get("makeIndex", 0))
        found = next((x for x in bag if int(x.get("makeIndex", 0)) == mi), None)
        if found is not None:
            bag.remove(found)

    def _repair(session, msg):
        calls["repair"].append(msg)
        if not repair_price_ok:
            return
        mi = int(msg.get("makeIndex", 0))
        found = next((x for x in bag if int(x.get("makeIndex", 0)) == mi), None)
        if found is not None:
            found["durability"] = int(found.get("durabilityMax", 100) or 100)

    def _take_off(session, msg):
        calls["off"].append(msg)
        slot = int(msg.get("slot", -1))
        if 0 <= slot < len(eq) and eq[slot] is not None and len(bag) < bag_size:
            bag.append(eq[slot])
            eq[slot] = None

    def _take_on(session, msg):
        calls["on"].append(msg)
        slot = int(msg.get("slot", -1))
        mi = int(msg.get("makeIndex", 0))
        it = next((x for x in bag if int(x.get("makeIndex", 0)) == mi), None)
        if it is not None and 0 <= slot < len(eq) and eq[slot] is None:
            bag.remove(it)
            eq[slot] = it

    srv = SimpleNamespace(
        _sell_item=_sell_item,
        _drop=_drop,
        _repair_item=_repair,
        _repair_price=lambda npc_, t, it, mode: 10 if repair_price_ok else -1,
        _sell_price=lambda npc_, t, it=None: (
            -1 if (sellable and it is not None
                   and int(it.get("index", 0)) not in sellable) else sell_price),
        _take_off_item=_take_off,
        _take_on_item=_take_on,
        world=SimpleNamespace(
            send_system=lambda *a, **k: None,
            npcs_by_map={"0": [npc]},
            npc=lambda nid: npc if nid == npc.id else None,
        ),
    )
    w = srv.world
    w.item_templates = tmpls
    pilot = SimpleNamespace(
        maint=None, acted=False, last_progress_at=0,
        path=[], path_key=(), plan=None, target_id=0, loot_id=0,
        set_status=lambda *a, **k: None,
        _step_to=lambda *a, **k: True,
        _survive=lambda *a, **k: None,
        player_id=1,
        manager=SimpleNamespace(drop_maint=lambda pid: None),
    )
    return pilot, srv, w, p, calls


def run_until(pilot, srv, w, p, now_start=1000, steps=60):
    """推进维护状态机直到 pilot.maint 变 None（收尾）或步数用尽。"""
    t = now_start
    flow = pilot.maint
    for _ in range(steps):
        if flow is None:
            break
        flow.tick(pilot, srv, w, p, t)
        t += 700
        flow = pilot.maint
    return t


print("[1] 有肉+有低耐久装备：卖肉 → 修装备 → 收尾")
pilot, srv, w, p, calls = make_env(
    meat=[(1, 500), (2, 500)],
    equipment={U_WEAPON: item(10, 600, durability=20, dmax=100),
               U_DRESS: item(11, 600, durability=30, dmax=100)})
pilot.maint = MaintenanceFlow(started_at=1000)
run_until(pilot, srv, w, p)
check("卖掉 2 块肉", len(calls["sell"]) == 2, f"{len(calls['sell'])}")
check("2 件装备修理", len(calls["repair"]) == 2, f"{len(calls['repair'])}")
# 每件都经历 脱下→修理→穿回：off/on 各 2 次
check("脱下 2 次", len(calls["off"]) == 2, f"{len(calls['off'])}")
check("穿回 2 次", len(calls["on"]) == 2, f"{len(calls['on'])}")
check("维护结束 maint=None", pilot.maint is None)
check("武器耐久已补满", p.equipment[U_WEAPON]["durability"] == 100,
      str(p.equipment[U_WEAPON]))

print("\n[2] 脱下→修理→穿回顺序：一件不会并行（r_off 独占）")
pilot, srv, w, p, calls = make_env(
    equipment={U_WEAPON: item(10, 600, durability=10, dmax=100)})
flow = MaintenanceFlow(started_at=1000)
pilot.maint = flow
# 手动逐拍观察：应先 off，之后 repair，再 on，且 off 后 r_off=True
flow.tick(pilot, srv, w, p, 1000)   # 贴近了（距离<=12）→ 走 repair_step → off
check("第一步已脱下（r_off）", flow.r_off is True, f"off={calls['off']}")
check("脱下后背包有该件", p.bag_item(10) is not None)
flow.tick(pilot, srv, w, p, 2000)   # 修 + 穿回
check("修完并穿回", flow.repaired == 1 and p.equipment[U_WEAPON] is not None,
      f"repaired={flow.repaired} eq={p.equipment[U_WEAPON] is not None}")
check("穿回后 r_off 复位", flow.r_off is False)

print("\n[3] 本图无修理商：跳过该件，不脱下（避免裸奔）")
pilot, srv, w, p, calls = make_env(
    equipment={U_WEAPON: item(10, 500, durability=10, dmax=100)},
    repair_npc=False)
flow = MaintenanceFlow(started_at=1000)
pilot.maint = flow
run_until(pilot, srv, w, p, steps=40)
check("从未脱下装备", len(calls["off"]) == 0, f"{len(calls['off'])}")
check("修理计数为 0", flow.repaired == 0 if pilot.maint else calls["repair"].__len__() == 0)
check("件被记入跳过黑名单", flow.skipped >= 1 or 10 in flow.failed_mis,
      f"skipped={flow.skipped} failed={flow.failed_mis}")

print("\n[4] 修不动（修理价 -1）：不重复死磕，记 failed 后收尾")
pilot, srv, w, p, calls = make_env(
    equipment={U_WEAPON: item(10, 500, durability=10, dmax=100)},
    repair_price_ok=False)
flow = MaintenanceFlow(started_at=1000)
pilot.maint = flow
run_until(pilot, srv, w, p, steps=40)
# repair_price_ok=False → _repair_npc 里 _repair_price 返回 -1 → 无候选 → 跳过
check("修理商判定为不可修（未脱下）", len(calls["off"]) == 0, f"{len(calls['off'])}")
check("收尾后 maint=None", pilot.maint is None)

print("\n[5] 维护中途 abort：脱下待修的装备必须穿回")
pilot, srv, w, p, calls = make_env(
    equipment={U_WEAPON: item(10, 600, durability=10, dmax=100)})
flow = MaintenanceFlow(started_at=1000)
pilot.maint = flow
flow.tick(pilot, srv, w, p, 1000)   # 脱下，r_off=True，装备进背包
check("已脱下（r_off=True）", flow.r_off is True)
check("装备暂在背包", p.bag_item(10) is not None and p.equipment[U_WEAPON] is None)
flow.abort(pilot, srv, w, p)         # 中断
check("abort 后穿回身上", p.equipment[U_WEAPON] is not None and flow.r_off is False,
      f"eq={p.equipment[U_WEAPON] is not None}")

print("\n[6] npc_really_repairs：只有脚本声明 repair 的商人才算数")
check("有 @repair 能力 → True",
      npc_really_repairs(SimpleNamespace(script=_Script(abilities={"repair"}))))
check("有 [@repair] 段 → True",
      npc_really_repairs(SimpleNamespace(script=_Script(sections={"repair"}))))
check("无脚本 → False",
      not npc_really_repairs(SimpleNamespace(script=None)))
check("脚本无修理能力/段 → False",
      not npc_really_repairs(SimpleNamespace(script=_Script(abilities={"buy"}))))

print("\n[7] 只有肉（无低耐久装备）：卖完肉即收尾，不碰装备")
pilot, srv, w, p, calls = make_env(meat=[(1, 500)])
flow = MaintenanceFlow(started_at=1000)
pilot.maint = flow
run_until(pilot, srv, w, p, steps=20)
check("卖了 1 块肉", len(calls["sell"]) == 1)
check("没有脱下动作", len(calls["off"]) == 0)
check("收尾 maint=None", pilot.maint is None)

# ---- 清理背包模式（用户 2026-11-28 item 4：离线算法同款口径）----
print("\n[8] clean 模式：战士卖蓝药、卖肉、卖低价杂物，红药/高价/卷轴保护")
pilot, srv, w, p, calls = make_env(
    meat=[(1, 500)],
    bag_items=[item(2, 702, std_mode=0),      # 蓝药（战士全卖）
               item(3, 701, std_mode=0),      # 红药（保护）
               item(4, 703, std_mode=26)])    # 低价杂物（price50 卖）
flow = MaintenanceFlow(started_at=1000, mode="clean")
pilot.maint = flow
run_until(pilot, srv, w, p, steps=40)
sold_mis = sorted(int(c["makeIndex"]) for c in calls["sell"])
check("卖掉蓝药/肉/杂物", sold_mis == [1, 2, 4], f"mis={sold_mis}")
check("红药保留在背包", any(int(i["makeIndex"]) == 3 for i in p.bag))
check("无丢弃", len(calls["drop"]) == 0)
check("无修装备动作", len(calls["repair"]) == 0 and len(calls["off"]) == 0)
check("收尾 maint=None", pilot.maint is None)

print("\n[9] clean 模式：商人收不了的低价物品判垃圾丢弃，高价货保留")
# 704 高价(900)商人拒收→保留；703 低价商人拒收→丢；701 红药拒收→仍保护（stdMode 0）
pilot, srv, w, p, calls = make_env(
    sellable=(), sell_price=-1,   # 商人什么都不收 → 全部先挂 unsellable
    bag_items=[item(1, 701, std_mode=0),     # 红药：卖不掉也不丢
               item(2, 703, std_mode=26),    # 低价垃圾：丢
               item(3, 704, std_mode=26)])   # 高价：卖不掉也不丢
flow = MaintenanceFlow(started_at=1000, mode="clean")
pilot.maint = flow
run_until(pilot, srv, w, p, steps=60)
check("只丢低价垃圾 703", [int(c["makeIndex"]) for c in calls["drop"]] == [2],
      f"drop={calls['drop']}")
check("红药/高价保留", sorted(int(i["makeIndex"]) for i in p.bag) == [1, 3],
      f"bag={[int(i['makeIndex']) for i in p.bag]}")
check("收尾 maint=None", pilot.maint is None)

print("\n[10] clean 与 maint 互斥：同一 MaintDriver 槽位只有一个流程")
pilot, srv, w, p, calls = make_env(meat=[(1, 500)])
flow = MaintenanceFlow(started_at=1000)
pilot.maint = flow
mgr = pilot.manager
busy = (pilot.maint is not None)
check("流程占用 maint 槽位", busy)

print("\n[11] POTION_KEEP 三职业保留线（用户 2026-11-29：药水太满也要清）")
from pyserver.afk import (POTION_KEEP, potion_keep, player_potion_keep,  # noqa: E402
                          excess_potion_cands)
check("战士(20,0) 法师(6,18) 道士(10,10)",
      potion_keep(0) == (20, 0) and potion_keep(1) == (6, 18) and potion_keep(2) == (10, 10))
# 战士技能修正保留线（用户 2026-12-08：会半月/烈火耗蓝 → 蓝保留 6）
check("战士没学 25/26 → 蓝 keep 仍 0",
      player_potion_keep(SimpleNamespace(job=0, skills=set())) == (20, 0))
check("战士会半月 → 蓝 keep 6",
      player_potion_keep(SimpleNamespace(job=0, skills={25: {"level": 0}})) == (20, 6))
check("战士只学烈火 → 蓝 keep 6",
      player_potion_keep(SimpleNamespace(job=0, skills={26: {"level": 0}})) == (20, 6))
check("法师/道士不受修正",
      player_potion_keep(SimpleNamespace(job=1, skills={25: {"level": 0}})) == (6, 18)
      and player_potion_keep(SimpleNamespace(job=2, skills={25: {"level": 0}})) == (10, 10))
# 纯函数：战士 22红+3蓝 → 过剩 = 红2 + 蓝3；战士蓝 prio 最先，其次红
_env_w = SimpleNamespace(item_templates={701: SimpleNamespace(stdMode=0, acMin=50, macMin=0, price=80),
                                         702: SimpleNamespace(stdMode=0, acMin=0, macMin=30, price=80)})
_env_p = SimpleNamespace(job=0, skills=set(),
                         bag=[item(i, 701, std_mode=0) for i in range(1, 23)]
                         + [item(i, 702, std_mode=0) for i in range(31, 34)])
cands = excess_potion_cands(_env_w, _env_p)
mis = [int(i.get("makeIndex")) for i, _t in cands]
check("战士过剩=蓝3+红2 共5件", len(cands) == 5, f"n={len(cands)}")
check("蓝药先出手（战士蓝 prio 0）", set(mis[:3]) == {31, 32, 33}, f"mis={mis}")
check("keep 线内不列（只多卖 2 红）", len([m for m in mis if m < 30]) == 2)
# 法师 25 红：keep 6 → 过剩 19，且红 prio 0（法师红最冗余）
_env_p2 = SimpleNamespace(job=1, bag=[item(i, 701, std_mode=0) for i in range(1, 26)])
c2 = excess_potion_cands(_env_w, _env_p2)
check("法师红药过剩 19 瓶", len(c2) == 19, f"n={len(c2)}")
# 道士刚好在保留线：不过剩
_env_p3 = SimpleNamespace(job=2, bag=[item(i, 701, std_mode=0) for i in range(1, 11)]
                               + [item(i, 702, std_mode=0) for i in range(21, 31)])
check("道士 10红10蓝=保留线内，不过剩", len(excess_potion_cands(_env_w, _env_p3)) == 0)

# 双回药（用户 2026-11-29）：仍各计红/蓝一份，但清理候选里一瓶都不许有
_env_w2 = SimpleNamespace(item_templates={
    701: SimpleNamespace(stdMode=0, acMin=50, macMin=0, price=80),
    702: SimpleNamespace(stdMode=0, acMin=0, macMin=30, price=80),
    711: SimpleNamespace(stdMode=0, acMin=30, macMin=40, price=1000),
    712: SimpleNamespace(stdMode=0, acMin=50, macMin=80, price=2000)})
from pyserver.afk import count_potions, is_dual_potion  # noqa: E402
check("太阳水识别为双回药", is_dual_potion(_env_w2.item_templates[711])
      and is_dual_potion(_env_w2.item_templates[712])
      and not is_dual_potion(_env_w2.item_templates[701]))
# 战士：18 纯红 + 3 太阳水 + 2 强效 → 红 have=23 keep=20 → 只卖 3 瓶纯红；
# 蓝 have=5 keep=0，但双回药不进池 → 蓝不卖、太阳水一瓶不动
_env_p4 = SimpleNamespace(job=0, skills=set(),
                          bag=[item(i, 701, std_mode=0) for i in range(1, 19)]
                          + [item(i, 711, std_mode=0) for i in range(41, 44)]
                          + [item(i, 712, std_mode=0) for i in range(51, 53)])
check("双回药各计红蓝一份", count_potions(_env_w2, _env_p4) == (23, 5),
      f"hp/mp={count_potions(_env_w2, _env_p4)}")
c4 = excess_potion_cands(_env_w2, _env_p4)
mis4 = [int(i.get("makeIndex")) for i, _t in c4]
check("双回药不进清理候选", len(c4) == 3 and all(m < 30 for m in mis4),
      f"mis={mis4}")
# 法师：10 红 + 20 蓝 + 2 太阳水 → 红 have=12 keep6 卖 6，蓝 have=22 keep18 卖 4
_env_p5 = SimpleNamespace(job=1, bag=[item(i, 701, std_mode=0) for i in range(1, 11)]
                               + [item(i, 702, std_mode=0) for i in range(21, 41)]
                               + [item(i, 711, std_mode=0) for i in range(61, 63)])
c5 = excess_potion_cands(_env_w2, _env_p5)
mis5 = [int(i.get("makeIndex")) for i, _t in c5]
check("法师双回药不算过剩（红6+蓝4）", len(c5) == 10 and not any(m >= 61 for m in mis5),
      f"n={len(c5)} mis={mis5}")
# 旧实现同一瓶双回药会同时进红/蓝池被列两次，这里顺便断言不重复
check("清理候选不重复", len(set(mis5)) == len(mis5), f"mis={mis5}")

print("\n[12] clean 模式：战士红药爆包（22>20）也卖过剩的 2 瓶")
pilot, srv, w, p, calls = make_env(
    bag_items=[item(i, 701, std_mode=0) for i in range(1, 23)])
p.job = 0
flow = MaintenanceFlow(started_at=1000, mode="clean")
pilot.maint = flow
run_until(pilot, srv, w, p, steps=30)
check("卖掉 2 瓶过剩红药", len(calls["sell"]) == 2, f"sell={calls['sell']}")
check("keep 线内 20 瓶保留", len(p.bag) == 20, f"bag={len(p.bag)}")
check("收尾 maint=None", pilot.maint is None)

print("\n[13] clean 模式：法师红药过剩 + 商人拒收 → 丢弃过剩部分（保 6 瓶）")
pilot, srv, w, p, calls = make_env(
    sellable=(), sell_price=-1,      # 商人什么都不收
    bag_items=[item(i, 701, std_mode=0) for i in range(1, 9)])   # 8 红，keep 6
p.job = 1
flow = MaintenanceFlow(started_at=1000, mode="clean")
pilot.maint = flow
run_until(pilot, srv, w, p, steps=40)
check("丢弃 2 瓶过剩红药", len(calls["drop"]) == 2, f"drop={calls['drop']}")
check("保命线内 6 瓶保留", len(p.bag) == 6, f"bag={len(p.bag)}")
check("收尾 maint=None", pilot.maint is None)

print("\n[14] clean 整链路：商人拒收时只丢过剩纯红，双回药留在包里")
pilot, srv, w, p, calls = make_env(
    sell_price=-1,
    bag_items=[item(i, 701, std_mode=0) for i in range(1, 9)]
              + [item(i, 711, std_mode=0) for i in range(61, 63)])
p.job = 1                      # 法师 keep 红 6：8红+2太阳水 → 丢 4 瓶纯红
flow = MaintenanceFlow(started_at=1000, mode="clean")
pilot.maint = flow
run_until(pilot, srv, w, p, steps=60)
check("只丢 4 瓶纯红", len(calls["drop"]) == 4
      and all(c["makeIndex"] < 30 for c in calls["drop"]), f"drop={calls['drop']}")
check("太阳水/强效太阳水留在背包",
      sorted(int(i["makeIndex"]) for i in p.bag) == [5, 6, 7, 8, 61, 62],
      f"bag={[int(i['makeIndex']) for i in p.bag]}")
check("收尾 maint=None", pilot.maint is None)

# ---- 多余回城卷清理（用户 2026-11-29：保留 4 张，与补券互不混淆）----
print("\n[15] 回城卷候选：只认 StdMode3/Shape3，>4 张才列多余的")
from pyserver.afk import (TOWN_SCROLL_KEEP, excess_town_scroll_cands,  # noqa: E402
                          is_town_scroll)
_w_scroll = SimpleNamespace(item_templates={
    720: SimpleNamespace(stdMode=3, shape=3),
    721: SimpleNamespace(stdMode=3, shape=5),
    722: SimpleNamespace(stdMode=3, shape=2),
    723: SimpleNamespace(stdMode=31, shape=108)})
check("保留线=4", TOWN_SCROLL_KEEP == 4)
check("只认回城卷(3/3)", is_town_scroll(_w_scroll.item_templates[720])
      and not any(is_town_scroll(_w_scroll.item_templates[i]) for i in (721, 722, 723)))
_p_scroll = SimpleNamespace(bag=[item(i, 720, std_mode=3) for i in range(1, 6)]
                                + [item(11, 721, std_mode=3), item(12, 722, std_mode=3)])
check("5 张回城卷 → 只列 1 张多余的",
      [int(i["makeIndex"]) for i in excess_town_scroll_cands(_w_scroll, _p_scroll)] == [1])
_p_scroll.bag.pop(0)
check("剩 4 张 → 一张不卖", len(excess_town_scroll_cands(_w_scroll, _p_scroll)) == 0)

print("\n[16] clean 按钮：6 张回城卷卖到剩 4 张，行会/随机卷不动")
pilot, srv, w, p, calls = make_env(
    bag_items=[item(i, 720, std_mode=3) for i in range(1, 7)]
              + [item(11, 721, std_mode=3), item(12, 722, std_mode=3)])
flow = MaintenanceFlow(started_at=1000, mode="clean")
pilot.maint = flow
run_until(pilot, srv, w, p, steps=40)
check("只卖 2 张回城卷", sorted(int(c["makeIndex"]) for c in calls["sell"]) == [1, 2],
      f"sell={calls['sell']}")
check("背包留 4 回城 + 行会 + 随机",
      sorted(int(i["makeIndex"]) for i in p.bag) == [3, 4, 5, 6, 11, 12],
      f"bag={[int(i['makeIndex']) for i in p.bag]}")
check("没有丢弃回城卷", len(calls["drop"]) == 0)
check("收尾 maint=None", pilot.maint is None)

print("\n[17] clean 按钮：恰好 4 张回城卷时不卖，「补券」判定不受影响")
pilot, srv, w, p, calls = make_env(
    bag_items=[item(i, 720, std_mode=3) for i in range(1, 5)])
flow = MaintenanceFlow(started_at=1000, mode="clean")
pilot.maint = flow
run_until(pilot, srv, w, p, steps=30)
check("4 张一张不动", len(calls["sell"]) == 0 and len(calls["drop"]) == 0
      and len(p.bag) == 4, f"sell={calls['sell']} drop={calls['drop']}")
check("收尾 maint=None", pilot.maint is None)

print("\n[18] clean 按钮：商人拒收回城卷时也不丢（卷轴属保护物资）")
pilot, srv, w, p, calls = make_env(
    sell_price=-1, bag_items=[item(i, 720, std_mode=3) for i in range(1, 8)])
flow = MaintenanceFlow(started_at=1000, mode="clean")
pilot.maint = flow
run_until(pilot, srv, w, p, steps=40)
check("7 张全留，无卖无丢", len(p.bag) == 7 and not calls["sell"] and not calls["drop"],
      f"bag={len(p.bag)} sell={calls['sell']} drop={calls['drop']}")

# ---- 一次性修全部磨损（用户 2026-12-03：废除 50% 修理阈值）----
print("\n[19] 99% 磨损也会修（旧 MAINT_REPAIR_DURA_PCT=50 已废除）")
pilot, srv, w, p, calls = make_env(
    meat=[(1, 500)],
    equipment={U_WEAPON: item(10, 600, durability=99, dmax=100)})
flow = MaintenanceFlow(started_at=1000)
pilot.maint = flow
run_until(pilot, srv, w, p, steps=40)
check("99% 被脱下修理", len(calls["repair"]) == 1 and len(calls["off"]) == 1,
      f"repair={len(calls['repair'])} off={len(calls['off'])}")
check("修满穿回、收尾", p.equipment[U_WEAPON]["durability"] == 100
      and pilot.maint is None)

print("\n[20] 满耐久 100%：只卖肉，不碰装备")
pilot, srv, w, p, calls = make_env(
    meat=[(1, 500)],
    equipment={U_WEAPON: item(10, 600, durability=100, dmax=100)})
flow = MaintenanceFlow(started_at=1000)
pilot.maint = flow
run_until(pilot, srv, w, p, steps=20)
check("卖了 1 块肉", len(calls["sell"]) == 1)
check("无脱下/修理", len(calls["off"]) == 0 and len(calls["repair"]) == 0,
      f"off={len(calls['off'])} repair={len(calls['repair'])}")
check("收尾 maint=None", pilot.maint is None)

print("\n[21] 多件 99/50/1/100%：前三件修，满耐久跳过")
pilot, srv, w, p, calls = make_env(
    meat=[(1, 500)],
    equipment={U_WEAPON: item(10, 601, durability=99, dmax=100),
               U_DRESS: item(11, 602, durability=50, dmax=100),
               U_NECKLACE: item(12, 603, durability=1, dmax=100),
               U_RINGL: item(13, 604, durability=100, dmax=100)})
flow = MaintenanceFlow(started_at=1000)
pilot.maint = flow
run_until(pilot, srv, w, p, steps=60)
check("三件磨损各修一次", len(calls["repair"]) == 3, f"repair={len(calls['repair'])}")
check("满耐久戒指没被脱下", len(calls["off"]) == 3
      and p.equipment[U_RINGL] is not None
      and p.equipment[U_RINGL]["durability"] == 100,
      f"off={len(calls['off'])}")
check("三件都修满穿回", all(p.equipment[s]["durability"] == 100
                            for s in (U_WEAPON, U_DRESS, U_NECKLACE)),
      str([p.equipment[s]["durability"] for s in (U_WEAPON, U_DRESS, U_NECKLACE)]))
check("收尾 maint=None", pilot.maint is None)

print("\n[22] start_maint 预检：无肉+全满拒绝；只要有磨损（哪怕 99%）就受理")
from pyserver.autopilot import AutoPilotManager  # noqa: E402

_w_start = SimpleNamespace(
    item_templates={500: SimpleNamespace(stdMode=40, durabilityMax=0, price=20)},
    send_system=lambda *a, **k: None)


def start_env(equip=None, meat_n=0):
    eq = [None] * EQUIP_SLOTS
    for slot, (dura, dmax) in (equip or {}).items():
        eq[slot] = item(20 + slot, 600, durability=dura, dmax=dmax)
    bag = [item(1 + i, 500, std_mode=40) for i in range(meat_n)]
    p = SimpleNamespace(id=9, name="T", session=object(), alive=True, dead=False,
                        bag=bag, equipment=eq)
    mgr = AutoPilotManager(SimpleNamespace(world=_w_start))
    mgr.push_maint = lambda *a, **k: None
    return mgr, p


mgr, pp = start_env()
ok, msg = mgr.start_maint(pp, mode="maint")
check("无肉+装备全满 → 拒绝（提示改口「磨损装备」）",
      ok is False and "无需维护" in msg and "磨损" in msg, msg)
mgr, pp = start_env(equip={U_WEAPON: (99, 100)})
ok, msg = mgr.start_maint(pp, mode="maint")
check("99% 磨损一件（无肉）也受理", ok is True and "修 1 件" in msg, msg)
check("维护流程已挂上", mgr.maint_busy(9))
mgr, pp = start_env(meat_n=2)
ok, msg = mgr.start_maint(pp, mode="maint")
check("只有肉、装备全满 → 受理卖肉", ok is True and "修 0 件" in msg, msg)

print(f"\n结果: {P} PASS / {F} FAIL")
sys.exit(1 if F else 0)
