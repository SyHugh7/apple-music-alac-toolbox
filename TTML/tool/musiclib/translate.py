"""translate.py — 把国内平台的逐行翻译附加到任意源歌词上。

为什么单独做：
  * Apple Music 的 TTML 大多没有中文翻译；
  * 网易云的 `tlyric` 有行级中文翻译（即使它没有逐字 yrc，也能给 AM/酷狗/QQ 的歌词用）；
  * 策略：每首歌取一次网易云翻译，按时间戳对到候选歌词的每一行；
    输出 TTML 时写成 `ttm:role="x-translation"`，LRC 写成同时间戳第二行。

只做“附加”，不改原歌词；匹配不上就不加（宁缺毋滥）。
"""
from __future__ import annotations

import re
from pathlib import Path

import lyrics_core as core

from . import search as S
from .http import Http

LRC_TS = re.compile(r"^\[(\d{1,3}):(\d{1,2}(?:\.\d{1,3})?)\](.*)$")
TR_SPAN_RE = re.compile(r'\s*<span\b[^>]*ttm:role="x-translation"[^>]*>.*?</span>', re.S)
P_RE = re.compile(r'(<p\b[^>]*>)(.*?)(</p>)', re.S)
CJK = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
KANA = re.compile(r"[\u3040-\u30ff]")


def parse_lrc(text: str) -> list[tuple[float, str]]:
    """[mm:ss.xx]译文 → [(秒, 译文)]；忽略 [by:]/[ar:] 等元信息。"""
    out = []
    for raw in (text or "").splitlines():
        m = LRC_TS.match(raw.strip())
        if not m:
            continue
        try:
            t = int(m.group(1)) * 60 + float(m.group(2))
        except ValueError:
            continue
        txt = m.group(3).strip()
        if not txt:
            continue
        # QQ 的 trans 里常见占位：//、版权声明、提示行
        if txt in ("//", "／／") or "TME享有" in txt or "以下歌词翻译" in txt:
            continue
        out.append((t, txt))
    out.sort(key=lambda x: x[0])
    return out


def strip_ttml(text: str) -> str:
    """去掉 TTML 里的 x-translation span（用于“不写翻译”）。"""
    return TR_SPAN_RE.sub("", text or "")


def normalize_order(text: str) -> str:
    """把每个 <p> 里的 x-translation span 移到该行最后（原文之后）。

    Apple/AMLL 的约定是译文 span 放在原文 span 之后；个别脚本/旧文件会把它插到
    <p> 开头，播放器就显示“第一句翻译在原文之前”。这里做一次顺序归一化。
    """
    if not text or "x-translation" not in text:
        return text or ""

    def fix(m):
        head, body, tail = m.group(1), m.group(2), m.group(3)
        trs = TR_SPAN_RE.findall(body)
        if not trs:
            return m.group(0)
        # 已经是“原文在前、译文在后”就保持原样（含缩进/换行），不重写文件
        tail_text = body.rstrip()
        if tail_text.endswith(trs[-1].strip()):
            return m.group(0)
        clean = TR_SPAN_RE.sub("", body)
        return head + clean + "".join(trs) + tail

    return P_RE.sub(fix, text)


def parse_bilingual_lrc(path, max_dt: float = 0.12) -> list[tuple[float, str]]:
    """旧 .lrc：同一时间戳两行（原文 + 译文）→ [(ts, 译文)]。"""
    try:
        raw = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    except Exception:                                # noqa: BLE001
        return []
    rows = parse_lrc(raw)                              # 复用上面的 [mm:ss] 解析
    if not rows:
        return []
    groups: list[list[tuple[float, str]]] = []
    for t, txt in rows:
        if groups and abs(groups[-1][0][0] - t) <= max_dt:
            groups[-1].append((t, txt))
        else:
            groups.append([(t, txt)])
    out = []
    for g in groups:
        if len(g) < 2:
            continue
        first = g[0][1]
        for _t, txt in g[1:]:
            if txt != first and CJK.search(txt) and not KANA.search(txt):
                out.append((g[0][0], txt))
                break
    return out


