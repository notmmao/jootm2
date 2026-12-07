"""怪物攻城活动（mod 自带逻辑，核心零活动代码）。

所有可调参数都在相邻 ``config/`` 目录的两个 TXT 里；本文件只实现通用机制：
周末窗口判定 → 预告 → 倒计时 → 传送到场 → 按批次刷怪 → 给攻城怪锁定城内
守卫 → 到点结算清场 → GM 控制。

战斗说明：
* 攻城怪打玩家走服务端原生 AI，无需改动；
* 攻城怪打守卫靠每拍重设 ``m.target_id``（``GameWorld._acquire_target``
  会优先沿用缓存目标），所以不需要碰战斗核心代码；守卫打怪原本就支持；
* 活动怪一律 ``respawn_interval_ms=-1`` + ``no_respawn=True``，打死不重生，
  清场用 ``remove_actor``（不产生掉落），玩家打死的照常掉落。

前后端联动说明：
* 预告/结算走通用 ``eventNotice`` 消息（横幅 + 屏闪 + 音效），BGM 走通用
  ``eventBgm``，倒计时走通用 ``eventCountdown``（服务端只发一条，客户端
  按本地时钟自走）。核心没有一行攻城分支，其他 mod 可直接复用；
* ``bgm=`` 默认为空（坑已挖好）：要启用专属曲，把 MP3 放进本 mod 的
  ``assets/`` 目录，把文件名填进 ``schedule.txt``（如 ``bgm=siege-v1.mp3``）。
  服务端下发 ``/resources/mods/monster-siege/assets/<文件名>``，前端直接
  播放，不经 ``audio_map.json`` 编号表。未配置时零额外下载（见 HANDOFF §10.6）。

统计说明：
* 结算统计走「轮询实体状态」方案，零核心改动；击杀者取 ``last_hiter_id``
  （召唤兽命中经 ``master_id`` 归一到主人），参与者取活动地图上出现过的
  玩家。500ms 节流下误差可忽略。
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from pyserver.gamedata import read_lines
from pyserver.util import AGGRO_RANGE, GUARD_RACES
from pyserver.world import Monster, Player, now_ms

_CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"
# siege.py → logic → monster-siege → mods → 项目根；data 由 compose 挂卷，容器重启不丢。
_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_LOG_DIR = _PROJECT_ROOT / "data" / "siege-logs"

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off", ""}

MOD_ID = "monster-siege"
ASSETS_PREFIX = f"/resources/mods/{MOD_ID}/assets/"


def _asset_url(name: Any) -> str | None:
    """assets/ 下的文件名 → 可下发 URL；路径穿越/空格/非 ASCII 名一律拒绝。"""
    if not isinstance(name, str) or not name:
        return None
    if any(c in name for c in ("/", "\\", "?", "#", " ", "..")):
        return None
    if not all(c.isascii() and (c.isalnum() or c in "_-.") for c in name):
        return None
    return ASSETS_PREFIX + name


@dataclass(frozen=True, slots=True)
class Wave:
    delay_ms: int
    name: str
    count: int
    x: int
    y: int
    radius: int

    def __str__(self) -> str:
        return (f"延迟{self.delay_ms}ms {self.name}x{self.count} "
                f"@({self.x},{self.y})±{self.radius}")


class SiegeLog:
    """mod 自有 JSONL 运维日志（照 pyserver/ops_log.py 的既有范式）。

    约束：纯标准库、内存缓冲批量落盘、**IO 异常一律吞掉**（日志绝不能把
    活动弄停）、一行一事件用 ``kind`` 区分、按天切文件。关键事件（阶段
    切换/GM/结算）立即 flush，方便运维实时 tail。
    """

    _FLUSH_MAX_LINES = 32
    _FLUSH_MAX_INTERVAL = 5.0
    _IMMEDIATE = frozenset({
        "config_load", "notice", "countdown_start", "teleport", "settle",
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
        rec: dict[str, Any] = {
            "t": time.strftime("%Y-%m-%d %H:%M:%S"),
            "kind": kind,
        }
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
    """读 TXT：沿用 gamedata 的编码自动探测；跳过空行与 ;/# 注释。"""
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


