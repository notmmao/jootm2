# -*- coding: utf-8 -*-
"""薄转发入口：一键重建脚本已迁到 wiki/rebuild_wiki.py。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wiki.rebuild_wiki import main  # noqa: F401,E402

if __name__ == '__main__':
    main()
