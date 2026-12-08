# -*- coding: utf-8 -*-
"""Map 2010 格式（GOM 系引擎）→ 经典 12 字节格转换器。

来源格式「.Map 2010 Ver 1.0」与转换公式照抄 GameOfMir 官方转换工具
``D:\\work\\me\\game\\传奇\\mir2-applem2\\GameOfMir\\工具\\新格式地图转换\\FrmMain.pas``
（btn2Click，第 90-146 行）：

- 头部 54 字节：``Title:string[16]``（byte0=长度）+ ``Reserved:LongWord`` +
  ``Width:Word`` + ``Not1:Word`` + ``Height:Word`` + ``Not2:Word`` + 25 字节保留；
  宽高各 XOR $AA38 才是真值。
- 每格 15 字节（TNewMapInfo）：BkImg/BkImgNot/MidImg/FrImg 四个 Word（均 XOR
  $AA38）+ DoorIndex/DoorOffset/AniFrame/AniTick/Area/light/btNot 七个字节。
- BkImgNot XOR $AA38 == $2000 表示该格阻挡 → 置经典格 BkImg 的 $8000 位。
- 其余 6 字节原样搬运，去掉 BkImgNot 与 btNot，正好压成经典 12 字节格
  （BkImg/MidImg/FrImg + DoorIndex/DoorOffset/AniFrame/AniTick/Area/light）。

已验证（data/tmp/probe_release_maps.py，2026-12-08）：转换结果与本项目
resources/Map 已验证可玩的同名图逐字对比，0100.map 270/270、0111.map 357/357
100% 一致；3.map（1000x800）99.2% 一致（91 格边缘差异属版本间内容微调）。

用法：
  python scripts/convert_map2010.py --src "D:/work/me/game/传奇/mir2ServerRelease/Maps" \
      --out data/tmp/map2010_classic            # 只转换本项目没有的新图
  python scripts/convert_map2010.py --src ... --out ... --all   # 含与现有重名的
  python scripts/convert_map2010.py --src ... --out ... --only 3  # 单张调试
"""
from __future__ import annotations

import argparse
import shutil
import struct
from pathlib import Path

XOR = 0xAA38
SIG = b'\x10Map 2010 Ver 1.0'
HEADER_SIZE = 54          # TNewMapHeader = 17+4+2+2+2+2+25
CELL_IN = 15              # TNewMapInfo
CELL_OUT = 12             # 经典 TMapInfo
MAX_DIM = 1000            # FrmMain.pas:123 的尺寸上限


def convert_2010(data: bytes) -> tuple[bytes, int, int] | None:
    """单文件转换。返回 (经典格式 bytes, 宽, 高)；不适用/超限返回 None。"""
    if data[:17] != SIG:
        return None
    if len(data) < HEADER_SIZE:
        return None
    w = struct.unpack_from('<H', data, 21)[0] ^ XOR
    h = struct.unpack_from('<H', data, 25)[0] ^ XOR
    if not (0 < w <= MAX_DIM and 0 < h <= MAX_DIM):
        return None
    cells = w * h
    if len(data) < HEADER_SIZE + cells * CELL_IN:
        return None
    out = bytearray(52 + cells * CELL_OUT)
    struct.pack_into('<HH', out, 0, w, h)
    src = HEADER_SIZE
    dst = 52
    for _ in range(cells):
        bk, bknot, mid, fr = struct.unpack_from('<4H', data, src)
        bk ^= XOR
        if (bknot ^ XOR) == 0x2000:
            bk |= 0x8000
        struct.pack_into('<HHH', out, dst, bk, mid ^ XOR, fr ^ XOR)
        # DoorIndex..light 6 字节原样搬，btNot 丢弃
        out[dst + 6:dst + 12] = data[src + 8:src + 14]
        src += CELL_IN
        dst += CELL_OUT
    return bytes(out), w, h


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--src', required=True, help='原始地图目录')
    ap.add_argument('--out', required=True, help='输出目录（经典 12 字节格）')
    ap.add_argument('--all', action='store_true', help='含与 resources/Map 重名的图')
    ap.add_argument('--overlap', action='store_true',
                    help='只输出与 resources/Map 同名的图（大小写不敏感，Windows 口径）')
    ap.add_argument('--only', default=None, help='只处理指定图号（不含 .map）')
    args = ap.parse_args()

    src = Path(args.src)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    have = {p.name.lower() for p in (Path(__file__).resolve().parent.parent
                                     / 'resources' / 'Map').glob('*.map')}

    conv = skip_have = skip_other = copy = 0
    others: dict[str, int] = {}
    for p in sorted(src.glob('*.map')):
        if args.only and p.stem != args.only:
            continue
        exists = p.name.lower() in have
        if args.overlap and not exists:
            skip_have += 1
            continue
        if not args.all and not args.overlap and exists:
            skip_have += 1
            continue
        data = p.read_bytes()
        res = convert_2010(data)
        if res is None:
            skip_other += 1
            others['2010超限' if data[:17] == SIG else '非2010'] = \
                others.get('2010超限' if data[:17] == SIG else '非2010', 0) + 1
            continue
        body, _w, _h = res
        (out / p.name).write_bytes(body)
        conv += 1
    print(f'转换 {conv}，跳过已有 {skip_have}，跳过其他格式 {skip_other} {others} / 共 {len(list(src.glob("*.map")))}')


if __name__ == '__main__':
    main()
