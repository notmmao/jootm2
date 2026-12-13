"""SQLite 持久层：与 Java 侧共用同一个库文件、同一套表结构与密码哈希。

- 表定义逐条对齐 ``Database.initSchema()``（含旧库 ALTER 容错）。
- 密码 ``SHA-256(salt + password)`` 小写 hex，与 ``DbUtil.hashPassword`` 等价，
  因此 Java 建的老账号可以直接在 Python 服务端登录，反之亦可。
- 模板表里的 ``data`` 列是 Gson JSON，读写都经 :mod:`pyserver.templates`。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from .templates import (
    ItemTemplate, MagicTemplate, MonsterTemplate,
    dumps, item_from_csv, magic_from_csv, monster_from_csv, num, read_csv_rows,
)
from .mods import ModSet, layered_csv

CHAR_COLUMNS = (
    "id, account_id, name, sex, hair, job, level, exp, map_name, x, y, dir, "
    "hp, mp, gold, home_map, home_x, home_y, items, storage, skills, quick_slots, created_at"
)

# ---- 旧线性 HP/MP 公式（2026-11-27 等级曲线修正前的口径，仅迁移回填用）----
# 与 world.py 旧常量一致；db 层不能 import world（world → db 单向依赖）。
_OLD_BASE_HP, _OLD_BASE_MP = (26, 16, 18), (12, 20, 16)
_OLD_HP_GROWTH, _OLD_MP_GROWTH = 3, 2


def _old_max_hp(job: int, level: int) -> int:
    return _OLD_BASE_HP[job] + (level - 1) * _OLD_HP_GROWTH


def _old_max_mp(job: int, level: int) -> int:
    return _OLD_BASE_MP[job] + (level - 1) * _OLD_MP_GROWTH


def _new_max_hp(job: int, level: int) -> int:
    """原版 RecalcLevelAbilitys（ObjBase.pas:140711）三职业 HP 二次曲线。"""
    if job == 0:
        return 14 + round((level / 4 + 4.5 + level / 20) * level)
    if job == 1:
        return 14 + round((level / 15 + 1.8) * level)
    return 14 + round((level / 6 + 2.5) * level)


def _new_max_mp(job: int, level: int) -> int:
    if job == 0:
        return 11 + round(level * 3.5)
    if job == 1:
        return 13 + round((level / 5 + 2) * 2.2 * level)
    return 13 + round((level / 8) * 2.2 * level)

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS accounts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL,
        salt TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        last_login INTEGER)""",
    """CREATE TABLE IF NOT EXISTS characters (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_id INTEGER NOT NULL,
        name TEXT NOT NULL UNIQUE,
        sex INTEGER NOT NULL DEFAULT 0,
        hair INTEGER NOT NULL DEFAULT 0,
        job INTEGER NOT NULL DEFAULT 0,
        level INTEGER NOT NULL DEFAULT 1,
        exp INTEGER NOT NULL DEFAULT 0,
        map_name TEXT NOT NULL DEFAULT 'default',
        x INTEGER NOT NULL DEFAULT 0,
        y INTEGER NOT NULL DEFAULT 0,
        dir INTEGER NOT NULL DEFAULT 0,
        hp INTEGER NOT NULL DEFAULT 0,
        mp INTEGER NOT NULL DEFAULT 0,
        gold INTEGER NOT NULL DEFAULT 0,
        home_map TEXT NOT NULL DEFAULT 'default',
        home_x INTEGER NOT NULL DEFAULT 0,
        home_y INTEGER NOT NULL DEFAULT 0,
        items TEXT NOT NULL DEFAULT '[]',
        storage TEXT NOT NULL DEFAULT '[]',
        skills TEXT NOT NULL DEFAULT '[]',
        quick_slots TEXT NOT NULL DEFAULT '[]',
        created_at INTEGER NOT NULL,
        FOREIGN KEY (account_id) REFERENCES accounts(id))""",
    "CREATE TABLE IF NOT EXISTS std_items (idx INTEGER PRIMARY KEY, data TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS monsters (name TEXT PRIMARY KEY, data TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS magics (mag_id INTEGER PRIMARY KEY, data TEXT NOT NULL)",
    # 一次性数据迁移的版本标记（幂等回填用）。
    "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    # 任务变量（NPC 脚本 SET/CHECK [n]）。独立于 characters 表：Java 侧共用
    # characters 表结构，绝不往里加列；这张表只由 Python 端读写。
    "CREATE TABLE IF NOT EXISTS character_quests ("
    "character_id INTEGER PRIMARY KEY, params TEXT NOT NULL DEFAULT '{}', "
    "FOREIGN KEY (character_id) REFERENCES characters(id) ON DELETE CASCADE)",
    # PK 恶意值（原版 PlayerKillingPoint）。独立于 characters 表：Java 侧共用
    # characters 结构，绝不往里加列；这张表只由 Python 端读写。
    "CREATE TABLE IF NOT EXISTS character_pk ("
    "character_id INTEGER PRIMARY KEY, pk_point INTEGER NOT NULL DEFAULT 0, "
    "FOREIGN KEY (character_id) REFERENCES characters(id) ON DELETE CASCADE)",
    # 武器升级（祈炼）：原版 UpgradingList 落盘（SaveUpgradeItemList），
    # 一条记录 = 一个角色的在炼武器 + 取回时刻 + 材料折算结果；BodyLuck
    # （原版 TCreature.BodyLuck，影响升级成功率）也随角色存这里。
    # characters 表结构与 Java 共用，绝不往里加列。
    "CREATE TABLE IF NOT EXISTS character_upgrade ("
    "character_id INTEGER PRIMARY KEY, body_luck REAL NOT NULL DEFAULT 0, "
    "item TEXT NOT NULL DEFAULT '', ready_at INTEGER NOT NULL DEFAULT 0, "
    "materials TEXT NOT NULL DEFAULT '{}', "
    "FOREIGN KEY (character_id) REFERENCES characters(id) ON DELETE CASCADE)",
    # 离线修炼余额与领取记账（docs/OFFLINE-AFK-PLAN.md §3.6）。独立于 characters
    # 表（同上，Java 共用结构不加列）；余额/每日限领都走这张表，NPC 脚本的
    # [n] 标记重登归零（db.py 已知坑），不能用于限领。
    "CREATE TABLE IF NOT EXISTS character_afk ("
    "character_id INTEGER PRIMARY KEY, balance INTEGER NOT NULL DEFAULT 0, "
    "claim_date TEXT NOT NULL DEFAULT '', claim_count INTEGER NOT NULL DEFAULT 0, "
    "used_date TEXT NOT NULL DEFAULT '', used_minutes INTEGER NOT NULL DEFAULT 0, "
    "gold_claim_date TEXT NOT NULL DEFAULT '', "
    "FOREIGN KEY (character_id) REFERENCES characters(id) ON DELETE CASCADE)",
    # 离线修炼会话：运行中每 60s 刷新 remaining_minutes，服务端重启按它续挂
    # （§3.2 重启补偿）；一角色同时最多一条 active 会话。
    "CREATE TABLE IF NOT EXISTS afk_sessions ("
    "character_id INTEGER PRIMARY KEY, map_name TEXT NOT NULL, x INTEGER NOT NULL, "
    "y INTEGER NOT NULL, preset TEXT NOT NULL, planned_minutes INTEGER NOT NULL, "
    "remaining_minutes INTEGER NOT NULL, deaths INTEGER NOT NULL DEFAULT 0, "
    "started_at INTEGER NOT NULL, restart_bonus INTEGER NOT NULL DEFAULT 0, "
    "status TEXT NOT NULL DEFAULT 'running')",
    # 离线修炼报告：停机/结算时写入，玩家下次登录时下发并标记已读。
    "CREATE TABLE IF NOT EXISTS afk_reports ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, character_id INTEGER NOT NULL, "
    "started_at INTEGER NOT NULL, ended_at INTEGER NOT NULL, minutes INTEGER NOT NULL, "
    "exp_gained INTEGER NOT NULL DEFAULT 0, kills INTEGER NOT NULL DEFAULT 0, "
    "gold_delta INTEGER NOT NULL DEFAULT 0, deaths INTEGER NOT NULL DEFAULT 0, "
    "reason TEXT NOT NULL DEFAULT '', notice TEXT NOT NULL DEFAULT '', "
    "delivered INTEGER NOT NULL DEFAULT 0)",
    # 股票模拟盘（docs/STOCK-TRADE-PLAN-20261212.md）：股币账本/持仓分批(T+1)/
    # 成交流水/兑换流水。characters 表结构仍与 Java 共用，只加独立表。
    "CREATE TABLE IF NOT EXISTS stock_accounts ("
    "character_id INTEGER PRIMARY KEY, cash INTEGER NOT NULL DEFAULT 10000, "
    "FOREIGN KEY (character_id) REFERENCES characters(id) ON DELETE CASCADE)",
    "CREATE TABLE IF NOT EXISTS stock_positions ("
    "character_id INTEGER NOT NULL, code TEXT NOT NULL, buy_trade_date TEXT NOT NULL, "
    "qty INTEGER NOT NULL DEFAULT 0, price REAL NOT NULL DEFAULT 0, "
    "PRIMARY KEY(character_id,code,buy_trade_date))",
    "CREATE TABLE IF NOT EXISTS stock_trades ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, character_id INTEGER NOT NULL, "
    "trade_date TEXT NOT NULL, ts INTEGER NOT NULL, code TEXT NOT NULL, "
    "name TEXT NOT NULL, side TEXT NOT NULL, qty INTEGER NOT NULL, "
    "price REAL NOT NULL, cash_delta INTEGER NOT NULL, pnl INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE IF NOT EXISTS stock_exchanges ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, character_id INTEGER NOT NULL, "
    "ts INTEGER NOT NULL, amount INTEGER NOT NULL, gold INTEGER NOT NULL, "
    "trade_date TEXT NOT NULL, direction TEXT NOT NULL DEFAULT 'out')",
    # 自选列表（2026-12-13 全市场改版）：不再是固定 5 只白名单，
    # 自选之外任意沪深京 A 股代码加自选后即可买卖。
    "CREATE TABLE IF NOT EXISTS stock_watchlist ("
    "character_id INTEGER NOT NULL, code TEXT NOT NULL, name TEXT NOT NULL, "
    "added_at INTEGER NOT NULL, PRIMARY KEY(character_id, code))",
    # 离线交易所（docs/EXCHANGE-PLAN-20261213.md §四）：上架件 UserItem JSON
    # 存独立表，不碰 characters 表结构（该表与 Java 共用）。
    "CREATE TABLE IF NOT EXISTS exchange_listings ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "seller_cid INTEGER NOT NULL, seller_name TEXT NOT NULL, "
    "item_blob TEXT NOT NULL, item_index INTEGER NOT NULL, "
    "price INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'on', "
    "listed_at INTEGER NOT NULL, sold_at INTEGER, buyer_cid INTEGER, "
    "buyer_name TEXT, fee INTEGER, credited INTEGER)",
    "CREATE INDEX IF NOT EXISTS idx_exch_status ON exchange_listings(status)",
    # 账号级上架上限 override（结构预留，空=用 config exchange.maxSlots；
    # 后续 VIP 单独配，本次不做 VIP UI）。
    "CREATE TABLE IF NOT EXISTS dash_accounts ("
    "account_id INTEGER PRIMARY KEY, exchange_max_slots INTEGER)",
)


