"""actions.py — 把“补封面 / 还原元数据”包装成可复用的单首动作。

确认页的 also（同时补封面/还原元数据）、CLI 和主 GUI 的行为勾选共用。
"""
from __future__ import annotations

from . import cover as COV
from . import job as J
from . import meta as META


def apply_cover(song, cfg: dict, http=None, log=print,
                no_confirm: bool = False,
                also_file: bool | None = None,
                entries=None) -> tuple[bool, str]:
    if entries is None:
        entries = COV.find_covers(song, cfg, http, log=log)
    if not entries:
        msg = "没找到封面"
        log("    " + msg)
        return False, msg
    columns = COV.build_cover_columns(entries)
    if no_confirm:
        picks = COV.best_cover_pick(columns, entries)
    else:
        job = J.build_cover_job(song, columns, cfg)
        result = J.run_confirm(job, cfg)
        if result.get("action") != "accept":
            return False, "已跳过封面"
        picks = (result.get("picks") or {}).get("cover") or {}
    ok, msg = COV.apply_cover_pick(song, columns, picks, cfg, http,
                                   also_file=also_file, log=log)
    log("    " + msg)
    return ok, msg


def apply_meta_fields(song, cfg: dict, fields: list[dict], log=print,
                      no_confirm: bool = False, rename: bool = False) -> int:
    """已经预取好 fields：只弹确认页/应用，不再检索。"""
    if not fields:
        log("    没有元数据候选")
        return 2
    if no_confirm:
        picked = {}
        for f in fields:
            cand = next((c for c in f.get("candidates") or [] if c.get("checked")), None)
            if cand:
                picked[f["key"]] = {"source": cand["source"], "value": cand["value"]}
    else:
        job = J.build_meta_job(song, fields, cfg)
        result = J.run_confirm(job, cfg)
        if result.get("action") != "accept":
            return 1
        picked = result.get("fields") or {}
    if not picked:
        log("    没有勾选字段")
        return 1
    for line in META.apply_fields(song, picked, cfg, rename=rename, log=log):
        log("    " + line)
    return 0


def apply_meta(song, cfg: dict, log=print, no_confirm: bool = False,
               rename: bool = False, fields=None) -> int:
    if fields is None:
        hits = META.collect_meta(song, cfg, log=log)
        if not hits:
            log("    没有元数据候选")
            return 2
        fields = META.build_fields(song, hits, cfg)
    return apply_meta_fields(song, cfg, fields, log=log,
                             no_confirm=no_confirm, rename=rename)
