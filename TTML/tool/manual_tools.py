# -*- coding: utf-8 -*-
"""manual_tools.py — 人工补齐缺口（给"半拉子"TTML 补缺失行）

用法：
  python manual_tools.py export            → 导出 tool/manual/missing.txt + template.json
  python manual_tools.py apply FILE.json   → 应用我手写的译文（{relpath: {idx: 译文}}）
  python manual_tools.py apply FILE.json --dry-run
"""
import glob
import json
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, r"D:\Music\TTML\tool")
from translate_ttml import (parse_ttml, is_skippable, read_meta, song_lang,
                            insert_translations, remove_translations)

ROOT = Path(r"D:\Music")
OUT = Path(r"D:\Music\TTML")
MANUAL = Path(r"D:\Music\TTML\tool\manual")


def scan():
    files = []
    for p in sorted(ROOT.rglob("*.ttml")):
        rel = p.relative_to(ROOT)
        if rel.parts and rel.parts[0].lower() == "ttml":
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        lines = parse_ttml(text)
        meta = read_meta(text)
        done = sum(1 for l in lines if l.has_tr)
        todo = [l for l in lines if l.text and not l.has_tr and not is_skippable(l.text, meta, l.idx)]
        if done > 0 and todo:
            files.append((p, rel, text, lines, meta, todo))
    return files


def export():
    MANUAL.mkdir(parents=True, exist_ok=True)
    files = scan()
    template = {}
    out = []
    total = 0
    for p, rel, text, lines, meta, todo in files:
        lang = song_lang(lines)
        out.append(f"\n{'=' * 78}\n### {rel}  [{lang}]  {meta.get('title', '')} - {meta.get('artist', '')}")
        # 已有译文参考（最多 8 条）
        refs = [l for l in lines if l.has_tr][:8]
        if refs:
            out.append("-- 已译参考（LRC 人工，风格保持相近）")
            for l in refs:
                m = re.search(r'<span[^>]*x-translation[^>]*>(.*?)</span>', text[l.p_start:l.p_end], re.S)
                out.append(f"   {l.text[:60]}  =>  {m.group(1) if m else ''}")
        out.append("-- 待补：行号(0-based) | 原文（括注前后各 1 行上下文）")
        todo_idx = {l.idx for l in todo}
        for l in lines:
            if not l.text:
                continue
            if l.idx in todo_idx:
                out.append(f"  [{l.idx}] * {l.text}")
            elif (l.idx - 1) in todo_idx or (l.idx + 1) in todo_idx:
                tag = "  译" if l.has_tr else "   "
                m = re.search(r'<span[^>]*x-translation[^>]*>(.*?)</span>', text[l.p_start:l.p_end], re.S)
                out.append(f"  [{l.idx}] {tag} {l.text[:60]}"
                           + (f"  =>  {m.group(1)}" if m else ""))
        template[str(rel)] = {str(l.idx): "" for l in todo}
        total += len(todo)
    (MANUAL / "missing.txt").write_text("\n".join(out), encoding="utf-8")
    (MANUAL / "template.json").write_text(
        json.dumps(template, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"导出 {len(files)} 首，{total} 行 → {MANUAL / 'missing.txt'}")


def apply(filled_path: str, dry_run: bool = False):
    data = json.loads(Path(filled_path).read_text(encoding="utf-8"))
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = Path(r"D:\Music\TTML\tool\backups") / f"manual-{ts}"
    ok = bad = 0
    report = []
    for rel, mapping in data.items():
        if not mapping:
            continue
        path = ROOT / rel
        text = path.read_text(encoding="utf-8")
        lines = parse_ttml(text)
        by_idx = {l.idx: l for l in lines}
        trans = {}
        for k, v in mapping.items():
            i = int(k)
            v = (v or "").strip()
            if not v:
                continue
            if i not in by_idx or not by_idx[i].text:
                report.append(f"  !! {rel}: idx {i} 不存在或为空")
                bad += 1
                continue
            if by_idx[i].has_tr:
                continue
            trans[i] = v
        if not trans:
            continue
        new = insert_translations(text, lines, trans, "zh-Hans")
        try:
            import xml.etree.ElementTree as ET
            ET.fromstring(new)
        except Exception as e:                     # noqa: BLE001
            report.append(f"  !! {rel}: XML 失败 {e}")
            bad += 1
            continue
        if dry_run:
            report.append(f"  {rel}: +{len(trans)} 行（dry-run）")
            ok += len(trans)
            continue
        dst = backup / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dst)
        path.write_text(new, encoding="utf-8", newline="\n")
        mpath = OUT / rel
        if mpath.parent.exists():
            mpath.write_text(new, encoding="utf-8", newline="\n")
        report.append(f"  {rel}: +{len(trans)} 行")
        ok += len(trans)
    print("\n".join(report))
    print(f"\n合计 {ok} 行" + ("（dry-run）" if dry_run else f"，备份 {backup}"))
    if bad:
        print(f"异常 {bad} 处")


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "export":
        export()
    elif len(sys.argv) >= 3 and sys.argv[1] == "apply":
        apply(sys.argv[2], "--dry-run" in sys.argv)
    else:
        print(__doc__)
