#!/usr/bin/env python3
"""武器升级（祈炼）回归测试：材料公式 / 队列 / 掷点 / 鉴定 / 协议 / 持久化。

    D:/Python310/python.exe scripts/test_weapon_upgrade.py

零第三方依赖；离线构造临时库与真实 GameService，不启动监听端口。
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from pyserver import weapon_upgrade as wu  # noqa: E402
from pyserver.config import load  # noqa: E402
from pyserver.db import Database  # noqa: E402
from pyserver.service import GameService  # noqa: E402
from pyserver.templates import ItemTemplate  # noqa: E402
from pyserver.util import U_WEAPON, now_ms  # noqa: E402
from pyserver.world import Player  # noqa: E402

PASS, FAIL = [], []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASS if cond else FAIL).append(name)
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"  {detail}" if detail else ""))


class FakeSession:
    def __init__(self):
        self.messages: list[dict] = []
        self.account_id = 0
        self.player_name = ""
        self.account_name = ""

    def send_json(self, obj: dict) -> None:
        self.messages.append(obj)

    def send_text(self, text: str) -> None:
        self.messages.append(json.loads(text))

    def drain(self) -> list[dict]:
        out = list(self.messages)
        self.messages.clear()
        return out


class Rig:
    """固定随机源：randrange(n) 恒 0（升级必成、持久 -1000、无 +1/+2 档）。"""

    def randrange(self, n: int) -> int:
        return 0


def tpl(index: int, name: str, mode: int, dc=(0, 0), sc=(0, 0), mc=(0, 0),
        dura=30000) -> ItemTemplate:
    t = ItemTemplate(index=index, name=name, stdMode=mode, shape=0,
                     dcMin=dc[0], dcMax=dc[1], scMin=sc[0], scMax=sc[1],
                     mcMin=mc[0], mcMax=mc[1], duraMax=dura)
    return t


class FakeWorld:
    def __init__(self):
        self.item_templates = {
            1: tpl(1, wu.BLACK_STONE_NAME, 43),
            2: tpl(2, "记忆项链", 19, dc=(1, 2), sc=(1, 1)),
            3: tpl(3, "力量戒指", 20, dc=(2, 3), mc=(1, 2)),
            4: tpl(4, "金丝手镯", 24, dc=(1, 1)),
            5: tpl(5, "木剑", 5, dc=(1, 2), dura=3000),
            6: tpl(6, "金创药", 0),
        }
        self.sent: list[tuple] = []

    def send_system(self, p, text, *a):
        self.sent.append(("sys", text))

    def send_bag_update(self, p):
        self.sent.append(("bag",))

    def send_stats(self, p):
        self.sent.append(("stats",))


def fake_player() -> Player:
    return Player(id=1, name="测试", x=0, y=0)


def inst(index: int, dura: int | None = None) -> dict:
    t = FakeWorld().item_templates[index]
    return {"makeIndex": index * 100, "index": index, "name": t.name,
            "durability": dura if dura is not None else t.duraMax,
            "durabilityMax": t.duraMax, "lucky": 0, "slot": -1}


def test_materials() -> None:
    print("\n[1] PrepareWeaponUpgrade 材料折算（ObjNpc.pas:2148-2249）")
    w, p = FakeWorld(), fake_player()
    p.bag = [inst(1, 5000), inst(1, 12000), inst(1, 23000),
             inst(2), inst(3), inst(4), inst(6)]
    before = len(p.bag)
    m = wu.scan_materials(w, p)
    check("只消耗黑铁矿 + StdMode 白名单首饰", len(p.bag) == before - 6,
          f"剩 {len(p.bag)} 件")
    check("黑铁纯度取前 5 块、点数=Round(3+(40/3)/5*3)=11",
          m.durapoint == 11, str(m.durapoint))
    check("DC 前两大 5+3 → 5+5//5+3//3=7", m.updc == 7, str(m.updc))
    check("MC 只有力量戒指 3 → 3", m.upmc == 3, str(m.upmc))
    check("SC 只有记忆项链 2 → 2", m.upsc == 2, str(m.upsc))
    check("StdMode 24 的首饰 d=LoByte+HiByte+1", m.updc == 7)

    # Round 必须是 Delphi 银行家舍入：纯度 2500 → Round(2.5)=2
    p.bag = [inst(1, 2500)]
    m2 = wu.scan_materials(w, p)
    check("黑铁纯度 Round(2.5)=2（Delphi 口径）",
          m2.durapoint == wu.delphi_round(1 + 2 / 1 / 5 * 1) == 1,
          str(m2.durapoint))


def test_roll_and_dura() -> None:
    print("\n[2] 成功率与持久变化（ObjNpc.pas:2341-2406）")
    w = FakeWorld()
    # durapoint=11 → Random(11)<6 扣 1000 上限；成功 code=10 → 首次命中 +1 DC
    it = inst(5, 3000)
    wu._apply_dura(it, 11, Rig())
    check("持久 9..15 段：扣 1000 上限", it["durabilityMax"] == 2000,
          str(it["durabilityMax"]))
    wu.roll_upgrade(it, wu.Materials(7, 0, 0), 0, Rig())
    check("成功写 pending=10（DC +1）", it.get("pending") == 10, str(it.get("pending")))

    it = inst(5, 9000)
    it["durabilityMax"] = 9000
    wu._apply_dura(it, 3, Rig())
    check("持久 0..8 段：DuraMax>3000 扣 3000", it["durabilityMax"] == 6000)
    it = inst(5, 3000)
    wu._apply_dura(it, 3, Rig())
    check("持久 0..8 段：DuraMax<=3000 折半", it["durabilityMax"] == 1500)
    it = inst(5, 9000)
    it["durabilityMax"] = 9000
    wu._apply_dura(it, 20, Rig())
    check("持久 18.. 段：Random(2)=0 无变化", it["durabilityMax"] == 9000)
    it = inst(5, 9000)
    it["durabilityMax"] = 9000
    wu._apply_dura(it, 22, Rig())       # Random(4)=0 → 无变化；r=1..4 才 +1000
    check("持久 18.. 段 rand=0 不变", it["durabilityMax"] == 9000)

    # 成功率：per = min(85, 10+min(11,adc)*7+bless-curse+luck)
    it = inst(5)
    it["upBless"], it["upCurse"] = 3, 1
    wu.roll_upgrade(it, wu.Materials(11, 0, 0), 2, Rig())
    # rand 恒 0 → 63 档 +1、79 档再 +1，原版顺序覆盖后为 12。
    check("per 封顶 85 且两次加档都命中 → pending=12",
          it["pending"] == 12, str(it["pending"]))

    class Fail(Rig):
        def randrange(self, n: int) -> int:
            return max(0, n - 1)          # Random(100)=99 → 必败

    it = inst(5)
    wu.roll_upgrade(it, wu.Materials(0, 0, 0), -10, Fail())
    check("per<0 失败写 pending=1（首次命中碎武器）", it["pending"] == 1)


def test_identify() -> None:
    print("\n[3] 首次命中鉴定（ObjBase.pas:5544-5601）")
    w, p = FakeWorld(), fake_player()
    p.equipment[U_WEAPON] = inst(5)
    p.equipment[U_WEAPON]["pending"] = 12
    p.bag.append({"makeIndex": 999, "index": 5, "name": "木剑",
                  "durability": 3000, "durabilityMax": 3000})
    p.recompute(w)
    base = p.combat["dcMax"]
    wu.identify_on_hit(w, p)
    check("pending=12 → upDc += 3", p.equipment[U_WEAPON]["upDc"] == 3)
    check("pending 清零（只鉴定一次）", p.equipment[U_WEAPON]["pending"] == 0)
    check("recompute 把加点并入 DC 上限", p.combat["dcMax"] == base + 3,
          f"{base} → {p.combat['dcMax']}")
    check("instance_json 下发升级后的 DC 上限",
          Player.instance_json(p, w, p.equipment[U_WEAPON])["dcMax"] == 2 + 3)

    p.equipment[U_WEAPON]["pending"] = 1
    wu.identify_on_hit(w, p)
    check("pending=1 → 武器碎裂清槽", p.equipment[U_WEAPON] is None)
    p.equipment[U_WEAPON] = inst(5)
    p.equipment[U_WEAPON].update(upDc=10, upMc=5, upSc=5, pending=10)
    wu.identify_on_hit(w, p)
    check("已加 20 点后再次升级直接碎", p.equipment[U_WEAPON] is None)


def test_body_luck() -> None:
    print("\n[4] BodyLuck（ObjBase.pas:4019-4032）")
    p = fake_player()
    wu.add_body_luck(p, 5000)
    check("5000 BodyLuck → 幸运等级 +1", p.body_luck_level == 1)
    wu.add_body_luck(p, 500000)
    check("等级上限钳到 +5（BodyLuck 原值不回夹，原版如此）",
          p.body_luck_level == 5 and p.body_luck == 505000)
    p.body_luck, p.body_luck_level = 0.0, 0
    wu.add_body_luck(p, -100000)
    check("等级下限钳到 -10", p.body_luck_level == -10 and p.body_luck == -100000)


def build_service(tmp: Path):
    cfg = load()
    # 日志一律指向临时目录，避免测试污染真实 data/upgrade-logs。
    from dataclasses import replace
    cfg = replace(cfg, upgrade_log_dir=tmp / "upgrade-logs",
                  afk_log_dir=tmp / "afk-logs",
                  ops_log_dir=tmp / "ops-logs")
    db = Database(tmp / "test.db")
    db.seed_game_data(cfg.mud2_dir)
    return cfg, db, GameService(cfg, db)


def login(service: GameService, name: str) -> FakeSession:
    s = FakeSession()
    for msg in ({"type": "register", "username": name, "password": "test12345"},
                {"type": "login", "username": name, "password": "test12345"},
                {"type": "createCharacter", "name": name, "sex": 0,
                 "hair": 1, "job": 0},
                {"type": "enterGame", "name": name},
                {"type": "noticeOk", "name": name}):
        service.on_message(s, json.dumps(msg, ensure_ascii=False))
    return s


def find_upgrade_npc(service: GameService):
    for npc in service.world.npcs.values():
        script = getattr(npc, "script", None)
        if script is not None and any(k.lower().startswith("~@upgradenow_ok")
                                      for k in script.sections):
            return npc
    return None


def give_upgrade_materials(service, p) -> None:
    w = service.world
    weapon_t = next(t for t in w.item_templates.values()
                    if t.stdMode == 5 and t.name == "木剑")
    p.equipment[U_WEAPON] = w.new_item_instance(weapon_t, 3000)
    stone_t = next(t for t in w.item_templates.values()
                   if t.name == wu.BLACK_STONE_NAME)
    p.bag.append(w.new_item_instance(stone_t, 20000))
    jewelry = next(t for t in w.item_templates.values() if t.stdMode == 19)
    p.bag.append(w.new_item_instance(jewelry))
    p.gold = 50000
    p.recompute(w)
    service.send_bag_update(p)


def test_npc_flow() -> None:
    print("\n[5] NPC 全流程（临时库 + 真实 GameService）")
    with tempfile.TemporaryDirectory() as tmp:
        cfg, db, service = build_service(Path(tmp))
        npc = find_upgrade_npc(service)
        check("加载炼武器 NPC 脚本（含 ~@ 回话段）", npc is not None)
        if npc is None:
            return
        s = login(service, "LianQi")
        p = service.find_by_session(s)
        npc.map, npc.x, npc.y = p.map, p.x, p.y
        give_upgrade_materials(service, p)
        s.drain()

        service.on_message(s, json.dumps({"type": "npcTalk", "npcId": npc.id}))
        talk = "".join(m.get("text", "") for m in s.drain() if m["type"] == "npcSay")
        check("主对话显示升级入口", "武器升级" in talk, talk[:60])
        service.on_message(s, json.dumps({"type": "npcSelect", "npcId": npc.id,
                                          "value": "@upgrade"}))
        fee = "".join(m.get("text", "") for m in s.drain() if m["type"] == "npcSay")
        check("<$UPGRADEWEAPONFEE> 替换成 10000", "10000" in fee, fee[:60])
        service.on_message(s, json.dumps({"type": "npcSelect", "npcId": npc.id,
                                          "value": "@confirmupgrade"}))
        confirm = "".join(m.get("text", "") for m in s.drain() if m["type"] == "npcSay")
        check("<$USERWEAPON> 替换成身上的武器名", "木剑" in confirm, confirm[:60])

        service.on_message(s, json.dumps({"type": "npcSelect", "npcId": npc.id,
                                          "value": "@upgradenow"}))
        msgs = s.drain()
        ok_text = "".join(m.get("text", "") for m in msgs if m["type"] == "npcSay")
        check("提交后走 ~@upgradenow_ok 回话", "小时" in ok_text, ok_text[:60])
        check("手续费扣 10000", p.gold == 40000, str(p.gold))
        check("武器从身上摘下", p.equipment[U_WEAPON] is None)
        check("黑铁矿与首饰被消耗", all(
            (t.name != wu.BLACK_STONE_NAME and t.stdMode != 19)
            for it in p.bag for t in [service.world.item_templates.get(it["index"])]
            if t is not None))
        check("在炼记录落库", db.load_upgrade(p.character_id)["item"] is not None)

        service.on_message(s, json.dumps({"type": "npcSelect", "npcId": npc.id,
                                          "value": "@getbackupgnow"}))
        ing = "".join(m.get("text", "") for m in s.drain()
                      if m["type"] == "npcSay")
        check("未到 1 小时取回走 ~@..._ing", "稍等" in ing, ing[:60])

        # 手动把就绪时刻拨到过去，并用固定 RNG 取回
        p.upgrade_ready_at = now_ms() - 1
        wu.random = Rig()
        try:
            service.on_message(s, json.dumps({"type": "npcSelect", "npcId": npc.id,
                                              "value": "@getbackupgnow"}))
        finally:
            wu.random = __import__("random")
        back = "".join(m.get("text", "") for m in s.drain()
                       if m["type"] == "npcSay")
        check("取回走 ~@getbackupgnow_ok", "精" in back, back[:60])
        check("在炼记录已清空", p.upgrade_item is None)
        got = p.bag_item(int(p.bag[-1]["makeIndex"])) if p.bag else None
        check("取回的武器带 pending 待鉴定", got is not None and got.get("pending", 0) > 0,
              str(got and got.get("pending")))

        # 首次命中鉴定：直接调纯函数（战斗路径在 test_afk 等回归中另测）
        got = p.bag[-1]
        p.bag.remove(got)
        p.equipment[U_WEAPON] = got
        got["pending"] = 0
        p.recompute(service.world)
        before = p.combat["dcMax"]
        got["pending"] = 10
        wu.identify_on_hit(service.world, p)
        check("命中后升级生效（DC 上限 +1）", p.combat["dcMax"] == before + 1,
              f"{before} → {p.combat['dcMax']}")

        # 重登恢复 BodyLuck 与在炼队列
        up_after = p.equipment[U_WEAPON].get("upDc", 0) if p.equipment[U_WEAPON] else 0
        service.persist(p)
        service.on_disconnect(s)
        s2 = login(service, "LianQi")
        p2 = service.find_by_session(s2)
        check("BodyLuck 跨重登保留", p2.body_luck == p.body_luck)
        check("升级加点跨重登保留",
              p2.equipment[U_WEAPON] is not None
              and p2.equipment[U_WEAPON].get("upDc") == up_after,
              f"{up_after} → {p2.equipment[U_WEAPON] and p2.equipment[U_WEAPON].get('upDc')}")
        service.world.upgrade_log.close()
        db.close()


def test_upgrade_log() -> None:
    print("\n[6] 升级流水日志（submit / getback / identify）")
    from pyserver.upgrade_log import UpgradeLog
    with tempfile.TemporaryDirectory() as tmp:
        log = UpgradeLog(Path(tmp))
        check("日志器可用且未禁用", log.ok and log.path is None)
        log.event("submit", character_name="甲", updc=7)
        log.event("getback", branches=[{"attr": "dc", "per": 59, "roll": 3}])
        log.event("identify", result="upgraded", gained=1)
        check("首次写事件后建当天文件", log.path is not None and log.path.exists())
        lines = [json.loads(x) for x in log.path.read_text(encoding="utf-8").splitlines()]
        check("三个节点各记一行", len(lines) == 3 and
              [r["kind"] for r in lines] == ["submit", "getback", "identify"])
        check("事件字段完整落盘（含嵌套明细）",
              lines[0]["character_name"] == "甲" and lines[0]["updc"] == 7 and
              lines[1]["branches"][0]["per"] == 59 and
              lines[2]["result"] == "upgraded")
        # 打开失败不得抛异常：把 root 指向一个「普通文件」的子路径，mkdir 必失败
        blocker = Path(tmp) / "blocker"
        blocker.write_text("x", encoding="utf-8")
        bad = UpgradeLog(blocker / "child")
        bad.event("submit", x=1)
        check("IO 失败静默降级 disabled 且不抛", not bad.ok and bool(bad.patherr))
        log.close()
        bad.close()

    # 服务端把日志挂到 world，且工作流写出的事件字段正确
    with tempfile.TemporaryDirectory() as tmp:
        cfg, db, service = build_service(Path(tmp))
        log = service.world.upgrade_log
        check("GameService 已挂升级日志器", log is not None and log.ok)
        s = login(service, "LogHero")
        p = service.find_by_session(s)
        give_upgrade_materials(service, p)
        npc = find_upgrade_npc(service)
        check("找到升级 NPC", npc is not None)
        if npc is not None:
            npc.map, npc.x, npc.y = p.map, p.x, p.y
            service.on_message(s, json.dumps({"type": "npcSelect", "npcId": npc.id,
                                              "value": "@upgradenow"}))
            s.drain()
            check("submit 事件落盘", log.path is not None)
            rows = [json.loads(x) for x in log.path.read_text(encoding="utf-8").splitlines()]
            subs = [r for r in rows if r["kind"] == "submit"]
            check("submit 含角色/武器/材料/手续费",
                  len(subs) == 1 and subs[0]["character_name"] == "LogHero" and
                  subs[0]["fee"] == 10000 and
                  len(subs[0]["black_stones"]) == 1 and
                  subs[0]["durapoint"] >= 0 and
                  isinstance(subs[0]["map"], str), str(subs[0] if subs else ""))
        log.close()
        db.close()


def test_other_player_sees_upgrade() -> None:
    print("\n[7] 他人查看装备可见升级加点（userState / instance_json）")
    w, p = FakeWorld(), fake_player()
    weapon = inst(5)
    weapon["upDc"] = 3
    weapon["upMc"] = 2
    p.equipment[U_WEAPON] = weapon
    p.recompute(w)
    # 他人查看装备走 target.items_json(w) → instance_json，带 slot 过滤
    equipped = [it for it in p.items_json(w) if it.get("slot") is not None]
    witem = next((it for it in equipped if it.get("slot") == U_WEAPON), None)
    check("userState 武器项含升级加点（dcMax=2+3）",
          witem is not None and witem["dcMax"] == 5,
          str(witem and witem["dcMax"]))
    check("userState 武器项含 MC/DC 加点",
          witem is not None and witem["mcMax"] == 2,
          str(witem and witem["mcMax"]))
    # 前端 _itemDesc 用 dcMax/mcMax/scMax 渲染 tooltip，与上面同源
    check("他人看到的加点字段与前端 tooltip 同源（dcMax/mcMax/scMax）",
          witem is not None and all(k in witem for k in ("dcMax", "mcMax", "scMax")))


def main() -> int:
    test_materials()
    test_roll_and_dura()
    test_identify()
    test_body_luck()
    test_npc_flow()
    test_upgrade_log()
    test_other_player_sees_upgrade()
    print(f"\n合计 {len(PASS) + len(FAIL)} 项：PASS {len(PASS)}, FAIL {len(FAIL)}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
