# -*- coding: utf-8 -*-
"""薄转发入口：无损压缩脚本已迁到 wiki/compress_website.py。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wiki.compress_website import compress_png, main  # noqa: F401,E402

if __name__ == '__main__':
    main()
