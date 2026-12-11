"""config.py — config.yaml 读取/写入 + 默认值。

配置文件位置：D:\\Music\\TTML\\tool\\config.yaml
（同目录，Go 下载器与 Python 工具共用；Go 侧以后用 yaml.v3 读同样的键）
"""
from __future__ import annotations

import copy
import shutil
from pathlib import Path

try:                                     # 允许没装 PyYAML 时退化为内置默认值
    import yaml
except Exception:                        # noqa: BLE001
    yaml = None

TOOL_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = TOOL_DIR / "config.yaml"

DEFAULTS: dict = {
    "paths": {
        "music_roots": [r"D:\Music"],
        "ttml_out": r"D:\Music\TTML",
        "media_user_token": r"D:\Music\media-user-token.txt",
        "python": r"E:\LRCGen\venv\Scripts\python.exe",
        "ffmpeg": r"E:\LRCGen\bin\ffmpeg.exe",
        "lx_roots": [r"D:\Music\lx.music"],
        "am_roots": [r"D:\Music\Apple Music ALAC\ALAC"],
    },
    # 顺序 = 优先级（越靠前越优先）。lrc / ttml 分开配置。
    "sources": {
        "lrc": ["netease", "qq", "am", "kugou"],
        "ttml": ["am", "netease", "qq", "kugou", "amll"],
        "cover": ["itunes", "am", "netease", "qq", "kugou"],
        "meta": ["itunes", "am", "netease", "qq", "kugou"],
    },
    "amdl": {
        "repo": r"D:\Music\apple-music-alac-downloader-main",
        "emulator": r"D:\AndroidStudio\SDK\emulator\emulator.exe",
        "avd_name": "AppleMusic",
        "port_frida": 27042,
        "port_agent": 10020,
        "post_py": r"E:\LRCGen\venv\Scripts\python.exe",
        "post_script": r"D:\Music\TTML\tool\post_hook.py",
        "legacy_lyrics": False,
    },
    "behavior": {
        "write_lrc": True,
        "write_ttml": True,
        "write_translate": True,
        "translate_sources": ["netease", "qq", "am", "existing"],
        "confirm": "always",          # always | multiple | manual
        "theme": "dark",              # dark | light | auto
        "lazy": "first",              # 勾选“我懒得看了”时：first（选第一）| skip_low（低置信跳过）| skip
        "lazy_min_score": 0.62,
        "skip_existing": True,
        "overwrite": "ask",           # ask | always | never（写盘前有旧文件时）
        "backup": True,
        "cover_backup": False,     # 封面写入默认不整份备份音频（无损歌很大）
        "cover_file": False,       # 是否额外写封面文件；平铺目录用 <歌名>.cover.jpg

        "proxy": "",
        "am_storefront": "cn",
        "am_language": "zh-Hans",
        "am_lyrics_language": "zh-Hans",
        "throttle": 1.0,
        "report_dir": r"D:\Music\TTML\reports",
        "confirm_timeout": 600,
    },
}


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def load(path: str | Path | None = None) -> dict:
    """读取配置（与默认值深度合并）。文件不存在时返回默认值，不写盘。"""
    p = Path(path) if path else DEFAULT_CONFIG_PATH
    if not p.exists() or yaml is None:
        return copy.deepcopy(DEFAULTS)
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except Exception:                     # noqa: BLE001
        data = {}
    return _merge(DEFAULTS, data if isinstance(data, dict) else {})


def save(cfg: dict, path: str | Path | None = None) -> Path:
    p = Path(path) if path else DEFAULT_CONFIG_PATH
    if yaml is None:
        raise RuntimeError("需要 PyYAML 才能写 config.yaml：pip install pyyaml")
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists():
        shutil.copy2(p, p.with_suffix(p.suffix + ".bak"))
    p.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return p


def ensure(path: str | Path | None = None) -> Path:
    """不存在就生成一份默认 config.yaml。"""
    p = Path(path) if path else DEFAULT_CONFIG_PATH
    if not p.exists():
        save(DEFAULTS, p)
    return p


def token_file(cfg: dict) -> Path:
    return Path(cfg["paths"].get("media_user_token") or "")
