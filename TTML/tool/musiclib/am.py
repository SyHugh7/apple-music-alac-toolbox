"""am.py — Apple Music 源（media-user-token）。

技术路径（与 amdl / 本机 Go 下载器一致）：
  1) dev token：抓 beta.music.apple.com 首页 index JS 里的 eyJ... JWT，缓存 20h
  2) 用户 token：media-user-token.txt（或 cookies.txt 里的同名 cookie）
  3) 搜索：  /v1/catalog/{sf}/search?term=...&types=songs
  4) 歌词：  /v1/catalog/{sf}/songs/{id}/lyrics?l=xx   （TTML 原样）
  5) 封面：  attributes.artwork.url 把 {w}x{h} 替换为目标尺寸

用法：
    from musiclib import config as C
    from musiclib.http import Http
    from musiclib.am import AmClient
    am = AmClient(Http(), C.load())
    for c in am.search("贝加尔湖畔 李健"):
        print(c)
    print(am.lyrics_ttml("905188255")[:200])
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET

from . import config as C
from .http import Http

AM_API = "https://amp-api.music.apple.com"
AM_HOME = "https://beta.music.apple.com"
UA_ITUNES = ("iTunes/12.11.3 (Windows; Microsoft Windows 10 x64 Professional Edition "
             "(Build 19041); x64) AppleWebKit/7611.1022.4001.1 (dt:2)")
UA_BROWSER = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
TOKEN_TTL = 20 * 3600


# ------------------------------------------------------------------ time helpers
def parse_time(value: str | None) -> float | None:
    """AM 时间：'38.788' / '1:08.582' / '01:02:03.400' → 秒"""
    if not value:
        return None
    v = str(value).strip()
    if not v:
        return None
    try:
        if ":" in v:
            parts = v.split(":")
            if len(parts) == 3:
                return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
            if len(parts) == 2:
                return int(parts[0]) * 60 + float(parts[1])
            return None
        return float(v)
    except ValueError:
        return None


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


@dataclass
class TtmlLine:
    start: float
    end: float
    text: str
    translation: str = ""
    syls: list[dict] = field(default_factory=list)

    def as_core(self) -> dict:
        """转换成 lyrics_core / build_ttml 使用的 lines 结构"""
        if self.syls:
            syls = [{"text": s["text"], "time": int(round(s["start"] * 1000)),
                     "duration": max(0, int(round((s["end"] - s["start"]) * 1000)))}
                    for s in self.syls]
        else:
            syls = [{"text": self.text, "time": int(round(self.start * 1000)),
                     "duration": max(0, int(round((self.end - self.start) * 1000)))}]
        return {"start": self.start, "end": self.end, "text": self.text, "syls": syls}


@dataclass
class ParsedTtml:
    timing: str = ""              # Syllable / Line / None
    lang: str = ""
    lines: list[TtmlLine] = field(default_factory=list)
    raw: str = ""

    @property
    def has_timing(self) -> bool:
        return bool(self.lines and any(l.start > 0 for l in self.lines))

    @property
    def has_syllables(self) -> bool:
        return any(len(l.syls) > 1 for l in self.lines)


def parse_ttml(ttml: str) -> ParsedTtml:
    """解析 Apple lyric TTML（不依赖第三方库）。"""
    parsed = ParsedTtml(raw=ttml or "")
    if not parsed.raw.strip():
        return parsed
    try:
        root = ET.fromstring(parsed.raw)
    except Exception:                                  # noqa: BLE001
        return parsed
    for k, v in root.attrib.items():
        if _local(k) == "timing":
            parsed.timing = v
        elif _local(k) == "lang":
            parsed.lang = v
    body = next((e for e in root.iter() if _local(e.tag) == "body"), None)
    for p in (root.iter() if body is None else body.iter()):
        if _local(p.tag) != "p":
            continue
        start = parse_time(p.get("begin"))
        end = parse_time(p.get("end"))
        if start is None:
            continue
        if end is None or end <= start:
            end = start + 1.0

        trans_parts: list[str] = []
        syls: list[dict] = []
        text_parts: list[str] = []
        for sp in p.iter():
            if _local(sp.tag) != "span":
                continue
            role = (sp.get("{http://www.w3.org/ns/ttml#metadata}role")
                    or sp.get("role") or "")
            inner = "".join(sp.itertext()).strip()
            if not inner:
                continue
            if "translation" in role:
                trans_parts.append(inner)
                continue
            # 只取最内层 span（避免父 span 把子 span 文本重复计入）
            if any(_local(ch.tag) == "span" for ch in list(sp)):
                continue
            b = parse_time(sp.get("begin"))
            e = parse_time(sp.get("end"))
            if b is None:
                b, e = start, end
            if e is None or e <= b:
                e = b + 0.05
            syls.append({"text": inner, "start": b, "end": e,
                         "word": True})
            text_parts.append(inner)
        text = "".join(text_parts) if text_parts else "".join(p.itertext()).strip()
        # 去掉混进正文里的翻译文本
        for t in trans_parts:
            if t and t in text:
                text = text.replace(t, "")
        parsed.lines.append(TtmlLine(
            start=start, end=end, text=text.strip(),
            translation="\n".join(x for x in trans_parts if x),
            syls=syls,
        ))
    parsed.lines.sort(key=lambda l: l.start)
    if not parsed.timing:
        parsed.timing = "Syllable" if parsed.has_syllables else "Line"
    if parsed.timing.lower() == "none":
        parsed.lines = []
    return parsed


# ------------------------------------------------------------------ LRC output
def _fmt_lrc(sec: float) -> str:
    if sec < 0:
        sec = 0
    ms = int(round(sec * 1000))
    return f"[{ms // 60000:02d}:{(ms % 60000) / 1000:05.2f}]"


def ttml_to_lrc(parsed: ParsedTtml, bilingual: bool = True) -> str:
    out: list[str] = []
    for line in parsed.lines:
        ts = _fmt_lrc(line.start)
        for part in (line.text or "").split("\n"):
            if part.strip():
                out.append(ts + part.strip())
        if bilingual and line.translation:
            for part in line.translation.split("\n"):
                if part.strip():
                    out.append(ts + part.strip())
    return "\n".join(out) + ("\n" if out else "")


# --------------------------------------------------------------------- client
class AmClient:
    name = "am"
    label = "Apple Music"

    def __init__(self, http: Http | None = None, cfg: dict | None = None,
                 storefront: str | None = None, language: str | None = None,
                 token_file: str | Path | None = None,
                 cache_dir: str | Path | None = None):
        self.cfg = cfg or C.load()
        beh = self.cfg["behavior"]
        self.http = http or Http(proxy=beh.get("proxy", ""))
        self.storefront = storefront or beh.get("am_storefront") or "cn"
        self.language = language or beh.get("am_language") or "zh-Hans"
        self.lyrics_language = (beh.get("am_lyrics_language")
                                or beh.get("am_language") or "zh-Hans")
        self.token_file = Path(token_file) if token_file else C.token_file(self.cfg)
        self.cache_dir = Path(cache_dir) if cache_dir else C.TOOL_DIR / "cache"
        self._token = ""

    # ---- tokens ---------------------------------------------------------
    def _cache_path(self) -> Path:
        return self.cache_dir / "am_dev_token.txt"

    def dev_token(self, refresh: bool = False) -> str:
        if self._token and not refresh:
            return self._token
        p = self._cache_path()
        if not refresh and p.exists() and (time.time() - p.stat().st_mtime) < TOKEN_TTL:
            tok = p.read_text(encoding="utf-8").strip()
            if tok:
                self._token = tok
                return tok
        tok = self._scrape_token()
        if tok:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            p.write_text(tok, encoding="utf-8")
            self._token = tok
        return tok

    def _scrape_token(self) -> str:
        pages = [AM_HOME, "https://music.apple.com/"]
        for page in pages:
            try:
                st, _h, body = self.http.request(page, {"User-Agent": UA_BROWSER})
                if st != 200:
                    continue
                html = body.decode("utf-8", "replace")
                js_paths = []
                for pat in (r'"(/assets/index[^"]+\.js)"',
                            r'"(/assets/[^"]*index[^"]*\.js)"',
                            r'src="(/assets/[^"]+\.js)"'):
                    js_paths += re.findall(pat, html)
                for path in list(dict.fromkeys(js_paths))[:5]:
                    st2, _h2, js = self.http.request(page.rstrip("/") + path,
                                                     {"User-Agent": UA_BROWSER})
                    if st2 != 200:
                        continue
                    text = js.decode("utf-8", "replace")
                    m = re.search(r'"(eyJ[A-Za-z0-9\-_]+\.eyJ[A-Za-z0-9\-_]+\.'
                                  r'[A-Za-z0-9\-_]+)"', text)
                    if m:
                        return m.group(1)
            except Exception:                          # noqa: BLE001
                continue
        raise RuntimeError("无法从 Apple Music 首页抓取 dev token（可能被墙/页面结构变化）")

    def user_token(self) -> str:
        try:
            return self.token_file.read_text(encoding="utf-8").strip()
        except Exception:                              # noqa: BLE001
            return ""

    def headers(self) -> dict:
        h = {
            "Authorization": f"Bearer {self.dev_token()}",
            "User-Agent": UA_ITUNES,
            "Origin": "https://music.apple.com",
            "Accept": "application/json",
        }
        ut = self.user_token()
        if ut:
            h["Media-User-Token"] = ut
        return h

    # ---- low level ------------------------------------------------------
    def _get_json(self, url: str, retry_on_auth: bool = True) -> dict:
        st, _h, body = self.http.request(url, self.headers())
        if st in (401, 403) and retry_on_auth:
            self.dev_token(refresh=True)
            st, _h, body = self.http.request(url, self.headers())
        if st != 200:
            raise RuntimeError(f"Apple Music HTTP {st}: {body[:160]!r}")
        text = body.decode("utf-8", "replace")
        return json.loads(text) if text.strip() else {}

    def search(self, term: str, limit: int = 8) -> list:
        """返回 lyrics_core.Candidate 列表（标题/艺术家/时长可打分）。"""
        from lyrics_core import Candidate
        q = urllib.parse.urlencode({
            "term": term, "types": "songs", "limit": limit, "l": self.language,
        })
        d = self._get_json(f"{AM_API}/v1/catalog/{self.storefront}/search?{q}")
        out = []
        for r in (((d.get("results") or {}).get("songs") or {}).get("data") or []):
            a = r.get("attributes") or {}
            out.append(Candidate(
                "am", str(r.get("id")), a.get("name", ""),
                [a.get("artistName", "")], int(a.get("durationInMillis") or 0),
                extra={"album": a.get("albumName", ""),
                       "artwork": (a.get("artwork") or {}).get("url", ""),
                       "storefront": self.storefront},
            ))
        return out

    def song(self, song_id: str) -> dict:
        d = self._get_json(f"{AM_API}/v1/catalog/{self.storefront}/songs/{song_id}")
        data = (d.get("data") or [])
        return data[0] if data else {}

    def song_by_isrc(self, isrc: str) -> dict:
        q = urllib.parse.urlencode({"filter[isrc]": isrc, "l": self.language})
        d = self._get_json(f"{AM_API}/v1/catalog/{self.storefront}/songs?{q}")
        data = (d.get("data") or [])
        return data[0] if data else {}

    def lyrics_ttml(self, song_id: str, language: str | None = None) -> str:
        """歌词 TTML 原样字符串；没有则返回 ''。"""
        langs = [language if language is not None else self.lyrics_language]
        if langs[0]:
            langs.append(None)                 # 404 时去掉 l 再试一次
        for lang in langs:
            q = "" if not lang else "?" + urllib.parse.urlencode({"l": lang})
            url = f"{AM_API}/v1/catalog/{self.storefront}/songs/{song_id}/lyrics{q}"
            try:
                d = self._get_json(url)
            except RuntimeError:
                continue
            for item in (d.get("data") or []):
                ttml = ((item.get("attributes") or {}).get("ttml") or "").strip()
                if ttml:
                    return ttml
        return ""

    def artwork_url(self, artwork: str, size: int = 1200) -> str:
        if not artwork:
            return ""
        return artwork.replace("{w}", str(size)).replace("{h}", str(size))

    # ---- high level -----------------------------------------------------
    def fetch_lyrics(self, cand) -> tuple[str, ParsedTtml, str]:
        """拉歌词 → (原始 ttml, 解析结果, 行级 lrc)。"""
        ttml = self.lyrics_ttml(cand.song_id)
        parsed = parse_ttml(ttml)
        language = parsed.lang or self.lyrics_language
        lrc = ttml_to_lrc(parsed, bilingual=True)
        return ttml, parsed, lrc

    def meta(self, song_id: str) -> dict:
        s = self.song(song_id)
        a = s.get("attributes") or {}
        art = (a.get("artwork") or {}).get("url", "")
        return {
            "source": "am",
            "id": str(s.get("id") or song_id),
            "title": a.get("name", ""),
            "artist": a.get("artistName", ""),
            "album": a.get("albumName", ""),
            "album_artist": a.get("artistName", ""),
            "date": (a.get("releaseDate") or "")[:10],
            "track": a.get("trackNumber"),
            "disc": a.get("discNumber"),
            "isrc": a.get("isrc", ""),
            "cover": self.artwork_url(art, 1200),
            "cover_raw": art,
            "raw": {"attributes": a, "relationships": s.get("relationships")},
        }
