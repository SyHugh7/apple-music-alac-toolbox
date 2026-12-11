"""restore_names.py — 把「被翻译成英文」的歌名/艺术家还原成原语言原名

背景：Apple Music 抓下来的 m4a 元数据里 title/artist 常是罗马音或英文（如
`Koiwa Omoino Mama / HITOMITOI`），实际原名为 `恋は思いのまま / 一十三十一`。
本脚本用网易云 / QQ / 酷狗 的搜索接口猜原名，然后：
  1) 改写音频标签（title / artist / album）
  2) 可选：把音频文件按原名重命名（保留 `01. ` 这类序号前缀），并同步重命名 .lrc / .ttml
  3) 每一步都留备份：<音频>.namerestore.json（含旧标签/旧路径），可 --restore 一键回滚

用法：
    python restore_names.py "D:\\music"                 # 只预览（不写任何文件）
    python restore_names.py "D:\\music" --apply-tags     # 只改标签
    python restore_names.py "D:\\music" --apply-tags --rename-files   # 标签 + 改文件名（含 .lrc/.ttml）
    python restore_names.py "D:\\music" --restore        # 用备份回滚
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import lyrics_core as core  # noqa: E402

BACKUP_SUFFIX = ".namerestore.json"
TOOL_BACKUP = Path(__file__).resolve().parent / "renames.json"
CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\u0400-\u04ff]")
TRACK_PREFIX = re.compile(r"^(\d{1,3})\s*[.\-–_)]\s*")
BAD_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def looks_native(s: str) -> bool:
    """是否已经是原语言（含 CJK / 假名 / 西里尔）"""
    return bool(CJK.search(s or ""))


def sanitize(name: str) -> str:
    return BAD_CHARS.sub("_", name).strip().rstrip(".")


@dataclass
class Proposal:
    song: core.Song
    new_title: str = ""
    new_artist: str = ""
    new_album: str = ""
    source: str = ""
    score: float = 0.0
    reason: str = ""

    @property
    def changed(self) -> bool:
        return bool(self.new_title or self.new_artist or self.new_album)

    @property
    def label(self) -> str:
        return f"{self.song.title}  →  {self.new_title or self.song.title}"


def propose(song: core.Song, http: core.Http, providers, min_score: float = 0.55) -> Proposal:
    p = Proposal(song=song)
    if not song.audio.exists():
        p.reason = "音频不存在"
        return p
    # 有手动关键词（aliases.json）时优先用它，罗马音搜不到原名时这是唯一可靠路径
    alias = core.load_aliases().get(str(song.audio), "")
    queries = [q for q in [alias, f"{song.title} {song.artist}".strip(), song.title] if q]
    cands: list[core.Candidate] = []
    for name, cls in providers.items():
        try:
            for q in queries[:2 if alias else 3]:
                cands += cls(http).search(q, 6)
                if any(looks_native(c.title) for c in cands):
                    break
        except Exception as e:                                   # noqa: BLE001
            p.reason = f"{name} 搜索失败: {e}"
    if not cands:
        p.reason = p.reason or "没搜到候选"
        return p
    score_title = alias or song.title
    best, ranked = core.pick_best(cands, score_title, "" if alias else song.artist, song.duration)
    if not best:
        p.reason = "没能评分"
        return p
    p.score = best.score
    if best.score < min_score:
        p.reason = f"匹配分低 ({best.score:.2f})"
        return p
    if not looks_native(best.title):
        p.reason = "候选标题也不是原语言"
        return p
    if core.norm(best.title) == core.norm(song.title):
        p.reason = "标题一致"
        return p
    p.new_title = best.title.strip()
    native_artist = next((a for a in best.artists if looks_native(a)), "")
    if native_artist and core.norm(native_artist) != core.norm(song.artist):
        p.new_artist = native_artist.strip()
    p.source = best.source
    p.reason = "ok"
    return p


def audio_tags(audio: Path) -> dict:
    try:
        from mutagen import File as MFile
        f = MFile(str(audio), easy=True)
        if not f:
            return {}
        g = lambda k: ((f.get(k) or [""])[0] or "")             # noqa: E731
        return {"title": g("title"), "artist": g("artist"), "album": g("album")}
    except Exception:
        return {}


def sidecar_paths(audio: Path) -> list[Path]:
    out = []
    for suf in (".lrc", ".ttml", ".lrc.bak", ".lrc.txt", ".txt"):
        q = audio.with_suffix(suf)
        if q.exists():
            out.append(q)
    return out


def target_name(song: core.Song, prop: Proposal) -> Path:
    stem = song.audio.stem
    m = TRACK_PREFIX.match(stem)
    prefix = m.group(1) + ". " if m else ""
    return song.audio.with_name(prefix + sanitize(prop.new_title or song.title) + song.audio.suffix)


def write_backup(song: core.Song, old_tags: dict, new_tags: dict, old_path: Path, new_path: Path | None) -> None:
    data = {"old_tags": old_tags, "new_tags": new_tags,
            "old_path": str(old_path), "new_path": str(new_path) if new_path else "",
            "at": __import__("datetime").datetime.now().isoformat(timespec="seconds")}
    (song.audio.parent / (song.audio.name + BACKUP_SUFFIX)).write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        allb = json.loads(TOOL_BACKUP.read_text(encoding="utf-8")) if TOOL_BACKUP.exists() else {}
    except Exception:
        allb = {}
    allb[(new_path or old_path).__str__()] = data
    TOOL_BACKUP.write_text(json.dumps(allb, ensure_ascii=False, indent=2), encoding="utf-8")


def apply_tags(song: core.Song, prop: Proposal) -> str:
    from mutagen import File as MFile
    f = MFile(str(song.audio), easy=True)
    if not f:
        return "无法读取标签"
    if prop.new_title:
        f["title"] = [prop.new_title]
    if prop.new_artist:
        f["artist"] = [prop.new_artist]
    if prop.new_album:
        f["album"] = [prop.new_album]
    f.save()
    return "标签已改"


def rename_all(song: core.Song, prop: Proposal) -> tuple[bool, str]:
    dst = target_name(song, prop)
    if dst == song.audio:
        return True, "文件名无需改"
    if dst.exists():
        return False, f"目标已存在：{dst.name}"
    pairs = [(song.audio, dst)]
    for sc in sidecar_paths(song.audio):
        pairs.append((sc, dst.with_suffix(sc.suffix if sc.suffix != ".txt" else ".lrc.txt")))
    for src, to in pairs:
        if to.exists() and to != src:
            return False, f"目标已存在：{to.name}"
    backup_src = song.audio.parent / (song.audio.name + BACKUP_SUFFIX)
    for src, to in pairs:
        src.rename(to)
    if backup_src.exists():
        backup_src.rename(dst.parent / (dst.name + BACKUP_SUFFIX))
    return True, f"已改名为 {dst.name}"


def restore(root: Path, log=print) -> int:
    n = 0
    for bak in sorted(Path(root).rglob("*" + BACKUP_SUFFIX)):
        try:
            data = json.loads(bak.read_text(encoding="utf-8"))
        except Exception:
            continue
        cur = bak.parent / bak.name[: -len(BACKUP_SUFFIX)]
        old_path = Path(data["old_path"])
        new_path = Path(data["new_path"]) if data.get("new_path") else None
        if not cur.exists() and new_path and new_path.exists():
            cur = new_path
        # 1) 文件改回旧名
        if cur != old_path and cur.exists():
            if old_path.exists():
                log(f"[skip] 旧名已被占用: {old_path}")
            else:
                moved = [cur]
                for suf in (".lrc", ".ttml"):
                    q = cur.with_suffix(suf)
                    if q.exists():
                        moved.append(q)
                cur.rename(old_path)
                for q in moved[1:]:
                    q.rename(old_path.with_suffix(q.suffix))
                log(f"[rename] {cur.name} → {old_path.name}")
        # 2) 标签改回
        target = old_path if old_path.exists() else cur
        try:
            from mutagen import File as MFile
            f = MFile(str(target), easy=True)
            if f and data.get("old_tags"):
                for k, v in data["old_tags"].items():
                    if v:
                        f[k] = [v]
                f.save()
                log(f"[tags] 还原标签: {target.name}")
        except Exception as e:                                   # noqa: BLE001
            log(f"[warn] 标签还原失败 {target}: {e}")
        bak.unlink(missing_ok=True)
        n += 1
    log(f"回滚完成，处理 {n} 个")
    return n


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("--apply-tags", action="store_true")
    ap.add_argument("--rename-files", action="store_true")
    ap.add_argument("--restore", action="store_true")
    ap.add_argument("--proxy", default="")
    ap.add_argument("--min-score", type=float, default=0.55)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--only", default="", help="只处理标题包含该关键词的")
    args = ap.parse_args()

    root = Path(args.root)
    if args.restore:
        restore(root)
        return 0

    songs = core.scan(root)
    if args.only:
        songs = [s for s in songs if args.only.lower() in s.title.lower()]
    http = core.Http(proxy=args.proxy, retries=2, timeout=15)
    providers = {"netease": core.Netease, "qq": core.Qq, "kugou": core.Kugou}

    rows = []
    for i, s in enumerate(songs, 1):
        print(f"[{i}/{len(songs)}] {s.artist} - {s.title}", flush=True)
        p = propose(s, http, providers, args.min_score)
        if not p.changed:
            print(f"    - 跳过：{p.reason}", flush=True)
            continue
        dst = target_name(s, p)
        print(f"    + 原名：{p.new_title} / {p.new_artist or s.artist}  [{p.source} {p.score:.2f}]"
              f"{'  文件→' + dst.name if dst != s.audio else ''}", flush=True)
        rows.append((s, p, dst))
        if args.apply_tags:
            old = audio_tags(s.audio)
            print("      " + apply_tags(s, p), flush=True)
            new = audio_tags(s.audio)
            will_rename = args.rename_files
            write_backup(s, old, new, s.audio, dst if will_rename else None)
            if will_rename:
                ok, msg = rename_all(s, p)
                print("      " + msg, flush=True)
        if args.limit and len(rows) >= args.limit:
            break

    print(f"\n共 {len(rows)} 首可还原" + ("" if args.apply_tags else "（预览模式，未写任何文件）"))
    if rows:
        rep = Path(__file__).resolve().parent / "reports"
        rep.mkdir(exist_ok=True)
        out = rep / f"rename-preview-{__import__('datetime').datetime.now():%Y%m%d-%H%M%S}.csv"
        import csv
        with out.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["现标题", "新标题", "现艺术家", "新艺术家", "来源", "分数", "新文件名", "路径"])
            for s, p, dst in rows:
                w.writerow([s.title, p.new_title, s.artist, p.new_artist, p.source, f"{p.score:.2f}", dst.name, s.audio])
        print("清单一览 →", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
