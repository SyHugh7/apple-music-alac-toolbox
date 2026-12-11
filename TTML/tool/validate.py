"""validate.py — 检查 TTML 每个 <p> 里的 <span> 时间是否严格递增（源数据串行时会出错）

用法：
    python validate.py "D:\\Music\\TTML"          # 只报告
    python validate.py "D:\\Music\\TTML" --delete # 删掉不合格文件
"""
from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

NS = "{http://www.w3.org/ns/ttml}"


def check(path: Path) -> list[str]:
    errs: list[str] = []
    try:
        root = ET.fromstring(path.read_text(encoding="utf-8", errors="replace"))
    except Exception as e:                                   # noqa: BLE001
        return [f"XML 解析失败: {e}"]
    ps = root.findall(f".//{NS}p") or root.findall(".//p")
    spans_total = 0
    for i, p in enumerate(ps, 1):
        prev = -1.0
        try:
            pb = float(p.get("begin", "0"))
            pe = float(p.get("end", "0"))
        except ValueError:
            pb, pe = 0.0, 0.0
        spans = p.findall(f"{NS}span") or p.findall("span")
        for sp in spans:
            try:
                b = float(sp.get("begin", "0"))
            except ValueError:
                errs.append(f"L{i}: begin 非法")
                continue
            spans_total += 1
            if b < pb - 0.4:
                errs.append(f"L{i}: 字 {b:.2f}s 早于本行开始 {pb:.2f}s（时间基准错）")
                break
            if b < prev - 0.05:
                errs.append(f"L{i}: span 时间倒序 ({prev:.2f} → {b:.2f})")
                break
            prev = b
        if spans and prev > pe + 0.6:
            errs.append(f"L{i}: 最后一个字 {prev:.2f}s 超出该行结尾 {pe:.2f}s")
    if spans_total < 20:
        errs.append(f"只有 {spans_total} 个字")
    return errs


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    root = Path(sys.argv[1])
    delete = "--delete" in sys.argv
    bad = 0
    total = 0
    for p in sorted(root.rglob("*.ttml")):
        total += 1
        errs = check(p)
        if errs:
            bad += 1
            print(f"✗ {p.relative_to(root)}")
            for e in errs[:3]:
                print("     ", e)
            if delete:
                p.unlink(missing_ok=True)
                print("      → 已删除")
    print(f"\n检查 {total} 个文件，不合格 {bad} 个" + ("（已删除）" if delete and bad else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
