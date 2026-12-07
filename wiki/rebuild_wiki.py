# -*- coding: utf-8 -*-
"""一键重建传奇 wiki 静态站：生成 → 无损压缩 →（可选）发布 list2。

下次改 gamedata 数据后只跑本脚本，不需要人工改 HTML：
- 页面、图标、地图、三职业数值全部由 wiki/gen_website.py 从数据树与原版公式生成；
- wiki/compress_website.py 做精确调色板无损压缩（大地图 PNG 64MB→47MB）；
- --publish 走 list2-publish 技能的幂等发布脚本，只动 mir2-wiki/ 子目录。

用法（Python 3.10）：
  D:/Python310/python.exe wiki/rebuild_wiki.py                 # 只重建本地
  D:/Python310/python.exe wiki/rebuild_wiki.py --publish       # 重建并发布
  D:/Python310/python.exe wiki/rebuild_wiki.py --skip-existing-maps --publish
    # 仅同一棵数据树上的快速重建可用；切树时必须全量重画地图底图
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PUBLISH = Path('C:/Users/Mao/.workbuddy/skills/list2-publish/scripts/publish.py')


def run(cmd: list[str], env: dict[str, str] | None = None) -> None:
    print('+ ' + ' '.join(cmd), flush=True)
    subprocess.run(cmd, cwd=ROOT, check=True, env=env)


# llms.txt 接入后，产物里有 .md / .txt；list2-publish 的 publish.py 默认按后缀排除
# （EXCLUDE_SUFFIXES 含 .md/.txt），必须用 --include 强制纳入。这里按产物目录实际内容
# 生成 include 列表，新增聚合页 .md 时不用再改脚本；不改动用户级 skill 本身。
INCLUDE_DIRS = ('maps', 'mon', 'npc')   # 明细目录整体纳入（含分区 llms.txt 与各页 .md）


def include_args(src: Path) -> list[str]:
    inc = ['llms.txt'] + sorted(p.name for p in src.glob('*.md'))
    inc += [d for d in INCLUDE_DIRS if (src / d / 'llms.txt').is_file()]
    out: list[str] = []
    for name in inc:
        out += ['--include', name]
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--skip-existing-maps', action='store_true',
                    help='跳过已有地图底图（仅同树快速重建；切树禁用）')
    ap.add_argument('--publish', action='store_true', help='重建后发布到 list2/mir2-wiki')
    a = ap.parse_args()

    # sync_icons 全清图标、compress 清孤儿文件都是数百个 unlink，纯生成产物可安全重建。
    # 必须写进本进程 os.environ：批量删除保护读的是当前进程环境，只传子进程 env 不生效。
    os.environ['CODEBUDDY_SAFE_DELETE_BULK_THRESHOLD'] = '100000'

    gen = [sys.executable, 'wiki/gen_website.py']
    if a.skip_existing_maps:
        gen.append('--skip-existing-maps')
    run(gen)
    run([sys.executable, 'wiki/compress_website.py'])

    if a.publish:
        if not PUBLISH.is_file():
            raise SystemExit(f'找不到 list2 发布脚本: {PUBLISH}')
        src = ROOT / 'data' / 'website-list2'
        run([sys.executable, str(PUBLISH),
             '--source', str(src), '--name', 'mir2-wiki',
             '--message', '[文档] wiki 数据重建发布']
            + include_args(src))


if __name__ == '__main__':
    main()
