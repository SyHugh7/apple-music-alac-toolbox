#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""translate_ttml.py — 给已有逐字 TTML 注入「同步翻译」（LRC 双语迁移优先，本地模型补缺）

输出格式（AMLL / Apple TTML 兼容，行级同步，不改时间轴）：
    <span ttm:role="x-translation" xml:lang="zh-Hans">译文</span>
    放在原 <p> 内所有逐字 span 之后。

来源优先级：
  1) 同名 .lrc 是双语对照（同一时间戳两行：原文 + 译文）→ 按时间 + 文本相似度一对一迁移
  2) 其余行 / 无 LRC / 单语 LRC → 本地 llama-server（默认 Qwen3-8B）批量翻译
  3) 中文歌默认跳过（不自我翻译），--include-zh 才翻

用法：
  python translate_ttml.py --root "D:\\Music" --dry-run --limit 5
  python translate_ttml.py --root "D:\\Music" --only "Koiwa,After Hours" --only-mode run
  python translate_ttml.py --root "D:\\Music"            # 全量

无第三方依赖（只用标准库），Python 3.10+。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import re
import shutil
import sys
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from xml.sax.saxutils import escape

from prompts import PROMPT_VERSION, SYSTEM as SYS_PROMPT, build_prompt

TOOL_DIR = Path(__file__).resolve().parent
CACHE_FILE = TOOL_DIR / "cache" / "translation-cache.json"
BACKUP_DIRNAME = "backups"

# ------------------------------------------------------------------ languages
KANA = re.compile(r"[\u3040-\u309f\u30a0-\u30ff]")
HANZI = re.compile(r"[\u4e00-\u9fff]")
LATIN = re.compile(r"[A-Za-z]")
CYRILLIC = re.compile(r"[\u0400-\u04ff]")
# credits 行不翻译（词/曲/编曲/制作等），原样保留
CREDITS = re.compile(
    r"^(作词|作曲|编曲|制作|出品|演唱|词|曲)\s*[:：]"
    r"|^(lyrics?|composer|composed|arranged|produced|written|music|mixed|mastered)(\s+by)?\s*[:：]",
    re.I,
)


def detect_lang(text: str) -> str:
    text = text or ""
    hira = len(KANA.findall(text))
    han = len(HANZI.findall(text))
    lat = len(LATIN.findall(text))
    cyr = len(CYRILLIC.findall(text))
    tot = hira + han + lat + cyr
    if not tot:
        return "other"
    if hira / tot > 0.05:
        return "ja"
    if lat / tot > 0.5:
        return "en"
    if han / tot > 0.5:
        return "zh"
    if cyr / tot > 0.3:
        return "ru"
    return "other"


def song_lang(lines: list["TLine"]) -> str:
    """整首歌的主语言：按逐行语言投票，再用正文占比兜底。"""
    votes: dict[str, int] = {}
    for ln in lines:
        if not ln.text:
            continue
        votes[detect_lang(ln.text)] = votes.get(detect_lang(ln.text), 0) + 1
    if votes:
        lang = max(votes, key=votes.get)
        if votes[lang] >= max(1, sum(votes.values()) * 0.4):
            return lang
    return detect_lang("".join(l.text for l in lines))


def is_skippable(text: str, meta: dict, pos: int = -1) -> bool:
    """无需翻译的行：空行、credits、开头的标题/歌手行。"""
    t = (text or "").strip()
    if not t:
        return True
    if CREDITS.search(t):
        return True
    if 0 <= pos < 4:
        tn = norm_text(t)
        title = norm_text(meta.get("title", ""))
        artist = norm_text(meta.get("artist", ""))
        if title and tn == title:
            return True
        if title and artist and title in tn and artist in tn and len(tn) <= len(title) + len(artist) + 10:
            return True
    return False


def norm_text(s: str) -> str:
    return re.sub(r"\s+", "", s or "").lower()


def sim(a: str, b: str) -> float:
    a, b = norm_text(a), norm_text(b)
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


