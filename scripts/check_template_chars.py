#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验 18 个模板角色配装/技能归属（seed_template_chars.py 的回归断言）。

用法: D:/Python310/python.exe scripts/check_template_chars.py [db路径，默认 data/jootm2.db]
线上: docker cp 进容器后 python3 check_template_chars.py /app/data/jootm2.db
"""
import sqlite3
import json
import sys

WAR = {3, 7, 12, 25, 26, 27}
MAGE = {1, 5, 8, 9, 10, 11, 20, 21, 22, 23, 24, 31, 32, 33}
TAO = {2, 4, 6, 13, 14, 15, 16, 17, 18, 19, 28, 29, 30}
JOBSET = {0: WAR, 1: MAGE, 2: TAO}
DRESS_OK = {0: (1, 2, 3), 1: (1, 2, 4), 2: (1, 2, 3)}

db = sys.argv[1] if len(sys.argv) > 1 else "/app/data/jootm2.db"
con = sqlite3.connect(db)
tpl = {}
for idx, raw in con.execute("SELECT idx, data FROM std_items"):
    t = json.loads(raw)
    t["index"] = idx
    tpl[idx] = t

fails = 0
for name, job, lv, items, skills in con.execute(
        "SELECT name, job, level, items, skills FROM characters "
        "WHERE name LIKE '模板%' ORDER BY level, job"):
    worn = {}
    probs = []
    for it in json.loads(items):
        slot = it.get("slot", -1)
        if slot < 0:
            continue
        t = tpl.get(it["index"])
        if not t:
            probs.append(f"槽{slot}无模板")
            continue
        worn[slot] = (t["name"], t["shape"], t.get("needLevel", 0))
        if t.get("needLevel", 0) > lv:
            probs.append(f"{t['name']}需{t['needLevel']}级")
    dress = worn.get(0)
    if dress is None:
        probs.append("无衣服")
    elif dress[1] not in DRESS_OK[job]:
        probs.append(f"衣服shape{dress[1]}越线")
    if 1 not in worn:
        probs.append("无武器")
    sk = json.loads(skills)
    bad = [k for k in sk if int(k) not in JOBSET[job]]
    if bad:
        probs.append(f"越职技能{bad}")
    marks = {0: {3: 7}, 1: {1: 7}, 2: {2: 7}}
    for mid, need in marks[job].items():
        if lv >= need and str(mid) not in sk:
            probs.append(f"缺id{mid}")
    line = " ".join(f"{s}:{w[0]}" for s, w in sorted(worn.items()))
    print(("OK " if not probs else "BAD") + f" {name} L{lv}J{job} [{line}] sk={len(sk)}"
          + ("" if not probs else "  << " + "; ".join(probs)))
    fails += bool(probs)
print("结果:", "全部正常" if fails == 0 else f"{fails} 个角色异常")
sys.exit(0 if fails == 0 else 1)
