"""批次 C：NPC 对话、脚本选择、买卖物品。

直译 Java ``GameService.npcTalk / npcSelect / handleNpcResult / buyItem /
sellItem / buyPrice``，脚本执行走 ``NpcScriptEngine``。
"""
from __future__ import annotations

from pathlib import Path

from .npc_script import NpcScriptEngine
from .ops_log import OpsLog
from .util import BAG_SIZE, _int, _str, delphi_round
from .weapon_upgrade import get_back_upgrade, submit_upgrade

NPC_TYPES = frozenset({
    "npcTalk", "npcSelect", "buyItem", "sellItem", "querySellPrice",
    # 原版 CM_MERCHANTQUERYREPAIRCOST=1024 / CM_USERREPAIRITEM=1023
    "queryRepairCost", "repairItem",
})


class NpcHandlers:
    """Mixin：依赖 ``self.world`` / ``self.find_by_session`` / ``self.send_bag_update``。"""

    def _engine(self) -> NpcScriptEngine:
        """惰性创建（GameService 自己定义 __init__，mixin 的不会被 MRO 调用）。"""
        engine = getattr(self, "_npc_engine", None)
        if engine is None:
            engine = self._npc_engine = NpcScriptEngine(self.world)
        return engine

    def _npc_and_player(self, session, msg: dict):
        p = self.find_by_session(session)
        if p is None:
            return None, None
        npc = self.world.npc(_int(msg, "npcId", -1))
        if npc is None or p.distance_to(npc) > 15:
            return None, None
        return p, npc

    def _npc_talk(self, session, msg: dict) -> None:
        p, npc = self._npc_and_player(session, msg)
        if p is None:
            return
        self._handle_npc_result(session, p, npc,
                                self._engine().execute(p, npc, "main"))

    def _npc_select(self, session, msg: dict) -> None:
        p, npc = self._npc_and_player(session, msg)
        if p is None:
            return
        value = _str(msg, "value") or "main"
        label = value[1:] if value.startswith("@") else value
        low = label.lower()
        if low in ("exit", "quit"):
            self._send_npc_close(session, npc.id)
            return
        # 原版 TMerchant.UserSelect（ObjNpc.pas:2615-2624）拦截这两个标签：
        # 不走脚本 #ACT，而是直接调 UserSelectUpgradeWeapon /
        # UserSelectGetBackUpgrade，再 NpcSayTitle('~@..._ok/ing/fail')。
        if low in ("upgradenow", "getbackupgnow") and self._can_upgrade(npc):
            self._npc_upgrade_select(session, p, npc, low)
            return
        is_buy, is_sell = low == "buy", low == "sell"
        is_repair, is_s_repair = low == "repair", low == "s_repair"
        is_storage, is_getback = low == "storage", low == "getback"
        r = self._engine().execute(p, npc, label)
        if is_buy:
            r.shop_mode = "buy"
        elif is_sell:
            r.shop_mode = "sell"
        elif is_repair or is_s_repair:
            # 原版 TMerchant.UserSelect（ObjNpc.pas:1419-1465）：点
            # <修理/@repair> / <特殊修理/@s_repair> 发 RM_SENDUSERREPAIR /
            # RM_SENDUSERSREPAIR，客户端 ClientGetSendUserRepair 置
            # SpotDlgMode=dmRepair + ShowShopSellDlg（复用卖物投放框）。
            mode = "s_repair" if is_s_repair else "repair"
            if self._repair_allowed(npc, mode):
                r.repair_mode = mode
        elif is_storage:
            r.storage_mode = "deposit"
        elif is_getback:
            r.storage_mode = "getback"
        if (not r.say_text and r.shop_mode is None and r.repair_mode is None
                and r.storage_mode is None
                and not r.closed and not r.moved and low != "main"):
            # 标签不存在（如普通 NPC 也被点了 @storage）→ 回主对话，
            # 同时清掉 storage_mode，避免无仓库能力的 NPC 开出仓库窗口。
            r.storage_mode = None
            r = self._engine().execute(p, npc, "main")
        self._handle_npc_result(session, p, npc, r)

    @staticmethod
    def _can_upgrade(npc) -> bool:
        """原版 CanUpgrade 来自脚本正文里的 ``@upgradenow``（ObjNpc.pas:302）。

        本服两份炼武器脚本都只有 ``[~@upgradenow_*]`` 回话段，故按这些段判断；
        普通武器店老板没有这些段，点了普通按钮不会误开升级流程。
        """
        script = getattr(npc, "script", None)
        if script is None:
            return False
        return any(k.lower().startswith("~@upgrade") for k in script.sections)

    def _npc_upgrade_select(self, session, p, npc, label: str) -> None:
        if label == "upgradenow":
            status = submit_upgrade(self.world, p)
        else:
            status = get_back_upgrade(self.world, p)
            if status == "full":
                # 原版 UserSelectGetBackUpgrade :2433-2436
                self.world.send_system(p, "对不起，您无法再携带了。")
                self._send_npc_close(session, npc.id)
                return
        r = self._engine().execute(p, npc, f"~@{label}_{status}")
        if not r.say_text and not r.options:
            # 脚本缺回话段时至少给出系统提示，不能让玩家对着空白框发呆。
            self.world.send_system(p, "武器升级暂不可用。")
        self._handle_npc_result(session, p, npc, r)
        # 原版 UpgradingList 每次增删都 SaveUpgradeItemList；这里同步落库，
        # 不能只等定时 persist（掉线/崩溃会丢武器）。
        self.persist(p)

    def _handle_npc_result(self, session, p, npc, r) -> None:
        w = self.world
        if r.moved and r.moved_map is not None:
            session.send_json(w.map_snapshot(p, "changeMap"))
            w.broadcast_entity_add(p)
            # SpaceMove 第二段：现身特效（260，原版 RM_SPACEMOVE_SHOW）
            w.space_move_show(p)
            return
        if r.closed:
            self._send_npc_close(session, npc.id)
            return
        o = {"type": "npcSay", "npcId": npc.id, "name": npc.name,
             "text": r.say_text, "options": list(r.options)}
        if r.shop_mode is not None:
            o["shop"] = r.shop_mode
            o["goods"] = w.goods(npc)
        elif r.repair_mode is not None:
            # 修理复用 npcSay 下发 shop 字段，前端据此开 dmRepair 模式的投放框。
            o["shop"] = r.repair_mode
        session.send_json(o)
        # 脚本 #ACT give/take 只改服务端金币/背包，引擎本身不下发；原版
        # ActionOfGiveItem 给金即 GoldChanged()（ObjNpc.pas:9001）、给物即
        # SendAddItem（:9028）。这里统一补一次全量背包+金币同步，否则脚本奖励
        # （如玛法领路人新手补助）服务端发了、客户端却看不到（Java 版同样漏了此步）。
        self.send_bag_update(p)
        # 仓库（原版 @storage → SM_SENDUSERSTORAGEITEM 开投放框；@getback →
        # SM_SAVEITEMLIST 开列表窗口，物品行点击即取回）
        if r.storage_mode == "deposit":
            session.send_json({"type": "storageOpen", "npcId": npc.id})
        elif r.storage_mode == "getback":
            # instance_json 全量字段口径（用户 2026-11-30 #4）：仓库取物面板要按
            # 行显示 _itemDesc 属性说明（stdMode/weight/needLevel 等），旧的
            # storage_json 精简字段不够。
            items = [p.instance_json(w, it) for it in p.storage]
            session.send_json({"type": "storageList", "npcId": npc.id,
                               "items": items})

    @staticmethod
    def _send_npc_close(session, npc_id: int) -> None:
        session.send_json({"type": "npcClose", "npcId": npc_id})

    # ---- 交易审计日志（需求 #17，用户 2026-12-13「手动买卖要能对账」）----

    def _npc_log(self) -> OpsLog:
        """惰性创建 NPC 交易审计写入器（mixin 的 ``__init__`` 不会被
        GameService 调用，与 ``_engine()`` 同一套懒加载写法）。
        总开关 ``ops.logEnabled`` + 分项 ``ops.npcLogEnabled`` 任一为 0 即不写。
        ``kind=npc_trade`` 在 ops_log._IMMEDIATE_KINDS 里 → 每笔立即落盘：
        它直接挂金币流水（gold_before/gold_after），进程被杀也不能留缺口；
        而这类事件只在玩家交互/挂机进城补给时发生，不是每 tick 刷屏，
        immediate 的 IO 成本可以接受（与股票 ``stock_op`` 同口径）。"""
        log = getattr(self, "_npc_audit_log", None)
        if log is None:
            cfg = getattr(self, "config", None)
            root = getattr(cfg, "ops_log_dir", None)
            if root is None:
                root = Path(__file__).resolve().parent.parent / "data" / "ops-logs"
            log = self._npc_audit_log = OpsLog(
                root, "npc",
                enabled=bool(getattr(cfg, "ops_log_enabled", 1)
                             and getattr(cfg, "ops_npc_log_enabled", 1)))
        return log

    def _npc_audit(self, p, npc, op: str, *, name: str = "", index: int = 0,
                   mi: int = 0, count: int = 1, unit: int = 0, total: int = 0,
                   gold_before: int = 0, ok: bool = True, why: str = "",
                   dura_before: int = 0, dura_after: int = 0) -> None:
        """一笔商店交易（buy/sell/repair/s_repair）→ 一条 ``npc_trade``。
        **被拒也留痕**（why 写拒绝原因）。整体吞掉一切异常：审计失败绝不
        影响交易回执（与 stock._audit 同一惯例）。"""
        try:
            gm = getattr(npc, "map", None) or getattr(p, "map", None)
            self._npc_log().event(
                "npc_trade",
                name=getattr(p, "name", "") or "",
                charId=int(getattr(p, "character_id", 0) or 0),
                account=str(getattr(getattr(p, "session", None),
                                    "account_name", "") or ""),
                npc=getattr(npc, "name", "") or "",
                npcId=int(getattr(npc, "id", 0) or 0),
                map=getattr(gm, "name", "") or "",
                op=op, item=name, index=int(index), mi=int(mi),
                count=int(count), unit=int(unit), total=int(total),
                gold_before=int(gold_before),
                gold_after=int(getattr(p, "gold", 0) or 0),
                dura_before=int(dura_before), dura_after=int(dura_after),
                ok=bool(ok), why=why)
        except Exception:
            pass

    def _audit_repair_denied(self, session, msg: dict, mode: str) -> None:
        """修理请求被静默丢弃也要留痕。``_npc_and_player``（:29-36）对
        「找不到人 / NPC 不存在 / 距离 >15 格」一律返回 (None, None) 且不
        报错，正常路径拿不到 p —— 这里只在**失败分支**补一次廉价反查，
        把拒绝原因写进日志，不改动成交逻辑本身。"""
        try:
            p = self.find_by_session(session)
            if p is None:
                return
            npc = self.world.npc(_int(msg, "npcId", -1))
            mi = _int(msg, "makeIndex", 0)
            # 尽力补上物品名/index：拒绝留痕也要能对账到具体那件装备
            found = p.bag_item(mi) if hasattr(p, "bag_item") else None
            t = (self.world.item_templates.get(int(found.get("index", 0)))
                 if found is not None else None)
            if npc is None:
                self._npc_audit(p, None, mode, mi=mi, index=_int(found, "index", 0)
                                if found else 0, name=getattr(t, "name", "") if t else "",
                                gold_before=int(getattr(p, "gold", 0) or 0),
                                ok=False, why="NPC 不存在")
                return
            self._npc_audit(p, npc, mode, mi=mi,
                            index=int(t.index) if t is not None else 0,
                            name=getattr(t, "name", "") if t is not None else "",
                            gold_before=int(getattr(p, "gold", 0) or 0),
                            ok=False, why=f"超出交易距离(>{15})")
        except Exception:
            pass

    def _buy_item(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        w = self.world
        npc = w.npc(_int(msg, "npcId", -1))
        if npc is None:
            return
        index = _int(msg, "index", -1)
        count = max(1, _int(msg, "count", 1))
        t = w.item_templates.get(index)
        gold_before = int(getattr(p, "gold", 0) or 0)
        if t is None:
            w.send_system(p, "物品不存在。")
            self._npc_audit(p, npc, "buy", index=index, count=count,
                            gold_before=gold_before, ok=False, why="物品不存在")
            return
        # 原版 ``TMerchant.ClientBuyItem``（ObjNpc.pas:1939-1969）只在
        # m_GoodsList（= [goods] 补货出来的清单）里找商品，并用
        # GetUserPrice(GetUserItemPrice(...)) 定价。旧实现允许买**任意**
        # StdItems 模板，且 _buy_price 找不到就退回 t.price，导致「本店
        # 能买到的武器比原版多、还全是原价」。这里收紧到货单。
        goods = w.goods(npc)
        g = next((row for row in goods if row["index"] == index), None)
        if g is None:
            w.send_system(p, "本店不卖这个物品。")
            self._npc_audit(p, npc, "buy", name=t.name, index=index,
                            count=count, unit=int(g["price"]) if g else 0,
                            gold_before=gold_before, ok=False, why="本店不卖这个物品")
            return
        total = g["price"] * count
        if p.gold < total:
            w.send_system(p, "金币不足。")
            self._npc_audit(p, npc, "buy", name=t.name, index=index,
                            count=count, unit=int(g["price"]), total=int(total),
                            gold_before=gold_before, ok=False, why="金币不足")
            return
        if len(p.bag) + count > BAG_SIZE:
            w.send_system(p, "背包已满，无法购买。")
            self._npc_audit(p, npc, "buy", name=t.name, index=index,
                            count=count, unit=int(g["price"]), total=int(total),
                            gold_before=gold_before, ok=False,
                            why=f"背包已满({len(p.bag)}/{BAG_SIZE})")
            return
        p.gold -= total
        w.give_item(p, t.name, count)
        w.send_system(p, f"购买了 {t.name} x{count}，花费 {total} 金币。")
        self._npc_audit(p, npc, "buy", name=t.name, index=index, count=count,
                        unit=int(g["price"]), total=int(total),
                        gold_before=gold_before, ok=True)
        self.send_bag_update(p)

    def _get_item_price(self, npc, t) -> int:
        """原版 ``GetItemPrice``（ObjNpc.pas:999-1024）：

        该店补货清单里的物品 → 价表价 ``Round(Price * 1.1)``（CheckItemPrice）；
        不在清单但 StdMode 在 ``+N``（m_ItemTypeList）里 → ``StdItem.Price``；
        都不满足 → ``-1``（NPC 不收）。
        """
        for g in self.world.goods(npc):
            if g["index"] == t.index:
                return delphi_round(t.price * 1.1)
        types = getattr(getattr(npc, "script", None), "item_types", None)
        if types and t.stdMode not in types:
            return -1
        return t.price

    def _user_item_price(self, npc, t, it) -> int:
        """原版 ``TMerchant.GetUserItemPrice``（ObjNpc.pas:1838-1919）逐行直译。

        在 GetItemPrice 基础上按耐久折价（StdMode > 4 且 DuraMax > 0 才进入）：
        - StdMode 40 肉：耐久 = 肉品质（ApplyMeatQuality 写入）；品质 = DuraMax
          时卖最贵，偏低打折，超过 DuraMax 反而暴跌（原版 else 分支就是减价，
          照抄）。
        - StdMode 43 矿：UserDuraMax 强制 ≥10000，纯度同上逻辑（超上限按 1.3 倍）。
        - 其余 StdMode > 4（武器装备）：升级点数 btValue[0..7] 加价（本项目
          btValue 载体是怪物普通极品的 add* 字段，白板恒 0 跳过）→ 按
          DuraMax 比例折算 → 磨损折旧。
        肉/矿走完自身分支后还会再走一遍装备折旧段（原版三个 if 顺序执行），
        属原版行为，照抄。
        """
        n10 = self._get_item_price(npc, t)
        if n10 <= 0:
            return n10
        it = it or {}
        dura = int(it.get("durability", t.duraMax) or 0)
        dumax = int(it.get("durabilityMax", t.duraMax) or 0)
        if t.stdMode > 4 and t.duraMax > 0 and dumax > 0:
            if t.stdMode == 40:                       # 肉（:1855-1865）
                if dura <= dumax:
                    n20 = n10 / 2.0 / dumax * (dumax - dura)
                    n10 = max(2, delphi_round(n10 - n20))
                else:
                    n10 += delphi_round(n10 / dumax * 2.0 * (dumax - dura))
            if t.stdMode == 43:                       # 矿（:1867-1878）
                if dumax < 10000:
                    dumax = 10000                     # 原版直接改 UserItem.DuraMax
                if dura <= dumax:
                    n20 = n10 / 2.0 / dumax * (dumax - dura)
                    n10 = max(2, delphi_round(n10 - n20))
                else:
                    n10 += delphi_round(n10 / dumax * 1.3 * (dumax - dura))
            if t.stdMode > 4:                         # 装备折旧段（:1880-1915）
                # n14 = 升级/极品属性点 btValue[0..7]（原版 :1882-1907）：
                # 实例的 add* 字段即 btValue 的解码形态（怪物普通极品，
                # world_extra.monster_drop_instance）。武器 5/6：btValue[6]
                # （攻速侧 addMacMax）>10 计 (值-10)*2、≤10 计 0，其余求和
                # （原版 if (nC<>4) or (nC<>9) 恒真，b0..b7 全走，照抄）；
                # 非装备：b0..b7 直接求和。命中后 ``n10 := n10 div 5 * n14``
                # 是**替换**（每点 20%），不是加法——原版 :1908-1911。
                if t.stdMode in (5, 6):
                    speed_add = int(it.get("addMacMax", 0) or 0)
                    n14 = sum(int(it.get(k, 0) or 0) for k in
                              ("addDcMax", "addMcMax", "addScMax", "addAcMax",
                               "addAcMin", "addMacMin", "addSource"))
                    if speed_add > 10:
                        n14 += (speed_add - 10) * 2
                else:
                    n14 = sum(int(it.get(k, 0) or 0) for k in
                              ("addAcMax", "addMacMax", "addDcMax", "addMcMax",
                               "addScMax", "addAcMin", "addMacMin", "addSource"))
                if n14 > 0:
                    n10 = n10 // 5 * n14
                n10 = delphi_round(n10 / t.duraMax * dumax)
                n20 = n10 / 2.0 / dumax * (dumax - dura)
                n10 = max(2, delphi_round(n10 - n20))
        return n10

    def _sell_price(self, npc, t, it=None) -> int:
        """原版 ``ClientSellItem``（ObjNpc.pas:2156）：
        ``nPrice := GetSellItemPrice(GetUserItemPrice(UserItem))``，
        即 ``Round(GetUserItemPrice / 2.0)``（GetSellItemPrice :2127-2130）。
        ``<=0`` → 卖不掉（sellPrice 下发 0，客户端显示「???? 金币」）。
        """
        n10 = self._user_item_price(npc, t, it)
        if n10 <= 0:
            return -1
        return delphi_round(n10 / 2.0)

    def _query_sell_price(self, session, msg: dict) -> None:
        """原版 CM_MERCHANTQUERYSELLPRICE → SM_SENDBUYPRICE。

        客户端把物品放进出售框后立刻问价，界面上显示「价格: N 金币」；
        不实现的话玩家得先把物品卖掉才知道能卖多少。
        """
        p = self.find_by_session(session)
        if p is None:
            return
        w = self.world
        npc = w.npc(_int(msg, "npcId", -1))
        if npc is None:
            return
        found = p.bag_item(_int(msg, "makeIndex", -1))
        if found is None:
            return
        t = w.item_templates.get(int(found.get("index", 0)))
        if t is None:
            return
        # 原版：价格 <= 0 时下发 0，客户端显示「???? 金币」
        session.send_json({"type": "sellPrice", "npcId": npc.id,
                           "makeIndex": int(found.get("makeIndex", 0)),
                           "price": max(0, self._sell_price(npc, t, found))})

    def _sell_item(self, session, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        w = self.world
        npc = w.npc(_int(msg, "npcId", -1))
        if npc is None:
            return
        mi = _int(msg, "makeIndex", -1)
        gold_before = int(getattr(p, "gold", 0) or 0)
        found = p.bag_item(mi)
        if found is None:
            w.send_system(p, "物品不存在。")
            self._npc_audit(p, npc, "sell", mi=mi, gold_before=gold_before,
                            ok=False, why="背包里没有该物品")
            return
        t = w.item_templates.get(int(found.get("index", 0)))
        if t is None:
            self._npc_audit(p, npc, "sell", index=_int(found, "index", 0),
                            mi=int(found.get("makeIndex", 0)),
                            gold_before=gold_before, ok=False, why="模板不存在")
            return
        # 原版 ClientSellItem：GetSellItemPrice 为 0 时直接不成交（连提示都没有，这里补一句）
        price = self._sell_price(npc, t, found)
        if price <= 0:
            w.send_system(p, "这个物品卖不出价钱。")
            self._npc_audit(p, npc, "sell", name=t.name, index=t.index,
                            mi=int(found.get("makeIndex", 0)),
                            gold_before=gold_before, ok=False, why="卖不出价钱")
            return
        p.bag.remove(found)
        p.clear_quick_ref(int(found.get("makeIndex", 0)))
        p.gold += price
        w.send_system(p, f"出售了 {t.name}，获得 {price} 金币。")
        self._npc_audit(p, npc, "sell", name=t.name, index=t.index,
                        mi=int(found.get("makeIndex", 0)), count=1,
                        unit=int(price), total=int(price),
                        gold_before=gold_before, ok=True)
        self.send_bag_update(p)

    # ---- 修理（CM_MERCHANTQUERYREPAIRCOST=1024 / CM_USERREPAIRITEM=1023）----

    @staticmethod
    def _repair_allowed(npc, mode: str) -> bool:
        """原版 ``m_boRepair`` / ``m_boS_repair`` 由脚本头 ``(@buy @sell @repair)``
        声明（LocalDB.pas:3240-3250），``ClientRepairItem``（ObjNpc.pas:2431-2438）
        再校验一次。部分 1.80 脚本没有能力头，退化为「有对应段 / 是商人」，
        避免点了 <修理/@repair> 链接却什么都不发生。
        """
        script = getattr(npc, "script", None)
        if script is None:
            return False
        abilities = getattr(script, "abilities", None)
        if abilities:
            return mode in abilities
        if script.section(mode) is not None:
            return True
        return bool(getattr(npc, "merchant", False))

    def _repair_price(self, npc, t, it, mode: str) -> int:
        """原版 ``ClientQueryRepairCost``（ObjNpc.pas:2392-2420）与
        ``ClientRepairItem``（:2422-2491）：

        ``nPrice := GetUserPrice(GetUserItemPrice(UserItem))``，
        ``nRepairPrice := Round(nPrice div 3 / DuraMax * (DuraMax - Dura))``；
        特殊修理 ``nPrice := nPrice * nSuperRepairPriceRate(3)``。
        ``DuraMax <= Dura``（没磨损）或 StdMode=43（矿石）→ 不可修（-1）。
        """
        if not self._repair_allowed(npc, mode):
            return -1
        dura = int(it.get("durability", 0) or 0)
        dura_max = int(it.get("durabilityMax", 0) or 0)
        if dura_max <= dura or t.stdMode == 43:
            return -1
        n_price = self._user_item_price(npc, t, it)
        if n_price <= 0:
            return -1
        if mode == "s_repair":
            n_price *= 3
        price = (delphi_round((n_price // 3) / dura_max * (dura_max - dura))
                 if dura_max > 0 else n_price)
        return max(1, price)

    def _repair_find(self, session, msg: dict):
        """修理只认**背包里**的物品：原版 ClientRepairItem 在 m_ItemList
        （背包）里按 MakeIndex 找 UserItem，身上的 m_UseItems 不在其中，
        所以要先卸下装备才能修（ObjBase.pas:24653-24681）。"""
        p, npc = self._npc_and_player(session, msg)
        if p is None or npc is None:
            return None, None, None, None
        found = p.bag_item(_int(msg, "makeIndex", -1))
        if found is None:
            self.world.send_system(p, "请先把要修理的装备放进背包。")
            return p, npc, None, None
        t = self.world.item_templates.get(int(found.get("index", 0)))
        return p, npc, found, t

    def _query_repair_cost(self, session, msg: dict) -> None:
        mode = "s_repair" if _str(msg, "mode") == "s_repair" else "repair"
        p, npc, found, t = self._repair_find(session, msg)
        if p is None or npc is None or found is None or t is None:
            return
        # 原版 SM_SENDREPAIRCOST 与卖价共用客户端那一行「价格: N 金币」
        # （ClMain.pas:5177-5183），因此复用 sellPrice 消息类型。
        session.send_json({"type": "sellPrice", "npcId": npc.id,
                           "makeIndex": int(found.get("makeIndex", 0)),
                           "price": max(0, self._repair_price(npc, t, found, mode))})

    def _repair_item(self, session, msg: dict) -> None:
        mode = "s_repair" if _str(msg, "mode") == "s_repair" else "repair"
        p, npc, found, t = self._repair_find(session, msg)
        if p is None or npc is None:
            # 超距/NPC 不存在/掉线：handler 静默丢弃，这里只补审计留痕
            self._audit_repair_denied(session, msg, mode)
            return
        if found is None or t is None:
            self._npc_audit(p, npc, mode,
                            name=getattr(t, "name", "") if t is not None else "",
                            index=_int(found, "index", 0) if found else 0,
                            mi=_int(msg, "makeIndex", 0),
                            gold_before=int(getattr(p, "gold", 0) or 0),
                            ok=False, why="装备不在背包（身上件需先卸下）")
            return
        w = self.world
        gold_before = int(getattr(p, "gold", 0) or 0)
        dura_before = int(found.get("durability", 0) or 0)
        price = self._repair_price(npc, t, found, mode)
        ok = price >= 0 and p.gold >= price
        if ok:
            dura = int(found.get("durability", 0) or 0)
            dura_max = int(found.get("durabilityMax", 0) or 0)
            p.gold -= price
            if mode == "s_repair":
                # 特殊修理：不掉上限、直接补满（ObjNpc.pas:2476-2480）
                found["durability"] = dura_max
            else:
                # 普通修理：Dec(DuraMax, (DuraMax-Dura) div 30) 后 Dura := DuraMax
                # （ObjNpc.pas:2482-2486）——注意与修复油「单次最多 +5000」不同。
                new_max = max(0, dura_max - (dura_max - dura) // 30)
                found["durabilityMax"] = new_max
                found["durability"] = new_max
            w.send_system(p, f"修理了 {t.name}，花费 {price} 金币。")
            self._npc_audit(p, npc, mode, name=t.name, index=t.index,
                            mi=int(found.get("makeIndex", 0)), count=1,
                            unit=int(price), total=int(price),
                            gold_before=gold_before, ok=True,
                            dura_before=dura_before,
                            dura_after=int(found.get("durability", 0) or 0))
            self.send_bag_update(p)
        elif price < 0:
            w.send_system(p, "这个物品无法修理。")
            self._npc_audit(p, npc, mode, name=t.name, index=t.index,
                            mi=int(found.get("makeIndex", 0)),
                            gold_before=gold_before, ok=False,
                            why="该物品无法修理(不经销/无磨损/矿石)",
                            dura_before=dura_before, dura_after=dura_before)
        else:
            w.send_system(p, "金币不足，无法修理。")
            self._npc_audit(p, npc, mode, name=t.name, index=t.index,
                            mi=int(found.get("makeIndex", 0)),
                            unit=int(price), total=int(price),
                            gold_before=gold_before, ok=False, why="金币不足",
                            dura_before=dura_before, dura_after=dura_before)
        # 原版 SM_USERREPAIRITEM_OK/FAIL 都清掉 g_SellDlgItemSellWait
        # （ClMain.pas:5185-5200），前端据此清空投放框。
        session.send_json({"type": "repairResult", "ok": ok,
                           "makeIndex": int(found.get("makeIndex", 0))})