# ------------------------------------------------------------------- TTML I/O
P_RE = re.compile(r"<p\b([^>]*)>(.*?)</p>", re.S)
SPAN_RE = re.compile(r"<span\b([^>]*)>(.*?)</span>", re.S)
TR_SPAN_RE = re.compile(r'\s*<span\b[^>]*ttm:role="x-translation"[^>]*>.*?</span>', re.S)


@dataclass
class TLine:
    idx: int
    begin: float
    end: float
    text: str
    has_tr: bool
    p_start: int
    p_end: int          # 匹配结束位置（</p> 之后）
    indent: str


def parse_time(s: str) -> float:
    s = (s or "").strip()
    if ":" in s:
        parts = s.split(":")
        if len(parts) == 2:
            return int(parts[0]) * 60 + float(parts[1])
        if len(parts) == 3:
            return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    try:
        return float(s)
    except ValueError:
        return 0.0


def parse_ttml(text: str) -> list[TLine]:
    out: list[TLine] = []
    for i, m in enumerate(P_RE.finditer(text)):
        attrs, body = m.group(1), m.group(2)
        b = re.search(r'\bbegin="([^"]*)"', attrs)
        e = re.search(r'\bend="([^"]*)"', attrs)
        parts, has_tr = [], False
        for sm in SPAN_RE.finditer(body):
            sa, inner = sm.group(1), sm.group(2)
            if "role=" in sa:
                if "x-translation" in sa:
                    has_tr = True
                continue
            parts.append(html.unescape(re.sub(r"<[^>]+>", "", inner)))
        line_start = text.rfind("\n", 0, m.start()) + 1
        indent = text[line_start:m.start()]
        if indent.strip():
            indent = "      "
        out.append(TLine(i, parse_time(b.group(1) if b else "0"), parse_time(e.group(1) if e else "0"),
                         "".join(parts).strip(), has_tr, m.start(), m.end(), indent))
    return out


def remove_translations(text: str) -> str:
    return TR_SPAN_RE.sub("", text)


def insert_translations(text: str, lines: list[TLine], trans: dict[int, str], lang: str) -> str:
    """按 offset 从后往前插入，保持原文件其余字节不动。"""
    for ln in sorted(lines, key=lambda l: l.p_start, reverse=True):
        t = (trans.get(ln.idx) or "").strip()
        if not t:
            continue
        span = (f'\n{ln.indent}  <span ttm:role="x-translation" xml:lang="{lang}">'
                f"{escape(t)}</span>")
        pos = ln.p_end - len("</p>")
        text = text[:pos] + span + text[pos:]
    return text


# -------------------------------------------------------------------- LRC side
LRC_TS = re.compile(r"^\[(\d+):(\d+)(?:[.:](\d+))?\]", re.M)


def parse_lrc(path: Path) -> list[tuple[float, str]]:
    rows: list[tuple[float, str]] = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line:
            continue
        stamps = list(re.finditer(r"\[(\d+):(\d+)(?:[.:](\d+))?\]", line))
        if not stamps:
            continue
        txt = line[stamps[-1].end():].strip()
        if not txt:
            continue
        for s in stamps:
            mm, ss, frac = int(s.group(1)), int(s.group(2)), s.group(3) or "0"
            ts = mm * 60 + ss + int(frac) / (10 ** len(frac))
            rows.append((ts, txt))
    rows.sort()
    return rows


@dataclass
class LrcPair:
    ts: float
    orig: str
    trans: str


def build_lrc_pairs(rows: list[tuple[float, str]], target_lang: str = "zh-Hans") -> list[LrcPair]:
    """把「同一时间戳多行」聚成组，挑出原文/译文对。只接受译为目标语言的行。"""
    groups: list[list[tuple[float, str]]] = []
    for ts, txt in rows:
        if groups and abs(groups[-1][0][0] - ts) <= 0.12:
            groups[-1].append((ts, txt))
        else:
            groups.append([(ts, txt)])
    target = "zh" if target_lang.startswith("zh") else target_lang
    pairs: list[LrcPair] = []
    for g in groups:
        ts = g[0][0]
        texts = [t for _, t in g]
        if len(texts) == 1:
            # 单行内可能写成「原文 / 译文」
            for sep in (" / ", "／", " // "):
                if sep in texts[0]:
                    a, b = [x.strip() for x in texts[0].split(sep, 1)]
                    if detect_lang(b) == target and detect_lang(a) != target:
                        pairs.append(LrcPair(ts, a, b))
                        break
            continue
        trans = [t for t in texts if detect_lang(t) == target]
        orig = [t for t in texts if detect_lang(t) != target]
        if trans and orig:
            pairs.append(LrcPair(ts, orig[0], trans[-1]))
    return pairs