def _as_int(value: str, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(value.strip())))
    except (ValueError, AttributeError):
        return default


def _as_hhmm(value: str, default: int) -> int:
    """HH:MM → 当日分钟数；坏值回落默认值（默认即原文件里的老值）。"""
    try:
        h, m = value.strip().split(":", 1)
        hh, mm = int(h), int(m)
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            return hh * 60 + mm
    except (ValueError, AttributeError):
        pass
    return default


class Siege:
    """活动状态机。一个 mod 实例，全服共享一份状态。

    phase: idle → notice → countdown → running → idle。GM start 可从任意
    阶段直接跳到 running；GM stop 置 suppress，本窗口内不再自动开。
    """

    def __init__(self, service, config_dir: Path | None = None) -> None:
        self.svc = service
        self.w = service.world
        self.config_dir = Path(config_dir) if config_dir is not None else _CONFIG_DIR
        self.cfg: dict = {}
        self.waves: list[Wave] = []
        self.phase = "idle"
        self.forced = False          # GM @攻城 start 置位
        self.suppress = False        # GM @攻城 stop 后本窗口内不再自动开
        self.teleport_pending = False
        self.started_ms = 0
        self.wave_index = 0
        self.spawned_ids: set[int] = set()
        self._spawned_at: dict[int, int] = {}
        self._monster_was_alive: dict[int, bool] = {}
        self._player_alive: dict[int, bool] = {}
        self.guard_ids: set[int] = set()
        self.last_guard_scan = 0
        self.last_tick_ms = 0
        self.stats: dict[str, Any] = self._new_stats()
        self.log = SiegeLog(_DEFAULT_LOG_DIR)
        self.reload()

    @staticmethod
    def _new_stats() -> dict[str, Any]:
        return {"kills": 0, "deaths": 0, "participants": set(),
                "by_player": {}, "cleanup": 0}

    # ---- 配置读取 ---------------------------------------------------------

    def _read_schedule(self) -> dict:
        cfg = {
            "enabled": True, "days": (6, 7),
            "start_min": 14 * 60, "end_min": 16 * 60,
            "map": "0", "max_alive": 160,
            "cleanup": True, "announce": True, "force": False,
            # 攻城怪打守卫的保底伤害（原版无此机制，见 world._ranged_damage）：
            # 弓箭护卫 AC30/HP2000，攻城怪 DC 上限远小于 30，公式恒 ≤0 → 守卫
            # 一点血都掉不了。默认 3 = 每次命中至少 3 点，钳制 1~20。
            "guard_min_damage": 3,
            # 预告 / 倒计时 / 传送：倒计时结束（窗口开始）把全服非死亡玩家
            # 传到现场。teleport 依赖 countdown 进入倒计时来置 pending。
            "notice": True, "countdown": True, "teleport": True,
            "notice_lead_min": 5, "countdown_sec": 60,
            "teleport_map": "0", "teleport_x": 289, "teleport_y": 618,
            # BGM key 留空 = 不发消息、不下载任何新素材（坑已挖好，运维自填）。
            "bgm": "", "sfx": 100,
            "log": True, "log_dir": str(_DEFAULT_LOG_DIR),
        }
        path = self.config_dir / "schedule.txt"
        for line in _config_lines(path):
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            k, v = key.strip().lower(), value.strip()
            if k in ("enabled", "force", "cleanup", "announce", "notice",
                     "countdown", "teleport", "log"):
                cfg[k] = _as_bool(v, cfg[k])
            elif k == "days":
                try:
                    days = tuple(int(x) for x in v.split(",") if 1 <= int(x) <= 7)
                    if days:
                        cfg[k] = days
                except ValueError:
                    pass
            elif k == "start":
                cfg["start_min"] = _as_hhmm(v, cfg["start_min"])
            elif k == "end":
                cfg["end_min"] = _as_hhmm(v, cfg["end_min"])
            elif k == "map":
                cfg[k] = v or "0"
            elif k == "maxalive":
                cfg["max_alive"] = _as_int(v, cfg["max_alive"], 1, 500)
            elif k == "guard_min_damage":
                # 保底伤害一律钳到 1~20（写 0 也会被抬到 1：想让攻城怪完全
                # 打不动守卫就别开这个活动，或把 guard_min_damage 写坏成明文
                # 也照样回落默认 3——这里不提供「0=关闭」语义，避免看似关闭
                # 实则 1 点的隐藏状态）。坏值回落默认 3。
                cfg["guard_min_damage"] = _as_int(v, cfg["guard_min_damage"], 1, 20)
            elif k == "noticeleadminutes":
                cfg["notice_lead_min"] = _as_int(v, cfg["notice_lead_min"], 1, 120)
            elif k == "countdownseconds":
                cfg["countdown_sec"] = _as_int(v, cfg["countdown_sec"], 5, 300)
            elif k == "teleportmap":
                cfg["teleport_map"] = v or "0"
            elif k == "teleportx":
                cfg["teleport_x"] = _as_int(v, cfg["teleport_x"], 0, 1000)
            elif k == "teleporty":
                cfg["teleport_y"] = _as_int(v, cfg["teleport_y"], 0, 1000)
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
            elif k == "logdir":
                cfg["log_dir"] = v or str(_DEFAULT_LOG_DIR)
        return cfg

    @staticmethod
    def _read_waves(path: Path) -> list[Wave]:
        waves: list[Wave] = []
        for line in _config_lines(path):
            if not line.lower().startswith("wave="):
                if line and not line.startswith((";", "#")):
                    print(f"[siege] 忽略无法识别的配置行: {line[:60]}")
                continue
            parts = line[5:].split()
            if len(parts) < 5:
                print(f"[siege] 批次字段不足（需要 延迟 怪名 数量 X Y [半径]）: {line[:60]}")
                continue
            try:
                delay = max(0, int(parts[0]))
                count = _as_int(parts[2], 1, 1, 200)
                x, y = int(parts[3]), int(parts[4])
                radius = _as_int(parts[5], 8, 0, 40) if len(parts) > 5 else 8
            except ValueError:
                print(f"[siege] 批次数字解析失败，已跳过: {line[:60]}")
                continue
            waves.append(Wave(delay, parts[1], count, x, y, radius))
        waves.sort(key=lambda w: w.delay_ms)
        return waves

    def reload(self) -> None:
        self.cfg = self._read_schedule()
        self.waves = self._read_waves(self.config_dir / "waves.txt")
        logdir = Path(self.cfg["log_dir"])
        if not logdir.is_absolute():
            logdir = _PROJECT_ROOT / logdir
        if self.log.root != logdir:
            self.log.close()
            self.log = SiegeLog(logdir, enabled=bool(self.cfg.get("log")))
        else:
            self.log.enabled = bool(self.cfg.get("log"))
        # 运行中 reload 若改了 logDir，会把历史行散落两处，因此只在
        # 目录确实变化（含首次构造）时切换；日志开关本身可以热切。
        print(f"[siege] 配置已读取: map={self.cfg['map']} "
              f"{self.cfg['days']} {self.cfg['start_min']}-{self.cfg['end_min']} "
              f"批次={len(self.waves)} 预告={self.cfg['notice_lead_min']}分 "
              f"倒计时={self.cfg['countdown_sec']}秒 "
              f"传送={self.cfg['teleport']} BGM={self.cfg['bgm'] or '(未配置)'}")
        self.log.event("config_load", map=self.cfg["map"],
                       start_min=self.cfg["start_min"], end_min=self.cfg["end_min"],
                       waves=len(self.waves), countdown_sec=self.cfg["countdown_sec"],
                       teleport=self.cfg["teleport"], bgm=self.cfg["bgm"] or None)

    # ---- 时间窗口 ---------------------------------------------------------

    def in_window(self, now: datetime | None = None) -> bool:
        """按服务器本地时间判定是否落在配置的星期 + 时段内。"""
        if self.cfg.get("force"):
            return True
        t = now or datetime.now()
        if t.isoweekday() not in self.cfg["days"]:
            return False
        minute = t.hour * 60 + t.minute
        start, end = self.cfg["start_min"], self.cfg["end_min"]
        if start <= end:
            return start <= minute < end
        return minute >= start or minute < end   # 跨午夜窗口

    def _seconds_to_start(self, now: datetime) -> int | None:
        """距最近一次窗口开始的整秒数；force 模式/找不到未来窗口返回 None。"""
        if self.cfg.get("force"):
            return None
        start = self.cfg["start_min"]
        hh, mm = divmod(start, 60)
        today = now.date()
        for delta in range(8):
            d = today + timedelta(days=delta)
            if d.isoweekday() not in self.cfg["days"]:
                continue
            cand = datetime(d.year, d.month, d.day, hh, mm)
            if cand > now:
                return max(0, int((cand - now).total_seconds()))
        return None

    # ---- 通用事件广播（核心零活动代码）------------------------------------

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
        if self.cfg.get("announce"):
            self.w.broadcast_all(msg)
        self.log.event("notice", level=level, title=title, text=text,
                       seconds=seconds, sfx=msg.get("sfx", 0))

    def _event_bgm(self, key: str | None, url: str | None = None) -> None:
        if not self.cfg.get("announce"):
            return
        msg: dict[str, Any] = {"type": "eventBgm", "id": MOD_ID, "key": key}
        if url:
            msg["url"] = url
        self.w.broadcast_all(msg)

    def _cancel_countdown(self) -> None:
        """GM 手动开/停或窗口异常中断时把客户端倒计时层立即收掉。"""
        if self.phase in ("notice", "countdown") or self.teleport_pending:
            if self.cfg.get("announce"):
                self.w.broadcast_all({"type": "eventCountdown",
                                      "id": MOD_ID,
                                      "seconds": 0, "cancel": True})
        self.teleport_pending = False

    def _begin_countdown(self, now: int, secs: int) -> None:
        self.phase = "countdown"
        bgm = self.cfg.get("bgm") or ""
        bgm_url = _asset_url(bgm) if bgm else None
        msg: dict[str, Any] = {
            "type": "eventCountdown", "id": MOD_ID,
            "label": "怪物攻城", "title": "怪物攻城", "seconds": secs,
        }
        if bgm_url:
            # 客户端仅**预取**这首曲子（60 秒窗口内下完），不在倒计时阶段播放；
            # 避免开战瞬间与实时请求抢带宽。没配置就没有这个字段、零下载。
            msg["bgmUrl"] = bgm_url
        if self.cfg.get("teleport"):
            self.teleport_pending = True
        if self.cfg.get("announce"):
            self.w.broadcast_all(msg)
            self.w.broadcast_all({"type": "systemMessage",
                                  "text": f"[怪物攻城] 距活动开始还有 {secs} 秒，即将传送至比奇城。"})
        self.log.event("countdown_start", seconds=secs, bgm=bgm_url or None,
                       teleport_pending=self.teleport_pending)

    def _prestart(self, now: int, dt: datetime) -> None:
        """窗口未到时的预告 / 倒计时推进（每 500ms 调，消息只发一次）。"""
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
                self._event_notice("怪物攻城 · 战前预告",
                                   f"距怪物攻城开始还有约 {mins} 分钟，请速回比奇城备战！",
                                   seconds=8, sfx=self.cfg["sfx"], flash=True)
        elif self.phase in ("notice", "countdown"):
            self.phase = "idle"

    # ---- 传送到场 ---------------------------------------------------------

    def _teleport_all(self, now: int) -> int:
        """倒计时归零：全服在线且存活的玩家传送到配置落点。

        照回城卷的成熟序列（world_extra.py 的 space_move → changeMap 快照 →
        broadcast_entity_add → space_move_show）执行；托管/离线挂机的旧路径
        同时清空，否则会被送到新图后继续追旧图坐标（撞墙空转）。
        """
        if not self.cfg.get("teleport"):
            return 0
        map_id = str(self.cfg["teleport_map"])
        gm = self.w.get_or_load_map(map_id)
        if gm is None:
            self.log.event("error", stage="teleport", reason="map missing",
                           map=map_id)
            return 0
        x, y = int(self.cfg["teleport_x"]), int(self.cfg["teleport_y"])
        moved = 0
        for p in list(self.w.players_by_name.values()):
            if not isinstance(p, Player) or not p.alive or p.session is None:
                continue
            pos = self.w._free_near(gm, x, y, 8)
            if pos is None:
                self.log.event("error", stage="teleport", reason="no free tile",
                               player=getattr(p, "name", "?"))
                continue
            try:
                self.w.space_move(p, map_id, pos[0], pos[1])
                p.session.send_json(self.w.map_snapshot(p, "changeMap"))
                self.w.broadcast_entity_add(p)
                self.w.space_move_show(p)
                self._reset_pilot_path(p, now)
            except Exception as e:
                self.log.event("error", stage="teleport",
                               reason=f"{type(e).__name__}: {e}",
                               player=getattr(p, "name", "?"))
                continue
            moved += 1
        self.log.event("teleport", count=moved, map=map_id, x=x, y=y)
        print(f"[siege] 倒计时结束：传送 {moved} 名玩家 → {map_id}({x},{y})")
        return moved

    def _reset_pilot_path(self, p: Player, now: int) -> None:
        """换图后清掉在线托管 / 离线挂机的旧路径，避免按旧图坐标空转。"""
        for attr in ("autopilot", "afk"):
            mgr = getattr(self.svc, attr, None)
            if mgr is None or not hasattr(mgr, "get"):
                continue
            try:
                pilot = mgr.get(p)
            except Exception:
                continue
            if pilot is None:
                continue
            try:
                path = getattr(pilot, "path", None)
                if path is not None and hasattr(path, "clear"):
                    path.clear()
                if hasattr(pilot, "path_key"):
                    pilot.path_key = ()
                if hasattr(pilot, "target_id"):
                    pilot.target_id = 0
                if hasattr(pilot, "last_progress_at"):
                    pilot.last_progress_at = now
            except Exception:
                pass    # 清路径失败不能挡住传送

    # ---- 状态切换 ---------------------------------------------------------

    def _announce(self, text: str) -> None:
        if self.cfg.get("announce"):
            self.w.broadcast_all({"type": "systemMessage", "text": text})

    def _start(self, now: int, forced: bool = False) -> None:
        self._cancel_countdown()
        self.phase = "running"
        self.forced = forced
        self.suppress = False
        self.started_ms = now
        self.wave_index = 0
        self.spawned_ids.clear()
        self._spawned_at.clear()
        self._monster_was_alive.clear()
        self._player_alive = {p.id: p.alive for p in self.w.players_by_name.values()}
        self.stats = self._new_stats()
        self.guard_ids.clear()
        self.last_guard_scan = 0
        print(f"[siege] 活动开始: {'强制' if forced else '自动'} "
              f"地图={self.cfg['map']} 批次={len(self.waves)} "
              f"窗口={self.in_window()} 服务器时间={datetime.now():%Y-%m-%d %H:%M:%S}")
        self._announce("[怪物攻城] 大批怪物正在涌入比奇城，勇士们准备迎战！")
        self._event_notice("怪物攻城", "大批怪物正在涌入比奇城，勇士们准备迎战！",
                           seconds=7, sfx=self.cfg["sfx"], flash=True)
        bgm = self.cfg.get("bgm") or ""
        bgm_url = _asset_url(bgm) if bgm else None
        if bgm_url:
            self._event_bgm(None, bgm_url)   # 倒计时已预取，这里只切播放
        self.log.event("start", forced=forced, waves=len(self.waves),
                       bgm=bgm_url or None)

    def _stop(self, now: int) -> None:
        was_running = self.phase == "running"
        removed = 0
        if was_running and self.cfg.get("cleanup"):
            removed = self._cleanup()
        self.stats["cleanup"] = removed
        if was_running:
            self._settle(now, removed)
            if _asset_url(self.cfg.get("bgm")):
                self._event_bgm(None)  # null → 客户端回落主场景曲 play
            print(f"[siege] 活动结束: 存活清场={removed} "
                  f"击杀={self.stats['kills']} 阵亡={self.stats['deaths']} "
                  f"参与={len(self.stats['participants'])}")
        self._cancel_countdown()
        self.phase = "idle"
        self.forced = False
        self.log.event("stop", was_running=was_running, cleanup=removed)

    def _settle(self, now: int, removed: int) -> None:
        s = self.stats
        top = sorted(s["by_player"].items(), key=lambda kv: -kv[1])[:3]
        board = " / ".join(f"{self._player_name(pid)} {n}" for pid, n in top) or "无"
        text = (f"击杀 {s['kills']} 只 · 参与 {len(s['participants'])} 人 · "
                f"阵亡 {s['deaths']} 人次 · 清场 {removed} 只｜击杀榜：{board}")
        self._event_notice("怪物攻城 · 战报", text, level="result",
                           seconds=16, sfx=0, flash=False)
        self.log.event("settle", kills=s["kills"], deaths=s["deaths"],
                       participants=len(s["participants"]), cleanup=removed,
                       top=[{"player": self._player_name(pid), "kills": n}
                            for pid, n in top])

    def _player_name(self, pid: int) -> str:
        for p in self.w.players_by_name.values():
            if p.id == pid:
                return getattr(p, "name", f"#{pid}")
        return f"#{pid}"

    def _cleanup(self) -> int:
        """活动结束清场：只移除实体，不发掉落，不写经验（玩家打死的另算）。"""
        removed = 0
        for mid in list(self.spawned_ids):
            m = self.w.actor(mid)
            if isinstance(m, Monster) and m.alive:
                self.w.remove_actor(mid)
                removed += 1
        self.spawned_ids.clear()
        self._spawned_at.clear()
        self._monster_was_alive.clear()
        self.guard_ids.clear()
        print(f"[siege] 清场完毕: 移除 {removed} 只活动怪")
        return removed

    # ---- 轮询式结算统计（零核心改动）--------------------------------------

    def _killer_id(self, m: Monster) -> int | None:
        hid = getattr(m, "last_hiter_id", -1)
        if hid is None or hid < 0:
            return None
        a = self.w.actor(hid)
        if isinstance(a, Player):
            return a.id
        if isinstance(a, Monster):
            master = getattr(a, "master_id", -1)
            return master if master >= 0 else None
        return None

    def _poll_stats(self, now: int) -> None:
        s = self.stats
        gm = self.w.get_or_load_map(self.cfg["map"])
        # 参与者：活动期间出现在目标地图上的玩家（比 last_hiter 口径更全）。
        if gm is not None:
            for p in gm.players.values():
                if isinstance(p, Player):
                    s["participants"].add(p.id)
        # 击杀：活动怪 alive 由真变假即记一次，带主人归一到主人。
        for mid in list(self.spawned_ids):
            m = self.w.actor(mid)
            if m is None:
                self.spawned_ids.discard(mid)
                self._spawned_at.pop(mid, None)
                self._monster_was_alive.pop(mid, None)
                continue
            if not m.alive and self._monster_was_alive.get(mid, True):
                self._monster_was_alive[mid] = False
                s["kills"] += 1
                kid = self._killer_id(m)
                if kid is not None:
                    s["by_player"][kid] = s["by_player"].get(kid, 0) + 1
                    s["participants"].add(kid)
                self.log.event("kill", monster=m.name, killer_id=kid,
                               x=m.x, y=m.y)
            # 老尸体不必常驻内存：记完 5 分钟后丢掉索引。
            if now - self._spawned_at.get(mid, now) > 300_000:
                self.spawned_ids.discard(mid)
                self._spawned_at.pop(mid, None)
                self._monster_was_alive.pop(mid, None)
        # 阵亡：玩家 alive 由真变假记一次人次。
        for p in self.w.players_by_name.values():
            # 活动中途登录的玩家没有基线；按「进来时是活的」处理，否则
            # 他在活动期间阵亡会被漏记。
            was = self._player_alive.get(p.id, True)
            if was and not p.alive:
                s["deaths"] += 1
                s["participants"].add(p.id)
                self.log.event("player_death", player=getattr(p, "name", "?"),
                               map=getattr(p.map, "name", "?"))
            self._player_alive[p.id] = p.alive

    # ---- 刷怪 / 锁定守卫 ---------------------------------------------------

    def _alive_count(self) -> int:
        """只统计不改集合（死怪 id 要留给 _poll_stats 记结算）。"""
        return sum(1 for mid in self.spawned_ids
                   if isinstance((m := self.w.actor(mid)), Monster) and m.alive)

    def _spawn_wave(self, wave: Wave) -> None:
        gm = self.w.get_or_load_map(self.cfg["map"])
        t = self.w.monster_templates.get(wave.name)
        if gm is None:
            print(f"[siege] 地图 {self.cfg['map']} 不存在，跳过本批")
            self.log.event("wave_skipped", wave=wave.name, reason="map missing")
            return
        if t is None:
            print(f"[siege] 找不到怪物模板 {wave.name}，跳过本批")
            self.log.event("wave_skipped", wave=wave.name, reason="template missing")
            return
        spawned = 0
        for _ in range(wave.count):
            if self._alive_count() >= self.cfg["max_alive"]:
                break
            pos = self.w._free_near(gm, wave.x, wave.y, wave.radius)
            if pos is None:
                continue
            m = self.w._spawn_monster(gm, t, pos[0], pos[1],
                                      respawn_interval_ms=-1, allow_elite=False)
            # 一次性活动怪：死透也不补刷；活动结束由 _cleanup 统一移除
            m.no_respawn = True
            # 打守卫的保底伤害（原版公式 DC−AC 对 AC30 的弓箭护卫恒 ≤0，
            # 不加保底守卫永远掉不了血）。只标在本 mod 刷的怪身上。
            m.siege_min_damage = self.cfg.get("guard_min_damage", 3)
            self.spawned_ids.add(m.id)
            self._spawned_at[m.id] = now_ms()
            self._monster_was_alive[m.id] = True
            self.w.broadcast_entity_add(m)
            spawned += 1
        print(f"[siege] 批次 {self.wave_index + 1}/{len(self.waves)} 刷怪: "
              f"{wave.name} 计划={wave.count} 实际={spawned} "
              f"@({wave.x},{wave.y})±{wave.radius} 存活合计={self._alive_count()}")
        self.log.event("wave_spawn", wave=wave.name, planned=wave.count,
                       spawned=spawned, alive=self._alive_count(),
                       wave_index=self.wave_index + 1)

    def _spawn_due_waves(self, now: int) -> None:
        elapsed = now - self.started_ms
        while self.wave_index < len(self.waves):
            wave = self.waves[self.wave_index]
            if elapsed < wave.delay_ms:
                break
            self._spawn_wave(wave)
            self.wave_index += 1
        # 单位清场后批次也走完了：保持 running 到窗口结束（后面新怪还会被打）

    def _refresh_guards(self, now: int) -> None:
        """每 2 秒扫一次城内守卫实体（守卫可能被打死、被替换）。"""
        if now - self.last_guard_scan < 2000:
            return
        self.last_guard_scan = now
        gm = self.w.get_or_load_map(self.cfg["map"])
        if gm is None:
            self.guard_ids.clear()
            return
        self.guard_ids = {
            a.id for a in gm.actors.values()
            if isinstance(a, Monster) and a.alive
            and a.race in GUARD_RACES and a.map is gm
        }

    def _assign_guards(self) -> None:
        """给攻城怪锁定最近的守卫：_acquire_target 会沿用缓存的 target_id。

        玩家比守卫更近时保留玩家仇恨（否则玩家根本拉不到怪）；守卫超出
        仇恨半径（AGGRO_RANGE）时不硬锁，让原生 AI 先追近。
        """
        if not self.guard_ids:
            return
        guards = [a for gid in self.guard_ids
                  if isinstance((a := self.w.actor(gid)), Monster) and a.alive]
        live_ids = {g.id for g in guards}
        for mid in list(self.spawned_ids):
            m = self.w.actor(mid)
            if not isinstance(m, Monster) or not m.alive or m.master_id >= 0:
                continue
            cur = self.w.actor(m.target_id) if m.target_id >= 0 else None
            # 守卫被打死后清掉悬空目标，别等下次 2 秒扫描才纠正。
            if isinstance(cur, Monster) and cur.id in self.guard_ids \
                    and cur.id not in live_ids:
                m.target_id = -1
                cur = None
            if not guards:
                continue
            best = min(guards, key=lambda g: m.distance_to(g), default=None)
            if best is None:
                continue
            d_guard = m.distance_to(best)
            if d_guard > AGGRO_RANGE:
                continue
            if isinstance(cur, Player) and cur.alive and m.distance_to(cur) < d_guard:
                continue
            m.target_id = best.id

    # ---- 每拍 / GM --------------------------------------------------------

    def on_tick(self, now: int) -> None:
        if now - self.last_tick_ms < 500:      # 100ms 一拍，这里 500ms 节流
            return
        self.last_tick_ms = now
        dt = datetime.now()
        active = self.in_window(dt)
        if not active:
            self.suppress = False              # 新窗口到来时恢复自动开启
            if self.phase == "running":
                self._stop(now)
            # 预告/倒计时阶段不要在这里复位：_prestart 自己管阶段推进，
            # 否则每 500ms 都会被重置成 idle 再重新播一次倒计时。
            self._prestart(now, dt)
            return
        if self.suppress:
            return                             # GM 手动停，本窗口内不再自动开
        if self.phase != "running":
            if self.teleport_pending:
                self._teleport_all(now)
                self.teleport_pending = False
            self._start(now, forced=bool(self.cfg.get("force")))
        self._refresh_guards(now)
        self._spawn_due_waves(now)
        self._assign_guards()
        self._poll_stats(now)

    def on_gm(self, p, args: list[str]) -> bool:
        if not args or args[0].lower() not in ("攻城", "siege"):
            return False
        sub = args[1].lower() if len(args) > 1 else "status"
        now = now_ms()
        w = self.w
        who = getattr(p, "name", "?")
        print(f"[siege] GM 命令: @攻城 {sub} by {who}")
        self.log.event("gm", sub=sub, by=who)
        if sub in ("start", "开始", "开"):
            if self.phase == "running":
                w.send_system(p, "[怪物攻城] 活动已在进行中。")
            else:
                self._start(now, forced=True)  # GM 手动开不自动传送
                w.send_system(p, f"[怪物攻城] 已强制开始，共 {len(self.waves)} 批。")
        elif sub in ("stop", "结束", "停"):
            if self.phase == "idle":
                w.send_system(p, "[怪物攻城] 当前没有进行中的活动。")
            else:
                self._stop(now)
                self.suppress = True           # 防止同一窗口内被 tick 又开起来
                w.send_system(p, "[怪物攻城] 已结束并清场。")
        elif sub in ("reload", "重载"):
            self.reload()
            w.send_system(p, "[怪物攻城] 配置已重载。")
        elif sub in ("status", "状态", "info"):
            s = self.stats
            w.send_system(p, f"[怪物攻城] 阶段={self.phase} 批次={self.wave_index}/{len(self.waves)} "
                             f"存活={self._alive_count()} 守卫={len(self.guard_ids)} "
                             f"击杀={s['kills']} 阵亡={s['deaths']} "
                             f"参与={len(s['participants'])} 窗口={self.in_window()} "
                             f"日志={self.log.path or '未落盘'}")
        else:
            w.send_system(p, "用法: @攻城 start | stop | status | reload")
        return True

    def shutdown(self) -> None:
        if self.phase != "idle":
            self._stop(now_ms())
        self.log.close()


# ---- 钩子入口 -------------------------------------------------------------

_instance: Siege | None = None


def setup(service) -> None:
    global _instance
    _instance = Siege(service)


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
