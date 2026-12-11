"""lyrics_core.py — 逐字歌词抓取 / TTML 生成核心库（无第三方依赖，除 mutagen）

数据源（免费公开接口，无需 key）：
  1) 网易云音乐  yrc  → 每字时间戳（质量最好）
  2) 酷狗音乐    krc  → 每字时间戳
  3) AMLL 社区 TTML 库（可选，按歌名匹配，命中率低但质量高）

输出：Apple Music / AMLL 兼容 TTML（每个字一个 <span begin end>）
"""
from __future__ import annotations

import base64
import json
import os
import re
import ssl
import time
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable, Iterable
from xml.sax.saxutils import escape

AUDIO_EXTS = [".flac", ".mp3", ".wav", ".m4a", ".ogg", ".opus", ".aac"]
CTX_NO_VERIFY = ssl._create_unverified_context()

# ---------------------------------------------------------------- http helpers
class Http:
    def __init__(self, proxy: str = "", timeout: int = 25, retries: int = 3):
        self.proxy = proxy.strip()
        self.timeout = timeout
        self.retries = retries

    def _opener(self):
        handlers = []
        if self.proxy:
            handlers.append(urllib.request.ProxyHandler({"http": self.proxy, "https": self.proxy}))
        handlers.append(urllib.request.HTTPSHandler(context=CTX_NO_VERIFY))
        return urllib.request.build_opener(*handlers)

    def raw(self, url: str, headers: dict | None = None, data: bytes | None = None) -> bytes:
        last = None
        for i in range(self.retries):
            try:
                req = urllib.request.Request(url, data=data, headers=headers or {})
                return self._opener().open(req, timeout=self.timeout).read()
            except Exception as e:                    # noqa: BLE001
                last = e
                time.sleep(1.5 * (i + 1))
        raise last  # type: ignore[misc]

    def json(self, url: str, headers: dict | None = None, data: bytes | None = None) -> dict:
        return json.loads(self.raw(url, headers, data).decode("utf-8", "replace"))


# ------------------------------------------------------------------- utilities
def norm(s: str) -> str:
    s = (s or "").lower()
    s = s.replace("（", "(").replace("）", ")").replace("【", "[").replace("】", "]")
    s = re.sub(r"\(.*?\)|\[.*?\]", " ", s)
    s = re.sub(r"[^\w\s\u4e00-\u9fff\u3040-\u30ff\u0400-\u04ff]", "", s)
    return re.sub(r"\s+", " ", s).strip()


def ratio(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, norm(a), norm(b), autojunk=False).ratio()


def clean_title(stem: str) -> str:
    return re.sub(r"^\s*\d{1,3}\s*[.\-–_)]\s*", "", stem).strip() or stem


CREDIT = re.compile(
    r"^\s*(作词|作曲|编曲|制作|监制|混音|母带|录音|和声|吉他|贝斯|鼓|键盘|弦乐|出品|发行|词|曲|"
    r"OP|SP|Lyrics?|Composer|Arranger|Producer|Mix|Master|Written|Performed)\s*[:：]")


# --------------------------------------------------------------------- scanning
@dataclass
class Song:
    audio: Path
    lrc: Path | None = None
    ttml: Path | None = None
    title: str = ""
    artist: str = ""
    album: str = ""
    duration: int = 0            # ms
    rel: str = ""
    warn: str = ""               # 强制写入 / 校验异常的原因

    @property
    def status(self) -> str:
        if self.ttml and self.ttml.exists():
            return "已有 TTML ⚠ " + self.warn[:40] if self.warn else "已有 TTML"
        if not self.lrc:
            return "无 LRC"
        return "缺 TTML"


def read_tags(audio: Path) -> dict:
    try:
        from mutagen import File as MFile
        f = MFile(str(audio), easy=True)
        info = MFile(str(audio))
        g = lambda k: ((f.get(k) or [""])[0] or "").strip() if f else ""   # noqa: E731
        return {"title": g("title"), "artist": g("artist"), "album": g("album"),
                "duration": int(info.info.length * 1000) if info and info.info else 0}
    except Exception:
        return {}