def match_lrc(lines: list[TLine], pairs: list[LrcPair]) -> dict[int, str]:
    """一对一贪心匹配。宁可少迁，不错配：
    - 文本相似度 ≥0.9（缩写/标点差异），或
    - ≥0.82 且时间差 ≤0.6s 且两边长度接近（0.75~1.25），
    - 长度比不在 0.65~1.35 的一律不迁（LRC 只截半句 / 把下一句也包进去了）。
    """
    cands: list[tuple[float, int, int]] = []
    for i, ln in enumerate(lines):
        if is_skippable(ln.text, {}):
            continue
        tn = norm_text(ln.text)
        for j, p in enumerate(pairs):
            s = sim(ln.text, p.orig)
            if s < 0.82:
                continue
            dt = abs(ln.begin - p.ts)
            ratio = len(norm_text(p.orig)) / max(1, len(tn))
            if ratio < 0.65 or ratio > 1.35:
                continue
            if not (s >= 0.9 or (dt <= 0.6 and 0.75 <= ratio <= 1.25)):
                continue
            score = 0.75 * s + 0.25 * max(0.0, 1.0 - dt / 2.0)
            cands.append((score, i, j))
    cands.sort(reverse=True)
    used_i, used_j, out = set(), set(), {}
    for score, i, j in cands:
        if i in used_i or j in used_j:
            continue
        used_i.add(i)
        used_j.add(j)
        out[i] = pairs[j].trans
    return out


# ------------------------------------------------------------------ local model
class LocalModel:
    def __init__(self, base: str, model: str = "", timeout: int = 600):
        self.base = base.rstrip("/")
        self.model = model
        self.timeout = timeout
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._no_think = True

    def _get(self, path: str) -> dict:
        with self._opener.open(self.base + path, timeout=10) as r:
            return json.loads(r.read())

    def _post(self, payload: dict) -> dict:
        req = urllib.request.Request(
            self.base + "/v1/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with self._opener.open(req, timeout=self.timeout) as r:
            return json.loads(r.read())

    def check(self) -> tuple[bool, str]:
        try:
            h = self._get("/health")
            if h.get("status") != "ok":
                return False, f"health={h}"
            if not self.model:
                models = self._get("/v1/models").get("data") or []
                self.model = models[0]["id"] if models else "local"
            return True, self.model
        except Exception as e:                     # noqa: BLE001
            return False, f"{type(e).__name__}: {e}"

    def chat(self, system: str, user: str, max_tokens: int = 1024, temperature: float = 0.2) -> str:
        payload = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": temperature,
            "top_p": 0.9,
            "max_tokens": max_tokens,
        }
        if self._no_think:
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        try:
            resp = self._post(payload)
        except Exception as e:                     # noqa: BLE001
            if self._no_think and "400" in str(e):
                self._no_think = False
                payload.pop("chat_template_kwargs", None)
                payload["messages"][1]["content"] += "\n/no_think"
                resp = self._post(payload)
            else:
                raise
        msg = resp["choices"][0]["message"]
        return msg.get("content") or ""


