# -*- coding: utf-8 -*-
"""图标与地图底图：从 WIL 提取物品/技能/怪物/NPC 图标，渲染纯地形地图 PNG。"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _p in (str(ROOT), str(ROOT / 'scripts')):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import render_maps as RM                                     # noqa: E402
from wil_extract import WIL, _png                            # noqa: E402
from wiki.core.data import Data, i, safe_name                # noqa: E402


NPC_PLACEHOLDER = set()
_am = re.search(r'NPC_PLACEHOLDER_APPR = new Set\(\[(.*?)\]\)',
                (ROOT / 'frontend' / 'actor' / 'actorData.mjs').read_text(encoding='utf-8'),
                re.S)
if _am:
    NPC_PLACEHOLDER = {int(x) for x in re.findall(r'\d+', _am.group(1))}


def npc_frames(appr: int) -> tuple[int, int]:
    """NPC 帧：返回 (段首帧, 站姿 dir=4 帧号)。规则照 actorData.mjs getNpcOffset/npcAction。"""
    if appr in NPC_PLACEHOLDER:
        appr = 0
    if 0 <= appr <= 22:
        off = 60 * appr
    elif appr == 23:
        off = 1380
    else:
        off = 1470 + 60 * (appr - 24)
    ma = 'MA51' if appr == 23 else ('MA52' if appr in (24, 25) else 'MA50')
    st, fr, sk = RM.STANDS.get(ma, (0, 4, 6))
    return off, off + st + 4 * (fr + sk)


def sync_icons(d: Data, out: Path, log) -> None:
    ic = out / 'assets' / 'icons'
    for sub in ('items', 'skills', 'mobs', 'npc'):
        p = ic / sub
        p.mkdir(parents=True, exist_ok=True)
        for f in p.iterdir():                    # 清掉旧产物（含历史 ruchu8 图标）
            if f.is_file():
                f.unlink()
    if (ic / 'maps').is_dir():                   # 旧版地图缩略图目录，已被 assets/maps 取代
        for f in (ic / 'maps').iterdir():
            if f.is_file():
                f.unlink()
    d.icons: dict[str, set[int | str]] = {k: set() for k in ('items', 'skills', 'mobs', 'npc')}

    # Looks=0 不是空图标：原版技能书统一用 Items.wil 第 0 帧（一本摊开的书），
    # StdItems 中所有 StdMode=4 的技能书 Looks 都是 0，必须一并提取。
    looks = sorted({i(r['Looks']) for r in d.items if i(r['Looks']) >= 0})
    wil = WIL(ROOT / 'resources' / 'Data', 'Items')
    for lk in looks:
        r = wil.frame_png(lk)
        if r:
            (ic / 'items' / f'{lk}.png').write_bytes(r[0])
            d.icons['items'].add(lk)
    log(f'物品图标: Looks {len(looks)} 种 → 提取 {len(d.icons["items"])}')

    effects = sorted({i(r['Effect']) for r in d.skills})
    mag = WIL(ROOT / 'resources' / 'Data', 'MagIcon')
    for ef in effects:
        r = mag.frame_png(ef * 2)
        if r:
            (ic / 'skills' / f'{ef}.png').write_bytes(r[0])
            d.icons['skills'].add(ef)
    log(f'技能图标: Effect {len(effects)} 种 → 提取 {len(d.icons["skills"])}（帧=Effect×2）')

    # 怪物：appr → MonN.wil 站姿帧（raceImg 决定 stand 段，取同 appr 首个怪物）
    race_of: dict[int, int] = {}
    for r in d.monsters:
        ap = i(r['Appr'])
        if ap > 0:
            race_of.setdefault(ap, i(r['RaceImg']))
    for ap in sorted(race_of):
        icon = RM.monster_icon(ap, race_of[ap], 40, halo=False)
        if icon:
            (ic / 'mobs' / f'{ap}.png').write_bytes(_png(*icon))
            d.icons['mobs'].add(ap)
    log(f'怪物图标: Appr {len(race_of)} 种 → 本地提取 {len(d.icons["mobs"])}')

    # NPC：npc.wil 站姿帧（appr 占位图回退默认外观）
    npc_apprs = sorted({r['appr'] for r in d.npcs} | {0})
    for ap in npc_apprs:
        off, idx = npc_frames(ap)
        frame = RM.LIBS.frame_rgba('npc', idx) or RM.LIBS.frame_rgba('npc', off)
        if frame:
            (ic / 'npc' / f'{ap}.png').write_bytes(_png(*frame))
            d.icons['npc'].add(ap)
    log(f'NPC 图标: Appr {len(npc_apprs)} 种 → 提取 {len(d.icons["npc"])}')


def render_map_images(d: Data, out: Path, log, skip_existing: bool = False) -> None:
    """渲染 map_title 中每张有 .map 的地图。

    底图只画地形，**不再烘焙怪物点**——怪物刷新点与出入口改由地图详情页的
    HTML 覆盖层标注（见 map_detail 的 mark_layer / website_assets 的
    bindMapMarks），可分别显示/隐藏。这样同一张 PNG 可被多种标注方案复用，
    也避免图标互相遮挡地形。
    """
    md = out / 'assets' / 'maps'
    md.mkdir(parents=True, exist_ok=True)
    d.maps_rendered: set[str] = set()
    for mid in d.map_title:
        target = md / f'{safe_name(mid)}.png'
        if skip_existing and target.exists():
            d.maps_rendered.add(mid)
            continue
        png = RM.render_map(mid, [])
        if png:
            target.write_bytes(png)
            d.maps_rendered.add(mid)
    log(f'地图渲染图: {len(d.maps_rendered)} / {len(d.map_title)}（纯地形，标注走 HTML 覆盖层）')
