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
import random
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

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
# 客户端回传「参加 / 不参与」用的 WS 消息类型（需求 #13）。类型名由服务端在
# ``eventChoice.replyType`` 里下发给前端（前端不硬编码任何活动名），mod 自己把
# 它挂到核心消息分派表——pyserver 不出现一行活动代码（见 _bind_client_hook）。
CLIENT_REPLY_TYPE = "siegeChoice"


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
        # 参与意向（#13）：运维排查「谁选了不参与 / 谁被托管跳过」要能实时 tail。
        "opt_out", "opt_in", "opt_skip",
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
        self.forced_until = 0        # 强制场次跨窗口保护截止（now_ms）
        self.suppress = False        # GM @攻城 stop 后本窗口内不再自动开
        self.countdown_until = 0     # 倒计时截止 now_ms（GM start 也走同一阶段）
        self.gm_pending_start = False  # GM 倒计时结束后以 forced 开局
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
        # ---- 本场参与意向（需求 #13，用户 2026-12-13 拍板）----------------
        # choice: 玩家 id → True=参加 / False=本场不参与。**仅本场一次性**：
        # 新一轮倒计时（_begin_countdown）与 _stop 各清一次，未作答=默认参与。
        # 不做持久化、不落库，重登即是新对象 id，自然回到默认参与。
        self.choice: dict[int, bool] = {}
        self._asked: set[int] = set()      # 本轮已弹过选择框的玩家（防每拍重发）
        self._badged: set[int] = set()     # 已推过「参加攻城」常驻按钮的玩家
        self._joined: set[int] = set()     # 本场已到场（倒计时传送 + 中途加入）
        self._ws_bound = False             # mod 自有 WS 消息是否已挂到核心分派表
        self._last_state_sig: tuple[int, int] | None = None  # 指示器快照签名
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
            # 比奇城中心守卫附近；StartPoint.txt 第一条 (289,618) 是南门出生点，
            # 离战场约 360 格，不能当传送落点。
            "teleport_map": "0", "teleport_x": 334, "teleport_y": 266,
            # 2026-12-07 用户拍板废弃避让：拉远刷怪点会让传送到落点的玩家
            # 「看不到怪」（视野 ±11×±9 格），波次中心回到落点附近。
            # 本项保留作对照：默认 0 = 关闭；>0 才按格数避让复活点/传送落点。
            "spawn_safe_radius": 0,
            # 2026-12-08 用户拍板：满血+无敌影响全局，撤销；改为活动期间
            # 给参与者设「临时复活点」，死亡重登复活到安全区、不碰原版 HP=14。
            # 默认比奇南门 StartPoint (0,289,618)：离战场 (334,266) 约 360 格，
            # 无怪、安全。revive=0 可关闭（走原版 home，可能复活即被秒）。
            "revive": True, "revive_map": "0", "revive_x": 289, "revive_y": 618,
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
                     "countdown", "teleport", "revive", "log"):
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
            elif k == "spawnsaferadius":
                # 0 = 关闭避让（严格 >0 判定），上限 20 防止整张图都刷不出怪。
                cfg["spawn_safe_radius"] = _as_int(v, cfg["spawn_safe_radius"], 0, 20)
            elif k == "revivemap":
                cfg["revive_map"] = v or "0"
            elif k == "revivex":
                cfg["revive_x"] = _as_int(v, cfg["revive_x"], 0, 1000)
            elif k == "revivey":
                cfg["revive_y"] = _as_int(v, cfg["revive_y"], 0, 1000)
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

    def _forced_window_ms(self) -> int:
        """GM 强制场次按配置窗口时长运行，避免下一拍就被非窗口分支清场。"""
        try:
            start = int(self.cfg.get("start_min") or 0)
            end = int(self.cfg.get("end_min") or 0)
        except (TypeError, ValueError):
            return 1_800_000
        span = end - start
        if span <= 0:
            span += 24 * 60             # 跨午夜窗口
        return max(1, span) * 60_000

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
        self.countdown_until = 0
        self.gm_pending_start = False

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
            return now_val + self._forced_window_ms()
        end = self.cfg["end_min"]
        dt = datetime.now()
        end_ms = int(dt.replace(hour=end // 60, minute=end % 60, second=0,
                                microsecond=0).timestamp() * 1000)
        if end_ms <= now_val:              # 跨午夜窗口：结束点在明天
            end_ms += 86_400_000
        return end_ms

    def _state_details(self) -> list[dict[str, Any]]:
        """指示器详情面板的公共数据（§10.7 拍板：不含个人数据）。"""
        return [{"label": "批次", "value": f"{self.wave_index}/{len(self.waves)}"},
                {"label": "攻城怪存活", "value": self._alive_count()}]

    def _begin_countdown(self, now: int, secs: int) -> None:
        self.phase = "countdown"
        self.countdown_until = now + secs * 1000
        # 新一轮倒计时 = 新一场：上一场的参与意向整份丢弃（需求「仅本场一次性，
        # 活动结束清除，下次默认参与」）。不放在 _start 清：倒计时阶段玩家正在
        # 作答，而 _teleport_all 在 _start 之前执行，清早了等于把答案作废。
        self._reset_choices()
        bgm = self.cfg.get("bgm") or ""
        bgm_url = _asset_url(bgm) if bgm else None
        msg: dict[str, Any] = {
            "type": "eventCountdown", "id": MOD_ID,
            "label": "怪物攻城", "title": "怪物攻城", "seconds": secs,
        }
        if bgm_url:
            # 2026-12-07 用户指令：倒计时阶段**直接播放** BGM，不做静默预取。
            # 前端 setBgmUrl 幂等（同 URL 不重播），开战 eventBgm 带同一 URL
            # 不会掐断；没配置就没有这个字段、零下载。
            msg["bgmUrl"] = bgm_url
        # 通用 hint：客户端在倒计时大字下方常驻显示，不随 3 秒飘字消失。
        # 文案由服务端按配置生成，前端不含任何活动名判断。
        if self.cfg.get("teleport"):
            self.teleport_pending = True
            msg["hint"] = (f"倒计时结束后将全员传送至比奇城战场 "
                           f"({self.cfg['teleport_map']}:{self.cfg['teleport_x']},"
                           f"{self.cfg['teleport_y']})，死亡角色不传送。"
                           f"可选择不参与，托管角色不参与。")
        else:
            msg["hint"] = "倒计时结束后活动开始，请做好准备。"
        if self.cfg.get("announce"):
            self.w.broadcast_all(msg)
            tail = ("可选择不参与（活动期间仍可加入），托管角色不参与。"
                    if self.cfg.get("teleport") else "")
            self.w.broadcast_all({"type": "systemMessage",
                                  "text": f"[怪物攻城] 距活动开始还有 {secs} 秒，即将传送至比奇城战场。{tail}"})
            self._push_state({"title": "怪物攻城", "phase": "countdown",
                              "ends_at_ms": self.countdown_until,
                              "hint": msg["hint"], "bgmUrl": bgm_url})
        self._ask_choices(now, secs)
        self.log.event("countdown_start", seconds=secs, bgm=bgm_url or None,
                       teleport_pending=self.teleport_pending,
                       asked=len(self._asked))

    def _prestart(self, now: int, dt: datetime) -> None:
        """窗口未到时的预告 / 倒计时推进（每 500ms 调，消息只发一次）。"""
        if self.gm_pending_start:
            return                             # GM 手动倒计时自己管阶段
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
                                   f"距怪物攻城开始还有约 {mins} 分钟，请速回比奇城备战！"
                                   f"（开战前可选择不参与，托管角色不参与）",
                                   seconds=8, sfx=self.cfg["sfx"], flash=True)
                self._push_state({"title": "怪物攻城", "phase": "notice",
                                  "ends_at_ms": now + secs * 1000})
        elif self.phase in ("notice", "countdown"):
            self.phase = "idle"
            self._push_state(None)         # 窗口异常中断：收掉指示器

    # ---- 本场参与意向（需求 #13，用户 2026-12-13 拍板）--------------------

    def _reset_choices(self) -> None:
        """清空本场参与意向与询问/按钮/到场台账。

        这是「仅本场一次性」的唯一清理点：新一轮倒计时（_begin_countdown）
        与 _stop 各清一次。不落库、不做跨场记忆，重登是新建的玩家对象（新
        id）即回到默认参与。
        """
        self.choice.clear()
        self._asked.clear()
        self._badged.clear()
        self._joined.clear()

    def _pilot_manager(self, p: Player) -> str:
        """返回正在托管该玩家的管理器名（"autopilot"/"afk"），未托管返回 ""。

        取法与 _reset_pilot_path 同源（``svc.autopilot.get`` / ``svc.afk.get``）：
        有代理对象即视为无人值守，既不弹窗也不传送（用户拍板第 4 条）。
        唯一的例外是**已暂停**的托管（``active`` 为 False）：那是玩家手动接管
        了角色（核心 MANUAL_TYPES 一动就 pause），属于「手动在线玩家」，必须
        照常能选参加 / 不参与，否则会被静默排除。
        """
        for attr in ("autopilot", "afk"):
            mgr = getattr(self.svc, attr, None)
            if mgr is None or not hasattr(mgr, "get"):
                continue
            try:
                pilot = mgr.get(p)
            except Exception:
                continue
            if pilot is not None and getattr(pilot, "active", True):
                return attr
        return ""

    def _interactive(self, p: Any) -> bool:
        """可以询问 / 可以传送的玩家：在线、存活、未被托管。"""
        return (isinstance(p, Player) and p.session is not None and p.alive
                and not self._pilot_manager(p))

    def _choice_id(self) -> str:
        """本场选择的批次 id（倒计时截止时刻）；客户端原样回传，仅作回执关联。"""
        return f"{MOD_ID}:{self.countdown_until}"

    def _send(self, p: Player, msg: dict[str, Any]) -> None:
        try:
            p.session.send_json(msg)      # type: ignore[union-attr]
        except Exception as e:
            self.log.event("error", stage="choice_send",
                           reason=f"{type(e).__name__}: {e}",
                           player=getattr(p, "name", "?"))

    def _ask_choices(self, now: int, secs: int) -> int:
        """倒计时阶段向在线且未托管的玩家推「参加 / 不参与」选择框。

        未作答 = 默认参与（用户拍板第 3 条），所以这里只发一次、不做任何
        强制；每拍复查一次，倒计时途中上线 / 重登的玩家会拿到新弹窗
        （重登是新对象 id，不在已询问台账里）。
        """
        if not self.cfg.get("teleport"):
            return 0
        left = max(1, int(secs or 0),
                   int((self.countdown_until - now) / 1000) + 1)
        sent = 0
        for p in list(self.w.players_by_name.values()):
            if not self._interactive(p) or p.id in self._asked:
                continue
            self._asked.add(p.id)
            self._send(p, {
                "type": "eventChoice", "id": MOD_ID,
                "choiceId": self._choice_id(),
                "mode": "prompt",
                # 回传用的消息类型由服务端指定：前端不硬编码活动名/指令名。
                "replyType": CLIENT_REPLY_TYPE,
                "title": "怪物攻城",
                "text": (f"距活动开始还有 {left} 秒，倒计时结束会把在线玩家传送"
                         f"到比奇城战场 ({self.cfg['teleport_map']}:"
                         f"{self.cfg['teleport_x']},{self.cfg['teleport_y']})。\n"
                         f"选择「不参与」本场原地不动，活动期间随时可点"
                         f"「参加攻城」加入。"),
                "options": [{"id": "join", "label": "参加"},
                            {"id": "skip", "label": "不参与"}],
                "seconds": left,
            })
            sent += 1
        return sent

    def _badge_join(self, p: Player) -> None:
        """给未到场且未托管的在线玩家挂常驻「参加攻城」小按钮（中途加入入口）。"""
        if p.id in self._badged:
            return
        self._badged.add(p.id)
        self._send(p, {
            "type": "eventChoice", "id": MOD_ID, "choiceId": self._choice_id(),
            "mode": "join", "replyType": CLIENT_REPLY_TYPE,
            "title": "参加攻城",
            "text": "本场你不是参与者，点这里加入战场。",
            "options": [{"id": "join", "label": "参加"}],
        })

    def _ask_late_joiners(self) -> None:
        """running 阶段补挂按钮：选了不参与的人（含活动期间重登回来的人）。"""
        if not self.cfg.get("teleport"):
            return
        for p in list(self.w.players_by_name.values()):
            if not self._interactive(p) or p.id in self._joined:
                continue
            self._badge_join(p)

    def _join_now(self, p: Player, now: int) -> tuple[bool, str]:
        """running 阶段中途加入：单独送到落点 + 登记临时复活点 + 计入参与者。"""
        if not self.cfg.get("teleport"):
            return False, "本场活动未开启传送，直接走过去即可。"
        pilot = self._pilot_manager(p)
        if pilot:
            self.log.event("opt_skip", player=getattr(p, "name", "?"),
                           reason="pilot", pilot=pilot)
            return False, "托管 / 离线挂机角色不参与本场活动，请先关闭托管。"
        if not p.alive:
            return False, "死亡状态无法加入战场。"
        map_id = str(self.cfg["teleport_map"])
        gm = self.w.get_or_load_map(map_id)
        if gm is None:
            self.log.event("error", stage="join", reason="map missing", map=map_id)
            return False, "战场地图不可用，请联系 GM。"
        if not self._teleport_one(p, map_id, gm,
                                  int(self.cfg["teleport_x"]),
                                  int(self.cfg["teleport_y"]), now):
            return False, "传送失败，请稍后再试。"
        self.choice[p.id] = True
        self.stats["participants"].add(p.id)
        self.log.event("opt_in", player=getattr(p, "name", "?"), phase=self.phase,
                       live=True)
        return True, "已加入怪物攻城战场，祝你武运昌隆！"

    def _on_choice_message(self, session: Any, msg: dict[str, Any]) -> None:
        """客户端回传的「参加 / 不参与」（WS，type=CLIENT_REPLY_TYPE）。

        由 mod 自己挂到核心消息分派表（见 _bind_client_hook），pyserver 零活动代码。
        """
        if str(msg.get("id") or MOD_ID) != MOD_ID:
            return
        finder = getattr(self.svc, "find_by_session", None)
        p = None
        if finder is not None:
            try:
                p = finder(session)
            except Exception:
                p = None
        if not isinstance(p, Player):
            return
        opt = str(msg.get("option") or "").strip().lower()
        want = opt in ("join", "in", "yes", "参加")
        skip = opt in ("skip", "out", "no", "不参与")
        if not (want or skip):
            return
        now = now_ms()
        name = getattr(p, "name", "?")
        if self.phase == "idle":
            self._send(p, {"type": "eventChoiceResult", "id": MOD_ID, "ok": False,
                           "option": opt, "text": "当前没有进行中的怪物攻城。"})
            return
        if self.phase == "running":
            if want:
                ok, text = self._join_now(p, now)
            else:
                ok, text = False, "活动已开始，本场不会再传送你；原地不动即可。"
            self._send(p, {"type": "eventChoiceResult", "id": MOD_ID, "ok": ok,
                           "option": opt, "text": text})
            return
        # ---- 倒计时阶段：只记本场意向，归零时按意向决定传不传 ----------------
        pilot = self._pilot_manager(p)
        if pilot:
            self.log.event("opt_skip", player=name, reason="pilot", pilot=pilot)
            self._send(p, {"type": "eventChoiceResult", "id": MOD_ID, "ok": False,
                           "option": opt,
                           "text": "托管 / 离线挂机角色不参与本场活动，请先关闭托管。"})
            return
        self.choice[p.id] = bool(want)
        if want:
            self.log.event("opt_in", player=name, phase=self.phase, live=False)
            text = "已选择参加，倒计时结束后传送到战场。"
        else:
            self.log.event("opt_out", player=name, phase=self.phase)
            text = "已选择本场不参与，不会被传送。活动期间可点「参加攻城」中途加入。"
            self._badge_join(p)    # 立刻给出中途加入入口，不吃 running 复查的时序
        self._send(p, {"type": "eventChoiceResult", "id": MOD_ID, "ok": True,
                       "option": opt, "text": text})

    def _bind_client_hook(self) -> None:
        """把 mod 自有 WS 消息挂到核心消息分派表（核心零改动）。

        时序：``ModLogic.load()``（service.py:149-150）在核心构造
        ``self._handlers``（service.py:155）**之前**调用，setup 阶段拿不到分派
        表，所以在首拍 ``on_tick`` 里补挂；``setdefault`` 幂等且不覆盖别人。
        """
        if self._ws_bound:
            return
        handlers = getattr(self.svc, "_handlers", None)
        if not isinstance(handlers, dict):
            return
        handlers.setdefault(CLIENT_REPLY_TYPE, self._on_choice_message)
        self._ws_bound = True
        print(f"[siege] 已挂载客户端选择消息: {CLIENT_REPLY_TYPE}")

    def _unbind_client_hook(self) -> None:
        handlers = getattr(self.svc, "_handlers", None)
        if (isinstance(handlers, dict)
                and handlers.get(CLIENT_REPLY_TYPE) == self._on_choice_message):
            handlers.pop(CLIENT_REPLY_TYPE, None)
        self._ws_bound = False

    # ---- 传送到场 ---------------------------------------------------------

    def _teleport_one(self, p: Player, map_id: str, gm: Any, x: int, y: int,
                      now: int) -> bool:
        """把一名玩家送进战场（space_move 序列 + 临时复活点 + 清旧寻路路径）。"""
        pos = self.w._free_near(gm, x, y, 8)
        if pos is None:
            self.log.event("error", stage="teleport", reason="no free tile",
                           player=getattr(p, "name", "?"))
            return False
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
            return False
        # 活动临时复活点：被送进战场的玩家死亡重登时复活到安全区，
        # 不碰原版 HP:=14（用户 2026-12-08 拍板撤销全局满血+无敌）。
        if self.cfg.get("revive"):
            self.w.set_event_revive(p.name, str(self.cfg["revive_map"]),
                                    int(self.cfg["revive_x"]),
                                    int(self.cfg["revive_y"]))
        self._joined.add(p.id)
        return True

    def _teleport_all(self, now: int) -> int:
        """倒计时归零：把在线、存活、未被托管、未选择不参与的玩家传到落点。

        照回城卷的成熟序列（world_extra.py 的 space_move → changeMap 快照 →
        broadcast_entity_add → space_move_show）执行；托管/离线挂机的旧路径
        同时清空，否则会被送到新图后继续追旧图坐标（撞墙空转）。

        需求 #13（用户 2026-12-13 拍板）：选「不参与」本场不传送（活动期间
        可中途加入）；托管 / 离线挂机一律跳过（不弹窗、不传送）；未作答 =
        默认参与，与改造前的行为一致。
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
        moved = skipped_pilot = skipped_out = 0
        for p in list(self.w.players_by_name.values()):
            if not isinstance(p, Player) or not p.alive or p.session is None:
                continue
            pilot = self._pilot_manager(p)
            if pilot:
                skipped_pilot += 1
                self.log.event("opt_skip", player=getattr(p, "name", "?"),
                               reason="pilot", pilot=pilot)
                continue
            if self.choice.get(p.id) is False:
                skipped_out += 1
                continue
            if self._teleport_one(p, map_id, gm, x, y, now):
                moved += 1
        self.log.event("teleport", count=moved, skipped_pilot=skipped_pilot,
                       opted_out=skipped_out, map=map_id, x=x, y=y)
        print(f"[siege] 倒计时结束：传送 {moved} 名玩家 → {map_id}({x},{y})"
              f"（跳过 托管={skipped_pilot} 不参与={skipped_out}）")
        return moved

    def _reset_pilot_path(self, p: Player, now: int) -> None:
        """换图后清掉在线托管 / 离线挂机的旧路径，避免按旧图坐标空转。

        需求 #13 起托管角色不再被活动传送，所以这里基本只对「托管判定与传送
        之间刚好新开托管」的竞态兜底；保留清除逻辑，成本一次 getattr 而已。
        """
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
        # GM 强制开启时不在排期窗口内，靠 forced_until 撑过一个完整窗口时长，
        # 且 on_tick 的非窗口分支不得清场/重播预告（与外服入侵坑⑦同款）。
        self.forced_until = now + self._forced_window_ms() if forced else 0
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
            self._event_bgm(None, bgm_url)   # 倒计时已在播；同 URL 幂等，不掐断
        self.log.event("start", forced=forced, waves=len(self.waves),
                       bgm=bgm_url or None)
        # running 快照不在 _start 里推：on_tick 的签名比对（sig=None → 首推）
        # 会在同一拍内带最新批次/存活数发出，避免重复广播。
        self._last_state_sig = None

    def _stop(self, now: int) -> None:
        was_running = self.phase == "running"
        removed = 0
        if was_running and self.cfg.get("cleanup"):
            removed = self._cleanup()
        self.stats["cleanup"] = removed
        if was_running:
            # 撤销活动临时复活点：活动结束后所有人死亡立即回到原版 home，
            # 不残留「活动期复活到南门」的全局影响。
            cleared = self.w.clear_all_event_revives()
            if cleared:
                print(f"[siege] 清除活动临时复活点 {cleared} 人")
            self._settle(now, removed)
            if _asset_url(self.cfg.get("bgm")):
                self._event_bgm(None)  # null → 客户端回落主场景曲 play
            print(f"[siege] 活动结束: 存活清场={removed} "
                  f"击杀={self.stats['kills']} 阵亡={self.stats['deaths']} "
                  f"参与={len(self.stats['participants'])}")
        self._cancel_countdown()
        # 本场选择一次性：活动结束即清（用户拍板第 3 条），下一场默认参与。
        # 前端的选择弹窗 / 「参加攻城」按钮也一并收掉，别留在屏幕上。
        opted_out = sum(1 for v in self.choice.values() if v is False)
        opted_in = sum(1 for v in self.choice.values() if v is True)
        if self.choice or self._joined:
            self.w.broadcast_all({"type": "eventChoice", "id": MOD_ID,
                                  "cancel": True})
        self._reset_choices()
        self.phase = "idle"
        self.forced = False
        self.forced_until = 0
        self._push_state(None)             # 注销快照：前端收掉指示器
        self._last_state_sig = None
        self.log.event("stop", was_running=was_running, cleanup=removed,
                       opted_in=opted_in, opted_out=opted_out)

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
        # 按通用 event_tag 扫地图实体，而不是只遍历 spawned_ids——后者可能因
        # 索引回收/热重载/中途加入而失真，漏清的活怪会永久留在战场上。
        gm = self.w.get_or_load_map(self.cfg["map"])
        if gm is not None:
            tagged = [a.id for a in list(gm.actors.values())
                      if isinstance(a, Monster) and a.alive
                      and getattr(a, "event_tag", "") == MOD_ID]
            # 索引里还有、但已不在本图实体表的也一并移除（跨图残留兜底）。
            tagged_ids = set(tagged)
            tagged += [mid for mid in self.spawned_ids if mid not in tagged_ids]
            for mid in tagged:
                m = self.w.actor(mid)
                if isinstance(m, Monster) and m.alive:
                    self.w.remove_actor(mid)
                    removed += 1
        else:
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
        # 但「本场明确选了不参与、且从未被传送/中途加入」的人不算参与者——
        # 战场就在比奇省（map 0），他们原地不动也在这张图上（需求 #13 验收 2）。
        if gm is not None:
            for p in gm.players.values():
                if isinstance(p, Player) and not self._opted_out(p.id):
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
            # 坑（2026-12-07 用户实测「怪没杀完就出战报」）：这里必须只回收
            # 死怪。旧代码不判 alive，活怪刷出满 5 分钟就被踢出 spawned_ids，
            # _alive_count 随之误报 0 → 提前自动结算；_cleanup 又只遍历
            # spawned_ids，活怪实体就永久残留场上。活怪在整个活动期内必须
            # 一直留在索引里，只有死透的尸体才按 5 分钟回收。
            if not m.alive and now - self._spawned_at.get(mid, now) > 300_000:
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
                if not self._opted_out(p.id):
                    s["participants"].add(p.id)
                self.log.event("player_death", player=getattr(p, "name", "?"),
                               map=getattr(p.map, "name", "?"))
            self._player_alive[p.id] = p.alive

    def _opted_out(self, pid: int) -> bool:
        """本场明确选了不参与、且从未到场（被传送 / 中途加入）的玩家。"""
        return self.choice.get(pid) is False and pid not in self._joined

    # ---- 刷怪 / 锁定守卫 ---------------------------------------------------

    def _alive_count(self) -> int:
        """只统计不改集合（死怪 id 要留给 _poll_stats 记结算）。"""
        return sum(1 for mid in self.spawned_ids
                   if isinstance((m := self.w.actor(mid)), Monster) and m.alive)

    def _safe_points(self, map_id: str) -> list[tuple[int, int]]:
        """本图需要避让的点：StartPoint.txt 全部登记复活点 + 活动传送落点。

        复活点取自核心 ``world.start_points``（由 StartPoint.txt 解析），不在本
        mod 里硬编码坐标——GM 改出生点 / 换目标图后自动生效。死亡登录落点
        home±2 来自这些登记点（service.py login + world.check_home_pos），玩家
        上线 HP 只有 14，刷怪贴脸就会出现「复活即被秒」。传送落点同理：活动
        一开始全服都站在那儿，也是事实上的玩家聚集点。两者都纳入避让。
        切比雪夫距离与 world.Actor.distance_to / AGGRO_RANGE 同口径。
        """
        pts: list[tuple[int, int]] = []
        for sp in getattr(self.w, "start_points", ()):
            if str(getattr(sp, "map_id", "")) == str(map_id):
                pts.append((int(sp.x), int(sp.y)))
        if str(self.cfg.get("teleport_map")) == str(map_id):
            pts.append((int(self.cfg["teleport_x"]), int(self.cfg["teleport_y"])))
        # 去重且保持顺序，便于日志/测试核对
        return list(dict.fromkeys(pts))

    def _free_spawn_pos(self, gm, cx: int, cy: int, radius: int,
                        safe_points: list[tuple[int, int]],
                        safe_radius: int) -> tuple[int, int] | None:
        """在 ``(cx,cy)±radius`` 内找一个不贴复活点的可走空格。

        最多摇 80 次（约等于 ``_free_near`` 的 50 次再加余量）：命中安全点
        邻域就重摇，兼顾「有空位」与「不贴脸」。全被占用/不可走/安全区铺满
        时返回 None，由调用方跳过这一只；调用方另有「避让失败可回退普通刷
        怪」的兜底，避免整批刷不出导致活动空场。
        """
        r = max(0, radius)
        for _ in range(80):
            x = cx + (random.randint(-r, r) if r > 0 else 0)
            y = cy + (random.randint(-r, r) if r > 0 else 0)
            if not (gm.can_walk(x, y) and not gm.occupied(x, y)):
                continue
            if any(max(abs(x - sx), abs(y - sy)) <= safe_radius
                   for sx, sy in safe_points):
                continue
            return x, y
        return None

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
        # 复活点避让：默认 8 格（= AGGRO_RANGE，刚上线不在索敌圈内）。
        # 波次中心本身若被安全区盖住，_free_spawn_pos 会在半径内重摇；半径
        # 太小（如教主 ±3）完全找不到时才回退普通刷怪，防止整批刷不出。
        safe_radius = int(self.cfg.get("spawn_safe_radius", 0))
        safe_points = (self._safe_points(str(self.cfg["map"]))
                       if safe_radius > 0 else [])
        avoided = 0
        spawned = 0
        for _ in range(wave.count):
            if self._alive_count() >= self.cfg["max_alive"]:
                break
            pos = (self._free_spawn_pos(gm, wave.x, wave.y, wave.radius,
                                        safe_points, safe_radius)
                   if safe_radius > 0 else None)
            if pos is None:
                # 安全区铺满 / 半径太小：回退普通落点，不让活动空场。
                pos = self.w._free_near(gm, wave.x, wave.y, wave.radius)
            else:
                avoided += 1
            if pos is None:
                continue
            m = self.w._spawn_monster(gm, t, pos[0], pos[1],
                                      respawn_interval_ms=-1, allow_elite=False)
            # 一次性活动怪：死透也不补刷；活动结束由 _cleanup 统一移除
            m.no_respawn = True
            # 打守卫的保底伤害（原版公式 DC−AC 对 AC30 的弓箭护卫恒 ≤0，
            # 不加保底守卫永远掉不了血）。只标在本 mod 刷的怪身上。
            m.siege_min_damage = self.cfg.get("guard_min_damage", 3)
            # 通用活动标记：核心不知道活动名，只按 event_tag 区分活动怪。
            # 其他系统（如 invader Bot 的 priorityEventTag）据此优先打活动怪。
            # 2026-12-07 23:35 坑：event_tag 是**未部署核心改动**新增的 slot，
            # 线上只 scp mod 未重建镜像时 Monster 无此字段。slots dataclass
            # 上硬赋值会抛 AttributeError → _spawn_wave 中断 → spawned_ids
            # 空 → 误判「怪全灭」立刻结算清场，表现为「不刷怪」。这里兜底，
            # 旧核心降级为不打标（invader 联动失效），但刷怪照常。
            try:
                m.event_tag = MOD_ID
            except AttributeError:
                pass
            self.spawned_ids.add(m.id)
            self._spawned_at[m.id] = now_ms()
            self._monster_was_alive[m.id] = True
            self.w.broadcast_entity_add(m)
            spawned += 1
        print(f"[siege] 批次 {self.wave_index + 1}/{len(self.waves)} 刷怪: "
              f"{wave.name} 计划={wave.count} 实际={spawned} "
              f"@({wave.x},{wave.y})±{wave.radius} 避让={avoided} "
              f"存活合计={self._alive_count()}")
        self.log.event("wave_spawn", wave=wave.name, planned=wave.count,
                       spawned=spawned, alive=self._alive_count(),
                       wave_index=self.wave_index + 1, avoided=avoided,
                       safe_radius=safe_radius)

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
        # 核心 _handlers 在 mod 加载之后才构造，首拍补挂 mod 自有 WS 消息（幂等）。
        if not self._ws_bound:
            self._bind_client_hook()
        # 参与意向复查（#13）：倒计时阶段给途中上线 / 重登的玩家补弹选择框；
        # running 阶段给「未到场且未托管」的人补挂「参加攻城」按钮。
        # 放在窗口判定之前——自动场次的倒计时本就发生在窗口外（_prestart 分支）。
        if self.phase == "countdown" and self.teleport_pending:
            self._ask_choices(now, int((self.countdown_until - now) / 1000) + 1)
        elif self.phase == "running":
            self._ask_late_joiners()
        dt = datetime.now()
        active = self.in_window(dt)
        forced_hold = now < self.forced_until
        if not active and not forced_hold:
            self.suppress = False              # 新窗口到来时恢复自动开启
            if self.phase == "running":
                self._stop(now)
            # 预告/倒计时阶段不要在这里复位：_prestart 自己管阶段推进，
            # 否则每 500ms 都会被重置成 idle 再重新播一次倒计时。
            self._prestart(now, dt)
            return
        if self.suppress and not forced_hold:
            return                             # GM 手动停，本窗口内不再自动开
        if self.phase != "running":
            # GM start 的倒计时自行走秒；倒计时未到不得被窗口判定提前开局。
            # 自动场次的 countdown_until 只是记录用，开局仍由 in_window 驱动，
            # 不受此限制（否则窗口一到但真实时间未过 60 秒会被卡住）。
            if self.gm_pending_start and self.countdown_until > now:
                return
            if self.teleport_pending:
                self._teleport_all(now)
                self.teleport_pending = False
            self._start(now, forced=self.gm_pending_start
                        or bool(self.cfg.get("force")))
        self._refresh_guards(now)
        self._spawn_due_waves(now)
        self._assign_guards()
        self._poll_stats(now)
        # 状态快照只在真变化时广播（批次推进/怪被杀）：签名比对防刷屏，
        # remaining 由 ends_at_ms 在发送时刻换算，不参与签名。
        sig = (self.wave_index, self._alive_count())
        if sig != self._last_state_sig and self.cfg.get("announce"):
            self._last_state_sig = sig
            # running 快照必须带 bgmUrl：它整份覆盖 countdown 快照，中途登录
            # 的玩家只拿得到 running 版，缺了它登录恢复就切不了活动曲。
            self._push_state({"title": "怪物攻城", "phase": "running",
                              "ends_at_ms": self._window_end_ms(now),
                              "details": self._state_details(),
                              "bgmUrl": _asset_url(self.cfg.get("bgm"))})
        # 全部批次已刷完且活动怪全灭 → 立即结算收场，不再空场挂到窗口结束。
        # _stop 内部会 _settle 全服战报并发 eventBgm(key=None) 让前端回落
        # 主场景曲；suppress 置位防止同一窗口被重新拉起，非窗口分支会自动
        # 复位（与 GM stop 同款）。forced_hold 也由 _stop 清零。
        if (self.wave_index >= len(self.waves)
                and self._alive_count() == 0):
            self.suppress = True
            self._stop(now)
            return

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
            elif self.cfg.get("countdown") and int(self.cfg.get("countdown_sec") or 0) > 0:
                # 2026-12-07 用户实测：GM start 直接跳 running 看不到倒计时。
                # 现在与自动场次同款走 countdown 阶段（发 eventCountdown +
                # bgmUrl，倒计时归零才开局/传送），forced_until 覆盖整段
                # 倒计时+窗口，避免非窗口分支把阶段清掉。
                secs = int(self.cfg["countdown_sec"])
                self.suppress = False
                self.forced_until = now + secs * 1000 + self._forced_window_ms()
                self.gm_pending_start = True
                self._begin_countdown(now, secs)
                w.send_system(p, f"[怪物攻城] {secs} 秒倒计时后强制开始。")
            else:
                self._start(now, forced=True)  # countdown=0 保持原直跳行为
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
            # 2026-12-08 坑：15 只沃玛勇士刷在东门 (649,646) 离主战场 400+
            # 格，玩家杀完城里的怪以为全灭，但其实还有活怪 → 结算一直不触发。
            # 状态附加最近 3 只活怪名字+坐标，一句 GM 命令即可定位漏怪。
            alive_monsters = [m for mid in self.spawned_ids
                              if isinstance((m := w.actor(mid)), Monster) and m.alive]
            leftovers = " ".join(f"{m.name}({m.x},{m.y})" for m in alive_monsters[:3])
            # 参与意向（#13）：GM 要看得出「本场谁选了不参与 / 谁被托管跳过」。
            opted_in = sum(1 for v in self.choice.values() if v is True)
            opted_out = sum(1 for v in self.choice.values() if v is False)
            w.send_system(p, f"[怪物攻城] 阶段={self.phase} 批次={self.wave_index}/{len(self.waves)} "
                             f"存活={len(alive_monsters)} 守卫={len(self.guard_ids)} "
                             f"漏怪={leftovers or '无'} "
                             f"击杀={s['kills']} 阵亡={s['deaths']} "
                             f"参与={len(s['participants'])} 窗口={self.in_window()} "
                             f"选择=参加{opted_in}/不参与{opted_out} "
                             f"到场={len(self._joined)} "
                             f"传送={self.cfg['teleport']} "
                             f"落点={self.cfg['teleport_map']}({self.cfg['teleport_x']},"
                             f"{self.cfg['teleport_y']}) "
                             f"避让={self.cfg['spawn_safe_radius']}格 "
                             f"复活点={'开' if self.cfg['revive'] else '关'}"
                             f"{self.cfg['revive_map']}({self.cfg['revive_x']},"
                             f"{self.cfg['revive_y']}) "
                             f"登记={len(self.w.event_revive_points)}人 "
                             f"日志={self.log.path or '未落盘'}")
        else:
            w.send_system(p, "用法: @攻城 start | stop | status | reload")
        return True

    def shutdown(self) -> None:
        if self.phase != "idle":
            self._stop(now_ms())
        self._unbind_client_hook()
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
