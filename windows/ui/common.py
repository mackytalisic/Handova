"""
Shared imports, theme constants and small Tk/CTk helpers used across every PasSend module.

This module exists so the rest of the app can do `from .common import *` and get a consistent
dark theme, the cross-thread `ui()` dispatcher, and the little widget-builder helpers (button,
card, entry, make_tree, ...) without every file re-declaring them.
"""
import base64
import http.client
import json
import os
import queue
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
from tkinter import Frame, filedialog, messagebox, ttk

import customtkinter as ctk
from PIL import Image, ImageTk

from ..utils.paths import asset_path as app_asset
from ..utils.qr import decode_qr_clipboard, decode_qr_image
from ..utils.version import APP_VERSION

from ..core.transfer import (APP_NAME, AUTH_USER, DEFAULT_PORT, NOWIN, PORT_SPAN, SCAN_PORTS, History, Share, cli,
                     config_dir, dir_size, find_dufs, find_senders, fmt_eta, fw_add, fw_exists, fw_remove,
                     fw_supported, human, load_json, local_ips, make_payload, parse_payload, port_open, source_addr, source_url, http_conn,
                     public_ip, dufs_source, dufs_version, save_json, scan_nearby, tailscale_name_map,
                     fw_rule_ports, network_interfaces, KIND_LABEL,
                     tailscale_status)


def open_path(p):
    """Open a file or folder in the system file manager. True if the request was handed over."""
    try:
        if os.name == "nt":
            os.startfile(p)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", p])
        else:
            subprocess.Popen(["xdg-open", p])
        return True
    except Exception:
        return False


def open_folder(path, create=False):
    """Open a folder in Explorer. -> (ok, message). `create` makes a missing folder first (a download folder
    that was never written to yet); otherwise a missing or unreadable folder gives a readable reason."""
    path = os.path.normpath(os.path.expanduser(path or ""))
    if not path or path == ".":
        return False, "There is no folder to open."
    if not os.path.isdir(path):
        if not create:
            return False, f"This folder no longer exists:\n{path}"
        try:
            os.makedirs(path, exist_ok=True)
        except OSError as e:
            return False, f"Could not create the folder:\n{path}\n\n{e.strerror or e}"
    if not open_path(path):
        return False, f"Windows could not open the folder:\n{path}"
    return True, ""


def copy_text(widget, text):
    """Put text on the clipboard (stays after the window that copied it closes)."""
    widget.clipboard_clear()
    widget.clipboard_append(text)
    try:
        widget.update()
    except Exception:
        pass


def show_error(app, message, details="", title=None, owner=None, kind="error"):
    """An error / warning window whose text can be selected and copied (native message boxes can't do that).
    Falls back to the native box if the window itself cannot be built."""
    try:
        from .dialogs import ErrorDialog
        ErrorDialog(app, message, details=details, title=title, owner=owner, kind=kind)
    except Exception:
        (messagebox.showwarning if kind == "warning" else messagebox.showerror)(
            APP_NAME, message + (("\n\n" + details) if details else ""))


# ---------------------------------------------------------------- theme
# Violet-navy surfaces and a periwinkle-violet accent, taken from the PasSend app icon.
BG, SIDE, CARD, CARD2 = "#100d18", "#15111f", "#1a1626", "#231e33"
HOVER, LINE, LINE_HI = "#2d2741", "#332c49", "#4a4166"
ACCENT, ACCENT_H, SEL = "#7c5ce0", "#6a4bcb", "#362a66"
TEXT, MUTED, FAINT = "#edeaf6", "#a29bb8", "#6b6482"
OK, BAD, WARN, INFO = "#3ddc97", "#ff7a85", "#f5c04a", "#a99cff"
OK_DIM = "#155c43"

# spacing / shape scale shared by every screen
PAD = 16                      # inside a card
DLG_PAD = 24                  # left / right margin of a dialog
R_CARD, R_BOX, R_CTL = 12, 10, 8
CTL_H, CTL_H_SM = 34, 28

FONT_UI, FONT_STRONG, FONT_MONO = "Segoe UI", "Segoe UI Semibold", "Consolas"

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


