"""scanstate.py — 记住各页上次扫描的时间、目录与结果列表。

存到 `cache/scan_state.json`（本地状态，不入库）。下次打开工具时各页会自动
恢复上次的列表，并在「扫描」按钮旁显示上次扫描时间；文件已不存在的条目跳过。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import lyrics_core as core

from musiclib import config as C

STATE_PATH = C.TOOL_DIR / "cache" / "scan_state.json"


def _all() -> dict:
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:                                # noqa: BLE001
        return {}


def load(page: str) -> dict:
    return (_all().get("pages") or {}).get(page) or {}


def _song_to_dict(s) -> dict:
    return {
        "audio": str(s.audio),
        "lrc": str(s.lrc) if getattr(s, "lrc", None) else "",
        "ttml": str(s.ttml) if getattr(s, "ttml", None) else "",
        "title": getattr(s, "title", ""),
        "artist": getattr(s, "artist", ""),
        "album": getattr(s, "album", ""),
        "duration": int(getattr(s, "duration", 0) or 0),
        "rel": getattr(s, "rel", ""),
        "warn": getattr(s, "warn", ""),
    }


def save(page: str, root, songs) -> None:
    data = _all()
    data["version"] = 1
    pages = data.setdefault("pages", {})
    pages[page] = {
        "at": time.strftime("%Y-%m-%d %H:%M"),
        "root": str(root or ""),
        "count": len(songs),
        "songs": [_song_to_dict(s) for s in songs],
    }
    try:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        STATE_PATH.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception:                                # noqa: BLE001
        pass


def songs_from_state(data: dict) -> list:
    out = []
    for d in data.get("songs") or []:
        audio = Path(str(d.get("audio") or ""))
        if not audio.exists():
            continue
        out.append(core.Song(
            audio=audio,
            lrc=Path(d["lrc"]) if d.get("lrc") else None,
            ttml=Path(d["ttml"]) if d.get("ttml") else None,
            title=str(d.get("title") or ""),
            artist=str(d.get("artist") or ""),
            album=str(d.get("album") or ""),
            duration=int(d.get("duration") or 0),
            rel=str(d.get("rel") or ""),
            warn=str(d.get("warn") or ""),
        ))
    return out