def parse_json_rows(content: str) -> dict[int, str]:
    s = content.strip()
    s = re.sub(r"^```(?:json)?\s*", "", s)
    s = re.sub(r"\s*```$", "", s)
    a, b = s.find("["), s.rfind("]")
    if a < 0 or b < a:
        a, b = s.find("{"), s.rfind("}")
    if a < 0 or b < a:
        return {}
    try:
        data = json.loads(s[a:b + 1])
    except Exception:                              # noqa: BLE001
        return {}
    rows = data if isinstance(data, list) else (
        data.get("translations") or data.get("rows") or data.get("lines") or [])
    out: dict[int, str] = {}
    for r in rows:
        if isinstance(r, dict):
            i = r.get("i", r.get("index", r.get("line")))
            t = r.get("t", r.get("text", r.get("translation")))
        elif isinstance(r, (list, tuple)) and len(r) >= 2:
            i, t = r[0], r[1]
        else:
            continue
        try:
            i = int(str(i).strip())
        except ValueError:
            continue
        if isinstance(t, str) and t.strip():
            out[i] = t.strip()
    return out


def clean_translation(t: str, src: str) -> str:
    t = (t or "").strip()
    t = re.sub(r"^\d+\s*[.、)]\s*", "", t)
    t = t.strip().strip('"“”\'` ')
    t = re.sub(r"\s*\n\s*", " ", t).strip()
    if t == src.strip():
        return ""
    return t


class Translator:
    def __init__(self, model: LocalModel, lang: str, cache: dict, throttle: float = 0.0):
        self.model = model
        self.lang = lang
        self.cache = cache
        self.throttle = throttle
        self.requests = 0

    def _cache_key(self, text: str) -> str:
        h = hashlib.sha1(norm_text(text).encode("utf-8")).hexdigest()
        return f"v{PROMPT_VERSION}|{self.lang}|{h}"

    def _chat(self, prompt: str, n_rows: int, temperature: float) -> dict[int, str]:
        self.requests += 1
        max_tokens = min(4096, 160 + 90 * max(1, n_rows))
        content = self.model.chat(SYS_PROMPT, prompt, max_tokens=max_tokens, temperature=temperature)
        if self.throttle:
            time.sleep(self.throttle)
        return parse_json_rows(content)

    def translate(self, lines: list[TLine], targets: list[int], src_lang: str, meta: dict,
                  log=lambda *_: None) -> tuple[dict[int, str], list[int]]:
        """返回 (idx->译文, 失败 idx 列表)。同文本去重，命中缓存不请求。"""
        texts = [ln.text for ln in lines]
        # 1) cache / credits / 元数据行
        out: dict[int, str] = {}
        need: list[int] = []
        for i in targets:
            if is_skippable(texts[i], meta, i):
                continue
            ck = self._cache_key(texts[i])
            if ck in self.cache:
                out[i] = self.cache[ck]
            else:
                need.append(i)
        # 2) 去重：同文本只请求一次（用第一次出现的行号做 i）
        reps: dict[str, int] = {}
        for i in need:
            key = norm_text(texts[i])
            reps.setdefault(key, i)
        rep_idx = list(reps.values())
        rep_text = {i: texts[i] for i in rep_idx}
        chunk = 35
        got: dict[int, str] = {}
        for start in range(0, len(rep_idx), chunk):
            part = rep_idx[start:start + chunk]
            missing = list(part)
            for attempt, temp in enumerate((0.3, 0.15, 0.0)):
                if not missing:
                    break
                before = [texts[j] for j in range(max(0, part[0] - 2), part[0]) if texts[j].strip()]
                after = [texts[j] for j in range(part[-1] + 1, min(len(texts), part[-1] + 3)) if texts[j].strip()]
                prompt = build_prompt([texts[i] for i in missing], src_lang, meta,
                                      already={k + 1: got[i] for k, i in enumerate(part) if i in got},
                                      before=before, after=after)
                try:
                    rows = self._chat(prompt, len(missing), temp)
                except Exception as e:             # noqa: BLE001
                    log(f"    模型请求失败（{attempt + 1}/3）：{type(e).__name__}: {e}")
                    time.sleep(2 * (attempt + 1))
                    continue
                for k, i in enumerate(list(missing)):
                    t = rows.get(k + 1)            # 本批连续编号，1-based
                    if t:
                        got[i] = clean_translation(t, texts[i])
                        missing.remove(i)
            if missing:
                log(f"    逐行兜底 {len(missing)} 行")
                for i in missing:
                    before = [texts[j] for j in range(max(0, i - 2), i) if texts[j].strip()]
                    after = [texts[j] for j in range(i + 1, min(len(texts), i + 3)) if texts[j].strip()]
                    prompt = build_prompt([texts[i]], src_lang, meta, before=before, after=after)
                    try:
                        rows = self._chat(prompt, 1, 0.2)
                        t = rows.get(1)
                        if t:
                            got[i] = clean_translation(t, texts[i])
                    except Exception as e:         # noqa: BLE001
                        log(f"    行 {i + 1} 翻译失败：{type(e).__name__}")
        # 3) 映射回所有重复行 + 写缓存
        failed: list[int] = []
        for i in need:
            rep = reps[norm_text(texts[i])]
            t = got.get(rep)
            if t:
                out[i] = t
                self.cache[self._cache_key(texts[i])] = t
            else:
                failed.append(i)
        return out, failed


