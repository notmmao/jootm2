#!/usr/bin/env python3
"""面对面交易 + 组队协议的服务端离线回归（纯标准库）。

对齐原版：
- 交易 ObjBase.pas:13918 ServerGetDealTry（同图/面对/距离）→ StartDeal 开窗
  → :14241 SM_DEALSUCCESS；取消 BrokeDeal/ResetDeal 退还（:13942/13967）。
- 组队 EnterGroup/LeaveGroup（:6073-6084）邀请须确认，群聊 SM_GROUPMESSAGE
  （:2325-2327），经验 GainExp（:3632-3653）。

用法：
    python scripts/test_trade_party.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver.config import load  # noqa: E402
from pyserver.db import Database  # noqa: E402
from pyserver.service import GameService  # noqa: E402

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

    def drain(self) -> None:
        self.messages.clear()

    def close(self) -> None:
        pass

    def has(self, typ: str) -> bool:
        return any(m.get("type") == typ for m in self.messages)

    def of(self, typ: str) -> dict | None:
        return next((m for m in self.messages if m.get("type") == typ), None)


def make_player(service, tag: str, job: int = 0) -> tuple[object, Session]:
    sess = Session()
    name = "TP" + tag + str(int(time.time() * 1000) % 1000000)
    for msg in ({"type": "register", "username": name, "password": "test12345"},
                {"type": "login", "username": name, "password": "test12345"},
                {"type": "createCharacter", "name": name, "sex": 0,
                 "hair": 1, "job": job},
                {"type": "enterGame", "name": name},
                {"type": "noticeOk", "name": name}):
        service.on_message(sess, json.dumps(msg, ensure_ascii=False))
    p = service.find_by_session(sess)
    assert p is not None, "登录链路失败"
    return p, sess


def build():
    cfg = load()
    db_path = ROOT / "data" / "jootm2-tradeparty-test.db"
    for suffix in ("", "-wal", "-shm"):
        f = Path(str(db_path) + suffix)
        if f.exists():
            f.unlink()
    db = Database(db_path)
    db.seed_game_data(cfg.mud2_dir)
    return GameService(cfg, db)


def nearby(p, q) -> None:
    """面对面相邻一格（原版 GetFrontCret 互指）：q 在 p 正东，p.dir=2(东)、q.dir=6(西)。"""
    q.map = p.map
    q.x, q.y = p.x + 1, p.y
    q.dir = 6
    p.dir = 2


def main() -> None:
    service = build()
    w = service.world
    h = service._handlers
    p, s1 = make_player(service, "a")
    q, s2 = make_player(service, "b")
    nearby(p, q)

    print("\n[1] 组队邀请须确认，未确认不结队")
    s1.drain(); s2.drain()
    h["partyInvite"](s1, {"type": "partyInvite", "name": q.name})
    check("对方收到 partyInvite", s2.has("partyInvite"))
    check("邀请人收到系统提示", s1.has("systemMessage"))
    check("未确认前无队伍", w.party_of(p.id) is None and w.party_of(q.id) is None)

    print("\n[2] 接受后结队，双方收到 partyInfo（含血量）")
    h["partyAccept"](s2, {"type": "partyAccept"})
    party = w.party_of(p.id)
    check("双方同队", party is not None and w.party_of(q.id) is party)
    check("双方收到 partyInfo", s1.has("partyInfo") and s2.has("partyInfo"))
    info = s1.of("partyInfo")
    check("partyInfo 含 2 名成员+血量字段",
          info is not None and len(info["members"]) == 2
          and all("hp" in m and "maxHp" in m for m in info["members"]))

    print("\n[2b] 同队玩家之间 PvP 无效（原版 HAM_GROUP）")
    p.x, p.y = 10, 10
    q.x, q.y = 11, 10
    p.attack_mode = 1            # 全体攻击模式也不能伤队友
    hp_q = q.hp
    s1.drain()
    h["attack"](s1, {"type": "attack", "targetId": q.id})
    check("同队普通攻击不出伤害", q.hp == hp_q)
    check("提示不能攻击队友",
          any("队友" in m.get("text", "") for m in s1.messages))

    print("\n[3] 队伍聊天群发")
    s1.drain(); s2.drain()
    h["partyChat"](s1, {"type": "partyChat", "text": "下墓"})
    check("队友收到 partyChat", s2.has("partyChat")
          and s2.of("partyChat")["text"] == "下墓")

    print("\n[4] 拒绝邀请不结队")
    h["partyLeave"](s2, {"type": "partyLeave"})
    check("退队成功", w.party_of(p.id) is None and w.party_of(q.id) is None)
    s1.drain(); s2.drain()
    h["partyInvite"](s1, {"type": "partyInvite", "name": q.name})
    h["partyReject"](s2, {"type": "partyReject"})
    check("拒绝后无队伍", w.party_of(p.id) is None)
    check("邀请人收到拒绝提示",
          any("拒绝" in m.get("text", "") for m in s1.messages))

    print("\n[4b] 断线保队（本服定制 2026-12-10，替代原版 Finalize 退队）")
    # 用一次性角色对，别动 p/q——后续交易用例还依赖它们的会话在场。
    a1, sa1 = make_player(service, "e")
    b1, sb1 = make_player(service, "f")
    nearby(a1, b1)
    h["partyInvite"](sa1, {"type": "partyInvite", "name": b1.name})
    h["partyAccept"](sb1, {"type": "partyAccept"})
    party = w.party_of(a1.id)
    check("结队", party is not None and w.party_of(b1.id) is party)
    sa1.drain(); sb1.drain()
    b_id_old = b1.id
    service.on_disconnect(sb1)          # B 断线（不走 AFK 接管：无计划）
    check("断线后队伍保留（不再自动退队）", w.party_of(a1.id) is party)
    check("断线者旧 id 仍在 member_ids（以名字为稳定键）",
          b_id_old in party.member_ids and b1.name in party.names)
    w.broadcast_party_info(party)       # tick_extra 等价刷新
    info = sa1.of("partyInfo")
    mb = next((m for m in info["members"] if m["name"] == b1.name), None)
    check("队友面板显示 [离线] 占位（online=False）",
          mb is not None and mb["online"] is False)
    sa1.drain()
    sb2 = Session()                     # B 重连 → 新 session、新运行时 id
    for msg in ({"type": "login", "username": b1.name, "password": "test12345"},
                {"type": "enterGame", "name": b1.name},
                {"type": "noticeOk", "name": b1.name}):
        service.on_message(sb2, json.dumps(msg, ensure_ascii=False))
    b2 = service.find_by_session(sb2)
    check("重连成功且 id 更换", b2 is not None and b2.id != b_id_old)
    check("按名字重绑归队（同队对象）", w.party_of(b2.id) is party)
    check("旧 id 已从索引与 member_ids 摘除",
          b_id_old not in party.member_ids and b_id_old not in w.parties
          and party.member_ids.count(b2.id) == 1)
    w.broadcast_party_info(party)
    info = sa1.of("partyInfo")
    mb = next((m for m in info["members"] if m["name"] == b1.name), None)
    check("队友面板恢复在线血条", mb is not None and mb["online"] is True
          and mb["id"] == b2.id)
    check("自己拿到 partyInfo", sb2.has("partyInfo"))
    check("重绑有系统提示",
          any("重新加入" in m.get("text", "") for m in sb2.messages))
    # 显式退队仍是真退队
    h["partyLeave"](sb2, {"type": "partyLeave"})
    check("显式退队照常解散", w.party_of(a1.id) is None
          and party.member_ids == [] and party.names == [])

    print("\n[4c] 队长断线不解散，重新上线仍为队长")
    h["partyInvite"](sa1, {"type": "partyInvite", "name": b2.name})
    h["partyAccept"](sb2, {"type": "partyAccept"})
    party2 = w.party_of(a1.id)
    check("结队（a1 为队长）", party2 is not None
          and party2.leader_id() == a1.id)
    a_id_old = a1.id
    service.on_disconnect(sa1)
    check("队长断线队伍保留", w.party_of(b2.id) is party2
          and len(party2.member_ids) == 2)
    sa2 = Session()
    for msg in ({"type": "login", "username": a1.name, "password": "test12345"},
                {"type": "enterGame", "name": a1.name},
                {"type": "noticeOk", "name": a1.name}):
        service.on_message(sa2, json.dumps(msg, ensure_ascii=False))
    a2 = service.find_by_session(sa2)
    check("队长重连归队且保住队长位", w.party_of(a2.id) is party2
          and party2.leader_id() == a2.id and a_id_old not in party2.member_ids)
    h["partyLeave"](sa2, {"type": "partyLeave"})

    print("\n[5] 交易请求 → 接受 → 双方开窗（tradeStart + tradeState）")
    s1.drain(); s2.drain()
    h["tradeRequest"](s1, {"type": "tradeRequest", "name": q.name})
    check("对方收到 tradeInvite", s2.has("tradeInvite"))
    h["tradeAccept"](s2, {"type": "tradeAccept"})
    check("交易会话建立", p.id in w.trades and q.id in w.trades)
    check("双方收到 tradeStart", s1.has("tradeStart") and s2.has("tradeStart"))
    check("双方收到 tradeState", s1.has("tradeState") and s2.has("tradeState"))

    print("\n[6] 放物品/金币 → 双方状态同步（对方视角在对侧）")
    # 给 p 塞一个物品用于交易
    it = dict(p.bag[0]) if p.bag else {"makeIndex": 99001, "index": 10,
                                       "name": "木剑", "looks": 5, "durability": 5}
    if not p.bag:
        p.bag.append(it)
    mi = p.bag[0]["makeIndex"]
    s1.drain(); s2.drain()
    h["tradeAddItem"](s1, {"type": "tradeAddItem", "makeIndex": mi})
    check("p 背包物品进入交易栏", any(i["makeIndex"] == mi for i in w.trades[p.id].a_items))
    check("双方收到 tradeState 刷新", s1.has("tradeState") and s2.has("tradeState"))
    st1, st2 = s1.of("tradeState"), s2.of("tradeState")
    check("p 视角 self 有物品", len(st1["self"]["items"]) >= 1)
    check("q 视角 other 有同一物品（对调正确）", len(st2["other"]["items"]) >= 1)

    print("\n[7] tradeSetGold 设置总额，可下调取回")
    q.gold = 5000
    h["tradeSetGold"](s2, {"type": "tradeSetGold", "amount": 1000})
    t = w.trades[p.id]
    check("q 交易栏金币=1000", t.b_gold == 1000 and q.gold == 4000,
          f"t.b_gold={t.b_gold} q.gold={q.gold}")
    h["tradeSetGold"](s2, {"type": "tradeSetGold", "amount": 400})
    check("下调后退回背包", t.b_gold == 400 and q.gold == 4600)

    print("\n[8] 取回物品 tradeRemoveItem")
    h["tradeRemoveItem"](s1, {"type": "tradeRemoveItem", "makeIndex": mi})
    check("交易栏物品清空", len(t.a_items) == 0)
    check("物品回到 p 背包", any(i["makeIndex"] == mi for i in p.bag))

    print("\n[9] 取消交易：双方收到 tradeEnd，金币/物品退还")
    h["tradeSetGold"](s2, {"type": "tradeSetGold", "amount": 0})
    s1.drain(); s2.drain()
    h["tradeCancel"](s1, {"type": "tradeCancel"})
    check("会话清理", p.id not in w.trades and q.id not in w.trades)
    check("双方收到 tradeEnd", s1.has("tradeEnd") and s2.has("tradeEnd"))
    check("金币全退", q.gold == 5000, f"q.gold={q.gold}")

    print("\n[10] 双方确认 → 成交互换")
    nearby(p, q)
    h["tradeRequest"](s1, {"type": "tradeRequest", "name": q.name})
    h["tradeAccept"](s2, {"type": "tradeAccept"})
    t = w.trades[p.id]
    p_item = p.bag[0]
    q_item = q.bag[0]
    p.gold = 1000          # 保证 p 有足够金币放入交易栏
    g1, g2 = p.gold, q.gold
    h["tradeAddItem"](s1, {"type": "tradeAddItem", "makeIndex": p_item["makeIndex"]})
    h["tradeAddItem"](s2, {"type": "tradeAddItem", "makeIndex": q_item["makeIndex"]})
    h["tradeSetGold"](s1, {"type": "tradeSetGold", "amount": 100})
    h["tradeSetGold"](s2, {"type": "tradeSetGold", "amount": 200})
    s1.drain(); s2.drain()
    h["tradeConfirm"](s1, {"type": "tradeConfirm"})
    check("单方确认不成交", p.id in w.trades)
    h["tradeConfirm"](s2, {"type": "tradeConfirm"})
    check("双方确认后成交", p.id not in w.trades)
    check("金币互换正确", p.gold == g1 - 100 + 200 and q.gold == g2 - 200 + 100,
          f"p={p.gold} q={q.gold}")
    check("物品互换", any(i["makeIndex"] == q_item["makeIndex"] for i in p.bag)
          and any(i["makeIndex"] == p_item["makeIndex"] for i in q.bag))
    check("双方收到 tradeEnd(success)",
          (s1.of("tradeEnd") or {}).get("reason") == "success"
          and (s2.of("tradeEnd") or {}).get("reason") == "success")

    print("\n[11] 距离校验：远处不能发起交易")
    far, sf = make_player(service, "c")
    far.map = w.get_or_load_map("1")
    far.x, far.y = 100, 100
    p.map = w.get_or_load_map("0"); p.x, p.y = 10, 10
    s1.drain()
    h["tradeRequest"](s1, {"type": "tradeRequest", "name": far.name})
    check("远处发起被拒", not s2.has("tradeInvite") and far.id not in w.trade_requests)

    print("\n[12] 原版面对面口径：相邻但背对背不能发起")
    p.map = w.get_or_load_map("0"); p.x, p.y = 10, 10
    nearby(p, q)
    p.dir = 4          # p 面向西，q 不在 p 正前方
    s1.drain(); s2.drain()
    h["tradeRequest"](s1, {"type": "tradeRequest", "name": q.name})
    check("背对背发起被拒", q.id not in w.trade_requests
          and any("面前" in m.get("text", "") for m in s1.messages), str(s1.messages[-2:]))
    p.dir = 2
    s1.drain(); s2.drain()
    h["tradeRequest"](s1, {"type": "tradeRequest", "name": q.name})
    h["tradeAccept"](s2, {"type": "tradeAccept"})
    check("面对面可发起并接受", p.id in w.trades and q.id in w.trades)

    print("\n[13] 交易进行中走开 → 原版 Run 循环 BrokeDeal（move 即断）")
    # p 向西走一步（dir=2 东不变，但 move 会设 dir）：用 move 消息驱动
    p.x, p.y, p.dir = 10, 10, 2
    q.x, q.y, q.dir = 11, 10, 6
    s1.drain(); s2.drain()
    service._move(s1, {"type": "move", "dir": 4, "run": False})  # p 向西离开
    check("会话已取消", p.id not in w.trades and q.id not in w.trades)
    check("双方收到 tradeEnd", s1.has("tradeEnd") and s2.has("tradeEnd"))
    check("双方收到取消提示",
          any("取消" in m.get("text", "") for m in s1.messages)
          and any("取消" in m.get("text", "") for m in s2.messages))

    print("\n[14] 交易栏上限 = MAXDEALITEM 10（ObjBase.pas:41）")
    nearby(p, q)
    h["tradeRequest"](s1, {"type": "tradeRequest", "name": q.name})
    h["tradeAccept"](s2, {"type": "tradeAccept"})
    t = w.trades[p.id]
    for i in range(12):
        item = {"makeIndex": 980000 + i, "index": 10, "name": "金创药",
                "looks": 0, "durability": 5, "durabilityMax": 5}
        p.bag.append(item)
        h["tradeAddItem"](s1, {"type": "tradeAddItem", "makeIndex": item["makeIndex"]})
    check("第 11 件起进不了交易栏", len(t.a_items) == 10, f"items={len(t.a_items)}")
    h["tradeCancel"](s1, {"type": "tradeCancel"})

    print("\n[15] 只有队长能拉人（ObjBase.pas:13847-13850）")
    h["partyInvite"](s1, {"type": "partyInvite", "name": q.name})
    h["partyAccept"](s2, {"type": "partyAccept"})
    r, s3 = make_player(service, "c")
    s2.drain(); s3.drain()
    h["partyInvite"](s2, {"type": "partyInvite", "name": r.name})
    check("队员邀请被拒（服务端）",
          any("只有队长" in m.get("text", "") for m in s2.messages),
          str([m.get("text") for m in s2.messages]))
    check("被邀请人没收到邀请", not s3.has("partyInvite"))
    check("第三人未入队", w.party_of(r.id) is None)

    print("\n[16] 已在队伍的目标不能再被邀请（ObjBase.pas:13882-13885）")
    s1.drain(); s2.drain()
    h["partyInvite"](s1, {"type": "partyInvite", "name": q.name})
    check("提示对方已在队伍",
          any("已在队伍" in m.get("text", "") for m in s1.messages))
    check("目标未收到重复邀请", not s2.has("partyInvite"))

    print("\n[17] 接受人已入队：不得覆盖队伍索引（幽灵队员）")
    t, s4 = make_player(service, "d")
    w.party_invites[t.id] = p.id          # 先建 p 队
    h["partyAccept"](s4, {"type": "partyAccept"})
    old_party = w.party_of(p.id)
    check("t 加入 p 的队伍", w.party_of(t.id) is old_party)
    check("create_party 对已入队者拒绝建队",
          w.create_party(p.id, t.id) is None)
    w.party_invites[t.id] = r.id          # 残留的旧邀请
    s4.drain()
    h["partyAccept"](s4, {"type": "partyAccept"})
    check("已入队再接受被拒",
          any("已在队伍" in m.get("text", "") for m in s4.messages),
          str([m.get("text") for m in s4.messages]))
    check("队伍索引未被覆盖", w.party_of(t.id) is old_party
          and w.party_of(r.id) is None)

    print(f"\n结果：{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