def scan(root: Path, out_dir: Path | None = None) -> list[Song]:
    root = Path(root)
    songs: list[Song] = []
    flags = load_flags(out_dir)
    for audio in sorted(root.rglob("*")):
        if audio.suffix.lower() not in AUDIO_EXTS:
            continue
        if out_dir and out_dir in audio.parents:
            continue
        lrc = audio.with_suffix(".lrc")
        ttml = audio.with_suffix(".ttml")
        if not ttml.exists() and out_dir:
            alt = Path(out_dir) / Path(audio.relative_to(root)).with_suffix(".ttml")
            if alt.exists():
                ttml = alt
        tags = read_tags(audio)
        warn = ""
        if ttml.exists():
            warn = flags.get(str(ttml), "") or flags.get(str(ttml.resolve()), "")
            if not warn:
                text = ttml.read_text(encoding="utf-8", errors="replace")
                ok, info = validate_ttml(text)
                n_spans = text.count("<span ")
                n_lines = text.count("<p ")
                if not ok:
                    # Apple Music 行级 TTML（无 span，有 >=4 个 <p>）不算异常
                    if n_lines >= 4 and ("没有逐字 span" in str(info)):
                        pass
                    else:
                        warn = f"校验失败: {info}"
                elif n_spans < 20:
                    warn = f"字数过少 ({n_spans})"
        songs.append(Song(
            audio=audio,
            lrc=lrc if lrc.exists() else None,
            ttml=ttml if ttml.exists() else None,
            title=tags.get("title") or clean_title(audio.stem),
            artist=tags.get("artist") or (audio.parent.parent.name if audio.parent.parent != audio.parent else ""),
            album=tags.get("album") or audio.parent.name,
            duration=tags.get("duration") or 0,
            rel=str(audio.relative_to(root)),
            warn=warn,
        ))
    return songs


# --------------------------------------------------- 强制写入 / 异常文件登记表
def flags_path(out_dir: Path | None) -> Path | None:
    if not out_dir:
        return None
    return Path(out_dir) / "reports" / "quality-flags.json"


def load_flags(out_dir: Path | None) -> dict:
    p = flags_path(out_dir)
    if not p or not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def record_flag(ttml_path: Path, reason: str, out_dir: Path | None) -> None:
    p = flags_path(out_dir)
    if not p:
        return
    data = load_flags(out_dir)
    data[str(ttml_path)] = reason
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def clear_flag(ttml_path: Path, out_dir: Path | None) -> None:
    p = flags_path(out_dir)
    if not p or not p.exists():
        return
    data = load_flags(out_dir)
    if str(ttml_path) in data:
        data.pop(str(ttml_path), None)
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


# --------------------------------------------------- 手动搜索关键词（别名）
ALIAS_FILE = Path(__file__).resolve().parent / "aliases.json"


