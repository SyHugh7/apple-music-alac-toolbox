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
        self.cfg = C.load()
        self.pal = theme.apply(root, self.cfg)
        # 歌词编辑：原始内容 / 工作区 / 每个（来源+翻译+候选）的编辑缓存
        self.orig: dict[str, str] = {}
        self.raw_views: dict[str, object] = {}
        self.work_views: dict[str, object] = {}
        self.status_labels: dict[str, object] = {}
        self.edit_cache: dict[tuple, str] = {}
        self.edit_key: dict[str, tuple | None] = {}
        self._hl_job: dict[str, str] = {}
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
        # 默认按屏幕工作区尽量大（只留任务栏/标题栏），避免内容被压缩后要手动拉窗口
        w = min(1400, max(900, sw - 40))
        h = min(1010, max(680, sh - 80))
        root.geometry(f"{w}x{h}+{(sw - w) // 2}+{max(0, (sh - h) // 2 - 24)}")
        root.minsize(820, 600)
        # 每次弹出都置顶并抢焦点；拿到焦点后取消 topmost，不再长期遮挡
        try:
            root.attributes("-topmost", True)
            root.lift()
            root.focus_force()
            root.after(1500, lambda: self._drop_topmost())
        except Exception:                            # noqa: BLE001
            pass
        root.bind("<Button-1>", lambda _e: self._drop_topmost(), add="+")
        root.bind("<Key>", lambda _e: self._drop_topmost(), add="+")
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
                 bg=pal["bg"], fg=pal["fg"], anchor="w").pack(side="left", padx=12, pady=4)
        hint = ("歌词：上面选源，中间选格式，下面在「工作区」改文件（编辑会落盘）" if self.kind == "lyrics"
                else ("封面" if self.kind == "cover" else
                      ("旧文件会按你的选择处理（每页一个文件）" if self.kind == "replace" else "元数据")))
        tk.Label(head, text=hint, font=FONT_SMALL, fg=pal["sub"], bg=pal["bg"]).pack(
            side="left", padx=8, pady=(12, 0))

        if self.kind == "cover":
            self._build_current_cover(self.root)

        body = tk.Frame(self.root, bg=pal["bg"])
        body.pack(fill="both", expand=True, padx=8, pady=(6, 0))

        if self.kind == "meta":
            self._build_meta(body)
        elif self.kind == "lyrics":
            body.grid_columnconfigure(0, weight=1)
            body.grid_rowconfigure(0, weight=0)   # 源列按内容高度，不再占满上半屏
            body.grid_rowconfigure(2, weight=1)   # 剩余高度全给文件本体
            self.column_area = tk.Frame(body, bg=pal["canvas"])
            self.column_area.grid(row=0, column=0, sticky="nsew")
            self.select_bar = tk.Frame(body, bg=pal["bg"])
            self.select_bar.grid(row=1, column=0, sticky="ew", pady=(4, 2))
            preview = ttk.LabelFrame(body, text="文件本体（写入播放器/目录的实际内容）", padding=2)
            preview.grid(row=2, column=0, sticky="nsew")
            self._build_columns(self.column_area)
            self._build_selectbar(self.select_bar)
            self._build_preview(preview)
        elif self.kind == "replace":
            self._build_replace(body)
        else:
            self._build_columns(body)

        bar = tk.Frame(self.root, bg=pal["bg"])
        bar.pack(fill="x", padx=8, pady=(8, 2))
        self.lazy_var = tk.BooleanVar(value=False)
        if self.kind != "replace":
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

        btnbar = tk.Frame(self.root, bg=pal["bg"])
        btnbar.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Button(btnbar, text="打开歌曲目录", command=self.open_song_dir).pack(side="left", padx=(0, 4))
        ttk.Button(btnbar, text="确认替换 (Enter)" if self.kind == "replace" else "确认 (Enter)",
                   command=self.on_accept).pack(side="right", padx=4)
        ttk.Button(btnbar, text="全部不替换 (Esc)" if self.kind == "replace" else "跳过 (Esc)",
                   command=self.on_skip).pack(side="right", padx=4)
        if self.kind != "replace":
            ttk.Button(btnbar, text="我已手动处理", command=self.on_manual).pack(side="right", padx=4)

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
        tsrc = self.job.get("translate_source") or ""
        tlabel = {"netease": "网易云", "qq": "QQ", "am": "Apple Music",
                  "existing": "旧文件"}.get(tsrc, tsrc)
        tk.Checkbutton(row1, text=f"翻译（{tlabel}）" if tlabel else "翻译",
                       variable=self.var_translate,
                       font=FONT, bg=pal["bg"], fg=pal["fg"], selectcolor=pal["panel"],
                       command=self._refresh_preview).pack(side="left", padx=(0, 10))

        tk.Label(row2, text="（以上仅本次，不写设置）", font=FONT_SMALL,
                 fg=pal["sub"], bg=pal["bg"]).pack(side="left")
        self.out_hint_label = tk.Label(row2, text=self._out_hint(), font=FONT_SMALL,
                                       fg=pal["sub"], bg=pal["bg"], justify="left",
                                       wraplength=1000)
        self.out_hint_label.pack(side="left", padx=8)

        conflicts = self.job.get("conflicts") or []
        if conflicts:
            row3 = tk.Frame(parent, bg=pal["bg"])
            row3.pack(fill="x", pady=(3, 0))
            names = {"ttml": ".ttml", "lrc": ".lrc"}
            tk.Label(row3, text="已有旧文件：" + "  ".join(names.get(c, c) for c in conflicts),
                     font=FONT_SMALL, fg=pal["warning"], bg=pal["bg"]).pack(side="left")
            self.var_conflict = tk.StringVar(value="backup")
            for val, text in (("skip", "不替换"), ("over", "覆盖"),
                              ("backup", "替换 + .bak")):
                tk.Radiobutton(row3, text=text, variable=self.var_conflict, value=val,
                               font=FONT_SMALL, bg=pal["bg"], fg=pal["fg"],
                               selectcolor=pal["panel"]).pack(side="left", padx=(8, 0))
            self.var_conflict_batch = tk.BooleanVar(value=False)
            tk.Checkbutton(row3, text="本批全部", variable=self.var_conflict_batch,
                           font=FONT_SMALL, bg=pal["bg"], fg=pal["fg"],
                           selectcolor=pal["panel"]).pack(side="left", padx=(10, 0))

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
        canvas = tk.Canvas(parent, highlightthickness=0, bg=pal["canvas"], height=200)
        vsb = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        hsb = ttk.Scrollbar(parent, orient="horizontal", command=canvas.xview)
        canvas.configure(xscrollcommand=hsb.set, yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        hsb.pack(side="bottom", fill="x")
        canvas.pack(side="top", fill="both", expand=True)

        inner = tk.Frame(canvas, bg=pal["canvas"])
        win = canvas.create_window((0, 0), window=inner, anchor="nw")

        def _on_inner(_e=None):
            canvas.configure(scrollregion=canvas.bbox("all"))
            h = inner.winfo_reqheight()
            if h > 1:                       # 只占卡片实际高度（150–300），多余给文件本体
                canvas.configure(height=min(max(h + 10, 150), 300))
        def _on_canvas(e):
            canvas.itemconfigure(win, width=e.width)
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
            if self.kind == "cover":
                self._build_cover_info(card, cand)
            card.bind("<Button-1>", lambda _e, s=source, n=i: self._select(s, n))

    def _build_cover_info(self, card, cand: dict):
        """封面候选的「更多信息」：尺寸/格式/体积/来源/分数/URL。"""
        import tkinter as tk
        import webbrowser

        pal = self.pal
        info = cand.get("info") or {}
        w, h = int(info.get("width") or 0), int(info.get("height") or 0)
        size = int(info.get("bytes") or 0)
        ext = str(info.get("ext") or "").upper()
        url = str(info.get("url") or cand.get("url") or "")
        btn = tk.Button(card, text="更多信息 ▸", font=FONT_SMALL, relief="flat",
                        bd=0, bg=pal["panel"], fg=pal["accent"], anchor="w",
                        activebackground=pal["panel"], cursor="hand2")
        btn.pack(fill="x", anchor="w")
        details = tk.Frame(card, bg=pal["panel"])

        rows = []
        if w and h:
            small = "  ⚠ 偏小" if (w < 600 or h < 600) else ""
            rows.append(f"尺寸：{w}×{h}{small}")
        else:
            rows.append("尺寸：未知（未下载成功？）")
        rows.append(f"格式：{ext or '?'}    体积：{_size(size) if size else '?'}")
        rows.append(f"来源：{cand.get('label') or cand.get('source')}"
                    f"    匹配：{float(cand.get('score') or 0):.2f}")
        tk.Label(details, text="\n".join(rows), font=FONT_SMALL, fg=pal["sub"],
                 bg=pal["panel"], justify="left", anchor="w",
                 wraplength=320).pack(fill="x")
        if url:
            tk.Label(details, text=url, font=FONT_SMALL, fg=pal["accent"],
                     bg=pal["panel"], justify="left", anchor="w",
                     wraplength=320).pack(fill="x", pady=(2, 0))
        act = tk.Frame(details, bg=pal["panel"])
        act.pack(fill="x", pady=(3, 0))
        if url:
            tk.Button(act, text="打开原图", font=FONT_SMALL, relief="flat", bd=0,
                      bg=pal["panel"], fg=pal["accent"],
                      activebackground=pal["panel"],
                      command=lambda u=url: webbrowser.open(u)).pack(side="left")
            tk.Button(act, text="复制 URL", font=FONT_SMALL, relief="flat", bd=0,
                      bg=pal["panel"], fg=pal["accent"],
                      activebackground=pal["panel"],
                      command=lambda u=url: self._copy(u)).pack(side="left", padx=8)
        preview = cand.get("preview") or {}
        if preview.get("path"):
            tk.Button(act, text="系统看图", font=FONT_SMALL, relief="flat", bd=0,
                      bg=pal["panel"], fg=pal["accent"],
                      activebackground=pal["panel"],
                      command=lambda p=preview["path"]: self._open_file(p)).pack(side="left")

        def toggle():
            if details.winfo_ismapped():
                details.pack_forget()
                btn.configure(text="更多信息 ▸")
            else:
                details.pack(fill="x", anchor="w")
                btn.configure(text="更多信息 ▾")

        btn.configure(command=toggle)

    def _copy(self, text: str):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)

    @staticmethod
    def _open_file(path: str):
        try:
            if sys.platform == "win32":
                os.startfile(path)                 # noqa: S606
            elif sys.platform == "darwin":
                subprocess.Popen(["open", path])
            else:
                subprocess.Popen(["xdg-open", path])
        except Exception:                          # noqa: BLE001
            pass

    def _build_preview(self, parent):
        import tkinter as tk
        from tkinter import ttk

        nb = ttk.Notebook(parent)
        nb.pack(fill="both", expand=True)
        self.preview_nb = nb
        for kind, title in (("lrc", "LRC 文件"), ("ttml", "TTML 文件")):
            page = ttk.Frame(nb)
            nb.add(page, text=title)
            self._build_editor_page(page, kind)
        nb.select(0)                       # 默认显示更易读的 LRC

    def _build_editor_page(self, parent, kind: str):
        """左：文件原始内容（只读）；右：工作区（可编辑，写盘用它）。"""
        import tkinter as tk
        from tkinter import ttk

        pal = self.pal
        bar = tk.Frame(parent, bg=pal["bg"])
        bar.pack(fill="x", pady=(2, 2))
        tk.Label(bar, text="文件原始内容", font=FONT_SMALL, fg=pal["sub"],
                 bg=pal["bg"]).pack(side="left")
        tk.Label(bar, text="可在「工作区」修改，工作区的编辑会被保存",
                 font=FONT_SMALL, fg=pal["sub"], bg=pal["bg"]).pack(side="left", padx=8)
        ttk.Button(bar, text="恢复原始", command=lambda k=kind: self._restore(k)).pack(side="right")

        paned = tk.PanedWindow(parent, orient="horizontal", sashwidth=7, bd=0,
                               bg=pal["border"], sashrelief="flat")
        paned.pack(fill="both", expand=True)
        left_box = tk.LabelFrame(paned, text="原始文件（只读）", bg=pal["bg"],
                                 fg=pal["fg"], bd=1, relief="groove", padx=2, pady=2)
        right_box = tk.LabelFrame(paned, text="工作区（可编辑，写盘用这里）", bg=pal["bg"],
                                  fg=pal["fg"], bd=1, relief="groove", padx=2, pady=2)
        paned.add(left_box, minsize=160, stretch="always")
        paned.add(right_box, minsize=220, stretch="always")
        self._sash_middle(paned)

        def _new_editor(box, editable: bool):
            wrap = tk.Frame(box, bg=pal["bg"])
            wrap.pack(fill="both", expand=True)
            txt = tk.Text(wrap, wrap="word", font=FONT_MONO, undo=editable, maxundo=200,
                          bg=pal["panel2"], fg=pal["fg"], insertbackground=pal["fg"],
                          relief="flat", padx=6, pady=4, highlightthickness=0,
                          state="normal")
            sb = ttk.Scrollbar(wrap, orient="vertical", command=txt.yview)
            txt.configure(yscrollcommand=sb.set)
            txt.pack(side="left", fill="both", expand=True)
            sb.pack(side="right", fill="y")
            if not editable:
                txt.configure(state="disabled")
            else:
                txt.bind("<<Modified>>", lambda _e, k=kind: self._on_edit_modified(k))
            return txt

        self.raw_views[kind] = _new_editor(left_box, editable=False)
        self.work_views[kind] = _new_editor(right_box, editable=True)
        self.status_labels[kind] = tk.Label(right_box, text="", anchor="w", justify="left",
                                            font=FONT_SMALL, fg=pal["sub"], bg=pal["bg"])
        self.status_labels[kind].pack(fill="x", padx=4, pady=(2, 0))

    # ---- replace：旧文件替换确认（一个窗口内分页）----
    def _build_current_cover(self, parent):
        """封面确认页顶部：现有内嵌封面/目录封面文件的说明 + 缩略图。"""
        import tkinter as tk

        from musiclib import cover as COV

        pal = self.pal
        audio = Path(self.song.get("audio") or "")
        info = COV.embedded_cover_info(audio) if audio else {"bytes": 0}
        preview = COV.cover_preview_path(audio, 140) if audio else ""
        box = tk.Frame(parent, bg=pal["panel2"], bd=1, relief="groove")
        box.pack(fill="x", padx=8, pady=(0, 4))
        if preview:
            self._image_preview(box, preview, size=120)
        txt = tk.Frame(box, bg=pal["panel2"])
        txt.pack(side="left", fill="x", expand=True, padx=10, pady=6)
        lines = []
        if info.get("bytes"):
            wh = (f"{info['width']}×{info['height']}"
                  if info.get("width") else "尺寸未知")
            lines.append(f"当前内嵌封面：{wh} · {(info.get('ext') or '?').upper()}"
                         f" · {_size(info['bytes'])}")
        else:
            lines.append("当前无内嵌封面")
        if audio:
            for name in ("cover.jpg", "cover.jpeg", "cover.png", "cover.webp"):
                q = audio.parent / name
                if q.exists():
                    lines.append(f"目录封面文件：{name}（{_size(q.stat().st_size)}）")
        lines.append("下方选一张写入；「替换 + .bak」会先把旧封面备份。")
        tk.Label(txt, text="\n".join(lines), font=FONT_SMALL, fg=pal["fg"],
                 bg=pal["panel2"], justify="left", anchor="w").pack(anchor="w")
        if self.job.get("has_cover"):
            row = tk.Frame(txt, bg=pal["panel2"])
            row.pack(anchor="w", pady=(4, 0))
            self.var_cover_conflict = tk.StringVar(value="backup")
            for val, text in (("skip", "不替换"), ("over", "覆盖"),
                              ("backup", "替换 + .bak")):
                tk.Radiobutton(row, text=text, variable=self.var_cover_conflict,
                               value=val, font=FONT_SMALL, bg=pal["panel2"],
                               fg=pal["fg"],
                               selectcolor=pal["panel"]).pack(side="left", padx=(0, 8))
            self.var_cover_conflict_batch = tk.BooleanVar(value=False)
            tk.Checkbutton(row, text="本批", variable=self.var_cover_conflict_batch,
                           font=FONT_SMALL, bg=pal["panel2"], fg=pal["fg"],
                           selectcolor=pal["panel"]).pack(side="left", padx=(6, 0))

    def _build_replace(self, parent):
        import tkinter as tk
        from tkinter import ttk

        pal = self.pal
        items = self.job.get("items") or []
        nb = ttk.Notebook(parent)
        nb.pack(fill="both", expand=True)
        self.replace_vars: dict[str, object] = {}
        for it in items:
            key = str(it.get("key") or it.get("label") or "file")
            page = ttk.Frame(nb)
            nb.add(page, text=it.get("label") or key)
            self._build_replace_page(page, key, it)
        if not items:
            tk.Label(parent, text="没有需要替换的旧文件", font=FONT,
                     bg=pal["bg"], fg=pal["sub"]).pack(pady=20)
        self.var_batch = tk.BooleanVar(value=False)
        tk.Checkbutton(parent, text="本批全部使用此选择（本次运行内不再询问）",
                       variable=self.var_batch, font=FONT, bg=pal["bg"], fg=pal["fg"],
                       selectcolor=pal["panel"]).pack(anchor="w", pady=(6, 0))

    @staticmethod
    def _sash_middle(paned):
        """分栏初始位置自动放中间（否则一侧会被折叠，要手动拖）。"""
        def _once(_e=None):
            if getattr(paned, "_sash_done", False):
                return
            try:
                w = paned.winfo_width()
                if w > 200:
                    paned.sash_place(0, w // 2, 0)
                    paned._sash_done = True
            except Exception:                          # noqa: BLE001
                pass

        paned.bind("<Configure>", _once)
        paned.after(80, _once)

    def _build_replace_page(self, parent, key: str, it: dict):
        import tkinter as tk
        from tkinter import ttk

        pal = self.pal
        info = tk.Frame(parent, bg=pal["bg"])
        info.pack(fill="x", pady=2)
        path = str(it.get("path") or "")
        old = str(it.get("old") or "")
        new = str(it.get("new") or "")
        binary = bool(it.get("binary"))
        if key == "ttml" and not binary:
            old, new = self._xml_pretty(old), self._xml_pretty(new)
        tk.Label(info, text=f"目标：{path}", font=FONT_SMALL, fg=pal["sub"],
                 bg=pal["bg"], anchor="w").pack(fill="x")
        tk.Label(info, text=("二进制内容（仅显示说明）" if binary else
                             f"旧 {len(old.splitlines())} 行 / 新 {len(new.splitlines())} 行"),
                 font=FONT_SMALL, fg=pal["sub"], bg=pal["bg"], anchor="w").pack(fill="x")

        paned = tk.PanedWindow(parent, orient="horizontal", sashwidth=7, bd=0,
                               bg=pal["border"], sashrelief="flat")
        paned.pack(fill="both", expand=True, pady=(2, 2))
        left_box = tk.LabelFrame(paned, text="原始文件（当前）", bg=pal["bg"],
                                 fg=pal["fg"], bd=1, relief="groove", padx=2, pady=2)
        right_box = tk.LabelFrame(paned, text="将要替换（不同处高亮）", bg=pal["bg"],
                                  fg=pal["fg"], bd=1, relief="groove", padx=2, pady=2)
        paned.add(left_box, minsize=200, stretch="always")
        paned.add(right_box, minsize=200, stretch="always")
        self._sash_middle(paned)

        def _ro(box):
            wrap = tk.Frame(box, bg=pal["bg"])
            wrap.pack(fill="both", expand=True)
            txt = tk.Text(wrap, wrap="word", font=FONT_MONO, bg=pal["panel2"],
                          fg=pal["fg"], relief="flat", padx=6, pady=4,
                          highlightthickness=0)
            sb = ttk.Scrollbar(wrap, orient="vertical", command=txt.yview)
            txt.configure(yscrollcommand=sb.set)
            txt.pack(side="left", fill="both", expand=True)
            sb.pack(side="right", fill="y")
            return txt

        self._fill_diff(_ro(left_box), _ro(right_box), old, new, binary)

        var = tk.StringVar(value="backup")
        self.replace_vars[key] = var
        row = tk.Frame(parent, bg=pal["bg"])
        row.pack(fill="x", pady=(4, 0))
        for val, text in (("skip", "不替换"), ("over", "覆盖"),
                          ("backup", "替换 + .bak")):
            tk.Radiobutton(row, text=text, variable=var, value=val, font=FONT,
                           bg=pal["bg"], fg=pal["fg"],
                           selectcolor=pal["panel"]).pack(side="left", padx=(0, 14))
        tk.Label(row, text="替换 + .bak：旧文件改名为 x.bak / x.bak1 / x.bak2 …",
                 font=FONT_SMALL, fg=pal["sub"], bg=pal["bg"]).pack(side="left", padx=6)

    @staticmethod
    def _xml_pretty(text: str) -> str:
        return text.replace("><", ">\n<")

    def _fill_diff(self, left, right, old: str, new: str, binary: bool = False):
        import difflib

        cols = self._hl_colors()
        for txt, text in ((left, old), (right, new)):
            txt.configure(state="normal")
            txt.delete("1.0", "end")
            txt.insert("1.0", text)
            for tag in ("del", "add", "chg"):
                txt.tag_configure(tag, foreground=cols[tag])
            txt.configure(state="disabled")
        if binary:
            return
        sm = difflib.SequenceMatcher(None, old.splitlines(), new.splitlines())
        for op, i1, i2, j1, j2 in sm.get_opcodes():
            if op == "equal":
                continue
            tag = "chg" if op == "replace" else ("del" if op == "delete" else "add")
            if i2 > i1:
                left.tag_add(tag, f"{i1 + 1}.0", f"{i2}.end")
            if j2 > j1:
                right.tag_add(tag, f"{j1 + 1}.0", f"{j2}.end")

    # ---- 语法高亮 / 校验（只显示，不改内容）----
    def _hl_colors(self) -> dict:
        dark = theme.is_dark(self.cfg)
        return {
            "ts": "#6cb6ff" if dark else "#0b64c4",
            "meta": "#c792ea" if dark else "#7b2d8e",
            "tag": "#8fbcbb" if dark else "#0f6f62",
            "attr": "#ecc48d" if dark else "#9a5b00",
            "value": "#a3be8c" if dark else "#2e7d32",
            "err": "#ff6b6b" if dark else "#c62828",
            "warn": "#e0b050" if dark else "#a05a00",
            "del": "#ff8a8a" if dark else "#b71c1c",
            "add": "#7bd88f" if dark else "#1b5e20",
            "chg": "#ffd479" if dark else "#8a5a00",
            "err_bg": "#4a1c1c" if dark else "#ffdcdc",
            "warn_bg": "#463c1a" if dark else "#fff1c2",
            "ok": self.pal["ok"],
        }

    def _set_view(self, kind: str, txt, text: str, readonly: bool,
                  issues: list | None = None):
        txt.configure(state="normal")
        txt.delete("1.0", "end")
        txt.insert("1.0", text)
        self._highlight_text(kind, txt)
        if issues:
            self._mark_issues(kind, txt, issues)
        txt.edit_modified(False)
        txt.configure(state="disabled" if readonly else "normal")

    def _mark_issues(self, kind: str, txt, issues: list[tuple[str, int, str]]):
        """问题行整行标色：err 红底红字，warn 黄底黄字。"""
        cols = self._hl_colors()
        for tag in ("errline", "warnline"):
            txt.tag_remove(tag, "1.0", "end")
        txt.tag_configure("errline", background=cols["err_bg"],
                          foreground=cols["err"])
        txt.tag_configure("warnline", background=cols["warn_bg"],
                          foreground=cols["warn"])
        for level, line, _msg in issues:
            if not line or line < 1:
                continue
            tag = "errline" if level == "err" else "warnline"
            try:
                txt.tag_add(tag, f"{line}.0", f"{line + 1}.0")
            except Exception:                          # noqa: BLE001
                pass

    def _highlight_text(self, kind: str, txt):
        cols = self._hl_colors()
        for tag in ("ts", "meta", "tag", "attr", "value"):
            txt.tag_remove(tag, "1.0", "end")
            txt.tag_configure(tag, foreground=cols[tag])
        content = txt.get("1.0", "end-1c")
        for tag, start, end in self._hl_spans(kind, content):
            try:
                txt.tag_add(tag, f"1.0+{start}c", f"1.0+{end}c")
            except Exception:                          # noqa: BLE001
                pass

    @staticmethod
    def _hl_spans(kind: str, content: str) -> list[tuple[str, int, int]]:
        spans: list[tuple[str, int, int]] = []
        if kind == "lrc":
            ts = re.compile(r"^\[\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?\]")
            meta = re.compile(r"^\[[A-Za-z][A-Za-z0-9#_-]*:[^\]]*\]")
            pos = 0
            for line in content.split("\n"):
                m = ts.match(line)
                if m:
                    spans.append(("ts", pos, pos + m.end()))
                else:
                    mm = meta.match(line)
                    if mm:
                        spans.append(("meta", pos, pos + mm.end()))
                pos += len(line) + 1
            return spans
        for m in re.finditer(r"<[^>]+>", content):
            spans.append(("tag", m.start(), m.end()))
            base = m.start()
            for a in re.finditer(r'([\w:.-]+)(="[^"]*")', m.group(0)):
                spans.append(("attr", base + a.start(1), base + a.end(1)))
                spans.append(("value", base + a.start(2), base + a.end(2)))
        return spans

    def _on_edit_modified(self, kind: str):
        txt = self.work_views.get(kind)
        if txt is None or not txt.edit_modified():
            return
        txt.edit_modified(False)
        job = self._hl_job.get(kind)
        if job:
            try:
                self.root.after_cancel(job)
            except Exception:                          # noqa: BLE001
                pass
        self._hl_job[kind] = self.root.after(
            220, lambda k=kind: self._refresh_highlight(k))

    def _refresh_highlight(self, kind: str):
        txt = self.work_views.get(kind)
        if txt is None:
            return
        text = txt.get("1.0", "end-1c")
        self._highlight_text(kind, txt)
        issues = self._validate(kind, text)
        self._mark_issues(kind, txt, issues)

    def _validate(self, kind: str, text: str) -> list[tuple[str, int, str]]:
        """校验并显示 err/warn；只做高亮提示，不阻止保存、不改内容。"""
        issues: list[tuple[str, int, str]] = []
        if not text.strip():
            issues = [("warn", 0, "内容为空（该格式不会写入）")]
            self._show_issues(kind, issues)
            return issues
        if kind == "lrc":
            ts = re.compile(r"^\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")
            meta = re.compile(r"^\[[A-Za-z][A-Za-z0-9#_-]*:[^\]]*\]")
            prev, seen, n_ts = -1, {}, 0
            for i, line in enumerate(text.split("\n"), 1):
                if not line.strip():
                    continue
                m = ts.match(line)
                if m:
                    n_ts += 1
                    frac = int((m.group(3) or "0").ljust(3, "0")[:3])
                    t = int(m.group(1)) * 60000 + int(m.group(2)) * 1000 + frac
                    if t < prev:
                        issues.append(("warn", i, "时间戳倒退"))
                    prev = t
                    if t in seen:
                        issues.append(("warn", i, f"与第 {seen[t]} 行时间戳重复"))
                    seen.setdefault(t, i)
                elif meta.match(line):
                    continue
                elif line.lstrip().startswith("["):
                    issues.append(("warn", i, "无法识别的时间戳/标签格式"))
            if not n_ts:
                issues.append(("err", 0, "没有任何 [mm:ss] 时间戳行"))
        else:
            try:
                import xml.etree.ElementTree as ET
                root = ET.fromstring(text)
            except ET.ParseError as e:
                line = (getattr(e, "position", None) or (0, 0))[0]
                issues.append(("err", line, f"XML 解析失败：{e}"))
            except Exception as e:                     # noqa: BLE001
                issues.append(("err", 0, f"XML 解析失败：{e}"))
            else:
                ps = [el for el in root.iter() if el.tag.rsplit("}", 1)[-1] == "p"]
                if not ps:
                    issues.append(("warn", 0, "没有 <p> 歌词行"))
                # 按行定位缺少 begin/end 的 <p>，便于整行标黄
                for i, line in enumerate(text.splitlines(), 1):
                    bad = [m.group(0) for m in re.finditer(r"<p\b[^>]*>", line)
                           if "begin=" not in m.group(0) or "end=" not in m.group(0)]
                    if bad:
                        issues.append(("warn", i, f"这行 {len(bad)} 个 <p> 缺 begin/end"))
        self._show_issues(kind, issues)
        return issues

    def _show_issues(self, kind: str, issues: list[tuple[str, int, str]]):
        label = self.status_labels.get(kind)
        if label is None:
            return
        cols = self._hl_colors()
        if not issues:
            label.configure(text="✓ 校验：无问题", fg=cols["ok"])
            return
        level, line, msg = issues[0]
        more = f"（共 {len(issues)} 条）" if len(issues) > 1 else ""
        head = f"第 {line} 行：" if line else ""
        prefix = "✗" if level == "err" else "⚠"
        label.configure(text=f"{prefix} {head}{msg}{more}",
                        fg=cols["err"] if level == "err" else cols["warn"])

    def _restore(self, kind: str):
        key = self.edit_key.get(kind)
        if key is not None:
            self.edit_cache.pop(key, None)
        text = self.orig.get(kind, "")
        txt = self.work_views.get(kind)
        if txt is not None:
            issues = self._validate(kind, text)
            self._set_view(kind, txt, text, readonly=False, issues=issues)

    def _cache_key(self, kind: str) -> tuple:
        combo = self.combo_ttml if kind == "ttml" else self.combo_lrc
        label = combo.get() if combo is not None else ""
        col, _cand = self._selected_cand(kind)
        idx = self.sel.get(col.get("source", "") if col else "", 0)
        translate = bool(getattr(self, "var_translate", None) and self.var_translate.get())
        return (label, idx, translate)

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
            info = cand.get("info") or {}
            wh = (f"  {info.get('width')}×{info.get('height')}"
                  if info.get("width") else "")
            self.cover_label.configure(
                text=f"使用封面：{col.get('label', src)} / {cand.get('summary', '')}{wh}")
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

    def _refresh_preview(self, force: bool = False):
        if self.kind != "lyrics":
            return
        for kind in ("lrc", "ttml"):
            raw = self.raw_views.get(kind)
            work = self.work_views.get(kind)
            if raw is None or work is None:
                continue
            new_key = self._cache_key(kind)
            old_key = self.edit_key.get(kind)
            cur = work.get("1.0", "end-1c")
            if old_key is not None and cur != self.orig.get(kind, ""):
                self.edit_cache[old_key] = cur      # 切换来源时暂存编辑
            if not force and old_key == new_key:
                continue
            col, cand = self._selected_cand(kind)
            payload = (cand or {}).get("payload") or {}
            translate = bool(getattr(self, "var_translate", None) and self.var_translate.get())
            pkey = kind if translate else kind + "_plain"
            text = payload.get(pkey) or payload.get(kind) or ""
            self.orig[kind] = text
            self.edit_key[kind] = new_key
            shown = self.edit_cache.get(new_key)
            right = text if shown is None or shown == text else shown
            if right == text:
                self.edit_cache.pop(new_key, None)
            raw_issues = self._validate(kind, text)
            self._set_view(kind, raw, text, readonly=True, issues=raw_issues)
            self._set_view(kind, work, right, readonly=False)
            work_issues = self._validate(kind, right)
            self._mark_issues(kind, work, work_issues)

    def _collect_edits(self) -> dict:
        """工作区里改过的文本（与原文件不同才返回）。"""
        out = {}
        if self.kind != "lyrics":
            return out
        for kind in ("lrc", "ttml"):
            work = self.work_views.get(kind)
            if work is None:
                continue
            cur = work.get("1.0", "end-1c")
            if cur != self.orig.get(kind, ""):
                out[kind] = cur
        return out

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
                also: dict | None = None, edited: dict | None = None,
                choices: dict | None = None, batch: bool = False,
                conflict: dict | None = None):
        self.result = {"action": action, "picks": picks, "lazy": lazy}
        if fields:
            self.result["fields"] = fields
        if write is not None:
            self.result["write"] = write
        if also is not None:
            self.result["also"] = also
        if edited:
            self.result["edited"] = edited
        if choices is not None:
            self.result["choices"] = choices
        if batch:
            self.result["batch"] = True
        if conflict is not None:
            self.result["conflict"] = conflict
        try:
            self.out.parent.mkdir(parents=True, exist_ok=True)
            self.out.write_text(json.dumps(self.result, ensure_ascii=False), encoding="utf-8")
        except Exception as e:                            # noqa: BLE001
            print("写结果失败:", e, file=sys.stderr)
        self.root.destroy()

    def on_accept(self):
        lazy = bool(self.lazy_var.get())
        if self.kind == "replace":
            choices = {k: v.get() for k, v in getattr(self, "replace_vars", {}).items()}
            batch = bool(getattr(self, "var_batch", None) and self.var_batch.get())
            self._finish("accept", {}, choices=choices, batch=batch)
            return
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
        edited = self._collect_edits()
        conflict = None
        if self.kind == "lyrics" and getattr(self, "var_conflict", None) is not None:
            conflict = {"choice": self.var_conflict.get(),
                        "batch": bool(self.var_conflict_batch.get())}
        if self.kind == "cover" and getattr(self, "var_cover_conflict", None) is not None:
            conflict = {"choice": self.var_cover_conflict.get(),
                        "batch": bool(self.var_cover_conflict_batch.get())}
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
            self._finish("accept", picks, lazy=True, write=write, also=also,
                         edited=edited, conflict=conflict)
            return
        if self.kind == "lyrics":
            self._finish("accept", {
                "ttml": self._pick_by_label(self.combo_ttml, "ttml"),
                "lrc": self._pick_by_label(self.combo_lrc, "lrc"),
            }, write=write, also=also, edited=edited, conflict=conflict)
        else:
            self._finish("accept", self._default_picks(), conflict=conflict)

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

    def _drop_topmost(self):
        try:
            self.root.attributes("-topmost", False)
        except Exception:                            # noqa: BLE001
            pass

    def _bind_keys(self):
        self.root.bind("<Return>", lambda _e: self.on_accept())
        self.root.bind("<Escape>", lambda _e: self.on_skip())

    def _image_preview(self, parent, path: str, size: int = 300):
        import tkinter as tk
        try:
            bg = parent.cget("bg")
        except Exception:                              # noqa: BLE001
            bg = self.pal["panel"]
        try:
            from PIL import Image, ImageTk
            im = Image.open(path)
            im.thumbnail((size, size))
            self._imgs = getattr(self, "_imgs", [])
            photo = ImageTk.PhotoImage(im)
            self._imgs.append(photo)
            tk.Label(parent, image=photo, bg=bg).pack(pady=4, padx=4)
            return
        except Exception:                              # noqa: BLE001
            pass
        tk.Label(parent, text=f"[图片] {path}", font=FONT_SMALL, fg=self.pal["sub"],
                 bg=bg).pack(anchor="w")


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
    if job.get("kind") == "replace":
        items = job.get("items") or []
        print("\n旧文件替换（无 GUI 回退：默认全部不替换）")
        for it in items:
            print(f"  {it.get('label') or it.get('key')}: {it.get('path')}")
        return {"action": "accept",
                "choices": {str(it.get("key")): "skip" for it in items},
                "batch": True}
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
        if job.get("kind") == "replace":
            result = {"action": "accept",
                      "choices": {str(it.get("key")): "backup"
                                  for it in job.get("items") or []},
                      "batch": True}
            out.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
            return 0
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
