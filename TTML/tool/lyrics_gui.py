"""lyrics_gui.py — 逐字歌词（TTML）批量抓取工具 · tkinter 图形界面

启动：双击 run_gui.bat  或  python lyrics_gui.py
"""
from __future__ import annotations

import csv
import os
import queue
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

sys.path.insert(0, str(Path(__file__).parent))
import lyrics_core as core          # noqa: E402

APP_DIR = Path(__file__).resolve().parent
DEFAULT_ROOT = Path(r"D:\music")
DEFAULT_OUT = Path(r"D:\Music\TTML")
CONFIG = APP_DIR / "config.json"

COLS = ("sel", "title", "artist", "dur", "fmt", "has_lrc", "has_ttml", "state")
HEAD = {"sel": "✔", "title": "标题", "artist": "艺术家", "dur": "时长", "fmt": "格式",
        "has_lrc": "LRC", "has_ttml": "TTML", "state": "状态"}
WIDTH = {"sel": 34, "title": 260, "artist": 170, "dur": 54, "fmt": 48,
         "has_lrc": 48, "has_ttml": 56, "state": 300}


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("逐字歌词 TTML 工具  ·  NetEase + Kugou")
        self.geometry("1180x760")
        self.songs: list[core.Song] = []
        self.checked: set[int] = set()
        self.selected_iid: str | None = None
        self.queue: queue.Queue = queue.Queue()
        self.worker: threading.Thread | None = None
        self.stop_flag = threading.Event()
        self.force_cand: dict[int, core.Candidate] = {}
        self.rows: dict[int, str] = {}          # song index -> iid
        self.cfg = self.load_cfg()
        self._build_ui()
        self.after(120, self.pump)
        if self.cfg.get("root"):
            self.var_root.set(self.cfg["root"])
            self.scan_async()

    # ------------------------------------------------------------------ config
    def load_cfg(self) -> dict:
        try:
            import json
            return json.loads(CONFIG.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def save_cfg(self) -> None:
        import json
        data = {
            "root": self.var_root.get(),
            "out": self.var_out.get(),
            "next_to_song": self.var_next.get(),
            "overwrite": self.var_over.get(),
            "min_score": self.var_score.get(),
            "throttle": self.var_throttle.get(),
            "proxy": self.var_proxy.get(),
            "src_netease": self.var_ne.get(),
            "src_kugou": self.var_kg.get(),
            "src_qq": self.var_qq.get(),
            "ign_score": self.var_ign_score.get(),
            "ign_quality": self.var_ign_quality.get(),
            "estimate": self.var_estimate.get(),
        }
        try:
            CONFIG.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    # ---------------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("vista")
        except Exception:
            pass
        style.configure("Treeview", rowheight=23)
        style.configure("Hint.TLabel", foreground="#666")

        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        ttk.Label(top, text="音乐根目录").pack(side="left")
        self.var_root = tk.StringVar(value=str(DEFAULT_ROOT))
        ttk.Entry(top, textvariable=self.var_root, width=58).pack(side="left", padx=6)
        ttk.Button(top, text="浏览…", command=self.browse_root).pack(side="left")
        ttk.Button(top, text="扫描", command=self.scan_async).pack(side="left", padx=6)
        ttk.Label(top, text="聚合输出目录").pack(side="left", padx=(18, 0))
        self.var_out = tk.StringVar(value=str(DEFAULT_OUT))
        ttk.Entry(top, textvariable=self.var_out, width=30).pack(side="left", padx=6)
        ttk.Button(top, text="浏览…", command=self.browse_out).pack(side="left")

        # filters —— 可任意交叉组合：缺TTML/有TTML + 有LRC/无LRC + 关键字
        bar = ttk.Frame(self, padding=(8, 0, 8, 6))
        bar.pack(fill="x")
        self.var_f_missing = tk.BooleanVar(value=True)
        self.var_f_have = tk.BooleanVar(value=True)
        self.var_f_lrc_yes = tk.BooleanVar(value=True)
        self.var_f_lrc_no = tk.BooleanVar(value=True)
        self.var_f_warn = tk.BooleanVar(value=False)
        ttk.Label(bar, text="筛选").pack(side="left", padx=(0, 6))
        for text, var in (("缺 TTML", self.var_f_missing), ("有 TTML", self.var_f_have),
                          ("有 LRC", self.var_f_lrc_yes), ("无 LRC", self.var_f_lrc_no)):
            ttk.Checkbutton(bar, text=text, variable=var, command=self.refresh).pack(side="left", padx=(0, 8))
        ttk.Checkbutton(bar, text="只看 ⚠", variable=self.var_f_warn,
                        command=self.refresh).pack(side="left", padx=(0, 8))
        ttk.Button(bar, text="缺TTML+有LRC", command=self.preset_missing_with_lrc).pack(side="left", padx=(4, 4))
        ttk.Button(bar, text="缺TTML+无LRC", command=self.preset_missing_without_lrc).pack(side="left", padx=(0, 12))
        ttk.Label(bar, text="关键字").pack(side="left", padx=(0, 4))
        self.var_kw = tk.StringVar()
        e = ttk.Entry(bar, textvariable=self.var_kw, width=22)
        e.pack(side="left")
        e.bind("<KeyRelease>", lambda _e: self.refresh())
        ttk.Button(bar, text="全选", command=lambda: self.select_all(True)).pack(side="left", padx=(12, 2))
        ttk.Button(bar, text="全不选", command=lambda: self.select_all(False)).pack(side="left", padx=2)
        ttk.Button(bar, text="反选", command=self.invert).pack(side="left", padx=2)
        ttk.Button(bar, text="只选缺 TTML", command=lambda: self.select_missing()).pack(side="left", padx=2)
        self.lbl_count = ttk.Label(bar, text="未扫描", style="Hint.TLabel")
        self.lbl_count.pack(side="right")

        # table
        wrap = ttk.Frame(self)
        wrap.pack(fill="both", expand=True, padx=8)
        self.tree = ttk.Treeview(wrap, columns=COLS, show="headings", selectmode="extended")
        for c in COLS:
            self.tree.heading(c, text=HEAD[c])
            self.tree.column(c, width=WIDTH[c], anchor="w" if c in ("title", "artist", "state") else "center",
                             stretch=c in ("title", "artist", "state"))
        vs = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vs.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")
        self.tree.bind("<Button-1>", self.on_click)
        self.tree.bind("<Double-1>", self.on_double)
        self.tree.tag_configure("done", background="#eafaef")
        self.tree.tag_configure("warn", background="#fff6d5")
        self.tree.tag_configure("fail", background="#fff3e0")

        # options
        opt = ttk.LabelFrame(self, text="选项", padding=8)
        opt.pack(fill="x", padx=8, pady=6)
        self.var_next = tk.BooleanVar(value=True)
        ttk.Checkbutton(opt, text="写入歌曲同目录", variable=self.var_next).grid(row=0, column=0, sticky="w")
        self.var_over = tk.BooleanVar(value=False)
        ttk.Checkbutton(opt, text="覆盖已有 TTML", variable=self.var_over).grid(row=0, column=1, sticky="w", padx=12)
        self.var_ne = tk.BooleanVar(value=True)
        ttk.Checkbutton(opt, text="网易云 yrc", variable=self.var_ne).grid(row=0, column=2, sticky="w", padx=12)
        self.var_kg = tk.BooleanVar(value=True)
        ttk.Checkbutton(opt, text="酷狗 KRC", variable=self.var_kg).grid(row=0, column=3, sticky="w", padx=12)
        self.var_qq = tk.BooleanVar(value=True)
        ttk.Checkbutton(opt, text="QQ QRC", variable=self.var_qq).grid(row=0, column=4, sticky="w", padx=12)
        self.var_am = tk.BooleanVar(value=False)
        ttk.Checkbutton(opt, text="Apple Music（token）", variable=self.var_am).grid(
            row=2, column=8, sticky="w", padx=12, pady=(6, 0))
        ttk.Label(opt, text="最低匹配分").grid(row=0, column=5, sticky="e", padx=(24, 4))
        self.var_score = tk.StringVar(value="0.62")
        ttk.Entry(opt, textvariable=self.var_score, width=6).grid(row=0, column=6, sticky="w")
        ttk.Label(opt, text="节流(秒)").grid(row=0, column=7, sticky="e", padx=(16, 4))
        self.var_throttle = tk.StringVar(value="1.2")
        ttk.Entry(opt, textvariable=self.var_throttle, width=6).grid(row=0, column=8, sticky="w")
        ttk.Label(opt, text="代理").grid(row=1, column=0, sticky="e", pady=(6, 0))
        self.var_proxy = tk.StringVar(value=self.cfg.get("proxy", ""))
        ttk.Entry(opt, textvariable=self.var_proxy, width=30).grid(row=1, column=1, columnspan=3,
                                                                  sticky="w", pady=(6, 0))
        ttk.Label(opt, text="例: http://127.0.0.1:10090  (留空=不用代理)", style="Hint.TLabel").grid(
            row=1, column=4, columnspan=5, sticky="w", pady=(6, 0))
        self.var_ign_score = tk.BooleanVar(value=False)
        ttk.Checkbutton(opt, text="忽略匹配分（低置信度也下）", variable=self.var_ign_score).grid(
            row=2, column=0, columnspan=3, sticky="w", pady=(6, 0))
        self.var_ign_quality = tk.BooleanVar(value=False)
        ttk.Checkbutton(opt, text="跳过质量闸门（时长/时间轴异常也写）", variable=self.var_ign_quality).grid(
            row=2, column=3, columnspan=2, sticky="w", pady=(6, 0))
        self.var_estimate = tk.BooleanVar(value=False)
        ttk.Checkbutton(opt, text="无源时按行估算逐字（⚠ 近似）", variable=self.var_estimate).grid(
            row=2, column=5, columnspan=3, sticky="w", pady=(6, 0))

        # actions
        act = ttk.Frame(self, padding=(8, 0))
        act.pack(fill="x")
        self.btn_start = ttk.Button(act, text="开始抓取选中歌曲", command=self.start)
        self.btn_start.pack(side="left")
        self.btn_stop = ttk.Button(act, text="停止", command=self.stop, state="disabled")
        self.btn_stop.pack(side="left", padx=6)
        ttk.Button(act, text="换候选…", command=self.pick_candidate_dialog).pack(side="left", padx=(12, 0))
        ttk.Button(act, text="强行抓取(忽略分数/质检)", command=self.start_forced).pack(side="left", padx=6)
        ttk.Button(act, text="打开所在文件夹", command=self.open_folder).pack(side="left", padx=6)
        ttk.Button(act, text="播放", command=self.play).pack(side="left")
        ttk.Button(act, text="导出报告", command=self.export_report).pack(side="left", padx=6)
        ttk.Button(act, text="还原原名…", command=self.restore_names_dialog).pack(side="left", padx=(12, 6))
        self.pbar = ttk.Progressbar(act, mode="determinate", length=260)
        self.pbar.pack(side="right")

        # log
        logf = ttk.LabelFrame(self, text="日志", padding=4)
        logf.pack(fill="both", padx=8, pady=8)
        self.txt = tk.Text(logf, height=9, wrap="word", state="disabled",
                           bg="#101418", fg="#cfe3d4", insertbackground="#cfe3d4")
        self.txt.pack(side="left", fill="both", expand=True)
        ts = ttk.Scrollbar(logf, orient="vertical", command=self.txt.yview)
        self.txt.configure(yscrollcommand=ts.set)
        ts.pack(side="right", fill="y")

    # ------------------------------------------------------------------ helpers
    def log(self, msg: str) -> None:
        self.queue.put(("log", msg))

    def browse_root(self) -> None:
        p = filedialog.askdirectory(initialdir=self.var_root.get() or str(DEFAULT_ROOT))
        if p:
            self.var_root.set(p)
            self.scan_async()

    def browse_out(self) -> None:
        p = filedialog.askdirectory(initialdir=self.var_out.get() or str(DEFAULT_OUT))
        if p:
            self.var_out.set(p)

    def http(self) -> core.Http:
        proxy = self.var_proxy.get().strip()
        if not proxy:
            env = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or ""
            proxy = env
        return core.Http(proxy=proxy)

    # ------------------------------------------------------------------- scan
    def scan_async(self) -> None:
        root = Path(self.var_root.get())
        if not root.exists():
            messagebox.showerror("错误", f"目录不存在：{root}")
            return
        self.log(f"扫描 {root} …")
        out = Path(self.var_out.get()) if self.var_out.get() else None

        def work():
            try:
                songs = core.scan(root, out)
                self.queue.put(("scanned", songs))
            except Exception as e:                     # noqa: BLE001
                self.queue.put(("log", f"扫描失败: {e}"))

        threading.Thread(target=work, daemon=True).start()

    def on_scanned(self, songs: list[core.Song]) -> None:
        self.songs = songs
        self.checked = {i for i, s in enumerate(songs) if not (s.ttml and s.ttml.exists())}
        self.force_cand.clear()
        self.refresh()
        self.log(f"扫描完成：{len(songs)} 首，其中缺 TTML {len(self.checked)} 首")

    # ------------------------------------------------------------------ table
    def refresh(self) -> None:
        kw = self.var_kw.get().strip().lower()
        f_miss, f_have = self.var_f_missing.get(), self.var_f_have.get()
        f_ly, f_ln = self.var_f_lrc_yes.get(), self.var_f_lrc_no.get()
        only_warn = self.var_f_warn.get()
        # 某一维两个都不勾 = 不限（避免“只勾有 TTML”导致列表空掉）
        ttml_any = not (f_miss or f_have)
        lrc_any = not (f_ly or f_ln)
        self.tree.delete(*self.tree.get_children())
        self.rows.clear()
        visible: list[int] = []
        shown = 0
        for i, s in enumerate(self.songs):
            has_ttml = bool(s.ttml and s.ttml.exists())
            has_lrc = bool(s.lrc)
            if not ttml_any:
                if has_ttml and not f_have:
                    continue
                if (not has_ttml) and not f_miss:
                    continue
            if not lrc_any:
                if has_lrc and not f_ly:
                    continue
                if (not has_lrc) and not f_ln:
                    continue
            if only_warn and not s.warn:
                continue
            if kw and kw not in f"{s.title} {s.artist} {s.album}".lower():
                continue
            visible.append(i)
        # 过滤后：被隐藏的行不再算“已选”，勾选状态与列表保持一致
        self.checked &= set(visible)
        for i in visible:
            s = self.songs[i]
            has_ttml = bool(s.ttml and s.ttml.exists())
            dur = f"{s.duration/1000:.0f}s" if s.duration else "?"
            state = s.status
            if i in self.force_cand:
                state = f"手动: {self.force_cand[i].label}"
            if s.warn:
                tag = ("warn",)
            elif has_ttml:
                tag = ("done",)
            else:
                tag = ()
            iid = self.tree.insert("", "end", values=(
                "☑" if i in self.checked else "☐", s.title, s.artist, dur,
                s.audio.suffix.lstrip("."), "✔" if s.lrc else "—",
                ("✔ ⚠" if s.warn else "✔") if has_ttml else "—", state), tags=tag)
            self.rows[i] = iid
            shown += 1
        hint = " · 某一维未勾选=不限" if (ttml_any or lrc_any) else ""
        nwarn = sum(1 for s in self.songs if s.warn)
        self.lbl_count.config(text=f"显示 {shown} / 共 {len(self.songs)} 首 · 已选 {len(self.checked)}"
                                  f" · ⚠{nwarn}{hint}")

    def row_of(self, iid: str) -> int | None:
        for i, v in self.rows.items():
            if v == iid:
                return i
        return None

    def on_click(self, event):
        if self.tree.identify_region(event.x, event.y) != "cell":
            return
        if self.tree.identify_column(event.x) != "#1":
            return
        iid = self.tree.identify_row(event.y)
        i = self.row_of(iid)
        if i is None:
            return
        if i in self.checked:
            self.checked.discard(i)
        else:
            self.checked.add(i)
        self.tree.set(iid, "sel", "☑" if i in self.checked else "☐")
        self.lbl_count.config(text=f"共 {len(self.songs)} 首 · 已选 {len(self.checked)}")

    def on_double(self, _event):
        sel = self.tree.selection()
        if sel:
            self.pick_candidate_dialog()

    def select_all(self, on: bool) -> None:
        self.checked = set(self.rows) if on else set()
        self.refresh()

    def invert(self) -> None:
        self.checked = set(self.rows) - self.checked
        self.refresh()

    def select_missing(self) -> None:
        self.checked = {i for i in self.rows if not (self.songs[i].ttml and self.songs[i].ttml.exists())}
        self.refresh()

    def preset_missing_with_lrc(self) -> None:
        self.var_f_missing.set(True)
        self.var_f_have.set(False)
        self.var_f_lrc_yes.set(True)
        self.var_f_lrc_no.set(False)
        self.refresh()
        self.checked = {i for i in self.rows
                        if not (self.songs[i].ttml and self.songs[i].ttml.exists()) and self.songs[i].lrc}
        self.refresh()
        self.log(f"筛选：缺 TTML + 有 LRC → {len(self.checked)} 首，已全选")

    def preset_missing_without_lrc(self) -> None:
        self.var_f_missing.set(True)
        self.var_f_have.set(False)
        self.var_f_lrc_yes.set(False)
        self.var_f_lrc_no.set(True)
        self.refresh()
        self.checked = {i for i in self.rows
                        if not (self.songs[i].ttml and self.songs[i].ttml.exists()) and not self.songs[i].lrc}
        self.refresh()
        self.log(f"筛选：缺 TTML + 无 LRC → {len(self.checked)} 首，已全选")

    def current_song(self) -> core.Song | None:
        sel = self.tree.selection()
        if sel:
            i = self.row_of(sel[0])
            if i is not None:
                return self.songs[i]
        return None

    # ----------------------------------------------------------------- actions
    def options(self) -> core.Options:
        outs = []
        if self.var_out.get().strip():
            outs.append(Path(self.var_out.get().strip()))
        sources = []
        if self.var_ne.get():
            sources.append("netease")
        if self.var_kg.get():
            sources.append("kugou")
        if self.var_qq.get():
            sources.append("qq")
        if self.var_am.get():
            sources.append("am")
        try:
            score = float(self.var_score.get())
        except ValueError:
            score = 0.62
        try:
            throttle = float(self.var_throttle.get())
        except ValueError:
            throttle = 1.2
        return core.Options(out_dirs=outs, skip_existing=not self.var_over.get(),
                            min_score=score, throttle=throttle, proxy=self.var_proxy.get().strip(),
                            sources=tuple(sources) or ("netease",), write_next_to_song=self.var_next.get(),
                            ignore_score=self.var_ign_score.get(),
                            ignore_quality=self.var_ign_quality.get(),
                            estimate=self.var_estimate.get())

    def start_forced(self) -> None:
        if not messagebox.askyesno("强行抓取",
                                   "将忽略匹配分并在必要时跳过质量闸门，\n可能写入版本不符/时间轴异常的歌词。\n\n继续？"):
            return
        self.var_ign_score.set(True)
        self.var_ign_quality.set(True)
        self.var_over.set(True)
        self.start()

    def start(self) -> None:
        if self.worker and self.worker.is_alive():
            return
        if not self.songs:
            messagebox.showinfo("提示", "先扫描目录")
            return
        targets = [i for i in sorted(self.checked) if i in self.rows]
        if not targets:
            messagebox.showinfo("提示", "没有勾选任何歌曲")
            return
        opt = self.options()
        http = self.http()
        self.save_cfg()
        self.stop_flag.clear()
        self.btn_start.config(state="disabled")
        self.btn_stop.config(state="normal")
        self.pbar.config(maximum=len(targets), value=0)
        results: list[tuple[str, str, str, str, str]] = []

        def work():
            ok = 0
            for n, i in enumerate(targets, 1):
                if self.stop_flag.is_set():
                    self.log("⏹ 已停止")
                    break
                song = self.songs[i]
                self.queue.put(("progress", n))
                self.log(f"[{n}/{len(targets)}] {song.artist} - {song.title}")
                try:
                    status, detail = core.process(song, opt, http,
                                                  log=lambda m: self.log("   " + m),
                                                  force_candidate=self.force_cand.get(i))
                except Exception as e:                 # noqa: BLE001
                    status, detail = "error", f"{type(e).__name__}: {e}"
                    self.log(f"   ⚠ {detail}")
                if status == "written":
                    ok += 1
                    self.log(f"   ✅ {detail}")
                    if song.ttml is None:
                        song.ttml = song.audio.with_suffix(".ttml")
                else:
                    mark = "○" if status == "exists" else "✗"
                    self.log(f"   {mark} {status}: {detail}")
                results.append((song.title, song.artist, status, detail, str(song.audio)))
                self.queue.put(("rowstate", (i, status, detail)))
                time.sleep(opt.throttle)
            self.queue.put(("done", (ok, len(targets), results)))

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def stop(self) -> None:
        self.stop_flag.set()

    def pump(self) -> None:
        try:
            while True:
                kind, payload = self.queue.get_nowait()
                if kind == "log":
                    self.txt.configure(state="normal")
                    self.txt.insert("end", payload + "\n")
                    self.txt.see("end")
                    self.txt.configure(state="disabled")
                elif kind == "scanned":
                    self.on_scanned(payload)
                elif kind == "progress":
                    self.pbar.config(value=payload)
                elif kind == "rowstate":
                    i, status, detail = payload
                    iid = self.rows.get(i)
                    if iid:
                        self.tree.set(iid, "state", f"{status}: {detail}"[:120])
                        if status == "written":
                            if "⚠" in detail:
                                self.tree.set(iid, "has_ttml", "✔ ⚠")
                                tag = ("warn",)
                            else:
                                tag = ("done",)
                        elif status == "exists":
                            tag = ("warn",) if self.songs[i].warn else ("done",)
                        else:
                            tag = ("fail",)
                        self.tree.item(iid, tags=tag)
                elif kind == "done":
                    ok, total, results = payload
                    self.btn_start.config(state="normal")
                    self.btn_stop.config(state="disabled")
                    self.log(f"完成：成功 {ok} / {total}")
                    self.scan_async()
                    self.write_report(results)
        except queue.Empty:
            pass
        self.after(120, self.pump)

    def write_report(self, rows) -> None:
        if not rows:
            return
        out = Path(self.var_out.get() or APP_DIR)
        (out / "reports").mkdir(parents=True, exist_ok=True)
        p = out / "reports" / f"lyrics-report-{datetime.now():%Y%m%d-%H%M%S}.csv"
        with p.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["标题", "艺术家", "结果", "详情", "音频路径"])
            w.writerows(rows)
        self.log(f"报告 → {p}")

    def export_report(self) -> None:
        out = Path(self.var_out.get() or APP_DIR)
        (out / "reports").mkdir(parents=True, exist_ok=True)
        p = out / "reports" / f"lyrics-scan-{datetime.now():%Y%m%d-%H%M%S}.csv"
        with p.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["标题", "艺术家", "专辑", "时长(s)", "格式", "LRC", "TTML", "状态", "路径"])
            for s in self.songs:
                w.writerow([s.title, s.artist, s.album, f"{s.duration/1000:.0f}", s.audio.suffix,
                            "有" if s.lrc else "无", "有" if (s.ttml and s.ttml.exists()) else "无",
                            s.status, str(s.audio)])
        self.log(f"扫描报告 → {p}")
        messagebox.showinfo("导出完成", str(p))

    def open_folder(self) -> None:
        s = self.current_song()
        target = Path(s.audio).parent if s else Path(self.var_root.get())
        subprocess.Popen(["explorer", str(target)])

    def play(self) -> None:
        s = self.current_song()
        if s:
            os.startfile(str(s.audio))            # noqa: S606

    # ------------------------------------------------------- 还原歌曲原名
    def restore_names_dialog(self) -> None:
        """把英文/罗马音的歌名元数据还原成原语言名（可写标签、可改文件名，带备份可回滚）"""
        import restore_names as RN
        sel = [self.songs[self.row_of(x)] for x in self.tree.selection() if self.row_of(x) is not None]
        targets = sel or [self.songs[i] for i in sorted(self.rows)]
        if not targets:
            messagebox.showinfo("提示", "先扫描曲库")
            return
        # 直连优先（这几个接口直连可用）；只有手填了代理才走代理
        http = core.Http(proxy=self.var_proxy.get().strip(), retries=2, timeout=15)

        win = tk.Toplevel(self)
        win.title(f"还原原名 — 待处理 {len(targets)} 首")
        win.geometry("1020x560")
        info = ttk.Label(win, text="正在联网猜原名…（可在曲库根目录下先扫描完再用）", padding=8,
                         style="Hint.TLabel")
        info.pack(anchor="w")
        wrap = ttk.Frame(win)
        wrap.pack(fill="both", expand=True, padx=8)
        cols = ("sel", "cur", "new", "artist", "src", "file")
        head = {"sel": "✔", "cur": "现标题", "new": "拟还原标题", "artist": "拟还原艺术家",
                "src": "来源/分数", "file": "拟文件名"}
        width = {"sel": 34, "cur": 260, "new": 240, "artist": 150, "src": 110, "file": 240}
        tv = ttk.Treeview(wrap, columns=cols, show="headings", height=16)
        for c in cols:
            tv.heading(c, text=head[c])
            tv.column(c, width=width[c], anchor="w" if c != "sel" else "center")
        vs = ttk.Scrollbar(wrap, orient="vertical", command=tv.yview)
        tv.configure(yscrollcommand=vs.set)
        tv.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")

        props: list[tuple[core.Song, RN.Proposal, Path]] = []
        chk: set[int] = set()

        def toggle(event):
            if tv.identify_column(event.x) != "#1":
                return
            iid = tv.identify_row(event.y)
            if not iid:
                return
            i = tv.index(iid)
            if i in chk:
                chk.discard(i)
            else:
                chk.add(i)
            tv.set(iid, "sel", "☑" if i in chk else "☐")

        tv.bind("<Button-1>", toggle)

        def work():
            providers = {"netease": core.Netease, "qq": core.Qq, "kugou": core.Kugou}
            for n, song in enumerate(targets, 1):
                if n % 5 == 1:
                    self.after(0, lambda n=n: info.config(text=f"正在联网猜原名… {n}/{len(targets)}"))
                try:
                    p = RN.propose(song, http, providers)
                except Exception as e:                             # noqa: BLE001
                    self.log(f"[还原] {song.title}: {e}")
                    continue
                if not p.changed:
                    continue
                dst = RN.target_name(song, p)
                props.append((song, p, dst))

            def fill():
                tv.delete(*tv.get_children())
                chk.clear()
                for i, (song, p, dst) in enumerate(props):
                    tv.insert("", "end", values=(
                        "☐", song.title, p.new_title, p.new_artist or song.artist,
                        f"{p.source} {p.score:.2f}", dst.name if dst != song.audio else "（不改名）"))
                    chk.add(i)
                info.config(text=f"共 {len(props)} 首可还原（全部默认勾选，点首列可取消）")
                for iid in tv.get_children():
                    tv.set(iid, "sel", "☑")
            self.after(0, fill)

        threading.Thread(target=work, daemon=True).start()

        opt_bar = ttk.Frame(win, padding=8)
        opt_bar.pack(fill="x")
        var_tags = tk.BooleanVar(value=True)
        var_files = tk.BooleanVar(value=False)
        ttk.Checkbutton(opt_bar, text="改写音频标签(title/artist)", variable=var_tags).pack(side="left")
        ttk.Checkbutton(opt_bar, text="同时重命名文件（含 .lrc/.ttml）", variable=var_files).pack(side="left", padx=12)
        ttk.Label(opt_bar, text="都会写 <音频>.namerestore.json 备份，可用 --restore 回滚",
                  style="Hint.TLabel").pack(side="left", padx=8)

        def apply_now():
            picked = [props[i] for i in sorted(chk) if i < len(props)]
            if not picked:
                messagebox.showinfo("提示", "没有勾选任何歌曲")
                return
            if not messagebox.askyesno("确认", f"将处理 {len(picked)} 首"
                                               f"{'，并重命名文件' if var_files.get() else '，只改标签'}。继续？"):
                return

            def run():
                ok = 0
                for song, p, dst in picked:
                    try:
                        old = RN.audio_tags(song.audio)
                        if var_tags.get():
                            RN.apply_tags(song, p)
                        new = RN.audio_tags(song.audio)
                        if var_files.get():
                            good, msg = RN.rename_all(song, p)
                            RN.write_backup(song, old, new, song.audio, dst if good else None)
                            self.log(f"[还原] {song.title} → {p.new_title} | {msg}")
                        else:
                            RN.write_backup(song, old, new, song.audio, None)
                            self.log(f"[还原标签] {song.title} → {p.new_title} / {p.new_artist or song.artist}")
                        ok += 1
                    except Exception as e:                         # noqa: BLE001
                        self.log(f"[还原失败] {song.title}: {e}")
                self.queue.put(("log", f"还原完成：{ok}/{len(picked)} 首"))
                self.queue.put(("scanned", core.scan(Path(self.var_root.get()),
                                                     Path(self.var_out.get()) if self.var_out.get() else None)))
            threading.Thread(target=run, daemon=True).start()
            win.destroy()

        bar = ttk.Frame(win, padding=8)
        bar.pack(fill="x")
        ttk.Button(bar, text="应用勾选项", command=apply_now).pack(side="left")
        ttk.Button(bar, text="关闭", command=win.destroy).pack(side="left", padx=6)

    # ---------------------------------------------------- manual candidate pick
    def pick_candidate_dialog(self) -> None:
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("提示", "先在表格里选中一行")
            return
        i = self.row_of(sel[0])
        if i is None:
            return
        song = self.songs[i]
        opt = self.options()
        http = self.http()
        win = tk.Toplevel(self)
        win.title(f"选择候选 — {song.title}")
        win.geometry("760x420")
        ttk.Label(win, text=f"{song.title} / {song.artist}   ({song.duration/1000:.0f}s)",
                  padding=8).pack(anchor="w")
        # 搜索关键词（可手填：原名/日文名/罗马音都行）
        kw_bar = ttk.Frame(win, padding=(8, 0, 8, 6))
        kw_bar.pack(fill="x")
        ttk.Label(kw_bar, text="搜索关键词").pack(side="left")
        aliases = core.load_aliases()
        var_kw2 = tk.StringVar(value=aliases.get(str(song.audio), f"{song.title} {song.artist}".strip()))
        ent = ttk.Entry(kw_bar, textvariable=var_kw2, width=52)
        ent.pack(side="left", padx=6)
        ttk.Button(kw_bar, text="搜索", command=lambda: start_search()).pack(side="left")
        ttk.Label(kw_bar, text="(改成日文原名/中文名命中率更高；选中后会自动记住)",
                  style="Hint.TLabel").pack(side="left", padx=8)

        lb = tk.Listbox(win, font=("Consolas", 10))
        lb.pack(fill="both", expand=True, padx=8)
        info = ttk.Label(win, text="正在搜索…", padding=6, style="Hint.TLabel")
        info.pack(anchor="w")
        state = {"cands": [], "kw": ""}

        def start_search():
            kw = var_kw2.get().strip() or f"{song.title} {song.artist}".strip()
            state["kw"] = kw
            info.config(text=f"正在搜索 “{kw}” …")
            lb.delete(0, "end")

            def run():
                cands: list[core.Candidate] = []
                for src in opt.sources:
                    try:
                        prov = {"netease": core.Netease, "kugou": core.Kugou, "qq": core.Qq}.get(src)
                        if prov:
                            cands += prov(http).search(kw)
                    except Exception as e:             # noqa: BLE001
                        self.log(f"   [{src}] {e}")
                best, ranked = core.pick_best(cands, song.title, song.artist, song.duration)
                state["cands"] = ranked[:30]
                def fill():
                    lb.delete(0, "end")
                    for c in ranked[:30]:
                        lb.insert("end", c.label)
                    info.config(text=f"共 {len(ranked)} 个候选（双击使用）")
                self.after(0, fill)

            threading.Thread(target=run, daemon=True).start()

        def use():
            s2 = lb.curselection()
            if not s2:
                return
            cand = state["cands"][s2[0]]
            self.force_cand[i] = cand
            default_kw = f"{song.title} {song.artist}".strip()
            if state["kw"] and state["kw"] != default_kw:
                core.save_alias(song.audio, state["kw"])
                self.log(f"已记住关键词：“{state['kw']}”（{song.title}）")
            self.log(f"手动候选：{cand.label}")
            win.destroy()
            self.refresh()

        bar = ttk.Frame(win, padding=8)
        bar.pack(fill="x")
        ttk.Button(bar, text="使用此候选", command=use).pack(side="left")
        ttk.Button(bar, text="清除记住的关键词",
                   command=lambda: (core.save_alias(song.audio, ""), self.log("已清除关键词"))).pack(side="left", padx=6)
        ttk.Button(bar, text="关闭", command=win.destroy).pack(side="left", padx=6)
        lb.bind("<Double-1>", lambda _e: use())
        ent.bind("<Return>", lambda _e: start_search())
        start_search()


if __name__ == "__main__":
    app = App()
    app.mainloop()
