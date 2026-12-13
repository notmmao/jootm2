"""游戏服务门面：WebSocket JSON 消息分派 + REST 管理接口。

对应 Java 侧 ``GameService``。Java switch 的 46 个分支已全部迁移，按领域拆分到
``handlers_items / handlers_npc / handlers_combat / handlers_social`` 四个 mixin，
本文件保留账号/角色/进图/移动/聊天/登出这些主干与统一分派。

所有 handler 都在 asyncio 单事件循环内同步执行，等价于 Java 的
``synchronized (world.lock)``，无需额外加锁。
"""
from __future__ import annotations

import json
import random
import time
from collections import Counter
from typing import Any, Callable

from .config import GM_ACCOUNTS, PROJECT_ROOT, ServerConfig
from .db import Database
from .afk import OfflineAgentManager, claim_gift
from .afk_dash import AfkDash
from .stock import StockService
from .exchange import ExchangeService
from .forge import ForgeService


class _DashClaimProxy:
    """网页签到用的轻量角色替身：claim_gift 只读 character_id（账本在库），
    不碰会话/位置——角色不必在线也能完成与游戏内完全同池的领取。"""
    __slots__ = ("character_id", "name")

    def __init__(self, character_id: int, name: str):
        self.character_id = int(character_id)
        self.name = name
from .bots import BotManager
from .ops_log import OpsLog
from .upgrade_log import UpgradeLog
from .autopilot import (DEFAULT_PRESET, MANUAL_TYPES, PRESETS, AutoPilotManager,
                        normalize_preset)
from .handlers_combat import COMBAT_TYPES, CombatHandlers
from .handlers_items import ITEM_TYPES, ItemHandlers
from .handlers_npc import NPC_TYPES, NpcHandlers
from .handlers_social import SocialHandlers, SOCIAL_TYPES
from .templates import dumps
from .util import RED_NAME_PK_POINT, U_DRESS, U_WEAPON
from .version import load_version
from .weapon_upgrade import BODYLUCKUNIT
from . import weekend, holiday, auth_token
from .mod_logic import ModLogic
from .world import (BAG_SIZE, GameWorld, Monster, Player, SIGHT_RANGE,
                    direction_toward, encode, normalize_exp, now_ms)
from .world_extra import (BODY_LEATHERY, BUTCH_INTERVAL_MS, BUTCH_WEAR_MAX,
                          BUTCH_WEAR_MIN, CORPSE_MS)

MAX_CHARS_PER_ACCOUNT = 2

# 46 个 Java switch 分支全部有对应实现。
MIGRATED_TYPES = frozenset({
    "ping", "login", "tokenLogin", "register", "listCharacters", "createCharacter",
    "deleteCharacter", "enterGame", "noticeOk", "move", "say", "logout",
    "backToSelect", "butch", "autopilot",
    # 离线修炼（docs/OFFLINE-AFK-PLAN.md §3）：info/start/stop 单入口。
    "afk",
}) | ITEM_TYPES | NPC_TYPES | COMBAT_TYPES | SOCIAL_TYPES

PENDING_TYPES: frozenset[str] = frozenset()
ALL_TYPES = MIGRATED_TYPES


def _str(msg: dict, key: str) -> str | None:
    v = msg.get(key)
    return v if isinstance(v, str) else None


def _int(msg: dict, key: str, default: int = 0) -> int:
    v = msg.get(key)
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float)):
        return int(v)
    if isinstance(v, str):
        try:
            return int(v.strip())
        except ValueError:
            return default
    return default


def _error(msg_type: str, text: str) -> dict:
    return {"type": msg_type, "ok": False, "error": text}


def _load_skills(raw: str) -> dict[int, dict]:
    """兼容两种落盘格式：``{magicId:{level,train,key}}`` 与旧的 ``{magicId:level}``。"""
    out: dict[int, dict] = {}
    try:
        obj = json.loads(raw or "{}")
    except (ValueError, TypeError):
        return out
    if not isinstance(obj, dict):
        return out
    for k, v in obj.items():
        try:
            mid = int(k)
        except ValueError:
            continue
        if isinstance(v, dict):
            out[mid] = {"level": _int(v, "level"), "train": _int(v, "train"),
                        "key": _int(v, "key")}
        elif isinstance(v, (int, float)):
            out[mid] = {"level": int(v), "train": 0, "key": 0}
    return out


