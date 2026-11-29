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
from pyserver.util import delphi_round as _round  # noqa: E402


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
        for mid, mon, cnt, x, y in self.spawns:
            self.mon_spawn[mon].append((mid, x, y, cnt))
            self.mon_map_total[mon][mid] += cnt
            self.map_spawn[mid][mon] += cnt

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
        self.spawns: list[tuple[str, str, int, int, int]] = []   # map 怪 数量 x y
        for ln in decode(self.envir / 'MonGen.txt').splitlines():
            p = ln.split()
            if len(p) >= 6 and not ln.lstrip().startswith(';'):
                self.spawns.append((p[0], p[3], i(p[5]), i(p[1]), i(p[2])))
        self.mon_spawn: dict[str, list[tuple[str, int, int, int]]] = \
            collections.defaultdict(list)
        self.mon_map_total: dict[str, dict[str, int]] = collections.defaultdict(
            lambda: collections.defaultdict(int))
        self.map_spawn: dict[str, dict[str, int]] = collections.defaultdict(
            lambda: collections.defaultdict(int))
        for mid, mon, cnt, x, y in self.spawns:
            self.mon_spawn[mon].append((mid, x, y, cnt))
            self.mon_map_total[mon][mid] += cnt
            self.map_spawn[mid][mon] += cnt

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
    for m, mon, cnt, x, y in d.spawns:
        if m != mid:
            continue
        if _is_guard_mon(d, mon):
            n_guard += 1
            continue
        tip = f'{mon} ×{cnt}\n{x},{y}'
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
        sp_rows.append(
            '<tr data-row data-cat="all" data-search="' + E(mon.lower()) + '">'
            + '<td>' + ic_img(icon, 'icon sm') + '</td>'
            + '<td>' + mon_link(d, mon, '../mon/') + '</td>'
            + '<td class="num">' + lv + '</td><td class="num">' + str(cnt) + '</td></tr>')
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
{(_map_overlay(d, mid) + '<p class="sub">地图标注：怪物刷新点 / 出入口可用上方开关独立显示或隐藏；'
   '鼠标悬停标记看详情（点击标记打开原图）。</p>')
     if mid in d.maps_rendered else '<div class="empty">缺少 .map 文件，无法渲染</div>'}
<h2>刷怪分布</h2>
{toolbar('搜索怪物…') + table(['', '怪物', '等级', '数量'], sp_rows) if sp_rows else '<div class="empty">本图无刷怪配置</div>'}
<h2>NPC</h2>
{table(['名称', 'X', 'Y'], [npc_rows]) if npc_rows else '<div class="empty">无</div>'}
<h2>出入口</h2>
{table(['方向', '本图坐标', '目标地图', '目标坐标'], [gate_rows + gate_in]) if (gate_rows or gate_in) else '<div class="empty">无</div>'}
"""


def page_maps(d: Data, out: Path) -> None:
    rows = []
    n_spawn = 0
    for mid in d.map_title:
        size = d.map_size.get(mid)
        spawn = d.map_spawn.get(mid, {})
        cat = 'spawn' if spawn else 'nospawn'
        n_spawn += bool(spawn)
        thumb = rel('assets/maps/' + safe_name(mid) + '.png', 0)
        rows.append(
            '<tr data-row data-cat="' + cat + '" data-search="'
            + E((d.map_name(mid) + ' ' + mid + ' ' + ' '.join(spawn)).lower()) + '">'
            + '<td>' + ic_img(thumb if mid in d.maps_rendered else None, 'icon lg') + '</td>'
            + '<td><a href="maps/' + safe_name(mid) + '.html">' + E(d.map_name(mid)) + '</a></td>'
            + '<td class="mono">' + E(mid) + '</td>'
            + '<td class="num" data-v="' + str(size[0] if size else 0) + '">'
            + (f'{size[0]}×{size[1]}' if size else '<span class="warn">缺 .map</span>')
            + '</td>'
            + '<td class="num">' + str(len(spawn)) + '</td>'
            + '<td class="num">' + str(sum(spawn.values())) + '</td>'
            + '<td class="num">' + str(len(d.map_npcs.get(mid, []))) + '</td>'
            + '<td class="num">' + str(len(d.gates_from.get(mid, []))) + '</td></tr>')
    missing = sum(1 for mid in d.map_title if mid not in d.map_size)
    body = f"""
<h1>地图 <span class="sub">{len(d.map_title)} 张</span></h1>
<p class="sub">尺寸读自 .map 文件头；点名称进入详情（渲染图 / 刷怪分布 / NPC / 出入口）。
其中 {missing} 张只有 MapInfo 登记、客户端资源里没有 .map 文件（标「缺 .map」），
是数据包本身缺文件，不是站点引用错误。</p>
{toolbar('搜索地图名 / 图号 / 怪物名…',
         [('all', '全部'), ('spawn', '有怪物刷新 ' + str(n_spawn)),
          ('nospawn', '无怪物刷新 ' + str(len(d.map_title) - n_spawn))])}
{table(['', '名称', '图号', '尺寸', '怪物种类', '刷怪总数', 'NPC', '出口'], rows)}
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

    log(f'页面 {sum(1 for _ in out.rglob("*.html"))} 个 · 输出 {out}')
    print('\n'.join(logs))
    if a.open:
        webbrowser.open((out / 'index.html').as_uri())


if __name__ == '__main__':
    main()