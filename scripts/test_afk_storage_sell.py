"""离线仓库管理回归（docs/AFK-STORAGE-PLAN.md，2026-12-11）。

覆盖：只读查看（仓库/背包/装备估价）、高级功能门禁、在线/修炼中拒绝
卖出、取物+真实卖出+item_sell 日志、背包来源、保护类提醒确认、逐件隔离。
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.test_afk_supply import (FakeSession, clear_threats, login,  # noqa: E402
                                     make_offline, make_service, place)
from pyserver.afk import NullSession  # noqa: E402

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name} {detail}")


def make_item(w, name: str, mi: int, dura=None, dumax=None):
    t = w.item_template_by_name(name)
    assert t is not None, f"模板不存在：{name}"
    return {"index": t.index, "makeIndex": mi,
            "durability": dura if dura is not None else t.duraMax,
            "durabilityMax": dumax if dumax is not None else t.duraMax,
            "slot": -1}


def main() -> int:
    cfg, db, _dbp, srv = make_service()
    w = srv.world
    # 建账号+角色并拉到高级功能门槛之上
    sess = FakeSession()
    reg = FakeSession()
    srv.on_message(reg, json.dumps({"type": "register", "username": "seller",
                                    "password": "test12345"}, ensure_ascii=False))
    for msg in ({"type": "login", "username": "seller", "password": "test12345"},
                {"type": "createCharacter", "name": "仓管家", "sex": 0,
                 "hair": 1, "job": 0},
                {"type": "enterGame", "name": "仓管家"},
                {"type": "noticeOk", "name": "仓管家"}):
        srv.on_message(sess, json.dumps(msg, ensure_ascii=False))
    p = srv.find_by_session(sess)
    assert p is not None, "登录失败"
    acct = db.find_account("seller")
    assert acct is not None, "账号创建失败"
    p.level = 40
    p.exp = 0
    # 放在盟重 3（有仓库 NPC + 商店 NPC），清场保证走位不被怪打断
    place(srv, p, 330, 330, "3")
    clear_threats(srv, p)
    srv.persist(p)

    w2 = srv.world
    # 找本图有 @storage 的 NPC 与肯收购金创药的 NPC，准备物品
    from pyserver.afk import npc_can_store
    store_npc = next((n for n in w2.npcs_by_map.get("3", ())
                      if getattr(n, "merchant", False) and npc_can_store(n)), None)
    assert store_npc is not None, "盟重 3 没有仓库 NPC"

    gold_t = w2.item_template_by_name("金创药(小量)")
    assert gold_t is not None
    buyer = None
    for n in w2.npcs_by_map.get("3", ()):
        if getattr(n, "merchant", False) and int(srv._sell_price(n, gold_t, None)) > 0:
            buyer = n
            break
    assert buyer is not None, "盟重 3 没有收金创药的商店"

    # 造物品：仓库 2 件可卖药、背包 1 件可卖药、1 件稀有装备（保护类）
    it_store1 = make_item(w2, "金创药(小量)", 900001)
    it_store2 = make_item(w2, "金创药(小量)", 900002)
    it_bag = make_item(w2, "金创药(小量)", 900003)
    p.storage.extend([it_store1, it_store2])
    p.bag.append(it_bag)
    # 保护类：全服货架无售的装备模板（取一个 index 不在 goods_shelf_idx 的装备）
    from pyserver.afk import goods_shelf_idx, is_equip_tpl
    shelf = goods_shelf_idx(w2)
    rare_t = next((t for t in w2.item_templates.values()
                   if is_equip_tpl(t) and int(t.index) not in shelf), None)
    it_rare = None
    if rare_t is not None:
        it_rare = make_item(w2, rare_t.name, 900004)
        p.bag.append(it_rare)
    srv.persist(p)
    # 退出世界（模拟完全离线）
    srv.on_disconnect(sess)

    dash = srv.afk_dash
    rec = next(c for c in db.list_characters(acct.id) if c["name"] == "仓管家")
    cid = rec["id"]

    print("=== 1. 只读查看 ===")
    v = dash.storage_view(acct, cid)
    check("查看成功", v.get("ok") is True, v)
    check("仓库含 2 件", len(v.get("storage", [])) == 2, v.get("storage"))
    check("仓库物品有估价字段", all("sellPrice" in x for x in v.get("storage", [])))
    check("背包含新加物品", any(x["makeIndex"] == 900003 for x in v.get("bag", [])))
    check("装备栏 13 槽", len(v.get("equipment", [])) == 13)

    print("=== 2. 门禁 ===")
    # 在线时卖出被拒：重新登录
    sess2 = FakeSession()
    for msg in ({"type": "login", "username": "seller", "password": "test12345"},
                {"type": "enterGame", "name": "仓管家"},
                {"type": "noticeOk", "name": "仓管家"}):
        srv.on_message(sess2, json.dumps(msg, ensure_ascii=False))
    r = dash.storage_sell(acct, cid, [{"source": "storage", "makeIndex": 900001}])
    check("在线时拒绝卖出", r.get("ok") is False and "在线" in str(r.get("error", "")), r)
    srv.on_disconnect(sess2)
    # 修炼中拒绝
    sess3 = FakeSession()
    for msg in ({"type": "login", "username": "seller", "password": "test12345"},
                {"type": "enterGame", "name": "仓管家"},
                {"type": "noticeOk", "name": "仓管家"}):
        srv.on_message(sess3, json.dumps(msg, ensure_ascii=False))
    p3 = srv.find_by_session(sess3)
    make_offline(srv, p3, minutes=30)
    r = dash.storage_sell(acct, cid, [{"source": "storage", "makeIndex": 900001}])
    check("修炼中拒绝卖出", r.get("ok") is False and "修炼" in str(r.get("error", "")), r)
    # 清掉修炼代理，恢复完全离线
    srv.afk._pilots.clear()
    srv.world.remove_player(p3)

    print("=== 3. 保护类提醒 ===")
    if it_rare is not None:
        r = dash.storage_sell(acct, cid, [{"source": "bag", "makeIndex": 900004}])
        check("保护类未确认时拒绝并要确认",
              r.get("ok") is False and r.get("needConfirm") is True, r)
        r2 = dash.storage_sell(acct, cid, [{"source": "bag", "makeIndex": 900004}],
                               confirm_protected=True)
        check("确认后允许卖出保护类", r2.get("ok") is True, r2)

    print("=== 4. 真实取物+卖出 ===")
    gold_before = rec["gold"]
    r = dash.storage_sell(acct, cid, [
        {"source": "storage", "makeIndex": 900001},
        {"source": "bag", "makeIndex": 900003},
    ])
    check("卖出执行成功", r.get("ok") is True, r)
    check("两件都成交", r.get("sold") == 2, r)
    check("金币增加", r.get("gold", 0) > gold_before, (gold_before, r.get("gold")))
    rec2 = next(c for c in db.list_characters(acct.id) if c["id"] == cid)
    check("仓库件已移除", all(x.get("makeIndex") != 900001 for x in rec2["storage"]))
    check("背包件已移除", all(x.get("makeIndex") != 900003 for x in rec2["items"]))
    check("未勾选的仓库件仍在", any(x.get("makeIndex") == 900002 for x in rec2["storage"]))
    check("角色已退场", srv.world.player("仓管家") is None)

    # 日志：item_sell 事件
    logdir = Path(cfg.afk_log_dir)
    logs = list(logdir.glob("*仓管家*.jsonl")) if logdir.exists() else []
    sells = []
    for lf in logs:
        for line in lf.read_text(encoding="utf-8").splitlines():
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get("kind") == "item_sell":
                sells.append(d)
    check("item_sell 日志有记录", len(sells) >= 2, sells)

    print("=== 5. 存入仓库（背包→仓库，需求 2026-12-13）===")
    # 重新登录塞 3 件背包物（含 1 件已装备，应被剔除），再完全离线
    sess4 = FakeSession()
    for msg in ({"type": "login", "username": "seller", "password": "test12345"},
                {"type": "enterGame", "name": "仓管家"},
                {"type": "noticeOk", "name": "仓管家"}):
        srv.on_message(sess4, json.dumps(msg, ensure_ascii=False))
    p4 = srv.find_by_session(sess4)
    assert p4 is not None, "重登失败"
    it_bag5 = make_item(w2, "金创药(小量)", 900005)
    it_bag6 = make_item(w2, "金创药(小量)", 900006)
    it_equip = make_item(w2, "木剑", 900007)   # 武器 stdMode 匹配 U_WEAPON 槽
    p4.bag.extend([it_bag5, it_bag6])
    p4.equipment[1] = it_equip   # 真正走装备槽（persist 后 items 带 slot=1）
    srv.persist(p4)
    srv.on_disconnect(sess4)
    # 在线拒绝
    sess5 = FakeSession()
    for msg in ({"type": "login", "username": "seller", "password": "test12345"},
                {"type": "enterGame", "name": "仓管家"},
                {"type": "noticeOk", "name": "仓管家"}):
        srv.on_message(sess5, json.dumps(msg, ensure_ascii=False))
    r = dash.storage_put(acct, cid, [{"source": "bag", "makeIndex": 900005}])
    check("在线时拒绝存入", r.get("ok") is False and "在线" in str(r.get("error", "")), r)
    srv.on_disconnect(sess5)
    # 完全离线执行存入：混入仓库来源与非法项，应只处理背包件
    r = dash.storage_put(acct, cid, [
        {"source": "bag", "makeIndex": 900005},
        {"source": "bag", "makeIndex": 900006},
        {"source": "bag", "makeIndex": 900007},   # 已装备 → 剔除
        {"source": "storage", "makeIndex": 900002},  # 非背包来源 → 剔除
    ])
    check("存入执行成功", r.get("ok") is True, r)
    check("两件存入", r.get("stored") == 2, r)
    check("已装备件未存入", all(x.get("makeIndex") != 900007
                          for x in (r.get("results") or [])), r)
    rec3 = next(c for c in db.list_characters(acct.id) if c["id"] == cid)
    store_mis = [int(x.get("makeIndex", 0)) for x in rec3["storage"]]
    check("仓库新增两件", 900005 in store_mis and 900006 in store_mis, store_mis)
    check("背包件已移除", all(x.get("makeIndex") not in (900005, 900006)
                         for x in rec3["items"] if int(x.get("slot", -1)) < 0),
          [x.get("makeIndex") for x in rec3["items"]])
    check("未勾选仓库件仍在", 900002 in store_mis, store_mis)
    check("存后角色已退场", srv.world.player("仓管家") is None)
    puts = []
    for lf in (logdir.glob("*仓管家*.jsonl") if logdir.exists() else []):
        for line in lf.read_text(encoding="utf-8").splitlines():
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get("kind") == "storage_put":
                puts.append(d)
    check("storage_put 日志有记录", len(puts) >= 2, puts)

    print(f"\n结果: PASS {PASS} / FAIL {FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
