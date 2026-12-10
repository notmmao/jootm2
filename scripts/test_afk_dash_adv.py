#!/usr/bin/env python3
"""挂机后台高级功能回归（docs/AFK-ADVANCED-PLAN.md，进程内、零第三方）。

覆盖：门禁（等级/VIP/总开关）→ 聚合视图（状态/定位/白名单/余额）→
免登录启动 remote_start → 重复启动拒绝 → 网页签到同池 → 事件流合并
（AFK JSONL，sample 噪声过滤）→ 后台中止结算。

用法（务必用 3.10）：
    D:/Python310/python.exe scripts/test_afk_dash_adv.py
"""
from __future__ import annotations

import json
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver.config import load  # noqa: E402
from pyserver.db import Database  # noqa: E402
from pyserver.service import GameService, _DashClaimProxy  # noqa: E402
from pyserver.afk import today  # noqa: E402
from pyserver.world import now_ms  # noqa: E402


class FakeSession:
    def __init__(self):
        self.messages: list[dict] = []
        self.account_id = 0
        self.account_name = ""
        self.player_name = ""

    def send_json(self, obj: dict) -> None:
        self.messages.append(obj)

    def send_text(self, text: str) -> None:
        self.messages.append(json.loads(text))

    def close(self) -> None:
        pass


def make_service(**over):
    cfg = load()
    log_dir = Path(tempfile.mkdtemp()) / "afk-logs"
    over.setdefault("afk_log_dir", log_dir)
    over.setdefault("afk_dash_min_level", 24)
    cfg = replace(cfg, **over)
    db_path = Path(tempfile.mkdtemp()) / "adv-dash-test.db"
    db = Database(db_path)
    db.seed_game_data(cfg.mud2_dir)
    return cfg, db, GameService(cfg, db), log_dir


def login(srv, name):
    s = FakeSession()
    for msg in ({"type": "register", "username": name, "password": "test12345"},
                {"type": "login", "username": name, "password": "test12345"},
                {"type": "createCharacter", "name": name, "sex": 0,
                 "hair": 1, "job": 0},
                {"type": "enterGame", "name": name},
                {"type": "noticeOk", "name": name}):
        srv.on_message(s, json.dumps(msg, ensure_ascii=False))
    p = srv.find_by_session(s)
    assert p is not None, "登录链路失败"
    return s, p


