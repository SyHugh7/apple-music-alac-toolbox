"""lyrics.py — 多源歌词聚合（Apple Music + 网易云 + QQ + 酷狗 + AMLL）。

输出统一的 LyricCandidate：
  * ttml：最终要写的 .ttml（AM 源保留 Apple 原文；其他源由逐字行重建）
  * lrc ：行级 .lrc（AM 的翻译 span 会一起输出为同时间戳第二行）
  * lines / timing / warning：给确认页和质检用
"""
from __future__ import annotations

import json
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

import lyrics_core as core

from . import config as C
from . import search as S
from . import translate as T
from .am import AmClient, ParsedTtml, parse_ttml, ttml_to_lrc
from .http import Http

SOURCE_LABELS = {
    "am": "Apple Music",
    "netease": "网易云",
    "qq": "QQ 音乐",
    "kugou": "酷狗",
    "amll": "AMLL",
    "itunes": "iTunes",
}
CHARLYRIC_KIND = {"netease": "yrc", "kugou": "krc", "qq": "qrc"}
_LRC_TS = re.compile(r"^\[\d+:\d+(?:\.\d+)?\]")


@dataclass
class LyricCandidate:
    source: str
    label: str
    cand: object                       # lyrics_core.Candidate
    score: float = 0.0
    ttml: str = ""
    lrc: str = ""
    ttml_plain: str = ""
    lrc_plain: str = ""
    lines: list = field(default_factory=list)
    timing: str = ""
    warning: str = ""
    trans_source: str = ""

    @property
    def id(self) -> str:
        return f"{self.source}:{getattr(self.cand, 'song_id', '')}"

    @property
    def summary(self) -> str:
        c = self.cand
        dur = f"{c.duration / 1000:.0f}s" if getattr(c, "duration", 0) else "?"
        artists = "/".join(getattr(c, "artists", []) or [])
        return f"{getattr(c, 'title', '')} - {artists} [{dur}]  {self.score:.2f}"

    @property
    def preview_text(self) -> str:
        if self.lines:
            rows = []
            for l in self.lines[:16]:
                txt = (l.get("text") or "").strip()
                if txt:
                    rows.append(txt)
                if l.get("trans"):
                    rows.append("  ↳ " + l["trans"].strip())
        else:
            rows = [_LRC_TS.sub("", s).strip() for s in (self.lrc or "").splitlines()]
        return "\n".join([r for r in rows if r][:24])

    def as_job_candidate(self) -> dict:
        return {
            "id": self.id,
            "source": self.source,
            "label": self.label,
            "summary": self.summary,
            "score": self.score,
            "timing": self.timing,
            "warning": self.warning,
            "has_lrc": bool(self.lrc.strip()),
            "has_ttml": bool(self.ttml.strip()),
            "lrc_size": len(self.lrc.encode("utf-8")),
            "ttml_size": len(self.ttml.encode("utf-8")),
            "lrc_lines": len(self.lrc.splitlines()),
            "ttml_lines": len(self.ttml.splitlines()),
            "preview": {"type": "text", "text": self.preview_text},
            "payload": {"ttml": T.normalize_order(self.ttml), "lrc": self.lrc,
                        "ttml_plain": T.normalize_order(self.ttml_plain),
                        "lrc_plain": self.lrc_plain},
        }


# ------------------------------------------------------------------ helpers
def lrc_from_lines(lines: list[dict]) -> str:
    out = []
    for line in sorted(lines, key=lambda l: l["start"]):
        ms = int(round(line["start"] * 1000))
        text = (line.get("text") or "").strip()
        if text:
            out.append(f"[{ms // 60000:02d}:{(ms % 60000) / 1000:05.2f}]{text}")
        if line.get("trans"):
            out.append(f"[{ms // 60000:02d}:{(ms % 60000) / 1000:05.2f}]{line['trans']}")
    return "\n".join(out) + ("\n" if out else "")