def fetch_existing(song, log=print) -> list[tuple[float, str]]:
    """旧 .ttml 的 x-translation 优先，其次旧 .lrc 的双语对照。"""
    ttml = getattr(song, "ttml", None)
    if ttml:
        try:
            from .am import parse_ttml
            parsed = parse_ttml(Path(ttml).read_text(encoding="utf-8", errors="replace"))
            rows = [(l.start, l.translation.strip()) for l in parsed.lines
                    if l.translation.strip() and not _is_credit_text(l.text)]
            if rows:
                log(f"    [翻译] 沿用旧 TTML：{len(rows)} 行")
                return rows
        except Exception:                            # noqa: BLE001
            pass
    lrc = getattr(song, "lrc", None)
    if lrc:
        rows = parse_bilingual_lrc(lrc)
        if rows:
            log(f"    [翻译] 沿用旧 LRC 双语：{len(rows)} 行")
            return rows
    return []


def fetch_netease(song, cfg: dict | None = None, http: Http | None = None,
                  log=print) -> list[tuple[float, str]]:
    """用网易云给这首歌找一份行级中文翻译。"""
    http = http or Http(proxy=((cfg or {}).get("behavior") or {}).get("proxy", ""))
    try:
        cands = S.multi_search(lambda q: core.Netease(http).search(q, 8),
                               S.queries(song), min_results=6)
    except Exception as e:                            # noqa: BLE001
        log(f"    [翻译] 网易云搜索失败: {e}")
        return []
    if not cands:
        return []
    _best, ranked = core.pick_best(cands, song.title, song.artist, song.duration)
    if not ranked or ranked[0].score < 0.45:
        return []
    cand = ranked[0]
    url = (f"https://music.163.com/api/song/lyric?id={cand.song_id}"
           "&lv=-1&kv=-1&tv=-1&yv=-1")
    try:
        d = http.json(url, core.NE_HEADERS)
    except Exception as e:                            # noqa: BLE001
        log(f"    [翻译] 拉取失败: {e}")
        return []
    tlyric = (d.get("tlyric") or {}).get("lyric") or ""
    trans = parse_lrc(tlyric)
    if trans:
        log(f"    [翻译] 网易云：{cand.title} / {len(trans)} 行")
    return trans


