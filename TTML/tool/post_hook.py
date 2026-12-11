#!/usr/bin/env python
"""post_hook.py — Go 下载器（start.bat）下载完成后的入口。

Go 通过环境变量 AMDL_POST_CMD 调用：
    python post_hook.py --file "<下载的.m4a>"

会依次询问：
    下载歌词？[Y/n]      → 多源抓取 → 必要时拉起确认页 → 写 .lrc + .ttml
    元数据还原？[Y/n]    → 多源原名/封面候选 → 确认页 → 写标签
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from musiclib.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(["post"] + sys.argv[1:]))
