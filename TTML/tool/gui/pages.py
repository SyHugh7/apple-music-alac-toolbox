"""pages.py — 三个功能页：歌词 / 封面 / 元数据。"""
from __future__ import annotations

import json
import queue
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import lyrics_core as core

from musiclib import actions
from musiclib import config as C
from musiclib import cover as COV
from musiclib import job as J
from musiclib import lyrics as L
from musiclib import meta as META

from . import scanstate as SS
from .filters import FilterBar

COLUMNS = {
    "lyrics": (("title", "标题", 320), ("artist", "艺术家", 180),
               ("dur", "时长", 60), ("lrc", "LRC", 60), ("ttml", "TTML", 60),
               ("state", "状态", 220)),
    "cover": (("title", "标题", 320), ("artist", "艺术家", 180),
              ("cover", "封面", 70), ("state", "状态", 220)),
    "meta": (("title", "标题", 300), ("artist", "艺术家", 170),
             ("album", "专辑", 300), ("date", "日期", 90),
             ("cover", "封面", 60), ("state", "状态", 220)),
}


class BasePage(ttk.Frame):
    page_key = ""

    def __init__(self, master, app):
        super().__init__(master, padding=8)
        self.app = app
        self.cfg = app.cfg
        self.songs: list = []
        self.iid_of: dict[int, str] = {}
        self.status_of: dict[int, str] = {}
        self.busy = False
        self._sort_col: str | None = None
        self._sort_rev = False
        self._sort_idx: dict[str, int] = {}

    # ---- 扫描状态留存 ----
    def make_scan_time(self, parent):
        self.scan_time_var = tk.StringVar(value="上次扫描：-")
        ttk.Label(parent, textvariable=self.scan_time_var,
                  foreground="#888").pack(side="left", padx=(6, 0))

    def mark_scan(self, root):
        if not self.page_key:
            return
        ts = time.strftime("%m-%d %H:%M")
        if getattr(self, "scan_time_var", None) is not None:
            self.scan_time_var.set(f"上次扫描：{ts} · {len(self.songs)} 首")
        SS.save(self.page_key, root, self.songs)

    def restore_scan(self) -> bool:
        if not self.page_key:
            return False
        data = SS.load(self.page_key)
        if not data:
            return False
        songs = SS.songs_from_state(data)
        if not songs:
            if getattr(self, "scan_time_var", None) is not None:
                self.scan_time_var.set("上次扫描：文件已不存在")
            return False
        self.songs = songs
        if getattr(self, "root_var", None) is not None and data.get("root"):
            self.root_var.set(str(data["root"]))
        self.refresh()
        at = str(data.get("at") or "")
        show = at[5:] if len(at) > 5 else at
        if getattr(self, "scan_time_var", None) is not None:
            self.scan_time_var.set(f"上次扫描：{show} · {len(songs)} 首")
        self.log(f"已恢复上次扫描结果：{len(songs)} 首（{at}）；点「扫描」可刷新")
        return True

    def log(self, msg: str):
        self.app.log(msg)

    def make_tree(self, parent, kind: str) -> ttk.Treeview:
        cols = COLUMNS[kind]
        wrap = ttk.Frame(parent)
        wrap.pack(fill="both", expand=True, pady=(4, 4))
        tree = ttk.Treeview(wrap, columns=[c[0] for c in cols], show="headings",
                            selectmode="extended")
        for idx, (key, label, width) in enumerate(cols):
            tree.heading(key, text=label,
                         command=lambda k=key, i=idx: self._sort_by(k, i))
            self._sort_idx[key] = idx
            tree.column(key, width=width, anchor="w" if key in ("title", "artist", "album", "state")
                        else "center", stretch=key in ("title", "artist", "album", "state"))
        vs = ttk.Scrollbar(wrap, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vs.set)
        tree.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")
        tree.tag_configure("done", background="#eafaef")
        tree.tag_configure("warn", background="#fff6d5")
        tree.tag_configure("fail", background="#fff3e0")
        return tree

    def _sort_by(self, key: str, _idx: int):
        if self._sort_col == key:
            self._sort_rev = not self._sort_rev
        else:
            self._sort_col, self._sort_rev = key, False
        self.refresh()

    def fill_tree(self, rows: list[tuple]) -> None:
        selected = {id(s) for s in self.songs
                    if self.iid_of.get(id(s)) in set(self.tree.selection())}
        if self._sort_col in self._sort_idx:
            i = self._sort_idx[self._sort_col]
            rows = sorted(rows, key=lambda r: str(r[1][i]), reverse=self._sort_rev)
        self.tree.delete(*self.tree.get_children())
        self.iid_of.clear()
        for song, values in rows:
            iid = self.tree.insert("", "end", values=values)
            self.iid_of[id(song)] = iid
            if id(song) in selected:
                self.tree.selection_add(iid)

    def selected(self) -> list:
        iids = set(self.tree.selection())
        out = []
        for s in self.songs:
            if self.iid_of.get(id(s)) in iids:
                out.append(s)
        return out

    def select_visible(self):
        for s in self.songs:
            iid = self.iid_of.get(id(s))
            if iid and self.tree.exists(iid):
                self.tree.selection_add(iid)

    def select_none(self):
        self.tree.selection_remove(*self.tree.selection())

    def invert(self):
        cur = set(self.tree.selection())
        for iid in self.tree.get_children():
            if iid in cur:
                self.tree.selection_remove(iid)
            else:
                self.tree.selection_add(iid)

    def set_row(self, song, values: tuple, tag: str = ""):
        self.status_of[id(song)] = tag or "done"

        def _do():
            iid = self.iid_of.get(id(song))
            if not iid:
                return
            self.tree.item(iid, values=values, tags=(tag,) if tag else ())
        self.app.call_in_main(_do)

    def begin_task(self, what: str = "任务") -> bool:
        if self.busy or getattr(self.app, "busy", False):
            self.log(f"正在{what}中（检索/确认窗口），请等当前任务结束")
            return False
        self.busy = True
        self.app.busy = True
        return True

    def end_task(self):
        self.busy = False
        self.app.busy = False

    def task_error(self, e):
        self.end_task()
        self.log(f"任务失败: {e}")

    def start_pipeline(self, songs, retrieve, process, what: str = "批量处理"):
        """边检索边出确认窗口：检索线程继续跑，主线程逐个处理已就绪的歌。"""
        if not self.begin_task(what):
            return
        self.app.stop_flag = False
        self._pipe_q: queue.Queue = queue.Queue()
        self._pipe_process = process
        self._pipe_n = len(songs)
        self._pipe_confirming = False
        self.pbar.configure(maximum=max(1, len(songs)), value=0)
        self.log(f"开始 {len(songs)} 首：检索到一首就弹一首，确认时后台继续检索后面的…")
        self.app.async_run(lambda: self._pipe_worker(songs, retrieve),
                           done=lambda _r: None, err=self.task_error)
        self.after(80, self._pipe_poll)

    def _pipe_worker(self, songs, retrieve):
        for i, song in enumerate(songs, 1):
            if self.app.stop_flag:
                break
            self.app.call_in_main(lambda v=i: self.pbar.configure(value=v))
            self.log(f"[检索 {i}/{len(songs)}] {song.title} — {song.artist}")
            try:
                bundle = retrieve(song)
            except Exception as e:                   # noqa: BLE001
                self.log(f"    检索失败: {e}")
                bundle = None
            if self.app.stop_flag:
                break
            self._pipe_q.put((i, song, bundle))
        self._pipe_q.put(None)

    def _pipe_poll(self):
        if not self.busy or not getattr(self, "_pipe_q", None):
            return
        if self.app.stop_flag and not self._pipe_confirming:
            self.end_task()
            self.refresh()
            return
        if self._pipe_confirming:
            self.after(100, self._pipe_poll)
            return
        try:
            item = self._pipe_q.get_nowait()
        except queue.Empty:
            self.after(100, self._pipe_poll)
            return
        if item is None:
            self.end_task()
            self.refresh()
            return
        i, song, bundle = item
        self._pipe_confirming = True
        try:
            self.log(f"[确认 {i}/{self._pipe_n}] {song.title} — {song.artist}")
            if bundle is None:
                self.log("    这首歌检索失败，跳过")
            else:
                self._pipe_process(song, bundle)
            self.app.call_in_main(lambda v=i: self.pbar.configure(value=v))
        except Exception as e:                       # noqa: BLE001
            self.log(f"    处理失败: {e}")
        finally:
            self._pipe_confirming = False
            self.after(30, self._pipe_poll)

    def root_dir(self, default_key: str = "music_roots") -> Path:
        var = getattr(self, "root_var", None)
        raw = var.get().strip() if var is not None else ""
        if raw:
            return Path(raw.split(";")[0].strip())
        roots = self.cfg["paths"].get(default_key) or self.cfg["paths"].get("music_roots") or []
        return Path(roots[0]) if roots else Path.home()


