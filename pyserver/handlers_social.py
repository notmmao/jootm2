"""批次 D/E：行会、攻城、组队、仓库、交易。

直译 Java ``GameService`` 2612–3070 行。所有下发字段与消息文本保持一致。
"""
from __future__ import annotations

from .util import _int, _str
from .world_extra import TradeSession
from .world import SIGHT_RANGE, Player, direction_delta

GUILD_TYPES = frozenset({
    "createGuild", "joinGuild", "leaveGuild", "guildInfo", "guildChat",
    "siege", "guildWar", "guildAlly",
})
PARTY_TYPES = frozenset({
    "partyInvite", "partyAccept", "partyReject", "partyLeave", "partyChat",
    "partyInfo",
})
STORAGE_TYPES = frozenset({"storageOpen", "storageStore", "storageTake"})
TRADE_TYPES = frozenset({
    "tradeRequest", "tradeAccept", "tradeReject", "tradeCancel",
    "tradeAddItem", "tradeRemoveItem", "tradeAddGold", "tradeConfirm",
    "tradeSetGold",
})
# 多人社交扩展：在线列表（本项目新增，原版无窗口）、查看他人装备
# （原版 Ctrl+右键 → CM_QUERYUSERSTATE=82 → SM_SENDUSERSTATE=751）。
SOCIAL_EXTRA_TYPES = frozenset({
    "onlineList", "queryUserState",
    # GM 大地图看人 / 在线列表传送（游戏内 GM 辅助，服务端校验身份）
    "gmMapPlayers", "gmTeleportTo",
})
SOCIAL_TYPES = GUILD_TYPES | PARTY_TYPES | STORAGE_TYPES | TRADE_TYPES | SOCIAL_EXTRA_TYPES


