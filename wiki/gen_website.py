# -*- coding: utf-8 -*-
"""一键生成传奇数据库静态站点（数据 = 任意 gamedata 树，默认当前生效树）。

用法：
  python wiki/gen_website.py                     # 用生效树，输出 data/website/
  python wiki/gen_website.py --tree 176 --out data/website-176   # 副本树各存一份
  python wiki/gen_website.py --open              # 生成后打开首页

产物：纯静态 HTML + assets/（style.css、app.js、图标/地图 PNG），file:// 直接可看。
图标全部本地生成：物品=Items.wil 帧（Looks）；技能=MagIcon.wil 帧（Effect×2，
依据 Delphi 客户端 FState.pas `icon := pm.Def.btEffect * 2`）；怪物=npc/Mon WIL
站姿帧（规则见 scripts/render_maps.py）；地图=scripts/render_maps.py 渲染的
地形图（标注走 HTML 覆盖层，不烘焙进 PNG）。

本文件只做 CLI 编排；实现分层：
  wiki/data/   纯数据表（公式 / 技能系数 / 地图标志 / 召唤兽规则 / 职业与物品口径）
  wiki/core/   数据装载、渲染辅助、图标与地图底图、地图标注覆盖层
  wiki/pages/  各页面域（首页 / 物品 / 技能 / 怪物 / 地图 / NPC / 分布 / 掉落 / 召唤兽 / 本服差异 / 模组）
  wiki/static/ 手工维护页（原样复制进站点）
scripts/ 保留同名薄转发入口供历史调用方使用。
"""
from __future__ import annotations

import argparse
import sys
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from wiki import assets as A                                          # noqa: E402
from wiki.core.data import Data                                       # noqa: E402
from wiki.core.icons import render_map_images, sync_icons             # noqa: E402
from wiki.llms import write_llms                                      # noqa: E402
from wiki.pages.differences import page_differences                   # noqa: E402
from wiki.pages.dist import page_dist                                 # noqa: E402
from wiki.pages.drops import page_drops                               # noqa: E402
from wiki.pages.index import page_index                               # noqa: E402
from wiki.pages.items import page_items                               # noqa: E402
from wiki.pages.maps import page_maps                                 # noqa: E402
from wiki.pages.monsters import page_mon_detail, page_monsters        # noqa: E402
from wiki.pages.mods import page_mods                                 # noqa: E402
from wiki.pages.npcs import page_npcs                                 # noqa: E402
from wiki.pages.skills import page_skills                             # noqa: E402
from wiki.pages.summons import page_summons                           # noqa: E402

PAGES = (page_index, page_items, page_skills, page_monsters, page_mon_detail,
         page_maps, page_npcs, page_dist, page_drops, page_summons,
         page_differences, page_mods)


def resolve_tree(arg: str | None) -> Path:
    if arg:
        p = Path(arg)
        cand = p.resolve() if p.is_absolute() else (ROOT / p).resolve()
        if cand.is_dir():
            return cand
        alt = (ROOT / 'data' / 'gamedata' / arg).resolve()   # 副本树名，如 176
        return alt if alt.is_dir() else cand
    root = 'gamedata'
    for ln in (ROOT / 'config' / 'server.properties').read_text(encoding='utf-8').splitlines():
        if ln.strip().startswith('gamedata.root'):
            root = ln.split('=', 1)[1].strip()
    return (ROOT / root).resolve()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--tree', default=None, help='gamedata 树（默认读生效指针）')
    ap.add_argument('--out', default='data/website', help='输出目录（默认 data/website）')
    ap.add_argument('--skip-existing-maps', action='store_true',
                    help='已有渲染图的地图跳过（快速重建页面时用）')
    ap.add_argument('--no-policy', action='store_true',
                    help='忽略 content_policy.json 剥离，生成原始全集（默认跟随剥离）')
    ap.add_argument('--open', action='store_true', help='生成后打开首页')
    a = ap.parse_args()

    tree = resolve_tree(a.tree)
    p = Path(a.out)
    out = p.resolve() if p.is_absolute() else (ROOT / p).resolve()
    if not (tree / 'mud2' / 'DB' / 'StdItems.csv').exists():
        sys.exit(f'不是有效的 gamedata 树: {tree}')
    policy = None
    if a.no_policy:
        from dataclasses import replace
        from pyserver.content_filter import ContentPolicy
        _loaded = ContentPolicy.load(ROOT)
        policy = replace(_loaded, enabled=False,
                         high_drop=replace(_loaded.high_drop, enabled=False))
    out.mkdir(parents=True, exist_ok=True)
    logs: list[str] = []
    log = logs.append

    log(f'数据树: {tree}')
    d = Data(tree, policy)
    st = d.policy_stat
    if st['policy'] == 'on':
        log(f'内容策略: 剥离 物品{st["items"]} 怪物{st["monsters"]} 地图{st["maps"]} '
            f'刷怪{st["spawns"]} NPC{st["npcs"]}，高爆换表 {len(st["high_drop"])} 只')
    else:
        log('内容策略: 关闭（原始全集）')
    log(f'物品 {len(d.items)} · 技能 {len(d.skills)} · 怪物 {len(d.monsters)} · '
        f'地图 {len(d.map_title)} · 刷怪行 {len(d.spawns)} · 掉落表 {len(d.drops)} · '
        f'NPC {sum(len(v) for v in d.map_npcs.values())}')

    (out / 'assets').mkdir(exist_ok=True)
    (out / 'assets' / 'style.css').write_text(A.CSS, encoding='utf-8')
    (out / 'assets' / 'app.js').write_text(A.JS, encoding='utf-8')
    d.compute_npc_goods()
    log(f'NPC 商品: {len(d.npc_goods)} 个 NPC 有 [goods] 配置，'
        f'共 {sum(len(v) for v in d.npc_goods.values())} 条')
    sync_icons(d, out, log)
    render_map_images(d, out, log, a.skip_existing_maps)

    for page in PAGES:
        page(d, out)

    write_llms(d, out, log)

    # 手工维护页：wiki/static/*.html 原样复制进站点（内容不做动态生成）
    static = HERE / 'static'
    for f in sorted(static.glob('*.html')):
        (out / f.name).write_bytes(f.read_bytes())

    log(f'页面 {sum(1 for _ in out.rglob("*.html"))} 个 · 输出 {out}')
    print('\n'.join(logs))
    if a.open:
        webbrowser.open((out / 'index.html').as_uri())


if __name__ == '__main__':
    main()
