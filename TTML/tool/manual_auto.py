# -*- coding: utf-8 -*-
"""manual_auto.py — 为「半拉子」TTML 的缺失行，从双语 LRC 找候选译文（人工复核用）

用法：
  python manual_auto.py propose      → manual/auto.json + manual/review.txt
  python manual_auto.py apply        → 合并 auto.json 与 fix.json 后写入（备份/镜像/校验）
  python manual_auto.py apply --dry-run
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
from translate_ttml import (parse_ttml, parse_lrc, build_lrc_pairs, is_skippable,
                            read_meta, song_lang, sim, norm_text, insert_translations)

ROOT = Path(r"D:\Music")
OUT = Path(r"D:\Music\TTML")
MANUAL = Path(r"D:\Music\TTML\tool\manual")


def scan():
    out = []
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
            lrc = p.with_suffix(".lrc")
            if not lrc.exists():
                continue
            pairs = build_lrc_pairs(parse_lrc(lrc), "zh-Hans")
            out.append((p, rel, text, lines, meta, todo, pairs))
    return out


def score(ln, p):
    s = sim(ln.text, p.orig)
    dt = abs(ln.begin - p.ts)
    ratio = len(norm_text(p.orig)) / max(1, len(norm_text(ln.text)))
    return s, dt, ratio


def propose():
    MANUAL.mkdir(parents=True, exist_ok=True)
    files = scan()
    auto, review = {}, []
    n_auto = n_manual = 0
    for p, rel, text, lines, meta, todo, pairs in files:
        lang = song_lang(lines)
        review.append(f"\n{'=' * 78}\n### {rel}  [{lang}]  {meta.get('title', '')}")
        amap = {}
        for l in todo:
            cands = []
            for pr in pairs:
                s, dt, ratio = score(l, pr)
                cands.append((s, -dt, ratio, pr))
            cands.sort(reverse=True)
            best = cands[0] if cands else None
            decision, tr = "MANUAL", ""
            if best:
                s, ndt, ratio, pr = best
                dt = -ndt
                if s >= 0.75 and 0.6 <= ratio <= 1.6:
                    decision, tr = "AUTO", pr.trans
                else:
                    # 文本对不上（常见：LRC 把两句合并、或版本不同）→ 按时间落点取
                    near = min(pairs, key=lambda q: abs(q.ts - l.begin)) if pairs else None
                    if near and abs(near.ts - l.begin) <= 2.5:
                        decision, tr = "NEAR", near.trans
            if tr:
                amap[str(l.idx)] = tr
                n_auto += 1
            else:
                n_manual += 1
            if decision == "AUTO":
                continue
            review.append(f"[{l.idx}] {decision:6s} {l.text[:66]}")
            if True:
                near = sorted(pairs, key=lambda pr: abs(pr.ts - l.begin))[:3]
                review.append("      -- 按时间最近")
                for pr in near:
                    dist = abs(pr.ts - l.begin)
                    review.append(f"      dt={dist:5.1f} | {pr.orig[:46]}")
                    review.append(f"                     => {pr.trans[:56]}")
                if best:
                    s, ndt, ratio, pr = best
                    review.append(f"      -- 文本最像 sim={s:.2f} r={ratio:.2f}")
                    review.append(f"      {pr.orig[:46]}")
                    review.append(f"      => {pr.trans[:56]}")
        if amap:
            auto[str(rel)] = amap
    (MANUAL / "auto.json").write_text(json.dumps(auto, ensure_ascii=False, indent=1), encoding="utf-8")
    (MANUAL / "review.txt").write_text("\n".join(review), encoding="utf-8")
    print(f"{len(files)} 首 | 自动候选 {n_auto} 行 | 需人工 {n_manual} 行")
    print(f"→ {MANUAL / 'review.txt'}")


def apply(dry_run=False):
    auto_p = MANUAL / "auto.json"
    fix_p = MANUAL / "fix.json"
    data = json.loads(auto_p.read_text(encoding="utf-8")) if auto_p.exists() else {}
    if fix_p.exists():
        fix = json.loads(fix_p.read_text(encoding="utf-8"))
        for rel, m in fix.items():
            d = data.setdefault(rel, {})
            for k, v in m.items():
                if v is None:
                    d.pop(k, None)          # null = 撤销该行的自动候选
                else:
                    d[k] = v
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = Path(r"D:\Music\TTML\tool\backups") / f"manual-{ts}"
    ok = bad = 0
    for rel, mapping in data.items():
        if not mapping:
            continue
        path = ROOT / rel
        text = path.read_text(encoding="utf-8")
        lines = parse_ttml(text)
        by_idx = {l.idx: l for l in lines}
        trans = {}
        for k, v in mapping.items():
            v = (v or "").strip()
            if not v:
                continue
            i = int(k)
            if i not in by_idx or not by_idx[i].text:
                print(f"  !! {rel}: idx {i} 不存在")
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
            print(f"  !! {rel}: XML 失败 {e}")
            bad += 1
            continue
        if dry_run:
            print(f"  {rel}: +{len(trans)}")
            ok += len(trans)
            continue
        dst = backup / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dst)
        path.write_text(new, encoding="utf-8", newline="\n")
        mpath = OUT / rel
        if mpath.parent.exists():
            mpath.write_text(new, encoding="utf-8", newline="\n")
        print(f"  {rel}: +{len(trans)}")
        ok += len(trans)
    print(f"\n合计 {ok} 行" + ("（dry-run）" if dry_run else f"，备份 {backup}"))
    if bad:
        print(f"异常 {bad} 处")


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "propose":
        propose()
    elif len(sys.argv) >= 2 and sys.argv[1] == "apply":
        apply("--dry-run" in sys.argv)
    else:
        print(__doc__)
