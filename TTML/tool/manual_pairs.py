# -*- coding: utf-8 -*-
"""manual_pairs.py — 输出「缺失行 + 该首完整双语 LRC」，供人工拆分/搬运。"""
import sys
from pathlib import Path

sys.path.insert(0, r"D:\Music\TTML\tool")
from manual_auto import scan
from translate_ttml import song_lang

out = []
for p, rel, text, lines, meta, todo, pairs in scan():
    out.append(f"\n{'=' * 78}\n### {rel}  [{song_lang(lines)}]  {meta.get('title', '')}")
    out.append("-- TTML 缺行（idx | 秒 | 原文）")
    for l in todo:
        out.append(f"[{l.idx}] {l.begin:7.2f} | {l.text}")
    out.append("-- LRC 双语（秒 | 原文 => 译文）")
    for pr in pairs:
        out.append(f"  {pr.ts:7.2f} | {pr.orig}  =>  {pr.trans}")
Path(r"D:\Music\TTML\tool\manual\pairs.txt").write_text("\n".join(out), encoding="utf-8")
print("lines", len(out))
