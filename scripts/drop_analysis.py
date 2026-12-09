"""掉落分析器：把「实测掉落 JSONL × MonItems 基线表 × game_rates 倍率」对账，
回答「这张图/这个怪为什么没爆东西」。

数据来源（与 jootm2-drop-analyst Agent 共用口径）：
  * 实测：`data/ops-logs/drop/<日期>.jsonl`（world_extra.py drop_loot 每次
    落地记一条，字段 monster/item/gold/chance/boost/placed/owner）。
    线上拉取：`docker cp jootm2:/app/data/ops-logs/drop/<日期>.jsonl`。
  * 基线：`gamedata/Mir200/Envir/MonItems/<怪名>.txt`，行格式 `n/m 物品 [数量]`。
  * 倍率：`config/game_rates.json`（global × monsters × items × local）。
  * 物品模板：`gamedata/mud2/DB/StdItems.csv`（Name → StdMode，local 规则用）。

方法：
  1. **击杀数反推**：金币条目概率已知（多数怪 1/4），用观测金币次数 /
     每杀金币期望 ≈ 该怪被击杀次数。避免依赖 AFK 日志的 kills 总数拆分。
  2. **期望 vs 实测**：每件装备条目 E = 击杀数 × Σ(概率×倍率×boost)。
     观测显著低于期望 → 查拾取/归属；观测≈期望且都很小 → 表本来就薄。
  3. **表加载校验**（历史坑，§274）：文件名字符串（含 GBK 乱码、尾随空格）
     与服务端按 path.stem 建键一致才生效——`蜈蚣1 .txt` 这类尾随空格名
     对不上怪名 `蜈蚣1`，掉落表**从未加载**，报告直接点名。

用法（默认路径都是本仓库）：
  py -3.10 scripts/drop_analysis.py --map D601 --log data/tmp/ceshi1/drop09.jsonl
  py -3.10 scripts/drop_analysis.py --map D601 --monster 蜈蚣 --top 25
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MON_ITEMS = ROOT / "gamedata" / "Mir200" / "Envir" / "MonItems"
RATES_FILE = ROOT / "config" / "game_rates.json"
STD_ITEMS = ROOT / "gamedata" / "mud2" / "DB" / "StdItems.csv"

LINE_RE = re.compile(r"^\s*(\d+)\s*/\s*(\d+)\s+(\S+)(?:\s+(\d+))?\s*$")


def parse_monitems(name: str) -> tuple[list, str]:
    """读某怪的 MonItems。返回 (条目, 实际命中的磁盘文件名)。

    精确名优先；服务端 loader 按 path.stem 建键，因此这里同样模拟
    「带空格文件名 → stem 带空格 → 怪名对不上」的失效场景（返回的
    filename 与 name 不一致时调用方要警示）。
    """
    exact = MON_ITEMS / f"{name}.txt"
    if exact.exists():
        return _lines(exact), exact.name
    # 容忍尾随空格文件（蜈蚣1 .txt）：怪名找不到时按 strip 后比对，
    # 但**服务端 loader 不做这步**——命中即说明表从未加载，必须报告。
    for fp in MON_ITEMS.glob("*.txt"):
        if fp.stem.strip() == name.strip() and fp.stem != name:
            return _lines(fp), fp.name
    return [], ""


def _lines(fp: Path) -> list:
    out = []
    raw = fp.read_bytes()
    for enc in ("utf-8-sig", "gb18030"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("gb18030", errors="replace")
    for ln in text.splitlines():
        ln = ln.split(";")[0]
        m = LINE_RE.match(ln)
        if m:
            n, d, item, cnt = int(m.group(1)), int(m.group(2)), m.group(3), m.group(4)
            out.append({"num": n, "den": d, "item": item,
                        "count": int(cnt) if cnt else 1})
    return out


def load_rates() -> dict:
    try:
        return json.loads(RATES_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def load_stdmode() -> dict:
    out = {}
    if not STD_ITEMS.exists():
        return out
    with STD_ITEMS.open(encoding="utf-8", errors="replace", newline="") as f:
        for r in csv.DictReader(f):
            name = (r.get("Name") or "").strip()
            try:
                out[name] = int(r.get("StdMode") or -1)
            except ValueError:
                pass
    return out


def prob_mult(rates: dict, stdmap: dict, monster: str, item: str) -> float:
    """条目概率倍率：global(gold|item) × monsters[name] × items[item] × local。"""
    is_gold = item == "金币"
    m = float(rates.get("gold" if is_gold else "item", 1.0))
    mon = rates.get("monsters", {})
    if isinstance(mon, dict) and monster in mon:
        m *= float(mon[monster].get("gold" if is_gold else "item", 1.0))
    items = rates.get("items", {})
    if isinstance(items, dict):
        m *= float(items.get(item, 1.0))
    sm = stdmap.get(item)
    for rule in rates.get("local", []) or []:
        if monster in (rule.get("monsters") or []) and sm in (rule.get("stdModes") or []):
            m *= float(rule.get("rate", 1.0))
    return m


def analyze(log_paths: list[str], want_map: str, want_owner: str,
            one_monster: str, top: int) -> None:
    rates = load_rates()
    stdmap = load_stdmode()

    obs_items = collections.Counter()     # (monster, item) -> 次数
    obs_gold = collections.Counter()      # monster -> 金币条目观测次数
    boost_sum = collections.Counter()     # monster -> boost 累计（均值用）
    boost_n = collections.Counter()       # monster -> 事件数
    placed_false = 0
    owners = collections.Counter()
    for lp in log_paths:
        with open(lp, encoding="utf-8") as f:
            for line in f:
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                if ev.get("kind") != "drop":
                    continue
                if want_map and ev.get("map") != want_map:
                    continue
                if want_owner and ev.get("owner") != want_owner:
                    continue
                mon, item = ev.get("monster", "?"), ev.get("item", "?")
                if one_monster and mon != one_monster:
                    continue
                owners[ev.get("owner", "")] += 1
                if not ev.get("placed", True):
                    placed_false += 1
                boost_sum[mon] += float(ev.get("boost", 1.0))
                boost_n[mon] += 1
                if item == "金币":
                    obs_gold[mon] += 1
                else:
                    obs_items[(mon, item)] += 1

    monsters = sorted(set(list(obs_gold) + [m for m, _ in obs_items]))
    if not monsters:
        print("窗口内没有掉落记录（检查 map/owner 过滤）。")
        return

    print(f"{'怪':<10}{'击杀估计':>8}{'装备落地':>8}{'期望装备':>9}  判定")
    per_mon_rows = {}
    for mon in monsters:
        entries, fname = parse_monitems(mon)
        warning = ""
        if not entries:
            obs_total = sum(v for (m, _), v in obs_items.items() if m == mon)
            print(f"{mon:<10}{'?':>8}{obs_total:>8}{'—':>9}  "
                  f"掉落表缺失/未加载（有击杀记录却按空表掷骰）")
            continue
        if fname and fname[:-4] != mon:
            warning = (f"文件名『{fname}』与服务端 stem 键不一致 → "
                       "表可能从未加载（历史坑：¹.txt / 尾随空格）")
        # boost 均值（周末/精英加成实际乘到的档）：按观测事件平均
        boost_hat = boost_sum[mon] / boost_n[mon] if boost_n[mon] else 1.0
        gold_exp = sum(e["num"] / e["den"] * prob_mult(rates, stdmap, mon, "金币")
                       for e in entries if e["item"] == "金币")
        kills = obs_gold.get(mon, 0) / gold_exp if gold_exp > 0 else 0
        item_exp = {}
        for e in entries:
            if e["item"] == "金币":
                continue
            p = e["num"] / e["den"] * prob_mult(rates, stdmap, mon, e["item"]) * boost_hat
            item_exp[e["item"]] = item_exp.get(e["item"], 0.0) + p
        exp_total = sum(item_exp.values()) * kills
        obs_total = sum(v for (m, _), v in obs_items.items() if m == mon)
        thin = "表薄(原版口径)" if exp_total < 1.0 else (
            "拾取缺失?" if obs_total < exp_total * 0.5 and exp_total >= 1.0 else "正常")
        print(f"{mon:<10}{kills:>8.0f}{obs_total:>8}{exp_total:>9.2f}  {thin} {warning}")
        per_mon_rows[mon] = (kills, item_exp)

    print("\n按 (怪, 物品) 明细 top：")
    rows = []
    for (mon, item), n in obs_items.items():
        kills, exp_map = per_mon_rows.get(mon, (0, {}))
        e = exp_map.get(item, 0.0) * kills
        rows.append((mon, item, n, e))
    for mon in per_mon_rows:
        for item, p in per_mon_rows[mon][1].items():
            if all(r[0] == mon and r[1] == item for r in rows) and (mon, item) not in obs_items:
                e = p * per_mon_rows[mon][0]
                if e >= 0.02:
                    rows.append((mon, item, 0, e))
    rows.sort(key=lambda r: -(r[3] - r[2]) if r[2] == 0 else r[2])
    shown = 0
    for mon, item, n, e in sorted(rows, key=lambda r: (-r[3], -r[2]))[:top]:
        flag = "缺" if n == 0 and e >= 0.15 else ("少" if e >= 1 and n * 2 < e else "")
        print(f"  {mon} × {item}: 实测 {n}, 期望 {e:.2f} {flag}")
        shown += 1
    if placed_false:
        print(f"注意：{placed_false} 条 placed=false（散点落位失败，掉而未落地）。")
    print(f"归属分布: {dict(owners)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", action="append", required=True,
                    help="drop JSONL 路径（可多次）")
    ap.add_argument("--map", default="", help="过滤地图（如 D601）")
    ap.add_argument("--owner", default="", help="过滤击杀归属玩家名")
    ap.add_argument("--monster", default="", help="只看单个怪")
    ap.add_argument("--top", type=int, default=20)
    args = ap.parse_args()
    analyze(args.log, args.map, args.owner, args.monster, args.top)


if __name__ == "__main__":
    sys.exit(main())