def _apply_theme():
    """Point CustomTkinter's defaults at the palette, so controls without explicit colours match too."""
    field = dict(fg_color=CARD2, border_color=LINE, text_color=TEXT, corner_radius=R_CTL)
    menu = dict(fg_color=CARD2, button_color=LINE, button_hover_color=LINE_HI, text_color=TEXT,
                text_color_disabled=FAINT, corner_radius=R_CTL)
    scroll = dict(fg_color="transparent", button_color=LINE, button_hover_color=LINE_HI)
    overrides = {
        "CTkEntry": dict(field, border_width=1, placeholder_text_color=FAINT),
        "CTkTextbox": dict(field, corner_radius=R_BOX, scrollbar_button_color=LINE,
                           scrollbar_button_hover_color=LINE_HI),
        "CTkComboBox": dict(menu, border_color=LINE, border_width=1),
        "CTkOptionMenu": menu,
        "DropdownMenu": dict(fg_color=CARD2, hover_color=SEL, text_color=TEXT),
        "CTkCheckBox": dict(fg_color=ACCENT, hover_color=ACCENT_H, border_color=LINE_HI, border_width=2,
                            text_color=TEXT, checkmark_color="#ffffff", corner_radius=5),
        "CTkSegmentedButton": dict(fg_color=CARD2, selected_color=ACCENT, selected_hover_color=ACCENT_H,
                                   unselected_color=CARD2, unselected_hover_color=HOVER, text_color=TEXT,
                                   corner_radius=R_CTL),
        "CTkProgressBar": dict(fg_color=CARD2, progress_color=ACCENT),
        "CTkScrollbar": scroll,
    }
    theme = ctk.ThemeManager.theme
    for widget, options in overrides.items():
        current = theme.get(widget)
        if current:                                          # only keys this CustomTkinter version knows
            current.update({k: v for k, v in options.items() if k in current})
    if "family" in theme.get("CTkFont", {}):
        theme["CTkFont"]["family"] = FONT_UI


_apply_theme()


def dark_titlebar(window):
    """Match the native Windows title bar to the app (call while the window is still hidden).
    Uses DWM directly because CustomTkinter's own title-bar helper remaps the window and flickers."""
    if os.name != "nt":
        return
    try:
        import ctypes
        window.update_idletasks()
        hwnd = ctypes.c_void_p(ctypes.windll.user32.GetParent(window.winfo_id()))
        r, g, b = (int(BG[i:i + 2], 16) for i in (1, 3, 5))
        # 20 = dark mode (Windows 10 20H1+), 35 = caption colour (Windows 11); older builds ignore them
        for attr, value in ((20, 1), (35, r | g << 8 | b << 16)):
            v = ctypes.c_int(value)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))
    except Exception:
        pass

UIQ = queue.Queue()


def ui(fn, *args):
    """Run fn(*args) on the Tk thread (safe from worker threads)."""
    UIQ.put((fn, args))


def F(size=13, bold=False):
    return ctk.CTkFont(family=FONT_STRONG if bold else FONT_UI, size=size, weight="normal")


def mono(size=13, bold=False):
    return ctk.CTkFont(family=FONT_MONO, size=size, weight="bold" if bold else "normal")


# kind -> (fill, hover, text, border, disabled text)
_BUTTONS = {
    "primary": (ACCENT, ACCENT_H, "#ffffff", ACCENT, "#c3b8ee"),
    "ghost": (CARD2, HOVER, TEXT, LINE, FAINT),
    "danger": ("#3a1c2b", "#532539", "#ffb8bf", "#6d2d42", "#85606c"),
    "flat": ("transparent", HOVER, MUTED, None, FAINT),
}


def button(master, text, cmd, kind="primary", width=None, **kw):
    fill, hover, fg, border, off = _BUTTONS[kind]
    if width:
        kw["width"] = width
    opts = dict(fg_color=fill, hover_color=hover, text_color=fg, text_color_disabled=off,
                corner_radius=R_CTL, height=CTL_H, font=F(13), border_width=1 if border else 0)
    if border:
        opts["border_color"] = border
    opts.update(kw)
    return ctk.CTkButton(master, text=text, command=cmd, **opts)


def page_header(master, title, subtitle):
    """The same title + one-line explanation at the top of every page."""
    ctk.CTkLabel(master, text=title, font=F(24, True), anchor="w", height=32).pack(anchor="w")
    ctk.CTkLabel(master, text=subtitle, font=F(13), text_color=MUTED, anchor="w").pack(anchor="w", pady=(0, PAD))


def section_title(master, text):
    return ctk.CTkLabel(master, text=text, font=F(15, True), anchor="w")


