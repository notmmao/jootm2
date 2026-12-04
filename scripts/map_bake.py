# -*- coding: utf-8 -*-
"""把 AI 输出的「语义网格 JSON」烘焙成标准 Mir2 .map。

设计前提：AI 不决定帧号。它只输出 grid（每个字符一种材质），
本脚本通过 palette 表把材质映射到**现有图库帧号**，写出：
  - <ID>.map          52 字节头 + 每格 12 字节（bng/mid/obj/door…）
  - MapInfo.txt       [ID 标题] + 门连接行
  - preview.png       用真实 WIL 帧合成的预览（供人工确认）

默认 palette 用 0107 美丽酒店等现有室内图做素材来源，可直接改下表的帧号。
用法：
  python scripts/map_bake.py --json data/map/远行马车/V2/v2.json \
      --id MCH01 --out data/map/远行马车/V2/out
"""
from __future__ import annotations

import argparse
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from wil_extract import WIL, load_palette  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "resources" / "Data"

# 材质 → objects.wil 帧号（0-based，与 .map 里写入的 +1 相对）。
# 这些帧取自 0107 美丽酒店等室内图；换主题只需改这里。
#  none 表示该材质不画对象（纯地面）。
DEFAULT_FRAMES = {
    ".": 6512,   # 48×32 木地板
    ",": 3141,   # 48×32 偏红砖面，暂作红地毯
    "#": 6477,   # 48×221 墙面（向下对齐到格顶）
    "B": 6503,   # 48×108 桌椅，暂作长椅
    "C": 6502,   # 48×?  木柜/箱子
    "W": 62,     # 48×160 蓝色窗面
    "L": 4247,   # 48×32 暖色灯面（近似）
    "D": 6499,   # 48×116 门框
}

TILE_W, TILE_H = 48, 32
HEADER = 52


def bake_map(grid: list[str], frames: dict[str, int | None], walkable: dict[str, bool],
             map_id: str) -> bytes:
    h = len(grid)
    w = len(grid[0]) if h else 0
    if any(len(row) != w for row in grid):
        raise ValueError("grid 行宽不一致")
    n = w * h
    out = bytearray(HEADER + n * 12)
    struct.pack_into("<HH", out, 0, w, h)
    for x in range(w):
        for y in range(h):
            ch = grid[y][x]
            obj = frames.get(ch)
            # .map 按列优先存储：i = x*height + y
            off = HEADER + (x * h + y) * 12
            v = (obj + 1) if obj is not None else 0
            if not walkable.get(ch, True):
                v |= 0x8000
            struct.pack_into("<HHH", out, off, 0, 0, v)
            if ch == "D":
                out[off + 6] = 0x81  # doorIdx = 0x80 | 1
    return bytes(out)


def write_preview(grid: list[str], frames: dict[str, int | None], out: Path) -> None:
    from PIL import Image, ImageDraw
    lib = WIL(DATA, "objects")
    h = len(grid); w = len(grid[0]) if h else 0
    img = Image.new("RGBA", (w * TILE_W, h * TILE_H), (24, 20, 16, 255))
    for y, row in enumerate(grid):
        for x, ch in enumerate(row):
            idx = frames.get(ch)
            if idx is None:
                continue
            r = lib.frame_rgba(idx)
            if not r:
                continue
            fw, fh, rgba = r
            sprite = Image.frombytes("RGBA", (fw, fh), rgba)
            # 与 MapActor 一致：格子左上对齐、底对齐
            img.alpha_composite(sprite, (x * TILE_W, y * TILE_H + TILE_H - fh))
    img.convert("RGB").save(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", required=True, help="AI 输出的语义网格 JSON")
    ap.add_argument("--id", required=True, help="地图 ID（英文/数字，如 MCH01）")
    ap.add_argument("--out", required=True, help="输出目录")
    ap.add_argument("--frames", default=None, help="可选：覆盖材质帧号表的 JSON")
    args = ap.parse_args()

    src = Path(args.json)
    data = json.loads(src.read_text(encoding="utf-8"))
    grid = data["grid"]
    frames = dict(DEFAULT_FRAMES)
    if args.frames:
        frames.update(json.loads(Path(args.frames).read_text(encoding="utf-8")))
    walkable = {k: bool(v.get("walkable", True)) for k, v in data.get("palette", {}).items()}

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    map_path = out / f"{args.id}.map"
    map_path.write_bytes(bake_map(grid, frames, walkable, args.id))

    info = [f"[{args.id}\t{data.get('name', args.id)}]\tFIGHT"]
    for g in data.get("portals", []):
        info.append(f"{args.id} {g.get('x', 0)},{g.get('y', 0)} -> "
                    f"{g.get('toMap', '0')} {g.get('toX', 0)},{g.get('toY', 0)}")
    (out / "MapInfo.txt").write_text("\n".join(info) + "\n", encoding="utf-8")
    write_preview(grid, frames, out / f"{args.id}_preview.png")

    print(f"[bake] {map_path} ({len(grid[0])}x{len(grid)})")
    print(f"[bake] {out / 'MapInfo.txt'}")
    print(f"[bake] {out / (args.id + '_preview.png')}")


if __name__ == "__main__":
    main()
