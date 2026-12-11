# -*- coding: utf-8 -*-
"""apply_json.py — 按 {相对路径: {idx: 译文}} 写入/替换 TTML 译文

用法：python apply_json.py FILE.json [--dry-run]
- 已有 x-translation 的行：替换内容（用于修正）
- 没有的：新增
- 自动备份、同步镜像、XML 校验
"""
import json
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

sys.path.insert(0, r"D:\Music\TTML\tool")
from translate_ttml import parse_ttml, insert_translations

ROOT = Path(r"D:\Music")
OUT = Path(r"D:\Music\TTML")
TR_RE = re.compile(r'(<span\b[^>]*ttm:role="x-translation"[^>]*>)(.*?)(</span>)', re.S)


def apply(path_json: str, dry: bool = False):
    data = json.loads(Path(path_json).read_text(encoding="utf-8"))
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = Path(r"D:\Music\TTML\tool\backups") / f"apply-{ts}"
    added = replaced = bad = 0
    for rel, mapping in data.items():
        if not mapping:
            continue
        path = ROOT / rel
        if not path.exists():
            print(f"  !! 不存在 {rel}")
            bad += 1
            continue
        text = path.read_text(encoding="utf-8")
        lines = parse_ttml(text)
        has = {l.idx: l.has_tr for l in lines}
        by_idx = {l.idx: l for l in lines}
        add, rep = {}, {}
        for k, v in mapping.items():
            v = (v or "").strip()
            if not v:
                continue
            i = int(k)
            if i not in by_idx:
                print(f"  !! {rel}: idx {i} 不存在")
                bad += 1
                continue
            (rep if has[i] else add)[i] = v
        # 1) 替换已有（按 p 块倒序处理）
        todo = sorted(rep.items(), key=lambda kv: by_idx[kv[0]].p_start, reverse=True)
        for i, v in todo:
            ln = by_idx[i]
            block = text[ln.p_start:ln.p_end]
            new_block, n = TR_RE.subn(lambda m: m.group(1) + escape(v) + m.group(3), block)
            if n:
                text = text[:ln.p_start] + new_block + text[ln.p_end:]
                replaced += 1
        # 2) 新增（重新解析，offset 已变）
        if add:
            lines2 = parse_ttml(text)
            text = insert_translations(text, lines2, add, "zh-Hans")
            added += len(add)
        if not add and not rep:
            continue
        try:
            import xml.etree.ElementTree as ET
            ET.fromstring(text)
        except Exception as e:                     # noqa: BLE001
            print(f"  !! {rel}: XML 失败 {e}")
            bad += 1
            continue
        if dry:
            print(f"  {rel}: +{len(add)} ~{len(rep)}")
            continue
        dst = backup / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dst)
        path.write_text(text, encoding="utf-8", newline="\n")
        mp = OUT / rel
        if mp.parent.exists():
            mp.write_text(text, encoding="utf-8", newline="\n")
        print(f"  {rel}: +{len(add)} ~{len(rep)}")
    print(f"\n新增 {added} 行，替换 {replaced} 行" + (f"，异常 {bad}" if bad else "")
          + ("（dry-run）" if dry else f"，备份 {backup}"))


if __name__ == "__main__":
    apply(sys.argv[1], "--dry-run" in sys.argv)
