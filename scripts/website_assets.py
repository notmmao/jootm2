# -*- coding: utf-8 -*-
"""薄转发入口：样式表与前端脚本已迁到 wiki/assets.py。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wiki.assets import CSS, JS, NAV, page  # noqa: F401,E402
