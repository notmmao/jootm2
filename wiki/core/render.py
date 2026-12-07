# -*- coding: utf-8 -*-
"""渲染辅助：HTML 片段构造器与链接/爆率小工具（不读数据、不写文件）。"""
from __future__ import annotations

import html
from pathlib import Path

from wiki.core.data import Data, safe_name
from wiki.data.formulas import FSTATE

E = html.escape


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
          extra_attrs: str = '', numeric_headers: bool = False) -> str:
    """numeric_headers=True 时所有表头按数值列右对齐（用于整表都是数值的列）。"""
    ths = []
    for idx, h in enumerate(headers):
        cls = ('num' if numeric_headers else
               'wico' if (idx == 0 and h == '') else ('num' if h in NUM_HEAD else ''))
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

def _frow(name: str, expr: str, note: str, status: str) -> str:
    label, cls = FSTATE[status]
    return ('<tr><td>' + E(name) + '</td><td class="attr"><code>' + E(expr)
            + '</code></td><td>' + E(note) + '</td><td><span class="fst fst-'
            + cls + '">' + label + '</span></td></tr>')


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
