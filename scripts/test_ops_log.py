#!/usr/bin/env python3
"""服务器运维日志专项回归（GM 操作 / 怪物掉落分开存储，2026-11-29）。

覆盖：
    1. OpsLog 单类别写 JSONL、按天切文件、批量 flush、异常降级不抛
    2. GM @命令（走 _say 与直接调 _gm_command 两条路径）都留一条审计
    3. 越权 @命令记 gm_denied
    4. GM 命令前后快照/改变字段/replies 正确
    5. 怪物掉落到 drop 目录，GM 记录在 gm 目录（互不混写）
    6. 挖肉产出记 butch 事件
    7. 总开关/分项开关关闭时不写文件

用法（务必用 3.10）：
    D:/Python310/python.exe scripts/test_ops_log.py
"""
from __future__ import annotations

import dataclasses
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver.config import load  # noqa: E402
from pyserver.db import Database  # noqa: E402
from pyserver.ops_log import OpsLog  # noqa: E402
from pyserver.service import GameService  # noqa: E402
from pyserver.world import Monster  # noqa: E402

PASS = FAIL = 0


def check(label: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {label}" + (f" · {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  FAIL  {label}" + (f" · {detail}" if detail else ""))


class FakeSession:
    def __init__(self, account="OpsTester"):
        self.messages: list[dict] = []
        self.account_id = 1
        self.account_name = account
        self.player_name = ""
        self.closed = False

    def send_json(self, obj: dict) -> None:
        self.messages.append(obj)

    def send_text(self, text: str) -> None:
        self.messages.append(json.loads(text))

    def close(self) -> None:
        self.closed = True


def login(srv, session, name, gm=False):
    msgs = [{"type": "register", "username": name, "password": "test12345"},
            {"type": "login", "username": name, "password": "test12345"},
            {"type": "createCharacter", "name": name, "sex": 0, "hair": 1, "job": 0},
            {"type": "enterGame", "name": name},
            {"type": "noticeOk", "name": name}]
    for m in msgs:
        srv.on_message(session, json.dumps(m, ensure_ascii=False))
    p = srv.find_by_session(session)
    assert p is not None, "登录链路失败"
    if gm:
        p.is_gm = True
    return p


def make_service(**overrides):
    overrides.setdefault("ops_log_dir", Path(tempfile.mkdtemp()) / "ops-logs")
    cfg = dataclasses.replace(load(), afk_log_dir=Path(tempfile.mkdtemp()) / "afk-logs",
                              **overrides)
    db_path = Path(tempfile.mkdtemp()) / "ops-test.db"
    db = Database(db_path)
    db.seed_game_data(cfg.mud2_dir)
    return cfg, db, GameService(cfg, db)


def lines(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def today_files(logdir: Path, category: str) -> list[Path]:
    d = logdir / category
    return sorted(d.glob("*.jsonl")) if d.is_dir() else []


def test_opslog_basic():
    print("\n[1] OpsLog 基础写入 / 批量 flush / 异常降级")
    root = Path(tempfile.mkdtemp())
    log = OpsLog(root, "gm", enabled=True)
    log.event("gm", cmd="移动", name="A")
    log.event("gm", cmd="金", name="B")
    f = today_files(root, "gm")[0]
    check("关键事件立即落盘（2 条）", len(lines(f)) == 2, str(f))
    check("首条字段完整", lines(f)[0]["cmd"] == "移动" and lines(f)[0]["name"] == "A")
    log.close()
    # 非关键事件攒缓冲后 flush
    log2 = OpsLog(root, "drop", enabled=True)
    for i in range(5):
        log2.event("drop", item=f"item{i}")
    check("非关键事件仍在缓冲（未建文件）", not today_files(root, "drop"))
    log2.flush()
    check("flush 后落盘 5 条", len(lines(today_files(root, "drop")[0])) == 5)
    log2.close()
    # 不可写路径 → 静默降级（用普通文件当 root，mkdir 必然失败；
    # Windows 下 /nonexistent 可能映射到当前盘根，不可靠）
    blocker = Path(tempfile.mkdtemp()) / "blocker"
    blocker.write_text("x", encoding="utf-8")
    bad = OpsLog(blocker, "gm", enabled=True)
    bad.event("gm", cmd="x")
    bad.flush()
    check("IO 失败不抛异常且禁用", not bad.ok and bool(bad.patherr), bad.patherr[:60])
    # 禁用时不建目录
    off = OpsLog(Path(tempfile.mkdtemp()) / "off", "gm", enabled=False)
    off.event("gm", cmd="x")
    off.close()
    check("enabled=False 不写文件", not today_files(off.root, "gm"))


def test_gm_log():
    print("\n[2] GM 命令两路径 + 越权 + 前后快照")
    cfg, db, srv = make_service()
    sess = FakeSession("gm-account")
    gm = login(srv, sess, "OpsGM", gm=True)
    sess.player_name = gm.name
    # 路径 A：WebSocket @命令（_say）
    srv.on_message(sess, json.dumps({"type": "say", "text": "@金 1234"},
                                    ensure_ascii=False))
    # 路径 B：直接调 _gm_command（测试/后台常见路径）
    srv._gm_command(gm, "等级 7")
    # 越权
    other = FakeSession("normal-account")
    p2 = login(srv, other, "OpsNormal")
    other.player_name = p2.name
    srv.on_message(other, json.dumps({"type": "say", "text": "@金 999"},
                                     ensure_ascii=False))
    rows = lines(today_files(cfg.ops_log_dir, "gm")[0])
    kinds = [r["kind"] for r in rows]
    check("两条 gm + 一条 gm_denied", kinds.count("gm") == 2 and
          kinds.count("gm_denied") == 1, str(kinds))
    gold_row = next(r for r in rows if r.get("cmd") == "金" and r.get("kind") == "gm")
    check("记账号/角色/命令原文", gold_row["account"] == "OpsGM" and
          gold_row["name"] == "OpsGM" and gold_row["command"] == "金 1234", str(gold_row))
    check("记前后金币变化", gold_row["changed"].get("gold") is not None and
          gold_row["changed"]["gold"][1] == gold_row["changed"]["gold"][0] + 1234,
          str(gold_row["changed"]))
    check("记命令回执文本", any("金币" in x for x in gold_row["replies"]),
          str(gold_row["replies"]))
    lv_row = next(r for r in rows if r.get("cmd") == "等级")
    check("等级命令前后快照", lv_row["changed"]["level"][1] == 7,
          str(lv_row["changed"]))
    deny = next(r for r in rows if r["kind"] == "gm_denied")
    check("越权记录含命令与角色", deny["name"] == "OpsNormal" and
          deny["command"] == "@金 999", str(deny))
    check("gm 目录无掉落记录", all(r["kind"].startswith("gm") for r in rows))


def test_drop_log():
    print("\n[3] 怪物掉落 / 挖肉分开存储")
    cfg, db, srv = make_service()
    sess = FakeSession()
    p = login(srv, sess, "DropTester")
    w = srv.world
    # 找一只有掉落表的怪模板，直接调 drop_loot 验证打点
    mon_name = next(iter(w.drop_tables), None)
    check("存在掉落表", mon_name is not None, str(mon_name))
    t = w.monster_templates.get(mon_name)
    check("掉落表怪物有模板", t is not None, str(mon_name))
    m = w._spawn_monster(p.map, t, p.x, p.y, respawn_interval_ms=-1)
    # 保证命中：直接把爆率表抬高（只影响本测试进程）
    # 不能 monkeypatch slots dataclass 实例属性（3.10 零参 super() 坑），
    # 用轻量 stub 整体替换，接口只有 hit/amount。
    import types
    w.drop_rates = types.SimpleNamespace(hit=lambda *a, **k: True,
                                         amount=lambda mon: 1.0)
    w.drop_loot(m, p)
    srv.world.drop_log.flush()   # 模拟 tick 兜底刷盘
    drop_files = today_files(cfg.ops_log_dir, "drop")
    check("掉落目录已建文件", bool(drop_files), str(drop_files))
    drop_rows = lines(drop_files[0]) if drop_files else []
    check("掉落写入 drop 目录", len(drop_rows) > 0, f"{len(drop_rows)} 行")
    if drop_rows:
        r = drop_rows[0]
        check("掉落字段完整", r["kind"] == "drop" and r["monster"] == mon_name and
              r["map"] == p.map.name and "groundId" in r and "chance" in r, str(r))
        check("掉落记录归属击杀者", r["owner"] == "DropTester" and
              r["ownerId"] == p.id, str(r))
    # 挖肉：roll_butch_loot 也记 butch
    w.roll_butch_loot(m, p)
    srv.world.drop_log.flush()
    drop_rows = lines(today_files(cfg.ops_log_dir, "drop")[0])
    check("挖肉产出记 butch", any(r["kind"] == "butch" for r in drop_rows),
          str([r["kind"] for r in drop_rows[-5:]]))
    check("gm 目录仍为空", not today_files(cfg.ops_log_dir, "gm"))


def test_switches():
    print("\n[4] 总开关 / 分项开关")
    cfg, db, srv = make_service(ops_log_enabled=0)
    s = FakeSession()
    gm = login(srv, s, "OffGM", gm=True)
    s.player_name = gm.name
    srv._gm_command(gm, "金 5")
    check("总开关关闭不写任何日志",
          not today_files(cfg.ops_log_dir, "gm") and not today_files(cfg.ops_log_dir, "drop"))
    check("关闭时 gm_log 不可用", not srv.gm_log.ok and not srv.world.drop_log.ok)

    cfg2, db2, srv2 = make_service(ops_gm_log_enabled=0)
    s2 = FakeSession()
    gm2 = login(srv2, s2, "NoGmLog", gm=True)
    s2.player_name = gm2.name
    srv2._gm_command(gm2, "金 5")
    check("GM 分项关闭不写 gm", not today_files(cfg2.ops_log_dir, "gm"))
    check("GM 关闭不影响 drop 开关", srv2.world.drop_log.ok)


def main():
    test_opslog_basic()
    test_gm_log()
    test_drop_log()
    test_switches()
    print("\n" + "=" * 60)
    print(f"结果：{PASS} PASS / {FAIL} FAIL")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
