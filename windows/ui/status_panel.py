"""The live "sharing status" panel on the Send tab: one clear headline, a row of step chips, the addresses people
can use right now (each with Copy / QR), and buttons that fix what is wrong. All data comes from netsetup."""
from ..core import netsetup

from .common import *

COLORS = {"ok": OK, "info": "#7db4ff", "warn": WARN, "bad": BAD, "busy": "#7db4ff"}
CHIP = {"ok": ("✔", OK), "warn": ("⚠", WARN), "fail": ("✖", BAD), "info": ("ℹ", "#7db4ff"),
        "skip": ("–", MUTED), "run": ("↻", "#7db4ff"), "wait": ("·", MUTED)}


class StatusPanel(ctk.CTkFrame):
    def __init__(self, master, page):
        super().__init__(master, fg_color=CARD, corner_radius=14, border_width=1, border_color=LINE)
        self.page, self.cfg, self._addr_sig, self._act_sig = page, None, None, None

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=16, pady=(12, 4))
        self.dot = ctk.CTkLabel(top, text="●", font=F(20), width=26)
        self.dot.pack(side="left", anchor="n")
        txt = ctk.CTkFrame(top, fg_color="transparent")
        txt.pack(side="left", fill="x", expand=True, padx=(4, 8))
        self.title = ctk.CTkLabel(txt, text="", font=F(15, True), anchor="w", justify="left")
        self.title.pack(anchor="w")
        self.sub = ctk.CTkLabel(txt, text="", font=F(12), text_color=MUTED, anchor="w", justify="left", wraplength=560)
        self.sub.pack(anchor="w")
        self.details_btn = button(top, "Details", lambda: page.open_details(self.cfg), "ghost", 80)
        self.details_btn.pack(side="right", anchor="n")
        self.recheck_btn = button(top, "↻ Re-check", lambda: page.recheck(self.cfg), "ghost", 100)
        self.recheck_btn.pack(side="right", anchor="n", padx=6)

        self.chips = ctk.CTkFrame(self, fg_color="transparent")
        self.chips.pack(fill="x", padx=16, pady=(2, 6))
        self.chip = {}
        for key, _title in netsetup.STEPS:
            b = ctk.CTkButton(self.chips, text="", width=104, height=26, corner_radius=13, font=F(11), fg_color=CARD2,
                              hover_color=LINE, border_width=1, border_color=LINE,
                              command=lambda: page.open_details(self.cfg))
            b.pack(side="left", padx=(0, 6))
            self.chip[key] = b

        self.addrs = ctk.CTkFrame(self, fg_color=CARD2, corner_radius=10)
        self.addrs.pack(fill="x", padx=16, pady=(2, 6))
        self.acts = ctk.CTkFrame(self, fg_color="transparent")
        self.acts.pack(fill="x", padx=16, pady=(0, 12))

    # -- called whenever anything about the selected share changed
    def show(self, cfg):
        self.cfg = cfg
        r = cfg.report
        key, title, sub = netsetup.headline(r)
        self.dot.configure(text_color=COLORS.get(key, MUTED), text="↻" if key == "busy" else "●")
        self.title.configure(text=title)
        self.sub.configure(text=sub)
        busy = bool(r and r.running)
        self.recheck_btn.configure(state="disabled" if busy else "normal")
        for k, _t in netsetup.STEPS:
            st = r.steps[k].state if r else "wait"
            icon, col = CHIP.get(st, ("·", MUTED))
            self.chip[k].configure(text=f"{icon} {netsetup.SHORT[k]}", text_color=col,
                                   border_color=col if st in ("fail", "warn") else LINE)
        self._draw_addresses(cfg, r)
        self._draw_actions(cfg, r, busy)

    def _draw_addresses(self, cfg, r):
        rows = netsetup.share_addresses(r) if r else []
        sig = (tuple((a["key"], a["value"], a["note"], a["good"]) for a in rows), cfg.pin)
        if sig == self._addr_sig:
            return
        self._addr_sig = sig
        for w in self.addrs.winfo_children():
            w.destroy()
        if not rows:
            ctk.CTkLabel(self.addrs, text="Working out how people can reach this share…", font=F(12),
                         text_color=MUTED).pack(anchor="w", padx=14, pady=10)
            return
        icons = {"public": "🌐", "link": "🔗", "tailscale": "🔒", "local": "🏠"}
        for a in rows:
            row = ctk.CTkFrame(self.addrs, fg_color="transparent")
            row.pack(fill="x", padx=10, pady=(6, 0))
            ctk.CTkLabel(row, text=f"{icons.get(a['key'], '')}  {a['label']}", font=F(12, True), width=130,
                         anchor="w").pack(side="left")
            ctk.CTkLabel(row, text=a["value"], font=ctk.CTkFont(family="Consolas", size=13), anchor="w").pack(side="left")
            ctk.CTkLabel(row, text=("  ✔ " if a["good"] else "  ⚠ ") + a["note"], font=F(11),
                         text_color=OK if a["good"] else WARN).pack(side="left", padx=4)
            button(row, "QR", lambda a=a: self.page.show_qr_for(cfg, a), "ghost", 46).pack(side="right", padx=(4, 0))
            button(row, "Copy", lambda a=a: self.page.copy_address(cfg, a), "ghost", 60).pack(side="right")
        ctk.CTkLabel(self.addrs, text=f"PIN  {cfg.pin}      (user name: {AUTH_USER})", font=F(12),
                     text_color=MUTED, anchor="w").pack(anchor="w", padx=14, pady=(6, 8))

    def _draw_actions(self, cfg, r, busy):
        if r is None:
            return
        link = bool(r.tunnel_url)
        can_link = r.steps["server"].state != "fail"
        sig = (busy, link, can_link, bool(r.problems()), r.steps["tunnel"].state)
        if sig == self._act_sig:
            return
        self._act_sig = sig
        for w in self.acts.winfo_children():
            w.destroy()
        if link:
            button(self.acts, "■ Stop public link", lambda: self.page.stop_link(cfg), "ghost", 150).pack(side="left")
        elif can_link:
            kind = "ghost" if netsetup.headline(r)[0] == "ok" else "primary"       # only shout when it's needed
            button(self.acts, "🌐 Create public link", lambda: self.page.create_link(cfg), kind, 180,
                   state="disabled" if busy else "normal").pack(side="left")
        if r.problems():
            button(self.acts, "⧉ Copy error", lambda: self.page.copy_errors(cfg), "ghost", 120).pack(side="left", padx=6)
