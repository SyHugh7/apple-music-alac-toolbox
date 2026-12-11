"""filters.py — 三个功能页共用的筛选条。

设计：
  * 条件可任意交叉组合；成对的「缺/有」都勾 = 不过滤，都不勾 = 全不显示。
  * 关键字：空格分隔 AND，`-词` 表示排除；匹配标题/艺术家/专辑。
  * 「只看 ⚠」、状态、关键字都不改变选择集（选择恢复在 BasePage.fill_tree）。
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from musiclib.meta import looks_native

STATES = ["全部", "未处理", "已完成", "失败"]


class FilterBar(ttk.Frame):
    def __init__(self, master, kind: str, on_change):
        super().__init__(master)
        self.kind = kind
        self.on_change = on_change
        self.vars: dict[str, tk.BooleanVar] = {}
        self.kw = tk.StringVar()
        self.state = tk.StringVar(value="全部")
        self.var_warn = tk.BooleanVar(value=False)

        pairs = {
            "lyrics": [("missing_ttml", "缺 TTML"), ("have_ttml", "有 TTML"),
                       ("have_lrc", "有 LRC"), ("missing_lrc", "无 LRC")],
            "cover": [("missing_cover", "无封面"), ("have_cover", "有封面")],
            "meta": [("foreign", "非原语言"), ("native", "原语言")],
        }.get(kind, [])
        for key, label in pairs:
            v = tk.BooleanVar(value=True)
            self.vars[key] = v
            ttk.Checkbutton(self, text=label, variable=v,
                            command=self._changed).pack(side="left", padx=(0, 6))

        ttk.Checkbutton(self, text="只看 ⚠", variable=self.var_warn,
                        command=self._changed).pack(side="left", padx=(2, 8))
        ttk.Label(self, text="状态").pack(side="left")
        cb = ttk.Combobox(self, textvariable=self.state, width=7, state="readonly",
                          values=STATES)
        cb.pack(side="left", padx=(2, 10))
        cb.bind("<<ComboboxSelected>>", lambda _e: self._changed())
        ttk.Label(self, text="关键字").pack(side="left")
        e = ttk.Entry(self, textvariable=self.kw, width=22)
        e.pack(side="left", padx=(2, 0))
        e.bind("<KeyRelease>", lambda _e: self._changed())
        ttk.Label(self, text="（空格 AND，-词 排除）",
                  foreground="#888").pack(side="left", padx=6)

    def _changed(self):
        self.on_change()

    def match(self, song, status: str = "", has_cover=None) -> bool:
        text = f"{song.title} {song.artist} {getattr(song, 'album', '')}".lower()
        for term in self.kw.get().lower().split():
            if term.startswith("-"):
                if len(term) > 1 and term[1:] in text:
                    return False
            elif term not in text:
                return False

        want = self.state.get()
        if want == "未处理" and status in ("done", "fail"):
            return False
        if want == "已完成" and status != "done":
            return False
        if want == "失败" and status != "fail":
            return False

        if self.var_warn.get():
            warn = getattr(song, "warn", "") or ""
            if "⚠" not in warn and "⚠" not in getattr(song, "status", ""):
                return False

        v = self.vars
        if self.kind == "lyrics":
            has_ttml = bool(song.ttml and song.ttml.exists())
            has_lrc = bool(song.lrc and song.lrc.exists())
            if not self._pair_ok(v, "missing_ttml", "have_ttml", has_ttml):
                return False
            if not self._pair_ok(v, "missing_lrc", "have_lrc", has_lrc):
                return False
        elif self.kind == "cover":
            has = bool(has_cover(song.audio)) if has_cover else False
            if not self._pair_ok(v, "missing_cover", "have_cover", has):
                return False
        elif self.kind == "meta":
            foreign = not looks_native(getattr(song, "title", ""))
            # native = 原语言（actual False），foreign = 非原语言（actual True）
            if not self._pair_ok(v, "native", "foreign", foreign):
                return False
        return True

    @staticmethod
    def _pair_ok(vars_: dict, miss_key: str, have_key: str, actual: bool) -> bool:
        miss = vars_[miss_key].get()
        have = vars_[have_key].get()
        if not miss and not have:
            return False
        if miss and have:
            return True
        return (miss and not actual) or (have and actual)
