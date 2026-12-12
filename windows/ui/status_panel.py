"""The live "sharing status" panel on the Send tab: one clear headline, a few step chips, and one row per address
the share can be reached on. Every address row has its own switch to stop / enable just that address, plus Copy
and QR. The PIN sits below with a Copy button. Data comes from the page (addresses) and from netsetup (steps)."""
from ..core import netsetup

from .anim import Pulse, Spinner, Toggle, alive, fade, flash_copied, lerp_color, reveal
from .common import *
from .widgets import Badge, KIND_COLOR, KIND_ICON

COLORS = {"ok": OK, "info": "#7db4ff", "warn": WARN, "bad": BAD, "busy": "#7db4ff"}
CHIP = {"ok": ("✔", OK), "warn": ("⚠", WARN), "fail": ("✖", BAD), "info": ("ℹ", "#7db4ff"),
        "skip": ("–", MUTED), "run": ("↻", "#7db4ff"), "wait": ("·", MUTED)}
OFF_DOT = "#4b5563"


def mono(size=13, bold=False):
    return ctk.CTkFont(family="Consolas", size=size, weight="bold" if bold else "normal")


# ---------------------------------------------------------------- one address
class AddrRow(ctk.CTkFrame):
    """[dot] [icon] value + kind badge / note ........ [Copy] [QR] [switch]"""

    def __init__(self, master, page, cfg, a):
        super().__init__(master, fg_color=CARD, corner_radius=10, border_width=1, border_color=LINE)
        self.page, self.cfg, self.a, self._first = page, cfg, a, True
        self.columnconfigure(2, weight=1)
        self.dot = ctk.CTkLabel(self, text="●", font=F(14), width=22, text_color=OFF_DOT)
        self.dot.grid(row=0, column=0, rowspan=2, padx=(10, 0))
        self.icon = ctk.CTkLabel(self, text=KIND_ICON.get(a["kind"], "🌐"), font=F(18), width=30)
        self.icon.grid(row=0, column=1, rowspan=2, padx=(2, 6), pady=8)
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.grid(row=0, column=2, sticky="w", pady=(8, 0))
        self.value = ctk.CTkLabel(top, text="", font=mono(13, True), anchor="w")
        self.value.pack(side="left")
        self.badge = Badge(top, a["kind"], text=a["label"], bg=CARD)
        self.badge.pack(side="left", padx=10)
        self.note = ctk.CTkLabel(self, text="", font=F(11), anchor="w", justify="left", wraplength=470)
        self.note.grid(row=1, column=2, sticky="w", pady=(0, 8))
        self.copy_btn = button(self, "Copy", self._copy, "ghost", 60)
        self.copy_btn.grid(row=0, column=3, rowspan=2, padx=(6, 2))
        self.qr_btn = button(self, "QR", lambda: page.show_qr_for(self.cfg, self.a), "ghost", 46)
        self.qr_btn.grid(row=0, column=4, rowspan=2, padx=2)
        self.switch = Toggle(self, on=a["on"], command=self._toggle, bg=CARD, on_color=KIND_COLOR.get(a["kind"], OK))
        self.switch.grid(row=0, column=5, rowspan=2, padx=(8, 12))
        self.pulse = Pulse(self.dot)
        self.update_row(a)

    def _copy(self):
        self.page.copy_address(self.cfg, self.a)
        flash_copied(self.copy_btn)

    def _toggle(self, want):
        self.switch.set(want)                                    # slide at once; update_row() corrects it if it failed
        self.page.toggle_address(self.cfg, self.a["key"], want)

    def update_row(self, a):
        prev, first = self.a, self._first
        self.a, self._first = a, False
        on, err, busy = a["on"], a["err"], a["busy"]
        if self.value.cget("text") != a["value"]:
            self.value.configure(text=a["value"])
        # dot + note
        if err:
            dot, note, ncol = BAD, err, BAD
            self.pulse.stop(dot)
        elif on and a["good"]:
            dot, note, ncol = OK, a["note"], OK
            self.pulse.set_colors(OK, "#14664a")
            self.pulse.start()
        elif on or busy:
            dot, note, ncol = WARN, a["note"], WARN
            self.pulse.stop(dot)
        else:
            dot, note, ncol = OFF_DOT, a["note"], MUTED
            self.pulse.stop(dot)
        self.note.configure(text=note, text_color=ncol)
        # on <-> off transition
        if first or prev["on"] != on:
            col = KIND_COLOR.get(a["kind"], ACCENT)
            border = lerp_color(LINE, col, 0.55) if on else LINE
            vcol = TEXT if on else MUTED
            if first:
                self.configure(border_color=border)
                self.value.configure(text_color=vcol)
            else:
                fade(self, "border_color", self.cget("border_color"), border, 220)
                fade(self.value, "text_color", self.value.cget("text_color"), vcol, 220)
        if self.switch.value != on:
            self.switch.set(on, animate=not first)
        self.switch.enable(not busy)
        usable = on and bool(a["value"]) and not busy and a.get("ready", True)
        for b in (self.copy_btn, self.qr_btn):
            b.configure(state="normal" if usable else "disabled")


