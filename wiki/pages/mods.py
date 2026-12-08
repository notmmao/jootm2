# -*- coding: utf-8 -*-
"""模组页：线上启用的 mod 内容包清单（版本 / 简介）。

只列线上（`mods/mods.server.json` 部署清单，服务器以此为准），本地未启用的不上站；
清单内容读各 mod 的 `mod.json` + `readme.md`——均为事实陈列，不含公式，
不走 pyserver/mods.py 的运行期加载（那里带副作用打印且只装已启用的）。
"""
from __future__ import annotations

import json
from pathlib import Path

from wiki import assets as A
from wiki.core.data import Data
from wiki.core.render import E, table

ROOT = Path(__file__).resolve().parents[2]


def _read_enabled(p: Path) -> list[str]:
    try:
        v = json.loads(p.read_text(encoding='utf-8')).get('enabled', [])
        return [str(x) for x in v if isinstance(x, str)]
    except (OSError, ValueError, AttributeError):
        return []


def _readme_summary(root: Path) -> str:
    """readme.md 的「期望」段首段作为一句话简介；缺文件/缺段返回空。"""
    try:
        lines = (root / 'readme.md').read_text(encoding='utf-8').splitlines()
    except OSError:
        return ''
    in_exp = False
    for ln in lines:
        s = ln.strip()
        if s.startswith('## '):
            in_exp = (s[3:].strip() == '期望')
            continue
        if in_exp and s and not s.startswith('#'):
            return s
    return ''


def load_mods(root: Path = ROOT) -> list[dict]:
    """线上启用的 mod（按 mods.server.json 部署顺序），每行一个 dict。"""
    mods_dir = root / 'mods'
    if not mods_dir.is_dir():
        return []
    rows = []
    for mid in _read_enabled(mods_dir / 'mods.server.json'):
        mroot = mods_dir / mid
        if not (mroot / 'mod.json').is_file():
            continue
        try:
            manifest = json.loads((mroot / 'mod.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            manifest = {}
        rows.append({
            'id': mid,
            'name': str(manifest.get('name') or mid),
            'version': str(manifest.get('version') or '—'),
            'desc': _readme_summary(mroot),
        })
    return rows


def page_mods(d: Data, out: Path) -> None:
    rows = load_mods()
    trs = ['<tr><td>' + E(r['id']) + '</td><td>' + E(r['name']) + '</td><td>'
           + E(r['version']) + '</td><td>' + E(r['desc']) + '</td></tr>'
           for r in rows]
    body = f"""
<h1>模组 <span class="sub">{len(rows)} 个内容包</span></h1>
<p class="sub">本服的 mod 内容包系统（原版没有的能力，登记于
<a href="differences.html">本服差异</a>）：每个 mod 是 <code>mods/&lt;id&gt;/</code> 下一个目录，
含数据（与 gamedata 同构）与 PNG 图集，编辑 <code>mods.json</code> 开关、重启生效。
mod 专用外观号段：怪物 Appr≥1000 / NPC Appr≥200 / 物品 Looks≥10000，不占用原版号。
本页只列线上启用的内容包（mods.server.json 部署清单）。</p>
{table(['mod', '名称', '版本', '简介'], trs, row_attr=False)}
"""
    (out / 'mods.html').write_text(
        A.page('模组', body, 'mods.html', md='mods.md'), encoding='utf-8')
