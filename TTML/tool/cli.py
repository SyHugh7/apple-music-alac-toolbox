"""cli.py — 命令行批量抓取（GUI 之外的备用入口）

示例：
    python cli.py "D:\\music"                        # 扫描并抓取所有缺 TTML 的
    python cli.py "D:\\music" --limit 5 --force       # 试跑 5 首并覆盖已有
    python cli.py "D:\\music" --out "D:\\Music\\TTML" # 额外聚合到 TTML 目录
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import lyrics_core as core  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("--out", default=r"D:\Music\TTML")
    ap.add_argument("--no-next-to-song", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--min-score", type=float, default=0.62)
    ap.add_argument("--throttle", type=float, default=1.2)
    ap.add_argument("--proxy", default="")
    ap.add_argument("--sources", default="netease,kugou")
    ap.add_argument("--ignore-score", action="store_true", help="忽略匹配分，低置信度也强行下载")
    ap.add_argument("--ignore-quality", action="store_true", help="跳过质量闸门（时长/时间轴异常也写入）")
    ap.add_argument("--estimate", action="store_true", help="没有逐字源时，用本地 LRC 行时间估算逐字")
    args = ap.parse_args()

    root = Path(args.root)
    out = Path(args.out) if args.out else None
    songs = core.scan(root, out)
    todo = [s for s in songs if args.force or not (s.ttml and s.ttml.exists())]
    if args.limit:
        todo = todo[: args.limit]
    print(f"扫描到 {len(songs)} 首，待处理 {len(todo)} 首\n", flush=True)

    opt = core.Options(out_dirs=[out] if out else [], skip_existing=not args.force,
                       min_score=args.min_score, throttle=args.throttle,
                       proxy=args.proxy, sources=tuple(args.sources.split(",")),
                       write_next_to_song=not args.no_next_to_song,
                       ignore_score=args.ignore_score, ignore_quality=args.ignore_quality,
                       estimate=args.estimate)
    http = core.Http(proxy=args.proxy)
    ok = 0
    for i, song in enumerate(todo, 1):
        print(f"[{i}/{len(todo)}] {song.artist} - {song.title}  ({song.duration/1000:.0f}s)", flush=True)
        status, detail = core.process(song, opt, http, log=lambda m: print("   " + m, flush=True))
        print(f"   -> {status}: {detail}\n", flush=True)
        if status == "written":
            ok += 1
    print(f"完成：成功 {ok} / {len(todo)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