def main() -> int:
    results: list[tuple[str, bool, str]] = []

    def check(name, cond, detail=""):
        ok = bool(cond)
        results.append((name, ok, detail))
        print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))

    cfg, db, srv, log_dir = make_service()
    name = "AdvTester"
    s, p = login(srv, name)
    cid = p.character_id
    acc = db.account_by_id(p.account_id)
    dash = srv.afk_dash

    print("\n[1] 门禁：新号 1 级应被等级门槛拒（测试期默认 24）")
    v = dash.state(acc, cid)
    check("未达门槛 advOk=False", v.get("ok") and v.get("advOk") is False, str(v)[:160])
    check("拒绝原因写明等级要求", "24" in v.get("gate", ""), v.get("gate", ""))
    check("拒绝时不回位置/白名单（数据面收口）",
          "pos" not in v and "maps" not in v and "events" not in v)

    print("\n[2] 达标后：聚合视图全量")
    # 真下线（无计划 → persist + remove），模拟「人不在游戏里」
    srv.on_disconnect(s)
    check("角色已离场", srv.world.player(name) is None)
    with db.conn:
        db.conn.execute("UPDATE characters SET level = 32 WHERE id = ?", (cid,))
    v = dash.state(acc, cid)
    check("advOk=True", v.get("advOk") is True)
    check("白名单七图带名称", len(v.get("maps", [])) == 7
          and all(m.get("id") and m.get("title") for m in v["maps"]),
          str(v.get("maps"))[:160])
    ch = v.get("char", {})
    check("状态读自存档（source=db）", ch.get("source") == "db"
          and ch.get("level") == 32 and ch.get("online") is False, str(ch)[:160])
    check("HP/MP/EXP/金币齐全",
          all(k in ch for k in ("hp", "maxHp", "mp", "maxMp", "exp", "maxExp", "gold"))
          and ch["maxHp"] > 0, str(ch)[:120])
    pos = v.get("pos", {})
    check("定位含图号/标题/坐标", pos.get("map") and pos.get("title")
          and isinstance(pos.get("x"), int), str(pos)[:160])
    q = v.get("quota", {})
    check("余额=建号赠送 240", q.get("balance") == cfg.afk_newbie_minutes, str(q)[:160])
    check("今日可签到", q.get("claimable") is True)

    print("\n[3] 免登录启动（remote_start）")
    rec = next(c for c in db.list_characters(acc.id) if c["id"] == cid)
    okv, why = srv.afk.remote_start(rec, "D401", 30)
    check("启动成功", okv, why)
    p2 = srv.world.player(name)
    check("角色以离线代理进世界", p2 is not None and getattr(p2, "afk_offline", False))
    check("落在 D401", p2 is not None and p2.map.name == "D401",
          p2.map.name if p2 else "-")
    check("pilot 已挂上", p2 is not None and srv.afk._pilots.get(p2.id) is not None)
    check("余额预扣 30", db.get_afk(cid)["balance"] == 240 - 30,
          str(db.get_afk(cid)))
    okv2, why2 = srv.afk.remote_start(rec, "D401", 30)
    check("重复启动被拒", not okv2 and "在线" in why2, why2)
    v = dash.state(acc, cid)
    check("视图中 running 在跑", v.get("running") is not None
          and v["running"].get("remaining") == 30, str(v.get("running"))[:160])
    # 启动准备（用户 2026-12-10）：新号存档在比奇省，目标 D401 → 先触发回城准备
    check("不在目标图启动→进入准备态",
          bool(v["running"].get("supplyState")), str(v["running"])[:160])
    check("准备态锚点记的是目标图", "D401" in v["running"].get("status", ""),
          v["running"].get("status"))
    check("定位切到 D401 且带图尺寸", v["pos"]["map"] == "D401"
          and v["pos"]["width"] and v["pos"]["x"] < v["pos"]["width"],
          str(v["pos"])[:160])
    # 轮廓 + 怪物标注（用户 2026-12-10）
    check("定位带图上怪物点", "mons" in v["pos"]
          and all(len(m) == 2 and 0 <= m[0] <= 1000 and 0 <= m[1] <= 1000
                  for m in v["pos"]["mons"]), str(v["pos"].get("mons"))[:120])
    # 同图其他玩家标注（用户 2026-12-10「本地图其他玩家也要能标注」）：
    # 本角色是场上唯一玩家 → state 里 pals 应缺席（空不回传，省带宽）
    check("state 排除本角色（无其他玩家则不带 pals）",
          "pals" not in v["pos"], str(v["pos"])[:120])
    # 直接采集（换个 self_name）→ 应看到本角色代理且 afk 位=1
    gm401 = srv.world.maps.get("D401")
    pals = type(dash)._players(gm401, "别人")
    check("同图玩家可采集且带挂机代理位", len(pals) == 1 and pals[0][2] == 1
          and 0 <= pals[0][0] <= 1000 and 0 <= pals[0][1] <= 1000, str(pals))
    shp = dash.map_shape("D401")
    import base64 as _b64, zlib as _zl
    check("mapshape 结构完整", shp.get("ok") and shp["cols"] and shp["rows"]
          and shp["width"] == 200 and shp["height"] == 200
          and shp.get("enc") == "zlib", str({k: shp[k] for k in
          ("cols", "rows", "width", "height", "enc") if k in shp}))
    # 老手机内核无 DecompressionStream → raw 通道（2026-12-10 线上反馈）
    shp_raw = dash.map_shape("D401", raw=True)
    check("raw 通道结构一致且值域正确", shp_raw["ok"] and shp_raw["enc"] == "raw"
          and shp_raw["cols"] == shp["cols"] and shp_raw["rows"] == shp["rows"]
          and max(_b64.b64decode(shp_raw["cells"])) <= 100
          and len(_b64.b64decode(shp_raw["cells"])) == shp["cols"] * shp["rows"],
          str({k: shp_raw[k] for k in ("enc", "cols", "rows")}))
    import base64 as _b64, zlib as _zl
    raw = _zl.decompress(_b64.b64decode(shp["cells"]))
    check("cells 解压后 = cols*rows 且值域 0~100",
          len(raw) == shp["cols"] * shp["rows"] and max(raw) <= 100 and min(raw) >= 0,
          f"len={len(raw)} max={max(raw)}")
    check("轮廓有可走区域（矿区不该全墙）", sum(1 for b in raw if b > 0) > len(raw) * 0.2,
          f"{sum(1 for b in raw if b > 0)}/{len(raw)}")
    check("shape 二次调用命中缓存", dash.map_shape("D401")["cells"] == shp["cells"])

    print("\n[4] 网页签到（与游戏内同池同规则）")
    from pyserver.afk import claim_gift
    okc, whyc = claim_gift(srv.world, _DashClaimProxy(cid, name))
    check("签到领 240 分钟", okc and db.get_afk(cid)["balance"] == 210 + 240, whyc)
    okc2, whyc2 = claim_gift(srv.world, _DashClaimProxy(cid, name))
    check("当日重复签到被拒", not okc2 and "明天" in whyc2, whyc2)
    v = dash.state(acc, cid)
    check("视图余额同步", v["quota"]["balance"] == 450
          and v["quota"]["claimToday"] == 1, str(v["quota"])[:200])

    print("\n[5] 事件流（AFK 日志合并，过滤 sample 噪声）")
    # 手工补一条 sample + 一条 drop，验证过滤与归属
    day = today()
    with (log_dir / f"{day}_{name}.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"t": "2026-12-10 10:00:00", "kind": "sample",
                            "level": 32, "map": "D401"}) + "\n")
    drop_file = Path(cfg.ops_log_dir) / "drop" / f"{day}.jsonl"
    drop_file.parent.mkdir(parents=True, exist_ok=True)
    with drop_file.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"t": "2026-12-10 10:00:01", "kind": "drop",
                            "monster": "僵尸", "item": "金创药(中量)", "count": 1,
                            "gold": 0, "map": "D401", "owner": name,
                            "chance": "1/25", "boost": 1.0, "placed": True}) + "\n")
        f.write(json.dumps({"t": "2026-12-10 10:00:02", "kind": "drop",
                            "monster": "钉耙猫", "item": "金币", "gold": 40,
                            "map": "0", "owner": "OtherGuy", "placed": True}) + "\n")
    ev = dash.events(name, 80)
    kinds = [e["k"] for e in ev]
    check("含 session_start", "session_start" in kinds, str(kinds)[:160])
    check("sample 噪声被过滤", "sample" not in kinds)
    check("本人掉落并入", any(e["k"] == "drop" and e.get("item") == "金创药(中量)"
                          for e in ev), str(ev[:3])[:200])
    check("他人掉落不进流", not any(e.get("item") == "金币" and e["k"] == "drop"
                                for e in ev))
    check("时间倒序", ev == sorted(ev, key=lambda r: str(r.get("t", "")), reverse=True))
    check("drop 事件只留最小字段",
          all(set(e.keys()) <= {"t", "k", "map", "monster", "item", "gold",
                                "count", "elite"}
              for e in ev if e["k"] == "drop"))
    # 出售明细透传（用户 2026-12-10：「出售物品」要显示卖什么+多少钱）
    sell = type(dash)._shrink_afk({"kind": "item_sell", "t": "x", "item": "布衣(男)",
                                "income": 400, "npc": "屠夫", "gold": 900,
                                "chance": "noise"})
    check("item_sell 保留 item/income/npc",
          sell.get("item") == "布衣(男)" and sell.get("income") == 400
          and sell.get("npc") == "屠夫", str(sell))

    print("\n[6] 后台中止 → 结算退回余额")
    okv, why = srv.afk.dash_stop(srv.world.player(name), cid)
    check("中止成功", okv, why)
    check("角色退场", srv.world.player(name) is None)
    # 450（预扣30后210 + 签到240）+ 中止退回 30 = 480：分钟记账还没走过，
    # 全额退回，used_minutes=0。
    check("未用时长全额退回", db.get_afk(cid)["balance"] == 480
          and db.get_afk(cid)["used_minutes"] == 0, str(db.get_afk(cid)))
    v = dash.state(acc, cid)
    check("视图回到未在修炼", v["running"] is None and v["char"]["source"] == "db")

    print("\n[7] 白名单外地图不能远程启动（路由层校验的等价断言）")
    valid = {m["id"].upper() for m in dash.whitelist()}
    check("0（比奇省）不在白名单", "0" not in valid)
    check("D401 在白名单", "D401" in valid)

    db.conn.close()
    n = sum(1 for _, ok, _ in results if ok)
    f = sum(1 for _, ok, _ in results if not ok)
    print(f"\n结果: {n} passed, {f} failed")
    return 1 if f else 0


if __name__ == "__main__":
    sys.exit(main())