def am_quality(parsed: ParsedTtml, dur_ms: int) -> tuple[bool, str]:
    lines = [l.as_core() for l in parsed.lines]
    if len(lines) < 4:
        return False, f"行数太少 ({len(lines)})"
    body = [l for l in lines if not core.CREDIT.match(l["text"])]
    if len(body) < 3:
        return False, "只有制作人信息"
    chars = sum(len(l["text"]) for l in lines)
    if chars < 20:
        return False, f"字太少 ({chars})"
    joined = " ".join(l["text"] for l in lines)
    if re.search(r"纯音乐|请欣赏|没有填词|无歌词|此歌曲为没有", joined) and len(lines) <= 6:
        return False, "纯音乐/无歌词"
    prev = -1.0
    for l in lines:
        if l["start"] < prev - 0.05:
            return False, "行时间倒序"
        prev = l["start"]
    last = max(l["end"] for l in lines)
    if dur_ms and last > dur_ms / 1000.0 + 20:
        return False, f"歌词到 {last:.0f}s，音频只有 {dur_ms/1000:.0f}s"
    if dur_ms and last < dur_ms / 1000.0 * 0.35:
        return True, f"歌词只到 {last:.0f}s（音频 {dur_ms/1000:.0f}s），可能是片段"
    return True, "ok"


def source_order(cfg: dict, kind: str) -> list[str]:
    return list((cfg.get("sources") or {}).get(kind) or [])


def make_http(cfg: dict) -> Http:
    return Http(proxy=(cfg.get("behavior") or {}).get("proxy", ""))


# ------------------------------------------------------------------ collect
def collect(song, cfg: dict | None = None, http: Http | None = None,
            sources: list[str] | None = None, per_source: int = 3,
            log=print) -> list[LyricCandidate]:
    cfg = cfg or C.load()
    http = http or make_http(cfg)
    throttle = float((cfg.get("behavior") or {}).get("throttle") or 1.0)
    order = sources or source_order(cfg, "ttml")
    alias = core.load_aliases().get(str(song.audio), "")
    queries = S.queries(song, alias)
    if alias:
        log(f"    使用手动关键词：{alias}")
    trans: list[tuple[float, str]] = []
    trans_src = ""
    try:
        trans, trans_src = T.fetch(song, cfg, http, log)
        if trans_src:
            log(f"    [翻译] 使用来源：{trans_src}（{len(trans)} 行）")
    except Exception as e:                          # noqa: BLE001
        log(f"    [翻译] 失败: {e}")
    entries: list[LyricCandidate] = []

    for name in order:
        try:
            if name == "am":
                entries += _collect_am(song, cfg, http, queries, per_source, log, trans)
            elif name in ("netease", "qq", "kugou"):
                entries += _collect_charlyric(song, cfg, http, queries, name, per_source, log, trans)
            elif name == "amll":
                entries += _collect_amll(song, cfg, http, queries[0], per_source, log)
        except Exception as e:                          # noqa: BLE001
            log(f"    [{name}] 失败: {e}")
        time.sleep(throttle * 0.4)
    # 同源内去重（同一首歌可能被多个查询词命中）
    seen, uniq = set(), []
    for e in entries:
        key = (e.source, core.norm(getattr(e.cand, "title", "")), getattr(e.cand, "duration", 0))
        if key in seen:
            continue
        seen.add(key)
        uniq.append(e)
    # 列顺序 = 源优先级；同源内按分数降序
    uniq.sort(key=lambda x: (order.index(x.source) if x.source in order else 99, -x.score))
    for e in uniq:
        e.trans_source = trans_src
    return uniq


def _keep_ranked(ranked, per_source: int, name: str, log) -> list:
    """过滤明显无关的候选，避免确认页被垃圾占满。"""
    if not ranked:
        return []
    best = ranked[0].score
    if best < 0.45:
        log(f"    [{name}] 最佳匹配只有 {best:.2f}，跳过该源")
        return []
    floor = max(0.45, best - 0.15)
    return [c for c in ranked if c.score >= floor][:per_source]


def _tag_score(cand, song) -> object:
    best, ranked = core.pick_best([cand], song.title, song.artist, song.duration)
    return ranked[0] if ranked else cand


