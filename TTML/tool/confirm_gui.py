#!/usr/bin/env python
"""confirm_gui.py — 可单独拉起的确认页（Tk）。

用法（独立进程）：
    python confirm_gui.py --job job.json --out result.json
    python confirm_gui.py --job job.json --no-gui       # 无桌面 / 远程 SSH 回退

job.json 由 musiclib.job.build_*_job() 生成；result.json：
    {"action": "accept|skip|manual",
     "picks": {"ttml": {"source": "...", "index": 0},
               "lrc":  {"source": "...", "index": 0}},
     "write": {"ttml": true, "lrc": true},
     "fields": {...}, "lazy": false}

歌词模式：
  上：每源一列，候选卡标出 TTML/LRC 文件大小
  中：选 .ttml/.lrc 用哪个源 + 本次只写哪个格式（单次，不改全局）
  下：「文件本体」直接显示最终写入的 .lrc（默认）/ .ttml
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from musiclib import config as C  # noqa: E402
from musiclib import theme  # noqa: E402

FONT = ("Microsoft YaHei UI", 9)
FONT_SMALL = ("Microsoft YaHei UI", 8)
FONT_MONO = ("Consolas", 9)
CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\u0400-\u04ff]")


def _looks_native(value) -> bool:
    return bool(CJK_RE.search(str(value or "")))


def _load(path: str) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _fmt_row(cand: dict, i: int) -> str:
    s = f"{i + 1}. [{cand.get('label', cand.get('source', ''))}] {cand.get('summary', '')}"
    if cand.get("warning"):
        s += f"  ⚠ {cand['warning']}"
    return s


def _size(n: int | None) -> str:
    n = int(n or 0)
    if n >= 1024 * 1024:
        return f"{n / 1024 / 1024:.1f} MB"
    if n >= 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n} B"


# --------------------------------------------------------------------- GUI
class ConfirmApp:
    def __init__(self, root, job: dict, out_path: Path):
        self.root = root
        self.job = job
        self.out = out_path
        self.pal = theme.apply(root, C.load())
        self.song = job.get("song") or {}
        self.kind = job.get("kind", "lyrics")
        self.columns = job.get("columns") or []
        self.fields = job.get("fields") or []
        self.sel: dict[str, int] = {}
        self.sel_vars: dict[str, object] = {}
        self.src_label = {c.get("source", ""): c.get("label", c.get("source", ""))
                          for c in self.columns}
        self.result = {"action": "skip"}
        self.cover_var = None
        self.cover_map: dict[str, tuple[str, int]] = {}
        self.cover_choice: tuple[str, int] | None = None
        if self.kind == "cover":
            import tkinter as tk
            self.cover_var = tk.StringVar()
            self.cover_choice = self._best_cover()
            if self.cover_choice:
                self.cover_var.set(f"{self.cover_choice[0]}:{self.cover_choice[1]}")
        root.title(f"确认 — {self.song.get('title', '')}")
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        root.geometry(f"{min(1280, sw - 60)}x{min(880, sh - 80)}")
        root.minsize(820, 560)
        root.protocol("WM_DELETE_WINDOW", self.on_skip)
        self._build()
        self._bind_keys()

    # ---- layout ----
    def _build(self):
        import tkinter as tk
        from tkinter import ttk

        pal = self.pal
        head = tk.Frame(self.root, bg=pal["bg"])
        head.pack(fill="x")
        title = self.song.get("title") or ""
        artist = self.song.get("artist") or ""
        tk.Label(head, text=f"{title}  —  {artist}", font=("Microsoft YaHei UI", 13, "bold"),
                 bg=pal["bg"], fg=pal["fg"], anchor="w").pack(side="left", padx=12, pady=8)
        hint = ("歌词：上面选源，中间选格式，下面看 .ttml/.lrc 文件本体" if self.kind == "lyrics"
                else ("封面" if self.kind == "cover" else "元数据"))
        tk.Label(head, text=hint, font=FONT_SMALL, fg=pal["sub"], bg=pal["bg"]).pack(
            side="left", padx=8, pady=(12, 0))

        body = tk.Frame(self.root, bg=pal["bg"])
        body.pack(fill="both", expand=True, padx=8, pady=(6, 0))

        if self.kind == "meta":
            self._build_meta(body)
        elif self.kind == "lyrics":
            body.grid_columnconfigure(0, weight=1)
            body.grid_rowconfigure(0, weight=1)
            body.grid_rowconfigure(2, weight=1)
            self.column_area = tk.Frame(body, bg=pal["canvas"])
            self.column_area.grid(row=0, column=0, sticky="nsew")
            self.select_bar = tk.Frame(body, bg=pal["bg"])
            self.select_bar.grid(row=1, column=0, sticky="ew", pady=(4, 2))
            preview = ttk.LabelFrame(body, text="文件本体（写入播放器/目录的实际内容）", padding=2)
            preview.grid(row=2, column=0, sticky="nsew")
            self._build_columns(self.column_area)
            self._build_selectbar(self.select_bar)
            self._build_preview(preview)
        else:
            self._build_columns(body)

        bar = tk.Frame(self.root, bg=pal["bg"])
        bar.pack(fill="x", padx=8, pady=8)
        self.lazy_var = tk.BooleanVar(value=False)
        tk.Checkbutton(bar, text="我懒得看了（默认第一）", variable=self.lazy_var,
                       font=FONT, bg=pal["bg"], fg=pal["fg"],
                       selectcolor=pal["panel"]).pack(side="left", padx=(4, 12))
        if self.kind == "lyrics":
            self.var_also_cover = tk.BooleanVar(value=False)
            self.var_also_meta = tk.BooleanVar(value=False)
            tk.Checkbutton(bar, text="同时补封面", variable=self.var_also_cover,
                           font=FONT, bg=pal["bg"], fg=pal["fg"],
                           selectcolor=pal["panel"]).pack(side="left", padx=(0, 8))
            tk.Checkbutton(bar, text="同时还原元数据", variable=self.var_also_meta,
                           font=FONT, bg=pal["bg"], fg=pal["fg"],
                           selectcolor=pal["panel"]).pack(side="left", padx=(0, 8))
        if self.kind == "cover":
            self.cover_label = tk.Label(bar, text="", font=FONT,
                                        bg=pal["bg"], fg=pal["fg"])
            self.cover_label.pack(side="left", padx=8)
            self._update_cover_label()

        ttk.Button(bar, text="打开歌曲目录", command=self.open_song_dir).pack(side="right", padx=4)
        ttk.Button(bar, text="确认 (Enter)", command=self.on_accept).pack(side="right", padx=4)
        ttk.Button(bar, text="跳过 (Esc)", command=self.on_skip).pack(side="right", padx=4)
        ttk.Button(bar, text="我已手动处理", command=self.on_manual).pack(side="right", padx=4)

        if self.kind == "lyrics":
            self._refresh_preview()

    def _build_selectbar(self, parent):
        import tkinter as tk
        from tkinter import ttk

        pal = self.pal
        defaults = self.job.get("defaults") or {}
        write_def = self.job.get("write_defaults") or {}
        row1 = tk.Frame(parent, bg=pal["bg"])
        row1.pack(fill="x")
        row2 = tk.Frame(parent, bg=pal["bg"])
        row2.pack(fill="x", pady=(2, 0))

        self.combo_ttml = ttk.Combobox(row1, width=18, state="readonly",
                                       values=self._sources_with("ttml"))
        self.combo_lrc = ttk.Combobox(row1, width=18, state="readonly",
                                      values=self._sources_with("lrc"))
        tk.Label(row1, text="写入 .ttml 用", font=FONT, bg=pal["bg"], fg=pal["fg"]).pack(side="left")
        self.combo_ttml.pack(side="left", padx=(4, 10))
        _set_combo(self.combo_ttml, defaults.get("ttml") or {}, self.src_label)
        self.combo_ttml.bind("<<ComboboxSelected>>", lambda _e: self._refresh_preview())

        tk.Label(row1, text="写入 .lrc 用", font=FONT, bg=pal["bg"], fg=pal["fg"]).pack(side="left")
        self.combo_lrc.pack(side="left", padx=(4, 10))
        _set_combo(self.combo_lrc, defaults.get("lrc") or {}, self.src_label)
        self.combo_lrc.bind("<<ComboboxSelected>>", lambda _e: self._refresh_preview())

        self.var_write_ttml = tk.BooleanVar(value=bool(write_def.get("ttml", True)))
        self.var_write_lrc = tk.BooleanVar(value=bool(write_def.get("lrc", True)))
        tk.Checkbutton(row1, text="写 .ttml", variable=self.var_write_ttml,
                       font=FONT, bg=pal["bg"], fg=pal["fg"], selectcolor=pal["panel"],
                       command=self._update_hint).pack(side="left", padx=(0, 6))
        tk.Checkbutton(row1, text="写 .lrc", variable=self.var_write_lrc,
                       font=FONT, bg=pal["bg"], fg=pal["fg"], selectcolor=pal["panel"],
                       command=self._update_hint).pack(side="left", padx=(0, 10))
        self.var_translate = tk.BooleanVar(value=bool(write_def.get("translate", True)))
        tk.Checkbutton(row1, text="翻译", variable=self.var_translate,
                       font=FONT, bg=pal["bg"], fg=pal["fg"], selectcolor=pal["panel"],
                       command=self._refresh_preview).pack(side="left", padx=(0, 10))

        tk.Label(row2, text="（以上仅本次，不写设置）", font=FONT_SMALL,
                 fg=pal["sub"], bg=pal["bg"]).pack(side="left")
        self.out_hint_label = tk.Label(row2, text=self._out_hint(), font=FONT_SMALL,
                                       fg=pal["sub"], bg=pal["bg"], justify="left",
                                       wraplength=1000)
        self.out_hint_label.pack(side="left", padx=8)

    def _out_hint(self) -> str:
        title = (self.song.get("title") or "song")
        for ch in '\\/:*?"<>|':
            title = title.replace(ch, "_")
        parts = []
        if getattr(self, "var_write_ttml", None) is None or self.var_write_ttml.get():
            parts.append(f"{title}.ttml")
        if getattr(self, "var_write_lrc", None) is None or self.var_write_lrc.get():
            parts.append(f"{title}.lrc")
        return ("将写入：" + " / ".join(parts)) if parts else "未选择输出格式"

    def _update_hint(self):
        if hasattr(self, "out_hint_label"):
            self.out_hint_label.configure(text=self._out_hint())

    def _build_columns(self, parent):
        import tkinter as tk
        from tkinter import ttk

        pal = self.pal
        canvas = tk.Canvas(parent, highlightthickness=0, bg=pal["canvas"])
        hsb = ttk.Scrollbar(parent, orient="horizontal", command=canvas.xview)
        canvas.configure(xscrollcommand=hsb.set)
        canvas.pack(side="top", fill="both", expand=True)
        hsb.pack(side="bottom", fill="x")

        inner = tk.Frame(canvas, bg=pal["canvas"])
        win = canvas.create_window((0, 0), window=inner, anchor="nw")

        def _on_inner(_e=None):
            canvas.configure(scrollregion=canvas.bbox("all"))
        def _on_canvas(e):
            canvas.itemconfigure(win, height=e.height)
        inner.bind("<Configure>", _on_inner)
        canvas.bind("<Configure>", _on_canvas)

        for col in self.columns:
            self._build_column(inner, col)

    def _build_column(self, parent, col: dict):
        import tkinter as tk

        pal = self.pal
        source = col.get("source", "")
        frame = tk.Frame(parent, bd=1, relief="solid", bg=pal["panel"], padx=4, pady=4)
        frame.pack(side="left", fill="y", padx=4, pady=4)
        tk.Label(frame, text=col.get("label", source), font=("Microsoft YaHei UI", 10, "bold"),
                 bg=pal["panel"], fg=pal["fg"]).pack(anchor="w")
        tk.Label(frame, text=f"{len(col.get('candidates') or [])} 个候选", font=FONT_SMALL,
                 fg=pal["sub"], bg=pal["panel"]).pack(anchor="w", pady=(0, 2))

        var = None if self.kind == "cover" else tk.IntVar(value=0)
        if var is not None:
            self.sel_vars[source] = var
            self.sel[source] = 0
        for i, cand in enumerate(col.get("candidates") or []):
            card = tk.Frame(frame, bd=1, relief="groove", bg=pal["panel"], padx=3, pady=3)
            card.pack(fill="x", pady=2)
            if self.kind == "cover":
                key = f"{source}:{i}"
                self.cover_map[key] = (source, i)
                rb = tk.Radiobutton(card, text=_fmt_row(cand, i), variable=self.cover_var,
                                    value=key, command=lambda k=key: self._cover_pick(k),
                                    font=FONT_SMALL, bg=pal["panel"], fg=pal["fg"],
                                    selectcolor=pal["panel"], activebackground=pal["panel"],
                                    justify="left", wraplength=320, anchor="w")
            else:
                rb = tk.Radiobutton(card, text=_fmt_row(cand, i), variable=var, value=i,
                                    command=lambda s=source: self._on_pick(s),
                                    font=FONT_SMALL, bg=pal["panel"], fg=pal["fg"],
                                    selectcolor=pal["panel"], activebackground=pal["panel"],
                                    justify="left", wraplength=320, anchor="w")
            rb.pack(fill="x", anchor="w")

            marks = []
            if cand.get("timing"):
                marks.append("行级" if cand.get("timing") == "Line" else "逐字")
            if cand.get("has_ttml"):
                marks.append(f"TTML {_size(cand.get('ttml_size'))}")
            if cand.get("has_lrc"):
                marks.append(f"LRC {_size(cand.get('lrc_size'))}")
            if marks:
                tk.Label(card, text="  ".join(marks), font=FONT_SMALL, fg=pal["ok"],
                         bg=pal["panel"], anchor="w").pack(fill="x")

            preview = cand.get("preview") or {}
            if preview.get("type") == "image" and preview.get("path"):
                self._image_preview(card, preview["path"])
            else:
                txt = tk.Text(card, height=4, width=42, wrap="word", font=FONT_SMALL,
                              bg=pal["panel2"], fg=pal["fg"], relief="flat", state="normal",
                              padx=3, pady=2)
                txt.insert("1.0", preview.get("text") or "(无预览)")
                txt.configure(state="disabled")
                txt.pack(fill="x", pady=(2, 0), padx=1)
                txt.bind("<Button-1>", lambda _e, s=source, n=i: self._select(s, n))
            if cand.get("warning"):
                tk.Label(card, text="⚠ " + cand["warning"], font=FONT_SMALL,
                         fg=pal["warning"], bg=pal["panel"], wraplength=320,
                         anchor="w", justify="left").pack(fill="x", anchor="w")
            card.bind("<Button-1>", lambda _e, s=source, n=i: self._select(s, n))

    def _build_preview(self, parent):
        import tkinter as tk
        from tkinter import ttk

        nb = ttk.Notebook(parent)
        nb.pack(fill="both", expand=True)
        self.ttml_view = self._text_tab(nb, "TTML 文件（原始 XML）")
        self.lrc_view = self._text_tab(nb, "LRC 文件（原始文本）")
        nb.select(1)                       # 默认显示更易读的 LRC 本体

    def _text_tab(self, nb, title: str):
        import tkinter as tk
        from tkinter import ttk

        frame = ttk.Frame(nb)
        nb.add(frame, text=title)
        txt = tk.Text(frame, wrap="word", font=FONT_MONO, bg="#1b1f24", fg="#d8e0e8",
                      insertbackground="#d8e0e8", state="normal")
        sb = ttk.Scrollbar(frame, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=sb.set)
        txt.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        txt.configure(state="disabled")
        return txt

    def _build_meta(self, parent):
        import tkinter as tk
        from tkinter import ttk

        pal = self.pal
        tools = tk.Frame(parent, bg=pal["bg"])
        tools.pack(fill="x", pady=(0, 4))
        ttk.Button(tools, text="全选最佳", command=self._meta_select_best).pack(side="left")
        ttk.Button(tools, text="全选原名", command=self._meta_select_native).pack(side="left", padx=6)
        ttk.Button(tools, text="全不选", command=self._meta_select_none).pack(side="left", padx=6)
        tk.Label(tools, text="（默认只勾“当前非原语言、候选原语言”的项；字段可直接输入任意值）",
                 font=FONT_SMALL, fg=pal["sub"], bg=pal["bg"]).pack(side="left", padx=8)

        self.meta_vars: dict[str, tuple] = {}
        for f in self.fields:
            row = tk.Frame(parent, bd=1, relief="groove", padx=8, pady=6,
                           bg=pal["panel"])
            row.pack(fill="x", pady=4)
            key = f.get("key", "")
            label = tk.Label(row, text=f.get("label", key), width=12, anchor="w",
                             font=FONT, bg=pal["panel"], fg=pal["fg"])
            label.pack(side="left")
            chk = tk.BooleanVar(value=bool(f.get("checked")))
            tk.Checkbutton(row, text="应用", variable=chk, font=FONT,
                           bg=pal["panel"], fg=pal["fg"],
                           selectcolor=pal["panel"]).pack(side="left")
            tk.Label(row, text="当前：" + str(f.get("current") or ""), font=FONT_SMALL,
                     fg=pal["sub"], bg=pal["panel"]).pack(side="left", padx=(6, 12))
            values = [f"{c.get('source')}: {c.get('value')}" for c in f.get("candidates") or []]
            combo = ttk.Combobox(row, values=values, width=52, state="normal")
            if values:
                combo.current(0)
            combo.pack(side="left", fill="x", expand=True)
            self.meta_vars[key] = (chk, combo, f.get("candidates") or [])

    def _meta_select_best(self):
        for _key, (chk, combo, cands) in self.meta_vars.items():
            if cands:
                chk.set(True)
                combo.current(0)

    def _meta_select_native(self):
        """标题/艺术家/专辑：选每个字段里第一个原语言候选（假名/汉字/西里尔）。"""
        for key, (chk, combo, cands) in self.meta_vars.items():
            if key not in ("title", "artist", "album"):
                continue
            native = next((c for c in cands if _looks_native(c.get("value"))), None)
            if native is not None:
                chk.set(True)
                combo.set(f"{native.get('source', '')}: {native.get('value', '')}")

    def _meta_select_none(self):
        for _key, (chk, _combo, _cands) in self.meta_vars.items():
            chk.set(False)

    def _best_cover(self):
        best = None
        best_score = -1.0
        for col in self.columns:
            for i, c in enumerate(col.get("candidates") or []):
                score = float(c.get("score") or 0)
                if score > best_score:
                    best_score = score
                    best = (col.get("source", ""), i)
        return best

    def _cover_pick(self, key: str):
        self.cover_choice = self.cover_map.get(key)
        if self.cover_var is not None:
            self.cover_var.set(key)
        self._update_cover_label()

    def _update_cover_label(self):
        if not hasattr(self, "cover_label"):
            return
        if not self.cover_choice:
            self.cover_label.configure(text="未选择封面")
            return
        src, idx = self.cover_choice
        for col in self.columns:
            if col.get("source") != src:
                continue
            cands = col.get("candidates") or []
            if not cands:
                break
            cand = cands[min(max(0, idx), len(cands) - 1)]
            self.cover_label.configure(
                text=f"使用封面：{col.get('label', src)} / {cand.get('summary', '')}")
            return
        self.cover_label.configure(text="未选择封面")

    # ---- interactions ----
    def _on_pick(self, source: str):
        var = self.sel_vars.get(source)
        if var is not None:
            self.sel[source] = int(var.get())
        self._refresh_preview()

    def _select(self, source: str, index: int):
        if self.kind == "cover":
            self._cover_pick(f"{source}:{index}")
            return
        var = self.sel_vars.get(source)
        if var is not None:
            var.set(index)
            self.sel[source] = index
        self._refresh_preview()

    def _sources_with(self, kind: str):
        out = []
        for col in self.columns:
            if any(c.get("has_" + kind) for c in col.get("candidates") or []):
                out.append(col.get("label", col.get("source", "")))
        return out

    def _selected_cand(self, kind: str):
        combo = self.combo_ttml if kind == "ttml" else self.combo_lrc
        if combo is None:
            return None, None
        label = combo.get()
        for col in self.columns:
            if col.get("label", col.get("source", "")) != label:
                continue
            idx = self.sel.get(col.get("source", ""), 0)
            cands = col.get("candidates") or []
            if not cands:
                return col, None
            return col, cands[min(idx, len(cands) - 1)]
        return None, None

    def _refresh_preview(self):
        if self.kind != "lyrics":
            return
        for kind, widget in (("ttml", getattr(self, "ttml_view", None)),
                             ("lrc", getattr(self, "lrc_view", None))):
            if widget is None:
                continue
            col, cand = self._selected_cand(kind)
            payload = (cand or {}).get("payload") or {}
            translate = bool(getattr(self, "var_translate", None) and self.var_translate.get())
            key = kind if translate else kind + "_plain"
            text = payload.get(key) or payload.get(kind) or ""
            if not cand:
                body = "（没有该格式的候选）"
            else:
                body = text if text.strip() else "（空文件）"
            if kind == "ttml" and text.strip():
                body = text.replace("><", ">\n<")     # 仅显示排版
            note = "提示：这里就是最终写进歌曲目录/聚合目录的内容"
            if kind == "ttml":
                note += "（显示时在标签间换行便于阅读，文件本体不变）"
            header = (f"来源：{col.get('label') if col else '-'}    "
                      f"候选：{(cand or {}).get('summary', '-')}\n"
                      f"大小：{_size(len(text.encode('utf-8')) if text else 0)}    {note}\n"
                      + "─" * 100 + "\n")
            widget.configure(state="normal")
            widget.delete("1.0", "end")
            widget.insert("1.0", header + body)
            widget.configure(state="disabled")

    def _pick_by_label(self, combo, kind: str) -> dict:
        if combo is None:
            return {}
        label = combo.get()
        for col in self.columns:
            if col.get("label", col.get("source", "")) != label:
                continue
            idx = self.sel.get(col.get("source", ""), 0)
            cands = col.get("candidates") or []
            if 0 <= idx < len(cands) and cands[idx].get("has_" + kind):
                return {"source": col.get("source", ""), "index": idx}
            for i, c in enumerate(cands):
                if c.get("has_" + kind):
                    return {"source": col.get("source", ""), "index": i}
        return {}

    def _default_picks(self) -> dict:
        d = self.job.get("defaults") or {}
        if self.kind == "cover":
            if self.cover_choice:
                return {"cover": {"source": self.cover_choice[0],
                                  "index": self.cover_choice[1]}}
            if d.get("cover"):
                return {"cover": d.get("cover")}
            return {"cover": {}}
        return {"ttml": d.get("ttml") or {}, "lrc": d.get("lrc") or {}}

    def _is_low_confidence(self, picks: dict) -> bool:
        threshold = float(self.job.get("lazy_min_score") or 0.62)
        for _kind, pick in (picks or {}).items():
            if not isinstance(pick, dict):
                continue
            for col in self.columns:
                if col.get("source") != pick.get("source"):
                    continue
                cands = col.get("candidates") or []
                idx = int(pick.get("index") or 0)
                if cands and idx < len(cands) and float(cands[idx].get("score") or 0) < threshold:
                    return True
        return False

    def _write_flags(self) -> dict | None:
        if self.kind != "lyrics":
            return None
        return {"ttml": bool(self.var_write_ttml.get()),
                "lrc": bool(self.var_write_lrc.get()),
                "translate": bool(self.var_translate.get())}

    def _finish(self, action: str, picks: dict, fields: dict | None = None,
                lazy: bool = False, write: dict | None = None,
                also: dict | None = None):
        self.result = {"action": action, "picks": picks, "lazy": lazy}
        if fields:
            self.result["fields"] = fields
        if write is not None:
            self.result["write"] = write
        if also is not None:
            self.result["also"] = also
        try:
            self.out.parent.mkdir(parents=True, exist_ok=True)
            self.out.write_text(json.dumps(self.result, ensure_ascii=False), encoding="utf-8")
        except Exception as e:                            # noqa: BLE001
            print("写结果失败:", e, file=sys.stderr)
        self.root.destroy()

    def on_accept(self):
        lazy = bool(self.lazy_var.get())
        if self.kind == "meta":
            fields = {}
            for key, (chk, combo, cands) in self.meta_vars.items():
                if not chk.get():
                    continue
                value = str(combo.get() or "").strip()
                if not value:
                    continue
                src = "manual"
                for c in cands:
                    cv = str(c.get("value", ""))
                    disp = f"{c.get('source', '')}: {cv}"
                    if value in (cv, disp):
                        src = c.get("source", "")
                        value = cv
                        break
                fields[key] = {"source": src, "value": value}
            self._finish("accept", {}, fields=fields)
            return
        write = self._write_flags()
        also = None
        if self.kind == "lyrics":
            also = {"cover": bool(getattr(self, "var_also_cover", None)
                                  and self.var_also_cover.get()),
                    "meta": bool(getattr(self, "var_also_meta", None)
                                 and self.var_also_meta.get())}
        if self.kind == "lyrics" and write is not None and not (write["ttml"] or write["lrc"]):
            from tkinter import messagebox
            messagebox.showinfo("提示", "至少选择 .ttml 或 .lrc 中的一个")
            return
        if lazy:
            mode = self.job.get("lazy", "first")
            picks = self._default_picks()
            if mode == "skip" or (mode == "skip_low" and self._is_low_confidence(picks)):
                self._finish("skip", {}, lazy=True)
                return
            self._finish("accept", picks, lazy=True, write=write, also=also)
            return
        if self.kind == "lyrics":
            self._finish("accept", {
                "ttml": self._pick_by_label(self.combo_ttml, "ttml"),
                "lrc": self._pick_by_label(self.combo_lrc, "lrc"),
            }, write=write, also=also)
        else:
            self._finish("accept", self._default_picks())

    def open_song_dir(self):
        audio = self.song.get("audio") or ""
        if not audio:
            from tkinter import messagebox
            messagebox.showinfo("打开目录", "job 里没有音频路径")
            return
        folder = Path(audio).parent
        if not folder.exists():
            from tkinter import messagebox
            messagebox.showerror("打开目录", f"目录不存在：\n{folder}")
            return
        try:
            if sys.platform == "win32":
                os.startfile(str(folder))          # noqa: S606
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(folder)])
            else:
                subprocess.Popen(["xdg-open", str(folder)])
        except Exception as e:                     # noqa: BLE001
            from tkinter import messagebox
            messagebox.showerror("打开目录", str(e))

    def on_skip(self):
        self._finish("skip", {})

    def on_manual(self):
        self._finish("manual", {})

    def _bind_keys(self):
        self.root.bind("<Return>", lambda _e: self.on_accept())
        self.root.bind("<Escape>", lambda _e: self.on_skip())

    def _image_preview(self, parent, path: str):
        import tkinter as tk
        try:
            from PIL import Image, ImageTk
            im = Image.open(path)
            im.thumbnail((300, 300))
            self._imgs = getattr(self, "_imgs", [])
            photo = ImageTk.PhotoImage(im)
            self._imgs.append(photo)
            tk.Label(parent, image=photo, bg=self.pal["panel"]).pack(pady=4)
            return
        except Exception:                              # noqa: BLE001
            pass
        tk.Label(parent, text=f"[图片] {path}", font=FONT_SMALL, fg=self.pal["sub"],
                 bg=self.pal["panel"]).pack(anchor="w")


# ------------------------------------------------------------------ main
def _set_combo(combo, pick: dict, mapping: dict | None = None):
    labels = list(combo.cget("values") or [])
    if not labels:
        return
    want = (mapping or {}).get(pick.get("source", ""), pick.get("source", ""))
    for col_label in labels:
        if col_label == want:
            combo.set(col_label)
            return
    combo.current(0)


def run_no_gui(job: dict) -> dict:
    print("=== 确认（无 GUI 模式）===")
    print(job.get("song", {}).get("title", ""), "—", job.get("song", {}).get("artist", ""))
    for col in job.get("columns") or []:
        print(f"\n[{col.get('label')}]")
        for i, c in enumerate(col.get("candidates") or []):
            marks = []
            if c.get("has_ttml"):
                marks.append(f"TTML {_size(c.get('ttml_size'))}")
            if c.get("has_lrc"):
                marks.append(f"LRC {_size(c.get('lrc_size'))}")
            print("  " + _fmt_row(c, i) + ("  " + " ".join(marks) if marks else ""))
    print("\n直接使用默认候选（回车 = 接受，输入 s = 跳过）：", end="")
    try:
        ans = input().strip().lower()
    except EOFError:
        ans = ""
    if ans in ("s", "skip", "n"):
        return {"action": "skip", "picks": {}}
    wd = dict(job.get("write_defaults") or {"ttml": True, "lrc": True})
    wd.setdefault("translate", True)
    return {"action": "accept", "picks": job.get("defaults") or {}, "lazy": True,
            "write": wd, "also": {"cover": False, "meta": False}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", required=True)
    ap.add_argument("--out", default="")
    ap.add_argument("--no-gui", action="store_true")
    ap.add_argument("--lazy", action="store_true")
    args = ap.parse_args(argv)

    job = _load(args.job)
    out = Path(args.out) if args.out else Path(args.job).with_name("result.json")

    if args.no_gui:
        result = run_no_gui(job)
        out.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        return 0

    if args.lazy:
        wd = dict(job.get("write_defaults") or {"ttml": True, "lrc": True})
        wd.setdefault("translate", True)
        result = {"action": "accept", "picks": job.get("defaults") or {}, "lazy": True,
                  "write": wd, "also": {"cover": False, "meta": False}}
        out.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        return 0

    try:
        import tkinter as tk
    except Exception as e:                                # noqa: BLE001
        print("tkinter 不可用，回退到无 GUI 模式:", e, file=sys.stderr)
        result = run_no_gui(job)
        out.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        return 0

    root = tk.Tk()
    app = ConfirmApp(root, job, out)
    root.mainloop()
    if app.result.get("action") == "skip" and not out.exists():
        out.write_text(json.dumps(app.result, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