# ---------------------------------------------------------------- file-type icons
_ICON_EXT = {
    "🖼": "jpg jpeg png gif bmp webp heic heif tif tiff svg ico raw dng",
    "🎞": "mp4 mkv mov avi wmv webm flv m4v 3gp mpg mpeg ts",
    "🎵": "mp3 wav flac aac m4a ogg opus wma amr mid midi",
    "📕": "pdf",
    "📝": "doc docx odt rtf pages",
    "📊": "xls xlsx xlsm ods csv tsv numbers",
    "📽": "ppt pptx odp key",
    "📃": "txt md log ini cfg json xml yaml yml",
    "📦": "zip rar 7z tar gz bz2 xz tgz iso",
    "💻": "py js ts java kt c cpp h cs go rs php rb sh bat ps1 html css sql",
    "🤖": "apk aab xapk",
    "⚙": "exe msi dll sys",
    "📖": "epub mobi azw3 djvu",
    "🔤": "ttf otf woff woff2",
}
_ICON_BY_EXT = {e: icon for icon, exts in _ICON_EXT.items() for e in exts.split()}


def file_icon(name, isdir=False):
    """Emoji shown before a file or folder name in the file trees (generic page for unknown types)."""
    if isdir:
        return "📁"
    ext = os.path.splitext(str(name).rstrip("/"))[1].lstrip(".").lower()
    return _ICON_BY_EXT.get(ext, "📄")


def card(master, **kw):
    return ctk.CTkFrame(master, fg_color=CARD, corner_radius=R_CARD, border_width=1, border_color=LINE, **kw)


def entry(master, **kw):
    return ctk.CTkEntry(master, height=CTL_H, font=F(13), **kw)


def style_tree(root):
    try:
        sc = float(ctk.ScalingTracker.get_widget_scaling(root))
    except Exception:
        sc = 1.0
    s = ttk.Style()
    s.theme_use("clam")
    s.layout("FB.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
    s.configure("FB.Treeview", background=CARD2, fieldbackground=CARD2, foreground=TEXT, borderwidth=0,
                rowheight=int(34 * sc), font=("Segoe UI", int(10 * sc) if sc > 1 else 10))
    s.map("FB.Treeview", background=[("selected", SEL)], foreground=[("selected", "#ffffff")])
    s.configure("FB.Treeview.Heading", background=CARD2, foreground=MUTED, relief="flat", borderwidth=0,
                font=(FONT_STRONG, 9), padding=(8, 7))
    s.map("FB.Treeview.Heading", background=[("active", HOVER)])


def make_tree(master, columns, empty_text="", **kw):
    frame = ctk.CTkFrame(master, fg_color=CARD2, corner_radius=R_BOX)
    tree = ttk.Treeview(frame, columns=columns, style="FB.Treeview", **kw)
    sb = ctk.CTkScrollbar(frame, command=tree.yview, width=12, fg_color=CARD2, button_color=LINE,
                          button_hover_color=LINE_HI)
    tree.configure(yscrollcommand=sb.set)
    sb.pack(side="right", fill="y", padx=(0, 3), pady=6)
    tree.pack(side="left", fill="both", expand=True, padx=(6, 0), pady=6)
    ph = ctk.CTkLabel(frame, text=empty_text, text_color=MUTED, font=F(13), justify="center")
    ph.place(relx=0.5, rely=0.5, anchor="center")

    # Native ttk controls can paint with the Windows white default for their first
    # frame before the configured style is applied. Keep popup lists masked with
    # the panel color until that first native paint has settled.
    popup = master.winfo_toplevel()
    if isinstance(popup, ctk.CTkToplevel):
        mask = Frame(frame, bg=CARD2, bd=0, highlightthickness=0)
        mask.place(relx=0, rely=0, relwidth=1, relheight=1)
        mask.tkraise()

        def reveal_tree(_event=None):
            def remove_mask():
                try:
                    if mask.winfo_exists():
                        mask.destroy()
                except Exception:
                    pass
            try:
                popup.after(100, remove_mask)
            except Exception:
                remove_mask()

        popup.bind("<Map>", reveal_tree, add="+")
    return frame, tree, ph


def set_empty(ph, empty):
    if empty:
        ph.place(relx=0.5, rely=0.5, anchor="center")
    else:
        ph.place_forget()


def brand_image(size=64):
    with Image.open(app_asset("pas_send.png")) as icon:
        return icon.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
