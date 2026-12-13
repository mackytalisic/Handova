"""
Shared imports, theme constants and small Tk/CTk helpers used across every Handova module.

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

from ..core.transfer import (APP_NAME, AUTH_USER, DEFAULT_PORT, NOWIN, PORT_SPAN, SCAN_PORTS, History, Share, cli,
                     config_dir, dir_size, find_dufs, find_senders, fmt_eta, fw_add, fw_exists, fw_remove,
                     fw_supported, human, load_json, local_ips, make_payload, parse_payload, port_open, source_addr, source_url, http_conn,
                     public_ip, dufs_source, dufs_version, save_json, scan_nearby, tailscale_name_map,
                     fw_rule_ports, network_interfaces, KIND_LABEL,
                     tailscale_status)


def open_path(p):
    try:
        if os.name == "nt":
            os.startfile(p)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", p])
        else:
            subprocess.Popen(["xdg-open", p])
    except Exception:
        pass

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
BG, SIDE, CARD, CARD2, LINE = "#0d0f13", "#12151b", "#171b22", "#1d222b", "#272d38"
ACCENT, ACCENT_H, SEL = "#3b82f6", "#2f6fdb", "#1f3a6e"
TEXT, MUTED = "#e7eaf0", "#8b94a5"
OK, BAD, WARN = "#34d399", "#f87171", "#fbbf24"

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

UIQ = queue.Queue()


def ui(fn, *args):
    """Run fn(*args) on the Tk thread (safe from worker threads)."""
    UIQ.put((fn, args))


def F(size=13, bold=False):
    return ctk.CTkFont(family="Segoe UI", size=size, weight="bold" if bold else "normal")


def button(master, text, cmd, kind="primary", width=None, **kw):
    colors = {"primary": (ACCENT, ACCENT_H, "#ffffff"), "ghost": (CARD2, LINE, TEXT),
              "danger": ("#7f1d1d", "#991b1b", "#ffffff"), "flat": ("transparent", CARD2, MUTED)}[kind]
    if width:
        kw["width"] = width
    return ctk.CTkButton(master, text=text, command=cmd, fg_color=colors[0], hover_color=colors[1],
                         text_color=colors[2], corner_radius=8, height=34, font=F(13), **kw)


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
    return ctk.CTkFrame(master, fg_color=CARD, corner_radius=14, border_width=1, border_color=LINE, **kw)


def entry(master, **kw):
    return ctk.CTkEntry(master, fg_color=CARD2, border_color=LINE, height=34, corner_radius=8, font=F(13), **kw)


def style_tree(root):
    try:
        sc = float(ctk.ScalingTracker.get_widget_scaling(root))
    except Exception:
        sc = 1.0
    s = ttk.Style()
    s.theme_use("clam")
    s.layout("FB.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
    s.configure("FB.Treeview", background=CARD2, fieldbackground=CARD2, foreground=TEXT, borderwidth=0,
                rowheight=int(32 * sc), font=("Segoe UI", int(10 * sc) if sc > 1 else 10))
    s.map("FB.Treeview", background=[("selected", SEL)], foreground=[("selected", "#ffffff")])
    s.configure("FB.Treeview.Heading", background=CARD, foreground=MUTED, relief="flat", borderwidth=0,
                font=("Segoe UI", 9, "bold"), padding=(8, 6))
    s.map("FB.Treeview.Heading", background=[("active", CARD)])


def make_tree(master, columns, empty_text="", **kw):
    frame = ctk.CTkFrame(master, fg_color=CARD2, corner_radius=10)
    tree = ttk.Treeview(frame, columns=columns, style="FB.Treeview", **kw)
    sb = ctk.CTkScrollbar(frame, command=tree.yview, width=12, fg_color=CARD2, button_color=LINE,
                          button_hover_color="#3a4252")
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
    with Image.open(app_asset("handova.png")) as icon:
        return icon.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
