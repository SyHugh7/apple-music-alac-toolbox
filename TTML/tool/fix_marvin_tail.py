# -*- coding: utf-8 -*-
"""修 マーヴィンかけて 的结尾：源 KRC 把最后一行拖到 334s（一字 10 秒），
按用户权威 LRC 的结尾时间轴重建：截断最后一句 + 补 3 行（按字均分）。"""
import re
import shutil
from datetime import datetime
from pathlib import Path

P = Path(r"D:\Music\Apple Music ALAC\ALAC\UWANOSORA\マーヴィンかけて\マーヴィンかけて.ttml")
MIRROR = Path(r"D:\Music\TTML") / P.relative_to(r"D:\Music")

s = P.read_text(encoding="utf-8")


def ts(v):
    return f"{max(0.0, v):.3f}"


def p_block(idx, begin, end, text, trans, indent="      "):
    chars = [c for c in text]
    total = max(1e-3, end - begin)
    # 权重：汉字/假名 1.0，空格 0.3
    w = [0.3 if c == " " else 1.0 for c in chars]
    unit = total / sum(w)
    out = [f'{indent}<p begin="{ts(begin)}" end="{ts(end)}" lrc:key="L{idx}" ttm:agent="v1">']
    t = begin
    for c, ww in zip(chars, w):
        e = t + unit * ww
        out.append(f'{indent}  <span begin="{ts(t)}" end="{ts(e)}">{c}</span>')
        t = e
    out.append(f'{indent}  <span ttm:role="x-translation" xml:lang="zh-Hans">{trans}</span>')
    out.append(f"{indent}</p>")
    return "\n".join(out)


# 定位 L37（原来的最后一行，时间被拉到 334）
m = re.search(r'      <p begin="214\.176"[^>]*lrc:key="L37"[^>]*>.*?</p>', s, re.S)
assert m, "L37 not found"

new_head = p_block(37, 214.176, 218.60, "こんな夜なら明けなくていい", "若是这样的夜 不用天亮也好")
tail = "\n".join([
    p_block(38, 235.870, 240.000, "真夜中の交差点", "深夜的十字路口"),
    p_block(39, 240.000, 249.300, "運命の 出会いだねー", "真是命运的相遇呢"),
    p_block(40, 249.300, 258.600, "運命の 出会いだねー", "真是命运的相遇呢"),
])
s = s[:m.start()] + new_head + "\n" + tail + s[m.end():]

# 校验
import xml.etree.ElementTree as ET
ET.fromstring(s)

backup = Path(r"D:\Music\TTML\tool\backups") / f"marvin-fix-{datetime.now():%Y%m%d-%H%M%S}"
backup.mkdir(parents=True, exist_ok=True)
shutil.copy2(P, backup / P.name)
P.write_text(s, encoding="utf-8", newline="\n")
MIRROR.write_text(s, encoding="utf-8", newline="\n")
print("fixed", P.name, "-> mirror", MIRROR)
print(s[-1500:])