# ------------------------------------------------------------------ 歌词
class LyricsPage(BasePage):
    page_key = "lyrics"

    def __init__(self, master, app):
        super().__init__(master, app)
        self._build()

    def _build(self):
        bar = ttk.Frame(self)
        bar.pack(fill="x")
        ttk.Label(bar, text="目录").pack(side="left")
        self.root_var = tk.StringVar(value=(self.cfg["paths"].get("music_roots") or [""])[0])
        ttk.Entry(bar, textvariable=self.root_var, width=58).pack(side="left", padx=4)
        ttk.Button(bar, text="浏览…", command=self.browse).pack(side="left")
        ttk.Button(bar, text="扫描", command=self.scan).pack(side="left", padx=6)
        self.make_scan_time(bar)
        self.count_var = tk.StringVar(value="未扫描")
        ttk.Label(bar, textvariable=self.count_var).pack(side="left", padx=8)

        self.filters = FilterBar(self, "lyrics", self.refresh)
        self.filters.pack(fill="x", pady=4)
        fbar = ttk.Frame(self)
        fbar.pack(fill="x", pady=(0, 4))
        ttk.Button(fbar, text="全选可见", command=self.select_visible).pack(side="left")
        ttk.Button(fbar, text="全不选", command=self.select_none).pack(side="left", padx=4)
        ttk.Button(fbar, text="反选", command=self.invert).pack(side="left", padx=4)
        ttk.Button(fbar, text="只选缺 TTML", command=self.select_missing).pack(side="left", padx=4)

        self.tree = self.make_tree(self, "lyrics")

        opt = ttk.LabelFrame(self, text="抓取选项", padding=6)
        opt.pack(fill="x", pady=4)
        self.src_vars = {}
        for src, label in (("am", "Apple Music"), ("netease", "网易云"),
                           ("qq", "QQ"), ("kugou", "酷狗"), ("amll", "AMLL")):
            v = tk.BooleanVar(value=src in (self.cfg["sources"].get("ttml") or []))
            self.src_vars[src] = v
            ttk.Checkbutton(opt, text=label, variable=v).pack(side="left", padx=(0, 8))
        self.var_lrc = tk.BooleanVar(value=bool(self.cfg["behavior"].get("write_lrc", True)))
        self.var_ttml = tk.BooleanVar(value=bool(self.cfg["behavior"].get("write_ttml", True)))
        ttk.Checkbutton(opt, text="写 .lrc", variable=self.var_lrc).pack(side="left", padx=(12, 4))
        ttk.Checkbutton(opt, text="写 .ttml", variable=self.var_ttml).pack(side="left")
        ttk.Label(opt, text="确认页").pack(side="left", padx=(16, 2))
        self.var_confirm = tk.StringVar(value=self.cfg["behavior"].get("confirm", "always"))
        ttk.Combobox(opt, textvariable=self.var_confirm, width=10, state="readonly",
                     values=["always", "multiple", "manual"]).pack(side="left")
        ttk.Button(opt, text="源排序…", command=self.app.open_priority).pack(side="right")
        self.order_label = ttk.Label(opt, text="", foreground="#666")
        self.order_label.pack(side="right", padx=8)
        self.update_order_label()

        beh = ttk.Frame(opt)
        beh.pack(fill="x", pady=(6, 0))
        ttk.Label(beh, text="对每首执行：").pack(side="left")
        self.var_do_lyrics = tk.BooleanVar(value=True)
        self.var_also_cover = tk.BooleanVar(value=False)
        self.var_also_meta = tk.BooleanVar(value=False)
        ttk.Checkbutton(beh, text="抓歌词", variable=self.var_do_lyrics).pack(side="left", padx=(0, 10))
        ttk.Checkbutton(beh, text="补封面", variable=self.var_also_cover).pack(side="left", padx=(0, 10))
        ttk.Checkbutton(beh, text="还原元数据", variable=self.var_also_meta).pack(side="left")

        act = ttk.Frame(self)
        act.pack(fill="x", pady=4)
        ttk.Button(act, text="开始抓取（选中/全部）", command=self.start).pack(side="left")
        ttk.Button(act, text="停止", command=self.stop).pack(side="left", padx=6)
        ttk.Button(act, text="换候选…", command=self.pick).pack(side="left", padx=6)
        self.pbar = ttk.Progressbar(act, mode="determinate", length=240)
        self.pbar.pack(side="right")
        self.restore_scan()

    def update_order_label(self):
        order = list(self.cfg["sources"].get("ttml") or [])
        self.order_label.configure(text=("顺序：" + " → ".join(order)) if order else "顺序：-")

    def browse(self):
        d = filedialog.askdirectory(initialdir=str(self.root_dir()))
        if d:
            self.root_var.set(d)

    def set_root(self, d: str):
        self.root_var.set(d)

    def scan(self):
        if not self.begin_task("扫描/抓取"):
            return
        root = Path(self.root_var.get())
        out = Path(self.app.out_var.get()) if self.app.out_var.get() else None
        self.app.async_run(lambda: core.scan(root, out),
                           done=self._scan_done,
                           err=self.task_error)

    def _scan_done(self, songs):
        self.end_task()
        self._on_scanned(songs)

    def _on_scanned(self, songs):
        self.songs = songs
        self.refresh()
        self.mark_scan(self.root_var.get())
        self.log(f"扫描完成：{len(songs)} 首")

    def _visible(self):
        return [s for s in self.songs
                if self.filters.match(s, self.status_of.get(id(s), ""))]

    def refresh(self):
        rows = []
        for s in self._visible():
            has_lrc = bool(s.lrc and s.lrc.exists())
            has_ttml = bool(s.ttml and s.ttml.exists())
            rows.append((s, (s.title, s.artist, f"{s.duration / 1000:.0f}s",
                             "✔" if has_lrc else "", "✔" if has_ttml else "",
                             s.status)))
        self.fill_tree(rows)
        self.count_var.set(f"{len(rows)} / {len(self.songs)} 首")

    def select_missing(self):
        self.tree.selection_remove(*self.tree.selection())
        for s in self._visible():
            iid = self.iid_of.get(id(s))
            if iid and not (s.ttml and s.ttml.exists()):
                self.tree.selection_add(iid)

    def stop(self):
        self.app.stop_flag = True
        self.log("收到停止请求…")

    def _enabled_sources(self):
        enabled = {s for s, v in self.src_vars.items() if v.get()}
        order = [s for s in (self.cfg["sources"].get("ttml") or []) if s in enabled]
        return order or list(enabled)

    def _apply_opts(self):
        b = self.app.cfg["behavior"]
        b["write_lrc"] = self.var_lrc.get()
        b["write_ttml"] = self.var_ttml.get()
        b["confirm"] = self.var_confirm.get()

    def start(self):
        songs = self.selected() or self._visible()
        if not songs:
            messagebox.showinfo("提示", "没有可处理的歌")
            return
        self.app.conflict_decisions = {}
        self._apply_opts()
        sources = self._enabled_sources()
        confirm = self.var_confirm.get()
        do_lyrics = self.var_do_lyrics.get()
        also_cover = self.var_also_cover.get()
        also_meta = self.var_also_meta.get()
        if not do_lyrics and not (also_cover or also_meta):
            messagebox.showinfo("提示", "至少勾选一项：抓歌词 / 补封面 / 还原元数据")
            return
        cfg = self.app.cfg
        http = self.app.http

        def retrieve(song):
            bundle = {}
            if do_lyrics:
                bundle["lyrics"] = L.collect(
                    song, cfg, http=http, sources=sources, log=self.log)
            if also_cover:
                bundle["covers"] = COV.find_covers(song, cfg, http, log=self.log)
            if also_meta:
                hits = META.collect_meta(song, cfg, http, log=self.log)
                bundle["meta"] = META.build_fields(song, hits, cfg) if hits else []
            return bundle

        self.start_pipeline(
            songs, retrieve,
            lambda song, bundle: self._process_bundle(
                song, bundle, do_lyrics, also_cover, also_meta, confirm),
            "批量抓取")

    def _process_bundle(self, song, bundle, do_lyrics, also_cover, also_meta, confirm):
        status = ""
        if do_lyrics:
            entries = bundle.get("lyrics") or []
            if not entries:
                self.log("    没有歌词候选")
                status = "没有歌词候选"
            else:
                job = J.build_lyrics_job(song, entries, self.app.cfg)
                need = (confirm == "always"
                        or (confirm == "multiple" and len(entries) > 2))
                result = J.run_confirm(job, self.app.cfg) if need else {
                    "action": "accept", "picks": job["defaults"]}
                if result.get("action") != "accept":
                    self.log("    已跳过歌词")
                    status = "已跳过歌词"
                else:
                    ttml_e, lrc_e = J.select_entries(entries, result)
                    flags = result.get("write") or {}
                    cf = result.get("conflict") or {}
                    written = L.write_lyrics(
                        song, self.app.cfg, ttml_e, lrc_e, log=self.log,
                        enabled=flags or None,
                        translate=bool(flags.get("translate", True)),
                        overrides=result.get("edited"),
                        decisions=getattr(self.app, "conflict_decisions", None),
                        conflict_choice=cf.get("choice"),
                        conflict_batch=bool(cf.get("batch")))
                    status = (f"{ttml_e.source if ttml_e else '-'} / "
                              f"{lrc_e.source if lrc_e else '-'}")
                    self.log(f"    ✓ {status} → "
                             + ", ".join(p.name for p in written))
        if also_cover:
            entries = bundle.get("covers") or []
            if not entries:
                self.log("    没有封面候选")
                status = (status + " 封面无候选").strip()
            else:
                actions.apply_cover(song, self.app.cfg, self.app.http,
                                    log=self.log, entries=entries,
                                    decisions=getattr(self.app, "conflict_decisions", None))
                status = (status + " +封面").strip()
        if also_meta:
            fields = bundle.get("meta") or []
            if not fields:
                self.log("    没有元数据候选")
                status = (status + " 元数据无候选").strip()
            else:
                actions.apply_meta_fields(song, self.app.cfg, fields, log=self.log)
                status = (status + " +元数据").strip()
        if status:
            self.set_row(song, (song.title, song.artist,
                                f"{song.duration / 1000:.0f}s",
                                "", "", status), "done")

    def pick(self):
        songs = self.selected()
        if len(songs) != 1:
            messagebox.showinfo("换候选", "请只选中一首歌")
            return
        if not self.begin_task("换候选"):
            return
        self.app.conflict_decisions = {}
        song = songs[0]
        self.app.async_run(
            lambda: L.collect(song, self.app.cfg, http=self.app.http,
                              sources=self._enabled_sources(), per_source=5, log=self.log),
            done=lambda entries: self._pick_done(song, entries),
            err=self.task_error)

    def _pick_done(self, song, entries):
        self.end_task()
        if not entries:
            messagebox.showinfo("换候选", "没有候选")
            return
        job = J.build_lyrics_job(song, entries, self.app.cfg)
        result = J.run_confirm(job, self.app.cfg)
        if result.get("action") != "accept":
            return
        ttml_e, lrc_e = J.select_entries(entries, result)
        flags = result.get("write") or {}
        cf = result.get("conflict") or {}
        written = L.write_lyrics(song, self.app.cfg, ttml_e, lrc_e,
                                 log=self.log, force=True, enabled=flags or None,
                                 translate=bool(flags.get("translate", True)),
                                 overrides=result.get("edited"),
                                 decisions=getattr(self.app, "conflict_decisions", None),
                                 conflict_choice=cf.get("choice"),
                                 conflict_batch=bool(cf.get("batch")))
        self.log("已写入：" + ", ".join(str(p) for p in written))
        self.refresh()


