"""cover.py — 多源封面补全。

* 源：iTunes Search API（无需登录，最稳）→ Apple Music → 网易云 → QQ（→ 酷狗可扩展）
* 只处理「没有内嵌封面」的歌；已有封面必须显式勾选
* 写入：mutagen 标准 covr/APIC/Picture；写前备份、写后校验
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path

import lyrics_core as core

from . import config as C
from . import search as S
from .am import AmClient
from .http import Http

PREVIEW_DIR = C.TOOL_DIR / "cache" / "preview"
IMAGE_DIR = C.TOOL_DIR / "cache" / "covers"
COVER_FILE_EXTS = (".jpg", ".jpeg", ".png", ".webp")
TRACK_PREFIX = re.compile(r"^\d{1,3}\s*[.\-–_)]\s*")

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


@dataclass
class CoverCandidate:
    source: str
    label: str
    score: float
    url: str
    cand: object = None
    image_path: str = ""
    warning: str = ""
    image_w: int = 0
    image_h: int = 0
    image_bytes: int = 0
    image_ext: str = ""

    @property
    def id(self) -> str:
        return f"{self.source}:{getattr(self.cand, 'song_id', '')}"

    @property
    def summary(self) -> str:
        c = self.cand
        if c is None:
            return self.url
        artists = "/".join(getattr(c, "artists", []) or [])
        dur = f"{c.duration / 1000:.0f}s" if getattr(c, "duration", 0) else "?"
        return f"{getattr(c, 'title', '')} - {artists} [{dur}]  {self.score:.2f}"

    def as_job_candidate(self) -> dict:
        return {
            "id": self.id,
            "source": self.source,
            "label": self.label,
            "summary": self.summary,
            "score": self.score,
            "url": self.url,
            "warning": self.warning,
            "preview": {"type": "image", "path": self.image_path} if self.image_path
                       else {"type": "text", "text": self.url},
            "info": {"width": self.image_w, "height": self.image_h,
                     "bytes": self.image_bytes, "ext": self.image_ext,
                     "score": self.score, "url": self.url},
            "payload": {"url": self.url},
        }


# ------------------------------------------------------------------ image io
def _ext(data: bytes) -> str:
    if data[:2] == b"\xff\xd8":
        return "jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return "jpg"


def download_image(http: Http, url: str, headers: dict | None = None) -> tuple[bytes, str]:
    h = {"User-Agent": _UA}
    h.update(headers or {})
    data = http.raw(url, h)
    return data, _ext(data)


def _cache_path(url: str, ext: str, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    name = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16] + "." + ext
    return folder / name


def preview_image(http: Http, url: str, headers: dict | None = None,
                  max_size: int = 320) -> tuple[str, dict]:
    """下载并缩放成缩略图，返回 (本地路径, 图片信息)；失败返回 ("", {})。"""
    try:
        data, ext = download_image(http, url, headers)
        info = {"width": 0, "height": 0, "bytes": len(data), "ext": ext,
                "mime": {"jpg": "image/jpeg", "png": "image/png",
                         "webp": "image/webp"}.get(ext, "image/" + ext)}
        raw = _cache_path(url, ext, IMAGE_DIR.with_name("covers_raw"))
        raw.write_bytes(data)
        try:
            from PIL import Image
            im = Image.open(raw)
            info["width"], info["height"] = im.size
            im.thumbnail((max_size, max_size))
            out = _cache_path(url, "jpg", PREVIEW_DIR)
            im.convert("RGB").save(out, "JPEG", quality=85)
            return str(out), info
        except Exception:                            # noqa: BLE001
            return str(raw), info
    except Exception:                                # noqa: BLE001
        return "", {}


# ------------------------------------------------------------------ sources
ITUNES_HEADERS = {"User-Agent": _UA}


def _itunes_search(http: Http, term: str, country: str = "jp", limit: int = 8) -> list:
    q = urllib.parse.urlencode({"term": term, "entity": "song",
                                "limit": limit, "country": country})
    try:
        st, _h, body = http.request("https://itunes.apple.com/search?" + q, ITUNES_HEADERS)
        if st != 200:
            return []
        d = json.loads(body.decode("utf-8", "replace"))
    except Exception:                                # noqa: BLE001
        return []
    out = []
    seen = set()
    for r in d.get("results") or []:
        tid = str(r.get("trackId", ""))
        if tid in seen:
            continue
        seen.add(tid)
        art = r.get("artworkUrl100") or ""
        art = art.replace("100x100bb", "1200x1200bb")
        out.append(core.Candidate(
            "itunes", str(r.get("trackId", "")), r.get("trackName", ""),
            [r.get("artistName", "")], int((r.get("trackTimeMillis") or 0)),
            extra={"album": r.get("collectionName", ""), "artwork": art,
                   "date": (r.get("releaseDate") or "")[:10],
                   "track": r.get("trackNumber"), "disc": r.get("discNumber")},
        ))
    return out


def _netease_search(http: Http, term: str, limit: int = 8) -> list:
    body = urllib.parse.urlencode({"s": term, "type": "1",
                                   "limit": str(limit), "offset": "0"}).encode()
    headers = {"Referer": "https://music.163.com", "User-Agent": _UA,
               "Cookie": "os=pc; appver=8.9.70", "Content-Type": "application/x-www-form-urlencoded"}
    try:
        d = http.json("https://music.163.com/api/cloudsearch/pc", headers, body)
    except Exception:                                # noqa: BLE001
        return []
    out = []
    for s in (d.get("result") or {}).get("songs") or []:
        pic = (s.get("al") or {}).get("picUrl") or ""
        if pic and "?" not in pic:
            pic += "?param=1200y1200"
        out.append(core.Candidate(
            "netease", str(s.get("id")), s.get("name", ""),
            [a.get("name", "") for a in s.get("ar") or []], int(s.get("dt") or 0),
            extra={"album": (s.get("al") or {}).get("name", ""), "artwork": pic,
                   "album_id": (s.get("al") or {}).get("id")},
        ))
    return out


def _qq_search(http: Http, term: str, limit: int = 8) -> list:
    try:
        qq = core.Qq(http)
        return qq.search(term, limit)
    except Exception:                                # noqa: BLE001
        return []


def _kugou_search(http: Http, term: str, limit: int = 8) -> list:
    try:
        return core.Kugou(http).search(term, limit)
    except Exception:                                # noqa: BLE001
        return []


def _kugou_cover_url(http: Http, cand) -> str:
    """酷狗手机接口：getSongInfo 返回 album_img 模板（{size}）。"""
    try:
        url = ("https://m.kugou.com/app/i/getSongInfo.php?cmd=playInfo&hash="
               + urllib.parse.quote(str(cand.song_id)))
        d = http.json(url, {"User-Agent": "Mozilla/5.0 (Linux; Android 10)",
                            "Referer": "https://m.kugou.com/"})
        img = (d.get("album_img") or d.get("imgUrl") or "")
        return img.replace("{size}", "480")
    except Exception:                                # noqa: BLE001
        return ""


def _qq_cover_url(http: Http, cand) -> str:
    """QQ 搜索候选不带 album mid → 用 songmid 查 detail 拿 album.mid。"""
    try:
        payload = {"comm": {"ct": 11, "cv": "1003006", "v": "1003006"}, "req": {
            "module": "music.musichallSong.SongInfo",
            "method": "GetSongInfo",
            "param": {"songMID": cand.song_id}}}
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        d = http.json("https://u.y.qq.com/cgi-bin/musicu.fcg",
                      {"Referer": "https://y.qq.com", "User-Agent": _UA,
                       "Content-Type": "application/json"}, body)
        data = (d.get("req") or {}).get("data") or {}
        mid = ((data.get("album") or {}).get("mid") or "")
        return f"https://y.qq.com/music/photo_new/T002R500x500M000{mid}.jpg" if mid else ""
    except Exception:                                # noqa: BLE001
        return ""


# ------------------------------------------------------------------ find
def find_covers(song, cfg: dict | None = None, http: Http | None = None,
                per_source: int = 2, log=print, sources: list[str] | None = None
                ) -> list[CoverCandidate]:
    cfg = cfg or C.load()
    beh = cfg.get("behavior") or {}
    http = http or Http(proxy=beh.get("proxy", ""))
    order = sources or list((cfg.get("sources") or {}).get("cover") or [])
    queries = S.queries(song)
    out: list[CoverCandidate] = []

    for name in order:
        cands = []
        try:
            if name == "itunes":
                cands = S.multi_search(
                    lambda q: _itunes_search(http, q, "jp") + _itunes_search(http, q, "us"),
                    queries, min_results=6)
            elif name == "am":
                am = AmClient(http, cfg)
                cands = S.multi_search(lambda q: am.search(q, limit=8), queries, min_results=6)
            elif name == "netease":
                cands = S.multi_search(lambda q: _netease_search(http, q), queries, min_results=6)
            elif name == "qq":
                cands = S.multi_search(lambda q: _qq_search(http, q), queries, min_results=6)
            elif name == "kugou":
                cands = S.multi_search(lambda q: _kugou_search(http, q), queries, min_results=6)
            else:
                continue
        except Exception as e:                        # noqa: BLE001
            log(f"    [{name}] 搜索失败: {e}")
            continue
        if not cands:
            log(f"    [{name}] 没搜到")
            continue
        _best, ranked = core.pick_best(cands, song.title, song.artist, song.duration)
        best = ranked[0].score if ranked else 0
        kept = [c for c in ranked if c.score >= max(0.45, best - 0.15)][:per_source]
        if not kept:
            # 封面错一张风险低：低置信也保留第一条，让用户看缩略图决定
            for c in ranked[:1]:
                c.extra = dict(c.extra or {})
                c.extra["low_confidence"] = True
            kept = ranked[:1]
            log(f"    [{name}] 低置信（{best:.2f}），保留第一条供预览")
        for cand in kept:
            url = (cand.extra or {}).get("artwork") or ""
            url = url.replace("{w}", "1200").replace("{h}", "1200")
            if name == "qq":
                url = _qq_cover_url(http, cand)
            elif name == "kugou":
                url = _kugou_cover_url(http, cand)
            if not url:
                continue
            headers = {"Referer": "https://music.163.com"} if name == "netease" else (
                {"Referer": "https://www.kugou.com/"} if name == "kugou" else {})
            path, info = preview_image(http, url, headers)
            low = bool((cand.extra or {}).get("low_confidence"))
            out.append(CoverCandidate(
                source=name, label={"itunes": "iTunes", "am": "Apple Music",
                                    "netease": "网易云", "qq": "QQ 音乐",
                                    "kugou": "酷狗"}.get(name, name),
                score=cand.score, url=url, cand=cand, image_path=path,
                warning="低置信，请核对" if low else "",
                image_w=int(info.get("width") or 0),
                image_h=int(info.get("height") or 0),
                image_bytes=int(info.get("bytes") or 0),
                image_ext=str(info.get("ext") or ""),
            ))
            log(f"    [{name}] {cand.title}  {cand.score:.2f}")
        time.sleep(float(beh.get("throttle") or 1.0) * 0.3)
    out.sort(key=lambda x: (order.index(x.source) if x.source in order else 99, -x.score))
    return out


# ------------------------------------------------------------------ write
def read_cover_bytes(audio: Path) -> tuple[bytes, str]:
    """读取内嵌封面 → (data, ext)；没有返回 (b"", "")。"""
    audio = Path(audio)
    try:
        from mutagen import File as MFile
        f = MFile(str(audio))
        if f is None:
            return b"", ""
        tags = getattr(f, "tags", None) or {}
        data = b""
        if hasattr(tags, "get"):
            covr = tags.get("covr") or []
            if covr:
                data = bytes(covr[0])
        if not data and hasattr(tags, "getall"):
            apic = tags.getall("APIC")
            if apic:
                data = bytes(apic[0].data or b"")
        if not data:
            pics = getattr(f, "pictures", []) or []
            if pics:
                data = bytes(pics[0].data or b"")
        return data, (_ext(data) if data else "")
    except Exception:                                # noqa: BLE001
        return b"", ""


def embedded_cover_info(audio: Path) -> dict:
    """内嵌封面信息：宽/高/格式/字节数（无封面时 bytes=0）。"""
    data, ext = read_cover_bytes(audio)
    info = {"bytes": len(data), "ext": ext, "width": 0, "height": 0}
    if not data:
        return info
    try:
        import io

        from PIL import Image
        with Image.open(io.BytesIO(data)) as im:
            info["width"], info["height"] = im.size
    except Exception:                                # noqa: BLE001
        pass
    return info


def cover_preview_path(audio: Path, max_size: int = 420) -> str:
    """把内嵌封面导出成缩略图，返回本地路径（失败返回 ''）。"""
    data, _ext = read_cover_bytes(audio)
    if not data:
        return ""
    import io

    key = hashlib.sha1(data).hexdigest()[:16]
    out = PREVIEW_DIR / f"old-{key}-{max_size}.jpg"
    if out.exists():
        return str(out)
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(data))
        im.thumbnail((max_size, max_size))
        PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
        im.convert("RGB").save(out, "JPEG", quality=88)
        return str(out)
    except Exception:                                # noqa: BLE001
        return ""


def has_cover(audio: Path) -> bool:
    try:
        from mutagen import File as MFile
        f = MFile(str(audio))
        if f is None or f.tags is None:
            return False
        tags = f.tags
        if hasattr(tags, "get"):
            if tags.get("covr"):
                return True
        if hasattr(tags, "getall"):                 # ID3
            try:
                return bool(tags.getall("APIC"))
            except Exception:                        # noqa: BLE001
                pass
        if hasattr(f, "pictures"):                   # FLAC
            return bool(f.pictures)
    except Exception:                                # noqa: BLE001
        return False
    return False


def scan_no_cover(root: str | Path) -> list[core.Song]:
    songs = core.scan(Path(root))
    return [s for s in songs if not has_cover(s.audio)]


def _backup_file(p: Path) -> Path | None:
    """旧文件备份：x.m4a → x.m4a.bak → x.m4a.bak1 …（不移动原文件）。"""
    from . import conflict as CF
    return CF.backup_file(p)


def _cover_file_path(audio: Path, ext: str) -> Path:
    """封面文件路径：平铺目录用 <歌名>.cover.ext，单曲/专辑目录用 cover.ext。"""
    try:
        siblings = [p for p in audio.parent.iterdir()
                    if p.is_file() and p.suffix.lower() in core.AUDIO_EXTS]
    except Exception:                                # noqa: BLE001
        siblings = []
    if len(siblings) > 1:
        loose = sum(1 for p in siblings if not TRACK_PREFIX.match(p.stem))
        if loose >= max(2, int(len(siblings) * 0.8)):
            return audio.parent / f"{audio.stem}.cover.{ext}"
    return audio.parent / f"cover.{ext}"


def write_cover(song, url: str, cfg: dict | None = None, http: Http | None = None,
                also_file: bool | None = None, log=print,
                decision: str = "over") -> tuple[bool, str]:
    cfg = cfg or C.load()
    if also_file is None:
        also_file = bool((cfg.get("behavior") or {}).get("cover_file", False))
    http = http or Http(proxy=(cfg.get("behavior") or {}).get("proxy", ""))
    headers = {"Referer": "https://music.163.com"} if "music.126.net" in url else (
        {"Referer": "https://www.kugou.com/"} if "kugou.com" in url else {})
    try:
        data, ext = download_image(http, url, headers)
    except Exception as e:                            # noqa: BLE001
        return False, f"下载封面失败: {e}"
    if len(data) < 1024:
        return False, "封面文件太小，可能不是图片"
    audio = Path(song.audio)
    from . import conflict as CF
    if has_cover(audio) and decision == "skip":
        log("    已有内嵌封面，按选择不替换")
        return False, "已有内嵌封面，按选择不替换"
    do_backup = decision == "backup" or bool((cfg.get("behavior") or {}).get("cover_backup", False))
    backup = _backup_file(audio) if do_backup else None
    try:
        if audio.suffix.lower() == ".m4a":
            from mutagen.mp4 import MP4, MP4Cover
            f = MP4(str(audio))
            fmt = MP4Cover.FORMAT_PNG if ext == "png" else MP4Cover.FORMAT_JPEG
            if f.tags is None:
                f.add_tags()
            f.tags["covr"] = [MP4Cover(data, imageformat=fmt)]
            f.save()
        elif audio.suffix.lower() == ".mp3":
            from mutagen.id3 import ID3, APIC
            f = ID3(str(audio))
            f.delall("APIC")
            f.add(APIC(encoding=3, mime=f"image/{ext}", type=3, desc="Cover", data=data))
            f.save()
        elif audio.suffix.lower() == ".flac":
            from mutagen.flac import FLAC, Picture
            f = FLAC(str(audio))
            pic = Picture()
            pic.type = 3
            pic.mime = f"image/{ext}"
            pic.data = data
            f.clear_pictures()
            f.add_picture(pic)
            f.save()
        else:
            return False, f"不支持的格式：{audio.suffix}"
    except Exception as e:                            # noqa: BLE001
        if backup:
            audio.write_bytes(backup.read_bytes())
        return False, f"写入封面失败（已回滚）: {e}"

    # 校验：重新打开能读到封面
    if not has_cover(audio):
        if backup:
            audio.write_bytes(backup.read_bytes())
        return False, "写入后校验失败（已回滚）"

    if also_file:
        dst = _cover_file_path(audio, ext)
        if dst.exists():
            if decision == "skip":
                return True, f"封面已写入内嵌（{ext}，{len(data) // 1024} KB）；已有 {dst.name}，未替换"
            if decision == "backup":
                bak = CF.backup_file(dst)
                if bak:
                    log(f"    旧封面备份 → {bak.name}")
        dst.write_bytes(data)
        return True, f"封面已写入（{ext}, {len(data) // 1024} KB，附带 {dst.name}）"
    return True, f"封面已写入（{ext}, {len(data) // 1024} KB，仅内嵌）"


def cleanup_shared_covers(root, log=print) -> int:
    """把平铺目录里会被所有歌共用的 cover.jpg/png 移到 tool/backups/<ts>/cover_cleanup。

    只处理“多首歌 + 大多数文件名没有 01. 前缀”的目录（LX 平铺目录），
    专辑目录（01. xxx）不动。内嵌封面不受影响。
    """
    root = Path(root)
    ts = time.strftime("%Y%m%d-%H%M%S")
    moved = 0
    dirs = set()
    for p in root.rglob("cover.*"):
        if p.suffix.lower() in COVER_FILE_EXTS:
            dirs.add(p.parent)
    for d in sorted(dirs):
        try:
            audios = [p for p in d.iterdir()
                      if p.is_file() and p.suffix.lower() in core.AUDIO_EXTS]
        except Exception:                            # noqa: BLE001
            continue
        if len(audios) <= 1:
            continue
        loose = sum(1 for p in audios if not TRACK_PREFIX.match(p.stem))
        if loose < max(2, int(len(audios) * 0.8)):
            continue
        for f in list(d.glob("cover.*")):
            if f.suffix.lower() not in COVER_FILE_EXTS:
                continue
            dst = C.TOOL_DIR / "backups" / ts / "cover_cleanup" / f.relative_to(root)
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(f), str(dst))
                moved += 1
                log(f"    移走共用封面 {f} → {dst}")
            except Exception as e:                   # noqa: BLE001
                log(f"    移走失败 {f}: {e}")
    if moved:
        log(f"共移走 {moved} 个平铺目录共用封面（内嵌封面未受影响）")
    else:
        log("没有找到需要清理的平铺目录 cover.*")
    return moved


def best_cover_pick(columns: list[dict], entries: list[CoverCandidate] | None = None) -> dict:
    """自动模式：取全局分数最高的候选（而不是盲选第一列）。"""
    best = max(entries, key=lambda e: e.score) if entries else None
    if best is None:
        for col in columns:
            cands = col.get("candidates") or []
            if cands:
                return {"source": col.get("source", ""), "index": 0}
        return {}
    for col in columns:
        if col.get("source") != best.source:
            continue
        for i, cand in enumerate(col.get("candidates") or []):
            if cand.get("id") == best.id:
                return {"source": best.source, "index": i}
    return {"source": best.source, "index": 0}


def apply_cover_pick(song, columns: list[dict], picks: dict, cfg: dict,
                     http: Http | None = None, also_file: bool | None = None,
                     log=print, decision: str = "over") -> tuple[bool, str]:
    """picks 支持：
       {"source": "netease", "index": 0}  ← 新（跨列单选）
       {"netease": 0}                     ← 旧（每列一个）
    """
    def _from(col_src: str, idx: int):
        for col in columns:
            if col.get("source") != col_src:
                continue
            cands = col.get("candidates") or []
            if not cands:
                return None
            cand = cands[min(max(0, idx), len(cands) - 1)]
            return (cand.get("payload") or {}).get("url") or cand.get("url") or ""
        return None

    if isinstance(picks, dict) and picks.get("source"):
        url = _from(str(picks.get("source")), int(picks.get("index") or 0))
        if url:
            return write_cover(song, url, cfg, http, also_file=also_file, log=log,
                               decision=decision)
        return False, "没有找到选中的封面"
    for col in columns:
        src = col.get("source", "")
        if src not in picks:
            continue
        url = _from(src, int(picks.get(src) or 0))
        if url:
            return write_cover(song, url, cfg, http, also_file=also_file, log=log,
                               decision=decision)
    return False, "没有选择封面"


def build_cover_columns(entries: list[CoverCandidate]) -> list[dict]:
    cols: list[dict] = []
    by = {}
    for e in entries:
        col = by.get(e.source)
        if col is None:
            col = {"source": e.source, "label": e.label, "candidates": []}
            by[e.source] = col
            cols.append(col)
        col["candidates"].append(e.as_job_candidate())
    return cols
