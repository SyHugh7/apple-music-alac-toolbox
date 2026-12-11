# -*- coding: utf-8 -*-
"""sync_phone.py — 把本地 TTML 同步到手机 /sdcard/music（adb）

匹配策略：
  1) 手机存在同相对路径的音频 → 推到同目录
  2) 否则按文件名 stem 匹配手机音频（可能多份：AAC/ALAC）→ 推到所有匹配目录
  3) 找不到音频 → 跳过并列出

用法：
  python sync_phone.py --dry-run
  python sync_phone.py
  python sync_phone.py --include-lrc     # 同时推 .lrc
"""
import posixpath
import subprocess
import sys
from pathlib import Path

ROOT = Path(r"D:\Music")
MIRROR = ROOT / "TTML"
PHONE = "/sdcard/music"
AUDIO_EXT = (".m4a", ".flac", ".mp3", ".wav", ".ogg", ".opus", ".aac")


def adb(*args, timeout=120):
    r = subprocess.run(["adb", *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "").strip())
    return r.stdout


def phone_audio() -> dict[str, list[str]]:
    """stem(lower) -> [phone dir, ...]"""
    out = adb("shell", "find /sdcard/music -type f \\( "
              + " -o ".join(f"-name '*{e}'" for e in AUDIO_EXT) + " \\)")
    m: dict[str, list[str]] = {}
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        d, name = posixpath.split(line)
        m.setdefault(posixpath.splitext(name)[0].lower(), []).append(d)
    return m


def main(dry: bool, include_lrc: bool) -> int:
    try:
        adb("get-state")
    except Exception as e:                         # noqa: BLE001
        print(f"[ERROR] adb 不可用：{e}")
        return 2
    audio = phone_audio()
    print(f"手机音频 {sum(len(v) for v in audio.values())} 个 / {len(audio)} 个 stem")
    files = []
    for p in sorted(ROOT.rglob("*.ttml")):
        rel = p.relative_to(ROOT)
        if rel.parts and rel.parts[0].lower() == MIRROR.name.lower():
            continue
        files.append(p)
    if include_lrc:
        files += [p for p in sorted(ROOT.rglob("*.lrc"))
                  if p.relative_to(ROOT).parts[0].lower() != MIRROR.name.lower()]
    print(f"本地待同步 {len(files)} 个")

    # 本地同名 stem 出现多次时，禁止按 stem 猜测，避免把 A 歌的歌词推到 B 歌目录
    stem_count: dict[str, int] = {}
    for f in files:
        stem_count[f.stem.lower()] = stem_count.get(f.stem.lower(), 0) + 1

    pushed = skipped = failed = 0
    for p in files:
        rel = p.relative_to(ROOT)
        stem = p.stem.lower()
        targets: list[str] = []
        # 1) 相对路径同构
        cand = posixpath.join(PHONE, rel.parent.as_posix())
        if cand in audio.get(stem, []):
            targets = [cand]
        if not targets and stem_count.get(stem, 0) == 1:
            # 2) 本地唯一时才按 stem 匹配（可能有 AAC/ALAC 多份）
            targets = sorted(set(audio.get(stem, [])))
        if not targets:
            print(f"  [skip] 手机上找不到音频：{rel}")
            skipped += 1
            continue
        for d in targets:
            remote = posixpath.join(d, p.name)
            if dry:
                print(f"  [dry] {rel} -> {remote}")
                continue
            try:
                adb("shell", f"mkdir -p '{d}'")
                r = subprocess.run(["adb", "push", str(p), remote], capture_output=True,
                                   text=True, encoding="utf-8", errors="replace", timeout=120)
                if r.returncode != 0:
                    raise RuntimeError((r.stderr or r.stdout).strip())
                pushed += 1
                print(f"  ✔ {rel} -> {remote}")
            except Exception as e:                 # noqa: BLE001
                print(f"  !! {rel} -> {remote}: {e}")
                failed += 1
    print(f"\n推送 {pushed}，跳过 {skipped}，失败 {failed}" + ("（dry-run）" if dry else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main("--dry-run" in sys.argv, "--include-lrc" in sys.argv))
