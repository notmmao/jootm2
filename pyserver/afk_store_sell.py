"""离线仓库管理·卖出执行器（docs/AFK-STORAGE-PLAN.md，2026-12-11）。

后台对**当前不在线、且不在离线修炼**的角色，把用户勾选（前端内存态标记）
的仓库/背包物品真实卖出：临时以 NullSession 载入角色 → 走到仓库 NPC 取出
仓库件 → 走到肯收购的商店 NPC → 走现有 ``_sell_item`` 协议成交 → 记
``item_sell`` 日志 → 落库退场。不是账目增减，全程走游戏内既有链路。

不进 ``OfflineAgentManager._pilots``：不扣修炼时长、不占名额、不跑战斗 tick。
整个执行在一次请求里同步完成（有步数/时间上限兜底），不需要后台状态机。
"""
from __future__ import annotations

from typing import Any

from .util import now_ms

# 执行上限：单件走位最多 STEPS 步、整批最多 BATCH_MS 毫秒，超时/卡死快速收尾
_MAX_STEPS = 1400
_BATCH_MS = 120_000
_NPC_RANGE = 12          # 交易前走到切比雪夫 <=12（_storage_take 硬限 <15）


class StoreSellExecutor:
    """一次同步卖出执行；每次调用构造新实例，不跨请求持有状态。"""

    def __init__(self, service: Any):
        self.service = service

    # ---- 对外入口 -------------------------------------------------------
    def run(self, rec: dict, picks: list[dict]) -> dict:
        """执行卖出。picks = [{"source": "storage"|"bag", "makeIndex": int}]。

        门禁在调用方（afk_dash）已做归属/等级校验；这里复检**角色必须不在线
        且不在离线修炼**—— worlds 里存在的角色一律拒绝（真人或 NullSession
        代理都算占用），只有完全离线的角色能被临时载入执行。
        """
        srv = self.service
        w = srv.world
        name = rec["name"]
        if w.player(name) is not None:
            return {"ok": False, "error": "角色当前在线或正在离线修炼，请先停止再操作。"}
        if not picks:
            return {"ok": False, "error": "没有勾选要卖出的物品。"}

        ns = self._session(rec)
        try:
            srv._do_enter(ns, name, deliver_afk_reports=False)
        except Exception as e:
            return {"ok": False, "error": f"载入角色失败：{type(e).__name__}: {e}"}
        p = w.player(name)
        if p is None:
            return {"ok": False, "error": "载入角色失败（世界中找不到角色）。"}

        log = None
        results: list[dict] = []
        started = now_ms()
        try:
            log = self._open_log(p)
            for pick in picks:
                if now_ms() - started > _BATCH_MS:
                    results.append(self._fail(pick, "批量执行超时，剩余物品未处理"))
                    break
                source = str(pick.get("source") or "")
                mi = int(pick.get("makeIndex", 0) or 0)
                results.append(self._sell_one(w, p, source, mi, log))
            gold = int(getattr(p, "gold", 0) or 0)
            return {"ok": True, "results": results, "gold": gold,
                    "sold": sum(1 for r in results if r.get("ok")),
                    "failed": sum(1 for r in results if not r.get("ok"))}
        finally:
            # 无论成败都要落库退场：卖出的背包/仓库/金币变化必须保存，
            # 否则角色下次登录回滚；异常也不能把临时角色留在世界里。
            if log is not None:
                try:
                    log.close()
                except Exception:
                    pass
            try:
                srv.persist(p)
            finally:
                w.remove_player(p)

    # ---- 会话 / 日志 -----------------------------------------------------
    @staticmethod
    def _session(rec: dict):
        from .afk import NullSession
        return NullSession(int(rec.get("account_id", 0)), "")

    def _open_log(self, p):
        mgr = getattr(self.service, "afk", None)
        if mgr is None:
            return None
        try:
            return mgr._open_log(p)
        except Exception:
            return None

    def _log(self, log, p, kind: str, **fields) -> None:
        if log is None:
            return
        try:
            log.event(kind, now_ms(), **fields)
        except Exception:
            pass

    # ---- 单件执行 -------------------------------------------------------
    def _sell_one(self, w, p, source: str, mi: int, log) -> dict:
        tpl = w.item_templates
        # 1) 取物（仓库件）：走到仓库 NPC → storageTake 到背包
        if source == "storage":
            it = next((x for x in p.storage if int(x.get("makeIndex", 0)) == mi), None)
            if it is None:
                return self._fail({"source": source, "makeIndex": mi}, "仓库中已无此物品")
            t = tpl.get(int(it.get("index", 0)))
            storage_npc = self._find_storage_npc(w, p)
            if storage_npc is None:
                return self._fail({"source": source, "makeIndex": mi},
                                  "本图没有可使用的仓库 NPC",
                                  name=getattr(t, "name", "?"))
            if not self._walk_to(w, p, storage_npc.x, storage_npc.y):
                return self._fail({"source": source, "makeIndex": mi},
                                  "无法走到仓库 NPC", name=getattr(t, "name", "?"))
            before = len(p.bag)
            self.service._storage_take(p.session, {
                "type": "storageTake", "npcId": storage_npc.id, "makeIndex": mi})
            if len(p.bag) <= before:
                return self._fail({"source": source, "makeIndex": mi},
                                  "取物失败（背包可能已满）", name=getattr(t, "name", "?"))
            self._log(log, p, "storage_take", item=getattr(t, "name", "?"),
                      makeIndex=mi, npc=storage_npc.name)
            it = next((x for x in p.bag if int(x.get("makeIndex", 0)) == mi), it)
        elif source == "bag":
            it = next((x for x in p.bag if int(x.get("makeIndex", 0)) == mi), None)
            if it is None:
                return self._fail({"source": source, "makeIndex": mi}, "背包中已无此物品")
        else:
            return self._fail({"source": source, "makeIndex": mi}, "未知物品来源")

        # 2) 卖货：找本图肯收购的最近商人 → 走过去 → _sell_item → item_sell 日志
        t = tpl.get(int(it.get("index", 0)))
        npc = self._find_buyer(w, p, t, it)
        if npc is None:
            return self._fail({"source": source, "makeIndex": mi},
                              "本图没有收购该物品的商店", name=getattr(t, "name", "?"))
        if not self._walk_to(w, p, npc.x, npc.y):
            return self._fail({"source": source, "makeIndex": mi},
                              "无法走到收购商店", name=getattr(t, "name", "?"))
        # 最终校验：走位期间物品可能因拾取/丢弃变化，按 makeIndex 重新定位
        found = next((x for x in p.bag if int(x.get("makeIndex", 0)) == mi), None)
        if found is None:
            return self._fail({"source": source, "makeIndex": mi},
                              "卖出前物品已不在背包", name=getattr(t, "name", "?"))
        price = int(self.service._sell_price(npc, t, found))
        if price <= 0:
            return self._fail({"source": source, "makeIndex": mi},
                              "商店不收购该物品", name=getattr(t, "name", "?"))
        gold_before = int(getattr(p, "gold", 0) or 0)
        self.service._sell_item(p.session, {
            "type": "sellItem", "npcId": npc.id, "makeIndex": mi})
        income = int(getattr(p, "gold", 0) or 0) - gold_before
        item_name = getattr(t, "name", "?")
        self._log(log, p, "item_sell", item=item_name, npc=npc.name,
                  income=income, gold=int(getattr(p, "gold", 0) or 0),
                  source=source)
        return {"ok": True, "source": source, "makeIndex": mi,
                "name": item_name, "npc": npc.name, "price": price,
                "income": income}

    # ---- 存入仓库入口（需求 2026-12-13：后台把背包件存入仓库）----------
    def run_put(self, rec: dict, make_indexes: list[int]) -> dict:
        """执行背包→仓库存入。门禁口径与 run 一致：角色必须完全离线。

        ``make_indexes`` 为背包物品实例号；逐件走仓库 NPC 后调用现有
        ``_storage_store`` 协议（含原版容量 39、NPC 同图 15 格校验），
        全程走游戏内链路而非账目增减。
        """
        srv = self.service
        w = srv.world
        name = rec["name"]
        if w.player(name) is not None:
            return {"ok": False, "error": "角色当前在线或正在离线修炼，请先停止再操作。"}
        picked = [int(mi) for mi in make_indexes if int(mi or 0) > 0]
        if not picked:
            return {"ok": False, "error": "没有勾选要存入的物品。"}

        ns = self._session(rec)
        try:
            srv._do_enter(ns, name, deliver_afk_reports=False)
        except Exception as e:
            return {"ok": False, "error": f"载入角色失败：{type(e).__name__}: {e}"}
        p = w.player(name)
        if p is None:
            return {"ok": False, "error": "载入角色失败（世界中找不到角色）。"}

        log = None
        results: list[dict] = []
        started = now_ms()
        try:
            log = self._open_log(p)
            for mi in picked:
                if now_ms() - started > _BATCH_MS:
                    results.append(self._fail({"makeIndex": mi},
                                              "批量执行超时，剩余物品未处理"))
                    break
                results.append(self._put_one(w, p, mi, log))
            return {"ok": True, "results": results,
                    "stored": sum(1 for r in results if r.get("ok")),
                    "failed": sum(1 for r in results if not r.get("ok")),
                    "storageCount": len(p.storage)}
        finally:
            # 与卖出同理：无论成败都落库退场，存仓的背包/仓库变化必须保存。
            if log is not None:
                try:
                    log.close()
                except Exception:
                    pass
            try:
                srv.persist(p)
            finally:
                w.remove_player(p)

    def _put_one(self, w, p, mi: int, log) -> dict:
        it = p.bag_item(mi)
        if it is None:
            return self._fail({"makeIndex": mi}, "背包中已无此物品")
        if int(it.get("slot", -1)) >= 0:
            return self._fail({"makeIndex": mi}, "已装备的物品不能直接存入，请先卸下",
                              name=self._tpl_name(w, it))
        if len(p.storage) >= 39:
            return self._fail({"makeIndex": mi}, "仓库已满（39 格）",
                              name=self._tpl_name(w, it))
        storage_npc = self._find_storage_npc(w, p)
        if storage_npc is None:
            return self._fail({"makeIndex": mi}, "本图没有可使用的仓库 NPC",
                              name=self._tpl_name(w, it))
        if not self._walk_to(w, p, storage_npc.x, storage_npc.y):
            return self._fail({"makeIndex": mi}, "无法走到仓库 NPC",
                              name=self._tpl_name(w, it))
        item_name = self._tpl_name(w, it)
        before = len(p.storage)
        self.service._storage_store(p.session, {
            "type": "storageStore", "npcId": storage_npc.id, "makeIndex": mi})
        if len(p.storage) <= before:
            return self._fail({"makeIndex": mi}, "存入失败（仓库可能已满）",
                              name=item_name)
        self._log(log, p, "storage_put", item=item_name, makeIndex=mi,
                  npc=storage_npc.name)
        return {"ok": True, "source": "bag", "makeIndex": mi,
                "name": item_name, "npc": storage_npc.name}

    @staticmethod
    def _tpl_name(w, it: dict) -> str:
        t = w.item_templates.get(int(it.get("index", 0)))
        return str(getattr(t, "name", "?"))

    @staticmethod
    def _fail(pick: dict, reason: str, name: str = "?") -> dict:
        return {"ok": False, "source": pick.get("source", ""),
                "makeIndex": int(pick.get("makeIndex", 0) or 0),
                "name": name, "reason": reason}

    # ---- 找 NPC ---------------------------------------------------------
    def _find_storage_npc(self, w, p):
        """本图带 @storage 段、可存取的最近商人（口径同 afk.warehouse_npc_on_map）。"""
        from .afk import npc_can_store
        best, best_d = None, 1 << 30
        for npc in w.npcs_by_map.get(p.map.name if p.map else "", ()):
            if not getattr(npc, "merchant", False) or npc.map is not p.map:
                continue
            if not npc_can_store(npc):
                continue
            d = max(abs(npc.x - p.x), abs(npc.y - p.y))
            if d < best_d:
                best, best_d = npc, d
        return best

    def _find_buyer(self, w, p, t, it):
        """本图肯按商店价收购该件的最近商人（口径同 afk._supply_sell_npc）。"""
        if t is None:
            return None
        best, best_d = None, 1 << 30
        for npc in w.npcs_by_map.get(p.map.name if p.map else "", ()):
            if not getattr(npc, "merchant", False) or npc.map is not p.map:
                continue
            try:
                if int(self.service._sell_price(npc, t, it)) <= 0:
                    continue
            except Exception:
                continue
            d = max(abs(npc.x - p.x), abs(npc.y - p.y))
            if d < best_d:
                best, best_d = npc, d
        return best

    # ---- 走位 -----------------------------------------------------------
    def _walk_to(self, w, p, tx: int, ty: int) -> bool:
        """一次性 A* 求整条路，逐格 try_move 走过去；卡住/超步数返回 False。"""
        from .autopilot import PathPlanner
        if p.map is None:
            return False
        if max(abs(p.x - tx), abs(p.y - ty)) <= _NPC_RANGE:
            return True
        try:
            plan = PathPlanner(p.map, p.x, p.y, tx, ty, False)
            state = plan.advance(budget_ms=30, max_nodes=120_000)
            if state != "done":
                return False
            path = plan.build()
        except Exception:
            return False
        if not path:
            return False
        steps = 0
        stalled = 0
        for d in path:
            if steps >= _MAX_STEPS:
                return False
            if max(abs(p.x - tx), abs(p.y - ty)) <= _NPC_RANGE:
                return True
            before = (p.x, p.y)
            self.service._move(p.session, {"type": "move", "dir": int(d), "run": True})
            if (p.x, p.y) == before:
                stalled += 1
                if stalled >= 4:
                    return False
            else:
                stalled = 0
            steps += 1
        return max(abs(p.x - tx), abs(p.y - ty)) <= _NPC_RANGE
