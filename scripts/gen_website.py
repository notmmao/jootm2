# -*- coding: utf-8 -*-
"""一键生成传奇数据库静态站点（数据 = 任意 gamedata 树，默认当前生效树）。

用法：
  python scripts/gen_website.py                     # 用生效树，输出 data/website/
  python scripts/gen_website.py --tree 176 --out data/website-176   # 副本树各存一份
  python scripts/gen_website.py --open              # 生成后打开首页

产物：纯静态 HTML + assets/（style.css、app.js、图标/地图 PNG），file:// 直接可看。
图标全部本地生成：物品=Items.wil 帧（Looks）；技能=MagIcon.wil 帧（Effect×2，
依据 Delphi 客户端 FState.pas `icon := pm.Def.btEffect * 2`）；怪物=npc/Mon WIL
站姿帧（规则见 scripts/render_maps.py）；地图=scripts/render_maps.py 渲染的
地形图（含怪物刷新点标记）。
"""
from __future__ import annotations

import argparse
import ast
import collections
import csv
import html
import math
import re
import struct
import sys
import webbrowser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import website_assets as A                      # noqa: E402
import render_maps as RM                        # noqa: E402
from wil_extract import WIL, _png               # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))                   # 供 compute_npc_goods 导入 pyserver
from pyserver.content_filter import ContentPolicy, filter_drop_tables  # noqa: E402
from pyserver.util import (delphi_round as _round, java_round as _java_round,  # noqa: E402
                           SLAVE_UP_EXP, SLAVE_COLORS)  # noqa: E402


def load_need_exps() -> tuple[int, ...]:
    """从 world.py 的 NEED_EXPS 字面量读取经验表（与火炬 M2Share.pas 逐值一致）。

    不 import pyserver.world：那会连带加载 DB / rare_mob 等运行期模块，
    静态站生成应只依赖可提交的数据源码，避免并行改动阻断重建。
    """
    src = (ROOT / 'pyserver' / 'world.py').read_text(encoding='utf-8')
    for node in ast.parse(src).body:
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == 'NEED_EXPS' for t in node.targets):
            return tuple(ast.literal_eval(node.value))
    raise RuntimeError('pyserver/world.py 中找不到 NEED_EXPS 字面量')


NEED_EXPS = load_need_exps()

ITEM_CAT: dict[int, str] = {5: '武器', 6: '武器', 4: '书'}
ITEM_SUB = {
    0: '药水', 1: '食物', 2: '特殊', 3: '卷轴', 4: '技能书', 5: '武器', 6: '武器',
    7: '传输', 10: '衣服(男)', 11: '衣服(女)', 15: '头盔', 16: '斗笠',
    19: '项链', 20: '项链', 21: '项链', 22: '戒指', 23: '戒指', 24: '手镯',
    25: '护身符', 26: '手镯', 30: '右手', 31: '药包', 36: '书信', 40: '肉类',
    41: '特殊', 42: '材料', 43: '矿石', 44: '材料', 45: '特殊', 46: '凭证',
    47: '货币', 50: '书信', 52: '靴子', 53: '护符', 54: '腰带',
}
for _m in (10, 11, 15, 16, 19, 20, 21, 22, 23, 24, 25, 26, 52, 53, 54):
    ITEM_CAT[_m] = '装备'
for _m in (0, 1, 2, 3, 7, 31, 40):
    ITEM_CAT[_m] = '消耗品'

JOB_NAME = {0: '战士', 1: '法师', 2: '道士'}
NEED_NAME = {0: '等级', 1: '攻击力', 2: '魔法力', 3: '道术力'}
E = html.escape


def norm_item(s: str) -> str:
    return s.replace('（', '(').replace('）', ')').replace(' ', '')


def safe_name(s: str) -> str:
    return re.sub(r'[<>:"/\\|?*]', '_', s).strip() or '_'


def load_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def i(v, default: int = 0) -> int:
    try:
        return int(float(str(v).strip()))
    except (ValueError, TypeError):
        return default


def decode(p: Path) -> str:
    raw = p.read_bytes()
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError:
        return raw.decode('gbk', 'replace')


# ---------------------------------------------------------------- 数据装载

class Data:
    def __init__(self, tree: Path, policy=None):
        self.tree = tree
        self.envir = tree / 'Mir200' / 'Envir'
        # 我本沉默剥离清单，与服务端/balance 同源；传 disabled policy 可看原始全集
        self.policy = policy if policy is not None else ContentPolicy.load(ROOT)
        self.items = load_csv(tree / 'mud2' / 'DB' / 'StdItems.csv')
        self.skills = load_csv(tree / 'mud2' / 'DB' / 'Magic.csv')
        self.monsters = load_csv(tree / 'mud2' / 'DB' / 'Monster.csv')
        self._load_maps()
        self._load_gen()
        self._load_drops()
        self._load_npcs()
        self._apply_policy()
        self.item_by_name = {norm_item(r['Name']): r for r in self.items}
        self.mon_by_name = {r['Name'].strip(): r for r in self.monsters}

    def _apply_policy(self) -> None:
        """按 content_policy.json 剥离私服内容（原始数据文件零改动）。

        与 pyserver/world.py 的 filter_world 同口径：
        - items/monsters/maps/npcs=不再出现；刷怪表去掉被剥离的怪与图；
        - high_drop.reset=怪照常出现，只把掉落表换成基线怪的。
        """
        p = self.policy
        if not p.enabled:
            self.policy_stat = {'policy': 'off'}
            return
        stat = dict(policy='on', items=0, monsters=0, maps=0, spawns=0,
                    npcs=0, high_drop=[])

        before = len(self.items)
        self.items = [r for r in self.items if not p.drop_item(r['Name'].strip())]
        stat['items'] = before - len(self.items)
        before = len(self.monsters)
        self.monsters = [r for r in self.monsters if not p.drop_monster(r['Name'].strip())]
        stat['monsters'] = before - len(self.monsters)

        # 地图：图号 / 标题双判，同时清掉指向被剥离图的传送门
        drop_maps = {mid for mid, title in self.map_title.items()
                     if p.drop_map(mid, title)}
        for mid in drop_maps:
            self.map_title.pop(mid, None)
        self.gates = [g for g in self.gates
                      if g[0] not in drop_maps and g[3] not in drop_maps]
        self.gates_from = collections.defaultdict(list)
        self.gates_to = collections.defaultdict(list)
        for g in self.gates:
            self.gates_from[g[0]].append(g)
            self.gates_to[g[3]].append(g)
        stat['maps'] = len(drop_maps)

        # 刷怪：去掉被剥离的怪 / 图，重建三张派生索引
        before = len(self.spawns)
        self.spawns = [s for s in self.spawns
                       if s[0] not in drop_maps and not p.drop_monster(s[1])]
        stat['spawns'] = before - len(self.spawns)
        self.mon_spawn = collections.defaultdict(list)
        self.mon_map_total = collections.defaultdict(lambda: collections.defaultdict(int))
        self.map_spawn = collections.defaultdict(lambda: collections.defaultdict(int))
        self.map_spawn_iv = collections.defaultdict(
            lambda: collections.defaultdict(set))
        for mid, mon, cnt, x, y, iv in self.spawns:
            self.mon_spawn[mon].append((mid, x, y, cnt))
            self.mon_map_total[mon][mid] += cnt
            self.map_spawn[mid][mon] += cnt
            if iv > 0:
                self.map_spawn_iv[mid][mon].add(iv)

        # 掉落：先去被剥离怪，再按黑名单换基线表，最后过滤条目里的私服物品
        self.drops = {m: es for m, es in self.drops.items() if not p.drop_monster(m)}
        self.drops, stat['high_drop'] = filter_drop_tables(p, self.drops)
        for mon, entries in list(self.drops.items()):
            kept = [e for e in entries if not p.drop_item(e[1].strip())]
            if len(kept) != len(entries):
                self.drops[mon] = kept
        self.drops = {m: es for m, es in self.drops.items() if es}
        self.item_dropped_by = collections.defaultdict(list)
        for mon, entries in self.drops.items():
            for rate, item, _qty in entries:
                self.item_dropped_by[norm_item(item)].append((mon, rate))

        # NPC：重建两张派生索引
        before = len(self.npcs)
        self.npcs = [r for r in self.npcs if not p.drop_npc(r['name'], r['script'])]
        stat['npcs'] = before - len(self.npcs)
        self.map_npcs = collections.defaultdict(list)
        self.npc_by_name = collections.defaultdict(list)
        for r in self.npcs:
            self.map_npcs[r['map']].append((r['name'], r['x'], r['y']))
            self.npc_by_name[r['name']].append(r)
        self.policy_stat = stat

    def _load_maps(self) -> None:
        self.map_title: dict[str, str] = {}
        self.map_flags: dict[str, list[str]] = {}
        self.gates: list[tuple[str, int, int, str, int, int]] = []
        for ln in decode(self.envir / 'MapInfo.txt').splitlines():
            ln = ln.strip()
            if ln.startswith(';'):                  # 注释行（含 ";->" 形式的废弃传送点）
                continue
            if ln.startswith('['):
                close = ln.find(']')
                if close < 0:
                    continue
                kv = ln[1:close].strip().split(None, 1)
                self.map_title[kv[0]] = kv[1].strip() if len(kv) > 1 else kv[0]
                tail = ln[close + 1:].strip()       # ] 后的标志段（与 pyserver gamedata 同口径）
                if tail:
                    seen: list[str] = []
                    for tok in tail.split():
                        tok = tok.upper()
                        if tok not in seen:
                            seen.append(tok)
                    self.map_flags[kv[0]] = seen
            elif '->' in ln:
                left, right = ln.split('->', 1)
                s, d = left.strip().split(), right.strip().split()
                if len(s) >= 2 and len(d) >= 2 and ',' in s[1] and ',' in d[1]:
                    sx, sy = (i(x) for x in s[1].split(',', 1))
                    dx, dy = (i(x) for x in d[1].split(',', 1))
                    self.gates.append((s[0], sx, sy, d[0], dx, dy))
        self.gates_from: dict[str, list] = collections.defaultdict(list)
        self.gates_to: dict[str, list] = collections.defaultdict(list)
        for g in self.gates:
            self.gates_from[g[0]].append(g)
            self.gates_to[g[3]].append(g)
        self.map_size: dict[str, tuple[int, int]] = {}
        mdir = ROOT / 'resources' / 'Map'
        if mdir.is_dir():
            lower = {p.name.lower(): p for p in mdir.glob('*.map')}
            for mid in self.map_title:
                p = lower.get(f'{mid}.map'.lower())
                if p is None:
                    continue
                with p.open('rb') as f:
                    head = f.read(4)
                if len(head) == 4:
                    w, h = struct.unpack_from('<HH', head, 0)
                    if w and h:
                        self.map_size[mid] = (w, h)

    def _load_gen(self) -> None:
        # 第 6 位 = MonGen 第 7 列 ZenTime（分钟），Wiki 地图页/标注要显示刷新时间
        self.spawns: list[tuple[str, str, int, int, int, int]] = []  # 图 怪 数量 x y 分钟
        for ln in decode(self.envir / 'MonGen.txt').splitlines():
            p = ln.split()
            if len(p) >= 6 and not ln.lstrip().startswith(';'):
                self.spawns.append((p[0], p[3], i(p[5]), i(p[1]), i(p[2]),
                                    i(p[6]) if len(p) > 6 else 0))
        self.mon_spawn: dict[str, list[tuple[str, int, int, int]]] = \
            collections.defaultdict(list)
        self.mon_map_total: dict[str, dict[str, int]] = collections.defaultdict(
            lambda: collections.defaultdict(int))
        self.map_spawn: dict[str, dict[str, int]] = collections.defaultdict(
            lambda: collections.defaultdict(int))
        self.map_spawn_iv: dict[str, dict[str, set[int]]] = collections.defaultdict(
            lambda: collections.defaultdict(set))
        for mid, mon, cnt, x, y, iv in self.spawns:
            self.mon_spawn[mon].append((mid, x, y, cnt))
            self.mon_map_total[mon][mid] += cnt
            self.map_spawn[mid][mon] += cnt
            if iv > 0:
                self.map_spawn_iv[mid][mon].add(iv)

    def _load_drops(self) -> None:
        self.drops: dict[str, list[tuple[str, str, int]]] = {}
        d = self.envir / 'MonItems'
        if d.is_dir():
            for p in sorted(d.glob('*.txt')):
                entries = []
                for ln in decode(p).splitlines():
                    t = ln.strip()
                    if not t or t.startswith(';'):
                        continue
                    tk = t.split()
                    if len(tk) >= 2 and '/' in tk[0]:
                        entries.append((tk[0], tk[1], i(tk[2], 1) if len(tk) > 2 else 1))
                if entries:
                    self.drops[p.stem.strip()] = entries
        self.item_dropped_by: dict[str, list[tuple[str, str]]] = \
            collections.defaultdict(list)
        for mon, entries in self.drops.items():
            for rate, item, _qty in entries:
                self.item_dropped_by[norm_item(item)].append((mon, rate))

    def _load_npcs(self) -> None:
        """NPC 全量列表（列义同 pyserver/world_extra.load_npc_spawns）。

        Npcs.txt:    名称 代码 地图 x y 范围 图标
        MerChant.txt: 脚本 地图 x y 名称 数量 图标 刷新时间
        """
        self.npcs: list[dict] = []
        self.map_npcs: dict[str, list[tuple[str, int, int]]] = \
            collections.defaultdict(list)

        def rows(name: str, merchant: bool) -> None:
            p = self.envir / name
            if not p.exists():
                return
            for ln in decode(p).splitlines():
                t = ln.strip()
                if not t or t.startswith(';'):
                    continue
                tk = t.split()
                if len(tk) < 7:
                    continue
                rec = dict(merchant=merchant, appr=i(tk[6]))
                if merchant:
                    rec.update(name=tk[4], script=tk[0], map=tk[1],
                               x=i(tk[2]), y=i(tk[3]))
                else:
                    rec.update(name=tk[0], script=tk[0], map=tk[2],
                               x=i(tk[3]), y=i(tk[4]))
                self.npcs.append(rec)
                self.map_npcs[rec['map']].append((rec['name'], rec['x'], rec['y']))
        rows('Npcs.txt', False)
        rows('MerChant.txt', True)
        self.npc_by_name: dict[str, list[dict]] = collections.defaultdict(list)
        for r in self.npcs:
            self.npc_by_name[r['name']].append(r)

    def compute_npc_goods(self) -> None:
        """按服务端同款逻辑算出 NPC 售卖物（含 Gee 子脚本回退与 1.1×倍率）。"""
        from types import SimpleNamespace
        from pyserver.npc_script import load_script, NpcScriptEngine

        def item_tpl(name):
            for r in self.items:
                if r['Name'] == name:
                    # 字段口径须与 pyserver.item_template_by_name 一致：
                    # §178 起 npc_script.goods() 会读 looks/stdMode/dc 等属性
                    # （商店货悬停展示），早期 shim 只给 index/name/price 会 AttributeError。
                    return SimpleNamespace(
                        index=i(r['Idx']), name=name, price=i(r['Price']),
                        looks=i(r.get('Looks', 0)), stdMode=i(r.get('StdMode', 0)),
                        shape=i(r.get('Shape', 0)), weight=i(r.get('Weight', 0)),
                        duraMax=i(r.get('DuraMax', 0)),
                        dcMin=i(r.get('DcMin', 0)), dcMax=i(r.get('DcMax', 0)),
                        mcMin=i(r.get('McMin', 0)), mcMax=i(r.get('McMax', 0)),
                        scMin=i(r.get('ScMin', 0)), scMax=i(r.get('ScMax', 0)),
                        acMin=i(r.get('AcMin', 0)), acMax=i(r.get('AcMax', 0)),
                        macMin=i(r.get('MacMin', 0)), macMax=i(r.get('MacMax', 0)),
                        needLevel=i(r.get('NeedLevel', 0)),
                        specialPwr=i(r.get('SpecialPwr', 0)),
                        aniCount=i(r.get('AniCount', 0)),
                        itemDesc=r.get('ItemDesc', ''),
                    )
            return None

        world = SimpleNamespace(config=SimpleNamespace(envir_dir=self.envir),
                                item_template_by_name=item_tpl)
        engine = NpcScriptEngine(world)
        cache: dict[tuple[str, str, bool], list[dict]] = {}
        self.npc_goods: dict[str, list[dict]] = {}
        for r in self.npcs:
            key = (r['script'], r['map'], r['merchant'])
            if key not in cache:
                d = self.envir / ('Market_Def' if r['merchant'] else 'Npc_Def')
                script = load_script(d, r['script'], r['map'])
                cache[key] = engine.goods(SimpleNamespace(script=script)) if script else []
            if cache[key]:
                merged = self.npc_goods.setdefault(r['name'], [])
                seen = {(g['name'], g['price']) for g in merged}
                merged.extend(g for g in cache[key] if (g['name'], g['price']) not in seen)

    # -- 显示口径
    def item_cat(self, r: dict) -> tuple[str, str]:
        m = i(r['StdMode'])
        return ITEM_CAT.get(m, '杂项'), ITEM_SUB.get(m, f'类型{m}')

    @staticmethod
    def item_attr(r: dict) -> str:
        if i(r['StdMode']) in (0, 1):
            # 药水/食物：AC = 回血值，MAC = 回魔值（原版药水宏的定义，不是防御）
            heal, mana = i(r['AcMin']), i(r['MacMin'])
            return ' · '.join(x for x in
                              (f'回血 {heal}' if heal else '',
                               f'回魔 {mana}' if mana else '') if x) or '—'
        parts = []
        for label, a, b in (('防', 'AcMin', 'AcMax'), ('魔防', 'MacMin', 'MacMax'),
                            ('攻', 'DcMin', 'DcMax'), ('魔', 'McMin', 'McMax'),
                            ('道', 'ScMin', 'ScMax')):
            lo, hi = i(r[a]), i(r[b])
            if lo or hi:
                parts.append(f'{label} {lo}-{hi}' if lo != hi else f'{label} {lo}')
        return ' · '.join(parts) or '—'

    @staticmethod
    def item_need(r: dict) -> str:
        need, lv = i(r['Need']), i(r['NeedLevel'])
        return f'{NEED_NAME.get(need, "需求" + str(need))} {lv}' if lv else ''

    def map_name(self, mid: str) -> str:
        return self.map_title.get(mid) or f'图{mid}'


