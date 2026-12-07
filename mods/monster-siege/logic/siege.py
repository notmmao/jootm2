"""怪物攻城活动（mod 自带逻辑，核心零活动代码）。

所有可调参数都在相邻 ``config/`` 目录的两个 TXT 里；本文件只实现通用机制：
周末窗口判定 → 按批次刷怪 → 给攻城怪锁定城内守卫 → 到点清场 → GM 控制。

战斗说明：
* 攻城怪打玩家走服务端原生 AI，无需改动；
* 攻城怪打守卫靠每拍重设 ``m.target_id``（``GameWorld._acquire_target``
  会优先沿用缓存目标），所以不需要碰战斗核心代码；守卫打怪原本就支持；
* 活动怪一律 ``respawn_interval_ms=-1`` + ``no_respawn=True``，打死不重生，
  清场用 ``remove_actor``（不产生掉落），玩家打死的照常掉落。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from pyserver.gamedata import read_lines
from pyserver.util import AGGRO_RANGE, GUARD_RACES
from pyserver.world import Monster, Player, now_ms

_CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off", ""}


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
    """活动状态机。一个 mod 实例，全服共享一份状态。"""

    def __init__(self, service, config_dir: Path | None = None) -> None:
        self.svc = service
        self.w = service.world
        self.config_dir = Path(config_dir) if config_dir is not None else _CONFIG_DIR
        self.cfg: dict = {}
        self.waves: list[Wave] = []
        self.phase = "idle"          # idle / running
        self.forced = False          # GM @攻城 start 置位
        self.suppress = False        # GM @攻城 stop 后本窗口内不再自动开
        self.started_ms = 0
        self.wave_index = 0
        self.spawned_ids: set[int] = set()
        self.guard_ids: set[int] = set()
        self.last_guard_scan = 0
        self.last_tick_ms = 0
        self.reload()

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
        }
        path = self.config_dir / "schedule.txt"
        for line in _config_lines(path):
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            k, v = key.strip().lower(), value.strip()
            if k == "enabled":
                cfg[k] = _as_bool(v, cfg[k])
            elif k == "force":
                cfg[k] = _as_bool(v, cfg[k])
            elif k == "cleanup":
                cfg[k] = _as_bool(v, cfg[k])
            elif k == "announce":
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
        print(f"[siege] 配置已读取: map={self.cfg['map']} "
              f"{self.cfg['days']} {self.cfg['start_min']}-{self.cfg['end_min']} "
              f"批次={len(self.waves)}")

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

    # ---- 状态切换 ---------------------------------------------------------

    def _announce(self, text: str) -> None:
        if self.cfg.get("announce"):
            self.w.broadcast_all({"type": "systemMessage", "text": text})

    def _start(self, now: int, forced: bool = False) -> None:
        self.phase = "running"
        self.forced = forced
        self.suppress = False
        self.started_ms = now
        self.wave_index = 0
        self.spawned_ids.clear()
        self.guard_ids.clear()
        self.last_guard_scan = 0
        print(f"[siege] 活动开始: {'强制' if forced else '自动'} "
              f"地图={self.cfg['map']} 批次={len(self.waves)} "
              f"窗口={self.in_window()} 服务器时间={datetime.now():%Y-%m-%d %H:%M:%S}")
        self._announce("[怪物攻城] 大批怪物正在涌入比奇城，勇士们准备迎战！")

    def _stop(self, now: int) -> None:
        was_running = self.phase == "running"
        alive = self._alive_count() if was_running else 0
        self.phase = "idle"
        self.forced = False
        if was_running and self.cfg.get("cleanup"):
            self._cleanup()
        if was_running:
            print(f"[siege] 活动结束: 存活={alive} 清场={bool(self.cfg.get('cleanup'))}")
            self._announce("[怪物攻城] 怪物已被击退，比奇城恢复平静。")

    def _cleanup(self) -> None:
        """活动结束清场：只移除实体，不发掉落，不写经验（玩家打死的另算）。"""
        removed = 0
        for mid in list(self.spawned_ids):
            m = self.w.actor(mid)
            if isinstance(m, Monster) and m.alive:
                self.w.remove_actor(mid)
                removed += 1
        self.spawned_ids.clear()
        self.guard_ids.clear()
        print(f"[siege] 清场完毕: 移除 {removed} 只活动怪")

    # ---- 刷怪 / 锁定守卫 ---------------------------------------------------

    def _alive_count(self) -> int:
        alive: set[int] = set()
        for mid in self.spawned_ids:
            m = self.w.actor(mid)
            if isinstance(m, Monster) and m.alive:
                alive.add(mid)
        self.spawned_ids = alive
        return len(alive)

    def _spawn_wave(self, wave: Wave) -> None:
        gm = self.w.get_or_load_map(self.cfg["map"])
        t = self.w.monster_templates.get(wave.name)
        if gm is None:
            print(f"[siege] 地图 {self.cfg['map']} 不存在，跳过本批")
            return
        if t is None:
            print(f"[siege] 找不到怪物模板 {wave.name}，跳过本批")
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
            self.w.broadcast_entity_add(m)
            spawned += 1
        print(f"[siege] 批次 {self.wave_index + 1}/{len(self.waves)} 刷怪: "
              f"{wave.name} 计划={wave.count} 实际={spawned} "
              f"@({wave.x},{wave.y})±{wave.radius} 存活合计={self._alive_count()}")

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
        active = self.in_window()
        if not active:
            self.suppress = False              # 新窗口到来时恢复自动开启
            if self.phase == "running":
                self._stop(now)
            return
        if self.suppress:
            return                             # GM 手动停，本窗口内不再自动开
        if self.phase == "idle":
            self._start(now)
        self._refresh_guards(now)
        self._spawn_due_waves(now)
        self._assign_guards()

    def on_gm(self, p, args: list[str]) -> bool:
        if not args or args[0].lower() not in ("攻城", "siege"):
            return False
        sub = args[1].lower() if len(args) > 1 else "status"
        now = now_ms()
        w = self.w
        print(f"[siege] GM 命令: @攻城 {sub} by {getattr(p, 'name', '?')}")
        if sub in ("start", "开始", "开"):
            if self.phase == "running":
                w.send_system(p, "[怪物攻城] 活动已在进行中。")
            else:
                self._start(now, forced=True)
                w.send_system(p, f"[怪物攻城] 已强制开始，共 {len(self.waves)} 批。")
        elif sub in ("stop", "结束", "停"):
            if self.phase != "running":
                w.send_system(p, "[怪物攻城] 当前没有进行中的活动。")
            else:
                self._stop(now)
                self.suppress = True           # 防止同一窗口内被 tick 又开起来
                w.send_system(p, "[怪物攻城] 已结束并清场。")
        elif sub in ("reload", "重载"):
            self.reload()
            w.send_system(p, "[怪物攻城] 配置已重载。")
        elif sub in ("status", "状态", "info"):
            w.send_system(p, f"[怪物攻城] 状态={self.phase} 批次={self.wave_index}/{len(self.waves)} "
                             f"存活={self._alive_count()} 守卫={len(self.guard_ids)} "
                             f"窗口={self.in_window()}")
        else:
            w.send_system(p, "用法: @攻城 start | stop | status | reload")
        return True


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
    if _instance is not None and _instance.phase == "running":
        _instance._cleanup()
    _instance = None