def _collect_am(song, cfg, http, queries, per_source, log, trans=()) -> list[LyricCandidate]:
    am = AmClient(http, cfg)
    cands = S.multi_search(lambda q: am.search(q, limit=max(6, per_source * 3)),
                           queries, min_results=6)
    if not cands:
        log("    [am] 没搜到")
        return []
    _best, ranked = core.pick_best(cands, song.title, song.artist, song.duration)
    out = []
    for cand in _keep_ranked(ranked, per_source, "am", log):
        try:
            ttml, parsed, lrc = am.fetch_lyrics(cand)
        except Exception as e:                          # noqa: BLE001
            log(f"    [am] {cand.title} 歌词失败: {e}")
            continue
        if not ttml.strip():
            log(f"    [am] {cand.title} 无歌词")
            continue
        if not parsed.lines:
            log(f"    [am] {cand.title} 无时间轴歌词，跳过")
            continue
        ok, why = am_quality(parsed, song.duration)
        if not ok:
            log(f"    [am] {cand.title} 质检未过：{why}")
            continue
        warning = ""
        lines = [l.as_core() for l in parsed.lines]
        ttml_plain = T.strip_ttml(ttml) if any(l.translation for l in parsed.lines) else ttml
        lrc_plain = ttml_to_lrc(parsed, bilingual=False)
        if trans and not any(l.translation for l in parsed.lines):
            n = T.attach(lines, trans)
            if n:
                ttml = core.build_ttml(lines, song.title, song.artist, song.album,
                                       language=parsed.lang or "")
                lrc = lrc_from_lines(lines)
                log(f"    [am] {cand.title} + 翻译 {n} 行")
        out.append(LyricCandidate(
            source="am", label="Apple Music", cand=cand, score=cand.score,
            ttml=ttml, lrc=lrc, ttml_plain=ttml_plain, lrc_plain=lrc_plain,
            lines=lines, timing=parsed.timing, warning=warning,
        ))
        log(f"    [am] {cand.title} / {parsed.timing} / {len(parsed.lines)} 行"
            + (f"  ⚠ {warning}" if warning else ""))
    return out


def line_quality(lines: list[dict], dur_ms: int) -> tuple[bool, str]:
    """行级歌词（网易云 lrc / AM Line）的质量闸门：不要求逐字 span 数。"""
    if len(lines) < 4:
        return False, f"行数太少 ({len(lines)})"
    body = [l for l in lines if not core.CREDIT.match(l["text"])]
    if len(body) < 3:
        return False, "只有制作人信息"
    chars = sum(len(l["text"]) for l in lines)
    if chars < 20:
        return False, f"字太少 ({chars})"
    joined = " ".join(l["text"] for l in lines)
    if re.search(r"纯音乐|请欣赏|没有填词|无歌词|此歌曲为没有", joined) and len(lines) <= 6:
        return False, "纯音乐/无歌词"
    prev = -1.0
    for l in lines:
        if l["start"] < prev - 0.05:
            return False, "行时间倒序"
        prev = l["start"]
    last = max(l["end"] for l in lines)
    if dur_ms and last > dur_ms / 1000.0 + 20:
        return False, f"歌词到 {last:.0f}s，音频只有 {dur_ms/1000:.0f}s"
    if dur_ms and last < dur_ms / 1000.0 * 0.35:
        return True, f"歌词只到 {last:.0f}s（音频 {dur_ms/1000:.0f}s），可能是片段"
    return True, "ok"


def lines_from_lrc(text: str, dur_ms: int = 0) -> list[dict]:
    """行级 LRC → lines（每行一个整行 syl）；同时间戳去重（保留原文行）。"""
    entries = T.parse_lrc(text)
    out: list[dict] = []
    seen = set()
    for t, txt in entries:
        key = round(t * 100)
        if key in seen:
            continue
        seen.add(key)
        out.append({"start": t, "end": t, "text": txt, "syls": []})
    for i, line in enumerate(out):
        end = out[i + 1]["start"] if i + 1 < len(out) else (
            (dur_ms / 1000.0) if dur_ms else line["start"] + 3.0)
        if end <= line["start"]:
            end = line["start"] + 2.0
        if dur_ms and end > dur_ms / 1000.0:
            end = dur_ms / 1000.0
        line["end"] = end
        line["syls"] = [{"text": line["text"], "time": int(line["start"] * 1000),
                         "duration": max(50, int((end - line["start"]) * 1000))}]
    return out


