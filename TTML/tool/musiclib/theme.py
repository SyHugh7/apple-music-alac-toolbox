"""theme.py — 亮色/暗色主题（主工具 + 确认页共用）。

优先用 ttk 的 clam 主题（可配色），亮色用 Windows 的 vista。
设置项：config.yaml -> behavior.theme: dark | light | auto
"""
from __future__ import annotations

import sys
from tkinter import ttk

LIGHT = {
    "bg": "#f5f6f7", "panel": "#ffffff", "panel2": "#f7f8f9", "canvas": "#fbfbfb",
    "fg": "#1b1f24", "sub": "#666666", "border": "#c8ced4", "accent": "#4c8dff",
    "treebg": "#ffffff", "treefg": "#1b1f24", "heading": "#eef1f4",
    "select": "#cfe3ff", "done": "#eafaef", "warn": "#fff6d5", "fail": "#fff3e0",
    "ok": "#1a6b3c", "warning": "#b26a00",
}
DARK = {
    "bg": "#1e1f22", "panel": "#2b2d31", "panel2": "#26282c", "canvas": "#232428",
    "fg": "#e6e6e6", "sub": "#9aa0a6", "border": "#3a3d42", "accent": "#4c8dff",
    "treebg": "#232428", "treefg": "#e6e6e6", "heading": "#2f3237",
    "select": "#3a5a8c", "done": "#1f3a2a", "warn": "#3a3320", "fail": "#3a2620",
    "ok": "#7bd88f", "warning": "#e0b050",
}


def system_dark() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize",
        )
        val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return int(val) == 0
    except Exception:                                  # noqa: BLE001
        return False


def is_dark(cfg: dict) -> bool:
    theme = ((cfg or {}).get("behavior") or {}).get("theme", "dark")
    if theme == "dark":
        return True
    if theme == "light":
        return False
    return system_dark()


def palette(cfg: dict) -> dict:
    return DARK if is_dark(cfg) else LIGHT


def apply(root, cfg: dict) -> dict:
    """应用主题；返回调色板。可在窗口创建前后多次调用。"""
    pal = palette(cfg)
    dark = is_dark(cfg)
    style = ttk.Style(root)
    try:
        style.theme_use("clam" if dark else "vista")
    except Exception:                                  # noqa: BLE001
        pass

    style.configure(".", background=pal["bg"], foreground=pal["fg"],
                    fieldbackground=pal["panel"], bordercolor=pal["border"],
                    lightcolor=pal["bg"], darkcolor=pal["bg"],
                    troughcolor=pal["bg"], insertcolor=pal["fg"])
    for name in ("TFrame", "TLabel", "TLabelFrame", "TLabelframe", "TLabelframe.Label",
                 "TCheckbutton", "TRadiobutton", "TProgressbar"):
        try:
            style.configure(name, background=pal["bg"], foreground=pal["fg"])
        except Exception:                              # noqa: BLE001
            pass
    try:
        style.configure("TButton", background=pal["panel"], foreground=pal["fg"],
                        bordercolor=pal["border"], focuscolor=pal["accent"])
        style.map("TButton",
                  background=[("active", pal["panel2"]), ("pressed", pal["select"])],
                  foreground=[("disabled", pal["sub"])])
        style.configure("TEntry", fieldbackground=pal["panel"], foreground=pal["fg"],
                        insertcolor=pal["fg"], bordercolor=pal["border"])
        style.configure("TCombobox", fieldbackground=pal["panel"], foreground=pal["fg"],
                        background=pal["panel"], arrowcolor=pal["fg"],
                        selectbackground=pal["select"], selectforeground=pal["fg"])
        style.map("TCombobox",
                  fieldbackground=[("readonly", pal["panel"]), ("!disabled", pal["panel"])],
                  background=[("readonly", pal["panel"])],
                  foreground=[("readonly", pal["fg"])],
                  selectbackground=[("readonly", pal["panel"])],
                  selectforeground=[("readonly", pal["fg"])],
                  arrowcolor=[("readonly", pal["fg"])])
        style.configure("TNotebook", background=pal["bg"], bordercolor=pal["border"])
        style.configure("TNotebook.Tab", background=pal["panel"], foreground=pal["fg"],
                        padding=(10, 4))
        style.map("TNotebook.Tab",
                  background=[("selected", pal["select"])],
                  foreground=[("selected", pal["fg"])])
        style.configure("Treeview", background=pal["treebg"],
                        fieldbackground=pal["treebg"], foreground=pal["treefg"],
                        bordercolor=pal["border"])
        style.configure("Treeview.Heading", background=pal["heading"],
                        foreground=pal["fg"])
        style.map("Treeview",
                  background=[("selected", pal["select"])],
                  foreground=[("selected", pal["fg"])])
        style.configure("TScrollbar", background=pal["panel"], troughcolor=pal["bg"],
                        bordercolor=pal["border"], arrowcolor=pal["fg"])
        style.configure("TCheckbutton", indicatorbackground=pal["panel"],
                        indicatorforeground=pal["fg"])
        style.map("TCheckbutton",
                  indicatorbackground=[("selected", pal["select"]),
                                       ("active", pal["panel2"])])
    except Exception:                                  # noqa: BLE001
        pass

    try:
        root.option_add("*TCombobox*Listbox.background", pal["panel"])
        root.option_add("*TCombobox*Listbox.foreground", pal["fg"])
        root.option_add("*TCombobox*Listbox.selectBackground", pal["select"])
        root.option_add("*TCombobox*Listbox.selectForeground", pal["fg"])
    except Exception:                                  # noqa: BLE001
        pass

    try:
        root.configure(bg=pal["bg"])
    except Exception:                                  # noqa: BLE001
        pass
    _walk(root, pal)
    return pal


def _walk(w, pal: dict) -> None:
    try:
        children = w.winfo_children()
    except Exception:                                  # noqa: BLE001
        return
    for c in children:
        cls = c.winfo_class()
        try:
            if cls in ("Tk", "Toplevel", "Frame"):
                c.configure(bg=pal["bg"])
            elif cls == "Label":
                c.configure(bg=pal["bg"])
                try:
                    cur = str(c.cget("fg")).lower()
                except Exception:                      # noqa: BLE001
                    cur = ""
                if cur in ("", "black", "#000000", "systemwindowtext"):
                    c.configure(fg=pal["fg"])
            elif cls == "Listbox":
                c.configure(bg=pal["panel"], fg=pal["fg"],
                            selectbackground=pal["select"], selectforeground=pal["fg"],
                            highlightthickness=0, borderwidth=0)
            elif cls == "Treeview":
                c.tag_configure("done", background=pal["done"])
                c.tag_configure("warn", background=pal["warn"])
                c.tag_configure("fail", background=pal["fail"])
        except Exception:                              # noqa: BLE001
            pass
        _walk(c, pal)
