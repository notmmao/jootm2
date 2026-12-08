"""外服入侵活动（mod 自带逻辑，核心零活动代码）。

设计意图见 ``docs/FOREIGN_INVASION_PLAN.md``。本文件只编排活动语义：
周窗口 → 预告 → 倒计时 → 生成入侵者 bot → 全服击杀播报与积分统计 →
结算清场 → GM 控制。bot 的主动寻人/有限药/复活行为在 ``pyserver/bots.py``
的通用 ``mode="invader"`` 里，这里不含任何战斗实现。

复用上次怪物攻城确立的通用能力：
* ``eventNotice`` / ``eventCountdown`` / ``eventBgm``（HANDOFF-MODS §10）；
* 轮询式统计（零核心 hook）；
* 自带 JSONL 日志，IO 异常吞掉，绝不拖停活动。

音频走 mod 自带 assets/：服务端静态路由 ``/resources/mods/<id>/assets/``
直接暴露文件，事件消息下发 URL，前端 SoundManager 直接播放，不经编号索引。
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

from pyserver.gamedata import read_lines
from pyserver.world import Player, now_ms

_CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"
# invasion.py → logic → foreign-invasion → mods → 项目根
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_LOG_DIR = _PROJECT_ROOT / "data" / "invasion-logs"

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off", ""}

MOD_ID = "foreign-invasion"
ASSETS_PREFIX = f"/resources/mods/{MOD_ID}/assets/"


def _asset_url(name: Any) -> str | None:
    """assets/ 下的文件名 → 可下发 URL；拒绝路径穿越/URL 保留字符/控制字符，
    中文与空格名允许并做百分号编码（服务端静态路由会 unquote 还原）。"""
    if not isinstance(name, str) or not name:
        return None
    if any(c in name for c in ("/", "\\", "?", "#", "..")):
        return None
    if any(ord(c) < 0x20 or 0x7F <= ord(c) <= 0x9F for c in name):
        return None
    return ASSETS_PREFIX + quote(name, safe="")


class InvasionLog:
    """mod 自有 JSONL 日志。纯标准库、缓冲批量落盘、IO 异常吞掉、按天切文件。"""

    _FLUSH_MAX_LINES = 32
    _FLUSH_MAX_INTERVAL = 5.0
    _IMMEDIATE = frozenset({
        "config_load", "notice", "countdown_start", "start", "settle",
        "gm", "stop", "error",
    })

    def __init__(self, root: Path | str, enabled: bool = True) -> None:
        self.root = Path(root)
        self.enabled = bool(enabled)
        self.path: Path | None = None
        self._fh = None
        self._day = ""
        self._buf: list[str] = []
        self._last_flush = time.time()
        self.dropped = 0
        self.error = ""

    def event(self, kind: str, **fields: Any) -> None:
        if not self.enabled:
            return
        rec: dict[str, Any] = {"t": time.strftime("%Y-%m-%d %H:%M:%S"), "kind": kind}
        rec.update(fields)
        try:
            self._buf.append(json.dumps(rec, ensure_ascii=False,
                                        separators=(",", ":"), default=str))
        except Exception:
            self.dropped += 1
            return
        if (kind in self._IMMEDIATE or len(self._buf) >= self._FLUSH_MAX_LINES
                or time.time() - self._last_flush >= self._FLUSH_MAX_INTERVAL):
            self.flush()

    def flush(self) -> None:
        if not self.enabled or not self._buf:
            return
        if not self._ensure_file():
            return
        try:
            self._fh.write("\n".join(self._buf) + "\n")
            self._fh.flush()
            self._buf.clear()
            self._last_flush = time.time()
        except Exception as e:
            self.dropped += len(self._buf)
            self._buf.clear()
            self._close_fh()
            self.error = f"{type(e).__name__}: {e}"
            self.enabled = False

    def close(self) -> None:
        self.flush()
        self._close_fh()

    def _ensure_file(self) -> bool:
        day = time.strftime("%Y-%m-%d")
        if self._fh is not None and self._day == day:
            return True
        self._close_fh()
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            self.path = self.root / f"{day}.jsonl"
            self._fh = self.path.open("a", encoding="utf-8", buffering=1)
            self._day = day
            self._last_flush = time.time()
            return True
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"
            self._fh = None
            self.enabled = False
            return False

    def _close_fh(self) -> None:
        fh = self._fh
        self._fh = None
        if fh is not None:
            try:
                fh.close()
            except Exception:
                pass


def _config_lines(path: Path) -> list[str]:
    out: list[str] = []
    for line in read_lines(path):
        s = line.strip()
        if s and not s.startswith((";", "#")):
            out.append(s)
    return out


def _as_bool(value: str, default: bool) -> bool:
    v = value.strip().lower()
    if v in _TRUE:
        return True
    if v in _FALSE:
        return False
    return default


def _as_int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


def _as_hhmm(value: str, default: int) -> int:
    try:
        h, m = value.strip().split(":", 1)
        hh, mm = int(h), int(m)
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return hh * 60 + mm
    except (ValueError, AttributeError):
        pass
    return default


def _split_items(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


def _parse_potions(value: str) -> list[list[Any]]:
    """`名称*瓶数[,名称*瓶数]` → [[名称, 瓶数], ...]，坏值跳过。"""
    out: list[list[Any]] = []
    for part in _split_items(value):
        if "*" in part:
            name, count = part.rsplit("*", 1)
        else:
            name, count = part, "1"
        n = _as_int(count.strip(), 0, 0, 24)
        if name.strip() and n > 0:
            out.append([name.strip(), n])
    return out


def _parse_anchor(value: str) -> dict[str, Any] | None:
    parts = value.split()
    if len(parts) < 3:
        return None
    try:
        x, y = int(parts[1]), int(parts[2])
        radius = _as_int(parts[3], 8, 0, 40) if len(parts) > 3 else 8
        count = _as_int(parts[4], 1, 1, 20) if len(parts) > 4 else 1
    except ValueError:
        return None
    return {"map": parts[0], "x": x, "y": y, "radius": radius, "count": count}


class Invasion:
    """全服共享一份活动状态。phase: idle → notice → countdown → running → idle。"""

    def __init__(self, service, config_dir: Path | None = None) -> None:
        self.svc = service
        self.w = service.world
        self.config_dir = Path(config_dir) if config_dir is not None else _CONFIG_DIR
        self.cfg: dict[str, Any] = {}
        self.inv: dict[str, Any] = {}
        self.phase = "idle"
        self.forced = False
        self.forced_until = 0       # GM 强制开始的自动收场时刻（0 = 不限时）
        self.suppress = False
        self.started_ms = 0
        self.last_tick_ms = 0
        self.spawned_ids: set[int] = set()
        self._bot_alive: dict[int, bool] = {}
        self._bot_boss: dict[int, bool] = {}
        self._player_alive: dict[int, bool] = {}
        self.stats: dict[str, Any] = self._new_stats()
        self._last_state_sig: tuple[int, int, int] | None = None  # 指示器快照签名
        self.log = InvasionLog(_DEFAULT_LOG_DIR)
        self.reload()

    @staticmethod
    def _new_stats() -> dict[str, Any]:
        return {"kills": 0, "losses": 0, "participants": set(),
                "by_player": {}, "spawned": 0}

    # ---- 配置 ------------------------------------------------------------

    def _read_schedule(self) -> dict[str, Any]:
        cfg: dict[str, Any] = {
            "enabled": True, "days": (6, 7), "start_min": 20 * 60,
            "end_min": 20 * 60 + 30, "guild": "光头帮",
            "notice": True, "countdown": True,
            "notice_lead_min": 5, "countdown_sec": 60,
            "bgm": "", "sfx": 100, "announce_kill": True,
            "score_normal": 1, "score_boss": 5, "force": False,
            "log": True, "log_dir": str(_DEFAULT_LOG_DIR),
        }
        for line in _config_lines(self.config_dir / "schedule.txt"):
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            k, v = key.strip().lower(), value.strip()
            if k in ("enabled", "notice", "countdown", "announcekill", "log", "force"):
                cfg[{"announcekill": "announce_kill"}.get(k, k)] = _as_bool(v, cfg[{"announcekill": "announce_kill"}.get(k, k)])
            elif k == "days":
                try:
                    days = tuple(int(x) for x in v.split(",") if 1 <= int(x) <= 7)
                    if days:
                        cfg["days"] = days
                except ValueError:
                    pass
            elif k == "start":
                cfg["start_min"] = _as_hhmm(v, cfg["start_min"])
            elif k == "end":
                cfg["end_min"] = _as_hhmm(v, cfg["end_min"])
            elif k == "guild":
                cfg["guild"] = v or "光头帮"
            elif k == "noticeleadminutes":
                cfg["notice_lead_min"] = _as_int(v, cfg["notice_lead_min"], 1, 120)
            elif k == "countdownseconds":
                cfg["countdown_sec"] = _as_int(v, cfg["countdown_sec"], 5, 300)
            elif k == "bgm":
                vv = v.strip()
                cfg["bgm"] = (vv if vv.lower().endswith((".mp3", ".wav", ".ogg"))
                              and _asset_url(vv) else "")
            elif k == "sfx":
                vv = v.strip()
                if vv.lower().endswith((".mp3", ".wav", ".ogg")):
                    if _asset_url(vv):
                        cfg["sfx"] = vv
                else:
                    cfg["sfx"] = _as_int(vv, cfg["sfx"], 0, 99999)
            elif k == "scorenormal":
                cfg["score_normal"] = _as_int(v, cfg["score_normal"], 0, 99)
            elif k == "scoreboss":
                cfg["score_boss"] = _as_int(v, cfg["score_boss"], 0, 99)
            elif k == "logdir":
                cfg["log_dir"] = v or str(_DEFAULT_LOG_DIR)
        return cfg

    def _read_invaders(self) -> dict[str, Any]:
        cfg: dict[str, Any] = {
            "equipment": ["罗刹", "重盔甲(男)"], "potions": [["强效金创药", 6]],
            "boss": True, "boss_name": "光头帮主", "boss_level": 32,
            "boss_equipment": ["炼狱", "重盔甲(男)"],
            "boss_potions": [["强效金创药", 10]],
            "anchors": [], "revive_ms": 300_000, "respawn_radius": 12,
            "detect": 8, "wander": 20, "potion_hp": 0.45,
            "spawn_spacing": 2,
            "priority_event_tag": "",   # 优先攻击的活动怪标记（如 monster-siege）
            "sanctuary": [], "lines": {},
        }
        for line in _config_lines(self.config_dir / "invaders.txt"):
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            k, v = key.strip().lower(), value.strip()
            if k == "equipment":
                cfg["equipment"] = _split_items(v) or cfg["equipment"]
            elif k == "potions":
                cfg["potions"] = _parse_potions(v) or cfg["potions"]
            elif k == "boss":
                cfg["boss"] = _as_bool(v, cfg["boss"])
            elif k == "bossname":
                cfg["boss_name"] = v or cfg["boss_name"]
            elif k == "bosslevel":
                cfg["boss_level"] = _as_int(v, cfg["boss_level"], 1, 60)
            elif k == "bossequipment":
                cfg["boss_equipment"] = _split_items(v) or cfg["boss_equipment"]
            elif k == "bosspotions":
                cfg["boss_potions"] = _parse_potions(v) or cfg["boss_potions"]
            elif k == "spawnanchor":
                a = _parse_anchor(v)
                if a is not None:
                    cfg["anchors"].append(a)
            elif k == "revivedelayms":
                cfg["revive_ms"] = _as_int(v, cfg["revive_ms"], 1_000, 3_600_000)
            elif k == "respawnradius":
                cfg["respawn_radius"] = _as_int(v, cfg["respawn_radius"], 0, 40)
            elif k == "spawnspacing":
                cfg["spawn_spacing"] = _as_int(v, cfg["spawn_spacing"], 0, 10)
            elif k == "priorityeventtag":
                # 通用活动标记：视野内带此 event_tag 的怪优先打、暂停打真人。
                # 空 = 关闭。保留原样字符串（mod id 区分大小写）。
                cfg["priority_event_tag"] = v
            elif k == "detectrange":
                cfg["detect"] = _as_int(v, cfg["detect"], 1, 12)
            elif k == "wanderradius":
                cfg["wander"] = _as_int(v, cfg["wander"], 1, 60)
            elif k == "potionhp":
                try:
                    f = float(v)
                    if 0 < f < 1:
                        cfg["potion_hp"] = f
                except ValueError:
                    pass
            elif k == "sanctuary":
                parts = v.split()
                if len(parts) >= 3:
                    try:
                        cfg["sanctuary"].append({"map": parts[0], "x": int(parts[1]),
                                                 "y": int(parts[2]),
                                                 "r": _as_int(parts[3], 12, 0, 60)
                                                 if len(parts) > 3 else 12})
                    except ValueError:
                        pass
            elif k.startswith("line."):
                event = k[5:]
                # k 已被 lower()，驼峰事件名要还原，否则 say_event("eventFight")
                # 查不到 line.eventFight→已 lower 成 eventfight 的 key，台词永不播。
                # 只映射已知驼峰名，避免改动 spot/low/retreat 等既有小写事件。
                if event == "eventfight":
                    event = "eventFight"
                if event and v:
                    cfg["lines"].setdefault(event, []).append(v)
        if not cfg["anchors"]:
            cfg["anchors"] = [{"map": "0", "x": 250, "y": 650,
                               "radius": 8, "count": 3}]
        return cfg

    def reload(self) -> None:
        self.cfg = self._read_schedule()
        self.inv = self._read_invaders()
        logdir = Path(self.cfg["log_dir"])
        if not logdir.is_absolute():
            logdir = _PROJECT_ROOT / logdir
        if self.log.root != logdir:
            self.log.close()
            self.log = InvasionLog(logdir, enabled=bool(self.cfg.get("log")))
        else:
            self.log.enabled = bool(self.cfg.get("log"))
        total = sum(a["count"] for a in self.inv["anchors"]) + (1 if self.inv["boss"] else 0)
        print(f"[invasion] 配置已读取: {self.cfg['days']} "
              f"{self.cfg['start_min']}-{self.cfg['end_min']} "
              f"据点={len(self.inv['anchors'])} 人数={total} "
              f"药={self.inv['potions']} BGM={self.cfg['bgm'] or '(未配置)'}")
        self.log.event("config_load", anchors=len(self.inv["anchors"]),
                       planned=total, potions=self.inv["potions"],
                       bgm=self.cfg["bgm"] or None)

    # ---- 时间窗口 ---------------------------------------------------------

    def _window_ms(self) -> int:
        """排期窗口时长（跨零点取模），用于 GM 强制开始后的自动收场。"""
        return ((self.cfg["end_min"] - self.cfg["start_min"]) % 1440) * 60_000

    def in_window(self, now: datetime | None = None) -> bool:
        if self.cfg.get("force"):
            return True
        t = now or datetime.now()
        if t.isoweekday() not in self.cfg["days"]:
            return False
        minute = t.hour * 60 + t.minute
        start, end = self.cfg["start_min"], self.cfg["end_min"]
        if start <= end:
            return start <= minute < end
        return minute >= start or minute < end

    def _seconds_to_start(self, now: datetime) -> int | None:
        if self.cfg.get("force"):
            return None
        start = self.cfg["start_min"]
        hh, mm = divmod(start, 60)
        for delta in range(8):
            d = now.date() + timedelta(days=delta)
            if d.isoweekday() not in self.cfg["days"]:
                continue
            cand = datetime(d.year, d.month, d.day, hh, mm)
            if cand > now:
                return max(0, int((cand - now).total_seconds()))
        return None

    # ---- 通用事件通道 -----------------------------------------------------

    def _event_notice(self, title: str, text: str, *, level: str = "warn",
                      seconds: int = 8, sfx: Any = None,
                      flash: bool = False) -> None:
        msg: dict[str, Any] = {
            "type": "eventNotice", "id": MOD_ID, "level": level,
            "title": title, "text": text, "seconds": seconds,
        }
        # 数字 = 原版编号表；字符串 = assets/ 文件名 → 下发 URL，非法名静默丢弃。
        if isinstance(sfx, str):
            url = _asset_url(sfx)
            if url:
                msg["sfx"] = url
        elif sfx:
            msg["sfx"] = sfx
        if flash:
            msg["flash"] = True
        self.w.broadcast_all(msg)
        self.log.event("notice", level=level, title=title, text=text,
                       seconds=seconds, sfx=msg.get("sfx", 0))

    def _event_bgm(self, key: str | None, url: str | None = None) -> None:
        msg: dict[str, Any] = {"type": "eventBgm", "id": MOD_ID, "key": key}
        if url:
            msg["url"] = url
        self.w.broadcast_all(msg)

    def _announce(self, text: str) -> None:
        self.w.broadcast_all({"type": "systemMessage", "text": text})

    def _cancel_countdown(self) -> None:
        if self.phase in ("notice", "countdown"):
            self.w.broadcast_all({"type": "eventCountdown",
                                  "id": MOD_ID,
                                  "seconds": 0, "cancel": True})

    # ---- 活动状态快照（HANDOFF-MODS §10.7：登录恢复 + 常驻指示器）--------

    def _push_state(self, snapshot: dict[str, Any] | None) -> None:
        """注册/更新/注销活动状态快照；旧核心无登记表时静默降级（无恢复）。"""
        try:
            self.w.set_event_state(MOD_ID, snapshot)
        except AttributeError:
            pass

    def _window_end_ms(self, now_val: int) -> int:
        """本窗口的结束时刻（ms）：强制场次按窗口时长，自动场次按 end_min。"""
        if self.cfg.get("force") or self.forced:
            return now_val + self._window_ms()
        end = self.cfg["end_min"]
        dt = datetime.now()
        end_ms = int(dt.replace(hour=end // 60, minute=end % 60, second=0,
                                microsecond=0).timestamp() * 1000)
        if end_ms <= now_val:              # 跨午夜窗口：结束点在明天
            end_ms += 86_400_000
        return end_ms

    def _state_details(self) -> list[dict[str, Any]]:
        """指示器详情面板的公共数据（§10.7 拍板：不含个人数据）。"""
        alive = sum(1 for v in self._bot_alive.values() if v)
        return [{"label": "入侵者", "value": alive},
                {"label": "击倒入侵者", "value": self.stats["losses"]},
                {"label": "我方阵亡", "value": self.stats["kills"]}]

    def _begin_countdown(self, now: int, secs: int) -> None:
        self.phase = "countdown"
        msg: dict[str, Any] = {
            "type": "eventCountdown", "id": MOD_ID,
            "label": "外服入侵", "title": "外服入侵", "seconds": secs,
        }
        bgm = self.cfg.get("bgm") or ""
        bgm_url = _asset_url(bgm) if bgm else None
        if bgm_url:
            msg["bgmUrl"] = bgm_url   # 只预取不播放，开战 eventBgm 才切
        self.w.broadcast_all(msg)
        self._push_state({"title": "外服入侵", "phase": "countdown",
                          "ends_at_ms": now + secs * 1000,
                          "bgmUrl": bgm_url})
        self.log.event("countdown_start", seconds=secs, bgm=bgm_url or None)

    def _prestart(self, now: int, dt: datetime) -> None:
        if self.cfg.get("force"):
            return
        secs = self._seconds_to_start(dt)
        if secs is None or secs <= 0:
            return
        cd = self.cfg["countdown_sec"]
        notice_sec = max(cd + 1, self.cfg["notice_lead_min"] * 60)
        if self.cfg.get("countdown") and secs <= cd:
            if self.phase != "countdown":
                self._begin_countdown(now, secs)
        elif self.cfg.get("notice") and secs <= notice_sec:
            if self.phase != "notice":
                self.phase = "notice"
                mins = max(1, round(secs / 60))
                self._event_notice(
                    "外服入侵 · 战前预告",
                    f"距外服帮派「{self.cfg['guild']}」入侵还有约 {mins} 分钟，比奇城戒备！",
                    seconds=8, sfx=self.cfg["sfx"], flash=True)
                self._push_state({"title": "外服入侵", "phase": "notice",
                                  "ends_at_ms": now + secs * 1000})
        elif self.phase in ("notice", "countdown"):
            self.phase = "idle"
            self._push_state(None)         # 窗口异常中断：收掉指示器

    # ---- bot 生成 / 销毁 --------------------------------------------------

    def _bot_cfg(self, name: str, anchor: dict[str, Any], *, boss: bool,
                 idx: int) -> dict[str, Any]:
        inv = self.inv
        return {
            "name": name, "mode": "invader", "origin": "mod",
            "job": 0, "level": inv["boss_level"] if boss else 28 + (idx % 3),
            "sex": 0, "hair": 0, "map": anchor["map"],
            "x": anchor["x"], "y": anchor["y"],
            "spawnRadius": anchor["radius"], "spawnSpacing": inv["spawn_spacing"],
            "wanderRadius": inv["wander"],
            "detectRange": inv["detect"], "potionHp": inv["potion_hp"],
            "priorityEventTag": inv["priority_event_tag"],
            "reviveDelayMs": inv["revive_ms"],
            "respawn": {"map": anchor["map"], "x": anchor["x"],
                        "y": anchor["y"], "radius": inv["respawn_radius"]},
            "sanctuary": inv["sanctuary"],
            "items": list(inv["boss_equipment"] if boss else inv["equipment"]),
            "potions": [list(p) for p in (inv["boss_potions"] if boss else inv["potions"])],
            "lines": inv["lines"],
            "chatEvery": [600, 1200],
        }

    def _spawn_bot(self, cfg: dict[str, Any], boss: bool) -> bool:
        p = self.svc.bots.spawn(cfg)
        if p is None:
            self.log.event("error", stage="spawn", name=cfg["name"],
                           reason="no free tile or invalid map")
            return False
        p.guild_name = self.cfg["guild"]
        self.spawned_ids.add(p.id)
        self._bot_alive[p.id] = True
        self._bot_boss[p.id] = bool(boss)
        self.log.event("spawn", name=p.name, x=p.x, y=p.y,
                       map=p.map.name if p.map else cfg["map"], boss=bool(boss))
        return True

    def _start(self, now: int, forced: bool = False) -> None:
        self._cancel_countdown()
        self.phase = "running"
        self.forced = forced
        self.forced_until = 0
        self.suppress = False
        self.started_ms = now
        self.spawned_ids.clear()
        self._bot_alive.clear()
        self._bot_boss.clear()
        self._player_alive = {
            p.id: p.alive for p in self.w.players_by_name.values()
            if isinstance(p, Player) and not getattr(p, "is_bot", False)
        }
        self.stats = self._new_stats()
        idx = 0
        for anchor in self.inv["anchors"]:
            for _ in range(anchor["count"]):
                idx += 1
                self._spawn_bot(self._bot_cfg(f"光头帮众{idx:02d}", anchor,
                                              boss=False, idx=idx), False)
        if self.inv["boss"]:
            anchor = self.inv["anchors"][-1]
            self._spawn_bot(self._bot_cfg(self.inv["boss_name"], anchor,
                                          boss=True, idx=idx + 1), True)
        self.stats["spawned"] = len(self.spawned_ids)
        text = (f"外服帮派「{self.cfg['guild']}」已入侵比奇省，"
                f"共 {len(self.spawned_ids)} 人，勇士们准备迎战！")
        self._announce(f"[外服入侵] {text}")
        self._event_notice("外服入侵", text, seconds=7,
                           sfx=self.cfg["sfx"], flash=True)
        bgm = self.cfg.get("bgm") or ""
        bgm_url = _asset_url(bgm) if bgm else None
        if bgm_url:
            self._event_bgm(None, bgm_url)
        self.log.event("start", forced=forced, spawned=len(self.spawned_ids),
                       bgm=bgm_url or None)
        # running 快照不在 _start 里推：on_tick 的签名比对（sig=None → 首推）
        # 会在同一拍内带最新统计发出，避免重复广播。
        self._last_state_sig = None

    def _stop(self, now: int) -> None:
        was_running = self.phase == "running"
        removed = 0
        if was_running:
            for bid in list(self.spawned_ids):
                p = self.w.actor(bid)
                if p is None:
                    continue
                self.svc.bots.despawn(p)
                removed += 1
            self.stats["cleanup"] = removed
            self._settle(now)
            if _asset_url(self.cfg.get("bgm")):
                self._event_bgm(None)
        self._cancel_countdown()
        self.phase = "idle"
        self.forced = False
        self.forced_until = 0
        self._push_state(None)             # 注销快照：前端收掉指示器
        self._last_state_sig = None
        self.log.event("stop", was_running=was_running, removed=removed)
        print(f"[invasion] 活动结束: 清场={removed} "
              f"本服阵亡={self.stats['kills']} 入侵者倒地={self.stats['losses']}")

    def _player_name(self, pid: int) -> str:
        for p in self.w.players_by_name.values():
            if p.id == pid:
                return getattr(p, "name", f"#{pid}")
        return f"#{pid}"

    def _settle(self, now: int) -> None:
        s = self.stats
        top = sorted(s["by_player"].items(), key=lambda kv: -kv[1])[:3]
        board = " / ".join(f"{self._player_name(pid)} {n}分" for pid, n in top) or "无"
        text = (f"本服阵亡 {s['kills']} 人次 · 入侵者倒地 {s['losses']} 名 · "
                f"参战 {len(s['participants'])} 人｜反攻榜：{board}")
        self._event_notice("外服入侵 · 战报", text, level="result", seconds=16)
        self.log.event("settle", kills=s["kills"], losses=s["losses"],
                       participants=len(s["participants"]),
                       cleanup=s.get("cleanup", 0),
                       top=[{"player": self._player_name(pid), "score": n}
                            for pid, n in top])

    # ---- 轮询式统计（零核心 hook）----------------------------------------

    def _find_player_killer(self, bot: Player) -> Player | None:
        """找一个刚把该 bot 打到残血/致死的真人：目标锁 + 2 格内。"""
        best: Player | None = None
        best_d = 10 ** 9
        for p in self.w.players_by_name.values():
            if not isinstance(p, Player) or getattr(p, "is_bot", False) or p.session is None:
                continue
            if getattr(p, "target_id", -1) != bot.id:
                continue
            d = p.distance_to(bot)
            if d <= 2 and d < best_d:
                best, best_d = p, d
        return best

    def _find_bot_killer(self, victim: Player, botmap: dict[int, Any]) -> Any | None:
        now = now_ms()
        # 首选权威归因：kill_player 写入的 last_killer_id。死者一倒地，bot 的
        # invader_target 就会被清掉，只看目标锁会漏掉真实击杀。
        killer_id = getattr(victim, "last_killer_id", -1)
        if killer_id in botmap:
            return botmap[killer_id]
        best = None
        best_at = 0
        for bot in botmap.values():
            if getattr(bot, "invader_target", None) is not victim:
                continue
            at = getattr(bot, "last_invader_attack_at", 0)
            if now - at > 3_000 or at <= best_at:
                continue
            best, best_at = bot, at
        return best

    def _poll_stats(self, now: int) -> None:
        botmap = {b.p.id: b for b in self.svc.bots.all()
                  if b.p.id in self.spawned_ids}
        for bid, was in list(self._bot_alive.items()):
            bot = botmap.get(bid)
            if bot is None:
                continue
            dead = bool(bot.p.dead) or not bot.p.alive
            if was and dead:
                self.stats["losses"] += 1
                killer = self._find_player_killer(bot.p)
                if killer is not None:
                    pts = self.cfg["score_boss"] if self._bot_boss.get(bid) else self.cfg["score_normal"]
                    self.stats["by_player"][killer.id] = self.stats["by_player"].get(killer.id, 0) + pts
                    self.stats["participants"].add(killer.id)
                    self._announce(f"[外服入侵] {killer.name} 击倒了 {bot.p.name}！(+{pts}分)")
                    bot.say_event("dead", name=killer.name)
                    self.log.event("bot_death", bot=bot.p.name,
                                   killer=killer.name, score=pts)
                else:
                    self.log.event("bot_death", bot=bot.p.name, killer=None)
            self._bot_alive[bid] = not dead

        for p in self.w.players_by_name.values():
            if not isinstance(p, Player) or getattr(p, "is_bot", False) or p.session is None:
                continue
            was = self._player_alive.get(p.id, True)   # 中途加入者基线默认存活
            dead = bool(p.dead) or not p.alive
            if was and dead:
                bot = self._find_bot_killer(p, botmap)
                if bot is not None:
                    self.stats["kills"] += 1
                    self.stats["participants"].add(p.id)
                    if self.cfg.get("announce_kill"):
                        self._announce(f"[外服入侵] {bot.p.name} 击败了 {p.name}！")
                    bot.say_event("kill", name=p.name)
                    self.log.event("player_death", victim=p.name, killer=bot.p.name)
            self._player_alive[p.id] = not dead

        for bot in botmap.values():
            t = getattr(bot, "invader_target", None)
            if isinstance(t, Player) and not getattr(t, "is_bot", False):
                self.stats["participants"].add(t.id)

    # ---- 每拍 / GM --------------------------------------------------------

    def on_tick(self, now: int) -> None:
        if now - self.last_tick_ms < 500:
            return
        self.last_tick_ms = now
        dt = datetime.now()
        # GM 强制开始时不在排期窗口内也要继续，否则下一次 tick 立即清场。
        # 但强制场次按窗口时长自动收场，避免 GM 忘记 stop 导致无限活动。
        if (self.phase == "running" and self.forced_until
                and now >= self.forced_until):
            self._stop(now)
            self.suppress = True
            return
        active = self.forced or self.in_window(dt)
        if not active:
            self.suppress = False
            if self.phase == "running":
                self._stop(now)
            self._prestart(now, dt)
            return
        if self.suppress:
            return
        if self.phase != "running":
            self._start(now, forced=bool(self.cfg.get("force")))
        self._poll_stats(now)
        # 状态快照只在真变化时广播（击倒/阵亡统计变化）：签名比对防刷屏。
        alive = sum(1 for v in self._bot_alive.values() if v)
        sig = (alive, self.stats["losses"], self.stats["kills"])
        if sig != self._last_state_sig:
            self._last_state_sig = sig
            # running 快照必须带 bgmUrl（覆盖 countdown 快照，中途登录恢复用）。
            self._push_state({"title": "外服入侵", "phase": "running",
                              "ends_at_ms": self._window_end_ms(now),
                              "details": self._state_details(),
                              "bgmUrl": _asset_url(self.cfg.get("bgm"))})

    def on_gm(self, p, args: list[str]) -> bool:
        if not args or args[0].lower() not in ("入侵", "invasion"):
            return False
        sub = args[1].lower() if len(args) > 1 else "status"
        now = now_ms()
        who = getattr(p, "name", "?")
        print(f"[invasion] GM 命令: @入侵 {sub} by {who}")
        self.log.event("gm", sub=sub, by=who)
        if sub in ("start", "开始", "开"):
            if self.phase == "running":
                self.w.send_system(p, "[外服入侵] 活动已在进行中。")
            else:
                self._start(now, forced=True)
                self.forced_until = now + self._window_ms()
                self.w.send_system(p, f"[外服入侵] 已强制开始，共 {len(self.spawned_ids)} 人，"
                                      f"{self._window_ms() // 60_000} 分钟后自动收场。")
        elif sub in ("stop", "结束", "停"):
            if self.phase == "idle":
                self.w.send_system(p, "[外服入侵] 当前没有进行中的活动。")
            else:
                self._stop(now)
                self.suppress = True
                self.w.send_system(p, "[外服入侵] 已结束并清场。")
        elif sub in ("reload", "重载"):
            self.reload()
            self.w.send_system(p, "[外服入侵] 配置已重载。")
        elif sub in ("status", "状态", "info"):
            s = self.stats
            alive = sum(1 for b in self.svc.bots.all() if b.p.id in self.spawned_ids
                        and b.p.alive and not b.p.dead)
            self.w.send_system(p, f"[外服入侵] 阶段={self.phase} 入侵者={alive}/{len(self.spawned_ids)} "
                             f"本服阵亡={s['kills']} 入侵者倒地={s['losses']} "
                             f"参战={len(s['participants'])} 窗口={self.in_window()} "
                             f"日志={self.log.path or '未落盘'}")
        else:
            self.w.send_system(p, "用法: @入侵 start | stop | status | reload")
        return True

    def shutdown(self) -> None:
        if self.phase != "idle":
            self._stop(now_ms())
        self.log.close()


# ---- 钩子入口 -------------------------------------------------------------

_instance: Invasion | None = None


def setup(service) -> None:
    global _instance
    _instance = Invasion(service)


def on_tick(now: int) -> None:
    if _instance is not None:
        _instance.on_tick(now)


def on_gm(player, args: list[str]) -> bool:
    return _instance.on_gm(player, args) if _instance is not None else False


def on_shutdown() -> None:
    global _instance
    if _instance is not None:
        _instance.shutdown()
    _instance = None
