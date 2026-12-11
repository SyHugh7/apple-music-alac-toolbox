"""meta.py — 多源元数据还原（逐字段勾选）。

场景：Apple Music 抓下来的日语歌常常是英文/罗马音标题、艺术家、专辑
（例如 "I Want You to Tell Me the Moon Is Beautiful!" / "Kasasagi"），
用 iTunes / 网易云 / QQ / Apple Music 原名候选逐项替换。

原则：
  * 每个字段独立候选、独立勾选（默认只勾“当前不是原语言、候选是原语言”的项）
  * 写标签前备份 `*.namerestore.json`；可选同步重命名音频 + .lrc/.ttml
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path

import lyrics_core as core

from . import config as C
from . import cover as COVER
from . import search as S
from .am import AmClient
from .http import Http

SOURCE_LABELS = {"am": "Apple Music", "itunes": "iTunes", "netease": "网易云", "qq": "QQ 音乐"}
BAD_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
TRACK_PREFIX = re.compile(r"^(\d{1,3})\s*[.\-–_)]\s*")
CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\u0400-\u04ff]")
FIELDS = [
    ("title", "标题"),
    ("artist", "艺术家"),
    ("album", "专辑"),
    ("date", "日期/年份"),
    ("track", "音轨号"),
    ("disc", "碟号"),
    ("cover", "封面"),
]


def looks_native(s: str) -> bool:
    return bool(CJK.search(s or ""))


def sanitize(name: str) -> str:
    return BAD_CHARS.sub("_", name).strip().rstrip(".")


# ------------------------------------------------------------------ tags
def read_full_tags(audio: Path) -> dict:
    out = {"title": "", "artist": "", "album": "", "album_artist": "",
           "date": "", "track": "", "disc": ""}
    try:
        from mutagen import File as MFile
        f = MFile(str(audio), easy=True)
        if not f:
            return out

        def g(k):
            return ((f.get(k) or [""])[0] or "").strip()

        out["title"] = g("title")
        out["artist"] = g("artist")
        out["album"] = g("album")
        out["album_artist"] = g("albumartist")
        out["date"] = g("date")
        out["track"] = g("tracknumber")
        out["disc"] = g("discnumber")
    except Exception:                                # noqa: BLE001
        pass
    return out


def _current_fields(song) -> dict:
    tags = read_full_tags(Path(song.audio))
    return {
        "title": tags["title"] or song.title,
        "artist": tags["artist"] or song.artist,
        "album": tags["album"] or getattr(song, "album", ""),
        "date": tags["date"],
        "track": tags["track"],
        "disc": tags["disc"],
        "cover": "有" if COVER.has_cover(Path(song.audio)) else "",
    }


# ------------------------------------------------------------------ sources
@dataclass
class MetaHit:
    source: str
    label: str
    score: float
    fields: dict
    cand: object = None
    warning: str = ""

    @property
    def summary(self) -> str:
        return (f"{self.fields.get('title', '')} - {self.fields.get('artist', '')} "
                f"[{self.fields.get('album', '')}] {self.score:.2f}")


def _keep_native(ranked: list, song, limit: int = 6) -> list:
    """保留正常高分候选 + 低分但带原语言（日文/中文）的候选。

    日文歌在 iTunes jp / QQ 的曲名常是假名，标题/艺术家相似度低，但正是要恢复的原名。
    低分原名必须时长接近（同一录音），否则会把“Beautiful / 平井大”这种无关结果带进来。
    """
    if not ranked:
        return []
    best = ranked[0].score
    keep = [c for c in ranked if c.score >= max(0.45, best - 0.15)][:2] or ranked[:1]
    dur = getattr(song, "duration", 0) or 0
    for c in ranked:
        if c in keep:
            continue
        native = looks_native(c.title) or any(looks_native(a) for a in c.artists)
        if not native:
            continue
        close = (not dur or not c.duration or abs(c.duration - dur) <= 5000)
        if close or c.score >= 0.4:
            keep.append(c)
    return keep[:limit]


def _itunes(http: Http, song, limit: int = 8) -> list[MetaHit]:
    from .cover import _itunes_search
    out = []
    qs = S.queries(song)
    cands = S.multi_search(
        lambda q: _itunes_search(http, q, "jp") + _itunes_search(http, q, "us"),
        qs, min_results=6, exhaustive=True)
    if not cands:
        return []
    _best, ranked = core.pick_best(cands, song.title, song.artist, song.duration)
    best = ranked[0].score if ranked else 0
    keep = _keep_native(ranked, song)
    for c in keep:
        e = c.extra or {}
        out.append(MetaHit("itunes", "iTunes", c.score, {
            "title": c.title,
            "artist": (c.artists or [""])[0],
            "album": e.get("album", ""),
            "date": e.get("date", ""),
            "track": e.get("track"),
            "disc": e.get("disc"),
            "cover": e.get("artwork", ""),
        }, cand=c, warning="" if c.score >= 0.45 else "低置信，请核对"))
    return out


def _am(http: Http, cfg: dict, song, limit: int = 8) -> list[MetaHit]:
    am = AmClient(http, cfg)
    cands = S.multi_search(lambda q: am.search(q, limit=limit), S.queries(song),
                           min_results=6, exhaustive=True)
    if not cands:
        return []
    _best, ranked = core.pick_best(cands, song.title, song.artist, song.duration)
    best = ranked[0].score if ranked else 0
    keep = _keep_native(ranked, song)
    out = []
    for c in keep:
        try:
            m = am.meta(c.song_id)
        except Exception:                            # noqa: BLE001
            continue
        out.append(MetaHit("am", "Apple Music", c.score, {
            "title": m.get("title", ""), "artist": m.get("artist", ""),
            "album": m.get("album", ""), "date": m.get("date", ""),
            "track": m.get("track"), "disc": m.get("disc"),
            "cover": m.get("cover", ""),
        }, cand=c, warning="" if c.score >= 0.45 else "低置信，请核对"))
    return out


def _netease(http: Http, song, limit: int = 8) -> list[MetaHit]:
    from .cover import _netease_search
    cands = S.multi_search(lambda q: _netease_search(http, q, limit), S.queries(song),
                           min_results=6, exhaustive=True)
    if not cands:
        return []
    _best, ranked = core.pick_best(cands, song.title, song.artist, song.duration)
    best = ranked[0].score if ranked else 0
    keep = _keep_native(ranked, song)
    out = []
    for c in keep:
        e = c.extra or {}
        date, track = "", None
        try:                                         # 详情补 date/track
            body = json.dumps([int(c.song_id)]).encode()
            d = http.json("https://music.163.com/api/song/detail", {
                "Referer": "https://music.163.com",
                "User-Agent": "Mozilla/5.0",
                "Content-Type": "application/json",
            }, body)
            s = (d.get("songs") or [{}])[0]
            al = s.get("album") or s.get("al") or {}
            pt = al.get("publishTime") or s.get("publishTime") or 0
            if pt:
                date = time.strftime("%Y-%m-%d", time.localtime(pt / 1000))
            track = s.get("no")
        except Exception:                            # noqa: BLE001
            pass
        out.append(MetaHit("netease", "网易云", c.score, {
            "title": c.title, "artist": (c.artists or [""])[0],
            "album": e.get("album", ""), "date": date,
            "track": track, "disc": None, "cover": e.get("artwork", ""),
        }, cand=c, warning="" if c.score >= 0.45 else "低置信，请核对"))
    return out


def _qq(http: Http, song, limit: int = 8) -> list[MetaHit]:
    from .cover import _qq_search
    cands = S.multi_search(lambda q: _qq_search(http, q, limit), S.queries(song),
                           min_results=6, exhaustive=True)
    if not cands:
        return []
    _best, ranked = core.pick_best(cands, song.title, song.artist, song.duration)
    best = ranked[0].score if ranked else 0
    keep = _keep_native(ranked, song)
    out = []
    for c in keep:
        detail = {}
        try:
            payload = {"comm": {"ct": 11, "cv": "1003006", "v": "1003006"}, "req": {
                "module": "music.musichallSong.SongInfo", "method": "GetSongInfo",
                "param": {"songMID": c.song_id}}}
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            d = http.json("https://u.y.qq.com/cgi-bin/musicu.fcg",
                          {"Referer": "https://y.qq.com", "User-Agent": "Mozilla/5.0",
                           "Content-Type": "application/json"}, body)
            detail = (d.get("req") or {}).get("data") or {}
        except Exception:                            # noqa: BLE001
            pass
        al = detail.get("album") or {}
        alive = detail.get("time_public") or ""
        out.append(MetaHit("qq", "QQ 音乐", c.score, {
            "title": detail.get("name") or c.title,
            "artist": (c.artists or [""])[0],
            "album": al.get("name") or (c.extra or {}).get("album", ""),
            "date": (alive or "")[:10],
            "track": detail.get("index_album"),
            "disc": None,
            "cover": al.get("mid") and
                     f"https://y.qq.com/music/photo_new/T002R500x500M000{al.get('mid')}.jpg" or "",
        }, cand=c, warning="" if c.score >= 0.45 else "低置信，请核对"))
    return out


def _kugou(http: Http, song, limit: int = 8) -> list[MetaHit]:
    from .cover import _kugou_search, _kugou_cover_url
    cands = S.multi_search(lambda q: _kugou_search(http, q, limit), S.queries(song),
                           min_results=6, exhaustive=True)
    if not cands:
        return []
    _best, ranked = core.pick_best(cands, song.title, song.artist, song.duration)
    best = ranked[0].score if ranked else 0
    keep = _keep_native(ranked, song)
    out = []
    for c in keep:
        detail = {}
        try:
            url = ("https://m.kugou.com/app/i/getSongInfo.php?cmd=playInfo&hash="
                   + urllib.parse.quote(str(c.song_id)))
            detail = http.json(url, {"User-Agent": "Mozilla/5.0 (Linux; Android 10)",
                                     "Referer": "https://m.kugou.com/"})
        except Exception:                            # noqa: BLE001
            pass
        out.append(MetaHit("kugou", "酷狗", c.score, {
            "title": detail.get("songname") or c.title,
            "artist": detail.get("author_name") or (c.artists or [""])[0],
            "album": detail.get("album_name") or "",
            "date": "",
            "track": None,
            "disc": None,
            "cover": _kugou_cover_url(http, c),
        }, cand=c, warning="" if c.score >= 0.45 else "低置信，请核对"))
    return out


def collect_meta(song, cfg: dict | None = None, http: Http | None = None,
                 sources: list[str] | None = None, log=print) -> list[MetaHit]:
    cfg = cfg or C.load()
    http = http or Http(proxy=(cfg.get("behavior") or {}).get("proxy", ""))
    order = sources or list((cfg.get("sources") or {}).get("meta") or [])
    hits: list[MetaHit] = []
    for name in order:
        try:
            if name == "itunes":
                got = _itunes(http, song)
            elif name == "am":
                got = _am(http, cfg, song)
            elif name == "netease":
                got = _netease(http, song)
            elif name == "qq":
                got = _qq(http, song)
            elif name == "kugou":
                got = _kugou(http, song)
            else:
                continue
            hits += got
            log(f"    [{name}] {len(got)} 个候选")
        except Exception as e:                       # noqa: BLE001
            log(f"    [{name}] 失败: {e}")
    hits.sort(key=lambda h: (order.index(h.source) if h.source in order else 99, -h.score))
    return hits


# ------------------------------------------------------------------ fields
def build_fields(song, hits: list[MetaHit], cfg: dict | None = None) -> list[dict]:
    current = _current_fields(song)
    best_hit = max(hits, key=lambda h: h.score) if hits else None
    out = []
    for key, label in FIELDS:
        cands = []
        seen = set()
        for h in hits:
            val = h.fields.get(key)
            if val in (None, ""):
                continue
            text = str(val)
            if text in seen:
                continue
            seen.add(text)
            cands.append({
                "source": h.source, "label": SOURCE_LABELS.get(h.source, h.source),
                "value": text, "score": h.score, "checked": False,
            })
        if key in ("title", "artist", "album"):
            # 原名（假名/汉字/西里尔）排前面，方便直接选；顺序保持来源优先级
            cands.sort(key=lambda c: 0 if looks_native(str(c["value"])) else 1)
        # 默认勾选：只信任**最高分候选**本身的字段，避免从低分翻唱候选里挑到别的名字
        cur = current.get(key, "")
        best_val = (best_hit.fields.get(key) if best_hit else None)
        checked_value = None
        if key in ("title", "artist", "album", "date", "track", "disc"):
            if not cur:
                if best_val not in (None, ""):
                    checked_value = str(best_val)
            elif (not looks_native(cur) and best_val not in (None, "")
                  and looks_native(str(best_val))):
                checked_value = str(best_val)
        elif key == "cover":
            if not cur and best_val:
                checked_value = str(best_val)
        if checked_value is not None and checked_value.strip() == str(cur).strip():
            checked_value = None
        if checked_value is not None:
            for c in cands:
                if c["value"] == checked_value:
                    c["checked"] = True
                    break
        out.append({"key": key, "label": label, "current": cur,
                    "candidates": cands, "checked": any(c["checked"] for c in cands)})
    return out


# ------------------------------------------------------------------ apply
def _backup_json(audio: Path, data: dict) -> Path:
    p = audio.parent / (audio.name + ".namerestore.json")
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tool_bak = C.TOOL_DIR / "renames.json"
    try:
        allb = json.loads(tool_bak.read_text(encoding="utf-8")) if tool_bak.exists() else {}
    except Exception:                                # noqa: BLE001
        allb = {}
    allb[str(audio)] = data
    tool_bak.write_text(json.dumps(allb, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def _rename(song, new_title: str, cfg: dict, log=print) -> str:
    audio = Path(song.audio)
    if not new_title:
        return ""
    m = TRACK_PREFIX.match(audio.stem)
    prefix = (m.group(1) + ". ") if m else ""
    target = audio.with_name(prefix + sanitize(new_title) + audio.suffix)
    if target == audio:
        return ""
    pairs = [(audio, target)]
    for suf in (".lrc", ".ttml"):
        old = audio.with_suffix(suf)
        if old.exists():
            pairs.append((old, target.with_suffix(suf)))
    for old, new in pairs:
        if new.exists() and new != old:
            return f"改名失败：目标已存在 {new.name}"
    for old, new in pairs:
        old.rename(new)
    log(f"    已改名 → {target.name}")
    return str(target)


def apply_fields(song, fields: dict, cfg: dict | None = None,
                 rename: bool = False, log=print,
                 cover_decision: str = "over") -> list[str]:
    """fields: {key: {source, value}}（来自确认页）。返回日志行。"""
    cfg = cfg or C.load()
    audio = Path(song.audio)
    old_tags = read_full_tags(audio)
    before_cover = COVER.has_cover(audio)
    msgs: list[str] = []

    cover_url = (fields.get("cover") or {}).get("value") if fields.get("cover") else ""
    if cover_url:
        ok, msg = COVER.write_cover(song, cover_url, cfg, decision=cover_decision)
        msgs.append(msg)
        if not ok:
            log("    " + msg)

    tag_map = {"title": "title", "artist": "artist", "album": "album",
               "date": "date", "track": "tracknumber", "disc": "discnumber"}
    updates = {}
    for key, target in tag_map.items():
        v = (fields.get(key) or {}).get("value")
        if v not in (None, ""):
            updates[target] = str(v)
    if updates:
        try:
            from mutagen import File as MFile
            f = MFile(str(audio), easy=True)
            if f is None:
                raise RuntimeError("mutagen 无法识别文件")
            for k, v in updates.items():
                f[k] = [v]
            f.save()
            msgs.append("标签已更新: " + ", ".join(updates))
        except Exception as e:                       # noqa: BLE001
            msgs.append(f"写标签失败: {e}")

    new_title = (fields.get("title") or {}).get("value") or ""
    new_path = ""
    if rename and new_title and new_title != old_tags.get("title"):
        new_path = _rename(song, new_title, cfg, log=log)
        if new_path:
            msgs.append("已重命名 → " + Path(new_path).name)

    _backup_json(audio, {"old_tags": old_tags, "updates": updates,
                         "cover_before": before_cover, "cover_url": cover_url,
                         "old_path": str(audio), "new_path": new_path,
                         "at": time.strftime("%Y-%m-%d %H:%M:%S")})
    return msgs


def restore_interactive(song, cfg: dict, log=print, rename: bool = False,
                        no_confirm: bool = False) -> int:
    from . import job as J
    http = Http(proxy=(cfg.get("behavior") or {}).get("proxy", ""))
    hits = collect_meta(song, cfg, http, log=log)
    if not hits:
        log("没有拿到元数据候选。")
        return 2
    fields = build_fields(song, hits, cfg)
    if no_confirm:
        picked = {}
        for f in fields:
            cand = next((c for c in f["candidates"] if c.get("checked")), None)
            if cand:
                picked[f["key"]] = {"source": cand["source"], "value": cand["value"]}
        if not picked:
            log("没有可应用的默认字段。")
            return 1
        for line in apply_fields(song, picked, cfg, rename=rename, log=log):
            log("    " + line)
        return 0
    job = J.build_meta_job(song, fields, cfg)
    result = J.run_confirm(job, cfg)
    if result.get("action") != "accept":
        log("已跳过元数据。")
        return 1
    picked = result.get("fields") or {}
    if not picked:
        log("没有勾选任何字段。")
        return 1
    for line in apply_fields(song, picked, cfg, rename=rename, log=log):
        log("    " + line)
    return 0