def _is_credit_text(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return True
    if core.CREDIT.match(t):
        return True
    low = t.lower()
    if re.match(
            r"^(produced|written|composed|lyrics?|arranged|mixed|mastered|vocals?|"
            r"programmed|songwriter|performed|music|words)\b", low):
        return True
    # Apple 的 songwriters 行常直接是一串人名：Eilish O'Connell Finneas O'Connell
    if re.fullmatch(r"[A-Z][\w'’.\-]+(?:\s+[A-Z][\w'’.\-]+){1,}", t):
        if not re.search(r"\b(?:i|to|the|a|an|and|of|in|on|for|with|my|your|you)\b", low):
            return True
    return False


def attach(lines: list[dict], trans: list[tuple[float, str]],
           max_dt: float = 0.8) -> int:
    """把翻译按“最近的时间戳”对到非 credits 行。

    旧实现按顺序取第一个落进 ±0.8s 的行，会把第一句歌词的翻译贴到前面的
    “Eilish O'Connell / Produced by: FINNEAS”这类 credits 行上。这里改成
    全局最近优先，并跳过 credits。
    """
    if not trans or not lines:
        return 0
    res = sorted(lines, key=lambda l: l.get("start") or 0)
    eligible = [l for l in res if not _is_credit_text(l.get("text", ""))]
    ts = sorted(trans, key=lambda x: x[0])
    pairs = []
    for li, line in enumerate(eligible):
        start = float(line.get("start") or 0)
        for ti, (t, _txt) in enumerate(ts):
            d = abs(t - start)
            if d <= max_dt:
                pairs.append((d, li, ti))
    pairs.sort()
    used_l, used_t = set(), set()
    n = 0
    for _d, li, ti in pairs:
        if li in used_l or ti in used_t:
            continue
        eligible[li]["trans"] = ts[ti][1]
        used_l.add(li)
        used_t.add(ti)
        n += 1
    # 行数一致时顺序兜底（同样只对非 credits 行）
    if n < len(eligible) * 0.6 and len(ts) == len(eligible):
        for line, (_t, txt) in zip(eligible, ts):
            if not line.get("trans"):
                line["trans"] = txt
                n += 1
    return n




# ------------------------------------------------------------------ more sources
def fetch_qq(song, cfg: dict | None = None, http: Http | None = None,
             log=print) -> list[tuple[float, str]]:
    """QQ 音乐的 trans（与 QRC 同一次请求）。"""
    http = http or Http(proxy=((cfg or {}).get("behavior") or {}).get("proxy", ""))
    try:
        prov = core.Qq(http)
        cands = S.multi_search(lambda q: prov.search(q, 8), S.queries(song),
                               min_results=6, exhaustive=True)
    except Exception as e:                            # noqa: BLE001
        log(f"    [翻译] QQ 搜索失败: {e}")
        return []
    if not cands:
        return []
    _best, ranked = core.pick_best(cands, song.title, song.artist, song.duration)
    if not ranked or ranked[0].score < 0.45:
        return []
    try:
        _raw, trans_raw, _roma = prov.fetch_all(ranked[0])
    except Exception as e:                            # noqa: BLE001
        log(f"    [翻译] QQ 拉取失败: {e}")
        return []
    if not trans_raw:
        return []
    rows = parse_lrc(trans_raw)
    if not rows:
        rows = [(l["start"], l["text"])
                for l in core.parse_charlyric(trans_raw, "qrc")]
    if rows:
        log(f"    [翻译] QQ：{ranked[0].title} / {len(rows)} 行")
    return rows


def fetch_am(song, cfg: dict | None = None, http: Http | None = None,
             log=print) -> list[tuple[float, str]]:
    """Apple Music TTML 里自带的 x-translation（需要 zh-Hans 歌词）。"""
    from .am import AmClient

    cfg = cfg or {}
    http = http or Http(proxy=(cfg.get("behavior") or {}).get("proxy", ""))
    am = AmClient(http, cfg)
    try:
        cands = S.multi_search(lambda q: am.search(q, limit=6), S.queries(song),
                               min_results=6)
    except Exception as e:                            # noqa: BLE001
        log(f"    [翻译] AM 搜索失败: {e}")
        return []
    if not cands:
        return []
    _best, ranked = core.pick_best(cands, song.title, song.artist, song.duration)
    for cand in (ranked or [])[:3]:
        try:
            _ttml, parsed, _lrc = am.fetch_lyrics(cand)
        except Exception:                             # noqa: BLE001
            continue
        rows = [(l.start, l.translation.strip()) for l in parsed.lines
                if l.translation.strip() and not _is_credit_text(l.text)]
        if rows:
            log(f"    [翻译] Apple Music：{cand.title} / {len(rows)} 行")
            return rows
    return []


FETCHERS = {"existing": None, "netease": fetch_netease,
            "qq": fetch_qq, "am": fetch_am}


def fetch(song, cfg: dict | None = None, http: Http | None = None,
          log=print) -> tuple[list[tuple[float, str]], str]:
    """按 behavior.translate_sources 顺序取第一份可用翻译。

    返回 (rows, source)；source 是 netease / qq / am / existing / ""。
    """
    cfg = cfg or {}
    order = (cfg.get("behavior") or {}).get("translate_sources") or \
        ["netease", "qq", "am", "existing"]
    for name in order:
        name = str(name).strip()
        if not name:
            continue
        try:
            if name == "existing":
                rows = fetch_existing(song, log)
            else:
                fn = FETCHERS.get(name)
                if fn is None:
                    continue
                rows = fn(song, cfg, http, log)
        except Exception as e:                        # noqa: BLE001
            log(f"    [翻译] {name} 失败: {e}")
            continue
        if rows:
            return rows, name
    return [], ""
