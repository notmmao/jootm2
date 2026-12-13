"""配置加载：直读 Java 侧的 ``config/server.properties``，并支持环境变量/CLI 覆盖。

路径解析规则与 ``com.jootm2.server.Main.resolve`` 保持一致：绝对路径直接用；
相对路径优先取当前工作目录，不存在时回退到项目根目录（pyserver 的上一级）。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from .mods import ModSet

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# GM 账号（登录名）：可以使用 @命令（移动/金/等级/制造/刷怪）。
# 对齐原版 m_btPermission >= 6 的 GM 权限语义（ObjBase.pas CmdXXX 系列）。
GM_ACCOUNTS: frozenset[str] = frozenset({"player", "2016"})

DEFAULTS: dict[str, str] = {
    "server.port": "8080",
    "db.file": "data/jootm2.db",
    "game.tickMs": "100",
    "game.savePeriodSec": "30",
    "web.root": "frontend",
    "resources.root": "resources",
    "resources.prefix": "/resources",
    "website.root": "data/website",
    # /site 访问跳转到 list2（Vercel CDN）。设为空字符串则回退到本地静态服务。
    "website.redirect": "https://list.notmmao.com/mir2-wiki/",
    "gamedata.root": "gamedata",
    "mods.root": "mods",
    "world.width": "200",
    "world.height": "200",
    "world.playerSpawnX": "100",
    "world.playerSpawnY": "100",
    # 按地图覆盖刷怪倍率（JSON 对象，键为 MapInfo id，缺省 1；例 {"D022":3}）。
    # 只作用在 MonGen 记录的数量栏，不改 gamedata，重启服务端生效。
    "world.spawnRates": "{}",
    # 按地图覆盖刷怪速度倍率（JSON 对象，键为 MapInfo id，缺省 1；例 {"D022":2}）。
    # 只作用于 MonGen 的 ZenTime（死亡重生间隔）；>1 刷得更快（间隔÷倍率）。
    "world.spawnSpeedRates": "{}",
    # ---- 离线修炼（docs/OFFLINE-AFK-PLAN.md §3.3/§3.6，全部可配）----
    # 测试期默认值调低方便体验；正式服建议 minLevel>=30、excludedMaps 加长。
    "afk.minLevel": "15",              # 开启离线修炼的等级门槛
    "afk.excludedMaps": "0",           # 黑名单地图（逗号分隔），默认只禁比奇省
    "afk.perMapLimit": "10",           # 每张图离线代理并发上限，超出拒绝（2026-11-29 从 2 放宽）
    "afk.maxAgents": "10",             # 全服离线代理总量上限
    "afk.dailyMinutes": "360",         # 每角色每日修炼总时长（分钟）
    "afk.expRate": "0.7",              # 离线经验系数（掉落/金币不打折）
    "afk.lootSightCut": "0.5",         # 离线代理拾取视野系数（给在线玩家留捡漏）
    "afk.deathStop": "3",              # 单次修炼内累计死亡上限（防药尽送死）
    "afk.claimMinutes": "240",         # 玛法领路人单次领取时长（分钟）
    "afk.claimPerDay": "1",            # 每日限领次数
    "afk.poolCapMinutes": "720",       # 余额上限（分钟）
    "afk.newbieMinutes": "240",        # 新号赠送时长（分钟）
    "afk.restartBonusMinutes": "60",   # 重启续挂补偿时长（分钟）
    "afk.supplyEnabled": "1",          # 补给闭环开关（回城卖货买药，§3.4 v2）
    "afk.supplyTownMap": "0",          # 补给城地图 id（默认比奇省）
    "afk.supplyMaxFails": "5",         # 连续补给失败上限（0=永不因补给失败停挂）
    "afk.supplyRepair": "1",           # 补给时修理背包低持久装备（用户 2026-11-23）
    "afk.supplyUnbind": "1",           # 补给时拆药水捆（用户 2026-11-23）
    # ---- 离线修炼运行日志（JSONL，用户 2026-11-24 要求）----
    # 一行一事件，路径 <logDir>/<日期>_<角色名>.jsonl；关掉只需 logEnabled=0。
    "afk.logEnabled": "1",
    "afk.logDir": "data/afk-logs",
    "afk.logSampleMinutes": "1",       # 运行采样间隔（分钟），0=不采样只记关键事件
    # ---- 服务器运维日志（JSONL，用户 2026-11-29 要求）----
    # GM 操作 / 怪物掉落分两类文件写，路径 <ops.logDir>/<gm|drop>/<日期>.jsonl；
    # 各自可单独关。设计目标：事后从日志分析服务器运维问题（谁在何时刷了什么、
    # 哪张图掉率异常等）。IO 异常一律吞掉，绝不影响游戏主流程。
    "ops.logEnabled": "1",
    "ops.logDir": "data/ops-logs",
    "ops.gmLogEnabled": "1",
    "ops.dropLogEnabled": "1",
    # 股票每笔操作（买卖/划转/自选）一条 JSONL，带前后余额，便于对账。
    "ops.stockLogEnabled": "1",
    # 需求 #17（用户 2026-12-13）：商店买/卖/修理每笔一条 JSONL，带成交前后
    # 金币与失败原因（被拒也留痕），路径 <ops.logDir>/npc/<日期>.jsonl。
    # 在线手动与离线挂机/一键维护共用同一批 handler，所以两边都记。
    "ops.npcLogEnabled": "1",
    # 需求 #20：交易所每笔上架/下架/买入（含被拒）一条 JSONL，对账用。
    "ops.exchangeLogEnabled": "1",
    # 每角色默认在售上限；账号 override 见 dash_accounts.exchange_max_slots。
    "exchange.maxSlots": "10",
    # 需求 #21：矿石锻造（仅 afk.html 后台）。各档成功率/增量可改，
    # 黑铁默认 100% 必成；maxDuraCap 硬封顶；seed>0 时掷点固定（E2E 用）。
    "ops.forgeLogEnabled": "1",
    "forge.enabled": "1",
    "forge.maxDuraCap": "65000",
    "forge.rate.copper": "20", "forge.gain.copper": "3",
    "forge.rate.iron": "35", "forge.gain.iron": "3",
    "forge.rate.silver": "50", "forge.gain.silver": "4",
    "forge.rate.gold": "70", "forge.gain.gold": "5",
    "forge.rate.blackiron": "100", "forge.gain.blackiron": "5",
    "forge.seed": "0",
    # ---- 武器升级流水日志（JSONL，用户 2026-11-30 要求）----
    # 申请/取回掷点/首次命中鉴定三个节点各记一条，路径 <logDir>/<日期>.jsonl；
    # 关掉只需 logEnabled=0。事件立即落盘，IO 异常吞掉不影响升级流程。
    "upgrade.logEnabled": "1",
    "upgrade.logDir": "data/upgrade-logs",
    # ---- 托管动态 DC 容忍线（2026-11-29）----
    # JSON 覆盖三档系数；缺省用 autopilot.DC_TUNING。示例：
    #   autopilot.dcTuning={"balanced":{"base":18,"hpFactor":0.04,"hi":32}}
    # 可改字段：base/hp_ref/hp_factor/ac_factor/potion_bonus/lo/hi（驼峰亦可）。
    "autopilot.dcTuning": "",
    "autopilot.unbind": "1",           # 在线托管缺药时自动拆药水捆（2026-11-29）
    # 自动解困：物理卡死传送到安全落点；长时间零进展时最多用 2 张随机/逃脱卷。
    # escapeScroll=0 可保留物理解困、禁止自动消耗卷轴。
    "autopilot.rescue": "1",
    "autopilot.escapeScroll": "1",
    # ---- 周末双倍活动（用户新增功能，全部可配）----
    "weekend.enabled": "1",            # 总开关
    "weekend.expRate": "2.0",          # 击杀经验倍率
    "weekend.dropRate": "2.0",         # 掉落概率倍率（封顶 100%）
    "weekend.days": "6,7",             # 生效星期：1=周一 .. 7=周日
    "weekend.startHour": "0",          # 起始小时（0~24，可含小数如 20.5）
    "weekend.endHour": "24",           # 结束小时（不含；小于起始小时=跨午夜）
    "weekend.force": "0",              # 1=强制开启（临时活动/测试）
    # ---- 法定节假日双倍经验（用户新增功能）----
    "holiday.enabled": "1",            # 总开关
    "holiday.expRate": "2.0",          # 击杀经验倍率（只加经验，不加爆率）
    "holiday.force": "0",              # 1=强制开启（临时活动/测试）
    "holiday.dates": "",               # 自定义日期 YYYY-MM-DD 逗号分隔；空=用内置2026表
    # ---- 精英怪（用户新增功能，原版无此机制）----
    "elite.rate": "0.05",              # 天然刷怪成为精英的概率（0=关闭）
    "elite.hpMult": "2.0",             # 精英 HP 倍率
    "elite.dcMult": "1.5",             # 精英攻击(DC)倍率
    "elite.expMult": "3.0",            # 精英经验倍率
    "elite.dropMult": "5.0",           # 精英掉落概率倍率（判定时乘，不改 MonItems 表）
}

_ENV_KEYS = {
    "port": "JOOTM2_PORT",
    "host": "JOOTM2_HOST",
    "db": "JOOTM2_DB",
    "web": "JOOTM2_WEB_ROOT",
    "resources": "JOOTM2_RESOURCES",
    "website": "JOOTM2_WEBSITE",
    "website_redirect": "JOOTM2_WEBSITE_REDIRECT",
    "gamedata": "JOOTM2_GAMEDATA",
    "root": "JOOTM2_ROOT",
}


@dataclass(frozen=True, slots=True)
class ServerConfig:
    root: Path
    host: str = "0.0.0.0"
    port: int = 8080
    db_file: Path = PROJECT_ROOT / "data" / "jootm2.db"
    tick_ms: int = 100
    save_period_sec: int = 30
    web_root: Path = PROJECT_ROOT / "frontend"
    resources_root: Path = PROJECT_ROOT / "resources"
    resources_prefix: str = "/resources"
    website_root: Path = PROJECT_ROOT / "data" / "website"
    website_redirect: str = "https://list.notmmao.com/mir2-wiki/"
    gamedata_root: Path = PROJECT_ROOT / "gamedata"
    world_width: int = 200
    world_height: int = 200
    player_spawn_x: int = 100
    player_spawn_y: int = 100
    # 地图 id（不区分大小写）→ 刷怪数量倍率。空字典 = 全部按 MonGen 原值。
    world_spawn_rates: dict[str, float] = field(default_factory=dict)
    # 地图 id（不区分大小写）→ 刷怪速度倍率。>1 更快（间隔÷倍率）；空字典 = 全部 1 倍。
    world_spawn_speed_rates: dict[str, float] = field(default_factory=dict)
    backlog: int = 256
    # ---- 离线修炼 ----
    afk_min_level: int = 15
    afk_excluded_maps: tuple[str, ...] = ("0",)
    afk_per_map_limit: int = 10
    afk_max_agents: int = 10
    afk_daily_minutes: int = 360
    afk_exp_rate: float = 0.7
    afk_loot_sight_cut: float = 0.5
    afk_death_stop: int = 3
    # 零进展恢复：长时间没经验/背包/金币变化时先「下线等刷新」再回来，
    # 不再直接结算整轮挂机。10 分钟 > 空图休眠 5 分钟（world.MON_DESPAWN_MS），
    # 角色离场后地图会整图重刷；这 10 分钟不扣修炼时长。
    afk_stall_relogin_enabled: int = 1
    afk_stall_ms: int = 420_000        # 零进展判定：覆盖 D601 6min / D001 8min 重生周期 + 余量（§298 P1）
    afk_stall_relogin_minutes: int = 15  # 休整时长（用户 2026-12-08：怪刷得慢，等够一轮 MonGen）
    afk_stall_relogin_max: int = 10      # 单轮最多自动休息几次，防空图无限循环
    afk_stall_travel_grace: int = 3     # 「赶路中」最多顺延几次 3 分钟熔断
    afk_claim_minutes: int = 240
    afk_claim_per_day: int = 1
    afk_pool_cap_minutes: int = 720
    afk_newbie_minutes: int = 240
    afk_restart_bonus_minutes: int = 60
    afk_supply_enabled: int = 1
    afk_supply_town_map: str = "0"
    afk_supply_max_fails: int = 5      # 连续补给失败上限，达上限转长冷却而非停机
    afk_gold_per_day: int = 5000       # 玛法领路人每日金币补助（用户 2026-11-18：金币紧张）
    afk_supply_repair: int = 1         # 补给时修理背包低持久装备（用户 2026-11-23）
    afk_supply_unbind: int = 1         # 补给时拆药水捆（用户 2026-11-23）
    afk_supply_amulet: int = 1         # 道士回城补给时买护身符（用户 2026-11-29）
    afk_supply_amulet_keep: int = 6    # 护身符保留张数（1 张=100 次施法）
    # ---- 离线修炼运行日志（JSONL）----
    afk_log_enabled: int = 1           # 总开关（0=完全不写日志）
    afk_log_dir: Path = PROJECT_ROOT / "data" / "afk-logs"
    afk_log_sample_minutes: int = 1    # 运行采样间隔（分钟），0=只记关键事件
    # ---- 挂机后台高级功能（docs/AFK-ADVANCED-PLAN.md，2026-12-10 拍板）----
    afk_dash_enabled: int = 1          # 高级功能区总开关（0=后台只留基础视图）
    afk_dash_vip_enabled: int = 0      # VIP 门禁（服务器暂无付费/VIP 体系，默认放开）
    afk_dash_min_level: int = 24       # 高级功能角色等级门槛（测试期 30→24，用户 2026-12-10）
    # 免登录启动白名单（一层位置，用户拍板七图；格式=地图号:显示名）
    afk_dash_maps: tuple[str, ...] = (
        "D401:比奇矿区", "D001:半兽古墓一层", "D011:天然洞穴一层",
        "D711:石墓一层", "D022:沃玛寺庙一层", "D501:祖玛寺庙一层",
        "D601:虫洞一层",
    )
    afk_dash_events_limit: int = 80    # 信息流单次最多返回条数（窄带宽约束）
    # ---- 服务器运维日志（GM 操作 / 怪物掉落，分开存）----
    ops_log_enabled: int = 1
    ops_log_dir: Path = PROJECT_ROOT / "data" / "ops-logs"
    ops_gm_log_enabled: int = 1
    ops_drop_log_enabled: int = 1
    ops_stock_log_enabled: int = 1     # 股票每笔操作 JSONL（对账，用户 2026-12-13）
    ops_npc_log_enabled: int = 1       # 商店买/卖/修理每笔 JSONL（对账，需求 #17）
    ops_exchange_log_enabled: int = 1  # 交易所每笔操作 JSONL（对账，需求 #20）
    exchange_max_slots: int = 10       # 每角色默认在售上限（账号 override 优先）
    ops_forge_log_enabled: int = 1     # 锻造每笔操作 JSONL（对账，需求 #21）
    forge_enabled: int = 1             # 矿石锻造入口开关（默认开）
    forge_max_dura_cap: int = 65000    # durabilityMax 硬封顶
    forge_rates: dict = field(default_factory=dict)   # 五档成功率(%)
    forge_gains: dict = field(default_factory=dict)   # 五档增量(%)
    forge_seed: int = 0                # >0 固定掷点（仅供 E2E 复现）

    upgrade_log_enabled: int = 1
    upgrade_log_dir: Path = PROJECT_ROOT / "data" / "upgrade-logs"
    # PK 点衰减间隔（毫秒）。原版 ObjBase.pas:7719 是 2 分钟/点（黄名 200 分钟、
    # 红名 400 分钟清白），用户 2026-11-22 认为偏长，主动偏离改默认 15 秒/点。
    # 设回 120000 即恢复原版行为。
    pk_decay_interval_ms: int = 15_000
    # 在线托管满包行为：0=继续打怪、停止拾取（新默认）；1=回城停机（旧行为）。
    autopilot_bag_full_stop: int = 0
    # 动态 DC 线系数覆盖：{preset: {base, hp_ref/hpFactor, ...}}，空=用代码默认。
    autopilot_dc_tuning: dict = field(default_factory=dict)
    autopilot_unbind: int = 1          # 在线托管缺药时自动拆药水捆
    autopilot_taoist_support: int = 1  # 道士自动召唤骷髅 / 幽灵盾 / 神圣战甲（在线+离线）
    autopilot_rescue: int = 1          # 在线托管自动解困总开关
    autopilot_escape_scroll: int = 1   # 零进展时允许用随机/逃脱卷脱身
    # ---- 周末双倍活动 ----
    weekend_enabled: int = 1
    weekend_exp_rate: float = 2.0
    weekend_drop_rate: float = 2.0
    weekend_days: tuple[int, ...] = (6, 7)
    weekend_start_hour: float = 0.0
    weekend_end_hour: float = 24.0
    weekend_force: int = 0
    # ---- 法定节假日双倍经验 ----
    holiday_enabled: int = 1
    holiday_exp_rate: float = 2.0
    holiday_force: int = 0
    holiday_dates: str = ""
    # ---- 精英怪 ----
    elite_rate: float = 0.05
    elite_hp_mult: float = 2.0
    elite_dc_mult: float = 1.5
    elite_exp_mult: float = 3.0
    elite_drop_mult: float = 5.0
    # ---- mod 系统（pyserver/mods.py）：空集 = 与没有 mod 时完全一致 ----
    mods_root: Path = PROJECT_ROOT / "mods"
    mods: ModSet | None = None

    @property
    def mud2_dir(self) -> Path:
        return self.gamedata_root / "mud2" / "DB"

    @property
    def envir_dir(self) -> Path:
        return self.gamedata_root / "Mir200" / "Envir"

    @property
    def map_dir(self) -> Path:
        return self.gamedata_root / "Mir200" / "Map"

    @property
    def website_prefix(self) -> str:
        """数据库静态站点固定挂在 ``/site``（与游戏客户端共用端口）。"""
        return "/site"

    @property
    def website_redirect_enabled(self) -> bool:
        """配置了跳转地址时，``/site`` 请求 302 到该地址；空串则本地静态服务。"""
        return bool(self.website_redirect.strip())

    @property
    def notice_file(self) -> Path:
        return self.gamedata_root / "Mir200" / "Notice" / "Notice.txt"

    def describe(self) -> str:
        return (
            f"port={self.port} db={self.db_file} tick={self.tick_ms}ms\n"
            f"  web       = {self.web_root}\n"
            f"  gamedata  = {self.gamedata_root}\n"
            f"  resources = {self.resources_root}\n"
            f"  mods      = {self.mods_root} ({len(self.mods.mods) if self.mods else 0} enabled)\n"
            f"  website   = {self.website_root}\n"
            f"  site jump = {self.website_redirect or '(本地静态服务)'}"
        )


def _resolve(root: Path, value: str) -> Path:
    p = Path(value)
    if p.is_absolute():
        return p
    cwd = (Path.cwd() / p).resolve()
    if cwd.exists():
        return cwd
    alt = (root / p).resolve()
    return alt if alt.exists() else cwd


def load(config_path: str | Path | None = None, **overrides) -> ServerConfig:
    """加载配置。``overrides`` 的键：port/host/db/web/resources/gamedata/root/config。

    优先级：函数参数 > 环境变量 > properties > 内置默认值。
    """
    root = Path(overrides.get("root") or os.environ.get(_ENV_KEYS["root"]) or PROJECT_ROOT).resolve()
    cfg_file = Path(
        config_path
        or overrides.get("config")
        or os.environ.get("JOOTM2_CONFIG")
        or (root / "config" / "server.properties")
    )
    raw = dict(DEFAULTS)
    if cfg_file.is_file():
        for line in cfg_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith(("#", ";")) or "=" not in line:
                continue
            key, value = line.split("=", 1)
            raw[key.strip()] = value.strip()

    def val(prop: str, env_key: str | None, over_key: str | None, default: str = "") -> str:
        if over_key and overrides.get(over_key) is not None:
            return str(overrides[over_key])
        if env_key and os.environ.get(env_key):
            return os.environ[env_key]
        return raw.get(prop, default)

    def as_int(prop: str, env_key: str | None, over_key: str | None, default: int) -> int:
        try:
            return int(val(prop, env_key, over_key, str(default)))
        except ValueError:
            return default

    def as_float(prop: str, env_key: str | None, over_key: str | None, default: float) -> float:
        try:
            return float(val(prop, env_key, over_key, str(default)))
        except ValueError:
            return default

    def _maps(prop: str, default: str) -> tuple[str, ...]:
        raw = val(prop, None, None, default).strip()
        return tuple(m.strip() for m in raw.split(",") if m.strip())

    def _dc_tuning() -> dict:
        """autopilot.dcTuning：JSON 对象，坏配置直接忽略（不拖垮服务器启动）。"""
        raw = val("autopilot.dcTuning", None, None, "").strip()
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def _json_rates(prop: str, minimum: float) -> dict[str, float]:
        """按地图 JSON 倍率的公共解析：坏项忽略，上限 20 防误配把双核机器打爆。"""
        raw = val(prop, None, None, "{}").strip()
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except ValueError:
            return {}
        if not isinstance(data, dict):
            return {}
        out: dict[str, float] = {}
        for map_id, rate in data.items():
            key = str(map_id).strip().lower()
            if not key or isinstance(rate, bool):
                continue
            try:
                r = float(rate)
            except (TypeError, ValueError):
                continue
            if minimum <= r <= 20:
                out[key] = r
        return out

    def _spawn_rates() -> dict[str, float]:
        """world.spawnRates：数量倍率，如 ``{"D022": 3}``。"""
        return _json_rates("world.spawnRates", 0)

    def _spawn_speed_rates() -> dict[str, float]:
        """world.spawnSpeedRates：速度倍率，>1 刷得更快（间隔÷倍率）。"""
        return _json_rates("world.spawnSpeedRates", 0.01)

    def _weekday_tuple(prop: str, default: str) -> tuple[int, ...]:
        out: list[int] = []
        for part in _maps(prop, default):
            try:
                day = int(part)
            except ValueError:
                continue
            if 1 <= day <= 7 and day not in out:
                out.append(day)
        return tuple(out) or (6, 7)

    mods_root = _resolve(root, val("mods.root", None, "mods", "mods"))
    return ServerConfig(
        root=root,
        mods_root=mods_root,
        mods=ModSet.load(mods_root),
        host=val("server.host", _ENV_KEYS["host"], "host", "0.0.0.0"),
        port=as_int("server.port", _ENV_KEYS["port"], "port", 8080),
        db_file=_resolve(root, val("db.file", _ENV_KEYS["db"], "db", "data/jootm2.db")),
        tick_ms=max(10, as_int("game.tickMs", None, "tick_ms", 100)),
        save_period_sec=as_int("game.savePeriodSec", None, None, 30),
        web_root=_resolve(root, val("web.root", _ENV_KEYS["web"], "web", "frontend")),
        resources_root=_resolve(root, val("resources.root", _ENV_KEYS["resources"], "resources", "resources")),
        resources_prefix=val("resources.prefix", None, None, "/resources"),
        website_root=_resolve(root, val("website.root", _ENV_KEYS["website"], "website", "data/website")),
        website_redirect=val("website.redirect", _ENV_KEYS["website_redirect"],
                             "website_redirect", "https://list.notmmao.com/mir2-wiki/").strip(),
        gamedata_root=_resolve(root, val("gamedata.root", _ENV_KEYS["gamedata"], "gamedata", "gamedata")),
        world_width=as_int("world.width", None, None, 200),
        world_height=as_int("world.height", None, None, 200),
        player_spawn_x=as_int("world.playerSpawnX", None, None, 100),
        player_spawn_y=as_int("world.playerSpawnY", None, None, 100),
        world_spawn_rates=_spawn_rates(),
        world_spawn_speed_rates=_spawn_speed_rates(),
        backlog=as_int("server.backlog", None, None, 256),
        afk_min_level=as_int("afk.minLevel", None, None, 15),
        afk_excluded_maps=_maps("afk.excludedMaps", "0"),
        afk_per_map_limit=as_int("afk.perMapLimit", None, None, 10),
        afk_max_agents=as_int("afk.maxAgents", None, None, 10),
        afk_daily_minutes=as_int("afk.dailyMinutes", None, None, 360),
        afk_exp_rate=max(0.0, as_float("afk.expRate", None, None, 0.7)),
        afk_loot_sight_cut=min(1.0, max(0.0, as_float("afk.lootSightCut", None, None, 0.5))),
        afk_death_stop=as_int("afk.deathStop", None, None, 3),
        afk_stall_relogin_enabled=max(0, as_int("afk.stallRelogin", None, None, 1)),
        afk_stall_ms=max(1000, as_int("afk.stallMs", None, None, 420_000)),
        afk_stall_relogin_minutes=max(1, as_int("afk.stallReloginMinutes", None, None, 15)),
        afk_stall_relogin_max=max(0, as_int("afk.stallReloginMax", None, None, 10)),
        afk_stall_travel_grace=max(0, as_int("afk.stallTravelGrace", None, None, 3)),
        afk_claim_minutes=as_int("afk.claimMinutes", None, None, 240),
        afk_claim_per_day=as_int("afk.claimPerDay", None, None, 1),
        afk_pool_cap_minutes=as_int("afk.poolCapMinutes", None, None, 720),
        afk_newbie_minutes=as_int("afk.newbieMinutes", None, None, 240),
        afk_restart_bonus_minutes=as_int("afk.restartBonusMinutes", None, None, 60),
        afk_supply_enabled=max(0, as_int("afk.supplyEnabled", None, None, 1)),
        afk_supply_town_map=(val("afk.supplyTownMap", None, None, "0").strip() or "0"),
        afk_supply_max_fails=max(0, as_int("afk.supplyMaxFails", None, None, 5)),
        afk_gold_per_day=as_int("afk.goldPerDay", None, None, 5000),
        afk_supply_repair=max(0, as_int("afk.supplyRepair", None, None, 1)),
        afk_supply_unbind=max(0, as_int("afk.supplyUnbind", None, None, 1)),
        afk_supply_amulet=max(0, as_int("afk.supplyAmulet", None, None, 1)),
        afk_supply_amulet_keep=max(0, as_int("afk.supplyAmuletKeep", None, None, 6)),
        afk_log_enabled=max(0, as_int("afk.logEnabled", None, None, 1)),
        afk_log_dir=_resolve(root, val("afk.logDir", None, None, "data/afk-logs")),
        afk_log_sample_minutes=max(0, as_int("afk.logSampleMinutes", None, None, 1)),
        afk_dash_enabled=max(0, as_int("afk.dashEnabled", None, None, 1)),
        afk_dash_vip_enabled=max(0, as_int("afk.dashVipEnabled", None, None, 0)),
        afk_dash_min_level=max(1, as_int("afk.dashMinLevel", None, None, 30)),
        afk_dash_maps=_maps("afk.dashMaps",
                            "D401:比奇矿区,D001:半兽古墓一层,D011:天然洞穴一层,"
                            "D711:石墓一层,D022:沃玛寺庙一层,D501:祖玛寺庙一层,"
                            "D601:虫洞一层"),
        afk_dash_events_limit=max(10, as_int("afk.dashEventsLimit", None, None, 80)),
        ops_log_enabled=max(0, as_int("ops.logEnabled", None, None, 1)),
        ops_log_dir=_resolve(root, val("ops.logDir", None, None, "data/ops-logs")),
        ops_gm_log_enabled=max(0, as_int("ops.gmLogEnabled", None, None, 1)),
        ops_drop_log_enabled=max(0, as_int("ops.dropLogEnabled", None, None, 1)),
        ops_stock_log_enabled=max(0, as_int("ops.stockLogEnabled", None, None, 1)),
        ops_npc_log_enabled=max(0, as_int("ops.npcLogEnabled", None, None, 1)),
        ops_exchange_log_enabled=max(0, as_int("ops.exchangeLogEnabled", None, None, 1)),
        exchange_max_slots=max(1, as_int("exchange.maxSlots", None, None, 10)),
        ops_forge_log_enabled=max(0, as_int("ops.forgeLogEnabled", None, None, 1)),
        forge_enabled=max(0, as_int("forge.enabled", None, None, 1)),
        forge_max_dura_cap=max(1, as_int("forge.maxDuraCap", None, None, 65000)),
        forge_rates={tier: min(100, max(0, as_int(
            "forge.rate." + tier, None, None, default)))
            for tier, default in (("copper", 20), ("iron", 35), ("silver", 50),
                                  ("gold", 70), ("blackiron", 100))},
        forge_gains={tier: max(0, as_int("forge.gain." + tier, None, None, default))
            for tier, default in (("copper", 3), ("iron", 3), ("silver", 4),
                                  ("gold", 5), ("blackiron", 5))},
        forge_seed=max(0, as_int("forge.seed", None, None, 0)),
        upgrade_log_enabled=max(0, as_int("upgrade.logEnabled", None, None, 1)),
        upgrade_log_dir=_resolve(root, val("upgrade.logDir", None, None,
                                           "data/upgrade-logs")),
        pk_decay_interval_ms=max(1, as_int("pk.decayIntervalSec", None, None, 15)) * 1000,
        autopilot_bag_full_stop=as_int("autopilot.bagFullStop", None, None, 0),
        autopilot_dc_tuning=_dc_tuning(),
        autopilot_unbind=max(0, as_int("autopilot.unbind", None, None, 1)),
        autopilot_taoist_support=max(0, as_int("autopilot.taoistSupport", None, None, 1)),
        autopilot_rescue=max(0, as_int("autopilot.rescue", None, None, 1)),
        autopilot_escape_scroll=max(0, as_int("autopilot.escapeScroll", None, None, 1)),
        weekend_enabled=max(0, as_int("weekend.enabled", None, None, 1)),
        weekend_exp_rate=max(0.0, as_float("weekend.expRate", None, None, 2.0)),
        weekend_drop_rate=max(0.0, as_float("weekend.dropRate", None, None, 2.0)),
        weekend_days=_weekday_tuple("weekend.days", "6,7"),
        weekend_start_hour=as_float("weekend.startHour", None, None, 0.0),
        weekend_end_hour=as_float("weekend.endHour", None, None, 24.0),
        weekend_force=max(0, as_int("weekend.force", None, None, 0)),
        holiday_enabled=max(0, as_int("holiday.enabled", None, None, 1)),
        holiday_exp_rate=max(0.0, as_float("holiday.expRate", None, None, 2.0)),
        holiday_force=max(0, as_int("holiday.force", None, None, 0)),
        holiday_dates=val("holiday.dates", None, None, "").strip(),
        elite_rate=max(0.0, as_float("elite.rate", None, None, 0.05)),
        elite_hp_mult=max(0.0, as_float("elite.hpMult", None, None, 2.0)),
        elite_dc_mult=max(0.0, as_float("elite.dcMult", None, None, 1.5)),
        elite_exp_mult=max(0.0, as_float("elite.expMult", None, None, 3.0)),
        elite_drop_mult=max(0.0, as_float("elite.dropMult", None, None, 5.0)),
    )
