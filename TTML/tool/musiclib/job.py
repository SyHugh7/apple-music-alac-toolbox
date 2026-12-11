"""job.py — 跨进程「确认页」协议。

CLI/Go hook 把候选整理成 job.json，拉起 confirm_gui.py（独立进程、可单独启动），
用户在 GUI 里选源/勾字段，结果写 result.json 返回。

这样确认页既能被主 GUI 内嵌调用，也能在 cmd / start.bat 里单独拉起。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from . import config as C

CONFIRM_SCRIPT = C.TOOL_DIR / "confirm_gui.py"


# ------------------------------------------------------------------ builders
def song_info(song) -> dict:
    return {
        "audio": str(song.audio),
        "title": song.title,
        "artist": song.artist,
        "album": getattr(song, "album", ""),
        "duration_ms": getattr(song, "duration", 0),
    }


def build_lyrics_job(song, entries, cfg: dict) -> dict:
    """entries: list[musiclib.lyrics.LyricCandidate]（已按优先级排序）"""
    columns: list[dict] = []
    by_source: dict[str, dict] = {}
    for e in entries:
        col = by_source.get(e.source)
        if col is None:
            col = {"source": e.source, "label": e.label, "candidates": []}
            by_source[e.source] = col
            columns.append(col)
        col["candidates"].append(e.as_job_candidate())

    def _default(kind: str, prefer: str = "") -> dict:
        order = (cfg.get("sources") or {}).get(kind) or []
        pool = []
        for src in order:
            col = by_source.get(src)
            if not col:
                continue
            for i, c in enumerate(col["candidates"]):
                if c.get("has_" + kind) and not c.get("warning"):
                    pool.append((src, i, float(c.get("score") or 0),
                                 c.get("timing", "")))
        if pool:
            # TTML 优先逐字（Syllable）；只有全是行级时才按分数/优先级
            target = pool
            if kind == "ttml":
                syl = [p for p in pool if p[3] and p[3] != "Line"]
                if syl:
                    target = syl
            best = max(p[2] for p in target)
            # 先尝试与 TTML 同源（双歌词通常希望同一版本），分数接近才用
            if prefer:
                # .lrc 默认跟随 .ttml 的源（同一版本/同一翻译），用户仍可在确认页改
                same = [p for p in pool if p[0] == prefer]
                if same:
                    return {"source": same[0][0], "index": same[0][1]}
            # 尊重优先级：靠前的源只要分数接近最高就用它；差太多才换到高分源
            for src, i, score, _timing in target:
                if score >= best - 0.08:
                    return {"source": src, "index": i}
            return {"source": target[0][0], "index": target[0][1]}
        # 没有非 warning 候选时退回旧逻辑（有格式就拿）
        for src in order:
            col = by_source.get(src)
            if not col:
                continue
            for i, c in enumerate(col["candidates"]):
                if c.get("has_" + kind):
                    return {"source": src, "index": i}
        for col in columns:
            for i, c in enumerate(col["candidates"]):
                if c.get("has_" + kind):
                    return {"source": col["source"], "index": i}
        return {"source": "", "index": 0}

    beh = cfg.get("behavior") or {}
    return {
        "kind": "lyrics",
        "song": song_info(song),
        "columns": columns,
        "write_defaults": {"ttml": bool(beh.get("write_ttml", True)),
                           "lrc": bool(beh.get("write_lrc", True)),
                           "translate": bool(beh.get("write_translate", True))},
        "translate_source": next((getattr(e, "trans_source", "") or ""
                                  for e in entries if getattr(e, "trans_source", "")), ""),
        "conflicts": [k for k, suf in (("ttml", ".ttml"), ("lrc", ".lrc"))
                      if Path(song.audio).with_suffix(suf).exists()],
        "defaults": (lambda td: {"ttml": td,
                                 "lrc": _default("lrc", prefer=td.get("source", ""))})(_default("ttml")),
        "lazy": (cfg.get("behavior") or {}).get("lazy", "first"),
        "lazy_min_score": float((cfg.get("behavior") or {}).get("lazy_min_score") or 0.62),
    }


def build_cover_job(song, columns: list[dict], cfg: dict | None = None) -> dict:
    """columns: cover.build_cover_columns() 的结果"""
    cfg = cfg or C.load()
    beh = cfg.get("behavior") or {}
    best = None
    best_score = -1.0
    for col in columns:
        for i, c in enumerate(col.get("candidates") or []):
            score = float(c.get("score") or 0)
            if score > best_score:
                best_score = score
                best = {"source": col.get("source", ""), "index": i}
    has_cover = False
    try:
        from . import cover as COV
        has_cover = bool(COV.has_cover(Path(song.audio)))
    except Exception:                                # noqa: BLE001
        pass
    return {
        "kind": "cover",
        "song": song_info(song),
        "columns": columns,
        "has_cover": has_cover,
        "defaults": {"cover": best or {}},
        "lazy": beh.get("lazy", "first"),
        "lazy_min_score": float(beh.get("lazy_min_score") or 0.62),
    }


def build_meta_job(song, fields: list[dict], cfg: dict | None = None) -> dict:
    """fields: [{key,label,current,candidates:[{source,value,score,checked}]}]"""
    return {
        "kind": "meta",
        "song": song_info(song),
        "fields": fields,
    }


# ------------------------------------------------------------------ running
def _python_exe(cfg: dict) -> str:
    """优先用配置里的 python；GUI 子进程用 GUI 版以免多一个黑框。"""
    p = (cfg.get("paths") or {}).get("python") or ""
    exe = Path(p)
    if exe.exists():
        gui = exe.with_name("pythonw.exe")
        return str(gui if gui.exists() else exe)
    return sys.executable


def run_confirm(job: dict, cfg: dict, timeout: int | None = None) -> dict:
    """拉起独立确认页，返回 result dict；失败/取消返回 {'action':'skip'}。"""
    if not CONFIRM_SCRIPT.exists():
        return {"action": "skip", "error": f"确认页脚本不存在：{CONFIRM_SCRIPT}"}
    timeout = timeout or int((cfg.get("behavior") or {}).get("confirm_timeout") or 600)
    tmp = Path(tempfile.mkdtemp(prefix="amdl-confirm-"))
    job_path = tmp / "job.json"
    out_path = tmp / "result.json"
    err_path = tmp / "error.log"
    job_path.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")

    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = str(C.TOOL_DIR) + os.pathsep + env.get("PYTHONPATH", "")

    cmd = [_python_exe(cfg), str(CONFIRM_SCRIPT), "--job", str(job_path),
           "--out", str(out_path)]
    flags = 0
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        with err_path.open("w", encoding="utf-8") as err:
            proc = subprocess.run(cmd, cwd=str(C.TOOL_DIR), env=env,
                                  stdout=subprocess.PIPE, stderr=err,
                                  timeout=timeout, creationflags=flags)
        if out_path.exists():
            return json.loads(out_path.read_text(encoding="utf-8"))
        error = err_path.read_text(encoding="utf-8", errors="replace")[-2000:]
        return {"action": "skip", "error": error or f"确认页退出码 {proc.returncode}"}
    except subprocess.TimeoutExpired:
        return {"action": "skip", "error": "确认页超时"}
    except Exception as e:                                # noqa: BLE001
        return {"action": "skip", "error": str(e)}
    finally:
        # 保留现场 10 分钟便于排查；不主动 rmtree（Windows GUI 可能仍占用）
        pass


def select_entries(entries, result: dict) -> tuple[object | None, object | None]:
    """把 result.picks（source/index）映射回 (ttml_entry, lrc_entry)。"""
    picks = result.get("picks") or {}

    def _find(kind: str):
        pick = picks.get(kind) or {}
        src, idx = pick.get("source"), pick.get("index", 0)
        same = [e for e in entries if e.source == src]
        if same and 0 <= int(idx) < len(same):
            return same[int(idx)]
        return None

    return _find("ttml"), _find("lrc")