# ---------------------------------------------------------------- the panel
class StatusPanel(ctk.CTkFrame):
    def __init__(self, master, page):
        super().__init__(master, fg_color=CARD, corner_radius=14, border_width=1, border_color=LINE)
        self.page, self.cfg = page, None
        self._rows, self._keys, self._act_sig = {}, None, None
        self._chip_state, self._report = {}, None

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=16, pady=(12, 4))
        lead = ctk.CTkFrame(top, fg_color="transparent", width=28, height=28)
        lead.pack(side="left", anchor="n")
        lead.pack_propagate(False)
        self.dot = ctk.CTkLabel(lead, text="●", font=F(20), width=26)
        self.dot.pack(expand=True)
        self.spin = Spinner(lead, 20, "#7db4ff", CARD)
        self.pulse = Pulse(self.dot)
        txt = ctk.CTkFrame(top, fg_color="transparent")
        txt.pack(side="left", fill="x", expand=True, padx=(4, 8))
        self.title = ctk.CTkLabel(txt, text="", font=F(15, True), anchor="w", justify="left")
        self.title.pack(anchor="w")
        self.sub = ctk.CTkLabel(txt, text="", font=F(12), text_color=MUTED, anchor="w", justify="left", wraplength=540)
        self.sub.pack(anchor="w")
        self.details_btn = button(top, "Details", lambda: page.open_details(self.cfg), "ghost", 80)
        self.details_btn.pack(side="right", anchor="n")
        self.recheck_btn = button(top, "↻ Re-check", lambda: page.recheck(self.cfg), "ghost", 100)
        self.recheck_btn.pack(side="right", anchor="n", padx=6)

        self.chips = ctk.CTkFrame(self, fg_color="transparent")
        self.chips.pack(fill="x", padx=16, pady=(2, 6))
        self.chip = {}
        for key in netsetup.UI_STEPS:
            b = ctk.CTkButton(self.chips, text="", width=110, height=26, corner_radius=13, font=F(11), fg_color=CARD2,
                              hover_color=LINE, border_width=1, border_color=LINE,
                              command=lambda: page.open_details(self.cfg))
            b.pack(side="left", padx=(0, 6))
            self.chip[key] = b

        self.addrs = ctk.CTkFrame(self, fg_color=CARD2, corner_radius=12)
        self.addrs.pack(fill="x", padx=16, pady=(2, 6))
        head = ctk.CTkFrame(self.addrs, fg_color="transparent")
        head.pack(fill="x", padx=12, pady=(10, 0))
        ctk.CTkLabel(head, text="ADDRESSES", font=F(11, True), text_color=MUTED).pack(side="left")
        self.count = ctk.CTkLabel(head, text="", font=F(11), text_color=MUTED)
        self.count.pack(side="left", padx=8)
        self.stop_all_btn = button(head, "Stop all", lambda: page.set_all(self.cfg, False), "flat", 70)
        self.stop_all_btn.pack(side="right")
        self.start_all_btn = button(head, "Enable all", lambda: page.set_all(self.cfg, True), "flat", 90)
        self.start_all_btn.pack(side="right")
        self.rows = ctk.CTkFrame(self.addrs, fg_color="transparent")
        self.rows.pack(fill="x", padx=8, pady=(2, 0))
        self.wait = ctk.CTkLabel(self.rows, text="Working out how people can reach this share…", font=F(12),
                                 text_color=MUTED)

        pin = ctk.CTkFrame(self.addrs, fg_color="transparent")
        pin.pack(fill="x", padx=12, pady=(8, 10))
        ctk.CTkLabel(pin, text="PIN", font=F(12, True), text_color=MUTED).pack(side="left")
        self.pin_btn = ctk.CTkButton(pin, text="", font=mono(17, True), width=130, height=34, corner_radius=8,
                                     fg_color=CARD, hover_color=LINE, border_width=1, border_color=LINE,
                                     text_color=TEXT, command=self._copy_pin)
        self.pin_btn.pack(side="left", padx=(10, 6))
        self.pin_copy = button(pin, "⧉ Copy PIN", self._copy_pin, "ghost", 100)
        self.pin_copy.pack(side="left")
        self.user = ctk.CTkLabel(pin, text=f"user name: {AUTH_USER}", font=F(11), text_color=MUTED)
        self.user.pack(side="left", padx=12)

        self.acts = ctk.CTkFrame(self, fg_color="transparent")
        self.acts.pack(fill="x", padx=16, pady=(0, 12))

    def _copy_pin(self):
        if self.cfg:
            self.page.copy_pin(self.cfg)
            flash_copied(self.pin_btn)
            flash_copied(self.pin_copy)

    # -- called whenever anything about the selected share changed
    def show(self, cfg):
        new = cfg is not self.cfg or cfg.report is not self._report
        self.cfg, self._report = cfg, cfg.report
        r = cfg.report
        rows = self.page.addresses(cfg)
        key, title, sub = self._headline(r, rows)
        busy = key == "busy"
        self._lead(key, busy)
        self.title.configure(text=title)
        self.sub.configure(text=sub)
        self.recheck_btn.configure(state="disabled" if (r and r.running) else "normal")
        for k in netsetup.UI_STEPS:
            self._chip(k, r.steps[k].state if r else "wait")
        self._draw_addresses(cfg, rows, new)
        if self.pin_btn.cget("text") != cfg.pin:
            self.pin_btn.configure(text=cfg.pin)
        self._draw_actions(cfg, r)
        if new:                                             # a fresh start: a soft highlight that settles
            fade(self, "border_color", ACCENT, LINE, 1100)

    def _headline(self, r, rows):
        key, title, sub = netsetup.headline(r)
        if r is None or r.running or r.steps["server"].state == "fail":
            return key, title, sub
        on = [a for a in rows if a["on"]]
        if any(a["kind"] != "link" for a in on) and r.steps["firewall"].state == "fail":
            return "warn", "Windows Firewall may block other devices", r.steps["firewall"].fix
        link = next((a for a in rows if a["kind"] == "link"), None)
        if link and link["on"] and r.steps["tunnel"].state == "warn":
            return "info", "Public link created. Waiting for it to answer", r.steps["tunnel"].detail
        if link and r.steps["tunnel"].state == "fail":
            others = [a for a in on if a["kind"] != "link"]
            return ("warn", "Public link failed" + (". Your network addresses still work" if others else ""),
                    r.steps["tunnel"].detail)
        if not on:
            return "warn", "Nothing is switched on", "Turn on an address below so devices can connect."
        n = len(on)
        sub = "Anyone with an address and the PIN can connect."
        if any(a["kind"] == "link" for a in on):
            sub += " The public link is encrypted (https); network addresses are not."
        return "ok", f"Sharing on {n} address{'es' if n != 1 else ''}", sub

    def _lead(self, key, busy):
        if busy:
            self.pulse.stop()
            self.dot.pack_forget()
            self.spin.pack(expand=True)
            self.spin.start()
            return
        self.spin.stop()
        self.spin.pack_forget()
        self.dot.pack(expand=True)
        col = COLORS.get(key, MUTED)
        if key == "ok":
            self.pulse.set_colors(OK, "#14664a")
            self.pulse.start()
        else:
            self.pulse.stop(col)

    def _chip(self, k, st):
        icon, col = CHIP.get(st, ("·", MUTED))
        b = self.chip[k]
        b.configure(text=f"{icon} {netsetup.SHORT[k]}")
        old = self._chip_state.get(k)
        if old == st:
            return
        self._chip_state[k] = st
        border = col if st in ("fail", "warn") else LINE
        if old is None:
            b.configure(text_color=col, border_color=border)
        else:
            oc = CHIP.get(old, ("", MUTED))[1]
            fade(b, "text_color", oc, col, 300)
            fade(b, "border_color", b.cget("border_color"), border, 300)

    def _draw_addresses(self, cfg, rows, new):
        keys = tuple(a["key"] for a in rows)
        total_on = sum(a["on"] for a in rows)
        self.count.configure(text=f"{total_on} of {len(rows)} on" if rows else "")
        self.start_all_btn.configure(state="normal" if rows and total_on < len(rows) else "disabled")
        self.stop_all_btn.configure(state="normal" if total_on else "disabled")
        if keys != self._keys or new:
            self._keys = keys
            for w in self.rows.winfo_children():
                w.destroy()
            self._rows = {}
            if not rows:
                self.wait.pack(anchor="w", padx=6, pady=10)
                return
            fresh = []
            for a in rows:
                row = AddrRow(self.rows, self.page, cfg, a)
                row.pack(fill="x", padx=2, pady=3)
                self._rows[a["key"]] = row
                fresh.append(row.value)
            reveal(fresh, "text_color", CARD, [TEXT if a["on"] else MUTED for a in rows], 420, 80)
            return
        for a in rows:
            row = self._rows.get(a["key"])
            if row:
                row.cfg = cfg
                row.update_row(a)

    def _draw_actions(self, cfg, r):
        if r is None:
            return
        sig = (bool(r.problems()), r.running)
        if sig == self._act_sig:
            return
        self._act_sig = sig
        for w in self.acts.winfo_children():
            w.destroy()
        if r.problems():
            button(self.acts, "⧉ Copy error", lambda: self.page.copy_errors(cfg), "ghost", 120).pack(side="left")
        else:
            self.acts.configure(height=1)
