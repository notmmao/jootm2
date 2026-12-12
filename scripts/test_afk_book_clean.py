#!/usr/bin/env python3
"""缺陷 #11：技能书清包三档规则回归（docs/BAG-CLEAN-BOOK-PLAN.md，2026-12-09 拍板）。

覆盖：一档（陈家铺子 7 本）全清、二档（流浪学者独有 15 本）留一 /
仓库有同名全清、三档全留、StdMode41 不动；在线「清理背包」链路与
离线补给修理扫描排除。判据全部走两份 NPC 货架 goods 的 index。

    D:/Python310/python.exe scripts/test_afk_book_clean.py
"""
from __future__ import annotations

import dataclasses
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver.afk import (OfflinePilot, book_scholar_idx,  # noqa: E402
                          book_scholar_only_idx, book_store_idx, book_tier,
                          may_sell_book)
from pyserver.autopilot import MaintenanceFlow  # noqa: E402
from pyserver.config import load  # noqa: E402
from pyserver.db import Database  # noqa: E402
from pyserver.service import GameService  # noqa: E402

P = F = 0


def check(name, cond, detail=""):
    global P, F
    ok = bool(cond)
    P += ok
    F += not ok
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))


STORE_NAMES = ["火球术", "治愈术", "基本剑术", "精神力战法", "大火球",
               "攻杀剑术", "施毒术"]
SCHOLAR_ONLY_NAMES = ["抗拒火环", "地狱火", "雷电术", "疾光电影", "灵魂火符",
                      "幽灵盾", "神圣战甲术", "刺杀剑术", "召唤骷髅", "隐身术",
                      "集体隐身术", "诱惑之光", "瞬息移动", "火墙", "爆裂火焰"]
OTHER_NAMES = ["困魔咒", "地狱雷光", "半月弯刀", "烈火剑法", "魔法盾"]

STORE_IDX = [14, 15, 16, 19, 27, 28, 29]
SCHOLAR_ONLY_IDX = [89, 90, 91, 92, 93, 94, 95, 105, 150, 151,
                    152, 153, 154, 155, 156]


def book(mi, idx, name, std_mode=4, dura=100):
    return {"makeIndex": mi, "index": idx, "name": name,
            "durability": dura, "durabilityMax": 100}


def make_world():
    """两份货架都做成 NPC 桩，goods 返回 index 行（与真实 world.goods 同形）。"""
    templates: dict[int, SimpleNamespace] = {}
    for i, name in enumerate(STORE_NAMES):
        templates[STORE_IDX[i]] = SimpleNamespace(index=STORE_IDX[i], name=name,
                                                  stdMode=4, price=1000)
    for i, name in enumerate(SCHOLAR_ONLY_NAMES):
        templates[SCHOLAR_ONLY_IDX[i]] = SimpleNamespace(
            index=SCHOLAR_ONLY_IDX[i], name=name, stdMode=4, price=3000)
    for i, name in enumerate(OTHER_NAMES):
        idx = 300 + i
        templates[idx] = SimpleNamespace(index=idx, name=name, stdMode=4,
                                         price=6000)
    templates[41] = SimpleNamespace(index=41, name="命运之书", stdMode=41,
                                    price=10000)

    store_npc = SimpleNamespace(id=1, script_name="5Bbo-陈家铺子老板",
                                merchant=True)
    scholar_npc = SimpleNamespace(id=2, script_name="5Ybo-流浪学者",
                                  merchant=True)

    def goods(npc):
        idxs = STORE_IDX if npc is store_npc else (
            STORE_IDX + SCHOLAR_ONLY_IDX if npc is scholar_npc else [])
        return [{"index": i, "name": templates[i].name, "price": 100,
                 "stock": 1} for i in idxs]

    w = SimpleNamespace(npcs={1: store_npc, 2: scholar_npc},
                        goods=goods, item_templates=templates,
                        send_system=lambda *a, **k: None)
    return w, store_npc, scholar_npc


def make_online_env(w, shop_npc, bag, storage=None):
    """在线「清理背包」最小桩：只提供卖货相关接口。"""
    p_map = SimpleNamespace(name="0", height=100)
    shop_npc.map, shop_npc.x, shop_npc.y, shop_npc.name = p_map, 8, 8, "商人"
    npcs = dict(w.npcs)
    npcs[shop_npc.id] = shop_npc
    w.npcs = npcs
    w.npcs_by_map = {"0": [shop_npc]}
    w.npc = lambda nid: shop_npc if nid == shop_npc.id else None

    sold = []

    def sell(session, msg):
        mi = int(msg["makeIndex"])
        sold.append(mi)
        found = next((x for x in bag if int(x["makeIndex"]) == mi), None)
        if found is not None:
            bag.remove(found)

    srv = SimpleNamespace(world=w,
                          _sell_price=lambda npc, t, it=None: 100,
                          _sell_item=sell)
    p = SimpleNamespace(bag=bag, storage=storage or [], x=8, y=8, map=p_map,
                        session=object(), skills=set(), job=0, id=1, name="T",
                        equipment=[None] * 16,
                        bag_item=lambda mi: next(
                            (x for x in bag if int(x["makeIndex"]) == mi), None))
    drv = SimpleNamespace(maint=None, last_progress_at=0,
                          set_status=lambda *a, **k: None, player_id=1,
                          manager=SimpleNamespace(drop_maint=lambda *a, **k: None))
    return srv, p, drv, sold


def run_clean(srv, w, p, drv):
    flow = MaintenanceFlow(started_at=1000, mode="clean")
    drv.maint = flow
    for step in range(80):
        if drv.maint is None:
            break
        flow.tick(drv, srv, w, p, 1000 + step * 700)