# ---------------------------------------------------------------- 图标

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


# ---------------------------------------------------------------- 渲染辅助

NUM_HEAD = {'等级', 'HP', 'MP', '经验', '攻', '防', '魔防', '魔', '道', '重量', '耐久',
            '价格', '威力', '需求L1', '需求L2', '需求L3', '延迟', '数量', '刷怪',
            '序号', 'X', 'Y', '间隔', '掉落种类', '来源数', '计算后爆率'}


def ic_img(src, cls: str = 'icon') -> str:
    if not src:
        return '<span class="icon"></span>'
    return '<img class="' + cls + '" loading="lazy" src="' + src + '" alt="">'


def chip(text: str, note: str = '', href: str | None = None) -> str:
    inner = E(text) + ('<i>' + E(note) + '</i>' if note else '')
    tag = 'a href="' + href + '"' if href else 'span'
    close = 'a' if href else 'span'
    return f'<{tag} class="chip">{inner}</{close}>'


def icon_chip(icon_src: str, name: str, note: str = '', href: str | None = None) -> str:
    """带图标的 chip：图标是已构造好的 <img> HTML，不转义；名称/备注仍转义。"""
    inner = (ic_img(icon_src, 'icon sm') if icon_src else '') + E(name)
    inner += ('<i>' + E(note) + '</i>' if note else '')
    tag = 'a href="' + href + '"' if href else 'span'
    close = 'a' if href else 'span'
    return f'<{tag} class="chip">{inner}</{close}>'


def drop_chip(icon_src: str, name: str, raw: str, qty: int, key: str,
              href: str | None = None) -> str:
    """掉落 chip：原表写法常显，计算后爆率默认隐藏，搜索命中才由前端显示。

    key = 命中词（按怪物表含怪名+物品名），data-v = 数值供前端填入爆率列。
    """
    inner = (ic_img(icon_src, 'icon sm') if icon_src else '') + E(name)
    note = E(raw) + ('×' + str(qty) if qty != 1 else '')
    note += ('<em class="rate" data-v="' + f'{_calc_rate(raw):.6f}'
             + '" data-k="' + E(key.lower()) + '" data-text="' + E(_rate_text(raw))
             + '"> · ' + E(_rate_text(raw)) + '</em>')
    inner += '<i>' + note + '</i>'
    tag = 'a href="' + href + '"' if href else 'span'
    close = 'a' if href else 'span'
    return f'<{tag} class="chip">{inner}</{close}>'


def table(headers: list[str], rows: list[str], row_attr: bool = True,
          extra_attrs: str = '') -> str:
    ths = []
    for idx, h in enumerate(headers):
        cls = 'wico' if (idx == 0 and h == '') else ('num' if h in NUM_HEAD else '')
        ths.append('<th data-k="' + E(h) + '"'
                   + (f' class="{cls}"' if cls else '') + '>' + E(h) + '</th>')
    rtag = ' data-row' if row_attr else ''
    return ('<table data-sortable' + extra_attrs + '><thead><tr>' + ''.join(ths) + '</tr></thead>'
            '<tbody' + rtag + '>' + ''.join(rows) + '</tbody></table>')


def toolbar(placeholder: str, tabs: list[tuple[str, str]] | None = None) -> str:
    t = ''
    if tabs:
        t = '<div class="tabs">' + ''.join(
            '<span class="tab' + (' on' if k == 'all' else '') + '" data-cat="'
            + k + '">' + E(n) + '</span>' for k, n in tabs) + '</div>'
    return ('<div class="toolbar"><input id="filter" type="search" placeholder="'
            + E(placeholder) + '">' + t + '</div>')


def rel(path_from_root: str, depth: int) -> str:
    return '../' * depth + path_from_root


def map_link(d: Data, mid: str, prefix: str) -> str:
    """目标页存在才给链接（NPC/刷怪/传送表里常出现 MapInfo 未登记的图号）。"""
    if mid in d.map_title:
        return '<a href="' + prefix + safe_name(mid) + '.html">' + E(d.map_name(mid)) + '</a>'
    return E(d.map_name(mid))


def mon_link(d: Data, name: str, prefix: str) -> str:
    if name in d.mon_by_name:
        return '<a href="' + prefix + safe_name(name) + '.html">' + E(name) + '</a>'
    return E(name)


# ---------------------------------------------------------------- 三职业基础数据
# 权威蓝本：火炬源码 Source/M2Server/ObjBase.pas:4159-4222 `RecalcLevelAbilitys`
# 的 $ELSE 分支（M2Server.cfg 未定义 FOR_ABIL_POINT，奖励点分支未编译）。
# 升级是「按新等级整表重算」，不是每级固定加几点；Round 必须走 Delphi 银行家舍入。
JOB_NAME_LIST = ((0, '战士'), (1, '法师'), (2, '道士'))
WEIGHT_DIV = (3, 5, 4)      # MaxWeight   = 50 + Round(L²/div)
WEAR_DIV = (20, 100, 50)    # MaxWearWeight = 15 + Round(L²/div)
HAND_DIV = (13, 90, 42)     # MaxHandWeight = 12 + Round(L²/div)，战士 255 封顶


