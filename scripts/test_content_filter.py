"""我本沉默内容剥离回归测试。

两类"剔除"语义必须区分：
1. items/monsters/maps/npcs 清单 = 不再刷新（模板/刷怪项/地图/NPC 从内存删除）；
2. high_drop.reset 黑名单 = 照常刷新，只把掉落表换成官服基线（死了不掉私服高价值）；
3. 官服 BOSS（赤月恶魔/祖玛教主等）仍然存在且掉落表不被改；
4. 关掉开关（enabled=false）后全集恢复——用一个临时配置验证。
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pyserver.content_filter import ContentPolicy, _show_name, filter_csv_rows, filter_drop_tables
from pyserver.db import Database
from pyserver.service import GameService
from pyserver.config import load as load_config
from pyserver.world_extra import DropEntry

ROOT = Path(__file__).resolve().parent.parent
passed = failed = 0


def check(label, cond, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS {label}")
    else:
        failed += 1
        print(f"  FAIL {label} {detail}")


def main():
    policy = ContentPolicy.load(ROOT)
    print(f"[{policy.summary()}]")
    check("策略默认开启", policy.enabled)
    check("glob 匹配 驽马法王", policy.drop_monster("驽马法王1"))
    check("glob 匹配 域类戒指", policy.drop_item("藤域戒指"))
    check("不误伤官服怪", not policy.drop_monster("赤月恶魔"))
    check("不误伤官服装备", not policy.drop_item("裁决之杖"))
    check("私服战袍被剥", policy.drop_item("青龙战衣(男)"))
    check("官服裁决不被剥", not policy.drop_item("裁决之杖"))

    # db 源头过滤
    rows = [["1", "裁决之杖"], ["2", "藤域戒指"], ["3", "蓝灵法杖"], ["4", "木剑"]]
    out = filter_csv_rows(policy, "item", rows)
    check("CSV 道具过滤", [r[1] for r in out] == ["裁决之杖", "木剑"], str(out))
    mrows = [["驽马法王"], ["赤月恶魔"], ["蚁后"], ["僵尸"]]
    out = filter_csv_rows(policy, "monster", mrows)
    check("CSV 怪物过滤", [r[0] for r in out] == ["赤月恶魔", "僵尸"], str(out))

    # 全量服务
    with tempfile.TemporaryDirectory() as td:
        cfg = load_config(root=str(ROOT), db=str(Path(td) / "t.db"))
        db = Database(cfg.db_file)
        db.seed_game_data(cfg.mud2_dir)
        srv = GameService(cfg, db)
        w = srv.world

        for name in ("驽马法王", "驽马勇士", "蚁后", "沃玛统领", "虹魔教主0", "千年树妖", "老渔翁"):
            check(f"已剥离 {name}", name not in w.monster_templates and
                  not any(n.name == name for n in w.npcs.values()))
        check("官服 BOSS 赤月恶魔存在", "赤月恶魔" in w.monster_templates)
        check("官服 BOSS 祖玛教主存在", "祖玛教主" in w.monster_templates)
        check("官服基础怪僵尸存在", "僵尸1" in w.monster_templates)
        check("私服地图 D2051 不刷怪", not any(e.map_id == "D2051" for e in w.mon_gen_entries))
        check("月崕岛(5) 不刷怪", not any(e.map_id == "5" for e in w.mon_gen_entries))
        check("官服地图 D501(祖玛) 仍刷怪", any(e.map_id == "D501" for e in w.mon_gen_entries))

        # 两类剔除的行为差异：私服怪不刷新，高爆怪照常刷新只换掉落表
        check("私服怪驽马勇士不再刷新",
              not any(e.monster_name == "驽马勇士" for e in w.mon_gen_entries))
        check("高爆怪僵尸10照常刷新", "僵尸10" in w.monster_templates and
              any(e.monster_name == "僵尸10" for e in w.mon_gen_entries))
        check("高爆怪黑野猪0照常刷新", "黑野猪0" in w.monster_templates and
              any(e.monster_name == "黑野猪0" for e in w.mon_gen_entries))

        # 高爆回退用 DataSet 的回收价口径（间接：比较掉落表条目）
        # 用户 2026-11-27：0版精英怪（骷髅0/僵尸10 等 8 只）移出黑名单——
        # 其磁盘表已在 be6c3f1 还原为 176 口径，reset 只剩反向削弱副作用；
        # 改走 rare_mob.py 稀有变种体系（基线表+掉率×10）。黑名单只留
        # 野猪/蜘蛛/恶蛆 5 只 main 表仍是私服口径的怪。
        jz = w.drop_tables.get("僵尸10", [])
        jz1 = w.drop_tables.get("僵尸1", [])
        check("0版怪僵尸10已移出黑名单(数据层已对齐基线)",
              "僵尸10" not in w.content_filter_stat["high_drop"] and len(jz) > 0)
        # 用户 2026-11-27 三次拍板：×10 爆率直接烘焙进 txt（概率÷10，封顶1/1），
        # 条目集合与基线一致但分母不同；程序侧 rareMob.dropMult 默认 1.0 防双重×10。
        same_items = [e.item_name for e in jz] == [e.item_name for e in jz1]
        tenfold = all(e2.max_point == max(e1.max_point // 10, 1)
                      for e1, e2 in zip(jz1, jz))
        check("僵尸10 掉落表条目==基线 且爆率×10(txt已烘焙)",
              same_items and tenfold,
              f"n={len(jz)} vs {len(jz1)}")
        hy = w.drop_tables.get("黑野猪0", [])
        hy0 = w.drop_tables.get("黑野猪", [])
        check("黑野猪0 掉落表≈基线黑野猪",
              [(e.item_name, e.max_point) for e in hy] == [(e.item_name, e.max_point) for e in hy0])
        check("高爆回退名单含黑野猪0", "黑野猪0" in w.content_filter_stat["high_drop"])
        check("高爆回退名单不含僵尸10", "僵尸10" not in w.content_filter_stat["high_drop"])
        check("高爆回退名单缩到5条", len(w.content_filter_stat["high_drop"]) == 5,
              f"n={len(w.content_filter_stat['high_drop'])}")
        check("官服 BOSS 未被回退", "赤月恶魔" not in w.content_filter_stat["high_drop"])
        db.close()

    # filter_drop_tables 单测：显式黑名单，名单外一律不动（不再有自动识别算法）
    # 僵尸10 已移出黑名单（2026-11-27 走 rare_mob 稀有变种体系），用黑野猪0 验证
    hot = [DropEntry(i, 5, "八荒") for i in range(10)]
    base = [DropEntry(0, 100, "裁决之杖")]
    tables = {"赤月恶魔": hot, "赤月恶魔1": base,
              "黑野猪0": hot, "黑野猪": base,
              "僵尸10": hot, "僵尸1": base,
              "未知高爆怪": hot}  # 高概率条目多但不在名单 → 不应被自动识别
    out, changed = filter_drop_tables(policy, tables)
    check("名单外 BOSS 表不动", out["赤月恶魔"] == hot and "赤月恶魔" not in changed)
    check("名单内高爆怪换回指定基线", out["黑野猪0"] == base and "黑野猪0" in changed)
    check("0版怪不在名单内不动", out["僵尸10"] == hot and "僵尸10" not in changed)
    check("名单外高爆表不被算法误伤", out["未知高爆怪"] == hot and "未知高爆怪" not in changed)

    # wiki 生成器（wiki/gen_website.py）必须复用同一策略：默认剥离，--no-policy 回全集
    from dataclasses import replace
    sys.path.insert(0, str(ROOT / "scripts"))
    import gen_website as G
    tree = ROOT / "gamedata"
    if (tree / "mud2" / "DB" / "StdItems.csv").is_file():
        wd = G.Data(tree)
        ws = wd.policy_stat
        check("wiki 策略已开启", ws["policy"] == "on")
        check("wiki 私服怪不展示", "驽马勇士" not in wd.mon_by_name and "驽马法王" not in wd.mon_by_name)
        check("wiki 私服道具不展示", not any("蓝灵" in r["Name"] for r in wd.items))
        check("wiki 私服图不展示", not any(m.startswith("D205") for m in wd.map_title))
        check("wiki 私服 NPC 不展示", not any(r["name"] == "老渔翁" for r in wd.npcs))
        check("wiki 刷怪表无驽马", not any("驽马" in s[1] for s in wd.spawns))
        check("wiki 高爆怪换基线表",
              wd.drops.get("黑野猪0") == wd.drops.get("黑野猪")
              and "黑野猪0" in ws["high_drop"]
              and "僵尸10" not in ws["high_drop"])
        check("wiki 官服 BOSS 保留", "赤月恶魔" in wd.mon_by_name)
        raw = G.Data(tree, replace(policy, enabled=False,
                                   high_drop=replace(policy.high_drop, enabled=False)))
        check("wiki --no-policy 回全集", "驽马勇士" in raw.mon_by_name
              and raw.drops.get("黑野猪0") != raw.drops.get("黑野猪"))
    else:
        print("  SKIP wiki 断言（无 gamedata 树）")

    print(f"\n结果：{passed} PASS / {failed} FAIL")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
