"""search.py — 搜索词构造（兼容 LX Music 平铺文件 / AM 英文名 / 罗马音）。

LX 下载的歌经常没有标签，文件名就是歌名，目录名是 lx.music（会被误推断成 artist），
所以这里过滤掉 "Music"/"Unknown" 之类的伪艺术家，并从 "Artist - Title" 文件名里拆词。
"""
from __future__ import annotations

import re
from pathlib import Path

import lyrics_core as core

BAD_ARTISTS = {"", "music", "unknown", "various artists", "va", "群星", "未知", "佚名", "-"}
# 常见 feat. 歌手的中文/日文名（QQ 用中文名才能搜到日文曲的别名版本）
FEATURED_ALIASES = {
    "hatsune miku": "初音ミク", "初音未来": "初音ミク", "初音ミク": "初音ミク",
    "kagamine rin": "鏡音リン", "鏡音リン": "鏡音リン",
    "kagamine len": "鏡音レン", "鏡音レン": "鏡音レン",
    "megurine luka": "巡音ルカ", "巡音ルカ": "巡音ルカ",
    "gumi": "GUMI", "ia": "IA", "flower": "flower",
    "重音テト": "重音テト", "kasane teto": "重音テト",
}
SEPARATORS = (" - ", " – ", " — ", "／", "/")


def clean_artist(song) -> str:
    a = (getattr(song, "artist", "") or "").strip()
    if a.lower() in BAD_ARTISTS:
        return ""
    return a


def queries(song, alias: str = "") -> list[str]:
    if alias:
        return [alias]
    title = core.clean_title(getattr(song, "title", "") or "")
    artist = clean_artist(song)
    stem = core.clean_title(Path(getattr(song, "audio", "") or "").stem)
    base = re.sub(r"[（(\[].*?[）)\]]", " ", title, flags=re.S)
    base = re.sub(r"\s+", " ", base).strip()
    featured: list[str] = []
    for m in re.finditer(r"[（(]\s*(?:feat\.?|ft\.?)\s*([^）)]+)[）)]", title, re.I):
        for name in re.split(r"[,&/、]", m.group(1)):
            name = name.strip()
            if name:
                featured.append(FEATURED_ALIASES.get(name.lower(), name))
    cands: list[str] = []
    if base and base != title:
        if artist:
            cands.append(f"{base} {artist}".strip())
        for f in featured[:2]:
            if artist:
                cands.append(f"{base} {artist} {f}".strip())
            cands.append(f"{base} {f}".strip())
        cands.append(base)
    # 文件名优先：标签里的 artist 可能已经被改错（例如翻唱名），文件名更接近下载时的歌名
    if stem and len(stem) >= 2 and stem != title and stem != base:
        cands.append(stem)
    if artist and core.norm(artist) != core.norm(title):
        cands.append(f"{title} {artist}".strip())
    cands.append(title)
    for sep in SEPARATORS:
        if sep in title:
            left, right = title.split(sep, 1)
            left, right = left.strip(), right.strip()
            if left and right and len(left) <= 40 and len(right) <= 80:
                cands.append(f"{right} {left}".strip())
                cands.append(right)
            break
    out: list[str] = []
    for q in cands:
        if q and q not in out:
            out.append(q)
    return out[:3]


def multi_search(search_fn, queries: list[str], min_results: int = 3,
                 exhaustive: bool = False) -> list:
    """依次试查询词；默认候选数够就停，exhaustive=True 时合并所有词（元数据用）。"""
    out, seen = [], set()
    for q in queries:
        try:
            got = search_fn(q) or []
        except Exception:                            # noqa: BLE001
            got = []
        for c in got:
            key = getattr(c, "song_id", None) or getattr(c, "id", None) or id(c)
            if key in seen:
                continue
            seen.add(key)
            out.append(c)
        if not exhaustive and len(out) >= min_results:
            break
    return out