def load_aliases() -> dict:
    if not ALIAS_FILE.exists():
        return {}
    try:
        return json.loads(ALIAS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_alias(audio_path: str | Path, keyword: str) -> None:
    data = load_aliases()
    if keyword.strip():
        data[str(audio_path)] = keyword.strip()
    else:
        data.pop(str(audio_path), None)
    ALIAS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------- lyrics model
@dataclass
class Candidate:
    source: str            # netease / kugou / amll
    song_id: str
    title: str
    artists: list[str]
    duration: int          # ms
    score: float = 0.0
    extra: dict = field(default_factory=dict)

    @property
    def label(self) -> str:
        dur = f"{self.duration/1000:.0f}s" if self.duration else "?"
        return f"{self.source}: {self.title} - {'/'.join(self.artists)} [{dur}] ({self.score:.2f})"


def pick_best(cands: Iterable[Candidate], title: str, artist: str, dur_ms: int) -> tuple[Candidate | None, list[Candidate]]:
    ranked = []
    for c in cands:
        s = 0.62 * ratio(title, c.title)
        if artist:
            s += 0.18 * max((ratio(artist, a) for a in c.artists), default=0.0)
        if dur_ms and c.duration:
            dd = abs(c.duration - dur_ms) / 1000.0
            s += 0.20 * max(0.0, 1 - dd / 6.0)
            # QQ 常把日文曲名写成片假名（knot → ノット）；同歌手 + 时长接近时补分，
            # 否则会被“同歌手别的歌”压过去。
            if c.source == "qq":
                ar = max((ratio(artist, a) for a in c.artists), default=0.0)
                if ar >= 0.85 and abs(c.duration - dur_ms) <= 3000:
                    s += 0.35
        for tag, w in (("live", -0.18), ("instrumental", -0.20), ("remix", -0.12), ("karaoke", -0.20)):
            if tag in c.title.lower() and tag not in title.lower():
                s += w
        c.score = round(min(1.0, s), 3)
        ranked.append(c)
    ranked.sort(key=lambda c: c.score, reverse=True)
    return (ranked[0] if ranked else None), ranked


# ------------------------------------------------------------- NetEase provider
NE_HEADERS = {
    "Referer": "https://music.163.com",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Cookie": "os=pc; appver=8.9.70; NMTID=00OqX8kjhVvXy1",
    "Content-Type": "application/x-www-form-urlencoded",
    "Accept": "*/*",
}


class Netease:
    name = "netease"

    def __init__(self, http: Http):
        self.http = http

    def search(self, query: str, limit: int = 8) -> list[Candidate]:
        body = urllib.parse.urlencode({"s": query, "type": "1", "limit": str(limit), "offset": "0"}).encode()
        d = self.http.json("https://music.163.com/api/cloudsearch/pc", NE_HEADERS, body)
        out = []
        for s in (d.get("result") or {}).get("songs") or []:
            out.append(Candidate("netease", str(s.get("id")), s.get("name", ""),
                                 [a.get("name", "") for a in s.get("ar") or []],
                                 s.get("dt") or 0))
        return out

    def fetch(self, cand: Candidate) -> str:
        url = ("https://music.163.com/api/song/lyric?id=%s&lv=-1&kv=-1&tv=-1&yv=-1" % cand.song_id)
        d = self.http.json(url, NE_HEADERS)
        return ((d.get("yrc") or {}).get("lyric") or "")

    def fetch_lrc(self, cand: Candidate) -> str:
        """没有逐字 yrc 时的行级 LRC（含 [mm:ss.xx]）。"""
        url = ("https://music.163.com/api/song/lyric?id=%s&lv=-1&kv=-1&tv=-1&yv=-1" % cand.song_id)
        d = self.http.json(url, NE_HEADERS)
        return ((d.get("lrc") or {}).get("lyric") or "")


# ---------------------------------------------------------------- Kugou provider
KG_HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://www.kugou.com/"}
KRC_KEY = bytes([0x40, 0x47, 0x61, 0x77, 0x5E, 0x32, 0x74, 0x47,
                 0x51, 0x36, 0x31, 0x2D, 0xCE, 0xD2, 0x6E, 0x69])


class Kugou:
    name = "kugou"

    def __init__(self, http: Http):
        self.http = http

    def search(self, query: str, limit: int = 8) -> list[Candidate]:
        q = urllib.parse.quote(query)
        url = (f"https://mobilecdn.kugou.com/api/v3/search/song?keyword={q}"
               f"&page=1&pagesize={limit}&showtype=1")
        d = self.http.json(url, KG_HEADERS)
        out = []
        for x in (d.get("data") or {}).get("info") or []:
            out.append(Candidate("kugou", x.get("hash", ""), x.get("songname", ""),
                                 [x.get("singername", "")], (x.get("duration") or 0) * 1000,
                                 extra={"album_id": x.get("album_id")}))
        return out

    def fetch(self, cand: Candidate) -> str:
        dur = int(cand.duration / 1000)
        s_url = (f"https://lyrics.kugou.com/search?ver=1&man=yes&client=pc"
                 f"&duration={dur}&hash={cand.song_id}")
        s = self.http.json(s_url, KG_HEADERS)
        cands = s.get("candidates") or []
        if not cands:
            return ""
        c = cands[0]
        d_url = (f"https://lyrics.kugou.com/download?ver=1&client=pc&id={c['id']}"
                 f"&accesskey={c['accesskey']}&fmt=krc&charset=utf8")
        d = self.http.json(d_url, KG_HEADERS)
        content = d.get("content") or ""
        if not content:
            return ""
        raw = base64.b64decode(content)
        if raw[:4] != b"krc1":
            return ""
        body = raw[4:]
        dec = bytes(b ^ KRC_KEY[i % 16] for i, b in enumerate(body))
        txt = zlib.decompress(dec).decode("utf-8", "replace")
        return txt[1:] if txt[:1] in "﻿\x00" else txt


# ----------------------------------------------------------------- QQ provider
QQ_HEADERS = {"Referer": "https://y.qq.com", "User-Agent": "Mozilla/5.0",
              "Content-Type": "application/json"}
QQ_COMM = {"ct": 11, "cv": "1003006", "v": "1003006"}


QQ_LITE_COMM = {
    "ct": 11, "cv": "1003006", "v": "1003006", "os_ver": "15",
    "phonetype": "24122RKC7C",
    "rom": "Redmi/miro/miro:15/AE3A.240806.005/OS2.0.102.0.VOMCNXM:user/release-keys",
    "tmeAppID": "qqmusiclight", "nettype": "NETWORK_WIFI",
    "udid": "0", "uid": "0",
}


class Qq:
    """QQ 音乐：lite musicu（匿名可用）→ QRC 逐字 + trans 翻译 + roma 罗马音。"""
    name = "qq"

    def __init__(self, http: Http):
        self.http = http

    def _post(self, payload: dict) -> dict:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = dict(QQ_HEADERS)
        headers["User-Agent"] = "okhttp/3.14.9"
        return self.http.json("https://u.y.qq.com/cgi-bin/musicu.fcg", headers, body)

    def _lite(self, method: str, module: str, param: dict) -> dict:
        d = self._post({"comm": QQ_LITE_COMM,
                        "request": {"method": method, "module": module, "param": param}})
        req = d.get("request") or {}
        if d.get("code") not in (0, None) or req.get("code") not in (0, None):
            raise RuntimeError(f"QQ musicu code {d.get('code')}/{req.get('code')}")
        return req.get("data") or {}

    @staticmethod
    def _b64(text: str) -> str:
        return base64.b64encode((text or "").encode("utf-8")).decode("ascii")

    @staticmethod
    def _decrypt(value) -> str:
        if not value:
            return ""
        from qrc import qrc_decrypt
        s = str(value).strip()
        if re.fullmatch(r"[0-9A-Fa-f]+", s) and len(s) % 2 == 0:
            try:
                return qrc_decrypt(s)
            except Exception:                          # noqa: BLE001
                return ""
        return s

    @staticmethod
    def _qrc_text(text: str) -> str:
        m = re.search(r'LyricContent="(.*?)"\s*/>', text or "", re.S)
        return m.group(1) if m else (text or "")

    def search(self, query: str, limit: int = 8) -> list[Candidate]:
        param = {
            "search_id": str(int(time.time() * 1000)),
            "remoteplace": "search.android.keyboard",
            "query": (query or "")[:60],
            "search_type": 7,                 # 0 已被 QQ 弃用（2001），7 = songs
            "num_per_page": limit,
            "page_num": 1,
            "highlight": 0,
            "nqc_flag": 0,
            "page_id": 1,
            "grp": 1,
        }
        data = self._lite("DoSearchForQQMusicLite", "music.search.SearchCgiService", param)
        songs = ((data.get("body") or {}).get("item_song") or [])[:limit]
        out = []
        for x in songs:
            singers = [a.get("name", "") for a in x.get("singer") or []]
            album = (x.get("album") or {}).get("name", "")
            out.append(Candidate(
                "qq", str(x.get("mid", "")), x.get("title") or x.get("name", ""),
                singers, int(x.get("interval") or 0) * 1000,
                extra={"song_id": x.get("id"), "album": album},
            ))
        return out

    def fetch_all(self, cand: Candidate) -> tuple[str, str, str]:
        extra = cand.extra or {}
        param = {
            "albumName": self._b64(extra.get("album", "")),
            "crypt": 1, "ct": 19, "cv": 2111,
            "interval": int((cand.duration or 0) / 1000),
            "lrc_t": 0, "qrc": 1, "qrc_t": 0,
            "roma": 1, "roma_t": 0,
            "singerName": self._b64(", ".join(cand.artists)),
            "songID": extra.get("song_id"),
            "songName": self._b64(cand.title),
            "trans": 1, "trans_t": 0, "type": 0,
        }
        data = self._lite("GetPlayLyricInfo", "music.musichallSong.PlayLyricInfo", param)
        lyric = self._qrc_text(self._decrypt(data.get("lyric")))
        trans = self._decrypt(data.get("trans"))
        roma = self._qrc_text(self._decrypt(data.get("roma")))
        return lyric, trans, roma

    def fetch(self, cand: Candidate) -> str:
        return self.fetch_all(cand)[0]


# --------------------------------------------------------------- lrc → 逐字 兜底
def parse_plain_lrc(text: str) -> list[float]:
    return [float(m.group(1)) * 60 + float(m.group(2))
            for m in re.finditer(r"\[(\d+):(\d+\.\d+)\]", text)]


# ------------------------------------------------------------------- yrc / krc
YRC_LINE = re.compile(r"^\[(\d+),(\d+)\](.*)$")
YRC_CHAR = re.compile(r"\((\d+),(\d+),\d+\)")
KRC_LINE = re.compile(r"^\[(\d+),(\d+)\](.*)$")
KRC_CHAR = re.compile(r"<(\d+),(\d+),\d+>")
QRC_CHAR = re.compile(r"\((\d+),(\d+)\)([^(]*)")


def _fill_zero_durations(lines: list[dict]) -> None:
    """源里有些字 duration=0，用下一个字的开始时间（或行尾）补齐，避免质检/扫字异常。"""
    for li, line in enumerate(lines):
        syls = line["syls"]
        for i, s in enumerate(syls):
            if s["duration"] > 0:
                continue
            nxt_t = syls[i + 1]["time"] if i + 1 < len(syls) else int(round(line["end"] * 1000))
            d = nxt_t - s["time"]
            s["duration"] = d if d > 20 else 40


def parse_charlyric(text: str, kind: str) -> list[dict]:
    """yrc: [lineStart,lineDur](字Start,字Dur,0)字   → 绝对毫秒
       krc: [lineStart,lineDur]<字Offset,字Dur,0>字 → 相对行首偏移
       qrc: [lineStart,lineDur]字(字Start,字Dur)字  → 绝对毫秒（字在标记之前）
    """
    if kind == "qrc":
        lines: list[dict] = []
        for raw in text.splitlines():
            m = KRC_LINE.match(raw.strip())
            if not m:
                continue
            l_start, l_dur = int(m.group(1)), int(m.group(2))
            rest = m.group(3)
            marks = list(QRC_CHAR.finditer(rest))
            if not marks:
                continue
            syls = []
            head = rest[:marks[0].start()]
            if head:
                syls.append({"text": head, "time": l_start, "duration": int(marks[0].group(1)) - l_start})
            for i, mm in enumerate(marks):
                t = int(mm.group(1))
                d = int(mm.group(2))
                txt = mm.group(3)
                if i + 1 < len(marks):
                    nxt = int(marks[i + 1].group(1))
                    if not txt:
                        txt = ""
                    if nxt > t and d <= 0:
                        d = nxt - t
                if not txt:
                    continue
                syls.append({"text": txt, "time": t, "duration": d})
            body = "".join(s["text"] for s in syls)
            if not body.strip():
                continue
            lines.append({"start": l_start / 1000.0, "end": (l_start + max(l_dur, 1)) / 1000.0,
                          "text": body, "syls": syls})
        _fill_zero_durations(lines)
        return lines

    char_re = YRC_CHAR if kind == "yrc" else KRC_CHAR
    relative = kind == "krc"
    lines = []
    for raw in text.splitlines():
        m = KRC_LINE.match(raw.strip())
        if not m:
            continue
        l_start, l_dur, rest = int(m.group(1)), int(m.group(2)), m.group(3)
        marks = list(char_re.finditer(rest))
        syls = []
        for i, mm in enumerate(marks):
            t0 = mm.end()
            t1 = marks[i + 1].start() if i + 1 < len(marks) else len(rest)
            txt = rest[t0:t1]
            if not txt:
                continue
            t = int(mm.group(1)) + (l_start if relative else 0)
            syls.append({"text": txt, "time": t, "duration": int(mm.group(2))})
        if not syls:
            continue
        body = "".join(s["text"] for s in syls)
        if not body.strip():
            continue
        lines.append({"start": l_start / 1000.0, "end": (l_start + l_dur) / 1000.0,
                      "text": body, "syls": syls})
    _fill_zero_durations(lines)
    return lines


# --------------------------------------------------- 估算：本地 LRC → 逐字（无源兜底）
LRC_LINE = re.compile(r"^\[(\d{1,3}):(\d{1,2}(?:\.\d{1,3})?)\](.*)$")
CJK_RE = re.compile(r"([぀-ヿ㐀-䶿一-鿿가-힯])")


def _lrc_entries(song: Song) -> list[tuple[float, str]]:
    if not song.lrc or not song.lrc.exists():
        return []
    raw = song.lrc.read_text(encoding="utf-8-sig", errors="replace")
    out: list[tuple[float, str]] = []
    for line in raw.splitlines():
        m = LRC_LINE.match(line.strip())
        if not m:
            continue
        t = int(m.group(1)) * 60 + float(m.group(2))
        txt = m.group(3).strip()
        if txt and (not out or abs(out[-1][0] - t) > 0.001):
            out.append((t, txt))          # 同一时间戳只留第一条（通常是原文，第二条是翻译）
    return out


def _units(text: str) -> list[tuple[str, float]]:
    """把一行拆成「逐字单元 + 权重」：CJK/假名按字，拉丁按单词"""
    units: list[tuple[str, float]] = []
    buf = ""
    for ch in text:
        if CJK_RE.match(ch):
            if buf:
                units.append((buf, max(1.0, len(buf) * 0.55)))
                buf = ""
            units.append((ch, 1.0))
        elif ch.isalnum() or ch in "'’-":
            buf += ch
        else:
            if buf:
                units.append((buf, max(1.0, len(buf) * 0.55)))
                buf = ""
            if ch.strip():
                units.append((ch, 0.35))
    if buf:
        units.append((buf, max(1.0, len(buf) * 0.55)))
    return units


def estimate_from_lrc(song: Song) -> str:
    """用本地 .lrc 的行时间，按单元权重均分，得到「估算逐字」TTML（不精确但时间轴对齐）"""
    entries = _lrc_entries(song)
    if len(entries) < 4:
        return ""
    lines = []
    for i, (t0, text) in enumerate(entries):
        t1 = entries[i + 1][0] if i + 1 < len(entries) else t0 + 3.0
        dur = max(0.6, t1 - t0)
        units = _units(text)
        if not units:
            continue
        total_w = sum(w for _, w in units) or 1.0
        cur = t0
        syls = []
        for u, w in units:
            d = dur * w / total_w
            syls.append({"text": u, "time": int(round(cur * 1000)), "duration": max(30, int(round(d * 1000)))})
            cur += d
        lines.append({"start": t0, "end": t1, "text": text, "syls": syls})
    if len(lines) < 4:
        return ""
    return build_ttml(lines, song.title, song.artist, song.album)


# ---------------------------------------------------------------- quality gates
LRC_TS = re.compile(r"\[\d{1,3}:\d{2}(?:\.\d{1,3})?\]|\[\w+:.*?\]")


def _read_lrc_text(song: Song) -> str:
    if not song.lrc or not song.lrc.exists():
        return ""
    try:
        raw = song.lrc.read_text(encoding="utf-8-sig", errors="replace")
    except Exception:
        return ""
    return LRC_TS.sub(" ", raw)


def lyric_text_similarity(song: Song, lines: list[dict]) -> float | None:
    """把抓到的逐字正文和本地 LRC 正文比一下（拿不到 LRC 就返回 None）"""
    ref = _read_lrc_text(song)
    if not norm(ref):
        return None
    got = " ".join(l["text"] for l in lines)
    return round(ratio(ref, got), 3)
def quality(lines: list[dict], dur_ms: int) -> tuple[bool, str]:
    if len(lines) < 4:
        return False, f"行数太少 ({len(lines)})"
    body = [l for l in lines if not CREDIT.match(l["text"])]
    if len(body) < 3:
        return False, "只有制作人信息"
    joined = " ".join(l["text"] for l in lines)
    if re.search(r"纯音乐|请欣赏|没有填词|无歌词|此歌曲为没有", joined) and len(lines) <= 6:
        return False, "纯音乐/无歌词"
    spans = sum(len(l["syls"]) for l in lines)
    zero = sum(1 for l in lines for s in l["syls"] if s["duration"] <= 0)
    if spans < 20:
        return False, f"字太少 ({spans})"
    if zero / max(1, spans) > 0.15:
        return False, f"{zero}/{spans} 字时长为 0"
    bad = sum(1 for l in lines for s in l["syls"] if s["time"] / 1000.0 > l["end"] + 0.5)
    if bad:
        return False, f"{bad} 个字超出所在行"
    # 行内字时间必须递增，且必须落在本行区间内
    for l in lines:
        prev = -1.0
        for s in l["syls"]:
            t = s["time"] / 1000.0
            if t < prev - 0.05:
                return False, f"行内字时间倒序（行 \"{l['text'][:12]}...\"）"
            if t < l["start"] - 0.4:
                return False, f"字 {t:.2f}s 早于本行开始 {l['start']:.2f}s（源时间基准不对）"
            prev = t
    if dur_ms:
        last = max(l["end"] for l in lines)
        if last > dur_ms / 1000.0 + 20:
            return False, f"歌词到 {last:.0f}s，音频只有 {dur_ms/1000:.0f}s（版本不符）"
        if last < dur_ms / 1000.0 * 0.35:
            return False, f"歌词只到 {last:.0f}s（音频 {dur_ms/1000:.0f}s）"
    return True, "ok"


# -------------------------------------------------------------------- TTML 输出
def _ts(sec: float) -> str:
    return f"{max(0.0, sec):.3f}"


def build_ttml(lines: list[dict], title: str, artist: str, album: str = "",
               language: str = "") -> str:
    head = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<tt xmlns="http://www.w3.org/ns/ttml" xmlns:ttm="http://www.w3.org/ns/ttml#metadata"'
        ' xmlns:lrc="https://github.com/Steve-Tech/enhanced-lrc"'
        + (f' xml:lang="{escape(language)}"' if language else "") + ">",
        "  <head>",
        "    <metadata>",
        f"      <ttm:title>{escape(title)}</ttm:title>",
        f"      <ttm:desc>Artist: {escape(artist)}</ttm:desc>",
    ]
    if album:
        head.append(f"      <ttm:desc>Album: {escape(album)}</ttm:desc>")
    head += ['      <ttm:agent xml:id="v1" type="person"/>', "    </metadata>", "  </head>", "  <body>", "    <div>"]
    out = ["\n".join(head)]
    for i, line in enumerate(sorted(lines, key=lambda l: l["start"]), 1):
        out.append(f'      <p begin="{_ts(line["start"])}" end="{_ts(line["end"])}" '
                   f'lrc:key="L{i}" ttm:agent="v1">')
        for s in line["syls"]:
            b = s["time"] / 1000.0
            e = (s["time"] + max(0, s["duration"])) / 1000.0
            out.append(f'        <span begin="{_ts(b)}" end="{_ts(e)}">{escape(s["text"])}</span>')
        if line.get("trans"):
            out.append(f'        <span ttm:role="x-translation" xml:lang="zh-Hans">{escape(line["trans"])}</span>')
        out.append("      </p>")
    out += ["    </div>", "  </body>", "</tt>"]
    return "\n".join(out) + "\n"


