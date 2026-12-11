"""conflict.py — 写盘前的旧文件冲突：检测、统一 .bak 编号、替换决策。

规则（手稿）：
  * 保存时已有同名的 .lrc / .ttml / 内嵌封面 / cover.jpg|png → 弹出替换窗口
    （一个窗口内按文件分页），三选一：不替换 / 覆盖 / 替换 + .bak。
  * .bak 编号：x.bak → x.bak1 → x.bak2 → x.bak3 …
  * config：behavior.overwrite = ask | always | never（默认 ask）

决策缓存 decisions：
  {"lrc": "skip|over|backup", "ttml": ..., "cover": ...,
   "_batch": "skip|over|backup"}   # 「本批全部使用此选择」
"""
from __future__ import annotations

from pathlib import Path

CHOICES = ("skip", "over", "backup")
LABELS = {"skip": "不替换", "over": "覆盖", "backup": "替换 + .bak"}


def backup_path(p: Path) -> Path:
    """x.lrc → x.lrc.bak → x.lrc.bak1 → x.lrc.bak2 …"""
    p = Path(p)
    base = p.with_name(p.name + ".bak")
    if not base.exists():
        return base
    i = 1
    while True:
        cand = p.with_name(f"{p.name}.bak{i}")
        if not cand.exists():
            return cand
        i += 1


def backup_file(p: Path) -> Path | None:
    p = Path(p)
    if not p.exists():
        return None
    dst = backup_path(p)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(p.read_bytes())
    return dst


def mode(cfg: dict) -> str:
    return str(((cfg or {}).get("behavior") or {}).get("overwrite") or "ask").lower()


def _read_text(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except Exception:                                # noqa: BLE001
        return ""


def _item(key: str, label: str, path: Path, new: str, **extra) -> dict:
    item = {"key": key, "label": label, "path": str(path),
            "old": _read_text(path), "new": new}
    item.update(extra)
    return item


def ask(items: list[dict], song, cfg: dict, header: str = "") -> dict:
    """拉起替换窗口；返回 choices（含 _batch 标记）。取消 = 全部不替换。"""
    from . import job as J

    job = {"kind": "replace", "song": J.song_info(song), "items": items,
           "header": header}
    result = J.run_confirm(job, cfg)
    if result.get("action") != "accept":
        return {"_batch": "skip"}
    choices = dict(result.get("choices") or {})
    if result.get("batch"):
        first = next((v for v in choices.values() if v in CHOICES), "skip")
        choices["_batch"] = first
    return choices


def resolve(writes: list[tuple[str, Path, str]], song, cfg: dict,
            decisions: dict | None = None, log=print,
            mode_override: str | None = None) -> dict:
    """writes: [(kind, path, new_text)]；返回更新后的 decisions。"""
    decisions = dict(decisions or {})
    conflicts = [(k, p, text) for k, p, text in writes if p.exists()]
    if not conflicts:
        return decisions

    m = (mode_override or mode(cfg))
    if m == "never":
        for k, _p, _t in conflicts:
            decisions.setdefault(k, "skip")
        return decisions
    if m == "always":
        for k, _p, _t in conflicts:
            decisions.setdefault(k, "over")
        return decisions
    if decisions.get("_batch") in CHOICES:
        for k, _p, _t in conflicts:
            decisions.setdefault(k, decisions["_batch"])
        return decisions

    pending = [(k, p, text) for k, p, text in conflicts if k not in decisions]
    if not pending:
        return decisions
    labels = {"lrc": "LRC 文件", "ttml": "TTML 文件", "cover": "封面"}
    items = [_item(k, labels.get(k, k.upper()), p, text) for k, p, text in pending]
    if len(items) == 1:
        log(f"    已有 {Path(items[0]['path']).name}，等待选择…")
    else:
        log(f"    已有 {len(items)} 个旧文件，等待选择…")
    got = ask(items, song, cfg, header="保存前确认：这些文件会被替换")
    decisions.update(got)
    for k, _p, _t in pending:
        decisions.setdefault(k, decisions.get("_batch") or "skip")
    return decisions


def apply_decisions(path: Path, choice: str, log=print) -> tuple[bool, Path | None]:
    """按决策处理一个已有文件；返回 (是否继续写, 备份路径)。"""
    if not path.exists():
        return True, None
    if choice == "skip":
        log(f"    已有 {path.name}，按选择不替换")
        return False, None
    if choice == "backup":
        bak = backup_file(path)
        if bak:
            log(f"    旧文件备份 → {bak.name}")
        return True, bak
    return True, None