def main():
    print("[1] 货架与三档分类（goods index 判据）")
    w, _, _ = make_world()
    check("陈家铺子货架 7 本", len(book_store_idx(w)) == 7,
          str(sorted(book_store_idx(w))))
    check("流浪学者货架 22 本（含一档 7 本）", len(book_scholar_idx(w)) == 22)
    check("二档独有 15 本", len(book_scholar_only_idx(w)) == 15,
          str(sorted(book_scholar_only_idx(w))))
    check("火球术 = 一档", book_tier(w, w.item_templates[14]) == 1)
    check("幽灵盾 = 二档", book_tier(w, w.item_templates[94]) == 2)
    check("神圣战甲术 = 二档", book_tier(w, w.item_templates[95]) == 2)
    check("困魔咒 = 三档", book_tier(w, w.item_templates[300]) == 3)
    check("命运之书(41) = 三档", book_tier(w, w.item_templates[41]) == 3)

    print("\n[2] may_sell_book 三档处置")
    p1 = SimpleNamespace(bag=[book(1, 14, "火球术")], storage=[])
    check("一档仅 1 本也全清（旧实现留 1）",
          may_sell_book(w, p1, w.item_templates[14]) is True)
    p1.bag.append(book(2, 14, "火球术"))
    check("一档 2 本全可卖", all(
        may_sell_book(w, SimpleNamespace(bag=[book(i, 14, "火球术")], storage=[]),
                      w.item_templates[14]) for i in (1, 2)))
    p2 = SimpleNamespace(bag=[book(3, 94, "幽灵盾")], storage=[])
    check("二档 1 本保留", may_sell_book(w, p2, w.item_templates[94]) is False)
    p2.bag.append(book(4, 94, "幽灵盾"))
    check("二档 2 本可卖", may_sell_book(w, p2, w.item_templates[94]) is True)
    p2s = SimpleNamespace(bag=[book(3, 94, "幽灵盾")],
                          storage=[book(9, 94, "幽灵盾")])
    check("二档仓库有同名 → 背包 1 本也全清",
          may_sell_book(w, p2s, w.item_templates[94]) is True)
    p3 = SimpleNamespace(bag=[book(5, 300, "困魔咒")] * 3, storage=[])
    check("三档 3 本全留", may_sell_book(w, p3, w.item_templates[300]) is False)
    p4 = SimpleNamespace(bag=[book(6, 41, "命运之书")] * 3, storage=[])
    check("StdMode41 全留", may_sell_book(w, p4, w.item_templates[41]) is False)

    print("\n[3] 在线「清理背包」链路")
    w, _, shop = make_world()
    bag = [book(1, 14, "火球术"), book(2, 14, "火球术"),
           book(3, 94, "幽灵盾"), book(4, 94, "幽灵盾"),
           book(5, 94, "幽灵盾"), book(6, 300, "困魔咒"),
           book(7, 41, "命运之书")]
    srv, p, drv, sold = make_online_env(w, shop, bag)
    run_clean(srv, w, p, drv)
    check("一档 2 本火球全卖", sorted(sold)[:2] == [1, 2], str(sold))
    check("二档 3 本幽灵盾卖 2 留 1",
          sorted(x for x in sold if x in (3, 4, 5)) in ([3, 4], [3, 5], [4, 5]),
          str(sold))
    check("三档/命运之书不动",
          all(m not in sold for m in (6, 7)), str(sold))
    check("流程正常收尾", drv.maint is None)

    w, _, shop = make_world()
    bag = [book(1, 93, "灵魂火符"), book(2, 93, "灵魂火符")]
    storage = [book(9, 93, "灵魂火符")]
    srv, p, drv, sold = make_online_env(w, shop, bag, storage)
    run_clean(srv, w, p, drv)
    check("在线二档仓库有同名 → 背包 2 本全卖", sorted(sold) == [1, 2], str(sold))

    print("\n[4] 离线补给修理扫描排除技能书")
    w, _, _ = make_world()
    class _RepairPilot(OfflinePilot):
        # slots dataclass 不能给实例挂方法，用子类覆盖探针依赖
        def _supply_unbind_candidate(self, w, p):
            return None

        def _supply_repair_npc(self, srv, w, p, item=None, item_tpl=None):
            return SimpleNamespace(id=99)

    pilot = _RepairPilot.__new__(_RepairPilot)
    pilot.supply_repaired, pilot.supply_unbound = set(), set()
    pilot.supply_unsellable = set()
    srv = SimpleNamespace(config=SimpleNamespace(
        afk_supply_enabled=1, afk_supply_repair=1, afk_supply_unbind=0))
    p = SimpleNamespace(bag=[book(1, 14, "火球术", dura=1),
                             book(2, 41, "命运之书", dura=1)])
    check("低耐久技能书不进修理扫描",
          pilot._supply_maintain(srv, w, p, 1000) is False)

    print("\n[5] 真实货架数据（content policy 下仍为 7/22/15）")
    cfg = load()
    db = Database(Path(tempfile.mkdtemp()) / "book-clean-test.db")
    db.seed_game_data(cfg.mud2_dir)
    w_real = GameService(cfg, db).world
    a, b = book_store_idx(w_real), book_scholar_only_idx(w_real)
    check("真实陈家铺子货架 7 本", len(a) == 7, str(sorted(a)))
    check("真实流浪学者独有 15 本", len(b) == 15, str(sorted(b)))
    check("真实火球术一档全清",
          may_sell_book(w_real, SimpleNamespace(
              bag=[book(1, 14, "火球术")], storage=[]),
              w_real.item_templates[14]) is True)

    print(f"\n结果: {P} PASS / {F} FAIL")
    sys.exit(1 if F else 0)


if __name__ == "__main__":
    main()