class SocialHandlers:
    """Mixin：依赖 ``self.world`` / ``self.find_by_session`` / ``self.send_bag_update``。"""

    # ---- 行会 / 攻城 ----------------------------------------------------

    def _create_guild(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        name = _str(msg, "name")
        if not name or not name.strip():
            return
        g = self.world.create_guild(name, p.name)
        if g is None:
            self.world.send_system(p, "创建行会失败（名字重复或你已在行会）。")
        else:
            self.world.send_system(p, f"你创建了行会 {name}，并成为会长。")

    def _join_guild(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        name = _str(msg, "name") or ""
        if self.world.join_guild(p.name, name):
            self.world.send_system(p, f"你加入了行会 {name}。")
        else:
            self.world.send_system(p, "加入行会失败（行会不存在或你已在行会）。")

    def _leave_guild(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        self.world.send_system(p, "你已退出行会。" if self.world.leave_guild(p.name)
                               else "你不在任何行会中。")

    def _guild_info(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        g = self.world.guild_of(p.name)
        if g is None:
            self.world.send_system(p, "你不在任何行会中。")
            return
        text = f"行会 {g.name}（会长 {g.master_name}，{g.member_count()} 人）"
        if g.owns_castle:
            text += " [沙巴克城主]"
        self.world.send_system(p, text)
        self.world.send_system(p, "成员: " + ", ".join(g.members))

    def _guild_chat(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        g = self.world.guild_of(p.name)
        if g is None:
            return
        text = _str(msg, "text")
        if not text:
            return
        o = {"type": "guildChat", "name": p.name, "guild": g.name, "text": text}
        for member in g.members:
            mp = self.world.player(member)
            if mp is not None and mp.session is not None:
                mp.session.send_json(o)

    def _siege(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        w = self.world
        g = w.guild_of(p.name)
        if g is None or g.master_name != p.name:
            w.send_system(p, "只有会长可以发起攻城。")
            return
        dmg = w.attack_castle_door(p, max(1, p.combat.get("dcMax", 0)))
        if dmg > 0:
            w.send_system(p, f"攻击城门，造成 {dmg} 伤害。")
            return
        w.send_system(p, "你的行会开始攻城（5 分钟）！" if w.declare_siege(g.name, 300)
                      else "无法攻城（已有攻城进行中）。")

    def _guild_war(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        w = self.world
        g = w.guild_of(p.name)
        if g is None or g.master_name != p.name:
            w.send_system(p, "只有会长可以宣战。")
            return
        target = _str(msg, "name") or ""
        w.send_system(p, f"你的行会与 {target} 宣战。" if w.declare_guild_war(g.name, target)
                      else "宣战失败（行会不存在）。")

    def _guild_ally(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        w = self.world
        g = w.guild_of(p.name)
        if g is None or g.master_name != p.name:
            w.send_system(p, "只有会长可以结盟。")
            return
        target = _str(msg, "name") or ""
        w.send_system(p, f"你的行会与 {target} 结盟。" if w.make_guild_ally(g.name, target)
                      else "结盟失败（行会不存在）。")

    # ---- 组队 -----------------------------------------------------------
    # 原版 EnterGroup/LeaveGroup（ObjBase.pas:6073-6084）：邀请须对方同意；
    # SM_GROUPMESSAGE 群聊遍历成员（:2325-2327）。本项目队伍数据在 world.parties，
    # 前端全靠 partyInfo 推送绘制队员列表/血条。

    def _broadcast_party_info(self, party) -> None:
        # 快照构造 + 广播下沉到 world（tick_extra 也要用它刷新队员血量）
        if party is not None:
            self.world.broadcast_party_info(party)

    def _party_invite(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        w = self.world
        name = _str(msg, "name")
        if not name:
            return
        target = w.player(name)
        if target is None or not target.alive:
            w.send_system(p, "玩家不在线。")
            return
        if target.id == p.id:
            w.send_system(p, "不能邀请自己。")
            return
        # 原版只有队长能加人（ObjBase.pas:13847-13850 GroupOwner<>self → -1）；
        # 本服虽是「邀请+确认」流程，仍按同一身份闸门，避免队员拉人导致
        # 接受人进到与邀请人不同的队伍。GROUPMAX=11（ObjBase.pas:44/13851）。
        own_party = w.party_of(p.id)
        if own_party is not None and own_party.leader_id() != p.id:
            w.send_system(p, "只有队长可以邀请队员。")
            return
        if own_party is not None and len(own_party.member_ids) >= 11:
            w.send_system(p, "队伍成员已满。")
            return
        if w.party_of(target.id) is not None:
            w.send_system(p, f"{target.name} 已在队伍中。")
            return
        # 邀请请求须对方确认（原版 CM_ADDGROUPMEMBER 由被邀请方 Client 发起）
        w.party_invites[target.id] = p.id
        w.send_system(p, f"已向 {target.name} 发出组队邀请。")
        if target.session is not None:
            target.session.send_json({"type": "partyInvite", "fromId": p.id,
                                      "fromName": p.name})

    def _party_accept(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        w = self.world
        inviter_id = w.party_invites.pop(p.id, None)
        if inviter_id is None:
            w.send_system(p, "没有待接受的组队邀请。")
            return
        # 原版 ServerGetAddGroupMember 对「目标已在任意队伍」回 -3
        #（ObjBase.pas:13882-13885）。这里必须拦在创建新队之前，否则
        # create_party 会直接覆盖 parties[p.id]，旧队 member_ids 仍留着 p，
        # 一人同时属于两队（多邀请竞态是真实触发路径）。
        if w.party_of(p.id) is not None:
            w.send_system(p, "你已在队伍中，请先退队。")
            return
        inviter = w.actor(inviter_id)
        if not isinstance(inviter, Player) or not inviter.alive:
            w.send_system(p, "邀请人已不在线。")
            return
        party = w.party_of(inviter_id)
        if party is None:
            party = w.create_party(inviter_id, p.id)
            if party is None:
                w.send_system(p, "加入队伍失败。")
                return
        elif not w.join_party(p.id, inviter_id):
            w.send_system(p, "加入队伍失败。")
            return
        w.send_system(inviter, f"{p.name} 加入了队伍。")
        w.send_system(p, f"你加入了 {inviter.name} 的队伍。")
        self._broadcast_party_info(party)

    def _party_reject(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        w = self.world
        inviter_id = w.party_invites.pop(p.id, None)
        if inviter_id is None:
            return
        inviter = w.actor(inviter_id)
        if isinstance(inviter, Player):
            w.send_system(inviter, f"{p.name} 拒绝了你的组队邀请。")

    def _party_leave(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        w = self.world
        party = w.party_of(p.id)
        former = list(party.member_ids) if party is not None else []
        ok = w.leave_party(p.id)
        w.send_system(p, "你退出了队伍。" if ok else "你不在队伍中。")
        if ok and party is not None:
            w.broadcast_party_leave(party, former, p.name)

    def _party_info(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        party = self.world.party_of(p.id)
        if party is None:
            p.session.send_json({"type": "partyInfo", "leaderId": -1, "members": []})
        else:
            self._broadcast_party_info(party)

    def _party_chat(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        party = self.world.party_of(p.id)
        if party is None:
            return
        text = _str(msg, "text")
        if not text:
            return
        o = {"type": "partyChat", "name": p.name, "text": text}
        for pid in party.member_ids:
            a = self.world.actor(pid)
            if isinstance(a, Player) and a.session is not None:
                a.session.send_json(o)

    # ---- 仓库 -----------------------------------------------------------

    def _storage_open(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        w = self.world
        items = [p.instance_json(w, it) for it in p.storage]
        session.send_json({"type": "storage", "items": items})

    def _storage_npc_ok(self, p, msg) -> bool:
        """原版 ClientStorageItem（ObjBase.pas:24713-24718）：存/取都要
        「仓库 NPC 同图且 15 格内」。消息没带 npcId 时退回旧口径（放行），
        兼容旧客户端消息。"""
        npc_id = _int(msg, "npcId", -1)
        if npc_id < 0:
            return True
        npc = self.world.npc(npc_id)
        return (npc is not None and npc.map is p.map
                and abs(npc.x - p.x) < 15 and abs(npc.y - p.y) < 15)

    def _storage_list_msg(self, p) -> dict:
        w = self.world
        items = [p.instance_json(w, it) for it in p.storage]
        return {"type": "storageList", "items": items}

    def _storage_store(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        w = self.world
        found = p.bag_item(_int(msg, "makeIndex", -1))
        if found is None:
            w.send_system(p, "物品不存在。")
            return
        # 需求 #20：交易所买入可突破 39 格；超限期间其它存仓入口只取不存。
        if len(p.storage) > 39:
            w.send_system(p, "仓库处于交易所超限状态，只能取出，不能存入。")
            return
        # 原版容量 39（ObjBase.pas:24720 m_StorageItemList.Count < 39）
        if len(p.storage) >= 39:
            w.send_system(p, "仓库已满。请取出在放")
            return
        if not self._storage_npc_ok(p, msg):
            w.send_system(p, "保管失败。")
            return
        p.bag.remove(found)
        p.clear_quick_ref(int(found.get("makeIndex", 0)))
        p.storage.append(found)
        w.send_system(p, "已存入仓库。")
        self.send_bag_update(p)

    def _storage_take(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        w = self.world
        make_index = _int(msg, "makeIndex", -1)
        found = next((it for it in p.storage
                      if int(it.get("makeIndex", 0)) == make_index), None)
        if found is None:
            w.send_system(p, "物品不存在。")
            return
        if not self._storage_npc_ok(p, msg):
            w.send_system(p, "你不能取回。")
            return
        p.storage.remove(found)
        p.bag.append(found)
        w.send_system(p, "已取出。")
        self.send_bag_update(p)
        # 原版取回成功客户端 DelStorageItem 移除该行（ClMain.pas:5232）；
        # 这里重发列表刷新打开中的取物窗口。
        session.send_json(self._storage_list_msg(p))

    # ---- 交易 -----------------------------------------------------------
    # 原版面对面交易（ObjBase.pas:13918 ServerGetDealTry → :14241 SM_DEALSUCCESS）：
    # 请求→开窗→放物/改金→双方锁定确认→交换。前端两个窗口（自己/对方）靠
    # tradeStart 开窗 + tradeState 增量刷新状态，物品图标走 items_json 的 looks。

    def _trade_side(self, t: TradeSession, who: str) -> dict:
        """某一侧的展示数据：谁、放入物品、放入金币、是否已确认锁定。"""
        if who == "a":
            p, items, gold, confirm = t.a, t.a_items, t.a_gold, t.a_confirm
        else:
            p, items, gold, confirm = t.b, t.b_items, t.b_gold, t.b_confirm
        return {
            "name": p.name,
            "items": [p.instance_json(self.world, it) for it in items],
            "gold": gold, "confirm": confirm,
        }

    def _trade_state_msg(self, t: TradeSession) -> dict:
        """发给 A 的快照：self=A、other=B；发给 B 时两侧对调（见 _push_trade）。"""
        return {"type": "tradeState", "self": self._trade_side(t, "a"),
                "other": self._trade_side(t, "b")}

    def _push_trade(self, t: TradeSession, opening: bool = False) -> None:
        """把交易窗口状态推给双方（原版 SM_DEALMENU / REMOTEADDITEM 等）。
        opening=True 时先发 tradeStart 开窗，再发一次状态。"""
        for viewer, side, other in ((t.a, "a", "b"), (t.b, "b", "a")):
            if viewer.session is None:
                continue
            if opening:
                viewer.session.send_json({"type": "tradeStart",
                                          "selfName": viewer.name,
                                          "otherName": (t.b if viewer is t.a else t.a).name})
            m = self._trade_state_msg(t)
            if viewer is t.b:      # B 视角两侧对调
                m["self"], m["other"] = m["other"], m["self"]
            viewer.session.send_json(m)

    def _trade_close(self, t: TradeSession, reason: str) -> None:
        for p in (t.a, t.b):
            if p.session is not None:
                p.session.send_json({"type": "tradeEnd", "reason": reason})

    def _trade_pair_ok(self, p, t: TradeSession | None) -> bool:
        """面对面校验（原版 ServerGetDealTry:13918 + Run 循环 :11800-11803）：
        同图、活体，且双方仍互相站在对方正前方 1 格（GetFrontCret 口径）——
        任一方走开/转身错位即 BrokeDeal 取消。"""
        w = self.world
        if t is None:
            w.send_system(p, "没有进行中的交易。")
            return False
        other = t.b if p is t.a else t.a
        if (not other.alive or other.map is not p.map
                or not self._deal_facing_ok(p, other)):
            w.send_system(p, "交易对象已离开或距离太远。")
            self._trade_cancel_session(t)
            return False
        return True

    @staticmethod
    def _deal_facing_ok(a, b) -> bool:
        """原版 ServerGetDealTry：`GetFrontCret` 命中对方 且 对方的
        `GetFrontCret` 命中自己——即两人相邻 1 格、面对面站立。"""
        dxa, dya = direction_delta(a.dir)
        if (a.x + dxa, a.y + dya) != (b.x, b.y):
            return False
        dxb, dyb = direction_delta(b.dir)
        return (b.x + dxb, b.y + dyb) == (a.x, a.y)

    def _trade_cancel_session(self, t: TradeSession) -> None:
        """退还双方物品/金币并清会话（原版 BrokeDeal/ResetDeal:13942/13967）。"""
        w = self.world
        if w.trades.get(t.a.id) is not t:
            return
        w.trades.pop(t.a.id, None)
        w.trades.pop(t.b.id, None)
        t.a.bag.extend(t.a_items)
        t.b.bag.extend(t.b_items)
        t.a_gold = t.b_gold = 0
        t.a_items, t.b_items = [], []
        self._trade_close(t, "cancel")
        w.send_system(t.a, "交易取消。")
        w.send_system(t.b, "交易取消。")
        self.send_bag_update(t.a)
        self.send_bag_update(t.b)

    def _trade_request(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        w = self.world
        target = w.player(_str(msg, "name") or "")
        if target is None or not target.alive:
            w.send_system(p, "玩家不在线。")
            return
        if target.id == p.id:
            w.send_system(p, "不能和自己交易。")
            return
        # 原版 ServerGetDealTry：目标必须就在自己正前方且面对面（无「2 格」一说）
        if target.map is not p.map or not self._deal_facing_ok(p, target):
            w.send_system(p, "对方不在面前（需面对面相邻一格）。")
            return
        if p.id in w.trades or target.id in w.trades:
            w.send_system(p, "对方或你正在交易中。")
            return
        w.trade_requests[target.id] = p.id
        w.send_system(p, f"已向 {target.name} 发起交易请求。")
        w.send_system(target, f"{p.name} 想与你交易。")
        if target.session is not None:
            target.session.send_json({"type": "tradeInvite", "fromId": p.id,
                                      "fromName": p.name})

    def _trade_accept(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        w = self.world
        requester_id = w.trade_requests.pop(p.id, None)
        if requester_id is None:
            w.send_system(p, "没有待接受的交易请求。")
            return
        a = w.actor(requester_id)
        if not isinstance(a, Player) or not a.alive:
            return
        if max(abs(a.x - p.x), abs(a.y - p.y)) > 2 or a.map is not p.map:
            w.send_system(p, "对方已走远，交易取消。")
            w.send_system(a, "对方已走远，交易取消。")
            return
        # 接受时同样要求仍面对面（原版 StartDeal 前置条件）
        if not self._deal_facing_ok(a, p):
            w.send_system(p, "请面对面站好再接受交易。")
            return
        t = TradeSession(a, p)
        w.trades[a.id] = w.trades[p.id] = t
        w.send_system(a, f"{p.name} 接受了交易。")
        w.send_system(p, "交易开始。")
        self._push_trade(t, opening=True)

    def _trade_reject(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        w = self.world
        requester_id = w.trade_requests.pop(p.id, None)
        if requester_id is None:
            return
        a = w.actor(requester_id)
        if isinstance(a, Player):
            w.send_system(a, f"{p.name} 拒绝了你的交易请求。")

    def _trade_cancel(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        t = self.world.trades.get(p.id)
        if t is not None:
            self._trade_cancel_session(t)

    def _trade_add_item(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        w = self.world
        t = w.trades.get(p.id)
        if not self._trade_pair_ok(p, t):
            return
        found = p.bag_item(_int(msg, "makeIndex", -1))
        if found is None:
            w.send_system(p, "物品不存在。")
            return
        mine = t.a_items if p is t.a else t.b_items
        # 原版 MAXDEALITEM = 10（ObjBase.pas:41，"原来是12"注释；客户端
        # DealItems 数组同为 10，FState.pas OpenDealDlg FillCHar 尺寸一致）
        if len(mine) >= 10:
            w.send_system(p, "交易栏已满。")
            return
        mine.append(found)
        p.bag.remove(found)
        p.clear_quick_ref(int(found.get("makeIndex", 0)))
        w.send_system(p, "已放入一件物品。")
        self._push_trade(t)
        self.send_bag_update(p)

    def _trade_remove_item(self, session, msg: dict) -> None:
        """把交易栏物品取回背包（原版 CM_DEALDELITEM → SM_DELITEM_OK）。"""
        p = self.find_by_session(session)
        if p is None:
            return
        w = self.world
        t = w.trades.get(p.id)
        if not self._trade_pair_ok(p, t):
            return
        mine = t.a_items if p is t.a else t.b_items
        mi = _int(msg, "makeIndex", -1)
        found = next((it for it in mine if int(it.get("makeIndex", 0)) == mi), None)
        if found is None:
            return
        mine.remove(found)
        p.bag.append(found)
        w.send_system(p, "已取回一件物品。")
        self._push_trade(t)
        self.send_bag_update(p)

    def _trade_add_gold(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        w = self.world
        t = w.trades.get(p.id)
        if not self._trade_pair_ok(p, t):
            return
        amount = _int(msg, "amount", 0)
        if amount <= 0 or amount > p.gold:
            w.send_system(p, "金币不足。")
            return
        p.gold -= amount
        if p is t.a:
            t.a_gold += amount
        else:
            t.b_gold += amount
        w.send_system(p, f"已放入 {amount} 金币。")
        self._push_trade(t)
        self.send_bag_update(p)

    def _trade_set_gold(self, session, msg: dict) -> None:
        """把交易栏金币设为指定总额（原版 CM_DEALCHGGOLD 语义）：
        差额自动在「背包 ↔ 交易栏」之间调整，可下调/取回。"""
        p = self.find_by_session(session)
        if p is None:
            return
        w = self.world
        t = w.trades.get(p.id)
        if not self._trade_pair_ok(p, t):
            return
        want = max(0, _int(msg, "amount", 0))
        cur = t.a_gold if p is t.a else t.b_gold
        held = p.gold + cur
        if want > held:
            w.send_system(p, "金币不足。")
            return
        if p is t.a:
            t.a_gold = want
        else:
            t.b_gold = want
        p.gold = held - want
        self._push_trade(t)
        self.send_bag_update(p)

    def _trade_confirm(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        w = self.world
        t = w.trades.get(p.id)
        if not self._trade_pair_ok(p, t):
            return
        if p is t.a:
            t.a_confirm = True
        else:
            t.b_confirm = True
        self._push_trade(t)
        if t.a_confirm and t.b_confirm:
            self._execute_trade(t)
        else:
            w.send_system(p, "已确认，等待对方确认。")

    def _execute_trade(self, t: TradeSession) -> None:
        w = self.world
        # 容量校验（原版 :14163-14167）：双方背包要放得下对方物品
        if len(t.a.bag) + len(t.b_items) > 46 or len(t.b.bag) + len(t.a_items) > 46:
            w.send_system(t.a, "背包空间不足，交易失败。")
            w.send_system(t.b, "背包空间不足，交易失败。")
            self._trade_cancel_session(t)
            return
        t.b.bag.extend(t.a_items)
        t.a.bag.extend(t.b_items)
        t.a.gold += t.b_gold
        t.b.gold += t.a_gold
        w.trades.pop(t.a.id, None)
        w.trades.pop(t.b.id, None)
        w.send_system(t.a, "交易完成。")
        w.send_system(t.b, "交易完成。")
        self._trade_close(t, "success")
        self.send_bag_update(t.a)
        self.send_bag_update(t.b)
        w.send_stats(t.a)
        w.send_stats(t.b)

    # ---- 多人扩展：在线列表 / 查看他人装备 ------------------------------

    def _online_list(self, session, msg: dict) -> None:
        """在线玩家名单（原版无此功能，本项目新增）。

        只回名字/等级/职业/所在地图，不暴露坐标/血量（隐私且省带宽）。
        原版 GM 命令 who/total（ObjBase.pas:11680）只报在线人数，不列姓名。
        """
        p = self.find_by_session(session)
        if p is None:
            return
        w = self.world
        players = []
        for other in w.players():
            mname = other.map.name if other.map else ""
            players.append({
                "name": other.name,
                "level": other.level,
                "job": other.job,
                "map": mname,
                # MapInfo.txt 的中文名（如 0→比奇省），取不到回落编号
                "mapTitle": w.map_titles.get(mname, mname) if mname else "",
                # 前端在线列表据此置灰邀请按钮（原版对已在队者回
                # SM_GROUPADDMEM_FAIL -3「已经加入编组。」）。
                "inParty": w.party_of(other.id) is not None,
            })
        players.sort(key=lambda e: (-e["level"], e["name"]))
        p.session.send_json({"type": "onlineList", "players": players})

    # ---- GM 大地图看人 / 在线列表传送 ------------------------------------
    # 两条入口都只由服务端认 is_gm；前端 self.gm 仅用于按钮显隐，不能绕过校验。
    # 传送落点由服务端算，再复用既有 @移动 链路（含 gm 审计），不新增跨图规则。

    @staticmethod
    def _gm_ring_offsets(radius: int) -> list[tuple[int, int]]:
        """切比雪夫环上的格偏移（距中心恰好 radius 格），顺序稳定可测。"""
        r = max(0, radius)
        return [(dx, dy)
                for dx in range(-r, r + 1)
                for dy in range(-r, r + 1)
                if max(abs(dx), abs(dy)) == r]

    def _gm_landing_near(self, game_map, cx: int, cy: int) -> tuple[int, int, int] | None:
        """目标身边 3~5 格内选可站立、未被占、非闭门格；失败退回邻近格。

        返回 (x, y, 实际切比雪夫距离)。只跳过不可通行/占位格，绝不落到阻挡格；
        3~5 环全被占时才按 1、2、6 格兜底（由调用方在提示里说明）。
        """
        if game_map is None:
            return None
        for radius in (3, 4, 5, 1, 2, 6):
            for dx, dy in self._gm_ring_offsets(radius):
                x, y = cx + dx, cy + dy
                if not game_map.inside(x, y) or not game_map.can_walk(x, y):
                    continue
                if game_map.is_door(x, y) and not game_map.is_door_open(x, y):
                    continue
                if game_map.occupied(x, y):
                    continue
                return x, y, radius
        return None

    def _gm_reject(self, session, p, command: str, target: str = "") -> None:
        """非 GM 构造请求的统一负例：只记审计 + 系统提示，绝不执行。"""
        log = getattr(self, "gm_log", None)
        if log is not None:
            log.event("gm_denied", name=p.name, charId=p.character_id,
                      account=getattr(session, "account_name", ""),
                      command=command, target=target,
                      map=p.map.name if p.map else "", x=p.x, y=p.y)
        self.world.send_system(p, "你没有使用该命令的权限。")

    def _gm_map_players(self, session, msg: dict) -> None:
        """GM 打开大地图时的一次性快照：仅当前图玩家名 + 坐标。"""
        p = self.find_by_session(session)
        if p is None:
            return
        if not getattr(p, "is_gm", False):
            self._gm_reject(session, p, "gmMapPlayers")
            p.session.send_json({"type": "gmMapPlayers", "ok": False,
                                 "players": [], "reason": "无 GM 权限"})
            return
        w = self.world
        game_map = p.map or w.default_map
        players = [{"name": other.name, "x": other.x, "y": other.y}
                   for other in w.players()
                   if other.id != p.id and other.alive
                   and other.map is game_map and other.session is not None]
        players.sort(key=lambda e: e["name"])
        p.session.send_json({"type": "gmMapPlayers", "ok": True,
                             "map": game_map.name, "players": players})
        log = getattr(self, "gm_log", None)
        if log is not None:
            log.event("gm_map_players", name=p.name, charId=p.character_id,
                      account=getattr(session, "account_name", ""),
                      map=game_map.name, count=len(players))

    def _gm_teleport_to(self, session, msg: dict) -> None:
        """在线列表「传送」：GM 落到目标身边 3~5 格可站格。

        落点由服务端计算，随后直接调用既有 ``_gm_command('移动 ...')``：
        同图/跨图能力、SpaceMove 特效、changeMap 快照与 gm 审计全部复用同一链路。
        """
        p = self.find_by_session(session)
        if p is None:
            return
        name = _str(msg, "name") or ""
        if not getattr(p, "is_gm", False):
            self._gm_reject(session, p, "gmTeleportTo", name)
            p.session.send_json({"type": "gmTeleportTo", "ok": False,
                                 "name": name, "reason": "无 GM 权限"})
            return
        w = self.world
        target = w.player(name)
        if target is None or not target.alive or target.session is None:
            w.send_system(p, f"玩家 {name} 不在线，无法传送。")
            p.session.send_json({"type": "gmTeleportTo", "ok": False,
                                 "name": name, "reason": "目标不在线"})
            return
        if target.id == p.id:
            w.send_system(p, "不能传送到自己身边。")
            p.session.send_json({"type": "gmTeleportTo", "ok": False,
                                 "name": name, "reason": "目标是自己"})
            return
        game_map = target.map or w.default_map
        landing = self._gm_landing_near(game_map, target.x, target.y)
        if landing is None:
            w.send_system(p, f"{target.name} 周围没有可站立位置，无法传送。")
            p.session.send_json({"type": "gmTeleportTo", "ok": False,
                                 "name": name, "reason": "无可站立落点"})
            return
        x, y, dist = landing
        # 复用 @移动：同图 @移动 x y；跨图 @移动 地图名 x y（不新增跨图规则）。
        self._gm_command(p, f"移动 {game_map.name} {x} {y}", session)
        moved = (p.map is game_map and p.x == x and p.y == y)
        if not moved:
            w.send_system(p, "传送失败，目标位置无法抵达。")
            p.session.send_json({"type": "gmTeleportTo", "ok": False,
                                 "name": name, "reason": "传送失败"})
            return
        hint = "" if 3 <= dist <= 5 else f"（3~5 格被占，改选 {dist} 格）"
        w.send_system(p, f"已传送到 {target.name} 附近 ({x},{y})，距离 {dist} 格{hint}。")
        log = getattr(self, "gm_log", None)
        if log is not None:
            log.event("gm_teleport_to", name=p.name, charId=p.character_id,
                      account=getattr(session, "account_name", ""),
                      command=f"gmTeleportTo {target.name}", target=target.name,
                      targetId=target.id, map=game_map.name, x=x, y=y,
                      distance=dist)
        p.session.send_json({"type": "gmTeleportTo", "ok": True, "name": name,
                             "map": game_map.name, "x": x, "y": y,
                             "distance": dist})

    def _query_user_state(self, session, msg: dict) -> None:
        """查看他人装备：原版 Ctrl+右键 → CM_QUERYUSERSTATE(82) → SM_SENDUSERSTATE(751)。

        火炬 M2Server/ObjBase.pas:14284-14317：近距校验 CretInNearXY 后回
        TUserStateInfo（名字/颜色/外观 + UseItems[0..12]），13 槽装备。
        本项目的 ``items_json`` 已把装备项带 ``slot``，过滤出来即 TUserStateInfo.UseItems。
        """
        p = self.find_by_session(session)
        if p is None:
            return
        w = self.world
        actor_id = _int(msg, "id", _int(msg, "actorId", 0))
        target = w.actor(actor_id)
        if target is None or not isinstance(target, Player) or not target.alive:
            return
        # 原版 CretInNearXY：同图 + 近距（SIGHT_RANGE 与视野/说话一致）
        if target.map is not p.map or p.distance_to(target) > SIGHT_RANGE:
            w.send_system(p, "目标不在附近，无法查看装备。")
            return
        equipped = [it for it in target.items_json(w) if it.get("slot") is not None]
        p.session.send_json({
            "type": "userState",
            "id": target.id,
            "name": target.name,
            "level": target.level,
            "job": target.job,
            "sex": target.sex,
            "hair": target.hair,
            "nameColor": target.name_color(),
            "dress": target.dress_looks(w),
            "weapon": target.weapon_shape(w),
            "items": equipped,
        })