@dataclass(frozen=True, slots=True)
class Account:
    id: int
    username: str
    password_hash: str
    salt: str
    created_at: int
    last_login: int


def new_salt() -> str:
    return secrets.token_hex(16)


def hash_password(salt: str, password: str) -> str:
    return hashlib.sha256((salt + password).encode("utf-8")).hexdigest()


class Database:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self._init_schema()

    def _init_schema(self) -> None:
        with self.conn:
            for sql in _SCHEMA:
                self.conn.execute(sql)
        # 旧库补列（Java 侧同样用「尝试 ALTER + 忽略已存在」的方式迁移）
        for col in ("storage", "quick_slots"):
            try:
                self.conn.execute(
                    f"ALTER TABLE characters ADD COLUMN {col} TEXT NOT NULL DEFAULT '[]'"
                )
            except sqlite3.OperationalError:
                pass
        # character_afk.gold_claim_date：每日金币补助记账（2026-11-18 新增）
        try:
            self.conn.execute(
                "ALTER TABLE character_afk ADD COLUMN "
                "gold_claim_date TEXT NOT NULL DEFAULT ''")
        except sqlite3.OperationalError:
            pass
        # stock_exchanges.direction：股币↔游戏币双向划转记账列（2026-12-13 新增）
        try:
            self.conn.execute(
                "ALTER TABLE stock_exchanges ADD COLUMN "
                "direction TEXT NOT NULL DEFAULT 'out'")
        except sqlite3.OperationalError:
            pass
        # 存量股票账户本金一次性补足：旧初始 10000 → 新初始 1000000
        self._migrate_stock_capital()

    _STOCK_CAPITAL_KEY = "stock_capital_1000000_2026_12_13"
    _STOCK_OLD_INITIAL = 10000
    _STOCK_NEW_INITIAL = 1000000

    def _migrate_stock_capital(self) -> None:
        """把改版前已开户的股票账户本金从 1 万补到 100 万（一次性、幂等）。

        新账户由 ``StockService._ensure`` 直接按新本金开户，不走这里；这里只
        处理「改版前就存在」的行，统一补 (新-旧) 的差额，保持所有老玩家相对
        增量一致。meta 表做版本标记，重复启动不再叠加。
        """
        if self.scalar("SELECT COUNT(*) FROM meta WHERE key=?", (self._STOCK_CAPITAL_KEY,)):
            return
        delta = self._STOCK_NEW_INITIAL - self._STOCK_OLD_INITIAL
        n = self.scalar("SELECT COUNT(*) FROM stock_accounts")
        # 无条件打标记：否则新库首迁时 0 行未标记，改版后新开的账户会在
        # 下次重启被误补差额。
        with self.conn:
            if n:
                self.conn.execute("UPDATE stock_accounts SET cash = cash + ?", (delta,))
                print(f"[db] stock capital migration: topped {n} accounts by {delta}")
            self.conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                (self._STOCK_CAPITAL_KEY, str(delta)))

    def close(self) -> None:
        self.conn.close()

    def scalar(self, sql: str, args: tuple = ()) -> int:
        row = self.conn.execute(sql, args).fetchone()
        return int(row[0]) if row else 0

    # ------------------------------------------------------------ 模板导入

    def seed_game_data(self, mud2_dir: Path, mods: ModSet | None = None) -> None:
        """模板三表（std_items/monsters/magics）**每次启动都从 gamedata CSV 重灌**。

        CSV 是唯一事实源，表只是它的镜像：改 CSV → 重启即生效，不再出现
        「旧库把新值压住」的问题（HANDOFF §73 修炼点、§79 商品数值都踩过）。
        只重建模板表，`accounts/characters` 等玩家数据绝不影响。
        CSV 缺失或读取失败：保留现有表；表也为空才落内置 defaults（冒烟场景）。
        传 ``mods`` 时各 mod 的同名 CSV 行追加在本体之后（同主键行覆盖本体）。
        """
        if self._import_csv(mud2_dir, mods):
            self._migrate_char_level_hp()
            return
        if self.scalar("SELECT COUNT(*) FROM std_items") == 0:
            self._seed_defaults()

    _LVL_HP_MIGRATE_KEY = "char_level_hp_2026_11_27"

    def _migrate_char_level_hp(self) -> None:
        """一次性回填存量角色 HP/MP（等级曲线修正 2026-11-27）。

        旧公式 ``base + (level-1)*3`` 存的 HP 远低于原版二次曲线
        （40级战士 143 vs 674）。这里把每个角色的存档 HP/MP **按新旧
        上限比例等比放大**再钳到新上限——满血角色迁完仍满血，残血角色
        保留血量比例（与原版登录钳制语义一致，不白送满血）。
        幂等：meta 表做版本标记，只在首次启动时执行。
        """
        if self.scalar("SELECT COUNT(*) FROM meta WHERE key=?", (self._LVL_HP_MIGRATE_KEY,)):
            return
        rows = self.conn.execute(
            "SELECT id, job, level, hp, mp FROM characters").fetchall()
        n = 0
        with self.conn:
            for r in rows:
                job, lv = int(r["job"]) if r["job"] in (0, 1, 2) else 0, int(r["level"])
                old_max_hp = _old_max_hp(job, lv)
                old_max_mp = _old_max_mp(job, lv)
                new_max_hp = _new_max_hp(job, lv)
                new_max_mp = _new_max_mp(job, lv)
                if old_max_hp <= 0 or old_max_mp <= 0:
                    continue
                hp = min(new_max_hp, max(0, int(r["hp"])) * new_max_hp // old_max_hp)
                mp = min(new_max_mp, max(0, int(r["mp"])) * new_max_mp // old_max_mp)
                if (hp, mp) != (int(r["hp"]), int(r["mp"])):
                    self.conn.execute("UPDATE characters SET hp=?, mp=? WHERE id=?",
                                      (hp, mp, r["id"]))
                    n += 1
            self.conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                              (self._LVL_HP_MIGRATE_KEY, str(int(time.time() * 1000))))
        if n:
            print(f"[db] level-hp curve migration: {n} characters rescaled "
                  f"(base+(lv-1)*3 -> original quadratic curve)")

    def _import_csv(self, mud2_dir: Path, mods: ModSet | None = None) -> bool:
        try:
            def rows(name: str) -> list[list[str]]:
                base = mud2_dir / name
                return layered_csv(base, mods.db_layers(base)) if mods else read_csv_rows(base)

            items = rows("StdItems.csv")
            monsters = rows("Monster.csv")
            magics = rows("Magic.csv")
            # 我本沉默私服内容剥离（config/content_policy.json，默认可关）
            from .content_filter import ContentPolicy, filter_csv_rows
            policy = ContentPolicy.load(Path(__file__).resolve().parent.parent)
            n_items, n_mons = len(items), len(monsters)
            items = filter_csv_rows(policy, "item", items)
            monsters = filter_csv_rows(policy, "monster", monsters)
            if n_items != len(items) or n_mons != len(monsters):
                print(f"[db] content policy: -items={n_items - len(items)} "
                      f"-monsters={n_mons - len(monsters)}")
            if not items:
                return False
            with self.conn:
                self.conn.execute("DELETE FROM std_items")
                self.conn.execute("DELETE FROM monsters")
                self.conn.execute("DELETE FROM magics")
                for row in items:
                    t = item_from_csv(row)
                    self.conn.execute(
                        "INSERT OR REPLACE INTO std_items (idx, data) VALUES (?, ?)",
                        (num(row[0]), dumps(t.to_storage())),
                    )
                for row in monsters:
                    self.conn.execute(
                        "INSERT OR REPLACE INTO monsters (name, data) VALUES (?, ?)",
                        (row[0], dumps(monster_from_csv(row).to_storage())),
                    )
                for row in magics:
                    # Magic.csv 里 GM 变体与正式技能 ID 重复：保留先出现的正式技能。
                    self.conn.execute(
                        "INSERT OR IGNORE INTO magics (mag_id, data) VALUES (?, ?)",
                        (row[0], dumps(magic_from_csv(row).to_storage())),
                    )
            print(f"[db] imported CSV: items={len(items)}, monsters={len(monsters)}, "
                  f"magics={len(magics)}")
            return True
        except (OSError, ValueError, sqlite3.Error) as e:
            print(f"[db] failed to import CSV tables: {e}")
            return False

    def _seed_defaults(self) -> None:
        """CSV 缺失时的最小可玩模板，与 ``DbUtil`` 的默认值一致。"""
        defaults = [
            (0, dict(name="木剑", stdMode=5, shape=1, weight=6, looks=117,
                     duraMax=3000, dcMin=2, dcMax=5, price=100, needLevel=1)),
            (1, dict(name="布衣", stdMode=10, shape=1, weight=8,
                     duraMax=3000, acMin=2, acMax=2, macMax=1, price=50, needLevel=1)),
            (2, dict(name="金创药(小)", stdMode=0, looks=81, duraMax=1, hpAdd=30, price=20)),
            (3, dict(name="魔法药(小)", stdMode=0, looks=82, duraMax=1, mpAdd=20, price=20)),
        ]
        mons = [
            dict(name="鸡", race=80, appr=46, level=1, exp=10, hp=8, dc=1, maxDc=2,
                 speed=3, hit=5, walkSpeed=800, attackSpeed=1000),
            dict(name="鹿", race=52, appr=24, level=2, exp=20, hp=15, ac=1, dc=1, maxDc=3,
                 speed=3, hit=5, walkSpeed=700, attackSpeed=1000),
            dict(name="稻草人", race=80, appr=20, level=3, exp=40, hp=30, dc=2, maxDc=5,
                 speed=3, hit=6, walkSpeed=800, attackSpeed=1200),
        ]
        with self.conn:
            for idx, fields in defaults:
                self.conn.execute("INSERT OR REPLACE INTO std_items VALUES (?, ?)",
                                  (idx, dumps(ItemTemplate(index=idx, **fields).to_storage())))
            for m in mons:
                self.conn.execute("INSERT OR REPLACE INTO monsters VALUES (?, ?)",
                                  (m["name"], dumps(MonsterTemplate(**m).to_storage())))
        print("[db] seeded fallback templates (CSV not found)")

    def load_item_templates(self) -> dict[int, ItemTemplate]:
        out: dict[int, ItemTemplate] = {}
        for row in self.conn.execute("SELECT idx, data FROM std_items ORDER BY idx"):
            t = ItemTemplate.from_storage(json.loads(row["data"]))
            t.index = int(row["idx"])
            out[t.index] = t
        return out

    def load_monster_templates(self) -> dict[str, MonsterTemplate]:
        return {
            row["name"]: MonsterTemplate.from_storage(json.loads(row["data"]))
            for row in self.conn.execute("SELECT name, data FROM monsters")
        }

    def load_magic_templates(self) -> dict[int, MagicTemplate]:
        return {
            int(row["mag_id"]): MagicTemplate.from_storage(json.loads(row["data"]))
            for row in self.conn.execute("SELECT mag_id, data FROM magics ORDER BY mag_id")
        }

    # ------------------------------------------------------------ 账号

    def find_account(self, username: str) -> Account | None:
        row = self.conn.execute(
            "SELECT id, username, password_hash, salt, created_at, last_login "
            "FROM accounts WHERE username = ?", (username,)
        ).fetchone()
        return Account(*row) if row else None

    def account_by_id(self, account_id: int) -> Account | None:
        """按 id 查账号（token 免密登录用）。"""
        row = self.conn.execute(
            "SELECT id, username, password_hash, salt, created_at, last_login "
            "FROM accounts WHERE id = ?", (account_id,)
        ).fetchone()
        return Account(*row) if row else None

    def register(self, username: str, password: str) -> Account | None:
        if self.find_account(username) is not None:
            return None
        salt, now = new_salt(), int(time.time() * 1000)
        digest = hash_password(salt, password)
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO accounts (username, password_hash, salt, created_at, last_login) "
                "VALUES (?, ?, ?, ?, ?)",
                (username, digest, salt, now, now),
            )
        return Account(int(cur.lastrowid), username, digest, salt, now, now)

    def authenticate(self, username: str, password: str) -> Account | None:
        a = self.find_account(username)
        if a is None or not hmac.compare_digest(hash_password(a.salt, password), a.password_hash):
            return None
        with self.conn:
            self.conn.execute("UPDATE accounts SET last_login = ? WHERE id = ?",
                              (int(time.time() * 1000), a.id))
        return a

    # ------------------------------------------------------------ 角色

    @staticmethod
    def _char(row: sqlite3.Row) -> dict:
        d = dict(row)
        for key in ("items", "storage", "quick_slots"):
            try:
                d[key] = json.loads(d.get(key) or "[]")
            except (ValueError, TypeError):
                d[key] = []
        return d

    def list_characters(self, account_id: int) -> list[dict]:
        return [self._char(r) for r in self.conn.execute(
            f"SELECT {CHAR_COLUMNS} FROM characters WHERE account_id = ? ORDER BY id",
            (account_id,))]

    def all_characters(self) -> list[dict]:
        """全量角色（GM 卡死扫描用）。只取判定所需的轻量列，避免反序列化背包。"""
        cols = "id, name, map_name, x, y, home_map, home_x, home_y"
        return [dict(r) for r in self.conn.execute(
            f"SELECT {cols} FROM characters ORDER BY id")]

    def find_character(self, name: str) -> dict | None:
        row = self.conn.execute(
            f"SELECT {CHAR_COLUMNS} FROM characters WHERE name = ?", (name,)
        ).fetchone()
        return self._char(row) if row else None

    def find_character_by_id(self, character_id: int) -> dict | None:
        row = self.conn.execute(
            f"SELECT {CHAR_COLUMNS} FROM characters WHERE id = ?", (character_id,)
        ).fetchone()
        return self._char(row) if row else None

    def name_exists(self, name: str) -> bool:
        return self.scalar("SELECT COUNT(*) FROM characters WHERE name = ?", (name,)) > 0

    def insert_character(self, c: dict) -> int:
        cols = ("account_id, name, sex, hair, job, level, exp, map_name, x, y, dir, "
                "hp, mp, gold, home_map, home_x, home_y, items, storage, skills, "
                "quick_slots, created_at")
        values = (
            c["account_id"], c["name"], c["sex"], c["hair"], c["job"], c["level"],
            c["exp"], c["map_name"], c["x"], c["y"], c["dir"], c["hp"], c["mp"],
            c["gold"], c["home_map"], c["home_x"], c["home_y"],
            dumps(c["items"]), dumps(c["storage"]), c["skills"],
            dumps(c["quick_slots"]), c["created_at"],
        )
        with self.conn:
            cur = self.conn.execute(
                f"INSERT INTO characters ({cols}) VALUES ({','.join('?' * len(values))})", values
            )
        return int(cur.lastrowid)

    def update_character(self, c: dict) -> None:
        cols = ("sex=?, hair=?, job=?, level=?, exp=?, map_name=?, x=?, y=?, dir=?, "
                "hp=?, mp=?, gold=?, home_map=?, home_x=?, home_y=?, items=?, storage=?, "
                "skills=?, quick_slots=?")
        values = (
            c["sex"], c["hair"], c["job"], c["level"], c["exp"], c["map_name"],
            c["x"], c["y"], c["dir"], c["hp"], c["mp"], c["gold"], c["home_map"],
            c["home_x"], c["home_y"], dumps(c["items"]), dumps(c["storage"]),
            c["skills"], dumps(c["quick_slots"]), c["id"],
        )
        with self.conn:
            self.conn.execute(f"UPDATE characters SET {cols} WHERE id = ?", values)

    def relocate_character(self, character_id: int, map_name: str, x: int, y: int) -> bool:
        """只更新角色位置三字段（GM 解卡用），返回是否命中一行。

        刻意不复用 :meth:`update_character`：那会把整行 items/storage/skills
        等一起写回，若角色此刻正由另一条连接（Java 端/在线 tick）改动，
        会被这份陈旧快照覆盖。解卡只需挪位置，只碰 map_name/x/y。
        """
        with self.conn:
            cur = self.conn.execute(
                "UPDATE characters SET map_name = ?, x = ?, y = ? WHERE id = ?",
                (map_name, x, y, character_id),
            )
        return cur.rowcount > 0

    def delete_character(self, account_id: int, name: str) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM characters WHERE account_id = ? AND name = ?",
                              (account_id, name))

    # ------------------------------------------------------------ 任务变量
    # NPC 脚本的 SET/CHECK [n]（原版 QuestParams）必须跨登录持久：否则领过
    # 一次性奖励的角色重登后 [n] 归零，奖励可无限领（玛法领路人 5000 金币）。

    def load_quest_params(self, character_id: int) -> dict[int, int]:
        row = self.conn.execute(
            "SELECT params FROM character_quests WHERE character_id = ?",
            (character_id,),
        ).fetchone()
        if not row:
            return {}
        try:
            raw = json.loads(row["params"])
            return {int(k): int(v) for k, v in raw.items()}
        except (ValueError, TypeError, AttributeError):
            return {}

    def save_quest_params(self, character_id: int, params: dict[int, int]) -> None:
        payload = json.dumps({str(k): int(v) for k, v in params.items()},
                             sort_keys=True, separators=(",", ":"))
        with self.conn:
            self.conn.execute(
                "INSERT INTO character_quests(character_id, params) VALUES(?, ?) "
                "ON CONFLICT(character_id) DO UPDATE SET params=excluded.params",
                (character_id, payload),
            )

    def load_pk_point(self, character_id: int) -> int:
        row = self.conn.execute(
            "SELECT pk_point FROM character_pk WHERE character_id = ?",
            (character_id,),
        ).fetchone()
        return int(row["pk_point"]) if row else 0

    def save_pk_point(self, character_id: int, pk_point: int) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO character_pk(character_id, pk_point) VALUES(?, ?) "
                "ON CONFLICT(character_id) DO UPDATE SET pk_point=excluded.pk_point",
                (character_id, int(pk_point)),
            )

    def load_upgrade(self, character_id: int) -> dict:
        """读取在炼武器与 BodyLuck；无记录时返回全零缺省。"""
        row = self.conn.execute(
            "SELECT body_luck, item, ready_at, materials FROM character_upgrade "
            "WHERE character_id = ?", (character_id,),
        ).fetchone()
        if row is None:
            return {"bodyLuck": 0.0, "item": None, "readyAt": 0, "materials": {}}
        try:
            item = json.loads(row["item"] or "null")
        except (ValueError, TypeError):
            item = None
        try:
            mats = json.loads(row["materials"] or "{}")
        except (ValueError, TypeError):
            mats = {}
        return {"bodyLuck": float(row["body_luck"] or 0),
                "item": item if isinstance(item, dict) else None,
                "readyAt": int(row["ready_at"] or 0),
                "materials": mats if isinstance(mats, dict) else {}}

    def save_upgrade(self, character_id: int, body_luck: float,
                     item: dict | None, ready_at: int, materials: dict) -> None:
        """整行覆盖：取回后 item 为 None，队列随之清空。"""
        with self.conn:
            self.conn.execute(
                "INSERT INTO character_upgrade(character_id, body_luck, item, "
                "ready_at, materials) VALUES(?, ?, ?, ?, ?) "
                "ON CONFLICT(character_id) DO UPDATE SET body_luck=excluded.body_luck, "
                "item=excluded.item, ready_at=excluded.ready_at, "
                "materials=excluded.materials",
                (character_id, float(body_luck), dumps(item) if item else "",
                 int(ready_at), dumps(materials)),
            )

    # ------------------------------------------------------------ 离线修炼
    # 余额/领取/每日用量走独立表 character_afk（characters 表结构 Java 共用，
    # 不能加列；NPC 脚本 [n] 标记重登归零也不能用于限领）。

    def ensure_afk_row(self, character_id: int, gift_minutes: int = 0) -> None:
        """建角/首次使用时补一行；gift_minutes>0 时新号直接入余额。"""
        with self.conn:
            self.conn.execute(
                "INSERT INTO character_afk(character_id, balance) VALUES(?, ?) "
                "ON CONFLICT(character_id) DO NOTHING",
                (character_id, max(0, int(gift_minutes))),
            )

    def get_afk(self, character_id: int) -> dict:
        row = self.conn.execute(
            "SELECT balance, claim_date, claim_count, used_date, used_minutes, "
            "gold_claim_date FROM character_afk WHERE character_id = ?",
            (character_id,)
        ).fetchone()
        if row is None:
            return {"balance": 0, "claim_date": "", "claim_count": 0,
                    "used_date": "", "used_minutes": 0, "gold_claim_date": ""}
        return {"balance": int(row["balance"]),
                "claim_date": row["claim_date"], "claim_count": int(row["claim_count"]),
                "used_date": row["used_date"],
                "used_minutes": int(row["used_minutes"]),
                "gold_claim_date": row["gold_claim_date"]}

    def save_afk(self, character_id: int, balance: int, claim_date: str,
                 claim_count: int, used_date: str, used_minutes: int,
                 gold_claim_date: str = "") -> None:
        """gold_claim_date 传空串 = 保留库里的旧值（只有 claim_gold 会写真日期），
        避免 claim_gift/grant/记账等既有调用方把金币领取日期误清。"""
        with self.conn:
            self.conn.execute(
                "INSERT INTO character_afk(character_id, balance, claim_date, "
                "claim_count, used_date, used_minutes, gold_claim_date) "
                "VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(character_id) DO UPDATE SET balance=excluded.balance, "
                "claim_date=excluded.claim_date, claim_count=excluded.claim_count, "
                "used_date=excluded.used_date, used_minutes=excluded.used_minutes, "
                "gold_claim_date=COALESCE(NULLIF(excluded.gold_claim_date, ''), "
                "character_afk.gold_claim_date)",
                (character_id, max(0, int(balance)), claim_date, int(claim_count),
                 used_date, max(0, int(used_minutes)), gold_claim_date),
            )

    def start_afk_session(self, character_id: int, map_name: str, x: int, y: int,
                          preset: str, planned_minutes: int) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO afk_sessions(character_id, map_name, x, y, preset, "
                "planned_minutes, remaining_minutes, deaths, started_at, "
                "restart_bonus, status) VALUES(?,?,?,?,?,?,?,0,?,0,'running') "
                "ON CONFLICT(character_id) DO UPDATE SET map_name=excluded.map_name, "
                "x=excluded.x, y=excluded.y, preset=excluded.preset, "
                "planned_minutes=excluded.planned_minutes, "
                "remaining_minutes=excluded.remaining_minutes, deaths=0, "
                "started_at=excluded.started_at, restart_bonus=0, status='running'",
                (character_id, map_name, x, y, preset, int(planned_minutes),
                 int(planned_minutes), int(time.time() * 1000)),
            )

    def update_afk_remaining(self, character_id: int, remaining: int,
                             deaths: int, bonus: int = 0) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE afk_sessions SET remaining_minutes=?, deaths=?, "
                "restart_bonus=? WHERE character_id=? AND status='running'",
                (max(0, int(remaining)), int(deaths), int(bonus), character_id),
            )

    def settle_afk_session(self, character_id: int, status: str = "done") -> dict | None:
        """结算会话：置状态并返回该行（供退回余额/写报告）。"""
        row = self.conn.execute(
            "SELECT * FROM afk_sessions WHERE character_id=? AND status='running'",
            (character_id,)).fetchone()
        if row is None:
            return None
        with self.conn:
            self.conn.execute(
                "UPDATE afk_sessions SET status=? WHERE character_id=?",
                (status, character_id))
        return dict(row)

    def running_afk_sessions(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM afk_sessions WHERE status='running'")]

    def insert_afk_report(self, character_id: int, started_at: int, ended_at: int,
                          minutes: int, exp_gained: int, kills: int, gold_delta: int,
                          deaths: int, reason: str, notice: str = "") -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO afk_reports(character_id, started_at, ended_at, minutes, "
                "exp_gained, kills, gold_delta, deaths, reason, notice, delivered) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,0)",
                (character_id, int(started_at), int(ended_at), int(minutes),
                 int(exp_gained), int(kills), int(gold_delta), int(deaths),
                 reason, notice),
            )

    def latest_afk_report(self, character_id: int) -> dict | None:
        """最近一条修炼报告（挂机后台离线展示用，不动 delivered 标记）。"""
        row = self.conn.execute(
            "SELECT * FROM afk_reports WHERE character_id=? "
            "ORDER BY id DESC LIMIT 1", (character_id,)).fetchone()
        return dict(row) if row else None

    def pending_afk_reports(self, character_id: int) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM afk_reports WHERE character_id=? AND delivered=0 "
            "ORDER BY id", (character_id,)).fetchall()
        return [dict(r) for r in rows]

    def mark_afk_reports_delivered(self, character_id: int) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE afk_reports SET delivered=1 WHERE character_id=? AND delivered=0",
                (character_id,))


    def max_item_make_index(self) -> int:
        top = 0
        for row in self.conn.execute("SELECT items, storage FROM characters"):
            for raw in (row["items"], row["storage"]):
                try:
                    for it in json.loads(raw or "[]"):
                        top = max(top, int(it.get("makeIndex", 0)))
                except (ValueError, TypeError):
                    continue
        return top
