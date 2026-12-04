# -*- coding: utf-8 -*-
"""从 AI 整图直接切 tile：PNG → 逐格 atlas + 标准 .map + 预览工具目录。

与 map_bake.py 的区别：
  - map_bake.py：JSON 语义网格 → 查现有图库帧号（材质是近似替代）
  - 本脚本：AI PNG 原图 → 每格 48×32 一片，帧号就是切出来的顺序，
             预览时逐格贴回，最大程度保留原图细节。

用法：
  python scripts/map_cut_direct.py \
      --png data/map/远行马车/V2/木质车厢红毯内景.png \
      --json data/map/远行马车/V2/v2.json \
      --out data/map/远行马车/V2/direct \
      --name 远行马车 --id MCH01
"""
from __future__ import annotations

import argparse
import json
import struct
from pathlib import Path

from PIL import Image

TILE_W, TILE_H = 48, 32
HEADER = 52


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--png", required=True, help="AI 输出的整张场景 PNG")
    ap.add_argument("--json", required=True, help="语义网格 JSON（仅取尺寸/元数据）")
    ap.add_argument("--out", required=True, help="输出根目录")
    ap.add_argument("--name", required=True, help="目录名/图集名")
    ap.add_argument("--id", required=True, help="地图 ID")
    ap.add_argument("--objfile", type=int, default=0,
                    help="写入每格 tile 的 objFileIdx 字节（0=用原版 objects 库；"
                         "N>0 → 前端走 objects(N+1) 图库，需在 mod.json 声明同名 images key）。"
                         "AI 整图进游戏用 105 → objects106")
    args = ap.parse_args()

    meta = json.loads(Path(args.json).read_text(encoding="utf-8"))
    w, h = int(meta["width"]), int(meta["height"])
    target = (w * TILE_W, h * TILE_H)

    src = Image.open(args.png).convert("RGBA")
    # AI 出图固定尺寸，不能强求；按目标 48×32 网格比例缩放。
    image = src.resize(target, Image.LANCZOS)

    out = Path(args.out) / args.name
    data_dir = out / "Data"
    data_dir.mkdir(parents=True, exist_ok=True)

    # 图集就是缩放后的整图；每格一个 frame，按行优先编号。
    atlas_png = data_dir / f"{args.name}.png"
    image.save(atlas_png)
    frames = {}
    for y in range(h):
        for x in range(w):
            n = y * w + x
            frames[str(n)] = [x * TILE_W, y * TILE_H, TILE_W, TILE_H, 0, 0]
    atlas = {
        "image": atlas_png.name,
        "cell": TILE_W,
        "frames": frames,
        "names": {},
        "mode": "direct",       # 预览工具据此启用逐格贴图模式
    }
    (data_dir / f"{args.name}.json").write_text(
        json.dumps(atlas, ensure_ascii=False), encoding="utf-8")

    # 预览工具 map.json：grid 仍保留语义（供标记/悬停），cells 是逐格帧号。
    cells = [[y * w + x for x in range(w)] for y in range(h)]
    preview = {
        "name": meta.get("name", args.name),
        "width": w, "height": h,
        "palette": meta.get("palette", {}),
        "grid": meta.get("grid", []),
        "spawn": meta.get("spawn"),
        "portals": meta.get("portals", []),
        "npcSpots": meta.get("npcSpots", []),
        "monsterSpots": meta.get("monsterSpots", []),
        "cells": cells,
    }
    (out / "map.json").write_text(json.dumps(preview, ensure_ascii=False), encoding="utf-8")

    # 标准 .map：obj 帧号 = 切格序号 + 1；阻挡位取 JSON 语义。
    buf = bytearray(HEADER + w * h * 12)
    struct.pack_into("<HH", buf, 0, w, h)
    palette = meta.get("palette", {})
    for y in range(h):
        for x in range(w):
            ch = meta["grid"][y][x]
            v = (y * w + x) + 1
            if not palette.get(ch, {}).get("walkable", True):
                v |= 0x8000
            off = HEADER + (x * h + y) * 12   # .map 列优先
            struct.pack_into("<HHH", buf, off, 0, 0, v)
            if ch == "D":
                buf[off + 6] = 0x81
            # tile 第 11 字节（off+10）= objFileIdx：前端 Maps.mjs 解析成
            # objFile = N+1 → MapActor._libKey 取 objects(N+1) 图库。
            # 写非 0 即可让这一格的所有 obj 帧走 mod 声明的自定义图库，
            # 原版 objects.wil 不受影响（服务端 read_map 跳过此字节）。
            if args.objfile:
                buf[off + 10] = args.objfile & 0xFF
    map_path = Path(args.out) / f"{args.id}.map"
    map_path.write_bytes(bytes(buf))

    info = [f"[{args.id}\t{preview['name']}]\tFIGHT"]
    for g in preview["portals"]:
        info.append(f"{args.id} {g['x']},{g['y']} -> {g['toMap']} {g['toX']},{g['toY']}")
    (Path(args.out) / "MapInfo.txt").write_text("\n".join(info) + "\n", encoding="utf-8")

    print(f"[cut] {atlas_png}  {target[0]}x{target[1]}  {w*h} tiles")
    print(f"[cut] {out / 'map.json'} (mode=direct)")
    print(f"[cut] {map_path}  {len(buf)} bytes")


if __name__ == "__main__":
    main()
