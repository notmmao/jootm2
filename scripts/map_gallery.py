# -*- coding: utf-8 -*-
"""为批量渲染的地图 PNG 生成 index.html 图册（纯静态，无依赖）。

两个标注维度（都可点击标签过滤）：
1. 来源：新增（参照目录没有同名图，大小写不敏感）/ 已有同名（参照目录已存在）
2. 瓷片兼容性评分（引用的 Tiles/Objects 帧在指定 WIL 源中可解码的比例）：
   - 可用   ≥90%（绿）/ 部分可用 30%~90%（黄）/ 需新瓷片 <30%（红）

评分缓存到 PNG 目录下 scores.json。地图文件在 --maps 指定的暂存目录里查找
（默认 data/tmp/map2010_classic + data/tmp/map2010_overlap，即 map2010 图册）。

用法：
  python scripts/map_gallery.py <png目录> [maps目录逗号分隔] [参照目录] [WIL源目录]
  python scripts/map_gallery.py data/tmp/map2010_png                # map2010 图册（默认）
  python scripts/map_gallery.py data/tmp/anniv10_png \
      data/tmp/anniv10_classic resources/Map \
      client_original/传奇10周年客户端/Data                          # 10周年客户端图册
"""
from __future__ import annotations

import html
import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))

BADGE = {
    'good': ('可用', '#2e7d32'),
    'partial': ('部分可用', '#f9a825'),
    'bad': ('需新瓷片', '#c62828'),
}
SOURCE = {
    'new': ('新增', '#1565c0'),
    'old': ('已有同名', '#607d8b'),
}


def make_libs(tiles_dir: Path):
    """构造指向指定 WIL 源目录的 Libs（只读引用）。"""
    import render_maps

    class DirLibs(render_maps.Libs):
        def wil(self, name):
            if name not in self.wils:
                try:
                    self.wils[name] = render_maps.WIL(tiles_dir, name)
                except FileNotFoundError:
                    self.wils[name] = None
            return self.wils[name]

    return DirLibs()


def score_map(p: Path, libs) -> dict | None:
    data = p.read_bytes()
    if len(data) < 52:
        return None
    w, h = struct.unpack_from('<HH', data, 0)
    cells = w * h
    if not (w and h) or len(data) - 52 not in (cells * 12, cells * 14):
        return None
    k = (len(data) - 52) // cells // 2
    arr = struct.unpack_from('<%dH' % (cells * k), data, 52)
    bg = arr[0::k]
    fr = arr[2::k]
    area = arr[5::k]
    bidx = {v & 0x7FFF for v in bg}
    bidx.discard(0)
    bidx.discard(0x7FFF)
    okr = (sum(1 for i in bidx if libs.frame_rgba('Tiles', i - 1)) / len(bidx)
           ) if bidx else 1.0
    fidx: dict[str, set[int]] = {}
    for v, a in zip(fr, area):
        i = v & 0x7FFF
        a &= 0xFF
        if i:
            fidx.setdefault('Objects' if not a else f'Objects{a + 1}', set()).add(i)
    frn = frr = 0
    for lib, s in fidx.items():
        for i in s:
            frn += 1
            if libs.frame_rgba(lib, i - 1):
                frr += 1
    frr_ratio = frr / frn if frn else 1.0
    score = (okr + frr_ratio) / 2
    grade = 'good' if score >= 0.9 else 'partial' if score >= 0.3 else 'bad'
    return {'bg': round(okr, 2), 'fr': round(frr_ratio, 2), 'grade': grade}


def build_scores(png_dir: Path, map_dirs: list[Path], have: set[str], libs) -> dict[str, dict]:
    lookup: dict[str, Path] = {}
    for d in map_dirs:
        for p in d.glob('*.map'):
            lookup.setdefault(p.stem.lower(), p)
    out: dict[str, dict] = {}
    for png in sorted(png_dir.glob('*.png')):
        stem = png.stem.lower()
        p = lookup.get(stem)
        if p is None:
            continue
        s = score_map(p, libs)
        if s is None:
            continue
        s['src'] = 'old' if f'{stem}.map' in have else 'new'
        out[stem] = s
    return out


