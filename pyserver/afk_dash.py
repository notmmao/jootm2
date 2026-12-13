"""挂机后台「高级功能」视图层（docs/AFK-ADVANCED-PLAN.md，2026-12-10 拍板）。

afk.py 是离线挂机的**内核**（tick 决策、补给闭环、结算），本模块只做
**后台观察与远程操作**：把「人不在游戏里」的角色状态、位置、事件流整理成
HTTP 可消费的数据，并做高级功能的门禁判定。这样拆的原因（用户 2026-12-10
指示「必要时对 afk.py 拆解」）：afk.py 已 3.3k 行，视图/取数逻辑混在内核里
会继续膨胀；后台语义（免登录启动、日志聚合）与挂机决策完全正交。

对内核的唯一依赖是一个原语：``OfflineAgentManager.remote_start``
（内部复用 promote 的全部门禁/预扣/日志链），本模块负责它之上的
参数校验与门禁（VIP / 等级 / 白名单）。

数据源全部是**只读**：
* 角色状态/余额 → db（离线时读存档，运行中读世界里的代理对象）；
* 事件流 → ``data/afk-logs/<日期>_<角色名>.jsonl``（内核既有 JSONL，
  不另开日志）+ ``data/ops-logs/drop/<日期>.jsonl`` 按 owner=角色名过滤；
* 地图标题 → ``world.map_titles``（MapInfo.txt 解析结果）。

带宽约束（2026-11-29 最高优先级）：事件流单次上限 ``afk.dashEventsLimit``
条、只回传渲染需要的最小字段，展示文案在前端映射。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .util import now_ms

# 事件流里跳过的内核噪声类型：sample 每分钟一条状态采样（信息流太长
# 会被它淹没，状态另有 /adv 面板），watch 是观战心跳。
_SKIP_KINDS = frozenset({"sample", "watch"})

# drop 日志单条最小化后保留的字段（其余 chance/boost/groundId 等太细）
_DROP_KEYS = ("monster", "item", "gold", "count", "elite")


class AfkDash:
    """/api/dash 高级接口的取数与门禁（薄视图层，无状态、无后台线程）。"""

    def __init__(self, service: Any):
        self.service = service
        # 轮廓降采样结果按图缓存（flags 静态、算一次终身有效，省 CPU）
        self._shape_cache: dict[str, tuple] = {}

    # ---- 门禁 -----------------------------------------------------------

    def whitelist(self) -> list[dict]:
        """配置串 "D401:比奇矿区" → [{"id","title"}]。"""
        out = []
        for item in self.service.config.afk_dash_maps:
            mid, _, title = str(item).partition(":")
            mid = mid.strip()
            if mid:
                out.append({"id": mid, "title": (title or mid).strip()})
        return out

    def _is_vip(self, account) -> bool:
        """VIP 判定占位：服务器尚无付费/VIP 体系（afk.dashVipEnabled=0 时
        全员放开）；开关打开后，当前以 GM 账号表充当 VIP 白名单。"""
        from .config import GM_ACCOUNTS
        return account.username in GM_ACCOUNTS

    def gate(self, account, rec: dict) -> tuple[bool, str]:
        """高级功能门禁：总开关 → VIP → 等级。返回 (可用, 拒绝原因)。"""
        cfg = self.service.config
        if not cfg.afk_dash_enabled:
            return False, "高级功能未开放。"
        if cfg.afk_dash_vip_enabled and not self._is_vip(account):
            return False, "高级功能仅限 VIP（付费体系上线后开放）。"
        if int(rec.get("level", 0)) < cfg.afk_dash_min_level:
            return False, (f"高级功能需要 {cfg.afk_dash_min_level} 级，"
                           f"当前 {rec.get('level', 0)} 级。")
        return True, ""

    # ---- 聚合视图：状态 + 定位 + 余额 + 白名单 + 事件流 ------------------

    def state(self, account, cid: int, with_events: bool = True) -> dict:
        """一次性返回高级面板所需的全部数据（前端 8~10s 轮询这一个接口）。"""
        cfg = self.service.config
        world = self.service.world
        db = self.service.db
        rec = next((c for c in db.list_characters(account.id)
                    if c["id"] == cid), None)
        if rec is None:
            return {"ok": False, "error": "角色不存在或不属于该账号。"}
        ok, why = self.gate(account, rec)
        p = world.player(rec["name"])  # 代理或真人（在线时都有）
        if not ok:
            # 门禁不过：只回基础信息，不给位置/白名单/事件流（数据面收口）
            # ——与在不在线无关，在线角色同样不能绕过。
            return {"ok": True, "advOk": False, "gate": why,
                    "char": self._char_brief(rec, p)}
        out: dict[str, Any] = {
            "ok": True, "advOk": True,
            "minLevel": cfg.afk_dash_min_level,
            "maps": self.whitelist(),
            "char": self._char_brief(rec, p),
            "quota": self._quota(cid),
            "pos": self._position(rec, p),
            "running": None,
            "plan": None,
        }
        if p is not None and getattr(p, "afk_offline", False):
            pilot = self.service.afk._pilots.get(p.id)
            if pilot is not None:
                out["running"] = {
                    "startedAt": pilot.started_at,
                    "remaining": int(pilot.remaining),
                    "kills": pilot.kills,
                    "deaths": pilot.deaths,
                    "status": pilot.status,
                    "map": p.map.name if p.map else "",
                    # 非空 = 正在走补给/启动准备状态机（回城清包修装买药）
                    "supplyState": pilot.supply_state or "",
                    "elapsedMin": max(0, int((now_ms() - pilot.started_at) // 60_000)),
                    "goldDelta": p.gold - pilot.gold_start,
                    "expGained": self.service.afk._exp_gained(world, pilot, p),
                }
            plan = getattr(p, "afk_plan", None)
            if plan:
                out["plan"] = dict(plan)
        elif p is not None:
            plan = getattr(p, "afk_plan", None)
            if plan:
                out["plan"] = dict(plan)
        if with_events:
            out["events"] = self.events(rec["name"], cfg.afk_dash_events_limit)
        return out

    # ---- 离线仓库管理（docs/AFK-STORAGE-PLAN.md，2026-12-11）--------------
    # 只读查存档（角色不必在线）；标记状态由前端内存态持有，服务端不落库。

    def _best_sell_price(self, w, t, it: dict) -> int:
        """全服肯出最高收购价的商店价，仅作展示参考（真实成交按执行时 NPC）。"""
        if t is None:
            return 0
        best = 0
        for npcs in getattr(w, "npcs_by_map", {}).values():
            for npc in npcs:
                if not getattr(npc, "merchant", False):
                    continue
                try:
                    price = int(self.service._sell_price(npc, t, it))
                except Exception:
                    continue
                if price > best:
                    best = price
        return best

    def _item_view(self, w, it: dict) -> dict:
        """单件物品的最小展示视图：名称/耐久/属性/收购估价/保护标记。"""
        from .afk import is_rare_equip
        t = w.item_templates.get(int(it.get("index", 0)))
        return {
            "makeIndex": int(it.get("makeIndex", 0) or 0),
            "index": int(it.get("index", 0) or 0),
            "name": getattr(t, "name", "?"),
            "looks": int(getattr(t, "looks", 0) or 0),
            "dura": int(it.get("durability", 0) or 0),
            "duraMax": int(it.get("durabilityMax", 0) or 0),
            "sellPrice": self._best_sell_price(w, t, it),
            "stdPrice": int(getattr(t, "price", 0) or 0),
            "protected": bool(is_rare_equip(w, t)),
        }

    def storage_view(self, account, cid: int) -> dict:
        """离线读仓库/背包/已装备（高级功能门禁）。角色在线与否都能读。"""
        db, world = self.service.db, self.service.world
        rec = next((c for c in db.list_characters(account.id)
                    if c["id"] == cid), None)
        if rec is None:
            return {"ok": False, "error": "角色不存在或不属于该账号。"}
        ok, why = self.gate(account, rec)
        if not ok:
            return {"ok": False, "error": why}
        p = world.player(rec["name"])   # 有则读实时，没有读存档
        if p is not None:
            bag, storage = p.bag, p.storage
            equip = p.equipment
        else:
            bag = list(rec.get("items") or [])
            storage = list(rec.get("storage") or [])
            equip = [None] * 13
            for it in bag:
                slot = int(it.get("slot", -1))
                if 0 <= slot < len(equip) and equip[slot] is None:
                    equip[slot] = it
            bag = [it for it in bag if int(it.get("slot", -1)) < 0]
        def group(items):
            return [self._item_view(world, it) for it in items if it]
        return {
            "ok": True, "charName": rec["name"],
            "storage": group(storage),
            "bag": group(bag),
            "equipment": [group([it])[0] if it else None for it in equip],
            "storageCap": 39,
        }

    def storage_sell(self, account, cid: int, picks: list,
                     confirm_protected: bool = False) -> dict:
        """离线卖出勾选物品（高级功能门禁 + 硬门禁：不在线且不在修炼）。

        ``picks`` 只接受 ``{"source": "storage"|"bag", "makeIndex": int}``，
        逐件校验来源/归属，绝不卖未勾选的或已装备的物品。保护类物品需
        ``confirm_protected=True``（前端先提醒、用户确认后带上来）。
        """
        db, world = self.service.db, self.service.world
        rec = next((c for c in db.list_characters(account.id)
                    if c["id"] == cid), None)
        if rec is None:
            return {"ok": False, "error": "角色不存在或不属于该账号。"}
        ok, why = self.gate(account, rec)
        if not ok:
            return {"ok": False, "error": why}
        # 硬门禁：world 里存在该角色（真人在线或修炼代理）一律拒绝
        if world.player(rec["name"]) is not None:
            return {"ok": False, "error": "角色当前在线或正在离线修炼，不能执行离线卖出。"}
        # 逐件校验 picks 合法：来源/实例存在，且（若保护类）已确认
        clean: list[dict] = []
        for raw in (picks or []):
            if not isinstance(raw, dict):
                continue
            source = str(raw.get("source") or "")
            if source not in ("storage", "bag"):
                continue
            try:
                mi = int(raw.get("makeIndex", 0))
            except (TypeError, ValueError):
                continue
            if mi <= 0:
                continue
            it = next((x for x in (rec.get("storage") if source == "storage"
                                   else rec.get("items") or [])
                       if int(x.get("makeIndex", 0)) == mi), None)
            if it is None:
                continue
            t = world.item_templates.get(int(it.get("index", 0)))
            from .afk import is_rare_equip
            if is_rare_equip(world, t) and not confirm_protected:
                return {"ok": False,
                        "error": f"「{getattr(t, 'name', '?')}」是保护类物品，"
                                 f"请确认后再卖出。",
                        "needConfirm": True}
            clean.append({"source": source, "makeIndex": mi})
        if not clean:
            return {"ok": False, "error": "没有有效的待卖出物品。"}
        from .afk_store_sell import StoreSellExecutor
        return StoreSellExecutor(self.service).run(rec, clean)

    def storage_put(self, account, cid: int, picks: list) -> dict:
        """离线把勾选的背包件存入仓库（需求 2026-12-13）。

        门禁与 ``storage_sell`` 同口径：高级功能门禁 + 硬门禁（不在线且不在
        离线修炼）；``picks`` 只接受 ``{"source": "bag", "makeIndex": int}``，
        逐件校验存在于背包存档且未装备，已装备件静默剔除（须先卸下）。
        """
        db, world = self.service.db, self.service.world
        rec = next((c for c in db.list_characters(account.id)
                    if c["id"] == cid), None)
        if rec is None:
            return {"ok": False, "error": "角色不存在或不属于该账号。"}
        ok, why = self.gate(account, rec)
        if not ok:
            return {"ok": False, "error": why}
        if world.player(rec["name"]) is not None:
            return {"ok": False, "error": "角色当前在线或正在离线修炼，不能执行离线存物。"}
        # 需求 #20：交易所买入可突破 39 格；超限期间其它存仓入口只取不存。
        if len(rec.get("storage") or []) > 39:
            return {"ok": False,
                    "error": "仓库处于交易所超限状态（>39 格），只能取出，不能存入。"}
        clean: list[int] = []
        for raw in (picks or []):
            if not isinstance(raw, dict):
                continue
            if str(raw.get("source") or "") != "bag":
                continue
            try:
                mi = int(raw.get("makeIndex", 0))
            except (TypeError, ValueError):
                continue
            if mi <= 0 or mi in clean:
                continue
            it = next((x for x in (rec.get("items") or [])
                       if int(x.get("makeIndex", 0)) == mi), None)
            if it is None or int(it.get("slot", -1)) >= 0:
                continue
            clean.append(mi)
        if not clean:
            return {"ok": False, "error": "没有有效的待存入物品。"}
        from .afk_store_sell import StoreSellExecutor
        return StoreSellExecutor(self.service).run_put(rec, clean)

    def _char_brief(self, rec: dict, p) -> dict:
        """角色状态：在线/有代理时读世界对象（实时），否则读存档（离线）。"""
        if p is not None:
            return {"name": p.name, "level": p.level, "job": p.job,
                    "hp": p.hp, "maxHp": p.max_hp, "mp": p.mp, "maxMp": p.max_mp,
                    "exp": p.exp, "maxExp": p.max_exp, "gold": p.gold,
                    "source": "live",
                    "online": p.session is not None
                              and type(p.session).__name__ != "NullSession",
                    "afkActive": bool(getattr(p, "afk_offline", False))}
        from .world import exp_for_level, level_max_hp, level_max_mp
        return {"name": rec["name"], "level": rec["level"], "job": rec["job"],
                "hp": rec["hp"], "maxHp": max(rec["hp"],
                                              level_max_hp(rec["job"], rec["level"])),
                "mp": rec["mp"], "maxMp": max(rec["mp"],
                                              level_max_mp(rec["job"], rec["level"])),
                "exp": rec["exp"], "maxExp": exp_for_level(rec["level"]),
                "gold": rec["gold"], "source": "db",
                "online": False, "afkActive": False}

    def _position(self, rec: dict, p) -> dict:
        """大地图定位：图号 + 标题 + 坐标；图已加载时附尺寸（前端画点位比例）。

        附带**图上活动怪物**（归一化百分比坐标，最多 80 只）供定位面板叠点——
        用户 2026-12-10「能标注怪物更好」。只随 state 轮询回最小字段，窄带宽。
        """
        world = self.service.world
        name = p.map.name if (p is not None and p.map is not None) else rec["map_name"]
        x = p.x if p is not None else rec["x"]
        y = p.y if p is not None else rec["y"]
        gm = world.maps.get(name)
        out = {"map": name, "title": world.map_titles.get(name, name),
               "x": x, "y": y,
               "width": gm.width if gm else None,
               "height": gm.height if gm else None}
        mons = self._monsters(gm)
        if mons:
            out["mons"] = mons
        pals = self._players(gm, rec["name"])
        if pals:
            out["pals"] = pals
        return out

    @staticmethod
    def _players(gm, self_name: str, cap: int = 40) -> list[list[int]]:
        """同图其他玩家 → [[x*1000//W, y*1000//H, flag], ...]（千分比）。

        用户 2026-12-10「本地图其他玩家也要能标注」。排除本角色自身；
        ``flag`` 分色位：0=在线真人、1=离线挂机代理、2=AI 假人（is_bot），
        前端据此分色。上限 40 控带宽（同图人一般个位数）。
        """
        if gm is None:
            return []
        from .world import Player
        W, H = gm.width, gm.height
        if W <= 0 or H <= 0:
            return []
        out: list[list[int]] = []
        for a in gm.actors.values():
            if not isinstance(a, Player) or a.name == self_name:
                continue
            flag = (2 if getattr(a, "is_bot", False)
                    else 1 if getattr(a, "afk_offline", False) else 0)
            out.append([a.x * 1000 // W, a.y * 1000 // H, flag])
            if len(out) >= cap:
                break
        return out

    @staticmethod
    def _monsters(gm, cap: int = 80) -> list[list[int]]:
        """当前图活动怪物 → [[x*1000//W, y*1000//H], ...]（千分比，省字节）。

        只标有威胁的野怪（``master_id < 0`` 排除玩家召唤物），NPC 不在
        ``Monster`` 类型里天然排除。上限 ``cap`` 控带宽，超出丢弃。
        """
        if gm is None:
            return []
        from .world import Monster
        W, H = gm.width, gm.height
        if W <= 0 or H <= 0:
            return []
        out: list[list[int]] = []
        for a in gm.actors.values():
            if not isinstance(a, Monster) or not a.alive or a.master_id >= 0:
                continue
            out.append([a.x * 1000 // W, a.y * 1000 // H])
            if len(out) >= cap:
                break
        return out

    def map_shape(self, name: str, raw: bool = False) -> dict:
        """地图**可通行轮廓**（无材质）：降采样成粗网格，前端 canvas 画灰度。

        用户 2026-12-10：定位只显示坐标太抽象，要体现可通行/不可通行图层。
        设计：
        * 原图可达 1000×800（80 万格），逐格传太大 → 降采样到最长边 ≤110 的
          粗网格，每格值 = 该块内可走比例（0~100）；
        * ``walk_bits_map``（1=可走）按列切片用 C 层 ``sum`` 分块，避免 Python
          逐格循环；
        * cells 默认 zlib+base64 压缩（大片同值，压缩率高，实测约 1~3KB）；
          老手机内核没有 DecompressionStream（iOS<16.4/旧 WebView），传
          ``raw=1`` 走不压缩 base64（≤12.1KB→~16KB，切图才请求一次可接受），
          由 ``enc`` 字段自描述，前端按能力选路（2026-12-10 用户线上反馈）；
        * 只在「切换地图」时请求一次并前端缓存，不进 9s 轮询。
        """
        import base64
        import math
        import zlib
        world = self.service.world
        gm = world.maps.get(name) or world.get_or_load_map(name)
        if gm is None:
            return {"ok": False, "error": f"地图 {name} 无法加载。"}
        W, H = gm.width, gm.height
        entry = self._shape_cache.get(gm.name)
        if entry is None or entry[0] != (W, H):
            MAXC = 110
            step = max(1, math.ceil(max(W, H) / MAXC))
            cols, rows = math.ceil(W / step), math.ceil(H / step)
            bits = gm.walk_bits_map()       # bytearray，索引 x*H + y
            # 每格累加该 step×step 块内可走格数，最后 /块面积*100 得比例
            acc = [0] * (cols * rows)
            area = step * step
            for x in range(W):
                col_slice = bits[x * H:(x + 1) * H]
                cc = x // step
                row_base = cc * rows
                for by in range(rows):
                    s = by * step
                    e = min(s + step, H)
                    acc[row_base + by] += sum(col_slice[s:e])
            cells = bytearray(int(v * 100 / area) for v in acc)
            entry = (W, H, cols, rows, cells)
            self._shape_cache[gm.name] = entry
        _, _, cols, rows, cells = entry
        if raw:
            blob = base64.b64encode(bytes(cells)).decode("ascii")
            enc = "raw"
        else:
            blob = base64.b64encode(zlib.compress(bytes(cells), 6)).decode("ascii")
            enc = "zlib"
        return {"ok": True, "map": gm.name, "width": W, "height": H,
                "cols": cols, "rows": rows, "enc": enc, "cells": blob}

    def _quota(self, cid: int) -> dict:
        cfg = self.service.config
        db = self.service.db
        afk = db.get_afk(cid)
        from .afk import today
        used = afk["used_minutes"] if afk["used_date"] == today() else 0
        claimed = afk["claim_count"] if afk["claim_date"] == today() else 0
        return {"balance": afk["balance"],
                "claimToday": claimed,
                "claimPerDay": cfg.afk_claim_per_day,
                "claimable": claimed < max(1, cfg.afk_claim_per_day),
                "claimMinutes": cfg.afk_claim_minutes,
                "poolCap": cfg.afk_pool_cap_minutes,
                "dailyLimit": cfg.afk_daily_minutes,
                "dailyUsed": used,
                "dailyRemaining": max(0, cfg.afk_daily_minutes - used)}

    # ---- 事件流：AFK JSONL × drop 日志合并 -------------------------------

    def events(self, char_name: str, limit: int) -> list[dict]:
        """最近修炼轨迹 + 掉落，时间倒序合并。

        AFK 日志文件按「日期_角色名」命名（afk_log.py 契约），drop 日志按
        日期分文件（ops_log.py 契约），都只读最近 3 天再截断 limit 条——
        单文件最大 ~110KB（实测 2026-12-07/08），tail 读取成本可忽略。
        """
        cfg = self.service.config
        import datetime as _dt
        days = [(_dt.date.today() - _dt.timedelta(days=i)).isoformat()
                for i in range(3)]
        out: list[dict] = []
        for day in days:
            for rec in self._tail_jsonl(
                    Path(cfg.afk_log_dir) / f"{day}_{_safe(char_name)}.jsonl", 400):
                kind = rec.get("kind", "")
                if kind in _SKIP_KINDS:
                    continue
                out.append(self._shrink_afk(rec))
            for rec in self._tail_jsonl(
                    Path(cfg.ops_log_dir) / "drop" / f"{day}.jsonl", 600):
                if rec.get("owner") != char_name:
                    continue
                out.append({"t": rec.get("t", ""), "k": "drop",
                            "map": rec.get("map", ""),
                            **{k: rec.get(k) for k in _DROP_KEYS if rec.get(k)}})
        out.sort(key=lambda r: str(r.get("t", "")), reverse=True)
        return out[:max(1, int(limit))]

    @staticmethod
    def _shrink_afk(rec: dict) -> dict:
        """AFK 日志事件瘦身：只留前端模板需要渲染的字段。"""
        keep = ("t", "reason", "why", "map", "x", "y", "level", "hp", "maxHp",
                "deaths", "limit", "kills", "goldDelta", "expGained", "plan",
                "remaining", "name", "n", "gold", "cost", "stage", "bonus",
                "count", "consumed", "supplies", "errors", "preset",
                # 出售/丢弃/损耗明细（用户 2026-12-10：日志「出售物品」太空）
                "item", "income", "npc", "price", "slotName")
        out = {"t": rec.get("t", ""), "k": rec.get("kind", "")}
        for key in keep:
            if key in rec:
                out[key] = rec[key]
        return out

    @staticmethod
    def _tail_jsonl(path: Path, max_lines: int) -> list[dict]:
        """读 JSONL 文件末尾若干行（跳过可能的截断首行）；文件缺失回空。"""
        try:
            if not path.exists():
                return []
            size = path.stat().st_size
            with path.open("rb") as f:
                if size > max_lines * 700:
                    f.seek(size - max_lines * 700)
                    f.readline()          # 丢弃可能被截断的半行
                data = f.read()
        except OSError:
            return []
        rows: list[dict] = []
        for line in data.decode("utf-8", "replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict):
                rows.append(r)
        return rows[-max_lines:]


def _safe(name: str) -> str:
    """与 afk_log._safe_name 一致的文件名清洗（角色名进文件名）。"""
    bad = '<>:"/\\|?*\n\r\t'
    out = "".join("_" if c in bad else c for c in (name or "unknown"))
    return (out.strip().strip(".") or "unknown")[:64]