def _collect_charlyric(song, cfg, http, queries, name, per_source, log, trans=()) -> list[LyricCandidate]:
    cls = {"netease": core.Netease, "qq": core.Qq, "kugou": core.Kugou}[name]
    prov = cls(http)
    cands = S.multi_search(lambda q: prov.search(q, limit=max(6, per_source * 3)),
                           queries, min_results=6, exhaustive=(name == "qq"))
    if not cands:
        log(f"    [{name}] 没搜到")
        return []
    _best, ranked = core.pick_best(cands, song.title, song.artist, song.duration)
    kind = CHARLYRIC_KIND[name]
    out = []
    for cand in _keep_ranked(ranked, per_source, name, log):
        trans_raw = ""
        try:
            if name == "qq" and hasattr(prov, "fetch_all"):
                raw, trans_raw, _roma = prov.fetch_all(cand)
            else:
                raw = prov.fetch(cand)
        except Exception as e:                          # noqa: BLE001
            log(f"    [{name}] {cand.title} 拉取失败: {e}")
            continue
        lines: list[dict] = []
        timing = "Syllable"
        if raw:
            lines = core.parse_charlyric(raw, kind)
        if not lines and name == "netease":
            try:
                lrc_raw = prov.fetch_lrc(cand)
            except Exception as e:                  # noqa: BLE001
                log(f"    [{name}] {cand.title} 行级 LRC 失败: {e}")
                lrc_raw = ""
            if lrc_raw:
                lines = lines_from_lrc(lrc_raw, song.duration)
                timing = "Line"
        if not lines:
            continue
        if timing == "Line":
            ok, why = line_quality(lines, song.duration)
        else:
            ok, why = core.quality(lines, song.duration)
        if not ok:
            log(f"    [{name}] {cand.title} 质检未过：{why}")
            continue
        warning = ""
        if cand.score < 0.5:
            warning = "低置信（可能是别的版本/歌，请核对）"
        sim = core.lyric_text_similarity(song, lines)
        if sim is not None and sim < 0.30:
            log(f"    [{name}] {cand.title} 正文与本地 LRC 不符（相似度 {sim:.2f}）")
            continue
        local_trans = trans
        if trans_raw:
            qq_trans = T.parse_lrc(trans_raw)
            if not qq_trans:
                qq_trans = [(l["start"], l["text"])
                            for l in core.parse_charlyric(trans_raw, "qrc")]
            if qq_trans:
                local_trans = qq_trans
        ttml_plain = core.build_ttml(lines, song.title, song.artist, song.album)
        lrc_plain = lrc_from_lines(lines)
        if local_trans:
            n = T.attach(lines, local_trans)
            if n:
                log(f"    [{name}] {cand.title} + 翻译 {n} 行")
        ttml = core.build_ttml(lines, song.title, song.artist, song.album)
        out.append(LyricCandidate(
            source=name, label=SOURCE_LABELS.get(name, name), cand=cand,
            score=cand.score, ttml=ttml, lrc=lrc_from_lines(lines),
            ttml_plain=ttml_plain, lrc_plain=lrc_plain, lines=lines,
            timing=timing, warning=warning,
        ))
        log(f"    [{name}] {cand.title} / {len(lines)} 行 / {timing}"
            + (f"  ⚠ {warning}" if warning else ""))
    return out


def _collect_amll(song, cfg, http, query, per_source, log) -> list[LyricCandidate]:
    out_dir = Path(cfg["paths"].get("ttml_out") or C.TOOL_DIR)
    amll = core.Amll(http, out_dir / "reports" / "amll-cache.json")
    cands = amll.search(song.title, song.artist, limit=max(3, per_source))
    out = []
    for cand in cands[:per_source]:
        try:
            ttml = amll.fetch(cand)
        except Exception as e:                          # noqa: BLE001
            log(f"    [amll] {cand.title} 拉取失败: {e}")
            continue
        if not ttml.strip():
            continue
        parsed = parse_ttml(ttml)
        out.append(LyricCandidate(
            source="amll", label="AMLL", cand=cand, score=cand.score,
            ttml=ttml, lrc=ttml_to_lrc(parsed, bilingual=True),
            lines=[l.as_core() for l in parsed.lines],
            timing=parsed.timing or "Syllable",
        ))
        log(f"    [amll] {cand.title}")
    return out