class GameService(ItemHandlers, NpcHandlers, CombatHandlers, SocialHandlers):
    def __init__(self, config: ServerConfig, db: Database):
        self.config = config
        self.db = db
        self.world = GameWorld(config, db)
        # 服务器运维日志（用户 2026-11-29）：GM 操作与怪物掉落分开存。
        # 世界侧也挂同一份 drop 日志，掉落打点在 world_extra 里。
        ops_on = getattr(config, "ops_log_enabled", 1)
        self.gm_log = OpsLog(config.ops_log_dir, "gm",
                             enabled=bool(ops_on and getattr(config, "ops_gm_log_enabled", 1)))
        self.world.drop_log = OpsLog(config.ops_log_dir, "drop",
                                     enabled=bool(ops_on and getattr(config, "ops_drop_log_enabled", 1)))
        # 武器升级流水（用户 2026-11-30）：申请/取回/鉴定三个节点各记一条，
        # 挂 world 侧供 weapon_upgrade 的纯逻辑取用；日志失败由其内部吞掉。
        self.world.upgrade_log = UpgradeLog(
            config.upgrade_log_dir,
            enabled=bool(getattr(config, "upgrade_log_enabled", 1)))
        self.started_at = now_ms()
        self.pending_hits: Counter[str] = Counter()
        self._reported_pending: set[str] = set()
        # 在线托管：进程内实例，绝不落库；on_disconnect 是唯一清理点。
        self.autopilot = AutoPilotManager(self)
        # 离线修炼代理（docs/OFFLINE-AFK-PLAN.md）：下线接管、登录交还、
        # 重启续挂都由它管理；余额/会话/报告落库走 db 的 afk 三表。
        self.afk = OfflineAgentManager(self)
        # 挂机后台高级功能（docs/AFK-ADVANCED-PLAN.md，2026-12-10）：
        # 纯视图层（门禁/聚合/事件流），对内核只调 remote_start 一个原语。
        self.afk_dash = AfkDash(self)
        # 股票模拟盘（docs/STOCK-TRADE-PLAN-20261212.md）：仅网页后台可见，
        # 行情按 trade_date 去重、股币账本落独立表，不碰游戏主界面经济。
        self.stock = StockService(self)
        # 离线交易所（docs/EXCHANGE-PLAN-20261213.md）：网页后台服务，复用
        # dash token + charId 鉴权；上架/下架/买入都要求角色完全离线。
        self.exchange = ExchangeService(self)
        # 矿石锻造（docs/FORGE-PLAN-20261213.md，需求 #21）：afk.html 后台专用，
        # 复用 dash token + charId；只改角色装备 DB 字段并扣矿石，不开新表。
        self.forge = ForgeService(self)
        # AI Bot 玩家（活跃气氛的假人，§4）：gamedata/bots.json 配置，不落库。
        # 生成时机在 __main__.py（world/notice 等就绪后调 bots.rebuild()）。
        self.bots = BotManager(self, PROJECT_ROOT / "gamedata" / "bots.json")
        # mod 逻辑钩子（一次性通用入口）：mod.json 声明 logic 的 mod 在此加载，
        # 活动逻辑全在 mod 目录；没有声明的 mod 零行为变化。加载异常已被内部吞掉。
        self.mod_logic = ModLogic()
        self.mod_logic.load(config.mods, self)
        # 周末双倍活动：初始状态即进程启动时的状态（停机期间翻转不补广播）。
        self.weekend_active = weekend.is_active(config)
        # 法定节假日双倍经验：同上，独立跟踪状态翻转。
        self.holiday_active = holiday.is_active(config)
        self._handlers: dict[str, Callable[[Any, dict], None]] = {
            # 账号 / 角色 / 场景主干
            "ping": self._ping,
            "login": self._login,
            "tokenLogin": self._token_login,
            "register": self._register,
            "listCharacters": self._list_characters,
            "createCharacter": self._create_character,
            "deleteCharacter": self._delete_character,
            "enterGame": self._enter_game,
            "noticeOk": self._notice_ok,
            "move": self._move,
            "say": self._say,
            "logout": self._logout,
            "backToSelect": self._back_to_select,
            "butch": self._butch,
            "autopilot": self._autopilot,
            "afk": self._afk,
            # 物品 / 背包 / 装备 / 快捷栏
            "pickup": self._pickup,
            "useItem": self._use_item,
            "takeOnItem": self._take_on_item,
            "takeOffItem": self._take_off_item,
            "quickSlot": self._quick_slot,
            "drop": self._drop,
            # 原版 CM_DROPGOLD（ClMain.pas:3759 SendDropGold → ObjBase.pas:4771）
            "dropGold": self._drop_gold,
            "moveItem": self._move_item,
            "magicKeyChange": self._magic_key_change,
            # NPC / 商店
            "npcTalk": self._npc_talk,
            "npcSelect": self._npc_select,
            "buyItem": self._buy_item,
            "sellItem": self._sell_item,
            # 原版 CM_QUERYSELLPRICE（ClMain.pas:3683 SendQueryPrice）→ SM_SENDBUYPRICE
            "querySellPrice": self._query_sell_price,
            # 原版 CM_MERCHANTQUERYREPAIRCOST / CM_USERREPAIRITEM（Grobal2.pas:131-132）
            "queryRepairCost": self._query_repair_cost,
            "repairItem": self._repair_item,
            # 战斗 / 技能
            "attack": self._attack,
            "dirAttack": self._dir_attack,
            "castMagic": self._cast_magic,
            # 行会 / 攻城
            "createGuild": self._create_guild,
            "joinGuild": self._join_guild,
            "leaveGuild": self._leave_guild,
            "guildInfo": self._guild_info,
            "guildChat": self._guild_chat,
            "siege": self._siege,
            "guildWar": self._guild_war,
            "guildAlly": self._guild_ally,
            # 组队
            "partyInvite": self._party_invite,
            "partyAccept": self._party_accept,
            "partyReject": self._party_reject,
            "partyLeave": self._party_leave,
            "partyChat": self._party_chat,
            "partyInfo": self._party_info,
            # 多人扩展：在线列表 / 查看他人装备（Ctrl+右键，原版 CM_QUERYUSERSTATE）
            "onlineList": self._online_list,
            "queryUserState": self._query_user_state,
            # GM 辅助：大地图当前图玩家快照 / 在线列表传送（服务端判 is_gm）
            "gmMapPlayers": self._gm_map_players,
            "gmTeleportTo": self._gm_teleport_to,
            # 仓库
            "storageOpen": self._storage_open,
            "storageStore": self._storage_store,
            "storageTake": self._storage_take,
            # 交易
            "tradeRequest": self._trade_request,
            "tradeAccept": self._trade_accept,
            "tradeReject": self._trade_reject,
            "tradeCancel": self._trade_cancel,
            "tradeAddItem": self._trade_add_item,
            "tradeRemoveItem": self._trade_remove_item,
            "tradeAddGold": self._trade_add_gold,
            "tradeSetGold": self._trade_set_gold,
            "tradeConfirm": self._trade_confirm,
        }
        if set(self._handlers) != set(MIGRATED_TYPES):
            raise RuntimeError("消息分派表与 MIGRATED_TYPES 不一致")
        missing = MIGRATED_TYPES - self._handlers.keys()
        if missing:
            raise RuntimeError(f"MIGRATED_TYPES 中有未实现的 handler: {sorted(missing)}")

    # ---- 消息入口 -------------------------------------------------------

    def on_message(self, session: Any, text: str) -> None:
        try:
            msg = json.loads(text)
        except (ValueError, TypeError):
            return
        if not isinstance(msg, dict):
            return
        msg_type = msg.get("type")
        if not isinstance(msg_type, str):
            return
        # 原版 m_boDeath：死亡后停在黑白屏，只能聊天 / 返回角色选择 / 退出，
        # 不能走动、攻击、施法、吃药、买东西（服务端一并拦，防止绕过客户端）。
        owner = None
        if msg_type not in ("ping", "login", "tokenLogin", "register", "listCharacters",
                            "createCharacter", "deleteCharacter", "enterGame",
                            "noticeOk", "say", "logout", "backToSelect"):
            owner = self.find_by_session(session)
            if owner is not None and getattr(owner, "dead", False):
                return
        # 在线托管「手动优先」：收到任何手动游戏动作立即暂停（服务端为准，
        # 前端另有一份停发/提示）。托管自身是直接调 handler 而非走 on_message，
        # 因此不会误伤自己的动作；聊天/社交不在 MANUAL_TYPES 里，边聊天边托管
        # 不会被打断。
        if msg_type in MANUAL_TYPES:
            if owner is None:
                owner = self.find_by_session(session)
            if owner is not None:
                self.autopilot.pause(owner)
                # 维护独立于托管，同样「手动优先」：玩家一动就中断维护
                # （脱下待修的装备由 abort_maint 兜底穿回）。
                self.autopilot.abort_maint(owner)
        handler = self._handlers.get(msg_type)
        if handler is not None:
            try:
                handler(session, msg)
            except Exception as e:  # 单条消息出错不能拖垮整个 loop
                print(f"[ws] handler {msg_type} failed: {type(e).__name__}: {e}")
            return
        if msg_type in PENDING_TYPES:
            self.pending_hits[msg_type] += 1
            if msg_type not in self._reported_pending:
                self._reported_pending.add(msg_type)
                print(f"[migration] '{msg_type}' not ported yet (ignored, Java switch parity)")

    def on_disconnect(self, session: Any) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        # 托管生命周期的唯一清理点：登出 / 退回选角 / 断线全部汇合于此。
        # 只清内存实例，不写任何状态到库，重登必须玩家显式再开一次。
        self.autopilot.on_disconnect(p)
        # 社交会话清理：取消交易并退还双方物品/金币，
        # 否则对方窗口卡死、交易栏物品随断线凭空消失。
        # 断线**不再退队**（本服定制 2026-12-10，用户拍板「离线保持组队关系」）：
        # 原版 Finalize 会 DelGroupMember（ObjBase.pas:8836-8840），这里保留
        # Party（以名字为跨会话稳定键），重登在 _do_enter 重绑归队；队友面板
        # 由 tick_extra 的 500ms 快照自动把 TA 变成「某某 [离线]」。
        # 玩家显式 partyLeave 仍是真退队，队长退队照常解散。
        self.world.party_invites.pop(p.id, None)
        # 清掉本人发出但对方还没接受的邀请，避免对方稍后点接受时
        # 又把已掉线的自己拉进新队。
        self.world.party_invites = {
            k: v for k, v in self.world.party_invites.items() if v != p.id}
        self.world.trade_requests.pop(p.id, None)
        trade = self.world.trades.get(p.id)
        if trade is not None:
            self._trade_cancel_session(trade)
        # 离线修炼分叉点：配置了计划的角色不退场，换 NullSession 继续打怪。
        # 接管成功时角色数据不在此处 persist——停机结算时统一落库。
        if self.afk.promote(p):
            return
        self.persist(p)
        self.world.remove_player(p)
        self.world.broadcast_around(p.map, {"type": "entityRemove", "id": p.id},
                                   p.x, p.y, SIGHT_RANGE)

    def find_by_session(self, session: Any) -> Player | None:
        return next((p for p in self.world.players() if p.session is session), None)

    # ---- 账号 / 角色 ----------------------------------------------------

    @staticmethod
    def _ping(session: Any, msg: dict) -> None:
        session.send_text('{"type":"pong"}')

    def _register(self, session: Any, msg: dict) -> None:
        username, password = _str(msg, "username"), _str(msg, "password")
        if username is None or len(username) < 2 or password is None or len(password) < 4:
            session.send_json(_error("registerResult", "账号至少2位，密码至少4位。"))
            return
        account = self.db.register(username, password)
        if account is None:
            session.send_json(_error("registerResult", "账号已存在。"))
        else:
            session.send_json({"type": "registerResult", "ok": True})

    def _login(self, session: Any, msg: dict) -> None:
        username, password = _str(msg, "username"), _str(msg, "password")
        if username is None or password is None:
            session.send_json(_error("loginResult", "请输入账号和密码。"))
            return
        account = self.db.authenticate(username, password)
        if account is None:
            session.send_json(_error("loginResult", "账号或密码错误。"))
        else:
            self._finish_login(session, account)

    def _token_login(self, session: Any, msg: dict) -> None:
        """免密登录：校验前端存的签名 token（不存密码），成功即沿用登录流程。"""
        token = _str(msg, "token")
        payload = auth_token.verify(token) if token else None
        if payload is None:
            session.send_json(_error("loginResult", "登录已过期，请重新输入密码。"))
            return
        account = self.db.account_by_id(payload["uid"])
        # token 里的用户名必须与库中一致（防改用别人的 uid）。
        if account is None or account.username != payload["u"]:
            session.send_json(_error("loginResult", "登录已过期，请重新输入密码。"))
            return
        self._finish_login(session, account)

    def _finish_login(self, session: Any, account: Any) -> None:
        """登录成功统一出口：写会话 + 回包带 token（用户名也带上供前端记住）。"""
        session.account_id = account.id
        session.account_name = account.username
        session.send_json({"type": "loginResult", "ok": True,
                           "token": auth_token.issue(account.id, account.username),
                           "username": account.username})

    def _list_characters(self, session: Any, msg: dict) -> None:
        if session.account_id <= 0:
            return
        # 附带角色上次下线的地图坐标：客户端在选角界面就能预取该图首屏纹理，
        # 避免 enterGame 之后才临时下载几十个 WIL 分片（公网卡 6 秒超时兜底）。
        chars = []
        for c in self.db.list_characters(session.account_id):
            x, y = c.get("x"), c.get("y")
            chars.append({"name": c["name"], "sex": c["sex"], "hair": c["hair"],
                          "job": c["job"], "level": c["level"],
                          "map": c.get("map_name") or self.world.default_map.name,
                          "x": self.world.start_x if x is None else x,
                          "y": self.world.start_y if y is None else y})
        session.send_json({"type": "characterList", "characters": chars})

    def _create_character(self, session: Any, msg: dict) -> None:
        if session.account_id <= 0:
            return
        result = "createCharacterResult"
        name = _str(msg, "name")
        name = name.strip() if name else ""
        sex = _int(msg, "sex", 0)
        hair = _int(msg, "hair", 0)
        job = max(0, min(2, _int(msg, "job", 0)))
        if not name or len(name) > 14:
            session.send_json(_error(result, "名字长度需为1-14个字符。"))
            return
        if self.db.name_exists(name):
            session.send_json(_error(result, "该名字已被使用。"))
            return
        if len(self.db.list_characters(session.account_id)) >= MAX_CHARS_PER_ACCOUNT:
            session.send_json(_error(result, "角色数量已达上限。"))
            return

        base_hp, base_mp = (26, 16, 18), (12, 20, 16)
        world = self.world
        # 原版 ObjBase.pas:16400-16425（m_boNewHuman 分支）：新角色发
        # 蜡烛 / 金创药(小量) / 木剑 / 布衣(男|女)，用的是 !Setup.txt 的
        # Candle / BasicDrug / WoodenSword / ClothsMan / ClothsWoman 五个名字。
        # 原版只是塞进背包让玩家自己穿；这里把布衣与木剑直接落到装备槽，
        # 否则 1 级角色一进游戏就是光身子（用户反馈）。
        outfit = "布衣(男)" if sex == 0 else "布衣(女)"
        starter = (("蜡烛", -1), ("金创药(小量)", -1),
                   ("木剑", U_WEAPON), (outfit, U_DRESS))
        items: list[dict] = []
        for item_name, slot in starter:
            t = world.item_template_by_name(item_name)
            if t is None:
                continue
            items.append({
                "makeIndex": world.next_item_make_index(), "index": t.index,
                "durability": t.duraMax, "durabilityMax": t.duraMax,
                "lucky": 0, "slot": slot,
            })
        starter_magic = 3 if job == 0 else (1 if job == 1 else 2)
        rec = {
            "account_id": session.account_id, "name": name,
            "sex": sex, "hair": hair, "job": job, "level": 1, "exp": 0,
            "map_name": world.default_map.name, "x": world.start_x, "y": world.start_y,
            "dir": 4, "hp": base_hp[job], "mp": base_mp[job], "gold": 0,
            "home_map": world.default_map.name, "home_x": world.start_x,
            "home_y": world.start_y,
            "items": items, "storage": [], "quick_slots": [0] * 6,
            "skills": dumps({str(starter_magic): {"level": 0, "train": 0}}),
            "created_at": now_ms(),
        }
        cid = self.db.insert_character(rec)
        # 新号赠送离线修炼时长（已拍板；余额走 character_afk 独立表）。
        self.db.ensure_afk_row(cid, self.config.afk_newbie_minutes)
        session.send_json({"type": result, "ok": True})

    def _delete_character(self, session: Any, msg: dict) -> None:
        if session.account_id <= 0:
            return
        name = _str(msg, "name")
        if name is None or self.world.player(name) is not None:
            session.send_json(_error("deleteCharacterResult", "无法删除（角色在线或名字无效）。"))
            return
        self.db.delete_character(session.account_id, name)
        session.send_json({"type": "deleteCharacterResult", "ok": True})

    # ---- 进入游戏 -------------------------------------------------------

    def _validate_enter(self, session: Any, name: str) -> str | None:
        if session.account_id <= 0:
            return "未登录。"
        rec = self.db.find_character(name)
        if rec is None or rec["account_id"] != session.account_id:
            return "角色不存在。"
        # 离线修炼中的角色：先结算交还（写报告/退余额/退场）再放行登录。
        # 休整等刷新期间角色已退出世界，takeover 会按名字找到那份会话，
        # 因此这里不能先查 world.player 才调用。
        if self.afk.takeover(name):
            return None
        if self.world.player(name) is not None:
            return "该角色已在线。"
        return None

    def _enter_game(self, session: Any, msg: dict) -> None:
        name = _str(msg, "name")
        if name is None:
            return
        err = self._validate_enter(session, name)
        if err is not None:
            session.send_json(_error("enterGameResult", err))
            return
        session.send_json({"type": "notice", "lines": list(self.world.notice_lines)})

    def _notice_ok(self, session: Any, msg: dict) -> None:
        name = _str(msg, "name")
        if name is None or self._validate_enter(session, name) is not None:
            return
        self._do_enter(session, name)

    def _do_enter(self, session: Any, name: str,
                  deliver_afk_reports: bool = True) -> None:
        world = self.world
        rec = self.db.find_character(name)
        if rec is None:
            return
        target_map = world.get_or_load_map(rec["map_name"])
        if target_map is None:
            rec["map_name"] = world.default_map.name
            rec["x"], rec["y"] = world.start_x, world.start_y
            rec["home_map"] = world.default_map.name
            rec["home_x"], rec["home_y"] = world.start_x, world.start_y
            target_map = world.default_map
        # 原版 boNORECONNECT（ObjBase.pas:16607-16608）：登录时所在图带
        # NORECONNECT(x)（尸王殿 Q004→D406）则 MapRandomMove 随机落 x，不原坐标
        # 还原——防止在往返回程门的秘境里掉线重登「原地等死」。
        nr_relocated_from: str | None = None
        nr_map = world.noreconnect_target(rec["map_name"])
        if nr_map:
            alt = world.get_or_load_map(nr_map)
            if alt is not None:
                nr_relocated_from = world.map_titles.get(
                    rec["map_name"], rec["map_name"])
                rec["map_name"] = alt.name
                rec["x"], rec["y"] = world.random_walk_pos(alt)
                target_map = alt

        # 旧存档的 exp 是累计值，先换算成原版的「本级内经验」再建 Player
        lv, ex = normalize_exp(rec["level"], rec["exp"])
        # 发型：原版建角发送 1 + Random(5)（IntroScn.pas:1427），客户端只在
        # hair*2 > 1（即 hair >= 1）时才画头发（Actor.pas:3186）——hair 0 = 光头。
        # 旧版我们默认发 0，老存档里 hair==0 的角色迁移成随机 1..5。
        if rec["hair"] <= 0:
            rec["hair"] = random.randint(1, 5)
        p = Player(id=world.new_id(), name=rec["name"], x=rec["x"], y=rec["y"],
                   dir=rec["dir"], hp=rec["hp"], mp=rec["mp"], level=lv,
                   exp=ex, account_id=rec["account_id"],
                   character_id=rec["id"], sex=rec["sex"], hair=rec["hair"],
                   job=rec["job"], gold=rec["gold"], home_map=rec["home_map"],
                   home_x=rec["home_x"], home_y=rec["home_y"],
                   map=target_map, session=session, world_ref=world,
                   bag=list(rec["items"]), storage=list(rec["storage"]),
                   skills=_load_skills(rec["skills"]),
                   quick_slots=(list(rec["quick_slots"]) + [0] * 6)[:6],
                   is_gm=getattr(session, "account_name", "") in GM_ACCOUNTS)
        # NPC 脚本任务变量（SET/CHECK [n]）跨登录持久：不读库则领过一次性
        # 奖励的角色重登后标记归零，可无限重领（玛法领路人 5000 金币）。
        p.quest_params = self.db.load_quest_params(rec["id"])
        # PK 恶意值跨登录持久（原版存库，重登不归零）。
        p.pk_point = self.db.load_pk_point(rec["id"])
        # 武器升级队列 + BodyLuck（原版 UpgradingList / TCreature.BodyLuck）
        up = self.db.load_upgrade(rec["id"])
        p.body_luck = up["bodyLuck"]
        p.body_luck_level = max(-10, min(5, int(p.body_luck / BODYLUCKUNIT)))
        p.upgrade_item = up["item"]
        p.upgrade_ready_at = up["readyAt"]
        p.upgrade_materials = up["materials"]
        p.distribute_items(world)
        p.recompute(world)
        if 12 in p.skills:
            p.long_hit_on = True       # 刺杀剑术登录自动开启（ObjBase.pas）
        # 落点沿用原版 UsrEngn.pas:576-600：按 PK 状态切 home/红名死亡地图，
        # ``m_nHomeX - 2 + Random(5)``，并把 HP := 14（不是满血复活）。
        # 正常登录则沿用存档 HP/MP（原版 HP 是持久化的），只钳到上限。
        # 攻城活动的「复活点避战场」不改这里：活动期间由 mod 设置临时复活点
        # （world.event_revive_points），活动结束清除，非活动期零影响。
        if p.hp <= 0:
            p.dead = False
            p.alive = True          # 与 m_boDeath 一并复位，否则复活后仍是「目标不可选」
            # 活动临时复活点优先（mod 在传送时登记、结束时清除；存 GameWorld
            # 不随重登新建的 Player 丢失）。非活动期此表为空，完全走原版分支。
            event_rv = world.event_revive_point(p.name)
            # 原版 UsrEngn.pas:576-600 + ObjBase.pas:3170-3177：红名（PKLevel>=2）
            # 复活到红名村 BADMANHOMEMAP='3' / (845,674)，落点同样 ±2 随机。
            if event_rv is not None:
                home = world.get_or_load_map(event_rv[0]) or world.default_map
                hx, hy = event_rv[1], event_rv[2]
            elif p.pk_point >= RED_NAME_PK_POINT:
                home = world.get_or_load_map("3") or world.default_map
                hx, hy = 845, 674
            else:
                home = world.get_or_load_map(p.home_map) or world.default_map
                hx, hy = p.home_x, p.home_y
            p.map = home
            p.x = max(0, min(home.width - 1, hx - 2 + random.randint(0, 4)))
            p.y = max(0, min(home.height - 1, hy - 2 + random.randint(0, 4)))
            p.dir = 4
            p.hp, p.mp = 14, 0
        else:
            p.hp = min(p.hp, p.max_hp)
            p.mp = min(p.mp, p.max_mp)
        session.player_name = p.name
        world.add_player(p)
        world.player_entered(p)   # 登录进图：休眠过的图重新刷怪
        # 断线保队（定制 2026-12-10）：按名字找回断线前的队伍，把 member_ids
        # 里的旧运行时 id 换成本次登录的新 id，并刷新全队快照——队友面板上
        # 的「某某 [离线]」立刻变回在线血条，自己也重新拿到 partyInfo。
        rparty = world.rebind_party_on_login(p)
        if rparty is not None:
            world.send_system(p, f"你重新加入了队伍（{len(rparty.member_ids)} 人）。")
            world.broadcast_party_info(rparty)

        session.send_json({"type": "enterGameResult", "ok": True})
        session.send_json(world.map_snapshot(p, "enterGame"))
        world.send_stats(p)
        world.broadcast_entity_add(p)
        # NORECONNECT 改投提示（若死亡复活分支已把人送回城镇则不再报，地图对不上）。
        if nr_relocated_from and p.map is target_map:
            world.send_system(
                p, f"你离开了{nr_relocated_from}，出现在"
                   f"{world.map_titles.get(target_map.name, target_map.name)}。")
        # 登录时下发离线修炼的待读报告/通知（重启续挂、结算摘要等）。
        # deliver_afk_reports=False：后台 remote_start 的「搬人进世界」不算
        # 登录，不能把待读报告标记已投递（NullSession 会把报告吞进黑洞）。
        if deliver_afk_reports:
            self.afk.on_login(p)
        # 活动进行中登录/重连：补发活动状态快照（BGM 恢复 + 指示器，§10.7）。
        world.push_event_status(p)
        # 活动状态提示（周末双倍 / 法定节假日双倍经验，各一行，不打扰战斗）。
        notice = weekend.login_text(self.config)
        if notice:
            world.send_system(p, notice)
        notice = holiday.login_text(self.config)
        if notice:
            world.send_system(p, notice)

    # ---- 场景内 ---------------------------------------------------------

    def _move(self, session: Any, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        # 换图短锁：changeMap 到达客户端前发出的 move 仍在途，若不丢弃，
        # 会落在新地图被当成继续走，紧邻落点的回程门会把玩家立刻弹回原图
        # （表现为「进了下一层但地图名还是上一层」）。见 world.change_map。
        if now_ms() - p.map_change_at < 350:
            return
        direction = _int(msg, "dir", -1)
        if direction < 0 or direction > 7:
            return
        world = self.world
        p.running = bool(msg.get("run", False))
        old_x, old_y = p.x, p.y
        world.try_move(p, direction)
        # 原版 Run 循环（ObjBase.pas:11799-11803）：交易进行中一旦「正前方不再
        # 是对方」立即 BrokeDeal（旧注释：防止交易后跑开的 bug）。走开一格就断。
        _t = world.trades.get(p.id)
        if _t is not None:
            _other = _t.b if p is _t.a else _t.a
            if not SocialHandlers._deal_facing_ok(p, _other):
                SocialHandlers._trade_cancel_session(self, _t)
        if p.hide_until > now_ms() and (p.x != old_x or p.y != old_y):
            p.hide_until = 0
            world.send_stats(p)
            world.send_system(p, "你移动了，隐身状态解除。")
        world.broadcast_move(p)
        if p.x == old_x and p.y == old_y:
            return
        world.update_sight(p)
        gate = world.gate_at(p.map.name if p.map else "", p.x, p.y)
        if gate is not None and not world.gate_open(p, gate):
            # NEEDHOLE 门无洞（尸王殿，ObjBase.pas:20237）：踩了等于没踩，
            # 洞只能由 race95 僵尸在同一格出土产生（world.hole_state）。
            return
        if gate is not None:
            # 残影修复（A2）：先确认目标地图能加载，**再**发离场 remove。
            # 旧顺序在 change_map 失败（地图缺失）时人已留下，但周围玩家
            # 收到过 remove → 永久残影/失踪。remove 走 broadcast_around 的
            # entityRemove seen 定向分支：凡见过 p 的人都收到，不看半径。
            if world.get_or_load_map(gate.dst_map) is None:
                return
            world.broadcast_around(p.map, {"type": "entityRemove", "id": p.id},
                                   p.x, p.y, SIGHT_RANGE)
            target = world.change_map(p, gate.dst_map, gate.dst_x, gate.dst_y)
            if target is not None:
                session.send_json(world.map_snapshot(p, "changeMap"))
                world.broadcast_entity_add(p)
                # B 可读性：原版洞本身是常驻贴图（clEvent ET_DIGOUTZOMBI），
                # 本服只有一帧出土尘土，用消息补足「发生了什么/怎么离开」。
                if "NEEDHOLE" in world.map_flags_of(gate.dst_map):
                    title = world.map_titles.get(gate.dst_map, gate.dst_map)
                    world.send_system(
                        p, f"地面塌陷，你掉进了{title}！可用回城卷/随机传送卷离开。")

    # ---- 在线托管（一期：策略档开关，无 LLM）----------------------------
    def _autopilot(self, session: Any, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        action = str(msg.get("action") or "status").lower()
        raw = msg.get("preset")
        preset = normalize_preset(raw) if raw is not None else None
        no_butch = (bool(msg.get("noButch")) if "noButch" in msg else None)
        # 「无视保护」与档位解耦（原「无视怪物 DC」，2026-12-07 改名扩义）：
        # 勾选后怪的攻击下限、Boss 名单与血牛+高等级都不再过滤，守卫仍豁免。
        # 消息字段 ignoreDc 与 AutoPilot.ignore_monster_dc 保持不变（兼容旧前端）。
        ignore_dc = (bool(msg.get("ignoreDc")) if "ignoreDc" in msg else None)
        cur = self.autopilot.get(p)
        if action in ("off", "stop") or (action == "toggle" and cur is not None
                                         and cur.active):
            if cur is None:
                # item 11（2026-11-28）：无 pilot 也要回一份状态（active=False），
                # 否则「服务端已停但前端以为在跑」的失同步永远纠正不了
                self.autopilot.push_state(p, reason="托管未在运行")
                return
            self.autopilot.disable(p, "已手动关闭托管")
            return
        if action == "pause":
            self.autopilot.pause(p)
            return
        if action == "maint":
            # 一键维护（用户 2026-11-26）：维护与托管是两回事——不依赖
            # 托管开关，直接走独立的 MaintDriver（本图卖肉 + 修装备）。
            ok_m, why_m = self.autopilot.start_maint(p)
            if not ok_m:
                self.world.send_system(p, f"[维护] {why_m}。")
            self.autopilot.push_state(p)
            return
        if action == "clean":
            # 清理背包（用户 2026-11-28 item 4）：同一 MaintDriver 槽位的
            # "clean" 模式，离线挂机同款算法就地清包。
            ok_c, why_c = self.autopilot.start_maint(p, mode="clean")
            if not ok_c:
                self.world.send_system(p, f"[清理] {why_c}。")
            self.autopilot.push_state(p)
            return
        if action == "status":
            self.autopilot.push_state(p)
            return
        if action == "option":
            # 运行中即时切换独立开关（不挖肉 / 无视保护），不动档位。
            if cur is not None:
                if no_butch is not None:
                    cur.no_butch = bool(no_butch)
                if ignore_dc is not None:
                    cur.ignore_monster_dc = ignore_dc
                texts = ["不挖肉" if cur.no_butch else "挖肉",
                         "无视保护" if cur.ignore_monster_dc else "按保护选怪"]
                cur.set_status("已切换 · " + " · ".join(texts), now_ms(), force=True)
                self.world.send_system(p, "[托管] 已切换为" + "、".join(texts) + "。")
            self.autopilot.push_state(p)
            return
        if action == "preset":
            key = preset or (cur.preset if cur else DEFAULT_PRESET)
            if cur is not None and cur.active:
                cur.preset = key
                cur.set_status(f"策略切换 · {PRESETS[key]['name']}档",
                               now_ms(), force=True)
                self.world.send_system(p, f"[托管] 已切换为{PRESETS[key]['name']}档。")
            else:
                # 未开启时只回显档位偏好（偏好由前端 localStorage 保存，服务端不落库）
                self.autopilot.push_state(p, preset=key)
            return
        # action == on / toggle（当前未开启）
        key = preset or (cur.preset if cur else DEFAULT_PRESET)
        ok, why = self.autopilot.enable(p, key, no_butch=no_butch,
                                        ignore_monster_dc=ignore_dc)
        if not ok:
            self.autopilot.push_state(p, preset=key, reason=why, ok=False)

    # ---- 离线修炼（docs/OFFLINE-AFK-PLAN.md §3）--------------------------
    def _afk(self, session: Any, msg: dict) -> None:
        p = self.find_by_session(session)
        if p is None:
            return
        action = str(msg.get("action") or "info").lower()
        if action == "start":
            minutes = _int(msg, "minutes", 0)
            ok, why, info = self.afk.request_start(
                p, minutes, str(msg.get("preset") or DEFAULT_PRESET),
                ignore_dc=bool(msg.get("ignoreDc", False)))
            session.send_json({"type": "afkState", "ok": ok, "reason": why,
                               "action": "start", **info})
            if ok:
                self.world.send_system(p, f"[离线修炼] {why}")
            return
        if action == "stop":
            ok, why, info = self.afk.request_stop(p)
            session.send_json({"type": "afkState", "ok": ok, "reason": why,
                               "action": "stop", **info})
            return
        # action == info
        session.send_json({"type": "afkState", "ok": True, "action": "info",
                           **self.afk.state_info(p)})

    def _say(self, session: Any, msg: dict) -> None:
        p = self.find_by_session(session)
        text = _str(msg, "text")
        if p is None or not text:
            return
        if text.startswith("@"):
            # 原版 TPlayObject.ProcessUserLineMsg：@ 开头走命令通道，不广播。
            if not p.is_gm:
                self.gm_log.event("gm_denied", name=p.name, charId=p.character_id,
                                  account=getattr(session, "account_name", ""),
                                  command=text[:200], map=p.map.name if p.map else "",
                                  x=p.x, y=p.y)
                self.world.send_system(p, "你没有使用该命令的权限。")
                return
            self._gm_command(p, text[1:].strip(), session)
            return
        # 原版 ClMain.pas:3148-3153 / ObjBase.pas:11680-11691：
        # "/" 开头 = 密语，格式 "/玩家名 内容"，服务端 Say()→Whisper()→SM_WHISPER(103)。
        # 接收方看到「发送者=> 内容」，发送方本地回显「=>目标: 内容」。
        if text.startswith("/"):
            self._whisper(p, text[1:])
            return
        # 原版 TCreature.Say → SendRefMsg(RM_HEAR)（ObjBase.pas:2307）：同图附近可见的人
        # 才收得到，不是全服。此前 broadcast_all 导致沃玛森林能听见矿区 Bot 说话。
        self.world.broadcast_around(p.map, {"type": "chat", "id": p.id, "name": p.name,
                                            "text": text[:500]},
                                    p.x, p.y, SIGHT_RANGE)

    def _whisper(self, p: Player, body: str) -> None:
        """密语（原版 TUserHuman.Whisper，ObjBase.pas:10670-10692）。

        只定向发给双方，不进世界频道；目标不在线/无连接时给发送方系统提示。
        """
        body = body.strip()
        if not body:
            self.world.send_system(p, "密语格式：/玩家名 内容")
            return
        parts = body.split(None, 1)
        target_name = parts[0]
        words = parts[1].strip() if len(parts) > 1 else ""
        if not words:
            self.world.send_system(p, "密语格式：/玩家名 内容")
            return
        target = self.world.player(target_name)
        if target is None or target.session is None:
            self.world.send_system(p, f"玩家 {target_name} 不在线。")
            return
        # 原版 Whisper 校验 BoHearWhisper/IsBlockWhisper：本项目无屏蔽名单，
        # 仅对齐「在线才可达 + 双方定向可见」核心语义。
        target.session.send_json({
            "type": "whisper", "fromId": p.id, "fromName": p.name,
            "toName": target.name, "text": words[:500], "incoming": True,
        })
        p.session.send_json({
            "type": "whisper", "fromId": p.id, "fromName": p.name,
            "toName": target.name, "text": words[:500], "incoming": False,
        })

    # ---- GM @命令（原版 ObjBase.pas CmdXXX 系列，权限 >= 6）-------------

    def _rescue_dest(self, home_map: str, home_x: int, home_y: int) -> tuple[str, int, int]:
        """解卡落点：优先角色记忆点（home），校验地图存在+坐标可走；无效回比奇出生点。

        智能回家点方案（用户 2026-11-22 选定）。home 可能是未登记地图（卡死根因
        之一）或落在墙里，必须校验；_free_near 在 home 附近找可走空格，找不到
        再回退 default_map 的 start_x/start_y（比奇 0,289,618）。
        """
        w = self.world
        gm = w.get_or_load_map(home_map) if home_map else None
        if gm is not None:
            pos = w._free_near(gm, max(0, min(gm.width - 1, home_x)),
                               max(0, min(gm.height - 1, home_y)), 3)
            if pos is not None:
                return gm.name, pos[0], pos[1]
        # 回退出生点
        dmap = w.default_map
        pos = w._free_near(dmap, w.start_x, w.start_y, 5) or (w.start_x, w.start_y)
        return dmap.name, pos[0], pos[1]

    def _rescue_online(self, target, map_name: str, x: int, y: int,
                       label: str = "[GM]") -> None:
        """在线角色解卡：SpaceMove 传送 + 快照 + 广播 + 通知 + 立即落库。

        立即 persist 是必要的：否则旧坐标留在内存，下次定时存档会把解卡结果
        覆盖回去（角色又被存进卡死地图）。``label`` 让托管自动解困复用同一
        条安全落点链路，但不冒充 GM 手动操作。
        """
        w = self.world
        if w.space_move(target, map_name, x, y) is None:
            return
        if target.session is not None:
            target.session.send_json(w.map_snapshot(target, "changeMap"))
        w.broadcast_entity_add(target)
        w.space_move_show(target)
        w.send_system(target, f"{label} 你已被解救，传送到 {map_name}({x},{y})。")
        self.persist(target)

    def _is_stuck(self, map_name: str, x: int, y: int) -> str | None:
        """判断角色是否卡死，返回原因字符串（不卡返回 None）。

        卡死判定：① 地图未登记（get_or_load_map=None，无门无出口）；
        ② 坐标越界或落在不可走格。注意 get_or_load_map 会按需加载地图，
        扫描全库时可能加载很多图——但只用读 .map 头+瓦片，成本可接受。
        """
        w = self.world
        gm = w.get_or_load_map(map_name)
        if gm is None:
            return f"地图{map_name}不存在"
        if not gm.inside(x, y) or not gm.can_walk(x, y):
            return "坐标不可走"
        return None

    _GM_HELP = ("GM命令: @移动 [地图] x y  @金 数量  @等级 n  "
                "@制造 物品名 [数量]  @刷怪 怪名 [数量]  @满  @洗红 [角色名]  "
                "@托管 [安全|均衡|效率]  "
                "@离线 grant 角色名 分钟 | @离线 watch [角色名] | @离线 list  "
                "@解卡 角色名 | @卡死扫描 | @解卡 all  "
                "@机器人 list | reload | 名字 台词  "
                "@攻城 start|stop|status|reload  @入侵 start|stop|status|reload  "
                "@帮助")

    def _gm_command(self, p, line: str, session: Any = None) -> None:
        """GM 命令统一入口：执行前后快照 + 结果文本写运维日志（§6/ops）。

        原先各分支直接 return，没有统一出口可打点；这里包一层，所有路径
        （包括测试直接调用本方法）都会留下一条审计记录。日志失败由 OpsLog
        内部吞掉，绝不影响命令执行。
        """
        raw = str(line or "")
        parts = raw.split()
        cmd = parts[0].lower() if parts else ""
        args = parts[1:]
        before = {"gold": p.gold, "level": p.level,
                  "map": p.map.name if p.map else "", "x": p.x, "y": p.y,
                  "bag": len(p.bag), "pk": p.pk_point}
        replies: list[str] = []
        orig_send = getattr(p.session, "send_json", None)
        if callable(orig_send):
            try:
                def _spy(obj, _orig=orig_send, _out=replies):
                    try:
                        if isinstance(obj, dict) and obj.get("type") == "systemMessage":
                            _out.append(str(obj.get("text", ""))[:200])
                    except Exception:
                        pass
                    return _orig(obj)
                p.session.send_json = _spy
            except Exception:
                orig_send = None
        err = ""
        try:
            self._gm_command_impl(p, raw)
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
            raise
        finally:
            if orig_send is not None:
                try:
                    p.session.send_json = orig_send
                except Exception:
                    pass
            if raw.strip():
                after = {"gold": p.gold, "level": p.level,
                         "map": p.map.name if p.map else "", "x": p.x, "y": p.y,
                         "bag": len(p.bag), "pk": p.pk_point}
                changed = {k: [before[k], after[k]] for k in before
                           if before[k] != after[k]}
                self.gm_log.event("gm_error" if err else "gm",
                                  name=p.name, charId=p.character_id,
                                  account=getattr(session, "account_name", ""),
                                  command=raw[:300], cmd=cmd, args=args[:12],
                                  map=before["map"], x=before["x"], y=before["y"],
                                  before=before, changed=changed,
                                  replies=replies[:16], error=err)

    def _gm_command_impl(self, p, line: str) -> None:
        w = self.world
        parts = line.split()
        if not parts:
            return
        cmd, args = parts[0].lower(), parts[1:]

        def arg_int(i: int, d: int = 0) -> int:
            try:
                return int(args[i])
            except (IndexError, ValueError):
                return d

        if cmd in ("帮助", "help"):
            w.send_system(p, self._GM_HELP)
            return
        if cmd in ("移动", "move"):
            # @移动 x y = 当前地图；@移动 地图名 x y = 跨图
            if len(args) == 2:
                map_id, x, y = (p.map.name if p.map else w.default_map.name), arg_int(0), arg_int(1)
            elif len(args) == 3:
                map_id, x, y = args[0], arg_int(1), arg_int(2)
            else:
                w.send_system(p, "用法: @移动 [地图] x y")
                return
            gm = w.get_or_load_map(map_id)
            if gm is None:
                w.send_system(p, f"地图 {map_id} 不存在。")
                return
            x = max(0, min(gm.width - 1, x))
            y = max(0, min(gm.height - 1, y))
            # 原版 CmdUserMoveXY/CmdPositionMove/CmdMapMove（ObjBase.pas:13472/15212）
            # 都是 RM_SPACEMOVE_FIRE + SpaceMove → 带传送特效（260），过门才没有。
            if w.space_move(p, gm.name, x, y) is not None:
                if p.session is not None:
                    p.session.send_json(w.map_snapshot(p, "changeMap"))
                w.broadcast_entity_add(p)
                w.space_move_show(p)
            return
        if cmd in ("金", "金币", "gold"):
            n = arg_int(0, 0)
            if n:
                p.gold = max(0, p.gold + n)
                # gold 不在常规 stats 里（原版是 GoldChanged → SM_GOLDCHANGED 单独下发）
                w.send_stats(p, {"gold": p.gold})
                w.send_system(p, f"金币 {'+' if n > 0 else ''}{n}，现有 {p.gold}。")
            return
        if cmd in ("等级", "level"):
            lv = max(1, min(100, arg_int(0, 1)))
            p.level, p.exp = lv, 0
            p.recompute(w)
            w.send_stats(p)
            w.send_system(p, f"等级已设为 {lv}。")
            return
        if cmd in ("制造", "make", "item"):
            if not args:
                w.send_system(p, "用法: @制造 物品名 [数量]")
                return
            count = 1
            if len(args) >= 2 and args[-1].isdigit():
                count = max(1, min(100, int(args[-1])))
                args = args[:-1]
            name = "".join(args)
            if w.give_item(p, name, count):
                self.send_bag_update(p)
                w.send_system(p, f"获得了 {name} ×{count}。")
            else:
                w.send_system(p, f"找不到物品 {name}。")
            return
        if cmd in ("刷怪", "spawn"):
            if not args:
                w.send_system(p, "用法: @刷怪 怪名 [数量]")
                return
            count = arg_int(len(args) - 1, 1) if args[-1].isdigit() else 1
            name = args[0] if not (len(args) >= 2 and args[-1].isdigit()) else " ".join(args[:-1])
            t = w.monster_templates.get(name)
            if t is None or p.map is None:
                w.send_system(p, f"找不到怪物 {name}。")
                return
            for _ in range(max(1, count)):
                pos = w._free_near(p.map, p.x, p.y, 3)
                if pos is None:
                    break
                # 走统一构造路径（_spawn_monster），这样精英怪掷骰、肉品质、
                # 种族特性等初始化与天然刷怪一致（旧代码手搓 Monster 会漏掉这些）。
                # respawn_interval_ms=-1：GM 刷多少只就是多少只，打死不重生
                # （原版脚本 MONGEN/CmdMonGen 走 AddCreatureSysop 一次性造怪，
                # ObjNpc.pas:1300，不入 MonGen 重生记录；interval>=0 且无
                # no_respawn 会被当成刷新点无限刷）。
                m = w._spawn_monster(p.map, t, pos[0], pos[1],
                                     respawn_interval_ms=-1)
                w.broadcast_entity_add(m)
            w.send_system(p, f"已在附近刷出 {name} ×{count}。")
            return
        if cmd in ("满", "full"):
            p.hp, p.mp = p.max_hp, p.max_mp
            w.send_stats(p)
            return
        if cmd in ("洗红", "cleanpk"):
            # 洗红名：恶意值归零、灰名清除（原版靠在线衰减 DecPkPoint，无此
            # 命令；此为 GM 特权运营手段）。空参数=洗自己，带角色名=洗目标，
            # 在线直接清并即时落库，离线改库存（登录时 load_pk_point 生效）。
            name = args[0] if args else ""
            target = p if not name else w.player(name)
            if target is not None:
                target.pk_point = 0
                target.pk_decay_at = 0
                target.illegal_attack_until = 0
                # 名字颜色（红/黄/灰→白）：周围玩家走 entityAdd（本人实体会被
                # 前端跳过），本人自己走 stats.nameColor（PlayScene stats 分支）。
                w.broadcast_entity_add(target)
                if target.session is not None:
                    w.send_stats(target, {"nameColor": target.name_color()})
                    self.persist(target)
                if target is not p:
                    w.send_system(target, "[GM] 你的红名已被清除。")
                w.send_system(p, f"已清除 {target.name} 的红名（恶意值归零）。")
                return
            rec = self.db.find_character(name) if name else None
            if rec is None:
                w.send_system(p, f"找不到角色 {name}。" if name
                              else "用法: @洗红 [角色名]（不填=洗自己）")
                return
            self.db.save_pk_point(rec["id"], 0)
            w.send_system(p, f"已清除离线角色 {name} 的红名（下次登录生效）。")
            return
        if cmd in ("托管", "auto", "autopilot"):
            cur = self.autopilot.get(p)
            if cur is not None and cur.active:
                self.autopilot.disable(p, "已通过命令关闭托管")
            else:
                key = (normalize_preset(args[0]) if args else
                       (cur.preset if cur else DEFAULT_PRESET))
                self.autopilot.enable(p, key)
            return
        if cmd in ("离线", "afk"):
            # @离线 grant 角色名 分钟 = 加修炼时长余额；@离线 list = 查看代理；
            # @离线 watch [角色名] = 实时跟踪代理状态流（无参=停止观战）
            if not args:
                w.send_system(p, "用法: @离线 grant 角色名 分钟 | @离线 watch [角色名] | @离线 list")
                return
            if args[0] == "list":
                rows = self.afk.snapshot()
                w.send_system(p, f"离线修炼代理 {len(rows)} 个：")
                for r in rows:
                    w.send_system(p, f"  {r['name']} {r['level']}级 {r['map']} "
                                     f"剩{r['remaining']}分 死{r['deaths']} "
                                     f"[{r['status']}]")
                return
            if args[0] == "watch":
                if len(args) >= 2:
                    w.send_system(p, self.afk.watch_start(p, args[1]))
                else:
                    w.send_system(p, self.afk.watch_stop(p))
                return
            if args[0] == "grant" and len(args) >= 3:
                target = self.world.player(args[1])
                rec = self.db.find_character(args[1])
                minutes = arg_int(2, 0)
                if minutes <= 0:
                    w.send_system(p, "分钟数无效。")
                    return
                if target is not None:
                    cid = target.character_id
                elif rec is not None:
                    cid = rec["id"]
                else:
                    w.send_system(p, f"找不到角色 {args[1]}。")
                    return
                afk = self.db.get_afk(cid)
                cap = self.config.afk_pool_cap_minutes
                self.db.save_afk(cid, min(cap, afk["balance"] + minutes),
                                 afk["claim_date"], afk["claim_count"],
                                 afk["used_date"], afk["used_minutes"])
                w.send_system(p, f"已为 {args[1]} 加 {minutes} 分钟修炼时长"
                                 f"（余额 {min(cap, afk['balance'] + minutes)}）。")
                if target is not None and target.session is not None:
                    w.send_system(target, f"[离线修炼] 获赠 {minutes} 分钟修炼时长。")
                return
            w.send_system(p, "用法: @离线 grant 角色名 分钟 | @离线 watch [角色名] | @离线 list")
            return

        # ---- GM 解卡三件套（用户 2026-11-22 要求）------------------------
        # 卡死根因：地图未登记/坐标落在墙里/TimeRecall 定时器重登丢失等，
        # 现有 @移动 只能传 GM 自己，救不了别人。这里支持在线+离线双路。
        if cmd in ("解卡", "rescue"):
            if args and args[0].lower() in ("all", "全部"):
                # 批量：扫全库，卡死的逐个救
                rows = self.db.all_characters()
                rescued = 0
                for rec in rows:
                    reason = self._is_stuck(rec["map_name"], rec["x"], rec["y"])
                    if reason is None:
                        continue
                    dmap, dx, dy = self._rescue_dest(
                        rec.get("home_map", ""), rec.get("home_x", 0), rec.get("home_y", 0))
                    online = w.player(rec["name"])
                    if online is not None:
                        self._rescue_online(online, dmap, dx, dy)
                    else:
                        self.db.relocate_character(rec["id"], dmap, dx, dy)
                    rescued += 1
                    w.send_system(p, f"  救回 {rec['name']}：{reason} → {dmap}({dx},{dy})")
                w.send_system(p, f"批量解卡完成：共救回 {rescued} 个角色。")
                return
            if not args:
                w.send_system(p, "用法: @解卡 角色名 | @解卡 all")
                return
            name = args[0]
            target = w.player(name)
            rec = self.db.find_character(name)
            if target is None and rec is None:
                w.send_system(p, f"找不到角色 {name}。")
                return
            src = (f"{target.map.name if target.map else '?'}({target.x},{target.y})"
                   if target is not None else f"{rec['map_name']}({rec['x']},{rec['y']})")
            home_map = (target.home_map if target is not None else rec.get("home_map", ""))
            home_x = (target.home_x if target is not None else rec.get("home_x", 0))
            home_y = (target.home_y if target is not None else rec.get("home_y", 0))
            dmap, dx, dy = self._rescue_dest(home_map, home_x, home_y)
            if target is not None:
                self._rescue_online(target, dmap, dx, dy)
            else:
                self.db.relocate_character(rec["id"], dmap, dx, dy)
            w.send_system(p, f"已将 {name} 从 {src} 救回 {dmap}({dx},{dy})。")
            return
        if cmd in ("卡死扫描", "scanstuck"):
            rows = self.db.all_characters()
            stuck = []
            for rec in rows:
                reason = self._is_stuck(rec["map_name"], rec["x"], rec["y"])
                if reason is not None:
                    online = "在线" if w.player(rec["name"]) is not None else "离线"
                    stuck.append((rec["name"], rec["map_name"], rec["x"], rec["y"],
                                  reason, online))
            w.send_system(p, f"卡死扫描：{len(stuck)} / {len(rows)} 个角色异常。")
            for name, m, x, y, reason, online in stuck[:40]:
                w.send_system(p, f"  {name}({online}) {m}({x},{y}) — {reason}")
            if len(stuck) > 40:
                w.send_system(p, f"  …另有 {len(stuck) - 40} 个，用 @解卡 all 一次救回。")
            return
        if cmd in ("机器人", "bot"):
            # @机器人 list / @机器人 名字 台词 / @机器人 reload
            if not args or args[0] == "list":
                bots = self.bots.all()
                w.send_system(p, f"AI Bot {len(bots)} 个：")
                for b in bots:
                    w.send_system(p, f"  {b.p.name} {b.p.level}级 {b.mode} "
                                     f"{b.p.map.name if b.p.map else '?'}"
                                     f"@({b.p.x},{b.p.y})")
                return
            if args[0] == "reload":
                self.bots.rebuild()
                w.send_system(p, f"已按 bots.json 重建 {len(self.bots.all())} 个 Bot。")
                return
            if len(args) >= 2:
                if self.bots.say(args[0], " ".join(args[1:])):
                    w.send_system(p, "已让 Bot 发言。")
                else:
                    w.send_system(p, f"找不到 Bot {args[0]}。")
                return
            w.send_system(p, "用法: @机器人 list | @机器人 reload | @机器人 名字 台词")
            return
        # mod 自带命令（如 @攻城）：在核心「未知命令」兜底前给 mod 一次机会。
        # mod_logic 契约：args 含命令本身（@攻城 start → ["攻城", "start"]），
        # 不能用上面的 args（已去掉命令词），否则所有 mod 命令都落到「未知命令」。
        if self.mod_logic.on_gm(p, parts):
            return
        w.send_system(p, "未知命令。" + self._GM_HELP)

    def _logout(self, session: Any, msg: dict) -> None:
        self.on_disconnect(session)
        session.close()

    def _back_to_select(self, session: Any, msg: dict) -> None:
        """原版 Alt-X「退出角色」：离开游戏世界、保留登录态与连接，回到人物选择。

        旧实现只有 ``_logout``（直接 ``session.close()``），客户端收到 close 后
        没有任何场景切换，主菜单「返回角色选择」点了等于没反应。
        """
        self.on_disconnect(session)
        session.send_json({"type": "backToSelectResult", "ok": True})
        self._list_characters(session, msg)

    def _butch(self, session: Any, msg: dict) -> None:
        """原版 ``CM_BUTCH``（Grobal2.pas:1007）：Alt+左键点动物尸体挖肉。

        客户端发 ``MakeDefaultMsg(CM_BUTCH, actorid, x, y, dir)``，带 actor id；
        服务端 ``ClientGetButchItem``（ObjBase.pas:17458-17504）要求目标
        ``m_boDeath and not m_boSkeleton and m_boAnimal``、距离 ≤2，挖够次数后
        ``RM_SKELETON`` + ``TakeBagItems`` 把「肉」放进背包并广播 ``RM_BUTCH``。
        """
        p = self.find_by_session(session)
        if p is None:
            return
        w = self.world
        m = w.actors.get(_int(msg, "actorId", -1))
        if (not isinstance(m, Monster) or m.alive or not w.butchable(m)
                or m.skeleton or m.corpse_until <= now_ms() or m.map is not p.map):
            return
        if max(abs(p.x - m.x), abs(p.y - m.y)) > 2:
            w.send_system(p, "离尸体太远了。")
            return
        now = now_ms()
        # 原版 ObjBase.pas:17465-17470：两次挖肉之间必须隔 dwTurnIntervalTime
        # （M2Share.pas:2121 默认 600ms），不足直接 Exit，连点无效。
        if now - p.last_butch_at < BUTCH_INTERVAL_MS:
            return
        p.last_butch_at = now
        p.dir = direction_toward(p.x, p.y, m.x, m.y, p.dir)
        m.butch_count += 1
        # 原版每次挖肉扣 m_nBodyLeathery（Random(16)+5 = 5~20），初值 50，
        # 扣到 ≤0 才出肉并变骷髅。所以次数是随机的 3~10 次（均值约 4），
        # 不是固定 2 次。
        m.body_leathery -= random.randint(BUTCH_WEAR_MIN, BUTCH_WEAR_MAX)
        # 原版 ObjBase.pas:17479-17482：每挖一刀也扣 m_nMeatQuality
        # （Random(201)+100 = 100~300）——拖太久才挖完肉品质会变差。
        m.meat_quality = max(0, m.meat_quality - random.randint(100, 300))
        # 原版每次挖都把 m_dwDeathTick 刷新成当前时间（ObjBase.pas:17497）→
        # 持续挖肉会延长尸体的保留时间。
        m.corpse_until = now + CORPSE_MS
        if m.body_leathery > 0:
            w.broadcast_around(m.map, {"type": "butch", "id": m.id, "meat": False,
                                       "actorId": p.id, "dir": p.dir,
                                       "x": m.x, "y": m.y}, m.x, m.y, SIGHT_RANGE)
            w.send_system(p, "正在挖肉……")
            return
        # 原版 ObjBase.pas:17479-17495：挖开（leathery ≤ 0）后
        # ① race ∈ [50,80) 才变骷髅 + ApplyMeatQuality + RM_SKELETON；
        # ② race ≥ 80（毒蜘蛛/蝎子/食人花/洞蛆）**不变骷髅**，尸体原样留着；
        # ③ 无论哪种都 TakeBagItems 清空尸体背包，然后 leathery := 50。
        m.body_leathery = BODY_LEATHERY
        skeleton = w.butch_skeleton(m)
        if skeleton:
            m.skeleton = True
        # 原版 TakeBagItems（ObjBase.pas:17491）：动物死亡不散落物品，MonItems
        # 掉落表留在「尸体背包」，挖空后一次性全给玩家；背包空才是
        # 「未发现任何物品！！！」（SysMsg sYouFoundNothing，红色）。
        # 食人花叶 1/1、食人花果实 1/5、毒蜘蛛牙齿 1/3 都走这条链。
        loot: list[dict] = []
        if not m.bag_looted:
            m.bag_looted = True                  # 背包已清空，再挖只剩空手
            loot = w.roll_butch_loot(m, p)
            if not loot and skeleton:
                # 无掉落表的动物（鹿等）原版由类直接给肉：鸡 → 鸡肉（index 57），
                # 狼/羊 → 肉（index 3）。
                name = "鸡肉" if "鸡" in (m.name or "") else "肉"
                t = w.item_template_by_name(name)
                if t is not None:
                    loot = [w.new_item_instance(t, max(1, t.duraMax))]
        if not loot:
            w.send_system(p, "未发现任何物品！！！", "#ff0000")
        else:
            # 原版 ApplyMeatQuality（ObjBase.pas:20517-20535）只在变骷髅的分支里
            # 调用：把尸体背包里全部 StdMode 40 物品的耐久设为 m_nMeatQuality
            # —— 这就是「肉品质」的载体，卖价随品质变化（GetUserItemPrice StdMode 40）。
            if skeleton:
                for it in loot:
                    it_t = w.item_templates.get(int(it.get("index", 0)))
                    if it_t is not None and it_t.stdMode == 40:
                        it["durability"] = m.meat_quality
            for it in loot:
                if len(p.bag) < BAG_SIZE:
                    p.bag.append(it)
                    w.send_system(p, f"挖到了{it.get('name', '物品')}。")
                else:
                    w.drop_instance(p, it)
                    w.send_system(p, f"背包已满，{it.get('name', '物品')}掉在地上。")
            self.send_bag_update(p)
        # meat=True → 客户端把尸体改画成骷髅（原版 RM_SKELETON）；race ≥ 80
        # 的蜘蛛/食人花挖空后尸体保持原样，只播挖尸动作。
        w.broadcast_around(m.map, {"type": "butch", "id": m.id, "meat": skeleton,
                                   "actorId": p.id, "dir": p.dir,
                                   "x": m.x, "y": m.y}, m.x, m.y, SIGHT_RANGE)

    def send_bag_update(self, p: Player) -> None:
        """``GameService.sendBagUpdate``：全量背包 + 金币 + 快捷栏 + 负重。
        （实现在 GameWorld.send_bag_update——装备磨损/损毁在 world 层也要推送。）"""
        self.world.send_bag_update(p)

    # ---- 持久化 ---------------------------------------------------------

    def persist(self, p: Player) -> None:
        items: list[dict] = []
        for it in p.bag:
            d = dict(it)
            d["slot"] = -1
            items.append(d)
        for slot, it in enumerate(p.equipment):
            if it is not None:
                d = dict(it)
                d["slot"] = slot
                items.append(d)
        skills = {str(mid): {"level": s.get("level", 0), "train": s.get("train", 0),
                            "key": s.get("key", 0)} for mid, s in p.skills.items()}
        rec = {
            "id": p.character_id, "account_id": p.account_id, "name": p.name,
            "sex": p.sex, "hair": p.hair, "job": p.job, "level": p.level,
            "exp": p.exp, "map_name": p.map.name if p.map else "default",
            "x": p.x, "y": p.y, "dir": p.dir, "hp": p.hp, "mp": p.mp,
            "gold": p.gold, "home_map": p.home_map, "home_x": p.home_x,
            "home_y": p.home_y, "items": items, "storage": list(p.storage),
            "skills": dumps(skills), "quick_slots": list(p.quick_slots),
        }
        self.db.update_character(rec)
        # 任务变量独立于 characters 表存（Java 侧共用表结构，不能加列）。
        # 空 dict 也写一行，避免重登时读到缺省空值；无角色 id 时跳过。
        if p.character_id:
            self.db.save_quest_params(p.character_id, p.quest_params)
            self.db.save_pk_point(p.character_id, p.pk_point)
            self.db.save_upgrade(p.character_id, p.body_luck, p.upgrade_item,
                                 p.upgrade_ready_at, p.upgrade_materials)

    def save_all_players(self) -> None:
        for p in self.world.players():
            self.persist(p)

    def tick(self) -> None:
        now = now_ms()
        # mod 逻辑先于 world.tick：活动怪的 target_id 在本拍 AI 之前就位，
        # 避免「先被 AI 清成 -1、下一拍才重新锁定」造成的打守卫抖动。
        self.mod_logic.on_tick(now)
        self.world.tick(now)
        # 玩家攻击魔法 RM_DELAYMAGIC 弹道队列结算（Magic.pas:292/414/443 →
        # ObjBase.pas:4565-4581，§232 留案①）：结算体在 CombatHandlers，
        # 故挂在 service 侧 world.tick 之后，与 Boss 弹道同一拍。
        self._tick_pending_player_magic(now)
        # 运维日志批量缓冲的兜底刷盘（GM 关键事件已立即落盘）。
        self.world.drop_log.flush()
        # 托管与共用同一个 now：动作节拍与怪物 AI / 回血在同一个 tick 内对齐。
        self.autopilot.tick(now)
        # 离线修炼代理：分钟记账（60s 节拍）、时长耗尽停机、周期落库。
        self.afk.tick(now)
        # AI Bot：漫游/台词；打怪型 Bot 的决策由 autopilot.tick 统一驱动。
        self.bots.tick(now)
        # 周末双倍：状态翻转时全服广播一次（周六 0 点 / 周一 0 点）。
        active = weekend.is_active(self.config)
        if active != self.weekend_active:
            self.weekend_active = active
            self.world.broadcast_all({"type": "systemMessage",
                                      "text": weekend.START_MSG if active else weekend.END_MSG})
        # 法定节假日双倍经验：状态翻转时全服广播一次（节日首日 0 点 / 末日 24 点）。
        hactive = holiday.is_active(self.config)
        if hactive != self.holiday_active:
            self.holiday_active = hactive
            self.world.broadcast_all({"type": "systemMessage",
                                      "text": holiday.START_MSG if hactive else holiday.END_MSG})

    # ---- REST -----------------------------------------------------------

    def _dash_account(self, query: dict[str, str], body: bytes) -> tuple[Any | None, str]:
        """挂机后台：从 query/body 取 token 校验账号，返回 (account, error)。"""
        token = query.get("token", "")
        if not token and body:
            try:
                obj = json.loads(body.decode("utf-8"))
                if isinstance(obj, dict):
                    token = str(obj.get("token") or "")
            except (ValueError, UnicodeDecodeError):
                pass
        payload = auth_token.verify(token) if token else None
        if payload is None:
            return None, "登录已过期，请重新在游戏内登录。"
        account = self.db.account_by_id(payload["uid"])
        if account is None or account.username != payload["u"]:
            return None, "登录已过期，请重新在游戏内登录。"
        return account, ""

    def _dash_player(self, account, char_id: int):
        """按 token 账号 + charId 找在线角色（防越权：必须属于该账号）。"""
        try:
            cid = int(char_id)
        except (TypeError, ValueError):
            return None
        for p in self.world.players():
            if p.character_id == cid and getattr(p, "account_id", None) == account.id:
                return p
        return None

    def handle_admin(self, method: str, path: str, query: dict[str, str],
                     body: bytes) -> str | None:
        world = self.world
        if path == "/api/version":
            return encode(load_version())
        if path == "/api/status":
            # 人数拆分（用户 2026-11-30）：onlinePlayers 历史上把 AI Bot 也
            # 算进去，看不出真实人气。real=在线真人，bots=气氛假人，
            # afk=离线修炼挂机的角色，autopilot=在线开着托管的角色。
            players = world.players()
            bots_n = sum(1 for pl in players if getattr(pl, "is_bot", False))
            afk_n = sum(1 for pl in players if getattr(pl, "afk_offline", False))
            ap_n = 0
            for pv in self.autopilot.snapshot():
                if not pv.get("active"):
                    continue
                plyr = next((pl for pl in players if pl.name == pv.get("name")), None)
                if plyr is not None and not getattr(plyr, "is_bot", False):
                    ap_n += 1        # 只统计真人的在线托管，Bot 挂的 pilot 不算
            # mods=启动时实际生效的 mod（加载顺序原样，用户 2026-12-05）：
            # 运维核对线上开了哪些内容包，不用翻容器日志。
            mods_info = [{"id": m.id,
                          "name": str(m.manifest.get("name", m.id)),
                          "version": str(m.manifest.get("version", ""))}
                         for m in self.config.mods.mods]
            return encode({
                "onlinePlayers": world.online_count(),
                "realPlayers": len(players) - bots_n - afk_n,
                "botPlayers": bots_n,
                "afkPlayers": afk_n,
                "autopilotPlayers": ap_n,
                "monsters": world.monster_count(),
                "uptimeMs": now_ms() - self.started_at,
                "playerSpawnX": self.config.player_spawn_x,
                "playerSpawnY": self.config.player_spawn_y,
                "mods": mods_info,
            })
        if path == "/api/players":
            return encode({"players": [
                {"id": p.id, "name": p.name, "level": p.level, "job": p.job,
                 "x": p.x, "y": p.y, "hp": p.hp, "maxHp": p.max_hp}
                for p in world.players()
            ]})
        if path == "/api/broadcast" and method.upper() == "POST":
            text = ""
            try:
                obj = json.loads(body.decode("utf-8"))
                if isinstance(obj, dict) and isinstance(obj.get("text"), str):
                    text = obj["text"]
            except (ValueError, UnicodeDecodeError):
                pass
            if text:
                world.broadcast_all({"type": "systemMessage", "text": "[公告] " + text})
            return encode({"ok": True})
        if path == "/api/autopilot":
            pilots = self.autopilot.snapshot()
            return encode({"count": len(pilots), "pilots": pilots,
                           "presets": [{"id": k, "name": v["name"],
                                        "desc": v["desc"]}
                                       for k, v in PRESETS.items()]})
        if path == "/api/afk":
            return encode({"count": len(self.afk._pilots),
                           "agents": self.afk.snapshot(),
                           "config": {
                               "minLevel": self.config.afk_min_level,
                               "excludedMaps": list(self.config.afk_excluded_maps),
                               "perMapLimit": self.config.afk_per_map_limit,
                               "maxAgents": self.config.afk_max_agents,
                               "dailyMinutes": self.config.afk_daily_minutes,
                               "expRate": self.config.afk_exp_rate,
                               "restartBonusMinutes": self.config.afk_restart_bonus_minutes,
                           }})
        # ---- 挂机网页后台（玩家自助 + GM 全服；复用登录 token 认证）----
        if path == "/api/dash/auth" and method.upper() == "POST":
            account, err = self._dash_account(query, body)
            if account is None:
                return encode({"ok": False, "error": err})
            chars = self.db.list_characters(account.id)
            # 离线代理也留在世界里（NullSession），要与真人在线区分开：
            # 后台页面即使角色下线（甚至没挂）也要能查看修炼账目。
            online_ids, afk_ids = set(), set()
            for q in world.players():
                if getattr(q, "afk_offline", False):
                    afk_ids.add(q.character_id)
                else:
                    online_ids.add(q.character_id)
            return encode({
                "ok": True, "username": account.username,
                "isGm": account.username in GM_ACCOUNTS,
                "adv": {"enabled": bool(self.config.afk_dash_enabled),
                        "minLevel": self.config.afk_dash_min_level},
                "characters": [{"id": c["id"], "name": c["name"],
                                "level": c["level"], "job": c["job"],
                                "online": c["id"] in online_ids,
                                "afkActive": c["id"] in afk_ids}
                               for c in chars],
            })
        if path == "/api/dash/state":
            account, err = self._dash_account(query, body)
            if account is None:
                return encode({"ok": False, "error": err})
            is_gm = account.username in GM_ACCOUNTS
            if is_gm and query.get("all") == "1":
                return encode({"ok": True, "isGm": True,
                               "autopilot": {"count": len(self.autopilot.snapshot()),
                                             "pilots": self.autopilot.snapshot()},
                               "afk": {"count": len(self.afk._pilots),
                                       "agents": self.afk.snapshot()},
                               "presets": [{"id": k, "name": v["name"], "desc": v["desc"]}
                                           for k, v in PRESETS.items()]})
            p = self._dash_player(account, query.get("charId", 0))
            if p is None:
                return encode({"ok": False, "error": "角色未在线，无法读取实时挂机状态。"})
            pilot = self.autopilot.get(p)
            ap = self.autopilot.state_dict(p, pilot, pilot.preset if pilot else DEFAULT_PRESET)
            return encode({"ok": True, "isGm": is_gm, "charId": p.character_id,
                           "charName": p.name, "level": p.level,
                           "online": True,
                           "autopilot": ap,
                           "afk": self.afk.state_info(p)})
        if path == "/api/dash/afk":
            # 离线修炼后台专用：只读，不要求角色在线（下线后正是主场景）。
            account, err = self._dash_account(query, body)
            if account is None:
                return encode({"ok": False, "error": err})
            try:
                cid = int(query.get("charId", 0))
            except (TypeError, ValueError):
                cid = 0
            rec = next((c for c in self.db.list_characters(account.id)
                        if c["id"] == cid), None)
            if rec is None:
                return encode({"ok": False, "error": "角色不存在或不属于该账号。"})
            p = None
            for q in self.world.players():
                if q.character_id == cid:
                    p = q
                    break
            return encode({"ok": True, "charId": cid, "charName": rec["name"],
                           "level": rec["level"],
                           "afkActive": bool(p is not None
                                             and getattr(p, "afk_offline", False)),
                           **self.afk.dash_view(cid, p)})
        # ---- 挂机后台·高级功能（docs/AFK-ADVANCED-PLAN.md，2026-12-10）----
        if path == "/api/dash/adv/state":
            # 聚合视图：状态(HP/MP/EXP/金币) + 定位 + 余额 + 白名单 + 事件流。
            # 前端高级面板 8~10s 轮询这一个接口即可（窄带宽：一次拉全）。
            account, err = self._dash_account(query, body)
            if account is None:
                return encode({"ok": False, "error": err})
            try:
                cid = int(query.get("charId", 0))
            except (TypeError, ValueError):
                cid = 0
            ev = query.get("events", "1") != "0"
            return encode(self.afk_dash.state(account, cid, with_events=ev))
        # ---- 离线仓库管理（docs/AFK-STORAGE-PLAN.md，2026-12-11）--------
        if path == "/api/dash/storage/view":
            # 只读：离线读仓库/背包/已装备，属高级功能门禁；标记不在服务端落库。
            account, err = self._dash_account(query, body)
            if account is None:
                return encode({"ok": False, "error": err})
            try:
                cid = int(query.get("charId", 0))
            except (TypeError, ValueError):
                cid = 0
            return encode(self.afk_dash.storage_view(account, cid))
        if path == "/api/dash/storage/sell" and method.upper() == "POST":
            # 离线真实卖出：角色必须不在线且不在离线修炼（强门禁在视图层复核）。
            account, err = self._dash_account(query, body)
            if account is None:
                return encode({"ok": False, "error": err})
            try:
                data = json.loads(body.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return encode({"ok": False, "error": "请求格式错误。"})
            try:
                cid = int(data.get("charId", 0))
            except (TypeError, ValueError):
                cid = 0
            picks = data.get("picks") or []
            confirm = bool(data.get("confirmProtected", False))
            self.gm_log.event("afk_storage_sell", account=account.username,
                              charId=cid, picks=len(picks) if isinstance(picks, list) else 0)
            return encode(self.afk_dash.storage_sell(account, cid, picks, confirm))
        if path == "/api/dash/storage/put" and method.upper() == "POST":
            # 离线背包→仓库存入：与卖出同门禁（不在线且不在离线修炼）。
            account, err = self._dash_account(query, body)
            if account is None:
                return encode({"ok": False, "error": err})
            try:
                data = json.loads(body.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return encode({"ok": False, "error": "请求格式错误。"})
            try:
                cid = int(data.get("charId", 0))
            except (TypeError, ValueError):
                cid = 0
            picks = data.get("picks") or []
            self.gm_log.event("afk_storage_put", account=account.username,
                              charId=cid, picks=len(picks) if isinstance(picks, list) else 0)
            return encode(self.afk_dash.storage_put(account, cid, picks))
        if path == "/api/dash/adv/mapshape":
            # 地图可通行轮廓（降采样+压缩，前端按图缓存，切换地图才请求一次）
            account, err = self._dash_account(query, body)
            if account is None:
                return encode({"ok": False, "error": err})
            try:
                cid = int(query.get("charId", 0))
            except (TypeError, ValueError):
                cid = 0
            rec = next((c for c in self.db.list_characters(account.id)
                        if c["id"] == cid), None)
            if rec is None:
                return encode({"ok": False, "error": "角色不存在或不属于该账号。"})
            ok, why = self.afk_dash.gate(account, rec)
            if not ok:
                return encode({"ok": False, "error": why})
            # 只允许白名单图或角色当前所在图的轮廓（准备期人会回补给城，
            # 定位面板要画补给城轮廓；图号由服务端状态给出，无枚举风险）
            mid = str(query.get("map", "")).strip().upper()
            valid = {m["id"].upper() for m in self.afk_dash.whitelist()}
            cur = self.world.player(rec["name"])
            cur_map = (cur.map.name.upper() if cur is not None and cur.map
                       else str(rec.get("map_name", "")).upper())
            if mid not in valid and mid != cur_map:
                return encode({"ok": False, "error": "仅白名单地图或角色当前图支持轮廓查看。"})
            # raw=1：老手机内核无 DecompressionStream，走不压缩 base64
            return encode(self.afk_dash.map_shape(mid, raw=query.get("raw") == "1"))
        if path == "/api/dash/adv/action" and method.upper() == "POST":
            account, err = self._dash_account(query, body)
            if account is None:
                return encode({"ok": False, "error": err})
            try:
                data = json.loads(body.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return encode({"ok": False, "error": "请求格式错误。"})
            try:
                cid = int(data.get("charId", 0))
            except (TypeError, ValueError):
                cid = 0
            rec = next((c for c in self.db.list_characters(account.id)
                        if c["id"] == cid), None)
            if rec is None:
                return encode({"ok": False, "error": "角色不存在或不属于该账号。"})
            ok, why = self.afk_dash.gate(account, rec)
            if not ok:
                return encode({"ok": False, "error": why})
            action = str(data.get("action") or "")
            if action == "remoteStart":
                map_id = str(data.get("mapId") or "").strip().upper()
                valid = {m["id"].upper() for m in self.afk_dash.whitelist()}
                if map_id not in valid:
                    return encode({"ok": False, "error": "地图不在挂机地点白名单内。"})
                try:
                    minutes = int(data.get("minutes", 60))
                except (TypeError, ValueError):
                    minutes = 60
                minutes = max(10, min(720, minutes))
                mode = str(data.get("mode") or "hunt")
                ok2, why2 = self.afk.remote_start(rec, map_id, minutes, mode=mode)
                self.gm_log.event("afk_remote_start", account=account.username,
                                  char=rec["name"], map=map_id, mode=mode,
                                  minutes=minutes, ok=ok2, reason=why2)
                return encode({"ok": ok2, "reason": why2})
            if action == "stop":
                p = next((q for q in self.world.players()
                          if q.character_id == cid), None)
                ok2, why2 = self.afk.dash_stop(p, cid)
                return encode({"ok": ok2, "reason": why2})
            if action == "claim":
                # 网页签到 = 玛法领路人令牌领取（同一 character_afk 账本、
                # 同一换日口径）。角色不需要在线——claim_gift 只需要
                # character_id 与 world 的配置/db 句柄，构造轻量代理对象。
                p = next((q for q in self.world.players()
                          if q.character_id == cid), None)
                if p is None:
                    p = _DashClaimProxy(cid, rec["name"])
                ok2, why2 = claim_gift(self.world, p)
                self.gm_log.event("afk_dash_claim", account=account.username,
                                  char=rec["name"], ok=ok2, reason=why2)
                return encode({"ok": ok2, "reason": why2,
                               "quota": self.afk_dash._quota(cid)})
            return encode({"ok": False, "error": f"未知操作：{action}"})
        if path == "/api/dash/action" and method.upper() == "POST":
            account, err = self._dash_account(query, body)
            if account is None:
                return encode({"ok": False, "error": err})
            try:
                data = json.loads(body.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return encode({"ok": False, "error": "请求格式错误。"})
            cid_try = data.get("charId", 0)
            scope = str(data.get("scope") or "autopilot")
            action = str(data.get("action") or "")
            if scope == "afk":
                # 离线修炼后台只保留「中止/取消」：角色可能已下线但仍以离线
                # 代理身份留在世界里（NullSession），不能走 _dash_player 的
                # 在线真人匹配；按 character_id 在世界里查（含离线代理）。
                rec = next((c for c in self.db.list_characters(account.id)
                            if c["id"] == cid_try), None)
                if rec is None:
                    return encode({"ok": False, "error": "角色不存在或不属于该账号。"})
                p = next((q for q in self.world.players()
                          if q.character_id == rec["id"]), None)
                if action == "stop":
                    ok, why = self.afk.dash_stop(p, cid_try)
                else:
                    return encode({"ok": False, "error": f"未知操作：{action}"})
                return encode({"ok": ok, "reason": why})
            p = self._dash_player(account, cid_try)
            if p is None:
                return encode({"ok": False, "error": "角色未在线，无法操作挂机。"})
            if scope == "autopilot":
                if action == "on":
                    ok, why = self.autopilot.enable(
                        p, data.get("preset"), no_butch=data.get("noButch"))
                elif action == "off":
                    ok, why = True, "托管已关闭"
                    self.autopilot.disable(p, "后台关闭托管")
                elif action == "pause":
                    ok, why = True, "托管已暂停"
                    self.autopilot.pause(p)
                elif action == "preset":
                    preset = normalize_preset(data.get("preset") or DEFAULT_PRESET)
                    pilot = self.autopilot.get(p)
                    if pilot is not None:
                        pilot.preset = preset
                        ok, why = True, f"已切换托管档位：{PRESETS[preset]['name']}"
                    else:
                        ok, why = False, "托管未开启"
                else:
                    return encode({"ok": False, "error": f"未知操作：{action}"})
            else:
                return encode({"ok": False, "error": f"未知范围：{scope}"})
            return encode({"ok": ok, "reason": why})
        # ---- 股票模拟盘（docs/STOCK-TRADE-PLAN-20261212.md）---------------
        if path == "/api/stock/state":
            account, err = self._dash_account(query, body)
            if account is None:
                return encode({"ok": False, "error": err})
            return encode(self.stock.state(account, query.get("charId", 0)))
        if path == "/api/stock/search":
            account, err = self._dash_account(query, body)
            if account is None:
                return encode({"ok": False, "error": err})
            return encode(self.stock.search(str(query.get("q") or "")))
        if path == "/api/stock/action" and method.upper() == "POST":
            account, err = self._dash_account(query, body)
            if account is None:
                return encode({"ok": False, "error": err})
            try:
                data = json.loads(body.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return encode({"ok": False, "error": "请求格式错误。"})
            cid = data.get("charId", 0)
            payload = {k: v for k, v in data.items() if k != "token"}
            return encode(self.stock.action(account, cid, payload))
        # ---- 离线交易所（docs/EXCHANGE-PLAN-20261213.md，需求 #20）--------
        # 沿用 dash token + charId 体系，不另造鉴权。
        if path == "/api/dash/exchange/list":
            account, err = self._dash_account(query, body)
            if account is None:
                return encode({"ok": False, "error": err})
            return encode(self.exchange.state(account, query.get("charId", 0), query))
        if path in ("/api/dash/exchange/list-item", "/api/dash/exchange/delist",
                    "/api/dash/exchange/buy") and method.upper() == "POST":
            account, err = self._dash_account(query, body)
            if account is None:
                return encode({"ok": False, "error": err})
            try:
                data = json.loads(body.decode("utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("body must be an object")
            except (ValueError, UnicodeDecodeError):
                return encode({"ok": False, "error": "请求格式错误。"})
            cid = data.get("charId", 0)
            payload = {k: v for k, v in data.items() if k != "token"}
            if path.endswith("list-item"):
                return encode(self.exchange.list_item(account, cid, payload))
            if path.endswith("delist"):
                return encode(self.exchange.delist(account, cid, payload))
            return encode(self.exchange.buy(account, cid, payload))
        # ---- 矿石锻造（docs/FORGE-PLAN-20261213.md，需求 #21）------------
        if path == "/api/dash/forge/state":
            account, err = self._dash_account(query, body)
            if account is None:
                return encode({"ok": False, "error": err})
            return encode(self.forge.state(account, query.get("charId", 0)))
        if path == "/api/dash/forge/do" and method.upper() == "POST":
            account, err = self._dash_account(query, body)
            if account is None:
                return encode({"ok": False, "error": err})
            try:
                data = json.loads(body.decode("utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("body must be an object")
            except (ValueError, UnicodeDecodeError):
                return encode({"ok": False, "error": "请求格式错误。"})
            cid = data.get("charId", 0)
            payload = {k: v for k, v in data.items() if k != "token"}
            return encode(self.forge.do(account, cid, payload))
        if path == "/api/migration":
            return encode({
                "implementation": "python-stdlib",
                "totalTypes": len(ALL_TYPES),
                "migrated": sorted(MIGRATED_TYPES),
                "migratedCount": len(MIGRATED_TYPES),
                "pendingCount": len(PENDING_TYPES),
                "pending": sorted(PENDING_TYPES),
                "pendingHitCounts": dict(self.pending_hits),
                "stage": "all-46-types",
            })
        return None
