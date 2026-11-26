#!/usr/bin/env python3
"""导出一个真实商人的 goods（含模板属性字段），供 test_shop_hover_ui.py 注入前端。
用法: python shop_goods_probe.py
输出 stdout 最后一行 = {"npcId":..,"goods":[...]}
"""
from __future__ import annotations
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pyserver.config import load as load_config
from pyserver.db import Database
from pyserver.service import GameService


def main():
    cfg = load_config()
    db_path = ROOT / "data" / "_shophover_probe.db"
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(db_path) + suffix)
        if p.exists():
            p.unlink()
    db = Database(db_path)
    db.seed_game_data(cfg.mud2_dir)
    service = GameService(cfg, db)
    w = service.world
    # 遍历所有商人，优先返回「装备货最多」的 NPC（测试要悬停装备行）
    best = None
    for nid, npc in w.npcs.items():
        goods = w.goods(npc)
        if not goods:
            continue
        eq = sum(1 for g in goods if g.get("stdMode", 0) >= 5)
        if best is None or eq > best[2]:
            best = (nid, goods, eq)
        if eq >= 3:
            break
    picked = (best[0], best[1]) if best else None
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(db_path) + suffix)
        if p.exists():
            try:
                p.unlink()
            except OSError:
                pass
    if picked is None:
        print("{}")
        return
    print(json.dumps({"npcId": picked[0], "goods": picked[1]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