# ------------------------------------------------------------------ 封面
class CoverPage(BasePage):
    page_key = "cover"

    def __init__(self, master, app):
        super().__init__(master, app)
        self._build()

    def _build(self):
        bar = ttk.Frame(self)
        bar.pack(fill="x")
        ttk.Label(bar, text="目录").pack(side="left")
        default = (self.cfg["paths"].get("lx_roots") or self.cfg["paths"].get("music_roots") or [""])[0]
        self.root_var = tk.StringVar(value=default)
        ttk.Entry(bar, textvariable=self.root_var, width=58).pack(side="left", padx=4)
        ttk.Button(bar, text="浏览…", command=self.browse).pack(side="left")
        ttk.Button(bar, text="扫描", command=self.scan).pack(side="left", padx=6)
        self.make_scan_time(bar)
        self.count_var = tk.StringVar(value="未扫描")
        ttk.Label(bar, textvariable=self.count_var).pack(side="left", padx=8)

        self.filters = FilterBar(self, "cover", self.refresh)
        self.filters.pack(fill="x", pady=4)
        fbar = ttk.Frame(self)
        fbar.pack(fill="x", pady=(0, 4))
        ttk.Button(fbar, text="全选可见", command=self.select_visible).pack(side="left")
        ttk.Button(fbar, text="全不选", command=self.select_none).pack(side="left", padx=4)
        ttk.Button(fbar, text="反选", command=self.invert).pack(side="left", padx=4)
        self.var_file = tk.BooleanVar(
            value=bool((self.cfg.get("behavior") or {}).get("cover_file", False)))
        ttk.Checkbutton(fbar, text="同时写封面文件（平铺目录用 <歌名>.cover.jpg）",
                        variable=self.var_file).pack(side="left", padx=16)
        self.var_auto = tk.BooleanVar(value=False)
        ttk.Checkbutton(fbar, text="自动选第一张（不弹确认）", variable=self.var_auto).pack(side="left")

        self.tree = self.make_tree(self, "cover")

        act = ttk.Frame(self)
        act.pack(fill="x", pady=4)
        ttk.Button(act, text="补全选中（逐首确认）", command=lambda: self.start(True)).pack(side="left")
        ttk.Button(act, text="批量自动", command=lambda: self.start(False)).pack(side="left", padx=6)
        ttk.Button(act, text="停止", command=lambda: setattr(self.app, "stop_flag", True)).pack(side="left")
        ttk.Button(act, text="清理共用 cover.*", command=self.cleanup_covers).pack(side="left", padx=6)
        self.pbar = ttk.Progressbar(act, mode="determinate", length=240)
        self.pbar.pack(side="right")
        self.restore_scan()

    def browse(self):
        d = filedialog.askdirectory(initialdir=str(self.root_dir("lx_roots")))
        if d:
            self.root_var.set(d)

    def scan(self):
        if not self.begin_task("扫描/补封面"):
            return
        root = Path(self.root_var.get())
        self.app.async_run(lambda: core.scan(root), done=self._scan_done,
                           err=self.task_error)

    def _scan_done(self, songs):
        self.end_task()
        self._on_scan(songs)

    def _on_scan(self, songs):
        self.songs = songs
        self.refresh()
        self.mark_scan(self.root_var.get())
        self.log(f"扫描完成：{len(songs)} 首（无封面 {sum(1 for s in songs if not COV.has_cover(s.audio))}）")

    def refresh(self):
        rows = []
        for s in self._visible_songs():
            has = COV.has_cover(s.audio)
            rows.append((s, (s.title, s.artist, "有" if has else "无", "")))
        self.fill_tree(rows)
        self.count_var.set(f"{len(rows)} / {len(self.songs)} 首")

    def start(self, interactive: bool):
        songs = self.selected() or self._visible_songs()
        if not songs:
            messagebox.showinfo("提示", "没有可处理的歌")
            return
        self.app.conflict_decisions = {}
        auto = self.var_auto.get()
        also_file = self.var_file.get()
        cfg = self.app.cfg
        http = self.app.http

        def retrieve(song):
            return COV.find_covers(song, cfg, http, log=self.log)

        def process(song, entries):
            self._process_cover(song, entries, interactive, auto, also_file)

        self.start_pipeline(songs, retrieve, process, "批量补封面")

    def _visible_songs(self):
        return [s for s in self.songs
                if self.filters.match(s, self.status_of.get(id(s), ""), COV.has_cover)]

    def cleanup_covers(self):
        root = Path(self.root_var.get())
        if not root.exists():
            messagebox.showerror("清理", f"目录不存在：{root}")
            return
        if not messagebox.askyesno(
                "清理共用封面",
                "将把平铺目录里的 cover.jpg / cover.png 移到备份目录。\n"
                "内嵌封面（每个音频里的 covr/APIC）不受影响。\n"
                "这些歌之后需要重新补封面。继续？"):
            return
        if not self.begin_task("清理封面"):
            return
        try:
            moved = COV.cleanup_shared_covers(root, log=self.log)
            self.app.log(f"清理完成：移走 {moved} 个共用封面")
        finally:
            self.end_task()
        self.scan()

    def _process_cover(self, song, entries, interactive, auto_first, also_file):
        entries = entries or []
        if not entries:
            self.log("    没找到封面")
            self.set_row(song, (song.title, song.artist,
                                "有" if COV.has_cover(song.audio) else "无",
                                "没找到"), "fail")
            return
        columns = COV.build_cover_columns(entries)
        auto = auto_first or not interactive
        choice = None
        if auto:
            picks = {"cover": COV.best_cover_pick(columns, entries)}
        else:
            job = J.build_cover_job(song, columns, self.app.cfg)
            result = J.run_confirm(job, self.app.cfg)
            if result.get("action") != "accept":
                self.log("    已跳过")
                return
            picks = result.get("picks") or {}
            choice = (result.get("conflict") or {}).get("choice")
        decision = actions.cover_decision(
            song, self.app.cfg,
            getattr(self.app, "conflict_decisions", None),
            False, log=self.log, choice=choice)
        ok, msg = COV.apply_cover_pick(song, columns, picks.get("cover") or {},
                                       self.app.cfg, self.app.http,
                                       also_file=also_file, log=self.log,
                                       decision=decision)
        self.log("    " + msg)
        tag = "done" if ok else "fail"
        self.set_row(song, (song.title, song.artist,
                            "有" if COV.has_cover(song.audio) else "无",
                            msg[:50]), tag)


