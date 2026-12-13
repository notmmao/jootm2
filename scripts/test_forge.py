#!/usr/bin/env python3
"""矿石锻造单测（需求 #21，纯 stdlib，D:/Python310/python.exe）。

覆盖 docs/FORGE-PLAN-20261213.md §九：五档成功/失败路径、增量公式与封顶、
黑铁必成、先仓后包、批量原子回滚（含离线掉装）、穿戴件可锻、矿石不可锻、
非离线拒绝、审计每条含掷点值。临时库 / 日志放 data/tmp/，跑完自清。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver.config import load as load_config              # noqa: E402
from pyserver.db import Database                             # noqa: E402
from pyserver.forge import ForgeService, upgraded             # noqa: E402

P = F = 0


def check(name, cond, detail=""):
    global P, F
    ok = bool(cond)
    P, F = P + ok, F + (not ok)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f" · {detail}" if detail else ""))


def tpl(name, mode, dura=10):
    return SimpleNamespace(name=name, stdMode=mode, looks=10, durabilityMax=dura,
                           dcMin=1, dcMax=5, mcMin=0, mcMax=0, scMin=0,
                           scMax=0, acMin=0, acMax=0, macMin=0, macMax=0)


class StubWorld:
    def __init__(self):
        self.item_templates = {
            101: tpl("测试铁剑", 5),
            102: tpl("练习手镯", 26),
            900: tpl("铜矿", 43),
            901: tpl("铁矿", 43),
            902: tpl("银矿", 43),
            903: tpl("金矿", 43),
            904: tpl("黑铁矿石", 43),
            905: tpl("金创药", 0),
        }
        self.online_name = None

    def player(self, name):
        return object() if name == self.online_name else None

    def players(self):
        return [object()] if self.online_name else []


def make_service(db, log_dir, roll=0.0, world=None, **cfg):
    stub = SimpleNamespace()
    stub.db = db
    stub.world = world or StubWorld()
    stub.config = SimpleNamespace(
        ops_log_dir=log_dir, ops_log_enabled=1, ops_forge_log_enabled=1,
        forge_enabled=1, forge_max_dura_cap=65000,
        forge_rates={"copper": 20, "iron": 35, "silver": 50, "gold": 70,
                     "blackiron": 100},
        forge_gains={"copper": 3, "iron": 3, "silver": 4, "gold": 5,
                     "blackiron": 5},
        forge_seed=0,
    )
    for k, v in cfg.items():
        setattr(stub.config, k, v)
    stub.forge = ForgeService(stub, rng=lambda: roll)
    return stub


def new_char(db, name="锻造号", bag=None, storage=None):
    acc = db.register(name + "_acct", "pw")
    cid = db.insert_character({
        "account_id": acc.id, "name": name, "sex": 0, "hair": 1, "job": 0,
        "level": 40, "exp": 0, "map_name": "0", "x": 1, "y": 1, "dir": 0,
        "hp": 100, "mp": 100, "gold": 0, "home_map": "0", "home_x": 1,
        "home_y": 1, "items": bag or [], "storage": storage or [],
        "skills": "[]", "quick_slots": [], "created_at": int(time.time() * 1000)})
    return SimpleNamespace(id=acc.id), cid


def item(mi, index=101, slot=1, dura=50, dura_max=1000, **extra):
    d = {"makeIndex": mi, "index": index, "slot": slot,
         "durability": dura, "durabilityMax": dura_max}
    d.update(extra)
    return d


def char_items(db, cid):
    row = db.conn.execute("SELECT items,storage FROM characters WHERE id=?",
                          (cid,)).fetchone()
    return json.loads(row["items"]), json.loads(row["storage"])


def audit_lines(log_dir):
    base = log_dir / "forge"
    if not base.exists():
        return []
    return [json.loads(line) for p in base.glob("*.jsonl")
            for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


ORE_IDX = {"copper": 900, "iron": 901, "silver": 902, "gold": 903,
           "blackiron": 904}


def main():
    tmp = ROOT / "data" / "tmp" / ("jootm2_forge_" + str(int(time.time() * 1000)))
    tmp.mkdir(parents=True, exist_ok=True)
    log_dir = tmp / "ops"
    try:
        db = Database(tmp / "test.db")

        print("\n[1] 增量公式 / 封顶（round + 至少 +1 + 65000 硬封顶）")
        check("小数值 +3% 至少 +1（10→11）", upgraded(10, 3, 65000) == (11, 1),
              str(upgraded(10, 3, 65000)))
        check("1000 +3% = 1030", upgraded(1000, 3, 65000) == (1030, 30))
        check("1000 +5% = 1050", upgraded(1000, 5, 65000) == (1050, 50))
        check("64990 +5% 截到 65000", upgraded(64990, 5, 65000) == (65000, 10))
        check("已封顶不再增加", upgraded(65000, 5, 65000) == (65000, 0))

        print("\n[2] 五档成功 / 失败路径（注入掷点：rate 边界）")
        rates = {"copper": 20, "iron": 35, "silver": 50, "gold": 70,
                 "blackiron": 100}
        gains = {"copper": 3, "iron": 3, "silver": 4, "gold": 5,
                 "blackiron": 5}
        for tier, rate in rates.items():
            acc, cid = new_char(db, "档位_" + tier,
                                bag=[item(1, 101, dura_max=1000),
                                     item(10 + list(rates).index(tier),
                                          ORE_IDX[tier])])
            svc = make_service(db, log_dir, roll=(rate - 0.1) / 100)
            r = svc.forge.do(acc, cid, {"items": [
                {"loc": "worn", "makeIndex": 1, "ore": tier}]})
            expect = round(1000 * (1 + gains[tier] / 100))
            check(f"{tier} 掷点 {rate-0.1}% 成功 +{gains[tier]}%",
                  bool(r["ok"] and r["succeeded"] == 1 and
                       r["results"][0]["duraMaxAfter"] == expect and
                       r["results"][0]["duraAfter"] == 50 + expect - 1000),
                  str(r.get("results"))[:130])
            if tier != "blackiron":
                acc2, cid2 = new_char(db, "失败_" + tier,
                                      bag=[item(1, 101, dura_max=1000),
                                           item(20, ORE_IDX[tier])])
                svc2 = make_service(db, log_dir, roll=(rate + 0.1) / 100)
                r2 = svc2.forge.do(acc2, cid2, {"items": [
                    {"loc": "worn", "makeIndex": 1, "ore": tier}]})
                bag2, _ = char_items(db, cid2)
                check(f"{tier} 掷点 {rate+0.1}% 失败：只耗矿不伤装",
                      bool(r2["ok"] and r2["succeeded"] == 0 and
                           r2["results"][0]["duraMaxAfter"] == 1000 and
                           len(bag2) == 1 and bag2[0]["makeIndex"] == 1),
                      str(r2.get("results"))[:130])

        print("\n[3] 黑铁 100% 必成（掷点 99.999%）")
        acc, cid = new_char(db, "黑铁必成", bag=[
            item(1, 101, dura_max=1000), item(2, 904)])
        svc = make_service(db, log_dir, roll=0.99999)
        r = svc.forge.do(acc, cid, {"items": [
            {"loc": "worn", "makeIndex": 1, "ore": "黑铁矿石"}]})
        check("黑铁中文名档位识别 + 必成 +5%",
              bool(r["ok"] and r["results"][0]["success"] and
                   r["results"][0]["duraMaxAfter"] == 1050),
              str(r.get("results"))[:130])
        acc, cid = new_char(db, "黑铁极值", bag=[
            item(1, 101, dura_max=1000), item(2, 904)])
        svc = make_service(db, log_dir, roll=1.0)
        r = svc.forge.do(acc, cid, {"items": [
            {"loc": "worn", "makeIndex": 1, "ore": "blackiron"}]})
        check("掷点注入 100% 时黑铁仍必成",
              bool(r["ok"] and r["results"][0]["success"]),
              str(r.get("results"))[:130])

        print("\n[4] 材料先仓后包 / 穿戴件可锻 / 穿戴件字段就地改")
        acc, cid = new_char(db, "仓包顺序", bag=[
            item(1, 101, slot=2, dura_max=1000), item(2, 904)])
        db.conn.execute("UPDATE characters SET storage=? WHERE id=?",
                        (json.dumps([item(3, 904)]), cid))
        db.conn.commit()
        svc = make_service(db, log_dir, roll=0.0)
        st = svc.forge.state(acc, cid)
        check("state 汇总穿戴装备 + 黑铁库存 2",
              bool(st["ok"] and st["canForge"] and
                   any(e["loc"] == "worn" and e["slot"] == 2
                       for e in st["equips"]) and st["ores"]["blackiron"] == 2),
              str(st.get("ores")))
        r = svc.forge.do(acc, cid, {"items": [
            {"loc": "worn", "makeIndex": 1, "ore": "blackiron"}]})
        bag, storage = char_items(db, cid)
        check("穿戴件直接锻成功（不卸下）",
              bool(r["ok"] and r["succeeded"] == 1 and
                   bag[0]["slot"] == 2 and bag[0]["durabilityMax"] == 1050 and
                   bag[0]["durability"] == 1050 - 1000 + 50 and
                   bag[0]["forgeCount"] == 1),
              str(bag)[:160])
        check("先扣仓库黑铁，背包黑铁仍在",
              len(storage) == 0 and len(bag) == 2 and bag[1]["makeIndex"] == 2,
              f"bag={len(bag)} storage={len(storage)}")

        print("\n[5] 整单预校验：任一不足 / 封顶 / 不存在 → 全不扣")
        acc, cid = new_char(db, "整单拒绝", bag=[
            item(1, 101, dura_max=1000), item(2, 102, dura_max=1000),
            item(3, 900)])
        svc = make_service(db, log_dir, roll=0.0)
        before = char_items(db, cid)
        r = svc.forge.do(acc, cid, {"items": [
            {"loc": "worn", "makeIndex": 1, "ore": "copper"},
            {"loc": "worn", "makeIndex": 2, "ore": "gold"}]})
        check("第二件矿石不足 → 整单拒绝", not r["ok"] and "金矿 不足" in r["error"],
              r.get("error", ""))
        check("整单拒绝后装备/矿石一件未动", char_items(db, cid) == before)

        acc, cid = new_char(db, "封顶拒绝", bag=[
            item(1, 101, dura_max=65000), item(2, 904)])
        svc = make_service(db, log_dir, roll=0.0)
        before = char_items(db, cid)
        r = svc.forge.do(acc, cid, {"items": [
            {"loc": "worn", "makeIndex": 1, "ore": "blackiron"}]})
        check("65000 封顶件拒锻且不吞料",
              not r["ok"] and "上限" in r["error"] and char_items(db, cid) == before,
              r.get("error", ""))

        acc, cid = new_char(db, "矿石不可锻", bag=[item(1, 900), item(2, 904)])
        svc = make_service(db, log_dir, roll=0.0)
        r = svc.forge.do(acc, cid, {"items": [
            {"loc": "worn", "makeIndex": 1, "ore": "blackiron"}]})
        check("矿石本身不可锻", not r["ok"] and "不是可锻装备" in r["error"],
              r.get("error", ""))

        acc, cid = new_char(db, "重复勾选", bag=[item(1, 101), item(2, 904)])
        svc = make_service(db, log_dir, roll=0.0)
        r = svc.forge.do(acc, cid, {"items": [
            {"loc": "worn", "makeIndex": 1, "ore": "blackiron"},
            {"loc": "worn", "makeIndex": 1, "ore": "blackiron"}]})
        check("重复勾选整单拒绝", not r["ok"] and "重复" in r["error"],
              r.get("error", ""))

        print("\n[6] 提交前复核：装备离线期间消失 → 原子回滚")
        acc, cid = new_char(db, "掉装回滚", bag=[
            item(1, 101, dura_max=1000), item(2, 904)])
        svc = make_service(db, log_dir, roll=0.0)

        class ConflictConn:
            def __init__(self, real):
                self.real = real
                self.fired = False

            def execute(self, sql, params=()):
                if "SELECT items, storage FROM characters" in sql and not self.fired:
                    self.fired = True
                    row = self.real.execute(sql, params).fetchone()
                    # 模拟角色在离线期间掉装：装备从 chars 行里消失
                    class Cursor:
                        def fetchone(self):
                            return {"items": json.dumps([json.loads(row["items"])[1]]),
                                    "storage": row["storage"]}
                    return Cursor()
                return self.real.execute(sql, params)

            def __enter__(self):
                self.real.__enter__()
                return self

            def __exit__(self, *args):
                return self.real.__exit__(*args)

        real_conn = svc.forge.db.conn
        proxy = ConflictConn(real_conn)
        svc.forge.db = SimpleNamespace(conn=proxy, path=real_conn.path if hasattr(
            real_conn, "path") else tmp / "test.db", list_characters=db.list_characters)
        r = svc.forge.do(acc, cid, {"items": [
            {"loc": "worn", "makeIndex": 1, "ore": "blackiron"}]})
        bag_after, _ = char_items(db, cid)
        check("装备消失 → 整单回滚且黑铁未扣",
              not r["ok"] and "回滚" in r["error"] and
              len(bag_after) == 2 and bag_after[0]["durabilityMax"] == 1000,
              r.get("error", ""))
        svc.forge.db = db

        print("\n[补充] 仅穿戴件可锻：未穿戴背包件 / 仓库件 / 旧 loc=bag 一律拒绝")
        acc, cid = new_char(db, "非穿戴拒绝", bag=[
            item(1, 101, slot=-1, dura_max=1000),
            item(2, 101, slot=1, dura_max=1000), item(3, 904)],
            storage=[item(4, 101, slot=-1, dura_max=1000)])
        svc = make_service(db, log_dir, roll=0.0)
        st = svc.forge.state(acc, cid)
        check("state 只列出已穿戴件（仓库/未穿戴背包件不出现）",
              [e["makeIndex"] for e in st["equips"]] == [2],
              str(st.get("equips")))
        before = char_items(db, cid)
        r = svc.forge.do(acc, cid, {"items": [
            {"loc": "bag", "makeIndex": 2, "ore": "blackiron"}]})
        check("旧 loc=bag 请求被拒绝", not r["ok"] and "只能锻造已穿戴" in r["error"],
              r.get("error", ""))
        r = svc.forge.do(acc, cid, {"items": [
            {"loc": "worn", "makeIndex": 1, "ore": "blackiron"}]})
        check("未穿戴背包件（slot=-1）拒绝", not r["ok"] and "卸下" in r["error"],
              r.get("error", ""))
        r = svc.forge.do(acc, cid, {"items": [
            {"loc": "worn", "makeIndex": 4, "ore": "blackiron"}]})
        check("仓库件拒绝（即使 slot>=0）", not r["ok"] and "卸下" in r["error"],
              r.get("error", ""))
        check("拒绝后材料与装备一件未动", char_items(db, cid) == before)

        print("\n[7] 非离线 / 功能关闭拒绝")
        world = StubWorld()
        world.online_name = "锻造号"
        acc, cid = new_char(db, "锻造号", bag=[item(1, 101), item(2, 904)])
        svc = make_service(db, log_dir, roll=0.0, world=world)
        before = char_items(db, cid)
        r = svc.forge.do(acc, cid, {"items": [
            {"loc": "worn", "makeIndex": 1, "ore": "blackiron"}]})
        check("在线 / 托管占用拒绝锻造，材料未动",
              not r["ok"] and "在线" in r["error"] and char_items(db, cid) == before,
              r.get("error", ""))
        svc = make_service(db, log_dir, roll=0.0, forge_enabled=0)
        r = svc.forge.do(acc, cid, {"items": [
            {"loc": "worn", "makeIndex": 1, "ore": "blackiron"}]})
        check("forge.enabled=0 拒绝", not r["ok"] and "未开启" in r["error"],
              r.get("error", ""))

        print("\n[8] 审计：每件一条含掷点 / 判定 / 前后耐久 / 拒绝原因")
        lines = audit_lines(log_dir)
        check("审计文件已落盘且条数 ≥ 请求数", len(lines) >= 20, f"lines={len(lines)}")
        by_kind = [x for x in lines if x.get("kind") == "forge_op"]
        has_roll = [x for x in by_kind if isinstance(x.get("roll"), (int, float))]
        rejected = [x for x in by_kind if not x.get("ok") and x.get("reason")]
        check("全部 forge_op 立即落盘", len(by_kind) == len(lines),
              f"forge_op={len(by_kind)}")
        check("成功/失败条含数值掷点与耐久前后",
              len(has_roll) >= 10 and all("duraMaxBefore" in x and
                                          "duraMaxAfter" in x for x in has_roll),
              f"with_roll={len(has_roll)}")
        check("被拒条含原因（含整单拒绝）", len(rejected) >= 4,
              f"rejected={len(rejected)}")

        print("\n[9] config 三处默认值 / 覆盖")
        cfg_file = tmp / "server.properties"
        cfg_file.write_text(
            "forge.enabled=1\nforge.maxDuraCap=65000\n"
            "forge.rate.copper=25\nforge.gain.blackiron=7\nforge.seed=42\n",
            encoding="utf-8")
        cfg = load_config(cfg_file)
        check("config 载入五档字典 + 上限 + seed",
              cfg.forge_rates["copper"] == 25 and
              cfg.forge_rates["blackiron"] == 100 and
              cfg.forge_gains["blackiron"] == 7 and
              cfg.forge_max_dura_cap == 65000 and cfg.forge_seed == 42)
        check("rate 越界钳到 0~100",
              load_config(tmp / "none", forge_rates={"copper": 1}).forge_rates["copper"] == 20)

        print(f"\n== test_forge: {P} passed, {F} failed ==")
        return 1 if F else 0
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