def job_growth(job: int, level: int) -> dict[str, int | tuple[int, int]]:
    """按火炬源码推导某职业某等级的基础属性（不含装备、Buff、奖励点）。"""
    L = level
    if job == 0:
        hp = 14 + _round((L / 4 + 4.5 + L / 20) * L)
        mp = 11 + _round(L * 3.5)
        dc = (max(L // 5 - 1, 1), max(1, L // 5))
        mc = sc = (0, 0)
        ac, mac = (0, L // 7), (0, 0)
    elif job == 1:
        hp = 14 + _round((L / 15 + 1.8) * L)
        mp = 13 + _round((L / 5 + 2) * 2.2 * L)
        n = L // 7
        dc = mc = (max(n - 1, 0), max(1, n))
        sc, ac, mac = (0, 0), (0, 0), (0, 0)
    else:
        hp = 14 + _round((L / 6 + 2.5) * L)
        mp = 13 + _round((L / 8) * 2.2 * L)
        n = L // 7
        dc = (max(n - 1, 0), max(1, n))
        mc, ac = (0, 0), (0, 0)
        sc = dc
        n = _round(L / 6)
        mac = (n // 2, n + 1)
    return {'hp': hp, 'mp': mp, 'dc': dc, 'mc': mc, 'sc': sc, 'ac': ac, 'mac': mac,
            'weight': 50 + _round((L / WEIGHT_DIV[job]) * L),
            'wear': 15 + _round((L / WEAR_DIV[job]) * L),
            'hand': min(255, 12 + _round((L / HAND_DIV[job]) * L))}


def rng_text(v: tuple[int, int]) -> str:
    return '0' if v == (0, 0) else f'{v[0]}-{v[1]}'


def job_basics() -> str:
    """首页三段：初始属性 / 升级提升 / 升级经验表。"""
    init_rows = []
    for jid, jn in JOB_NAME_LIST:
        s = job_growth(jid, 1)
        init_rows.append('<tr><td>' + jn + '</td>'
                         + ''.join('<td class="num">' + str(k) + '</td>'
                                   for k in (s['hp'], s['mp'], rng_text(s['dc']),
                                             rng_text(s['mc']), rng_text(s['sc']),
                                             rng_text(s['ac']), rng_text(s['mac']),
                                             s['weight'], s['wear'], s['hand']))
                         + '</tr>')
    init_tbl = table(['职业', 'HP', 'MP', '攻击 DC', '魔法 MC', '道术 SC', '防御 AC',
                      '魔防 MAC', '负重', '穿戴', '腕力'], init_rows)

    formula_rows = [
        '<tr><td>战士</td><td class="attr">14 + Round((L/4 + 4.5 + L/20)×L)</td>'
        '<td class="attr">11 + Round(3.5×L)</td>'
        '<td class="attr">DC = max(L div 5 − 1, 1) ~ max(1, L div 5)；AC 上限 L div 7</td></tr>',
        '<tr><td>法师</td><td class="attr">14 + Round((L/15 + 1.8)×L)</td>'
        '<td class="attr">13 + Round((L/5 + 2)×2.2×L)</td>'
        '<td class="attr">DC / MC = max(n−1, 0) ~ max(1, n)，n = L div 7</td></tr>',
        '<tr><td>道士</td><td class="attr">14 + Round((L/6 + 2.5)×L)</td>'
        '<td class="attr">13 + Round((L/8)×2.2×L)</td>'
        '<td class="attr">DC / SC 同上（n = L div 7）；MAC = Round(L/6) div 2 ~ +1</td></tr>',
    ]
    formula_tbl = table(['职业', '最大 HP 公式', '最大 MP 公式', '攻魔道 / 防具属性'], formula_rows)

    lv_samples = (1, 2, 5, 10, 20, 30, 40)
    grow_rows = []
    for L in lv_samples:
        row = ['<tr><td class="num" data-v="' + str(L) + '">' + str(L) + '</td>']
        for jid, _ in JOB_NAME_LIST:
            s = job_growth(jid, L)
            main = ('dc', 'mc', 'sc')[jid]
            row += ['<td class="num">' + str(s['hp']) + '</td>',
                    '<td class="num">' + str(s['mp']) + '</td>',
                    '<td class="num">' + rng_text(s[main]) + '</td>']
        grow_rows.append(''.join(row) + '</tr>')
    grow_tbl = table(['等级', '战 HP', '战 MP', '战 攻', '法 HP', '法 MP', '法 魔',
                      '道 HP', '道 MP', '道 道'], grow_rows)

    cum = 0
    exp_rows = []
    for lv, need in enumerate(NEED_EXPS, start=1):
        cum += need
        exp_rows.append('<tr><td class="num" data-v="' + str(lv) + '">' + str(lv) + '</td>'
                        '<td class="num" data-v="' + str(need) + '">' + f'{need:,}' + '</td>'
                        '<td class="num" data-v="' + str(cum) + '">' + f'{cum:,}' + '</td></tr>')
    exp_tbl = table(['等级', '本级所需经验', '累计经验（从 1 级起）'], exp_rows)
    marks = ' · '.join(f'Lv{n} {NEED_EXPS[n-1]:,}' for n in (10, 20, 30, 40, 50))

    return f"""
<h2>三职业基础数据</h2>
<p class="sub">按原版 1.76（火炬源码）公式推导：<code>ObjBase.pas:4159-4222 RecalcLevelAbilitys</code>
取 <code>$ELSE</code> 分支（cfg 未开 <code>FOR_ABIL_POINT</code>）；<code>Round</code> 为 Delphi 银行家舍入。
<b>升级不回满血蓝</b>，只按新等级整表重算属性（<code>ObjBase.pas:4219-4220</code>）。
<b>注意</b>：这是原版口径；本服当前 HP/MP 用 +3/+2 线性近似、攻魔道不随等级增长，与本表不完全一致。</p>
<h3>初始属性（Lv1）</h3>
<div class="tblscroll">{init_tbl}</div>
<h3>升级带来的提升</h3>
<p class="sub">HP / MP / 攻魔道按等级重算（阶梯式增长，非每级固定）；负重 = 50 + Round(L²/div)，div 战士 3 / 法师 5 / 道士 4；穿戴 divisor 20 / 100 / 50、腕力 divisor 13 / 90 / 42（战士腕力 255 封顶）。</p>
<div class="tblscroll">{formula_tbl}</div>
<p class="sub">代入公式得到的关键等级数值（不含装备）：</p>
<div class="tblscroll">{grow_tbl}</div>
<h3>升级所需经验</h3>
<p class="sub">原版写死 101 项常量表 <code>M2Share.pas:71-176 NEEDEXPS</code>，无公式；<code>NEEDEXPS[n]</code> = 从 n 级升到 n+1 级所需经验，<b>不是累计值</b>。本服 <code>pyserver.world.NEED_EXPS</code> 与之逐值一致。关键节点：{marks}。</p>
<details><summary>展开完整经验表（1–101 级）</summary><div class="tblscroll">{exp_tbl}</div></details>
"""


# ---------------------------------------------------------------- 游戏公式总览
# 数据来源：火炬 Delphi 蓝本（权威）+ pyserver 现行实现；全部由本脚本渲染，
# 不手改 HTML。「本服状态」列区分原版一致 / 本服差异 / 仅配置 / 未实现。
FSTATE = {
    'same': ('原版一致', 'ok'), 'diff': ('本服差异', 'warn'),
    'cfg': ('本服配置', 'cfg'), 'todo': ('服务端未实现', 'todo'),
}


def _frow(name: str, expr: str, note: str, status: str) -> str:
    label, cls = FSTATE[status]
    return ('<tr><td>' + E(name) + '</td><td class="attr"><code>' + E(expr)
            + '</code></td><td>' + E(note) + '</td><td><span class="fst fst-'
            + cls + '">' + label + '</span></td></tr>')


FORMULA_GROUPS = [
    ('掷点与舍入', '所有战斗/掉落公式的公共口径；同一符号在不同源码里含义可能不同（见「本服状态」）。', [
        ('Random(n)', 'Random(n) → 0 … n−1；n≤0 时取 0', 'Object Pascal 语义；全服通用（world.delphi_random）', 'same'),
        ('Delphi Round', 'Round(x) 银行家舍入：2.5→2、3.5→4', '成长 / 治愈 / 买价 / 武炼；util.delphi_round', 'same'),
        ('Java Math.round', 'floor(x + 0.5)', '技能公式从 Java 移植时的舍入口径；util.java_round', 'diff'),
        ('GetAttackPower', 'base + Random(nPower + 1)', '幸运>0 时 1/(10−min(9,L)) 取上限；L<0 时 1/(10−max(0,−L)) 取下限；ObjBase.pas:2416', 'same'),
        ('MPow（技能基础威力）', 'Power + Random(MaxPower − Power)', '上界不含；Magic.csv 中 Power=MaxPower 的技能恒定；Magic.pas:230', 'same'),
        ('GetPower', 'Round(n / 4 × (lv+1)) + DefPower + Random(DefMaxPower − DefPower)', '技能最高 3 级（btTrainLv=3 → 除 4）；Magic.pas:234', 'same'),
        ('GetPower13', 'Round(n/3 + (2n/3)/4 × (lv+1)) + DefPower + Random(DefMaxPower − DefPower)', '1/3 固定 + 2/3 随技能等级；毒、盾、隐身、召唤；Magic.pas:238', 'same'),
        ('GetRPow(lo,hi)', 'lo + Random(hi − lo + 1)；hi≤lo 取 lo', '属性区间随机；Magic.pas:247', 'same'),
        ('技能耗蓝', 'Math.round(Spell / 4 × (lv+1)) + DefSpell', '施法成功即扣；handlers_combat.spell_cost', 'same'),
    ]),
    ('物理攻击与命中', '玩家命中/敏捷按「基础 + 装备 + 技能」算；怪物直接取 Monster.csv 的 Hit / Speed。', [
        ('命中点 Hit', '5 + 装备准确 + Σ Round(技能系数 × lv)', 'DEFHIT=5；基本剑术 9/3、精神力战法 8/3、攻杀剑术 3/3；本服无加点系统；ObjBase.pas:3395/18563', 'same'),
        ('敏捷 Speed', '15 + 装备敏捷（道士另 +3）', 'DEFSPEED=15；怪物取 Monster.csv.Speed；ObjBase.pas:3394/18565', 'same'),
        ('近战命中', '目标命中点>0 且 命中点 < Random(目标敏捷) → MISS', '命中点 ≥ 敏捷−1 必中；MISS 照发动作但不结算伤害；ObjBase.pas:22240', 'same'),
        ('正向命中', 'Random(目标敏捷) < 命中点', '刺杀/半月副目标、怪物远程；原版两种写法并存；ObjBase.pas:21978', 'same'),
        ('普通攻击伤害', 'max(1, DC掷点 − 目标AC)', 'DC掷点走 GetAttackPower；怪物 AC 取模板，玩家走受击磨损链', 'same'),
        ('烈火剑法（26）', 'dam + Round(dam × (4 + 4×lv) / 10)', 'ObjBase.pas:5372；必须用 Delphi Round，截断会让 2/3 级各少 1 点', 'same'),
        ('攻杀剑术（7）', '每 (7 − lv) 刀触发一次：dam + (5 + lv)', '触发点 Random(7−lv)；handlers_combat._sword_flag', 'same'),
        ('刺杀剑术（12）副目标', 'max(1, Math.round(dam / 5 × (lv + 2)))', '隔格目标，每个目标单独掷正向命中；ObjBase.pas:21986', 'same'),
        ('半月弯刀（25）副目标', 'max(1, Math.round(dam / 13 × (lv + 2)))', '身前/侧后三个方向，副目标不加熟练度', 'same'),
        ('绿毒增伤', 'Round(dmg × 1.2)', '目标带 POISON_DAMAGEARMOR 状态时生效', 'same'),
        ('吸血 / 麻痹', '吸血 = Math.round(dmg × 吸血% / 100)；麻痹 15% 概率定身 2 秒', '装备特效参数来自 config；world / handlers_combat', 'cfg'),
        ('武器磨损', '攻击：Random(5)+2 − Strong；挨打：衣服 Random(10)+5、其他槽 1/8 概率', '扣到 0 直接损毁清槽；节流 Round(持久/1000) 才发同步；ObjBase.pas:5187/3464', 'same'),
        ('野蛮冲撞（27）', '(1+L)×4 + Random((1+L)×5) − 目标AC，L = damage_level', '3/4/5 格位移；推人判定 Random(20)<6+3lv+(人物等级−目标等级)；ObjBase.pas:5788', 'same'),
    ]),
    ('法术与状态', 'MAC 在法术路径只做减伤、不闪避；魔法命中另按 AntiMagic 判定。', [
        ('魔法命中闸门', 'Random(10) ≥ AntiMagic', '怪物 AntiMagic=1 → 90%；玩家项链魔法躲避直接降低该值', 'same'),
        ('魔法减伤', 'max(0, dmg − (MAC_lo + Random(MAC_hi − MAC_lo + 1)))', 'GetMagStruckDamage；ObjBase.pas:22441', 'same'),
        ('魔法盾减伤', '剩余伤害 × 15 × (盾等级+1) %：Lv1/2/3/4 = 15/30/45/60%', '火炬源码为 (lv+2)×8% = 16/24/32/40%；本服按官服手感取 15×；world.mag_struck_damage', 'diff'),
        ('魔法盾持续（31）', 'GetPower(Random(MC) + 15) 秒', 'Magic.pas:568；盾未到期不能重复施放', 'same'),
        ('对怪魔法折减', '延迟魔法 race≥50 先 Round(pwr÷1.2) 再减 MAC（怪比玩家少吃魔法）；雷电术对不死系 ×1.5', 'RC_ANIMAL=50；ObjBase.pas:4577-4578（用户 12-01 按原版把旧 ×1.2 还原为 ÷1.2）', 'same'),
        ('治愈术（2）/ 群疗（29）', 'GetAttackPower(GetPower(MPow) + SC_lo×2, (SC_hi−SC_lo)×2 + 1)，入池上限 300', '取 SC 下限×2；玩家走 inc_healing 池分拍回复；Magic.pas:308/533', 'same'),
        ('施毒术（6）', 'n = GetPower13(40/30) + Random(SC区间)×2；每跳伤害 = Round(lv/3 × n/10)+1；2.5 秒一跳，跳数 = Round(n×1000/2500)', '灰粉=绿毒掉血，黄粉=红毒增伤 n 秒；抗毒判定 Random(antiPoison+7)>6 则抵抗', 'same'),
        ('灵魂火符（13）', 'GetPower13(60) + SC_lo×10，随机段 = (SC_hi−SC_lo)+1', '走道术 SC，无不死系加成；Magic.pas:286', 'same'),
        ('幽灵盾（14）/ 战甲（15）', '时长 n = GetPower13(60) + SC_lo×10 + Random(SC区间)；加成 2 + 等级//7', '加 MAC / AC 两种状态可并存、只延长不缩短', 'same'),
        ('困魔咒（16）', 'n = GetPower13(40) + Random(SC区间)×3；3×3 内 Random(4)+人物等级−1 > 怪等级才定住', '任一目标失败整体失败', 'same'),
        ('隐身术（18/19）', 'n = GetPower13(30) + Random(SC区间)×3 秒；清 9 格内以自己为目标的仇恨', '19 对 3×3 队友；移动/攻击立刻破除', 'same'),
        ('火墙（22）', '伤害 = magic_power（MC 掷点）；持续 = GetPower(10) + (Random(MC)>>1) 秒', '十字 5 格；Magic.pas:501', 'same'),
        ('圣言术（32）', 'Random(2)+人物等级−1 > 目标等级 且 Random(100) < lv×8−lv+15+(人物等级−目标等级) → 秒杀', '仅不死系且目标等级 < 55；火炬上限 50，本服按官服取 55', 'diff'),
        ('诱惑之光（20）', '入门 Random(4−lv)=0；成功率 1/(2×max(2,目标HP//100))；奴隶池上限固定 5、目标≤50 级、非不死系', '定身 Random(lv×5+10) 秒；与骷髅/神兽共用单池（原版 m_SlaveList，nMagTammingCount=5）', 'same'),
        ('心灵启示（28）', 'Random(6) ≤ lv+3 成功；显示 n = GetPower13(Random(SC)×2+30) 秒', 'Magic.pas:522', 'same'),
    ]),
    ('成长 · 经验 · 修炼', '原版成长公式见本页上方「三职业基础数据」；这里列出判定与倍率。', [
        ('本服 HP', 'BASE_HP[job] + 3 × (L − 1)，BASE_HP = (26, 16, 18)', '本服线性近似；原版是二次曲线（见上方职业表）', 'diff'),
        ('本服 MP', 'BASE_MP[job] + 2 × (L − 1)，BASE_MP = (12, 20, 16)', '本服线性近似；攻魔道不随等级增长（装备外）', 'diff'),
        ('本级经验', '升级所需 = NEEDEXPS[L]（101 项常量表）', 'NEEDEXPS[n] 是 n→n+1 所需，非累计；pyserver.world 与原版逐值一致', 'same'),
        ('升级结算', 'exp ≥ maxExp → exp −= maxExp，一次最多升 1 级，不回满血蓝', 'ObjBase.pas:1844 GetExp', 'same'),
        ('杀怪经验惩罚', '玩家等级 < 怪等级+10 → 全额；否则 exp − Round(exp/15 × (玩家等级−怪等级−10))，下限 1', 'CalcGetExp，ObjBase.pas:2250；配置 boHighLevelKillMonFixExp 默认 False', 'same'),
        ('组队经验', '有效人数 n 的倍率 (1.0, 1.2, 1.3 … 2.2)，再按等级比例分配', '同图、12 格内、存活；boHighLevelKillMonFixExp 平均分配分支默认关闭', 'same'),
        ('击杀经验倍率', 'Monster.Exp × exp倍率 × max(周末倍率, 节日倍率)', 'config/game_rates.json 可按怪物覆盖；周末/节日取 max 不叠乘', 'cfg'),
        ('技能升级', '熟练度累计 ≥ maxTrain[L] 且 人物等级 ≥ NeedL[L+1] → L+1，最高 3 级', 'TrainSkill + CheckMagicLevelup；Magic.csv 的 L1/L2/L3Train', 'same'),
        ('修炼点来源', '平A：基本剑术每击 Random(3)+1、攻杀在发动击 Random(3)+1、刺杀/半月/烈火每击 1；法术：成功施放 Random(3)+1', '副目标不加熟练度；skill_level<3 且等级达标才修炼', 'same'),
    ]),
    ('掉落 · 经济 · 强化', '爆率/经验倍率全部来自 config/game_rates.json；wiki 掉落页显示的是 1/N × 倍率后的结果。', [
        ('掉落判定', 'Random(selPoint) / maxPoint < (1/N) × 物品倍率 × 怪物倍率 × 周末倍率 × 精英倍率', 'MonItems 的 1/N；命中率封顶 100%；不修改掉落表本身', 'cfg'),
        ('金币掉落', 'max(1, (⌊count/2⌋ + Random(count)) × 金币倍率)', '周末倍率同时生效；world.drop_loot', 'cfg'),
        ('掉落装备耐久', 'max(1, ⌊duraMax × (20 + Random(81)) / 100⌋)', '即 20%~100% 持久', 'same'),
        ('掉落位置', 'GetDropPosition 以格中心 24/16 为锚点，按环形确定性扩散', '完全无 Random；同格堆叠/合并；ObjBase.pas:1534-1584', 'same'),
        ('商店买价', 'max(1, Round(Round(StdItem.Price × 1.1) / 100 × priceRate))', 'priceRate = 脚本头 %100、钳制 1~1000；ObjNpc.pas:798/999/1385', 'same'),
        ('卖价', 'GetItemPrice 基础上按耐久比例折旧；肉(StdMode40)按品质、矿(StdMode43)按纯度特例', '不收的店返回 −1；ObjNpc.pas:1838-1919', 'same'),
        ('NPC 修理', '普通：DuraMax − (DuraMax − Dura)//30 后补满；特修：Dura = DuraMax 且不降上限', '与修复油「单次最多 +5000」不同；ObjNpc.pas:2476-2486', 'same'),
        ('祝福油', '先掷 Random(20)=1 → 幸运 −1（5% 诅咒）；否则幸运<1 必成、<3 为 1/(nRand+6)、<7 为 1/(nRand×40)、≥7 无效；nRand = |MaxDC−MinDC|//5', '幸运下限 −10；失败也消耗油；ObjBase.pas:23621-23671', 'same'),
        ('修复油 / 战神油', '普通：DuraMax − (DuraMax−Dura)//30，Dura += min(5000, 新上限−Dura)；战神油 Dura = DuraMax', 'StdMode=3 按 Shape 分流；handlers_items', 'same'),
        ('武器升级（祈炼）', '首饰属性 d = LoByte+HiByte（StdMode 24/26 再 +1），取前两大：adc = top + top//5 + second//3；黑铁纯度前 5 块：dura = Round(min(5,k) + (Σ纯度/k)/5 × min(5,k))', '手续费 10000 金币、黑铁必需、1 小时后取回；火炬 ObjNpc.pas:2140/2314，本服 pyserver/weapon_upgrade.py', 'same'),
        ('武器升级成功率', 'per = min(85, 10 + min(11,adc)×7 + 武器幸运计数 − 诅咒计数 + BodyLuckLevel)；Random(100)<per 成功，per>63 有 1/30 出 +2 档，per>79 有 1/200 出 +3 档', '幸运/诅咒计数 = 原版 Desc[3]-Desc[4]；BodyLuckLevel = Trunc(BodyLuck/5000) 钳到 −10~+5；ObjNpc.pas:2371-2406', 'same'),
        ('武器升级鉴定', '取回时只写 Desc[10]；首次命中若已加点合计<20：成功 10/20/30 档给对应 DC/MC/SC +1~+3，pending=1 碎武器；合计≥20 也碎', 'ObjBase.pas:5544-5601；本服命中后按 upDc/upMc/upSc 重算属性', 'same'),
        ('矿石纯度', 'Random(13000) + 3000；1/20 概率再 + Random(10000)', '即 3000~23000，决定卖价；util.random_mine_dura', 'same'),
        ('肉品质', '鸡 Random(3500)+3000；鹿/狼 Random(8000)+8000；鹿 1/30 变种 Random(20000)+10000', '被砍 -Random(300)、绿毒 -1000/跳，品质写入肉耐久决定卖价', 'same'),
    ]),
    ('恢复 · PK · 死亡', '三个回复池（药水/蓝/治愈）共用同一 tick；挨打会清零自然回复计时。', [
        ('自然回 HP', '每 6 秒 MaxHP//75 + 1', 'HEALTHFILLTICK=300 × 20ms；ObjBase.pas:7548', 'same'),
        ('自然回 MP', '每 16 秒 MaxMP//18 + 1', 'SPELLFILLTICK=800；ObjBase.pas:7565', 'same'),
        ('药水 / 回蓝 / 治愈池', '间隔 = 600 − min(400, L×10) ms；每拍 HP/MP 各 min(池, max(1, L//10+5))，治愈池 min(池,5)', '治疗池上限 300；HP 满清 HP/治疗池，MP 满清蓝池；走路/跑步再加 200/1200ms 延迟', 'same'),
        ('PK 值', '杀白名 +100；灰名 60 秒内对方反击属正当防卫不加 PK；在线每 2 分钟 −1 点', '本服 pk.decayIntervalSec 默认 15 秒/点（原版 2 分钟）', 'diff'),
        ('死亡掉落（背包）', '白名每件 Random(3)=0（1/3）；PK≥200 全掉，落地半径 2', 'ScatterBagItems，ObjBase.pas:2385/2397', 'same'),
        ('死亡掉落（装备）', '每槽 Random(ran)=0；PK<300 时 ran=30，PK≥300 时 ran=15', '只有被怪杀死才掉装备；毒死/玩家杀死不触发', 'same'),
        ('地面物时限', '掉落后 1 小时消失', 'GROUND_ITEM_TTL_MS；ObjBase.pas:1784', 'same'),
    ]),
    ('刷怪 · 地图', 'MonGen 一条记录代表一片区域，不是一只怪。', [
        ('MonGen 记录', '地图 X Y 怪名 range count interval', 'X/Y 为中心，实际坐标 = Random(2×range+1) + X − range；本服大量区域刷怪把 range 写 0', 'same'),
        ('重生间隔', 'interval（分钟）× 60 秒', 'ZenTime；不要按秒理解', 'same'),
        ('守卫视图过滤', 'Race=112 且等级≥99（弓箭护卫）、或 Exp≤1 且等级≥99（练功师）不标注刷新点', '仅影响 wiki 地图页展示，不影响服务端刷怪', 'cfg'),
        ('同坐标标注', '同一 (X,Y) 的多条记录按半径 max(12, n×17/2π) px 环形展开', '仅显示偏移，tooltip 保留真实坐标；D003/M001 等 149 张图受益', 'cfg'),
    ]),
]

# MapInfo.txt 地图标志规格：token → (效果, 参数与出处, 本服状态)。
# 原版行为以火炬 Delphi 蓝本为准（取证记录见 GAME.md / HANDOFF-PYSERVER），
# 「本服状态」指 pyserver 是否消费该标志：same=已按原版实现 / todo=未实现。
MAPINFO_FLAGS: list[tuple[str, str, str, str]] = [
    ('SAFE', '全图即安全区：玩家间攻击被判为不可攻击（静默无提示）；打怪、被怪攻击不受'
             '影响，怪物照常刷进安全区。原版还叠加红名村与所有出生点 ±10 格的安全圈。',
     '火炬 LocalDB.pas:446 → LawFull；消费 ObjBase.pas:3818-3839（InSafeZone）/:5250/'
     ':7922。本服未实现安全区豁免（攻击玩家无距离/区域拦截）。', 'todo'),
    ('FIGHT', '角斗场：允许互砍（非 PK 服也是合法目标），且杀人不加 PK 点、死亡不掉'
              '装备/背包、不扣幸运、互砍不挂灰名。',
     '火炬 LocalDB.pas:448 → FightZone；消费 GetNonPKServerRule ObjBase.pas:7949、'
     'Die :2674/:2729、AddPkHiter :2830。本服 world.in_fight_zone 已接入死亡掉落与 '
     'PK 豁免。', 'same'),
    ('FIGHT3', '行会战场：拥有 FIGHT 的全部豁免，另加战场死亡计数（≤3 次）、进出战场'
               '名字变色、开战会比赛命令的场地限制。',
     '火炬 LocalDB.pas:449 → Fight3Zone；消费 EnterAnotherMap ObjBase.pas:2293、'
     'Die :2763-2775。本服仅实现与 FIGHT 共享的结算豁免，行会战计分/变色未实现。', 'diff'),
    ('DAY', '该图恒定白天视野，覆盖全局昼夜循环（客户端第 5 参数 n=0）。',
     '火炬 LocalDB.pas:450 → DayLight；消费 ObjBase.pas:12294/:12332/:12349。'
     '本服 world.dark_level 已按 DAY 前缀判定。', 'same'),
    ('DARK', '该图恒定黑夜视野（雾效、需火把），覆盖全局昼夜循环。',
     '火炬 LocalDB.pas:447 → Darkness；消费 ObjBase.pas:12287/:12325/:12342。'
     '本服 dark_level 还把 MINE 与图名含「洞/矿/穴/墓/窟」的图并入恒暗（原版只认 '
     'DARK，本服数据层放宽）；原版数据里 DARKNORECALL 连写经前缀匹配实际只生效 DARK。', 'diff'),
    ('QUIZ', '图内禁用「!」全服喊话（提示无法使用）。',
     '火炬 LocalDB.pas:451 → QuizZone；消费 Say ObjBase.pas:11711-11724。'
     '本服未实现全服喊话，标志无消费点。', 'todo'),
    ('NORECONNECT(图号)', '不允许原图重连：玩家对象初始化时直接随机甩到括号里指定的'
                          '备份地图（尸王殿掉线重登不落殿内即此机制）。括号为空原版报错。',
     '火炬 LocalDB.pas:452-456 → NoReconnect+BackMap；消费 TUserHuman.Initialize '
     'ObjBase.pas:8520/:8798。本服 world.noreconnect_target 已消费（登录改甩目标图）。', 'same'),
    ('CHECKQUEST(NPC名)', '进图前自动触发该任务 NPC 脚本（UserCall），配合 #IF/#ACT '
                          '动态改变能否入图。',
     '火炬 LocalDB.pas:457-460 → MapQuest；消费 EnterAnotherMap ObjBase.pas:2200。'
     '本服未实现。', 'todo'),
    ('NEEDSET_ON(n)', '需要任务标记 n=1 才能进图，否则进图请求被直接丢弃。',
     '火炬 LocalDB.pas:461-470 → NeedSetNumber/NeedSetValue；消费 EnterAnotherMap '
     'ObjBase.pas:2204-2207。本服 MapQuest 标记体系未实现。', 'todo'),
    ('NEEDSET_OFF(n)', '需要任务标记 n=0（未触发）才能进图。',
     '同上（火炬 LocalDB.pas:461-470）。本服未实现。', 'todo'),
    ('NEEDHOLE', '目标图必须已存在「挖僵尸洞」事件（ET_DIGOUTZOMBI）才能经门/入口进入，'
                 '踩了没洞的门等于没踩。',
     '火炬 LocalDB.pas:471 → NeedHole；消费门穿越 ObjBase.pas:2151-2158。'
     '本服 world.gate_open 已接入（race95 出土事件 5 分钟）。', 'same'),
    ('NORECALL', '图内禁用「天地合一」组召与「爱情召唤」。',
     '火炬 LocalDB.pas:472 → NoRecall；消费 ObjBase.pas:11041/:11067。'
     '本服这两个技能未实现，标志无消费点。', 'todo'),
    ('NORANDOMMOVE', '图内随机传送卷无效。',
     '火炬 LocalDB.pas:473 → NoRandomMove；消费 ObjBase.pas:3136/:3146。'
     '本服 world_extra 随机传送与 autopilot 用卷逻辑均已消费。', 'same'),
    ('NODRUG', '图内禁止使用恢复类药物（提示「在这里您无法使用」）。',
     '火炬 LocalDB.pas:474 → NoDrug；消费 EatItem ObjBase.pas:6935-6943。'
     '本服 handlers_items 已拦；当前两棵数据树都没有登记 NODRUG 的图。', 'same'),
    ('MINE', '矿区：全图每格铺 ET_MINE 事件，锄头可挖出矿石（纯度随机）。',
     '火炬 LocalDB.pas:475 → MineMap=1；消费 svMain.pas:1113-1132（MakeStoneMines）、'
     'DigUpMine ObjBase.pas:9207-9242。本服 world.map_mine_type + handlers_combat 挖矿已接。', 'same'),
    ('MINE2', '宝石矿区：同 MINE，但挖出宝石（GetRandomGems）而非矿石。',
     '火炬 LocalDB.pas:476 → MineMap=2（注意前缀匹配顺序，MINE 先命中、MINE2 覆盖）；'
     '消费 ObjBase.pas:9230。本服挖矿分支已支持，但两棵树均未登记 MINE2 图。', 'same'),
    ('NOPOSITIONMOVE', '图内禁用按坐标传送（传送戒指 / Move 命令）。',
     '火炬 LocalDB.pas:477 → NoPositionMove；消费 ObjBase.pas:10996-11010。'
     '本服传送戒指未实现，标志无消费点。', 'todo'),
    ('L<等级>', '进图最低等级门槛（默认 1），如 L10。注意：等级 token 原版必须大写 L 开头'
                '（其余标志名大小写不敏感）。',
     '火炬 LocalDB.pas:478 → NeedLevel（data[1]=\'L\' 直接字符比较）；消费 '
     'EnterAnotherMap ObjBase.pas:2198。本服未实现，数据中无图使用。', 'todo'),
]

_FLAG_INFO = {t.split('(')[0]: (eff, note, st) for t, eff, note, st in MAPINFO_FLAGS}


# 技能效果速查：Magic.csv 给系数，下面给「系数怎么用」（来自 handlers_combat 分支）。
SKILL_FORMULA = {
    1: '延迟魔法：魔法掷点 ×1.2（仅 race≥50），再减 MAC',
    2: '治疗式：GetPower(MPow)+SC下限×2，随机段 SC区间×2',
    3: '被动 +命中 Round(9/3×lv)；每次命中熟练度 Random(3)+1',
    4: '被动 +命中 Round(8/3×lv)',
    5: '火球伤害 + 击退：Random(20)<6+3lv+(人物等级−目标等级)',
    6: '毒式：见「施毒术」；抗毒 Random(antiPoison+7)>6 抵抗',
    7: '每 (7−lv) 刀：dam+(5+lv)',
    8: '周围 1 格低等级目标推 1 格（MagPushArround）',
    9: '直线穿透 13 格，每格独立判定魔法命中',
    10: '直线穿透，不死系目标每个固定 ×1.5（不累乘）',
    11: '魔法掷点；不死系 ×1.5（Round）',
    12: '刺杀：隔格副目标 max(1,Round(dam/5×(lv+2)))',
    13: '道术掷点：GetPower13(60)+SC下限×10',
    14: 'MAC buff：2+等级//7，时长 GetPower13(60)+SC×10',
    15: 'AC buff：2+等级//7，时长同上',
    16: '3×3 内 Random(4)+人物等级−1 > 怪等级 → 定身',
    17: '消耗 1 护身符，宝宝等级 = 技能等级',
    18: '隐身秒数 GetPower13(30)+SC×3；清仇恨',
    19: '同 18，作用于目标点 3×3 队友',
    20: '诱惑：Random(4−lv)=0 入门，成功率 1/(2×max(2,HP//100))',
    21: '随机落点（4 种卷轴 Shape 落点各异）',
    22: '十字 5 格火墙，伤害=魔法掷点，时长 GetPower(10)+(MC随机>>1)',
    23: '3×3 范围内直接魔法伤害（减 MAC）',
    24: '周身 2 格直接魔法伤害（减 MAC）',
    25: '半月：3 个副方向 max(1,Round(dam/13×(lv+2)))',
    26: '烈火：dam+Round(dam×(4+4lv)/10)',
    27: '冲撞：(1+L)×4+Random((1+L)×5)−AC',
    28: 'Random(6)≤lv+3 成功，显示 GetPower13(SC随机×2+30) 秒',
    29: '群体治疗：治疗式作用于 3×3 队友',
    30: '消耗 5 护身符，宝宝等级 = 技能等级',
    31: '盾持续 GetPower(MC随机+15) 秒，减伤 15×(lv+1)%',
    32: '不死系秒杀：Random(2)+人物等级−1>怪等级 且 Random(100)<lv×8−lv+15+等级差',
    33: '3×3 冰咆哮：直接魔法伤害（减 MAC）',
}


def _skill_formula_table(d: Data) -> str:
    rows = []
    for r in sorted(d.skills, key=lambda x: i(x['MagId'])):
        mid = i(r['MagId'])
        need = '/'.join(str(i(r[k])) for k in ('NeedL1', 'NeedL2', 'NeedL3'))
        train = '/'.join(str(i(r[k])) for k in ('L1Train', 'L2Train', 'L3Train'))
        pw = i(r['Power'])
        mpw = i(r['MaxPower'])
        dp = i(r['DefPower'])
        dmp = i(r['DefMaxPower'])
        rows.append('<tr><td class="num">' + str(mid) + '</td><td>' + E(r['MagName'])
                    + '</td><td>' + E(JOB_NAME.get(i(r['Job']), '通用')) + '</td>'
                    + '<td class="num">' + need + '</td>'
                    + '<td class="num">' + train + '</td>'
                    + '<td class="attr">' + (f'{pw}~{mpw}' if mpw != pw else str(pw)) + '</td>'
                    + '<td class="attr">' + (f'{dp}~{dmp}' if dmp != dp else str(dp)) + '</td>'
                    + '<td class="num">' + str(i(r['Spell'])) + '+' + str(i(r['DefSpell'])) + '</td>'
                    + '<td>' + E(SKILL_FORMULA.get(mid, '—')) + '</td></tr>')
    return table(['ID', '技能', '职业', '需求等级 L1/2/3', '修炼点 L1/2/3',
                  'Power~Max', 'Def ~ DefMax', '蓝 Spell+Def', '效果式'], rows)


def game_formulas(d: Data) -> str:
    """首页公式总览：8 个分类折叠 + 33 条技能系数速查表。"""
    parts = [
        '<h2>游戏公式总览</h2>',
        '<p class="sub">从火炬 Delphi 蓝本与 pyserver 现行实现逐条挖掘，由脚本生成。'
        '「本服状态」标注原版一致 / 本服口径差异 / 来自配置 / 服务端未实现；'
        '系数以当前 <code>gamedata</code> 为准。</p>',
    ]
    for idx, (title, note, rows) in enumerate(FORMULA_GROUPS):
        markup = table(['项目', '公式 / 表达式', '参数与出处', '本服状态'],
                       [_frow(*row) for row in rows])
        parts.append('<details class="fgrp"' + (' open' if idx < 2 else '') + '>'
                     '<summary>' + E(title) + ' <span class="sub">' + str(len(rows))
                     + ' 条</span></summary><p class="sub">' + E(note)
                     + '</p><div class="tblscroll">' + markup + '</div></details>')
    skill_markup = _skill_formula_table(d)
    parts.append('<details class="fgrp"><summary>技能系数速查（'
                 + str(len(d.skills)) + ' 个技能）</summary>'
                 '<p class="sub">Power / DefPower 由 <code>MPow</code>、<code>GetPower</code> '
                 '掷出后代入上表公式；需求等级与修炼点来自 Magic.csv。'
                 '「蓝」列为 Spell + DefSpell。</p>'
                 '<div class="tblscroll">' + skill_markup + '</div></details>')
    return ''.join(parts)


# ---------------------------------------------------------------- 召唤兽升级

# 骷髅/神兽/诱惑怪共用的升级规则（火炬 ObjBase.pas:3667-3726 GainSlaveExp /
# ApplySlaveLevelAbilitys；本服 pyserver/world.py:4100-4134）。
# 属性表按当前数据树的 Monster.csv 模板基础值 + 服务端同款公式在生成时复算，
# 保证「每树一份」口径；权威依据见 docs/WIKI-PLAN.md 与 HANDOFF §247。
SLAVE_SPECIAL_RACES = (100, 113, 114)  # 白骷髅 / 精灵 / 精灵战士：专用 DC/HP 成长
SLAVE_MAX_SKILL = 3                   # 技能满级 3 → 等级上限 = 3*2+1 = 7
SLAVE_SUMMONS = (
    # (模板名, 技能名, 来源说明)
    ('变异骷髅', '召唤骷髅', '道士 17 号技能；技能等级决定初始上限，满级 3 → 7 级'),
    ('神兽', '召唤神兽', '道士 30 号技能；与骷髅共用同一召唤池，满级 3 → 7 级'),
)
SLAVE_RULE_ROWS = [
    ['等级上限', 'slave_make_level × 2 + 1',
     'make_level = 施法技能等级（0~3）；满级 3 → 7 级。火炬无「7 级」字面，为公式推导值', 'same'],
    ['初始经验等级', '召唤时 = 技能等级',
     '火炬 ObjBase.pas:5991-5992 SlaveExpLevel := slevel；满级技能起手 3 级，2026-12-07 还原', 'same'],
    ['单次获经验', '+ 被击杀怪物等级',
     '宝宝击杀时 slave_exp += killed.level（火炬 GainSlaveExp 同口径）', 'same'],
    ['本级升级阈值', '100 + 宝宝等级 × 15 + more',
     '火炬 ObjBase.pas:3676 `Abil.Level`（召唤兽自身模板 Lv）；more = 0/0/50/100/200/300/600；2026-12-07 还原', 'same'],
    ['白骷髅系 DC 加成', 'Round(3 × (0.3 + lv×0.1) × lv)',
     'race 100/113/114 专用；lv = 经验等级。Round = floor(x+0.5) Java 舍入', 'same'],
    ['白骷髅系 HP', '基础HP + Round(基础HP × (0.3+lv×0.1)) × lv',
     '先取整再乘等级（火炬 :3705/:3709 时点），基础 HP 取当前树模板', 'same'],
    ['其它召唤物 DC', '+ 2 × lv',
     '诱惑怪等非白骷髅系走通用分支', 'same'],
    ['其它召唤物 HP', 'min(基础HP + 60×lv, 基础HP + Round(基础HP×0.15)×lv)',
     '通用分支上限受 0.15 系数约束', 'same'],
    ['MP / AC / MAC', '不随等级变化',
     '升级只改 HP 上限与 DC；MP 恒取模板值（召唤兽模板 MP=0）', 'same'],
    ['名字颜色', '按经验等级切换调色板索引',
     'SLAVE_COLORS = (255,254,147,154,229,168,180,252)，升级即广播换色', 'same'],
    ['攻击间隔', 'max(500, 3000 − 技能等级×600) ms',
     '随施法技能等级缩短，与经验等级无关', 'same'],
    ['召唤池容量', '骷髅/神兽 = 1；诱惑怪 ≤ 5',
     '三类共用单池 m_SlaveList；诱惑固定 5 是用户 2026-12-01 拍板的本服定制', 'cfg'],
]


def _slave_stat_table(t: dict[str, str]) -> str:
    """按服务端 world.py::_apply_slave_level 同款公式复算 0~7 级属性表。"""
    race = i(t['Race'])
    hp0 = i(t['HP'])
    mp0 = i(t['MP'])
    ac0 = i(t['AC'])
    mac0 = i(t['MAC'])
    dc0 = i(t['DC'])
    dcmax0 = i(t['DCMax'])
    rows = []
    for lv in range(SLAVE_MAX_SKILL * 2 + 2):  # 0~7
        if race in SLAVE_SPECIAL_RACES:
            bonus = _java_round(3 * (0.3 + lv * 0.1) * lv)
            hp = hp0 + _java_round(hp0 * (0.3 + lv * 0.1)) * lv
        else:
            bonus = 2 * lv
            hp = min(hp0 + 60 * lv, hp0 + _java_round(hp0 * 0.15) * lv)
        more = SLAVE_UP_EXP[lv] if lv < len(SLAVE_UP_EXP) else 0
        color = SLAVE_COLORS[lv] if lv < len(SLAVE_COLORS) else 255
        beast_lv = i(t['Level'])  # 模板固有等级 = 火炬 Abil.Level
        need = ('满级' if lv == SLAVE_MAX_SKILL * 2 + 1
                else str(100 + beast_lv * 15 + more))
        rows.append('<tr data-row><td class="num">' + str(lv) + '</td>'
                    + '<td class="num">' + str(color) + '</td>'
                    + '<td class="num">' + str(more) + '</td>'
                    + '<td class="num">' + str(hp) + '</td>'
                    + '<td class="num">' + str(mp0) + '</td>'
                    + '<td class="num">' + str(dc0 + bonus) + '-' + str(dcmax0 + bonus) + '</td>'
                    + '<td class="num">' + str(ac0) + '/' + str(mac0) + '</td>'
                    + '<td>' + E(need) + '</td></tr>')
    return table(['经验等级', '名字颜色', '本级更多经验', 'HP上限', 'MP', 'DC', 'AC/MAC',
                  '升下一级阈值'], rows)


def page_summons(d: Data, out: Path) -> None:
    """召唤兽升级规则与逐级属性表（按当前 gamedata 树复算，随树切换）。"""
    parts = [
        '<h1>召唤兽升级</h1>',
        '<p class="sub">骷髅 / 神兽 / 诱惑怪共用一套升级规则与召唤池。'
        '等级上限 = 施法技能等级 × 2 + 1，技能满级 3 → <b>7 级</b>（公式推导，火炬源码无「7 级」字面）。'
        '下表数值由 <code>scripts/gen_website.py</code> 读当前树的 <code>Monster.csv</code> '
        '模板基础值，按服务端 <code>world.py::_apply_slave_level</code> 同款公式在生成时复算，'
        '切换数据树会同步更新。</p>',
        '<div class="tblscroll">' + table(['项目', '公式 / 规则', '参数与出处', '本服状态'],
                                          [_frow(*r) for r in SLAVE_RULE_ROWS])
        + '</div>',
    ]
    for tname, skill, desc in SLAVE_SUMMONS:
        t = d.mon_by_name.get(tname)
        if t is None:
            continue
        parts.append('<h2>' + E(tname) + ' <span class="sub">· ' + E(skill) + '</span></h2>')
        parts.append('<p class="sub">' + E(desc)
                     + ' · 模板：Race=' + str(i(t['Race']))
                     + ' / Lv=' + str(i(t['Level']))
                     + ' / 基础 HP=' + str(i(t['HP']))
                     + ' / 基础 DC=' + str(i(t['DC'])) + '-' + str(i(t['DCMax']))
                     + ' / AC=' + str(i(t['AC'])) + '/' + str(i(t['MAC'])) + '</p>')
        parts.append('<div class="tblscroll">' + _slave_stat_table(t) + '</div>')

    parts.extend([
        '<h2>经验阈值速查</h2>',
        '<p class="sub">单次升级阈值 = 100 + 宝宝自身等级 × 15 + 本级 more（火炬 ObjBase.pas:3676）。'
        '宝宝每击杀一只怪获得「该怪等级」点经验（不是怪的 Exp 字段）。下表按宝宝模板等级列出各级阈值：</p>',
    ])
    exp_rows = []
    for beast_level in (5, 15, 32, 50, 60):
        vals = [str(100 + beast_level * 15 + (SLAVE_UP_EXP[lv] if lv < len(SLAVE_UP_EXP) else 0))
                for lv in range(1, SLAVE_MAX_SKILL * 2 + 1)]
        exp_rows.append('<tr data-row><td class="num">' + str(beast_level) + '</td>'
                        + ''.join('<td class="num">' + v + '</td>' for v in vals) + '</tr>')
    parts.append('<div class="tblscroll">' + table(
        ['宝宝模板等级', '→1级'] + ['→' + str(x) + ' 级' for x in range(2, 8)],
        exp_rows) + '</div>')
    parts.append('<p class="sub">阈值只由<b>宝宝自身模板等级</b>决定，与被杀怪等级无关；'
                 '宝宝每击杀一只怪获得「该怪等级」点经验，累加越过阈值即升一级（一级一级升，'
                 '多余经验结转）。变异骷髅模板 Lv15 → 阈值 325/325/375/425/525/625/925；'
                 '神兽 Lv32 → 580/580/630/680/780/880/1180。</p>')

    parts.extend([
        '<h2>与火炬原版的对齐情况</h2>',
        '<p class="sub">下表两处口径曾为本服差异，已于 2026-12-07 按用户拍板还原火炬设定：</p>',
        '<div class="tblscroll">' + table(['规则项', '火炬原版', '本服现行', '状态'], [
            '<tr data-row><td>升级阈值基数</td><td>100 + 宝宝自身等级 × 15 + more</td>'
            '<td>100 + <b>宝宝自身等级</b> × 15 + more（<code>world.py:_gain_slave_exp</code>）</td>'
            '<td><span class="fst fst-ok">已对齐</span></td></tr>',
            '<tr data-row><td>召唤初始等级</td><td> SlaveExpLevel = 技能等级（3 级技能起手 3 级）</td>'
            '<td>召唤时 <code>slave_exp_level = lv</code> 并即时复算属性（<code>handlers_combat.py</code>）</td>'
            '<td><span class="fst fst-ok">已对齐</span></td></tr>',
        ]) + '</div>',
        '<p class="sub">权威依据：火炬 <code>ObjBase.pas:3670-3726</code>（GainSlaveExp / '
        'ApplySlaveLevelAbilitys）、<code>ObjBase.pas:5991-5993</code>（MakeSlave 初始等级 + 属性复算）、'
        '<code>LocalDB.pas:276</code>（MaxTrainLevel=3）、'
        '<code>Magic.pas:960/125</code>（神兽 / 诱惑容量）；本服 '
        '<code>world.py:4100-4134</code>、<code>handlers_combat.py:25/1699/1942</code>。'
        '诱惑之光火炬 <code>Magic.pas:127</code> 的 <code>SlaveExpLevel := 0</code> 被注释，'
        '即诱惑怪沿用原怪等级（通常为 0），本服一致。召唤池容量固定 5 是用户拍板定制；详见 HANDOFF §247。</p>',
    ])
    (out / 'summons.html').write_text(
        A.page('召唤兽', ''.join(parts), 'summons.html'), encoding='utf-8')


# ---------------------------------------------------------------- 页面

def page_index(d: Data, out: Path) -> None:
    counts = [('物品', len(d.items), 'items.html'), ('技能', len(d.skills), 'skills.html'),
              ('怪物', len(d.monsters), 'monsters.html'),
              ('地图', len(d.map_title), 'maps.html'),
              ('NPC', len(d.npc_by_name), 'npcs.html'),
              ('掉落表', len(d.drops), 'drops.html')]
    cards = ''.join('<a class="card" href="' + u + '"><div class="n">' + str(n)
                    + '</div><div>' + E(t) + '</div></a>' for t, n, u in counts)
    idx = []
    for r in d.items:
        cat, _ = d.item_cat(r)
        idx.append((r['Name'], cat + ' · 物品', 'items.html?q=' + r['Name']))
    for r in d.monsters:
        idx.append((r['Name'].strip(), '怪物', 'mon/' + safe_name(r['Name'].strip()) + '.html'))
    for mid, title in d.map_title.items():
        idx.append((title, '地图 · ' + mid, 'maps/' + safe_name(mid) + '.html'))
    for name in d.npc_by_name:
        idx.append((name, 'NPC', 'npc/' + safe_name(name) + '.html'))
    for r in d.skills:
        idx.append((r['MagName'], JOB_NAME.get(i(r['Job']), '通用') + ' · 技能',
                    'skills.html?q=' + r['MagName']))
    lis = ''.join('<li data-k="' + E(n.lower()) + '"><a href="' + u + '">' + E(n)
                  + '</a><span class="sub"> — ' + E(t) + '</span></li>'
                  for n, t, u in idx)
    body = f"""
<h1>传奇数据库</h1>
<p class="sub">由脚本从 gamedata 树生成 · 共 {len(idx)} 条可检索条目</p>
<div class="cards">{cards}</div>
{job_basics()}
{game_formulas(d)}
<h2>快速检索</h2>
<div class="toolbar"><input id="gsearch" type="search"
  placeholder="输入名称，检索物品 / 怪物 / 地图 / 技能…"></div>
<ul id="gresults" style="list-style:none;padding:0">{lis}</ul>
"""
    (out / 'index.html').write_text(A.page('首页', body, 'index.html'), encoding='utf-8')


def item_tab(cat: str, std_mode: int) -> str:
    """物品页快捷分类：装备按大部位粗分，不按 StdMode 逐类铺开。"""
    if cat != '装备':
        return cat
    if std_mode in (10, 11):
        return '衣服'
    if std_mode in (15, 16):
        return '头盔'
    if std_mode in (19, 20, 21, 22, 23, 24, 25, 26):
        return '首饰'
    return '其他装备'


def page_items(d: Data, out: Path) -> None:
    rows = []
    for r in sorted(d.items, key=lambda x: i(x['Idx'])):
        cat, sub = d.item_cat(r)
        tab = item_tab(cat, i(r['StdMode']))
        lk = i(r['Looks'])
        icon = rel('assets/icons/items/' + str(lk) + '.png', 0) if lk in d.icons['items'] else None
        rows.append(
            '<tr data-row data-cat="' + E(tab) + '" data-search="'
            + E((r['Name'] + ' ' + cat + ' ' + sub).lower()) + '">'
            + '<td>' + ic_img(icon, 'icon sm') + '</td>'
            + '<td data-v="' + str(i(r['Idx'])) + '"><a href="drops.html?q='
            + E(r['Name']) + '" title="查看掉落">' + E(r['Name']) + '</a></td>'
            + '<td>' + E(cat) + '<span class="sub"> / ' + E(sub) + '</span></td>'
            + '<td class="attr">' + E(d.item_attr(r)) + '</td>'
            + '<td class="attr">' + E(d.item_need(r)) + '</td>'
            + '<td class="num" data-v="' + str(i(r['Weight'])) + '">' + str(i(r['Weight'])) + '</td>'
            + '<td class="num" data-v="' + str(i(r['DuraMax'])) + '">' + str(i(r['DuraMax'])) + '</td>'
            + '<td class="num" data-v="' + str(i(r['Price'])) + '">' + str(i(r['Price'])) + '</td></tr>')
    tabs = [('all', '全部')] + [(c, c) for c in (
        '武器', '衣服', '头盔', '首饰', '其他装备', '消耗品', '书', '杂项')]
    body = f"""
<h1>物品 <span class="sub">{len(d.items)} 件</span></h1>
<p class="sub">快捷分类：武器 = StdMode 5/6；装备粗分为衣服 / 头盔 / 首饰（项链·戒指·手镯·护身符）/ 其他装备（右手·靴子·护符·腰带）；
消耗品 = 药水/卷轴/食物；书 = 技能书。分类列仍显示原始 StdMode 部位名。点名称查该物品的全部掉落来源。</p>
{toolbar('搜索物品名 / 部位 / 分类…', tabs)}
{table(['', '名称', '分类', '属性', '需求', '重量', '耐久', '价格'], rows)}
"""
    (out / 'items.html').write_text(A.page('物品', body, 'items.html'), encoding='utf-8')


def page_skills(d: Data, out: Path) -> None:
    seen: set[tuple] = set()
    skills = []
    for r in d.skills:
        key = tuple(r.values())
        if key not in seen:
            seen.add(key)
            skills.append(r)
    show_descr = any(r['Descr'].strip() not in ('', '0') for r in skills)
    blocks = []
    for job in (0, 1, 2):
        sub = [r for r in skills if i(r['Job']) == job]
        if not sub:
            continue
        rows = []
        for r in sorted(sub, key=lambda x: i(x['MagId'])):
            ef = i(r['Effect'])
            icon = (rel('assets/icons/skills/' + str(ef) + '.png', 0)
                    if ef in d.icons['skills'] else None)
            rows.append(
                '<tr data-row data-cat="all" data-search="'
                + E(r['MagName'].lower()) + '">'
                + '<td>' + ic_img(icon) + '</td>'
                + '<td>' + E(r['MagName']) + '<span class="sub"> #' + str(i(r['MagId'])) + '</span></td>'
                + '<td class="num">' + str(i(r['NeedL1'])) + '</td>'
                + '<td class="num">' + str(i(r['L1Train'])) + '</td>'
                + '<td class="num">' + str(i(r['NeedL2'])) + '</td>'
                + '<td class="num">' + str(i(r['L2Train'])) + '</td>'
                + '<td class="num">' + str(i(r['NeedL3'])) + '</td>'
                + '<td class="num">' + str(i(r['L3Train'])) + '</td>'
                + '<td class="num">' + str(i(r['Power'])) + '-' + str(i(r['MaxPower'])) + '</td>'
                + '<td class="num">' + str(i(r['Delay'])) + '</td>'
                + ('<td>' + E(r['Descr']) + '</td>' if show_descr else '') + '</tr>')
        headers = ['', '名称', '需求L1', '修炼1', '需求L2', '修炼2', '需求L3',
                   '修炼3', '威力', '延迟'] + (['备注'] if show_descr else [])
        blocks.append('<h2>' + JOB_NAME[job] + '技能 <span class="sub">' + str(len(sub))
                      + ' 个</span></h2>' + table(headers, rows))
    body = f"""
<h1>技能 <span class="sub">{len(skills)} 个</span></h1>
<p class="sub">按职业分组（Job 0/1/2 = 战/法/道）；修炼点 = 升到该级所需累计修炼值；
威力 = 基础值-上限值。图标帧号 = Effect×2（Delphi 客户端 FState.pas 同款规则）。</p>
{toolbar('搜索技能名…')}
{''.join(blocks)}
"""
    (out / 'skills.html').write_text(A.page('技能', body, 'skills.html'), encoding='utf-8')


def page_monsters(d: Data, out: Path) -> None:
    rows = []
    for r in sorted(d.monsters, key=lambda x: (i(x['Level']), x['Name'])):
        name = r['Name'].strip()
        ap = i(r['Appr'])
        icon = rel('assets/icons/mobs/' + str(ap) + '.png', 0) if ap in d.icons['mobs'] else None
        rows.append(
            '<tr data-row data-cat="all" data-search="' + E(name.lower()) + '">'
            + '<td>' + ic_img(icon) + '</td>'
            + '<td><a href="mon/' + safe_name(name) + '.html">' + E(name) + '</a></td>'
            + '<td class="num" data-v="' + str(i(r['Level'])) + '">' + str(i(r['Level'])) + '</td>'
            + '<td class="num" data-v="' + str(i(r['HP'])) + '">' + str(i(r['HP'])) + '</td>'
            + '<td class="num" data-v="' + str(i(r['Exp'])) + '">' + str(i(r['Exp'])) + '</td>'
            + '<td class="num" data-v="' + str(i(r['AC'])) + '">' + str(i(r['AC'])) + '</td>'
            + '<td class="num" data-v="' + str(i(r['MAC'])) + '">' + str(i(r['MAC'])) + '</td>'
            + '<td class="num" data-v="' + str(i(r['DC'])) + '">' + str(i(r['DC'])) + '-'
            + str(i(r['DCMax'])) + '</td>'
            + '<td class="num">' + str(i(r['MC'])) + '/' + str(i(r['SC'])) + '</td>'
            + '<td class="num" data-v="' + str(len(d.mon_map_total.get(name, {}))) + '">'
            + str(len(d.mon_map_total.get(name, {}))) + '</td>'
            + '<td class="num" data-v="' + str(len(d.drops.get(name, []))) + '">'
            + str(len(d.drops.get(name, []))) + '</td></tr>')
    body = f"""
<h1>怪物 <span class="sub">{len(d.monsters)} 种</span></h1>
<p class="sub">属性来自怪物 CSV；分布图数 = 刷怪表中出现的图数；掉落种类 = 掉落行数。
点名称进入详情（属性 + 分布 + 掉落）。</p>
{toolbar('搜索怪物名…')}
{table(['', '名称', '等级', 'HP', '经验', '防', '魔防', '攻', '魔/道',
       '分布图数', '掉落种类'], rows)}
"""
    (out / 'monsters.html').write_text(A.page('怪物', body, 'monsters.html'), encoding='utf-8')


def mon_detail(d: Data, r: dict) -> str:
    name = r['Name'].strip()
    ap = i(r['Appr'])
    icon = rel('assets/icons/mobs/' + str(ap) + '.png', 1) if ap in d.icons['mobs'] else None
    agg = sorted(d.mon_map_total.get(name, {}).items(), key=lambda kv: -kv[1])
    total = sum(cnt for _, cnt in agg)
    sp_rows = []
    for mid, cnt in agg:
        pts = [s for s in d.mon_spawn.get(name, []) if s[0] == mid]
        sp_rows.append(
            '<tr data-row data-cat="all" data-search="'
            + E((d.map_name(mid) + ' ' + mid).lower()) + '">'
            + '<td>' + map_link(d, mid, '../maps/')
            + '<span class="sub"> ' + E(mid) + '</span></td>'
            + '<td class="num">' + str(cnt) + '</td>'
            + '<td class="num">' + str(len(pts)) + '</td></tr>')
    dep_rows = []
    for rate, item, qty in d.drops.get(name, []):
        it = d.item_by_name.get(norm_item(item))
        disp = ('<a href="../items.html?q=' + E(it['Name']) + '">' + E(item) + '</a>'
                if it else E(item) + '<span class="sub">（模板库无此物）</span>')
        dep_rows.append('<tr data-row data-cat="all" data-search="' + E(item.lower()) + '">'
                        + '<td>' + disp + '</td>'
                        + '<td class="num">' + E(rate) + '</td>'
                        + '<td class="num">' + str(qty) + '</td></tr>')
    attrs = [('等级', i(r['Level'])), ('HP', i(r['HP'])), ('MP', i(r['MP'])),
             ('经验', i(r['Exp'])), ('防', i(r['AC'])), ('魔防', i(r['MAC'])),
             ('攻', str(i(r['DC'])) + '-' + str(i(r['DCMax']))), ('魔攻', i(r['MC'])),
             ('道术', i(r['SC'])), ('速度', i(r['Speed'])), ('准确', i(r['Hit'])),
             ('攻击间隔', i(r['AttackSpeed'])), ('不死系', i(r['Undead']))]
    attr_html = ''.join('<span class="chip">' + E(k) + ' <i>' + E(str(v)) + '</i></span>'
                        for k, v in attrs)
    spawn_block = (toolbar('搜索地图…') + table(['地图', '数量', '刷新点'], sp_rows)
                   if sp_rows else '<div class="empty">本树刷怪表未配置该怪物</div>')
    drop_block = (toolbar('搜索物品…') + table(['物品', '概率', '数量'], dep_rows)
                  if dep_rows else '<div class="empty">无掉落配置</div>')
    return f"""
<p class="back"><a href="../monsters.html">← 怪物列表</a></p>
<h1>{ic_img(icon, 'icon lg')} {E(name)}</h1>
<div>{attr_html}</div>
<h2>分布 <span class="sub">{len(agg)} 张图 · 共 {total} 只</span></h2>
{spawn_block}
<h2>掉落 <span class="sub">{len(dep_rows)} 行</span></h2>
{drop_block}
"""


def page_mon_detail(d: Data, out: Path) -> None:
    md = out / 'mon'
    md.mkdir(exist_ok=True)
    for r in d.monsters:
        name = r['Name'].strip()
        (md / (safe_name(name) + '.html')).write_text(
            A.page(name, mon_detail(d, r), 'monsters.html', depth=1), encoding='utf-8')


def _pct(v: int, total: int) -> float:
    """格坐标 → 覆盖层百分比位置（钳到图内，避免 MonGen 越界坐标溢出容器）。"""
    if not total:
        return 0.0
    return max(0.4, min(99.6, v / total * 100.0))


def _is_guard_mon(d: Data, name: str) -> bool:
    """守卫/摆设型怪：不是可打的野怪刷新点，地图标注里不显示。

    判据（Monster.csv 模板属性，避免误伤 BOSS）：
      - Race=112 且 Lv>=99：弓箭手/弓箭护卫/恶魔弓箭手（土城/沙城守卫）；
      - Exp<=1 且 Lv>=99：练功师、卫士、沙巴克城墙/城门等摆设。
    真 BOSS（祖玛教主/赤月恶魔/虹魔教主等）Lv53~60、Exp>=7000，不会命中。
    """
    r = d.mon_by_name.get(name)
    if not r:
        return False
    race, lv, exp = i(r.get('Race')), i(r.get('Level')), i(r.get('Exp'))
    return (race == 112 and lv >= 99) or (exp <= 1 and lv >= 99)


def _map_overlay(d: Data, mid: str) -> str:
    """生成地图图片上的可切换标注覆盖层（怪物刷新点 + 出入口）。

    坐标口径与 render_maps 一致：小图 cx/W = x/w、大图 cx/W = x/w，
    故用格坐标 x/w、y/h 定位即可与底图精确对齐，与图片显示缩放无关。
    每条 MonGen 记录单独一个标记（同坐标会重叠），守卫型怪不标注。
    """
    size = d.map_size.get(mid)
    if not size:
        return ''
    w, h = size

    # 怪物刷新点：每条 MonGen 记录单独一个标记（不再按坐标合并）；
    # 过滤守卫/摆设型怪（见 _is_guard_mon），它们不是可打的野怪刷新点。
    # 同坐标多条会重叠，这是数据的真实形态（服务端也按每条记录各刷一群）。
    spawn_marks = []
    n_guard = 0
    # 同坐标的多条记录会完全重叠（如 D003 的 13 条全在 200,200），最上层图标会把
    # 其余全盖住，看起来像"只标了一种怪"。按坐标分组后做环形展开：每条记录仍保留
    # 自己的图标与 tooltip，但都能露出来（偏移仅用于显示，tooltip 里仍是真实坐标）。
    groups: dict[tuple[int, int], list[str]] = collections.defaultdict(list)
    for m, mon, cnt, x, y, iv in d.spawns:
        if m != mid:
            continue
        if _is_guard_mon(d, mon):
            n_guard += 1
            continue
        tip = f'{mon} ×{cnt}\n{x},{y}' + (f'\n刷新 {iv} 分钟' if iv > 0 else '')
        mr = d.mon_by_name.get(mon)
        ap = i(mr['Appr']) if mr else 0
        icon = rel('assets/icons/mobs/' + str(ap) + '.png', 1) if ap in d.icons['mobs'] else None
        face = ('<img src="' + E(icon) + '" alt="">') if icon else '<b class="mk-dot"></b>'
        groups[(x, y)].append((tip, face))

    for (x, y), items in groups.items():
        n = len(items)
        for k, (tip, face) in enumerate(items):
            if n <= 1:
                dx = dy = 0.0
            else:
                r = max(12.0, n * 17.0 / (2 * math.pi))
                ang = 2 * math.pi * k / n - math.pi / 2
                dx, dy = r * math.cos(ang), r * math.sin(ang)
            shift = (f' translate({dx:.1f}px,{dy:.1f}px)' if (dx or dy) else '')
            spawn_marks.append(
                '<span class="mk mk-spawn" data-layer="spawn" data-tip="' + E(tip) + '" '
                + f'style="left:{_pct(x, w):.3f}%;top:{_pct(y, h):.3f}%;'
                + 'transform:translate(-50%,-50%)' + shift + '">' + face + '</span>')

    # 出入口：按本图坐标聚合（出口用 g[1],g[2]；入口用 g[4],g[5]）
    gates: dict[tuple[int, int], list[str]] = collections.defaultdict(list)
    for g in d.gates_from.get(mid, []):
        gates[(g[1], g[2])].append(
            f'出口 → {E(d.map_name(g[3]))} ({g[3]} {g[4]},{g[5]})')
    for g in d.gates_to.get(mid, []):
        gates[(g[4], g[5])].append(
            f'入口 ← {E(d.map_name(g[0]))} ({g[0]} {g[1]},{g[2]})')
    gate_marks = []
    for (x, y), tips in sorted(gates.items()):
        tip = '\n'.join(tips)
        cls = 'mk-gate-out' if any(t.startswith('出口') for t in tips) else 'mk-gate-in'
        if len(tips) > 1:
            cls += ' mk-gate-multi'
        gate_marks.append(
            '<span class="mk mk-gate ' + cls + '" data-layer="gate" data-tip="'
            + E(tip) + '" ' + f'style="left:{_pct(x, w):.3f}%;top:{_pct(y, h):.3f}%">'
            + ('⇄' if len(tips) > 1 else ('↗' if 'out' in cls else '↙'))
            + '</span>')

    # 底图始终渲染：即使本图刷怪全被判为守卫/摆设、也没有出入口，
    # 也不能让整张地图消失（此前直接 return '' 会让 T131 这类图只剩一行说明文字）。
    toggles = ''
    if spawn_marks or gate_marks:
        toggles = (
            '<div class="map-toggles">'
            + ('<label><input type="checkbox" data-layer-toggle="spawn" checked> '
               f'怪物刷新点 ({len(spawn_marks)} 处'
               + (f'，已滤守卫 {n_guard}' if n_guard else '') + ')</label>'
               if spawn_marks else '')
            + ('<label><input type="checkbox" data-layer-toggle="gate" checked> '
               f'出入口 ({len(gates)} 处)</label>' if gate_marks else '')
            + '</div>')
    hint = ''
    if n_guard and not spawn_marks:
        hint = (f'<p class="sub">本图 {n_guard} 条刷怪配置均为守卫/摆设型'
                '（如练功师、弓箭护卫），按约定不标注刷新点。</p>')
    return (
        toggles + hint
        + '<div class="mapbox"><img class="mapbase" src="' + E(rel('assets/maps/' + safe_name(mid) + '.png', 1))
        + '" alt="' + E(d.map_name(mid)) + '" loading="lazy">'
        + '<div class="map-overlay">'
        + ''.join(spawn_marks) + ''.join(gate_marks)
        + '</div></div>')


def _flag_tip(tok: str) -> str:
    """标志 chip 的 tooltip：规格表释义 + 本服状态（已 HTML 转义，无则空串）。"""
    info = _FLAG_INFO.get(tok.split('(')[0])
    return (E(info[0] + '（本服：' + FSTATE[info[2]][0] + '）')
            if info else '')


def _flag_bases(d: Data, mid: str) -> list[str]:
    bases: list[str] = []
    for t in d.map_flags.get(mid, ()):
        b = t.split('(')[0]
        if b not in bases:
            bases.append(b)
    return bases


def _flag_chips(d: Data, mid: str) -> str:
    """地图详情页的 MapInfo 标志 chips；tooltip 用规格表的首行释义。"""
    toks = d.map_flags.get(mid)
    if not toks:
        return ''
    chips = []
    for t in toks:
        tip = _flag_tip(t)
        chips.append('<code class="mapflag"' + (f' title="{tip}"' if tip else '')
                     + '>' + E(t) + '</code>')
    return '<p class="sub">MapInfo 标志：' + ' '.join(chips) + '</p>'


def map_detail(d: Data, mid: str) -> str:
    size = d.map_size.get(mid)
    spawn = d.map_spawn.get(mid, {})
    total = sum(spawn.values())
    sp_rows = []
    for mon, cnt in sorted(spawn.items(), key=lambda kv: -kv[1]):
        m = d.mon_by_name.get(mon)
        ap = i(m['Appr']) if m else 0
        icon = rel('assets/icons/mobs/' + str(ap) + '.png', 1) if ap in d.icons['mobs'] else None
        lv = str(i(m['Level'])) if m else '—'
        ivs = sorted(v for v in d.map_spawn_iv.get(mid, {}).get(mon, ()) if v > 0)
        iv_text = '/'.join(str(v) for v in ivs) if ivs else '—'
        sp_rows.append(
            '<tr data-row data-cat="all" data-search="' + E(mon.lower()) + '">'
            + '<td>' + ic_img(icon, 'icon sm') + '</td>'
            + '<td>' + mon_link(d, mon, '../mon/') + '</td>'
            + '<td class="num">' + lv + '</td><td class="num">' + str(cnt) + '</td>'
            + '<td class="num">' + E(iv_text) + '</td></tr>')
    npc_rows = ''.join(
        '<tr data-row data-cat="all" data-search="' + E(nm.lower()) + '">'
        + '<td>' + ('<a href="../npc/' + safe_name(nm) + '.html">' + E(nm) + '</a>'
                    if nm in d.npc_by_name else E(nm))
        + '</td><td class="num">' + str(x) + '</td>'
        + '<td class="num">' + str(y) + '</td></tr>'
        for nm, x, y in d.map_npcs.get(mid, []))
    gate_rows = ''.join(
        '<tr data-row data-cat="all" data-search="' + E(d.map_name(g[3]).lower()) + '">'
        + '<td>出口</td><td class="num">' + f'{g[1]},{g[2]}' + '</td>'
        + '<td>' + map_link(d, g[3], '')
        + '<span class="sub"> ' + E(g[3]) + '</span></td>'
        + '<td class="num">' + f'{g[4]},{g[5]}' + '</td></tr>'
        for g in d.gates_from.get(mid, []))
    gate_in = ''.join(
        '<tr data-row data-cat="all" data-search="' + E(d.map_name(g[0]).lower()) + '">'
        + '<td>入口</td><td class="num">' + f'{g[4]},{g[5]}' + '</td>'
        + '<td>' + map_link(d, g[0], '')
        + '<span class="sub"> ' + E(g[0]) + '</span></td>'
        + '<td class="num">' + f'{g[1]},{g[2]}' + '</td></tr>'
        for g in d.gates_to.get(mid, []))
    return f"""
<p class="back"><a href="../maps.html">← 地图列表</a></p>
<h1>{E(d.map_name(mid))} <span class="sub">图号 {E(mid)}</span></h1>
<p class="sub">尺寸 {f'{size[0]}×{size[1]}' if size else '未知'} · 刷怪 {total} 只 ·
种类 {len(spawn)} · NPC {len(d.map_npcs.get(mid, []))}</p>
{_flag_chips(d, mid)}
{(_map_overlay(d, mid) + '<p class="sub">地图标注：怪物刷新点 / 出入口可用上方开关独立显示或隐藏；'
   '鼠标悬停标记看详情（点击标记打开原图）。</p>')
     if mid in d.maps_rendered else '<div class="empty">缺少 .map 文件，无法渲染</div>'}
<h2>刷怪分布</h2>
{toolbar('搜索怪物…') + table(['', '怪物', '等级', '数量', '刷新(分)'], sp_rows) if sp_rows else '<div class="empty">本图无刷怪配置</div>'}
<h2>NPC</h2>
{table(['名称', 'X', 'Y'], [npc_rows]) if npc_rows else '<div class="empty">无</div>'}
<h2>出入口</h2>
{table(['方向', '本图坐标', '目标地图', '目标坐标'], [gate_rows + gate_in]) if (gate_rows or gate_in) else '<div class="empty">无</div>'}
"""


def mapinfo_flag_section(d: Data) -> str:
    """maps.html 底部「MapInfo 地图标志」规格表 + 本棵树使用统计。"""
    if not MAPINFO_FLAGS:
        return ''
    used: dict[str, int] = collections.Counter()
    for toks in d.map_flags.values():
        for t in toks:
            used[t.split('(')[0]] += 1
    rows = []
    for t, eff, note, st in MAPINFO_FLAGS:
        label, cls = FSTATE[st]
        rows.append(
            '<tr><td><code class="mapflag">' + E(t) + '</code></td>'
            '<td>' + E(eff) + '</td><td class="sub">' + E(note) + '</td>'
            '<td class="num">' + (str(used[t.split('(')[0]])
                                   if used.get(t.split('(')[0]) else '—') + '</td>'
            '<td><span class="fst fst-' + cls + '">' + label + '</span></td></tr>')
    n_flag_maps = sum(1 for v in d.map_flags.values() if v)
    return (
        '<h2>MapInfo 地图标志</h2>'
        f'<p class="sub">MapInfo.txt 中 <code>[地图号 地图名]</code> 行 ] 之后的标志段，'
        f'空白分隔、可带括号参数（如 <code>NORECONNECT(0100)</code>）。'
        f'本树 {len(d.map_title)} 张图有 {n_flag_maps} 张登记了标志。'
        '效果与出处以火炬 Delphi 蓝本为准（取证见 GAME.md）；'
        '「本服状态」指 pyserver 是否消费该标志。'
        'GameOfMir 旁支另有 MUSIC / EXPRATE / NODROPITEM / NOCHAT / RUNHUMAN 等扩展标志，'
        '非本服蓝本、不列入本表；本服数据中的 <code>NOREBONNECT</code> 系原包笔误，'
        '匹配不到任何标志，无效果。</p>'
        + table(['标志', '效果', '参数与出处', '本服使用(图)', '本服状态'], rows))


def page_maps(d: Data, out: Path) -> None:
    rows = []
    n_spawn = 0
    n_nomap = 0
    flag_used: dict[str, int] = collections.Counter()
    for mid in d.map_title:
        size = d.map_size.get(mid)
        if size is None:
            n_nomap += 1               # 只登记无 .map：不列入本表（详情页仍生成，传送链可达）
            continue
        spawn = d.map_spawn.get(mid, {})
        bases = _flag_bases(d, mid)
        flag_used.update(bases)
        cat = 'spawn' if spawn else 'nospawn'
        n_spawn += bool(spawn)
        ivs = sorted({v for vals in d.map_spawn_iv.get(mid, {}).values()
                      for v in vals if v > 0})
        iv_text = '/'.join(str(v) for v in ivs) if ivs else '—'
        thumb = rel('assets/maps/' + safe_name(mid) + '.png', 0)
        flag_cell = ''.join(
            '<code class="mapflag"' + (f' title="{_flag_tip(b)}"' if _flag_tip(b) else '')
            + '>' + E(b) + '</code>' for b in bases) or '—'
        rows.append(
            '<tr data-row data-cat="' + cat
            + ''.join(' f:' + b for b in bases) + '" data-search="'
            + E((d.map_name(mid) + ' ' + mid + ' ' + ' '.join(spawn)
                 + ' ' + ' '.join(bases)).lower()) + '">'
            + '<td>' + ic_img(thumb if mid in d.maps_rendered else None, 'icon lg') + '</td>'
            + '<td><a href="maps/' + safe_name(mid) + '.html">' + E(d.map_name(mid)) + '</a></td>'
            + '<td class="mono">' + E(mid) + '</td>'
            + '<td>' + flag_cell + '</td>'
            + '<td class="num" data-v="' + str(size[0]) + '">' + f'{size[0]}×{size[1]}' + '</td>'
            + '<td class="num">' + str(len(spawn)) + '</td>'
            + '<td class="num">' + str(sum(spawn.values())) + '</td>'
            + '<td class="num">' + E(iv_text) + '</td>'
            + '<td class="num">' + str(len(d.map_npcs.get(mid, []))) + '</td>'
            + '<td class="num">' + str(len(d.gates_from.get(mid, []))) + '</td></tr>')
    flag_tabs = [('f:' + b, b + ' ' + str(c))
                 for b, c in flag_used.most_common() if b in _FLAG_INFO]
    body = f"""
<h1>地图 <span class="sub">{len(rows)} 张</span></h1>
<p class="sub">尺寸读自 .map 文件头；点名称进入详情（渲染图 / 刷怪分布 / NPC / 出入口）。
刷新(分)取 MonGen 第 7 列 ZenTime（同一图多档以 / 分隔）。
另有 {n_nomap} 张只有 MapInfo 登记、客户端资源里没有 .map 文件（数据包缺文件，非站点引用错误），
不列入本表——其详情页仍可由其它地图的出入口链接到达。标志列悬停看释义，下方表尾是
MapInfo 标志规格。</p>
{toolbar('搜索地图名 / 图号 / 怪物名 / 标志…',
         [('all', '全部 ' + str(len(rows))),
          ('spawn', '有怪物刷新 ' + str(n_spawn)),
          ('nospawn', '无怪物刷新 ' + str(len(rows) - n_spawn))] + flag_tabs)}
{table(['', '名称', '图号', '标志', '尺寸', '怪物种类', '刷怪总数', '刷新(分)', 'NPC', '出口'], rows)}
{mapinfo_flag_section(d)}
"""
    (out / 'maps.html').write_text(A.page('地图', body, 'maps.html'), encoding='utf-8')
    md = out / 'maps'
    md.mkdir(exist_ok=True)
    for mid in d.map_title:
        (md / (safe_name(mid) + '.html')).write_text(
            A.page(d.map_name(mid), map_detail(d, mid), 'maps.html', depth=1),
            encoding='utf-8')


def npc_detail(d: Data, name: str) -> str:
    locs = d.npc_by_name[name]
    goods = d.npc_goods.get(name, [])
    ap = locs[0]['appr']
    icon = rel('assets/icons/npc/' + str(ap) + '.png', 1) if ap in d.icons['npc'] else None
    kind = '商人' if any(l['merchant'] for l in locs) else '固定 NPC'
    loc_rows = ''.join(
        '<tr data-row data-cat="all" data-search="'
        + E(d.map_name(l['map']).lower() + ' ' + l['map']) + '">'
        + '<td>' + map_link(d, l['map'], '../maps/')
        + '<span class="sub"> ' + E(l['map']) + '</span></td>'
        + '<td class="num">' + str(l['x']) + '</td>'
        + '<td class="num">' + str(l['y']) + '</td>'
        + '<td class="mono">' + E(l['script']) + '</td></tr>'
        for l in sorted(locs, key=lambda r: (r['map'], r['x'], r['y'])))
    goods_rows = []
    for g in goods:
        it = d.item_by_name.get(norm_item(g['name']))
        if it:
            lk = i(it['Looks'])
            gicon = rel('assets/icons/items/' + str(lk) + '.png', 1) if lk in d.icons['items'] else None
            disp = ('<a href="../items.html?q=' + E(it['Name']) + '">' + E(g['name'])
                    + '</a>')
        else:
            gicon = None
            disp = E(g['name']) + '<span class="sub">（模板库无此物）</span>'
        goods_rows.append(
            '<tr data-row data-cat="all" data-search="' + E(g['name'].lower()) + '">'
            + '<td>' + ic_img(gicon, 'icon sm') + '</td>'
            + '<td>' + disp + '</td>'
            + '<td class="num" data-v="' + str(g['price']) + '">' + str(g['price']) + '</td>'
            + '<td class="num" data-v="' + str(g['stock']) + '">' + str(g['stock']) + '</td></tr>')
    goods_block = (table(['', '名称', '售价', '库存'], goods_rows)
                   if goods_rows else '<div class="empty">该 NPC 无商品出售（或脚本无 [goods] 段）</div>')
    return f"""
<p class="back"><a href="../npcs.html">← NPC 列表</a></p>
<h1>{ic_img(icon, 'icon lg')} {E(name)}</h1>
<div><span class="chip">类型 <i>{kind}</i></span>
<span class="chip">位置 <i>{len(locs)} 处</i></span>
<span class="chip">商品 <i>{len(goods)}</i></span></div>
<h2>位置</h2>
{table(['地图', 'X', 'Y', '脚本'], [loc_rows])}
<h2>售卖商品 <span class="sub">售价 = 原价 × 1.1 × 脚本倍率（Delphi ObjNpc.pas CheckItemPrice/GetUserPrice 同款链路）</span></h2>
{goods_block}
"""


def page_npcs(d: Data, out: Path) -> None:
    rows = []
    for name in sorted(d.npc_by_name):
        locs = d.npc_by_name[name]
        goods = d.npc_goods.get(name, [])
        ap = locs[0]['appr']
        icon = rel('assets/icons/npc/' + str(ap) + '.png', 0) if ap in d.icons['npc'] else None
        kind = '商人' if any(l['merchant'] for l in locs) else '固定 NPC'
        maps = sorted({l['map'] for l in locs})
        maplinks = ' '.join(map_link(d, m, 'maps/') for m in maps)
        rows.append(
            '<tr data-row data-cat="' + kind + '" data-search="'
            + E((name + ' ' + ' '.join(maps)).lower()) + '">'
            + '<td>' + ic_img(icon, 'icon sm') + '</td>'
            + '<td><a href="npc/' + safe_name(name) + '.html">' + E(name) + '</a></td>'
            + '<td>' + kind + '<span class="sub"> / ' + str(len(locs)) + ' 处</span></td>'
            + '<td>' + maplinks + '</td>'
            + '<td class="num" data-v="' + str(len(goods)) + '">'
            + (str(len(goods)) if goods else '—') + '</td></tr>')
    tabs = [('all', '全部'), ('商人', '商人'), ('固定 NPC', '固定 NPC')]
    body = f"""
<h1>NPC <span class="sub">{len(d.npc_by_name)} 个</span></h1>
<p class="sub">来源 Npcs.txt / MerChant.txt；商品来自 Market_Def 与 Npc_Def 脚本的
[goods] 段（Gee 风格 #CALL 子脚本自动回退）。点名称看位置与售卖物。</p>
{toolbar('搜索 NPC 名 / 地图…', tabs)}
{table(['', '名称', '类型', '所在地图', '商品数'], rows)}
"""
    (out / 'npcs.html').write_text(A.page('NPC', body, 'npcs.html'), encoding='utf-8')
    nd = out / 'npc'
    nd.mkdir(exist_ok=True)
    for name in d.npc_by_name:
        (nd / (safe_name(name) + '.html')).write_text(
            A.page(name, npc_detail(d, name), 'npcs.html', depth=1), encoding='utf-8')


def page_dist(d: Data, out: Path) -> None:
    rows = []
    for mid in d.map_title:
        spawn = d.map_spawn.get(mid, {})
        if not spawn:
            continue
        chips = ''.join(chip(mon, f'×{cnt}',
                             ('mon/' + safe_name(mon) + '.html')
                             if mon in d.mon_by_name else None)
                        for mon, cnt in sorted(spawn.items(), key=lambda kv: -kv[1]))
        rows.append(
            '<tr data-row data-cat="all" data-search="'
            + E((d.map_name(mid) + ' ' + mid + ' ' + ' '.join(spawn)).lower()) + '">'
            + '<td><a href="maps/' + safe_name(mid) + '.html">' + E(d.map_name(mid))
            + '</a><span class="sub"> ' + E(mid) + '</span></td>'
            + '<td class="num">' + str(sum(spawn.values())) + '</td>'
            + '<td>' + chips + '</td></tr>')
    body = f"""
<h1>怪物分布 <span class="sub">{len(rows)} 张有刷怪的图</span></h1>
<p class="sub">每张图的怪物种类与数量（MonGen.txt 汇总）；点怪物看详情。搜索框可搜图名或怪物名。</p>
{toolbar('搜索地图 / 怪物名…')}
{table(['地图', '刷怪总数', '怪物分布（×数量）'], rows)}
"""
    (out / 'dist.html').write_text(A.page('怪物分布', body, 'dist.html'), encoding='utf-8')


def _drop_icon(d: Data, name: str, kind: str) -> str:
    """按物品/怪物名取小图标（用于掉落表的来源/掉落物列）。"""
    r = (d.item_by_name if kind == 'items' else d.mon_by_name).get(name)
    if not r:
        return ''
    key = i(r['Looks']) if kind == 'items' else i(r['Appr'])
    if key not in d.icons[kind]:
        return ''
    return rel(f'assets/icons/{kind}/{key}.png', 0)


def _calc_rate(rate_str: str) -> float:
    """原表 n/m → 计算后爆率（0~1）。倍率当前全 1.0，实际爆率即 n/m。"""
    try:
        n, m = rate_str.split('/', 1)
        return min(1.0, int(n) / int(m))
    except (ValueError, ZeroDivisionError):
        return 0.0


def _rate_text(rate_str: str) -> str:
    """计算后爆率的可读文本（<1% 保留 3 位，否则 1 位）。"""
    p = _calc_rate(rate_str) if isinstance(rate_str, str) else float(rate_str)
    pct = p * 100
    return (f'{pct:.3f}%' if pct < 1 else f'{pct:.1f}%')


def page_drops(d: Data, out: Path) -> None:
    by_mon = []
    for mon, entries in sorted(d.drops.items(), key=lambda kv: -len(kv[1])):
        mr = d.mon_by_name.get(mon)
        ap = i(mr['Appr']) if mr else 0
        micon = ic_img(rel('assets/icons/mobs/' + str(ap) + '.png', 0)
                       if ap in d.icons['mobs'] else None, 'icon sm')
        chips = []
        for rate, item, qty in entries:
            chips.append(drop_chip(_drop_icon(d, item, 'items'), item, rate, qty,
                                   mon + ' ' + item))
        by_mon.append(
            '<tr data-row data-cat="all" data-search="'
            + E((mon + ' ' + ' '.join(e[1] for e in entries)).lower()) + '">'
            + '<td>' + micon + '</td>'
            + '<td>' + mon_link(d, mon, 'mon/') + '</td>'
            + '<td class="num">' + str(len(entries)) + '</td>'
            + '<td class="num ratecell"></td>'
            + '<td>' + ''.join(chips) + '</td></tr>')
    by_item = []
    for item, recs in sorted(d.item_dropped_by.items()):
        it = d.item_by_name.get(item)
        name = it['Name'] if it else item
        lk = i(it['Looks']) if it else 0
        iicon = ic_img(rel('assets/icons/items/' + str(lk) + '.png', 0)
                       if lk in d.icons['items'] else None, 'icon sm')
        # 来源按计算后爆率降序；爆率默认隐藏，搜索命中物品后前端才显示
        ordered = sorted(recs, key=lambda x: -_calc_rate(x[1]))
        chips = []
        for m, r in ordered:
            href = ('mon/' + safe_name(m) + '.html') if m in d.mon_by_name else None
            chips.append(drop_chip(_drop_icon(d, m, 'mobs'), m, r, 1, m, href))
        best = max((_calc_rate(r) for _, r in recs), default=0.0)
        best_txt = _rate_text(best) if best else '—'
        disp = '<a href="items.html?q=' + E(it['Name']) + '">' + E(name) + '</a>' if it else E(name)
        by_item.append(
            '<tr data-row data-cat="all" data-search="'
            + E((name + ' ' + ' '.join(x[0] for x in recs)).lower()) + '">'
            + '<td>' + iicon + '</td>'
            + '<td>' + disp + '</td>'
            + '<td class="num ratecell" data-v="' + f'{best:.6f}' + '" data-text="'
            + E(best_txt) + '"></td>'
            + '<td class="num">' + str(len(recs)) + '</td>'
            + '<td>' + ''.join(chips) + '</td></tr>')
    body = f"""
<h1>掉落</h1>
<p class="sub">来源 MonItems/*.txt。爆率默认不显示；在搜索框输入物品名（如「基本剑术」）后，命中行的「计算后爆率」列与来源 chip 才显示对应爆率（原表 1/N × 倍率，当前倍率均为 1）。「按怪物」表按命中物品显示对应爆率，「按物品」表显示该物品各来源爆率；清空搜索即恢复隐藏。</p>
{toolbar('搜索怪物 / 物品名…（同时过滤两张表）')}
<h2>按怪物 <span class="sub">{len(by_mon)} 种</span></h2>
{table(['', '怪物', '掉落种类', '计算后爆率', '掉落物（原表概率 · 计算后爆率）'], by_mon,
       extra_attrs=' data-rate-col="3"')}
<h2>按物品 <span class="sub">{len(by_item)} 种</span></h2>
{table(['', '物品', '计算后爆率', '来源数', '掉落来源（原表概率 · 计算后爆率）'], by_item,
       extra_attrs=' data-rate-col="2" data-rate-match="all"')}
"""
    (out / 'drops.html').write_text(A.page('掉落', body, 'drops.html'), encoding='utf-8')


# ---------------------------------------------------------------- 主流程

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
        from pyserver.content_filter import HighDropRule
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

    page_index(d, out)
    page_items(d, out)
    page_skills(d, out)
    page_monsters(d, out)
    page_mon_detail(d, out)
    page_maps(d, out)
    page_npcs(d, out)
    page_dist(d, out)
    page_drops(d, out)
    page_summons(d, out)

    # 手工维护页：scripts/website_static/*.html 原样复制进站点（内容不做动态生成）
    static = Path(__file__).resolve().parent / 'website_static'
    for f in sorted(static.glob('*.html')):
        (out / f.name).write_bytes(f.read_bytes())

    log(f'页面 {sum(1 for _ in out.rglob("*.html"))} 个 · 输出 {out}')
    print('\n'.join(logs))
    if a.open:
        webbrowser.open((out / 'index.html').as_uri())


if __name__ == '__main__':
    main()