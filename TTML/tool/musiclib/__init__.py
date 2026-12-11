"""musiclib — 多源歌词 / 封面 / 元数据共享核心。

设计目标：
  * 只依赖标准库（可选 mutagen / Pillow / PyYAML）
  * 可被 TTML/tool 的 GUI/CLI、新的独立工具、以及 Go 下载器的 post hook 复用
  * Apple Music（media-user-token）作为一等源

配置：同目录 ../config.yaml（首次运行自动生成）
"""
from __future__ import annotations

import sys
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent.parent
if str(TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(TOOL_DIR))

__all__ = ["TOOL_DIR"]