# --------------------------------------------------------------------- reports
def load_cache() -> dict:
    try:
        return json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    except Exception:                              # noqa: BLE001
        return {}


def save_cache(cache: dict) -> None:
    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = CACHE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=0), encoding="utf-8")
    tmp.replace(CACHE_FILE)


def read_meta(text: str) -> dict:
    def grab(tag: str) -> str:
        m = re.search(rf"<ttm:{tag}>(.*?)</ttm:{tag}>", text, re.S)
        return html.unescape(m.group(1)).strip() if m else ""
    artist = album = ""
    for m in re.finditer(r"<ttm:desc>(.*?)</ttm:desc>", text, re.S):
        d = html.unescape(m.group(1)).strip()
        if d.startswith("Artist:"):
            artist = d[len("Artist:"):].strip()
        elif d.startswith("Album:"):
            album = d[len("Album:"):].strip()
    return {"title": grab("title"), "artist": artist, "album": album}


# ------------------------------------------------------------------------ main
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="给 TTML 注入同步翻译（LRC 双语迁移；可选本地模型补缺）")
    ap.add_argument("--root", default=r"D:\Music", help="音乐根目录")
    ap.add_argument("--out", default=r"D:\Music\TTML", help="镜像输出目录（同时写入）")
    ap.add_argument("--lang", default="zh-Hans", help="目标语言（zh-Hans / en / ja）")
    ap.add_argument("--model-url", default="http://127.0.0.1:8080")
    ap.add_argument("--model", default="", help="模型名，留空自动取 /v1/models")
    ap.add_argument("--prefer", choices=["lrc", "fill", "model"], default="lrc",
                    help="lrc=只迁移双语 LRC（默认，不调模型）；fill=迁移后用模型补缺；model=全部重译")
    ap.add_argument("--include-zh", action="store_true", help="中文歌也处理（默认跳过）")
    ap.add_argument("--only", default="", help="只处理路径包含这些子串的文件（逗号分隔）")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--dry-run", action="store_true", help="只打印，不写文件")
    ap.add_argument("--force", action="store_true", help="已有翻译也重写")
    ap.add_argument("--no-mirror", action="store_true", help="不写镜像目录")
    ap.add_argument("--no-backup", action="store_true")
    ap.add_argument("--no-cache", action="store_true")
    ap.add_argument("--throttle", type=float, default=0.0)
    ap.add_argument("--report-dir", default="")
    args = ap.parse_args(argv)

    root = Path(args.root)
    out_dir = Path(args.out)
    report_dir = Path(args.report_dir) if args.report_dir else out_dir / "reports"
    if not root.exists():
        print(f"[ERROR] root 不存在：{root}")
        return 2
    ttmls = sorted(p for p in root.rglob("*.ttml"))
    rels = []
    for p in ttmls:
        rel = p.relative_to(root)
        if rel.parts and rel.parts[0].lower() == out_dir.name.lower():
            continue                               # 跳过镜像目录自身
        rels.append((p, rel))
    if args.only:
        kws = [k.strip().lower() for k in args.only.split(",") if k.strip()]
        rels = [(p, r) for p, r in rels if any(k in str(r).lower() for k in kws)]
    if args.limit:
        rels = rels[:args.limit]
    if not rels:
        print("没有匹配的 TTML 文件。")
        return 0
    print(f"目标 {len(rels)} 个 TTML | 目标语言 {args.lang} | 来源 {args.prefer} | "
          f"{'DRY-RUN' if args.dry_run else '写入'}")
    if args.lang.startswith("zh") and not args.include_zh:
        print("中文歌将被跳过（--include-zh 可强制）。")

    # 模型（仅 fill / model 模式需要）
    model = None
    tr = None
    if args.prefer != "lrc":
        model = LocalModel(args.model_url, args.model)
        ok, info = model.check() if not args.dry_run else (True, "dry-run")
        if not ok:
            print(f"[ERROR] 本地模型不可用：{info}")
            print("  启动：  C:\\Users\\Sensei\\.pi\\agent\\local-models\\qwen3-8b.bat")
            return 3
        print(f"模型：{info}")

    cache = {} if (args.no_cache or model is None) else load_cache()
    if model is not None:
        tr = Translator(model, args.lang, cache, args.throttle)
    ts_name = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup_dir = TOOL_DIR / BACKUP_DIRNAME / ts_name
    rows_report: list[dict] = []
    stats = {"files": 0, "written": 0, "skipped": 0, "lines": 0, "migrated": 0,
             "modeled": 0, "failed": 0, "requests": 0}
    t_all = time.time()

    for n, (path, rel) in enumerate(rels, 1):
        t0 = time.time()
        text = path.read_text(encoding="utf-8", errors="replace")
        if args.force and "x-translation" in text:
            text = remove_translations(text)
        lines = parse_ttml(text)
        meta = read_meta(text)
        meta["lang"] = args.lang
        tag = f"[{n}/{len(rels)}] {rel}"
        row = {"file": str(rel), "lang": "", "lines": len(lines), "translated": 0,
               "migrated": 0, "modeled": 0, "failed": 0, "status": "", "note": "",
               "secs": 0.0}
        stats["files"] += 1

        if not lines:
            row["status"] = "skip"
            row["note"] = "没有 <p> 行"
            print(f"{tag}  skip（无行）")
            rows_report.append(row)
            continue
        if all(l.has_tr for l in lines if l.text):
            row["status"] = "skip"
            row["note"] = "已有翻译"
            print(f"{tag}  skip（已有翻译）")
            rows_report.append(row)
            continue
        lang = song_lang(lines)
        row["lang"] = lang
        if lang == "zh" and args.lang.startswith("zh") and not args.include_zh:
            row["status"] = "skip"
            row["note"] = "中文歌"
            print(f"{tag}  skip（中文歌）")
            rows_report.append(row)
            continue
        src_lang = "other" if lang == "zh" else lang
        translatable = [l.idx for l in lines
                        if not l.has_tr and not is_skippable(l.text, meta, l.idx)]
        stats["lines"] += len(translatable)
        if not translatable:
            row["status"] = "skip"
            row["note"] = "无可翻译行"
            rows_report.append(row)
            continue

        # 1) LRC 双语迁移
        migrated: dict[int, str] = {}
        if args.prefer in ("lrc", "fill"):
            lrc_path = path.with_suffix(".lrc")
            if lrc_path.exists():
                try:
                    pairs = build_lrc_pairs(parse_lrc(lrc_path), args.lang)
                    if pairs:
                        migrated = {i: t for i, t in match_lrc(lines, pairs).items()
                                    if i in translatable}
                except Exception as e:             # noqa: BLE001
                    row["note"] = f"LRC 解析失败：{e}"
                    print(f"{tag}  LRC 解析失败：{e}")
        row["migrated"] = len(migrated)
        row["note"] = f"LRC {len(migrated)}/{len(translatable)}"

        # 2) 模型补缺 / 全译（lrc 模式完全不调模型）
        if args.prefer == "lrc":
            to_model = []
        elif args.prefer == "model":
            to_model = list(translatable)
        else:
            to_model = [i for i in translatable if i not in migrated]
        modeled: dict[int, str] = {}
        failed: list[int] = []
        if to_model and tr is not None:
            print(f"{tag}  {lang} 行{len(lines)} 迁移{len(migrated)} 模型{len(to_model)}"
                  + ("" if args.dry_run else " ..."), flush=True)
            modeled, failed = tr.translate(lines, to_model, src_lang, meta, log=print)
        elif args.prefer == "lrc" and migrated:
            print(f"{tag}  {lang} 迁移 {len(migrated)}/{len(translatable)}"
                  + ("" if args.dry_run else " ..."), flush=True)
        trans = {**migrated, **modeled}
        trans = {i: t for i, t in trans.items() if t.strip()}
        row.update(translated=len(trans), modeled=len(modeled), failed=len(failed))
        stats["migrated"] += len(migrated)
        stats["modeled"] += len(modeled)
        stats["failed"] += len(failed)

        if args.dry_run:
            row["status"] = "dry"
            for i in translatable[:8]:
                print(f"    {lines[i].text}  =>  {trans.get(i, '<未译>')}")
            if len(translatable) > 8:
                print(f"    ... 共 {len(translatable)} 行")
            rows_report.append(row)
            continue

        if not trans:
            row["status"] = "fail"
            print(f"{tag}  无译文，跳过")
            rows_report.append(row)
            continue

        new_text = insert_translations(text, lines, trans, args.lang)
        # XML 校验
        ok_xml, msg = True, ""
        try:
            import xml.etree.ElementTree as ET
            ET.fromstring(new_text)
        except Exception as e:                     # noqa: BLE001
            ok_xml, msg = False, str(e)
        if not ok_xml:
            row["status"] = "fail"
            row["note"] = f"XML 校验失败：{msg}"
            print(f"{tag}  XML 校验失败，不写入：{msg}")
            rows_report.append(row)
            continue

        if not args.no_backup:
            dst = backup_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, dst)
        path.write_text(new_text, encoding="utf-8", newline="\n")
        if not args.no_mirror:
            mpath = out_dir / rel
            if mpath.exists() or mpath.parent.exists():
                mpath.parent.mkdir(parents=True, exist_ok=True)
                mpath.write_text(new_text, encoding="utf-8", newline="\n")
        stats["written"] += 1
        row["status"] = "ok" if not failed else "partial"
        row["secs"] = round(time.time() - t0, 1)
        print(f"{tag}  ✔ 写入 {len(trans)} 行（迁移 {len(migrated)} / 模型 {len(modeled)}"
              + (f" / 失败 {len(failed)}" if failed else "") + f"），{row['secs']}s")
        rows_report.append(row)

    if model is not None and not args.no_cache and not args.dry_run:
        save_cache(cache)
    stats["requests"] = tr.requests if tr is not None else 0

    # 报告
    report_dir.mkdir(parents=True, exist_ok=True)
    suffix = "dryrun" if args.dry_run else "translate"
    csv_path = report_dir / f"{suffix}-{ts_name}.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows_report[0].keys()) if rows_report else
                           ["file", "lang", "lines", "translated", "migrated", "modeled",
                            "failed", "status", "note", "secs"])
        w.writeheader()
        w.writerows(rows_report)

    dt = time.time() - t_all
    print("\n" + "=" * 60)
    print(f"文件 {stats['files']}（写入 {stats['written']}） 行 {stats['lines']} | "
          f"LRC 迁移 {stats['migrated']} / 模型 {stats['modeled']} / 失败 {stats['failed']}")
    print(f"模型请求 {stats['requests']} 次，用时 {dt / 60:.1f} 分钟")
    print(f"报告：{csv_path}")
    if not args.dry_run and not args.no_backup and backup_dir.exists():
        print(f"备份：{backup_dir}")
    if stats["failed"]:
        print("失败行：")
        for r in rows_report:
            if r["failed"]:
                print(f"  {r['file']}（{r['failed']} 行）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
