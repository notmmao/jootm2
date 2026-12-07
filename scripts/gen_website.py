# -*- coding: utf-8 -*-
"""薄转发入口：生成器本体已迁到 wiki/gen_website.py。

保留本文件只为兼容历史调用方（scripts/switch_data.py 的提示命令、
scripts/test_content_filter.py 的 `import gen_website`）。新代码请直接用
`python wiki/gen_website.py`。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wiki.gen_website import *          # noqa: F401,F403,E402
from wiki.gen_website import Data, main  # noqa: F401,E402

if __name__ == '__main__':
    main()
