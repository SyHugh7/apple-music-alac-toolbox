#!/usr/bin/env python
"""gui_app.py — 新入口：歌词 / 封面 / 元数据 分页工具。

旧界面 lyrics_gui.py 仍然保留（单页版）。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from gui.app import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
