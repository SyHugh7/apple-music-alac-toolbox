"""checkmeta.py — 检查音频元数据 / 封面 / 文件名格式是否正确。

只报告、不修改。检查项：
  * 文件名：Windows 非法字符、保留名、结尾空格/点、超长
  * 容器：m4a/mp3/flac 能否被 mutagen 解析
  * 标签：title/artist/album 是否为空；track/disc 基本格式
  * 封面：covr/APIC/picture 是否存在；声明的 MIME 与真实图片头是否一致
    （Fixmusic 处理过 covr 头损坏的 m4a）；文件封面是否是合法图片
"""
from __future__ import annotations

import re
from pathlib import Path

AUDIO_EXTS = {".m4a", ".mp3", ".flac", ".wav", ".ogg", ".opus"}
BAD_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED = ({"CON", "PRN", "AUX", "NUL"}
            | {f"COM{i}" for i in range(1, 10)}
            | {f"LPT{i}" for i in range(1, 10)})
TAGS = (("title", "标题"), ("artist", "艺术家"), ("album", "专辑"),
        ("date", "日期"), ("track", "音轨号"), ("disc", "碟号"))


def _issue(level: str, field: str, msg: str) -> dict:
    return {"level": level, "field": field, "msg": msg}


def _img_kind(data: bytes) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if data[:2] == b"\xff\xd8":
        return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return "?"


def check_name(p: Path) -> list[dict]:
    issues: list[dict] = []
    name = p.name
    if BAD_NAME.search(name):
        issues.append(_issue("err", "filename", "文件名含 Windows 非法字符"))
    if name.rstrip() != name or p.stem.endswith(".") or p.stem.endswith(" "):
        issues.append(_issue("warn", "filename", "文件名结尾有空格或点"))
    first = p.stem.split(".")[0].strip().upper()
    if first in RESERVED:
        issues.append(_issue("err", "filename", "文件名是 Windows 保留名"))
    if len(name) > 200:
        issues.append(_issue("warn", "filename", f"文件名过长（{len(name)} 字符）"))
    return issues


def check_audio(p: Path) -> list[dict]:
    from mutagen import File as MFile

    issues: list[dict] = []
    ext = p.suffix.lower()
    if ext not in AUDIO_EXTS:
        return [_issue("warn", "container", f"不检查的扩展名：{ext}")]
    try:
        f = MFile(str(p))
    except Exception as e:                            # noqa: BLE001
        return [_issue("err", "container", f"容器解析失败：{e}")]
    if f is None:
        return [_issue("err", "container", "mutagen 无法识别该文件")]
    info = getattr(f, "info", None)
    if info is None:
        issues.append(_issue("warn", "container", "没有音频信息（可能是空文件/损坏）"))
    else:
        length = float(getattr(info, "length", 0) or 0)
        if length <= 0:
            issues.append(_issue("err", "duration", "时长读取为 0"))
        if ext == ".m4a" and float(getattr(info, "bitrate", 0) or 0) <= 0:
            issues.append(_issue("warn", "container", "码率读取为 0"))

    # 标签
    tags = getattr(f, "tags", None)
    if not tags:
        issues.append(_issue("warn", "tags", "没有标签"))
    easy = {}
    try:
        ef = MFile(str(p), easy=True)
        if ef:
            for key in ("title", "artist", "album", "date", "tracknumber", "discnumber"):
                easy[key] = ((ef.get(key) or [""])[0] or "").strip()
    except Exception:                                 # noqa: BLE001
        pass
    for key, label in TAGS:
        if not easy.get({"track": "tracknumber", "disc": "discnumber"}.get(key, key)):
            issues.append(_issue("warn", "tags", f"缺少{label}"))
    for key in ("tracknumber", "discnumber"):
        val = easy.get(key) or ""
        if val and not re.fullmatch(r"\d+(?:/\d+)?", val):
            issues.append(_issue("warn", "tags", f"{key} 格式异常：{val!r}"))

    # 封面
    covers: list[tuple[str, str, bytes]] = []          # (declared, field, data)
    if ext == ".m4a":
        from mutagen.mp4 import MP4Cover
        covr = (tags or {}).get("covr") or []
        for c in covr:
            fmt = "png" if int(getattr(c, "imageformat", 0)) == MP4Cover.FORMAT_PNG else "jpg"
            covers.append((fmt, "covr", bytes(c)))
    elif ext == ".mp3":
        for frame in (tags or {}).getall("APIC") if hasattr(tags or {}, "getall") else []:
            declared = str(getattr(frame, "mime", "") or "").split("/")[-1]
            covers.append((declared or "?", "APIC", bytes(frame.data or b"")))
    elif ext == ".flac":
        for pic in getattr(f, "pictures", []) or []:
            declared = str(getattr(pic, "mime", "") or "").split("/")[-1]
            covers.append((declared or "?", "picture", bytes(pic.data or b"")))
    if not covers:
        issues.append(_issue("warn", "cover", "没有内嵌封面"))
    for declared, field, data in covers:
        actual = _img_kind(data)
        if actual == "?":
            issues.append(_issue("err", "cover", f"{field} 数据不是可识别的图片"))
        elif declared not in ("?", actual, "jpeg"):
            issues.append(_issue(
                "err", "cover", f"{field} 声明 {declared} 但实际是 {actual}（格式头不一致）"))
        if actual != "?" and len(data) < 1024:
            issues.append(_issue("warn", "cover", f"{field} 图片太小（{len(data)} B）"))

    # 目录里的文件封面
    for name in ("cover.jpg", "cover.jpeg", "cover.png", "cover.webp"):
        q = p.with_name(name)
        if q.exists():
            data = q.read_bytes()[:16]
            kind = _img_kind(data)
            if kind == "?":
                issues.append(_issue("err", "cover", f"{name} 不是合法图片"))
            if q.stat().st_size < 1024:
                issues.append(_issue("warn", "cover", f"{name} 太小"))
    return issues


def check_file(p: Path) -> dict:
    p = Path(p)
    issues = check_name(p)
    if p.suffix.lower() in AUDIO_EXTS:
        issues += check_audio(p)
    errs = sum(1 for i in issues if i["level"] == "err")
    warns = sum(1 for i in issues if i["level"] == "warn")
    return {"file": str(p), "ok": errs == 0, "errors": errs, "warnings": warns,
            "issues": issues}


def check_many(paths) -> list[dict]:
    return [check_file(Path(p)) for p in paths]


def summarize(results: list[dict]) -> str:
    bad = [r for r in results if r["errors"] or r["warnings"]]
    lines = [f"检查 {len(results)} 个文件：{len(bad)} 个有问题"]
    for r in bad:
        name = Path(r["file"]).name
        lines.append(f"  {name}  err={r['errors']} warn={r['warnings']}")
        for i in r["issues"]:
            lines.append(f"    [{i['level']}] {i['field']}: {i['msg']}")
    return "\n".join(lines)
