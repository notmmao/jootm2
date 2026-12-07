# -*- coding: utf-8 -*-
"""数据装载：读 gamedata 树 → Data 对象（纯数据 + 派生索引，零渲染）。

content_policy 剥离与 pyserver/world.py 的 filter_world 同口径：
默认剥离「我本沉默」私服内容，high_drop.reset 命中的怪只换掉落表。
"""
from __future__ import annotations

import ast
import collections
import csv
import re
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pyserver.content_filter import ContentPolicy, filter_drop_tables  # noqa: E402
from wiki.data.items import ITEM_CAT, ITEM_SUB                          # noqa: E402
from wiki.data.jobs import NEED_NAME                                    # noqa: E402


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