def validate_ttml(text: str) -> tuple[bool, str]:
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(text)
    except Exception as e:                       # noqa: BLE001
        return False, f"XML 解析失败: {e}"
    spans = root.findall(".//{http://www.w3.org/ns/ttml}span")
    if not spans:
        return False, "没有逐字 span"
    prev = -1.0
    for sp in spans:
        try:
            b = float(sp.get("begin", "0"))
        except ValueError:
            return False, "begin 非法"
        if b < prev - 0.05:
            return False, "行内 span 时间倒序（源数据不可靠）"
        prev = b
    return True, f"{len(spans)} 个 span"


# ------------------------------------------------------------------- pipeline
@dataclass
class Options:
    out_dirs: list[Path] = field(default_factory=list)   # 额外聚合目录（镜像结构）
    skip_existing: bool = True
    min_score: float = 0.62
    throttle: float = 1.2
    proxy: str = ""
    sources: tuple[str, ...] = ("netease", "kugou", "qq")
    write_next_to_song: bool = True
    ignore_score: bool = False        # 忽略匹配分（低置信度也下）
    ignore_quality: bool = False      # 跳过质量闸门（时长/时间轴异常也写）
    estimate: bool = False            # 没源时用本地 LRC 行时间估算逐字（标 ⚠）


def process(song: Song, opt: Options, http: Http,
            log: Callable[[str], None] = print,
            force_candidate: Candidate | None = None) -> tuple[str, str]:
    """returns (status, detail) ; status in {written, exists, no-lyrics, low-score, bad, error}"""
    if song.ttml and song.ttml.exists() and opt.skip_existing:
        return "exists", "已有 TTML"
    ttml_text = album = ""
    cand_used = None
    tries: list[Candidate] = [force_candidate] if force_candidate else []

    providers = {}
    if "netease" in opt.sources:
        providers["netease"] = Netease(http)
    if "kugou" in opt.sources:
        providers["kugou"] = Kugou(http)
    if "qq" in opt.sources:
        providers["qq"] = Qq(http)
    if "am" in opt.sources:
        providers["am"] = _Am(http)

    last_err = ""
    if not tries:
        cands: list[Candidate] = []
        q = load_aliases().get(str(song.audio)) or f"{song.title} {song.artist}".strip()
        alias = load_aliases().get(str(song.audio), "")
        if alias:
            log(f"    使用手动关键词：{alias}")
        # 手动关键词时，用关键词自身参与打分（原名/罗马音/日文名差异太大）
        score_title = alias or song.title
        score_artist = "" if alias else song.artist
        for name, prov in providers.items():
            try:
                cands += prov.search(q)
            except Exception as e:                     # noqa: BLE001
                log(f"    [{name}] 搜索失败: {e}")
            time.sleep(opt.throttle * 0.5)
        best, ranked = pick_best(cands, score_title, score_artist, song.duration)
        if not best:
            last_err = "没搜到候选"
            tries = []
        elif best.score < opt.min_score and not opt.ignore_score and not load_aliases().get(str(song.audio)):
            last_err = f"最高分 {best.score:.2f} < {opt.min_score}（可勾选“忽略匹配分”强行下载，或在「换候选」里手填关键词）"
            tries = []
        else:
            cand_used = best
            tries = [best] + [c for c in ranked[1:4]
                              if opt.ignore_score or c.score >= opt.min_score - 0.05]

    warned = ""
    for cand in tries:
        prov = providers.get(cand.source)
        if not prov:
            continue
        try:
            raw = prov.fetch(cand)
        except Exception as e:                          # noqa: BLE001
            last_err = f"{cand.source} 拉取失败: {e}"
            log("    " + last_err)
            continue
        if not raw:
            last_err = f"{cand.source} 没有逐字歌词"
            log("    " + last_err)
            continue
        parsed_am = None
        if cand.source == "am":
            from musiclib.am import parse_ttml
            parsed_am = parse_ttml(raw)
            lines = [l.as_core() for l in parsed_am.lines]
            if not lines:
                last_err = "am 没有带时间轴的歌词"
                log("    " + last_err)
                continue
        else:
            lines = parse_charlyric(raw, cand.source if cand.source in ("yrc", "krc", "qrc") else
                                    ("yrc" if cand.source == "netease" else
                                     "krc" if cand.source == "kugou" else "qrc"))
        # 用本地 LRC 的正文比对，防止「标题相似但其实是另一首歌」
        sim = lyric_text_similarity(song, lines)
        if sim is not None and sim < 0.30:
            msg = f"歌词正文与本歌 LRC 不符（相似度 {sim:.2f}，可能匹配到别的歌）"
            if opt.ignore_quality:
                log(f"    ⚠ {msg} —— 按要求仍写入")
                warned = (warned + "; " if warned else "") + msg
            else:
                last_err = msg
                log("    " + msg)
                continue
        if parsed_am is not None:
            from musiclib.lyrics import am_quality
            ok, why = am_quality(parsed_am, song.duration)
        else:
            ok, why = quality(lines, song.duration)
        if not ok:
            if opt.ignore_quality and len(lines) >= 1:
                log(f"    ⚠ 质量闸门已跳过（{why}）—— 按要求强行写入，请自行核对")
                warned = why
            else:
                last_err = f"{cand.source} 质量不合格: {why}"
                log("    " + last_err)
                continue
        if parsed_am is not None:
            ttml_text = raw                          # Apple 原文保留（含行级/逐字信息）
            good, info = True, f"AM TTML ({parsed_am.timing})"
        else:
            ttml_text = build_ttml(lines, song.title, song.artist, song.album)
            good, info = validate_ttml(ttml_text)
        if not good:
            if opt.ignore_quality:
                log(f"    ⚠ 校验未过（{info}），按要求仍写入")
                warned = (warned + "; " if warned else "") + info
            else:
                last_err = f"生成的 TTML 不合法: {info}"
                ttml_text = ""
                continue
        cand_used = cand
        break

    if not ttml_text and opt.estimate and song.lrc and song.lrc.exists():
        est = estimate_from_lrc(song)
        if est:
            ttml_text = est
            warned = (warned + "; " if warned else "") + "估算（本地 LRC 按字均分，无逐字源）"
            cand_used = None

    if not ttml_text:
        return ("no-lyrics" if "没有逐字" in last_err or not last_err else "bad"), last_err or "没有逐字歌词"

    written = []
    if opt.write_next_to_song:
        p = song.audio.with_suffix(".ttml")
        p.write_text(ttml_text, encoding="utf-8")
        written.append(p)
    for out_dir in opt.out_dirs:
        root_guess = song.audio
        rel = Path(song.rel).with_suffix(".ttml")
        p = Path(out_dir) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(ttml_text, encoding="utf-8")
        written.append(p)
    src = f"{cand_used.source}·{cand_used.score:.2f}" if cand_used else "manual"
    if warned:
        src += f" ⚠跳过质检({warned})"
        primary = opt.out_dirs[0] if opt.out_dirs else None
        for p in written:
            record_flag(p, warned, primary)
        song.warn = warned
    else:
        primary = opt.out_dirs[0] if opt.out_dirs else None
        for p in written:
            clear_flag(p, primary)
        song.warn = ""
    return "written", f"{src} → {', '.join(str(p.name) for p in written)}"