# ------------------------------------------------------------------ writing
def _backup(path: Path, song, enabled: bool = True) -> Path | None:
    """覆盖前把旧文件复制到 tool/backups/<时间戳>/<相对路径>（不移动原文件）。"""
    if not path.exists() or not enabled:
        return None
    ts = time.strftime("%Y%m%d-%H%M%S")
    rel = Path(song.rel) if getattr(song, "rel", "") else Path(path.name)
    dst = C.TOOL_DIR / "backups" / ts / rel.with_suffix(path.suffix)
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dst)
        return dst
    except Exception:                                # noqa: BLE001
        return None


def write_lyrics(song, cfg: dict, ttml_cand: LyricCandidate | None,
                 lrc_cand: LyricCandidate | None, log=print,
                 force: bool = False, enabled: dict | None = None,
                 translate: bool = True,
                 overrides: dict | None = None,
                 decisions: dict | None = None,
                 conflict_choice: str | None = None,
                 conflict_batch: bool = False) -> list[Path]:
    """写 .ttml/.lrc。

    overrides: 确认页工作区里改过的文件本体 {"ttml": str, "lrc": str}。
    有该 key 就直接落盘（原样，不再 normalize/附加翻译）；空串表示该格式不写。
    decisions: 替换决策缓存（跨歌曲复用「本批全部」）。
    """
    beh = cfg.get("behavior") or {}
    paths = cfg.get("paths") or {}
    written: list[Path] = []
    ov = overrides or {}
    out_dir = paths.get("ttml_out") or ""

    do_ttml = bool((enabled or {}).get("ttml", beh.get("write_ttml", True)))
    do_lrc = bool((enabled or {}).get("lrc", beh.get("write_lrc", True)))

    def _text(cand, kind: str) -> str:
        if cand is None:
            return ""
        if translate:
            return getattr(cand, kind) or ""
        return getattr(cand, kind + "_plain") or getattr(cand, kind) or ""

    if "ttml" in ov:
        ttml_text = ov["ttml"]
    else:
        ttml_text = T.normalize_order(_text(ttml_cand, "ttml"))
    lrc_text = ov["lrc"] if "lrc" in ov else _text(lrc_cand, "lrc")
    edited = bool(ov)

    writes: list[tuple[str, Path, str]] = []
    if (ttml_cand or "ttml" in ov) and ttml_text.strip() and do_ttml:
        writes.append(("ttml", song.audio.with_suffix(".ttml"), ttml_text))
    if (lrc_cand or "lrc" in ov) and lrc_text.strip() and do_lrc:
        writes.append(("lrc", song.audio.with_suffix(".lrc"), lrc_text))

    from . import conflict as CF
    decisions = dict(decisions or {})
    if force:
        for kind, _p, _t in writes:
            decisions[kind] = "over"
    if conflict_choice in CF.CHOICES:
        for kind, _p, _t in writes:
            decisions.setdefault(kind, conflict_choice)
        if conflict_batch:
            decisions["_batch"] = conflict_choice
    decisions = CF.resolve(writes, song, cfg, decisions, log=log,
                           mode_override="always" if force else None)

    for kind, p, text in writes:
        choice = decisions.get(kind, "over")
        go, _bak = CF.apply_decisions(p, choice, log=log)
        if not go:
            continue
        p.write_text(text, encoding="utf-8")
        written.append(p)
        if kind == "ttml" and out_dir and song.rel:
            mirror = Path(out_dir) / Path(song.rel).with_suffix(".ttml")
            mirror.parent.mkdir(parents=True, exist_ok=True)
            mgo, _mbak = CF.apply_decisions(mirror, choice, log=log)
            if mgo:
                mirror.write_text(text, encoding="utf-8")
                written.append(mirror)

    _report(cfg, song, ttml_cand, lrc_cand, written, edited=edited)
    return written


def _report(cfg: dict, song, ttml_cand, lrc_cand, written, edited: bool = False) -> None:
    rep = (cfg.get("behavior") or {}).get("report_dir") or ""
    if not rep:
        return
    d = Path(rep)
    d.mkdir(parents=True, exist_ok=True)
    row = {
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "audio": str(song.audio),
        "title": song.title, "artist": song.artist,
        "ttml_source": ttml_cand.source if ttml_cand else "",
        "ttml_score": ttml_cand.score if ttml_cand else 0,
        "lrc_source": lrc_cand.source if lrc_cand else "",
        "lrc_score": lrc_cand.score if lrc_cand else 0,
        "edited": edited,
        "written": [str(p) for p in written],
    }
    with (d / "lyrics-tool.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