def main() -> None:
    png_dir = Path(sys.argv[1])
    map_dirs = [Path(x) for x in sys.argv[2].split(',')] if len(sys.argv) > 2 \
        else [ROOT / 'data' / 'tmp' / 'map2010_classic', ROOT / 'data' / 'tmp' / 'map2010_overlap']
    ref_dir = Path(sys.argv[3]) if len(sys.argv) > 3 else ROOT / 'resources' / 'Map'
    tiles_dir = Path(sys.argv[4]) if len(sys.argv) > 4 else ROOT / 'resources' / 'Data'
    have = {p.name.lower() for p in ref_dir.glob('*.map')}

    cache = png_dir / 'scores.json'
    if cache.is_file():
        scores = json.loads(cache.read_text(encoding='utf-8'))
        print(f'评分缓存: {len(scores)} 条')
    else:
        scores = build_scores(png_dir, map_dirs, have, make_libs(tiles_dir))
        cache.write_text(json.dumps(scores, ensure_ascii=False, indent=0), encoding='utf-8')
        print(f'评分完成: {len(scores)} 条')

    rows = []
    for p in sorted(png_dir.glob('*.png')):
        stem = p.stem.lower()
        info = scores.get(stem, {'grade': 'partial', 'src': 'new', 'bg': '-', 'fr': '-'})
        w, h = struct.unpack_from('>II', p.read_bytes()[:33], 16)
        rows.append((p.name, w, h, p.stat().st_size, info))
    gcnt = {g: sum(1 for r in rows if r[4]['grade'] == g) for g in BADGE}
    scnt = {s: sum(1 for r in rows if r[4]['src'] == s) for s in SOURCE}

    parts = [
        '<!doctype html><meta charset="utf-8"><title>新地图图册</title>',
        '<style>body{background:#111;color:#ddd;font-family:sans-serif;margin:16px}',
        'h2{font-size:18px}h2 b{padding:2px 8px;border-radius:4px;cursor:pointer;user-select:none;font-weight:normal;font-size:13px}',
        'h2 b.off{opacity:.3}',
        '.g{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:12px}',
        '.c{background:#1c1c1c;border-radius:6px;padding:8px;position:relative}',
        'img{width:100%;display:block;border-radius:4px}',
        '.m{font-size:12px;color:#9a9;margin-top:6px;word-break:break-all}',
        '.t{position:absolute;top:12px;padding:2px 8px;border-radius:4px;color:#fff;font-size:12px}',
        '.ts{left:12px}.tg{left:auto;right:12px}</style>',
        f'<h2>新地图渲染图册（{len(rows)} 张） · 来源：'
        + ''.join(f'<b style="background:{c}" class="f" data-k="src" data-g="{g}">{t} {scnt[g]}</b> '
                  for g, (t, c) in SOURCE.items())
        + ' · 瓷片：'
        + ''.join(f'<b style="background:{c}" class="f" data-k="grade" data-g="{g}">{t} {gcnt[g]}</b> '
                  for g, (t, c) in BADGE.items())
        + '</h2><div class=g>',
    ]
    for name, w, h, size, info in rows:
        gt, gc = BADGE[info['grade']]
        st, sc = SOURCE[info['src']]
        kb = size // 1024
        parts.append(
            f'<div class=c data-src="{info["src"]}" data-grade="{info["grade"]}">'
            f'<span class=t ts style="background:{sc}">{st}</span>'
            f'<span class=t tg style="background:{gc}">{gt}</span>'
            f'<a href="{html.escape(name)}" target="_blank">'
            f'<img loading="lazy" src="{html.escape(name)}"></a>'
            f'<div class=m>{html.escape(name)}<br>{w}×{h} · {kb} KB · 背景帧 {info["bg"]} / 前景帧 {info["fr"]}</div></div>')
    parts.append('</div>')
    # 过滤：来源与档位两个独立维度，各维度内单选、再点取消
    parts.append(
        '<script>var sel={src:null,grade:null};'
        'function apply(){document.querySelectorAll(".c").forEach(function(c){'
        'c.style.display=(!sel.src||c.dataset.src===sel.src)&&(!sel.grade||c.dataset.grade===sel.grade)?"":"none"});'
        'document.querySelectorAll("b.f").forEach(function(x){'
        'x.classList.toggle("off",sel[x.dataset.k]&&sel[x.dataset.k]!==x.dataset.g)});}'
        'document.querySelectorAll("b.f").forEach(function(b){b.onclick=function(){'
        'var k=b.dataset.k;sel[k]=(sel[k]===b.dataset.g)?null:b.dataset.g;apply();}});</script>')
    (png_dir / 'index.html').write_text('\n'.join(parts), encoding='utf-8')
    print(f'index.html: {len(rows)} 张（新增 {scnt["new"]} / 已有同名 {scnt["old"]}，双维度过滤）')


if __name__ == '__main__':
    main()
