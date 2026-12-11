"""app.py — 主窗口（Fluent 风格不复用，纯 ttk Notebook）。"""
from __future__ import annotations

import queue
import threading
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from musiclib import config as C
from musiclib import theme
from musiclib.http import Http

from .pages import CoverPage, LyricsPage, MetaPage

SOURCE_CHOICES = ["am", "itunes", "netease", "qq", "kugou", "amll"]


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Apple Music 工具集 — 歌词 / 封面 / 元数据")
        self.geometry("1320x860")
        self.minsize(980, 640)
        try:
            ttk.Style(self).theme_use("vista")
        except Exception:                            # noqa: BLE001
            pass

        self.cfg = C.load()
        self.pal = theme.apply(self, self.cfg)
        self.http = Http(proxy=(self.cfg.get("behavior") or {}).get("proxy", ""))
        self._logq: queue.Queue[str] = queue.Queue()
        self._uiq: queue.Queue = queue.Queue()
        self.songs: list = []
        self.stop_flag = False
        self.busy = False

        self._build_topbar()
        self.notebook = ttk.Notebook(self)
        self.lyrics_page = LyricsPage(self.notebook, self)
        self.cover_page = CoverPage(self.notebook, self)
        self.meta_page = MetaPage(self.notebook, self)
        self.settings_page = SettingsPage(self.notebook, self)
        self.notebook.add(self.lyrics_page, text="  歌词  ")
        self.notebook.add(self.cover_page, text="  封面  ")
        self.notebook.add(self.meta_page, text="  元数据  ")
        self.notebook.add(self.settings_page, text="  设置  ")
        self.notebook.pack(fill="both", expand=True, padx=8, pady=(0, 6))

        self._build_log()
        self.pal = theme.apply(self, self.cfg)      # 让 Listbox / Treeview 也吃到配色
        self.after(120, self._drain_log)
        self.after(60, self._drain_ui)
        self.protocol("WM_DELETE_WINDOW", self.on_close)

    # ---------------------------------------------------------- top bar
    def _build_topbar(self):
        bar = ttk.Frame(self, padding=(10, 8, 10, 4))
        bar.pack(fill="x")
        ttk.Label(bar, text="音乐根目录").pack(side="left")
        self.root_var = tk.StringVar(value="; ".join(self.cfg["paths"].get("music_roots") or []))
        ttk.Entry(bar, textvariable=self.root_var, width=46).pack(side="left", padx=4)
        ttk.Button(bar, text="浏览…", command=self.browse_root).pack(side="left")

        ttk.Label(bar, text="聚合 TTML 目录").pack(side="left", padx=(14, 0))
        self.out_var = tk.StringVar(value=self.cfg["paths"].get("ttml_out", ""))
        ttk.Entry(bar, textvariable=self.out_var, width=30).pack(side="left", padx=4)
        ttk.Button(bar, text="浏览…", command=self.browse_out).pack(side="left")

        ttk.Label(bar, text="代理").pack(side="left", padx=(14, 0))
        self.proxy_var = tk.StringVar(value=(self.cfg["behavior"] or {}).get("proxy", ""))
        ttk.Entry(bar, textvariable=self.proxy_var, width=24).pack(side="left", padx=4)
        ttk.Button(bar, text="应用", command=self.apply_proxy).pack(side="left")

    def browse_root(self):
        d = filedialog.askdirectory(initialdir=self.first_root())
        if d:
            self.root_var.set(d)
            self.cfg["paths"]["music_roots"] = [d]
            self.lyrics_page.set_root(d)

    def browse_out(self):
        d = filedialog.askdirectory(initialdir=self.out_var.get() or self.first_root())
        if d:
            self.out_var.set(d)
            self.cfg["paths"]["ttml_out"] = d

    def first_root(self) -> str:
        roots = self.cfg["paths"].get("music_roots") or [str(Path.home())]
        return roots[0]

    def apply_proxy(self):
        self.cfg["behavior"]["proxy"] = self.proxy_var.get().strip()
        self.refresh_http()
        self.log("代理已应用：" + (self.proxy_var.get().strip() or "(直连)"))

    def refresh_http(self):
        self.http = Http(proxy=(self.cfg.get("behavior") or {}).get("proxy", ""))

    def apply_theme(self):
        self.pal = theme.apply(self, self.cfg)
        for w in self.winfo_children():
            try:
                if isinstance(w, tk.Toplevel) and w.winfo_exists():
                    theme.apply(w, self.cfg)
            except Exception:                        # noqa: BLE001
                pass

    def open_priority(self):
        """弹出四组源优先级编辑窗（歌词页/设置页都有入口）。"""
        win = getattr(self, "_prio_win", None)
        if win is not None and win.winfo_exists():
            win.lift()
            win.focus_force()
            return
        self._prio_win = PriorityDialog(self)

    # ---------------------------------------------------------- log
    def _build_log(self):
        f = ttk.LabelFrame(self, text="日志", padding=4)
        f.pack(fill="both", padx=8, pady=(0, 8))
        self.txt = tk.Text(f, height=8, wrap="word", state="disabled",
                           bg="#101418", fg="#cfe3d4", insertbackground="#cfe3d4")
        self.txt.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(f, orient="vertical", command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")

    def log(self, msg: str):
        self._logq.put(str(msg))

    def _drain_log(self):
        if getattr(self, "_closing", False):
            return
        try:
            while True:
                msg = self._logq.get_nowait()
                self.txt.configure(state="normal")
                self.txt.insert("end", msg.rstrip() + "\n")
                self.txt.see("end")
                self.txt.configure(state="disabled")
        except queue.Empty:
            pass
        self.after(120, self._drain_log)

    # ---------------------------------------------------------- threads
    def call_in_main(self, fn):
        """线程安全：把 UI 操作排到主线程执行（tkinter 不能在子线程调 after）。"""
        self._uiq.put(fn)

    def _drain_ui(self):
        if getattr(self, "_closing", False):
            return
        for _ in range(200):
            try:
                fn = self._uiq.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception:                        # noqa: BLE001
                self.log(traceback.format_exc())
        self.after(60, self._drain_ui)

    def async_run(self, fn, done=None, err=None):
        def worker():
            try:
                result = fn()
            except Exception as e:                   # noqa: BLE001
                tb = traceback.format_exc()
                self.log(tb)
                if err:
                    self.call_in_main(lambda e=e: err(e))
                return
            if done:
                self.call_in_main(lambda r=result: done(r))
        threading.Thread(target=worker, daemon=True).start()

    def on_close(self):
        self.stop_flag = True
        self._closing = True
        try:
            self.destroy()
        except Exception:                            # noqa: BLE001
            pass


class SettingsPage(ttk.Frame):
    """设置：路径 / 四组源优先级 / 行为。"""

    def __init__(self, master, app: App):
        super().__init__(master)
        self.app = app
        self.cfg = app.cfg
        self.path_vars: dict[str, tk.StringVar] = {}
        self.lists: dict[str, tk.Listbox] = {}
        self._build()

    def _build(self):
        pad = {"padx": 8, "pady": 4}
        top = ttk.LabelFrame(self, text="路径与凭证", padding=8)
        top.pack(fill="x", **pad)

        def row(r, label, key, width=64, default=""):
            ttk.Label(top, text=label, width=16).grid(row=r, column=0, sticky="e")
            var = tk.StringVar(value=str(self.cfg["paths"].get(key) or default))
            self.path_vars[key] = var
            ttk.Entry(top, textvariable=var, width=width).grid(row=r, column=1, sticky="w", pady=2)
            if key in ("media_user_token", "python", "ffmpeg"):
                ttk.Button(top, text="浏览…", command=lambda k=key: self._browse_file(k)).grid(
                    row=r, column=2, padx=4)

        row(0, "TTML 聚合目录", "ttml_out")
        row(1, "media-user-token", "media_user_token")
        row(2, "Python 解释器", "python")
        row(3, "ffmpeg", "ffmpeg")
        ttk.Label(top, text="LX Music 目录", width=16).grid(row=4, column=0, sticky="e")
        self.lx_var = tk.StringVar(value="; ".join(self.cfg["paths"].get("lx_roots") or []))
        ttk.Entry(top, textvariable=self.lx_var, width=64).grid(row=4, column=1, sticky="w", pady=2)
        ttk.Label(top, text="AM 输出目录", width=16).grid(row=5, column=0, sticky="e")
        self.am_var = tk.StringVar(value="; ".join(self.cfg["paths"].get("am_roots") or []))
        ttk.Entry(top, textvariable=self.am_var, width=64).grid(row=5, column=1, sticky="w", pady=2)
        ttk.Button(top, text="检查 AM token", command=self.check_token).grid(
            row=0, column=3, rowspan=2, padx=8, sticky="n")

        pw = ttk.LabelFrame(self, text="源优先级（↑ 越靠上越优先；不同格式独立配置）", padding=8)
        pw.pack(fill="both", expand=True, **pad)
        groups = [("lrc", "LRC 源"), ("ttml", "TTML 源"), ("cover", "封面源"), ("meta", "元数据源")]
        for i, (key, label) in enumerate(groups):
            f = ttk.LabelFrame(pw, text=label, padding=4)
            f.grid(row=0, column=i, sticky="nsew", padx=4)
            pw.columnconfigure(i, weight=1)
            lb = tk.Listbox(f, height=7, exportselection=False, activestyle="none")
            for s in self.cfg["sources"].get(key) or []:
                lb.insert("end", s)
            lb.grid(row=0, column=0, sticky="nsew")
            self.lists[key] = lb
            btns = ttk.Frame(f)
            btns.grid(row=0, column=1, sticky="n", padx=(4, 0))
            ttk.Button(btns, text="↑", width=3, command=lambda k=key: self.move(k, -1)).pack(pady=1)
            ttk.Button(btns, text="↓", width=3, command=lambda k=key: self.move(k, 1)).pack(pady=1)
            ttk.Button(btns, text="+", width=3, command=lambda k=key: self.add_source(k)).pack(pady=(10, 1))
            ttk.Button(btns, text="−", width=3, command=lambda k=key: self.del_source(k)).pack(pady=1)
            f.rowconfigure(0, weight=1)
            f.columnconfigure(0, weight=1)

        beh = ttk.LabelFrame(self, text="行为", padding=8)
        beh.pack(fill="x", **pad)
        b = self.cfg.get("behavior") or {}
        self.v_lrc = tk.BooleanVar(value=bool(b.get("write_lrc", True)))
        self.v_ttml = tk.BooleanVar(value=bool(b.get("write_ttml", True)))
        self.v_skip = tk.BooleanVar(value=bool(b.get("skip_existing", True)))
        self.v_backup = tk.BooleanVar(value=bool(b.get("backup", True)))
        ttk.Checkbutton(beh, text="写 .lrc", variable=self.v_lrc).grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(beh, text="写 .ttml", variable=self.v_ttml).grid(row=0, column=1, sticky="w", padx=12)
        ttk.Checkbutton(beh, text="已有文件跳过", variable=self.v_skip).grid(row=0, column=2, sticky="w", padx=12)
        ttk.Checkbutton(beh, text="写前备份", variable=self.v_backup).grid(row=0, column=3, sticky="w", padx=12)
        ttk.Label(beh, text="确认页").grid(row=1, column=0, sticky="e", pady=(8, 0))
        self.v_confirm = tk.StringVar(value=b.get("confirm", "always"))
        ttk.Combobox(beh, textvariable=self.v_confirm, width=12, state="readonly",
                     values=["always", "multiple", "manual"]).grid(row=1, column=1, sticky="w", pady=(8, 0))
        ttk.Label(beh, text="我懒得看了").grid(row=1, column=2, sticky="e", pady=(8, 0))
        self.v_lazy = tk.StringVar(value=b.get("lazy", "first"))
        ttk.Combobox(beh, textvariable=self.v_lazy, width=12, state="readonly",
                     values=["first", "skip_low", "skip"]).grid(row=1, column=3, sticky="w", pady=(8, 0))
        ttk.Label(beh, text="界面主题").grid(row=2, column=0, sticky="e", pady=(8, 0))
        self.v_theme = tk.StringVar(value=b.get("theme", "dark"))
        cb_theme = ttk.Combobox(beh, textvariable=self.v_theme, width=12, state="readonly",
                                values=["dark", "light", "auto"])
        cb_theme.grid(row=2, column=1, sticky="w", pady=(8, 0))
        cb_theme.bind("<<ComboboxSelected>>", lambda _e: self._theme_changed())

        act = ttk.Frame(self)
        act.pack(fill="x", padx=8, pady=8)
        ttk.Button(act, text="保存设置", command=self.save).pack(side="left")
        ttk.Button(act, text="重新加载", command=self.reload).pack(side="left", padx=8)
        self.status = ttk.Label(act, text="", foreground="#2f7d32")
        self.status.pack(side="left", padx=12)

    def _theme_changed(self):
        self.cfg["behavior"]["theme"] = self.v_theme.get()
        self.app.apply_theme()
        try:
            C.save(self.cfg)
        except Exception:                            # noqa: BLE001
            pass

    def _browse_file(self, key: str):
        p = filedialog.askopenfilename()
        if p:
            self.path_vars[key].set(p)

    def move(self, key: str, delta: int):
        lb = self.lists[key]
        sel = list(lb.curselection())
        if not sel:
            return
        i = sel[0]
        j = i + delta
        if j < 0 or j >= lb.size():
            return
        val = lb.get(i)
        lb.delete(i)
        lb.insert(j, val)
        lb.selection_set(j)

    def add_source(self, key: str):
        lb = self.lists[key]
        from tkinter import simpledialog
        v = simpledialog.askstring("添加源", "源名（am/itunes/netease/qq/kugou/amll）：", parent=self)
        if v:
            v = v.strip()
            if v and v not in list(lb.get(0, "end")):
                lb.insert("end", v)

    def del_source(self, key: str):
        lb = self.lists[key]
        for i in reversed(lb.curselection()):
            lb.delete(i)

    def check_token(self):
        path = Path(self.path_vars["media_user_token"].get())
        if not path.exists():
            messagebox.showerror("AM token", f"文件不存在：{path}")
            return
        tok = path.read_text(encoding="utf-8", errors="replace").strip()
        if tok.startswith("0.") and len(tok) > 100:
            messagebox.showinfo("AM token", "格式看起来正常（会话级，失效时歌词会拿不到）")
        else:
            messagebox.showwarning("AM token", "格式可疑：应以 0. 开头且较长")

    def save(self):
        cfg = self.cfg
        for key, var in self.path_vars.items():
            cfg["paths"][key] = var.get().strip()
        cfg["paths"]["lx_roots"] = [x.strip() for x in self.lx_var.get().split(";") if x.strip()]
        cfg["paths"]["am_roots"] = [x.strip() for x in self.am_var.get().split(";") if x.strip()]
        for key, lb in self.lists.items():
            cfg["sources"][key] = list(lb.get(0, "end"))
        cfg["behavior"].update({
            "write_lrc": self.v_lrc.get(),
            "write_ttml": self.v_ttml.get(),
            "skip_existing": self.v_skip.get(),
            "backup": self.v_backup.get(),
            "confirm": self.v_confirm.get(),
            "lazy": self.v_lazy.get(),
            "theme": self.v_theme.get(),
        })
        C.save(cfg)
        self.app.refresh_http()
        self.app.apply_theme()
        if hasattr(self.app, "lyrics_page"):
            self.app.lyrics_page.update_order_label()
        self.status.configure(text=f"已保存 → {C.DEFAULT_CONFIG_PATH}")
        self.app.log("设置已保存")

    def reload(self):
        self.cfg = C.load()
        self.app.cfg = self.cfg
        for key, var in self.path_vars.items():
            var.set(str(self.cfg["paths"].get(key) or ""))
        self.lx_var.set("; ".join(self.cfg["paths"].get("lx_roots") or []))
        self.am_var.set("; ".join(self.cfg["paths"].get("am_roots") or []))
        if hasattr(self, "v_theme"):
            self.v_theme.set(self.cfg["behavior"].get("theme", "dark"))
        for key, lb in self.lists.items():
            lb.delete(0, "end")
            for s in self.cfg["sources"].get(key) or []:
                lb.insert("end", s)
        self.app.log("设置已重新加载")


class PriorityDialog(tk.Toplevel):
    """源优先级弹窗：LRC / TTML / 封面 / 元数据 四组，独立排序。"""

    GROUPS = (("lrc", "LRC 源"), ("ttml", "TTML 源"),
              ("cover", "封面源"), ("meta", "元数据源"))

    def __init__(self, app: App):
        super().__init__(app)
        self.app = app
        self.cfg = app.cfg
        self.title("源优先级（越靠上越优先）")
        self.geometry("860x420")
        self.minsize(680, 320)
        self.transient(app)
        self.lists: dict[str, tk.Listbox] = {}

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=8, pady=8)
        for key, label in self.GROUPS:
            page = ttk.Frame(nb)
            nb.add(page, text=label)
            lb = tk.Listbox(page, height=8, exportselection=False, activestyle="none")
            lb.pack(side="left", fill="both", expand=True)
            for s in self.cfg["sources"].get(key) or []:
                lb.insert("end", s)
            self.lists[key] = lb
            btns = ttk.Frame(page)
            btns.pack(side="left", fill="y", padx=6)
            ttk.Button(btns, text="↑", width=3, command=lambda k=key: self.move(k, -1)).pack(pady=2)
            ttk.Button(btns, text="↓", width=3, command=lambda k=key: self.move(k, 1)).pack(pady=2)
            ttk.Button(btns, text="+", width=3, command=lambda k=key: self.add(k)).pack(pady=(14, 2))
            ttk.Button(btns, text="−", width=3, command=lambda k=key: self.del_(k)).pack(pady=2)

        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Button(bar, text="保存", command=self.save).pack(side="left")
        ttk.Button(bar, text="取消", command=self.destroy).pack(side="left", padx=6)
        tk.Label(bar, text="保存后歌词页 / 封面页 / 元数据页立即生效",
                 foreground="#888").pack(side="left", padx=12)
        theme.apply(self, self.cfg)

    def move(self, key: str, delta: int):
        lb = self.lists[key]
        sel = list(lb.curselection())
        if not sel:
            return
        i, j = sel[0], sel[0] + delta
        if j < 0 or j >= lb.size():
            return
        val = lb.get(i)
        lb.delete(i)
        lb.insert(j, val)
        lb.selection_set(j)

    def add(self, key: str):
        from tkinter import simpledialog
        v = simpledialog.askstring("添加源", "源名（am/itunes/netease/qq/kugou/amll）：", parent=self)
        if v:
            v = v.strip()
            lb = self.lists[key]
            if v and v not in list(lb.get(0, "end")):
                lb.insert("end", v)

    def del_(self, key: str):
        lb = self.lists[key]
        for i in reversed(lb.curselection()):
            lb.delete(i)

    def save(self):
        for key, lb in self.lists.items():
            self.cfg["sources"][key] = list(lb.get(0, "end"))
        C.save(self.cfg)
        self.app.refresh_http()
        if hasattr(self.app, "lyrics_page"):
            self.app.lyrics_page.update_order_label()
        self.app.log("源优先级已保存")
        self.destroy()


def main() -> int:
    app = App()
    app.mainloop()
    return 0
