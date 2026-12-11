"""cli.py — musiclib 命令行入口。

示例：
    python -m musiclib.cli lyrics --file "D:\\Music\\...\\song.m4a"
    python -m musiclib.cli lyrics --file song.m4a --no-confirm
    python -m musiclib.cli post   --file song.m4a --am-id 123456
    python -m musiclib.cli am-search "贝加尔湖畔 李健"
    python -m musiclib.cli am-lyrics 905188255
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import lyrics_core as core

from . import config as C
from . import job as J
from .am import AmClient, parse_ttml, ttml_to_lrc
from .lyrics import collect, make_http, source_order, write_lyrics
from . import actions
from . import cover as COV
from . import meta as META


def _utf8():
    # 控制台（start.bat 里 chcp 936）沿用系统编码，只把 ✓/⚠ 之类替换掉；
    # 重定向到文件/管道时才强制 UTF-8。
    for s in (sys.stdout, sys.stderr):
        if s is None:
            continue
        try:
            if s.isatty():
                s.reconfigure(errors="replace")
            else:
                s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:                              # noqa: BLE001
            pass


def song_from_file(path: str | Path, cfg: dict) -> core.Song:
    audio = Path(path).resolve()
    if not audio.exists():
        raise FileNotFoundError(audio)
    tags = core.read_tags(audio)
    rel = ""
    for root in (cfg.get("paths") or {}).get("music_roots") or []:
        try:
            rel = str(audio.relative_to(Path(root)))
            break
        except ValueError:
            continue
    return core.Song(
        audio=audio,
        lrc=audio.with_suffix(".lrc") if audio.with_suffix(".lrc").exists() else None,
        ttml=audio.with_suffix(".ttml") if audio.with_suffix(".ttml").exists() else None,
        title=tags.get("title") or core.clean_title(audio.stem),
        artist=tags.get("artist") or "",
        album=tags.get("album") or audio.parent.name,
        duration=tags.get("duration") or 0,
        rel=rel,
    )


def _pick_default(entries, cfg: dict, kind: str):
    for src in source_order(cfg, kind):
        same = [e for e in entries if e.source == src and getattr(e, kind).strip()]
        if same:
            return same[0]
    for e in entries:
        if getattr(e, kind).strip():
            return e
    return None


def _print_entries(entries) -> None:
    for e in entries:
        flag = "⚠ " + e.warning if e.warning else ""
        print(f"  [{e.source}] {e.summary}  {flag}")


def cmd_lyrics(args, cfg: dict) -> int:
    song = song_from_file(args.file, cfg)
    print(f"{song.title} — {song.artist}  ({song.duration / 1000:.0f}s)")
    http = make_http(cfg)
    entries = collect(song, cfg, http=http, sources=args.sources.split(",") if args.sources else None,
                      per_source=args.per_source, log=print)
    if not entries:
        print("没有拿到任何候选。")
        return 2
    _print_entries(entries)

    if args.json:
        job = J.build_lyrics_job(song, entries, cfg)
        print(json.dumps(job, ensure_ascii=False, indent=2))
        return 0

    job = J.build_lyrics_job(song, entries, cfg)
    if args.no_confirm:
        result = {"action": "accept", "picks": job.get("defaults") or {}, "lazy": True}
    else:
        result = J.run_confirm(job, cfg)
    if result.get("action") != "accept":
        print(f"取消：{result.get('action')} {result.get('error', '')}")
        return 1

    ttml_entry, lrc_entry = J.select_entries(entries, result)
    if args.json:
        pass
    flags = result.get("write") or {}
    cf = result.get("conflict") or {}
    written = write_lyrics(song, cfg, ttml_entry, lrc_entry, log=print,
                           force=bool(getattr(args, "force", False)),
                           enabled=flags or None,
                           translate=bool(flags.get("translate", True)),
                           overrides=result.get("edited"),
                           conflict_choice=cf.get("choice"),
                           conflict_batch=bool(cf.get("batch")))
    print("已写入：")
    for p in written:
        print("  " + str(p))
    also = result.get("also") or {}
    if also.get("cover"):
        actions.apply_cover(song, cfg, http, log=print, no_confirm=args.no_confirm)
    if also.get("meta"):
        actions.apply_meta(song, cfg, log=print, no_confirm=args.no_confirm)
    return 0


def cmd_post(args, cfg: dict) -> int:
    """下载完成后的交互钩子：歌词 → 元数据。"""
    song = song_from_file(args.file, cfg)
    http = make_http(cfg)
    meta_done = False
    print()
    print("=" * 56)
    print(f"已下载：{song.audio}")
    print("=" * 56)

    # 1) 歌词
    ans = _ask_yes("下载歌词？", default=True)
    if ans:
        entries = collect(song, cfg, http=http,
                          sources=args.sources.split(",") if args.sources else None,
                          log=print)
        if not entries:
            print("没拿到歌词候选。")
        else:
            _print_entries(entries)
            job = J.build_lyrics_job(song, entries, cfg)
            result = J.run_confirm(job, cfg) if not args.no_confirm else {
                "action": "accept", "picks": job.get("defaults") or {}, "lazy": True}
            if result.get("action") == "accept":
                ttml_entry, lrc_entry = J.select_entries(entries, result)
                flags = result.get("write") or {}
                cf = result.get("conflict") or {}
                written = write_lyrics(song, cfg, ttml_entry, lrc_entry, log=print,
                                       force=True, enabled=flags or None,
                                       translate=bool(flags.get("translate", True)),
                                       overrides=result.get("edited"),
                                       conflict_choice=cf.get("choice"),
                                       conflict_batch=bool(cf.get("batch")))
                print("歌词已写入：")
                for p in written:
                    print("  " + str(p))
                also = result.get("also") or {}
                if also.get("cover"):
                    actions.apply_cover(song, cfg, http, log=print,
                                        no_confirm=args.no_confirm)
                if also.get("meta"):
                    actions.apply_meta(song, cfg, log=print,
                                       no_confirm=args.no_confirm, rename=args.rename)
                    meta_done = True
            else:
                print("已跳过歌词。")
    else:
        print("跳过歌词。")

    # 2) 元数据还原（确认页勾了“同时还原”就不再问）
    if not meta_done and _ask_yes("元数据还原？", default=True):
        try:
            from .meta import restore_interactive
            restore_interactive(song, cfg, log=print, rename=args.rename,
                                no_confirm=args.no_confirm)
        except ImportError:
            print("元数据还原模块尚未接入（P5 阶段实现）。")

    return 0


def _ask_yes(prompt: str, default: bool = True) -> bool:
    suffix = "[Y/n]" if default else "[y/N]"
    try:
        ans = input(f"{prompt} {suffix} ").strip().lower()
    except EOFError:
        return default
    if not ans:
        return default
    return ans in ("y", "yes", "是", "好", "1")


def cmd_cover(args, cfg: dict) -> int:
    song = song_from_file(args.file, cfg)
    http = make_http(cfg)
    entries = COV.find_covers(song, cfg, http, log=print)
    if not entries:
        print("没找到封面。")
        return 2
    for e in entries:
        print(f"  [{e.source}] {e.summary}  {e.warning}")
    columns = COV.build_cover_columns(entries)
    if args.no_confirm:
        picks = COV.best_cover_pick(columns, entries)
    else:
        job = J.build_cover_job(song, columns, cfg)
        result = J.run_confirm(job, cfg)
        if result.get("action") != "accept":
            print("已跳过。")
            return 1
        picks = (result.get("picks") or {}).get("cover") or {}
    ok, msg = COV.apply_cover_pick(song, columns, picks, cfg, http, log=print)
    print(msg)
    return 0 if ok else 3


def cmd_meta(args, cfg: dict) -> int:
    song = song_from_file(args.file, cfg)
    http = make_http(cfg)
    hits = META.collect_meta(song, cfg, http, log=print)
    if not hits:
        print("没找到元数据候选。")
        return 2
    fields = META.build_fields(song, hits, cfg)
    for f in fields:
        print(f"  {f['label']}: {f['current'] or '(空)'}  ←  {len(f['candidates'])} 个候选")
    if args.no_confirm:
        picked = {}
        for f in fields:
            c = next((c for c in f["candidates"] if c.get("checked")), None)
            if c:
                picked[f["key"]] = {"source": c["source"], "value": c["value"]}
    else:
        job = J.build_meta_job(song, fields, cfg)
        result = J.run_confirm(job, cfg)
        if result.get("action") != "accept":
            print("已跳过。")
            return 1
        picked = result.get("fields") or {}
    if not picked:
        print("没有勾选字段。")
        return 1
    for m in META.apply_fields(song, picked, cfg, rename=args.rename, log=print):
        print("  " + m)
    return 0


def cmd_check(args, cfg: dict) -> int:
    from . import checkmeta as CM

    paths = []
    if args.file:
        paths.append(Path(args.file))
    if args.dir:
        root = Path(args.dir)
        if root.exists():
            paths += [p for p in root.rglob("*")
                      if p.is_file() and p.suffix.lower() in CM.AUDIO_EXTS]
    if not paths:
        print("没有要检查的文件（用 --file 或 --dir）")
        return 2
    results = CM.check_many(paths)
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        print(CM.summarize(results))
    return 0 if all(r["ok"] for r in results) else 1


def cmd_fix_ttml(args, cfg: dict) -> int:
    from .translate import normalize_order
    root = Path(args.root)
    apply = bool(args.apply)
    changed = 0
    for p in sorted(root.rglob("*.ttml")):
        try:
            t = p.read_text(encoding="utf-8", errors="replace")
        except Exception:                          # noqa: BLE001
            continue
        n = normalize_order(t)
        if n == t:
            continue
        changed += 1
        print(("FIX " if apply else "WILL FIX ") + str(p))
        if apply:
            from . import config as C
            ts = time.strftime("%Y%m%d-%H%M%S")
            dst = C.TOOL_DIR / "backups" / ts / "ttml_order" / p.relative_to(root)
            dst.parent.mkdir(parents=True, exist_ok=True)
            import shutil
            shutil.copy2(p, dst)
            p.write_text(n, encoding="utf-8")
    print(f"完成：{changed} 个文件" + ("已修复" if apply else "（--apply 才写入）"))
    return 0


def cmd_am_search(args, cfg: dict) -> int:
    am = AmClient(make_http(cfg), cfg)
    for c in am.search(args.term, limit=args.limit):
        print(c.label)
    return 0


def cmd_am_lyrics(args, cfg: dict) -> int:
    am = AmClient(make_http(cfg), cfg)
    ttml = am.lyrics_ttml(args.song_id)
    parsed = parse_ttml(ttml)
    print(f"timing={parsed.timing} lines={len(parsed.lines)} "
          f"syllables={sum(len(l.syls) for l in parsed.lines)}")
    print(ttml_to_lrc(parsed)[:800])
    if args.out:
        Path(args.out).write_text(ttml, encoding="utf-8")
        print("->", args.out)
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="musiclib")
    ap.add_argument("--config", default="", help="config.yaml 路径")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("lyrics", help="抓取/写入歌词")
    p.add_argument("--file", required=True)
    p.add_argument("--no-confirm", action="store_true", help="不拉确认页，直接按优先级取第一")
    p.add_argument("--json", action="store_true", help="只输出 job JSON，不写盘")
    p.add_argument("--sources", default="")
    p.add_argument("--per-source", type=int, default=3)
    p.add_argument("--force", action="store_true", help="覆盖已有 .lrc/.ttml")
    p.set_defaults(func=cmd_lyrics)

    p = sub.add_parser("post", help="下载完成后的交互（歌词 + 元数据）")
    p.add_argument("--file", required=True)
    p.add_argument("--am-id", default="")
    p.add_argument("--sources", default="")
    p.add_argument("--no-confirm", action="store_true")
    p.add_argument("--rename", action="store_true")
    p.set_defaults(func=cmd_post)

    p = sub.add_parser("cover", help="封面补全")
    p.add_argument("--file", required=True)
    p.add_argument("--no-confirm", action="store_true")
    p.set_defaults(func=cmd_cover)

    p = sub.add_parser("meta", help="元数据还原")
    p.add_argument("--file", required=True)
    p.add_argument("--no-confirm", action="store_true")
    p.add_argument("--rename", action="store_true")
    p.set_defaults(func=cmd_meta)

    p = sub.add_parser("check", help="检查元数据/封面/文件名格式（只报告，不改）")
    p.add_argument("--file", default="")
    p.add_argument("--dir", default="")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("fix-ttml", help="修正 TTML 里 translation span 的顺序")
    p.add_argument("--root", default=r"D:\Music")
    p.add_argument("--apply", action="store_true", help="实际写入（默认只预览）")
    p.set_defaults(func=cmd_fix_ttml)

    p = sub.add_parser("am-search")
    p.add_argument("term")
    p.add_argument("--limit", type=int, default=8)
    p.set_defaults(func=cmd_am_search)

    p = sub.add_parser("am-lyrics")
    p.add_argument("song_id")
    p.add_argument("--out", default="")
    p.set_defaults(func=cmd_am_lyrics)

    return ap


def main(argv: list[str] | None = None) -> int:
    _utf8()
    args = build_parser().parse_args(argv)
    cfg = C.load(args.config or None)
    return args.func(args, cfg)


if __name__ == "__main__":
    sys.exit(main())