class MetaPage(BasePage):
    page_key = "meta"

    def __init__(self, master, app):
        super().__init__(master, app)
        self._build()

    def _build(self):
        bar = ttk.Frame(self)
        bar.pack(fill="x")
        ttk.Label(bar, text="目录").pack(side="left")
        default = (self.cfg["paths"].get("am_roots") or self.cfg["paths"].get("music_roots") or [""])[0]
        self.root_var = tk.StringVar(value=default)
        ttk.Entry(bar, textvariable=self.root_var, width=58).pack(side="left", padx=4)
        ttk.Button(bar, text="浏览…", command=self.browse).pack(side="left")
        ttk.Button(bar, text="扫描", command=self.scan).pack(side="left", padx=6)
        self.make_scan_time(bar)
        ttk.Button(bar, text="用 LX 目录", command=lambda: self._quick_dir("lx_roots")).pack(
            side="left", padx=(0, 4))
        ttk.Button(bar, text="用 AM 目录", command=lambda: self._quick_dir("am_roots")).pack(side="left")
        self.count_var = tk.StringVar(value="未扫描")
        ttk.Label(bar, textvariable=self.count_var).pack(side="left", padx=8)

        self.filters = FilterBar(self, "meta", self.refresh)
        self.filters.pack(fill="x", pady=4)
        fbar = ttk.Frame(self)
        fbar.pack(fill="x", pady=(0, 4))
        ttk.Button(fbar, text="全选可见", command=self.select_visible).pack(side="left")
        ttk.Button(fbar, text="全不选", command=self.select_none).pack(side="left", padx=4)
        ttk.Button(fbar, text="反选", command=self.invert).pack(side="left", padx=4)
        self.var_rename = tk.BooleanVar(value=False)
        ttk.Checkbutton(fbar, text="同时重命名音频 + .lrc/.ttml", variable=self.var_rename).pack(
            side="left", padx=12)

        self.tree = self.make_tree(self, "meta")

        act = ttk.Frame(self)
        act.pack(fill="x", pady=4)
        ttk.Button(act, text="还原选中（逐首确认）", command=lambda: self.start(True)).pack(side="left")
        ttk.Button(act, text="批量应用默认", command=lambda: self.start(False)).pack(side="left", padx=6)
        ttk.Button(act, text="回滚选中", command=self.rollback).pack(side="left", padx=6)
        ttk.Button(act, text="检查格式", command=self.check_formats).pack(side="left", padx=6)
        self.pbar = ttk.Progressbar(act, mode="determinate", length=240)
        self.pbar.pack(side="right")
        self.restore_scan()

    def browse(self):
        d = filedialog.askdirectory(initialdir=str(self.root_dir("am_roots")))
        if d:
            self.root_var.set(d)

    def _quick_dir(self, key: str):
        roots = self.cfg["paths"].get(key) or []
        if roots:
            self.root_var.set(roots[0])

    def scan(self):
        if not self.begin_task("扫描/元数据"):
            return
        root = Path(self.root_var.get())
        self.app.async_run(lambda: [s for s in core.scan(root)
                                    if s.audio.suffix.lower() in (".m4a", ".mp3", ".flac")],
                           done=self._scan_done, err=self.task_error)

    def _scan_done(self, songs):
        self.end_task()
        self._on_scan(songs)

    def _on_scan(self, songs):
        self.songs = songs
        self.refresh()
        self.mark_scan(self.root_var.get())
        self.log(f"扫描完成：{len(songs)} 首")

    def refresh(self):
        rows = []
        for s in self._visible_songs():
            tags = META.read_full_tags(s.audio)
            rows.append((s, (s.title, s.artist, s.album, tags.get("date", ""),
                             "有" if COV.has_cover(s.audio) else "无", "")))
        self.fill_tree(rows)
        self.count_var.set(f"{len(rows)} / {len(self.songs)} 首")

    def start(self, interactive: bool):
        songs = self.selected() or self._visible_songs()
        if not songs:
            messagebox.showinfo("提示", "没有可处理的歌")
            return
        self.app.conflict_decisions = {}
        rename = self.var_rename.get()
        cfg = self.app.cfg
        http = self.app.http

        def retrieve(song):
            hits = META.collect_meta(song, cfg, http, log=self.log)
            return META.build_fields(song, hits, cfg) if hits else []

        def process(song, fields):
            self._process_meta(song, fields, interactive, rename)

        self.start_pipeline(songs, retrieve, process, "批量还原元数据")

    def _visible_songs(self):
        return [s for s in self.songs
                if self.filters.match(s, self.status_of.get(id(s), ""))]

    def _process_meta(self, song, fields, interactive, rename):
        fields = fields or []
        if not fields:
            self.log("    没有候选")
            return
        if interactive:
            job = J.build_meta_job(song, fields, self.app.cfg)
            result = J.run_confirm(job, self.app.cfg)
            if result.get("action") != "accept":
                self.log("    已跳过")
                return
            picked = result.get("fields") or {}
        else:
            picked = {}
            for f in fields:
                cand = next((c for c in f["candidates"] if c.get("checked")), None)
                if cand:
                    picked[f["key"]] = {"source": cand["source"], "value": cand["value"]}
        if not picked:
            self.log("    没有勾选字段")
            return
        cover_decision = "over"
        if (picked.get("cover") or {}).get("value"):
            cover_decision = actions.cover_decision(
                song, self.app.cfg,
                getattr(self.app, "conflict_decisions", None),
                False, log=self.log)
        for line in META.apply_fields(song, picked, self.app.cfg,
                                      rename=rename, log=self.log,
                                      cover_decision=cover_decision):
            self.log("    " + line)
        self.set_row(song, (song.title, song.artist, song.album, "", "", "已更新"), "done")


    def check_formats(self):
        """检查元数据/封面/文件名格式（只报告，不改）。"""
        from musiclib import checkmeta as CM

        songs = self.selected() or self._visible_songs()
        if not songs:
            messagebox.showinfo("检查格式", "没有可检查的歌")
            return
        bad = 0
        for s in songs:
            r = CM.check_file(Path(s.audio))
            if r["errors"] or r["warnings"]:
                bad += 1
                self.log(f"  {Path(s.audio).name}: err={r['errors']} warn={r['warnings']}")
                for i in r["issues"]:
                    self.log(f"    [{i['level']}] {i['field']}: {i['msg']}")
                tag = "fail" if r["errors"] else "warn"
            else:
                self.log(f"  {Path(s.audio).name}: 正常")
                tag = "done"
            iid = self.iid_of.get(id(s))
            vals = self.tree.item(iid, "values") if iid else ()
            if vals:
                self.set_row(s, tuple(vals), tag)
        self.log(f"检查完成：{bad}/{len(songs)} 个需要处理")

    def rollback(self):
        songs = self.selected()
        if not songs:
            messagebox.showinfo("回滚", "请选中要回滚的歌")
            return
        ok = 0
        for song in songs:
            audio = Path(song.audio)
            bak = audio.parent / (audio.name + ".namerestore.json")
            if not bak.exists():
                self.log(f"  没有备份：{audio.name}")
                continue
            try:
                data = json.loads(bak.read_text(encoding="utf-8"))
                old = data.get("old_tags") or {}
                target = Path(data.get("new_path") or audio)
                if not target.exists():
                    target = audio
                from mutagen import File as MFile
                f = MFile(str(target), easy=True)
                if f:
                    for key, tag in (("title", "title"), ("artist", "artist"),
                                     ("album", "album"), ("date", "date"),
                                     ("track", "tracknumber"), ("disc", "discnumber")):
                        if old.get(key):
                            f[tag] = [old[key]]
                    f.save()
                new_path = data.get("new_path")
                old_path = Path(data.get("old_path") or audio)
                if new_path and Path(new_path).exists() and not old_path.exists():
                    for suf in ("", ".lrc", ".ttml"):
                        src = Path(new_path).with_suffix(suf) if suf else Path(new_path)
                        dst = old_path.with_suffix(suf) if suf else old_path
                        if src.exists() and not dst.exists():
                            src.rename(dst)
                ok += 1
            except Exception as e:                   # noqa: BLE001
                self.log(f"  回滚失败 {audio.name}: {e}")
        self.log(f"回滚完成：{ok}/{len(songs)}")
        self.refresh()