class _Am:
    """Apple Music（延迟导入 musiclib；需要 media-user-token）。"""
    name = "am"

    def __init__(self, http: "Http"):
        from musiclib.am import AmClient
        from musiclib.http import Http as MHttp
        self.client = AmClient(MHttp(proxy=getattr(http, "proxy", ""),
                                     timeout=getattr(http, "timeout", 25),
                                     retries=getattr(http, "retries", 3)))

    def search(self, query: str, limit: int = 8):
        return self.client.search(query, limit)

    def fetch(self, cand) -> str:
        return self.client.lyrics_ttml(cand.song_id)


# ------------------------------------------------------------------- AMLL 可选
class Amll:
    """AMLL 社区 TTML 库（按歌名匹配 raw-lyrics 索引；命中率低，质量高）"""
    name = "amll"
    INDEX_URL = "https://raw.githubusercontent.com/amll-dev/amll-ttml-db/main/metadata/raw-lyrics-index.jsonl"
    RAW_BASE = "https://raw.githubusercontent.com/amll-dev/amll-ttml-db/main/raw-lyrics/"

    def __init__(self, http: Http, cache_file: Path):
        self.http = http
        self.cache_file = Path(cache_file)
        self._entries: list[dict] | None = None

    def entries(self) -> list[dict]:
        if self._entries is not None:
            return self._entries
        if self.cache_file.exists():
            raw = self.cache_file.read_text(encoding="utf-8")
        else:
            raw = self.http.raw(self.INDEX_URL).decode("utf-8", "replace")
            self.cache_file.parent.mkdir(parents=True, exist_ok=True)
            self.cache_file.write_text(raw, encoding="utf-8")
        self._entries = [json.loads(l) for l in raw.splitlines() if l.strip()]
        return self._entries

    def search(self, title: str, artist: str, limit: int = 6) -> list[Candidate]:
        out = []
        for e in self.entries():
            d = {k: (v[0] if v else "") for k, v in e["metadata"]}
            name = d.get("musicName", "")
            if not name:
                continue
            s = 0.7 * ratio(title, name) + 0.3 * max(
                (ratio(artist, a) for a in d.get("artists", []) or [""]), default=0.0)
            if s >= 0.75:
                out.append(Candidate("amll", e["rawLyricFile"], name,
                                     d.get("artists", []) or [], 0, extra={}))
        out.sort(key=lambda c: c.score, reverse=True)
        return out[:limit]

    def fetch(self, cand: Candidate) -> str:
        return self.http.raw(self.RAW_BASE + cand.song_id).decode("utf-8", "replace")
