"""Small reusable widgets shared by the pages: the transfer ProgressPanel, address badges and kind metadata."""
from .common import *

# ---------------------------------------------------------------- progress panel (receiver)
class ProgressPanel(ctk.CTkFrame):
    """Transfer status card: a state chip + headline, a coloured bar, and labelled figures.

    States: idle, preparing (indeterminate bar), downloading, pausing, paused, done, failed, cancelled, warn.
    The public methods and the title/bar/cancel/pause attributes are unchanged for existing callers."""
    STATES = {"idle": ("Idle", MUTED, ACCENT), "preparing": ("Preparing", INFO, ACCENT),
              "downloading": ("Downloading", ACCENT, ACCENT), "pausing": ("Pausing", WARN, WARN),
              "paused": ("Paused", WARN, WARN), "done": ("Complete", OK, OK), "failed": ("Failed", BAD, BAD),
              "cancelled": ("Cancelled", MUTED, FAINT), "warn": ("Needs attention", WARN, WARN)}

    def __init__(self, master, cancel_text, on_cancel, on_pause=None):
        super().__init__(master, fg_color=CARD, corner_radius=R_CARD, border_width=1, border_color=LINE)
        self.columnconfigure(0, weight=1)
        self._state = "idle"
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=PAD, pady=(12, 0))
        head.columnconfigure(1, weight=1)
        self.chip = ctk.CTkLabel(head, text=" Idle ", font=F(12, True), corner_radius=7, height=22, text_color=MUTED,
                                 fg_color=CARD2)
        self.chip.grid(row=0, column=0, sticky="w", padx=(0, 10))
        self.title = ctk.CTkLabel(head, text="No download running", anchor="w", font=F(15, True), justify="left",
                                  wraplength=560)
        self.title.grid(row=0, column=1, sticky="ew")
        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.grid(row=0, column=1, rowspan=2, padx=PAD, pady=(12, 0), sticky="e")
        self.pause = None
        if on_pause:                                       # optional Pause / Resume button (receiver only)
            self.pause = button(actions, "⏸  Pause", on_pause, "ghost", 110, state="disabled")
            self.pause.pack(side="left", padx=(0, 8))
        self.cancel = button(actions, cancel_text, on_cancel, "danger", 120, state="disabled")
        self.cancel.pack(side="left")
        self.bar = ctk.CTkProgressBar(self, height=10)
        self.bar.set(0)
        self.bar.grid(row=1, column=0, sticky="ew", padx=PAD, pady=(10, 8))
        figs = ctk.CTkFrame(self, fg_color="transparent")
        figs.grid(row=2, column=0, columnspan=2, sticky="ew", padx=PAD)
        self._fig = {}
        for i, (key, cap) in enumerate((("pct", "Progress"), ("data", "Transferred"), ("speed", "Speed"),
                                        ("eta", "Time left"))):
            figs.columnconfigure(i, weight=1 if key == "data" else 0)
            box = ctk.CTkFrame(figs, fg_color="transparent")
            box.grid(row=0, column=i, sticky="w", padx=(0, 26))
            ctk.CTkLabel(box, text=cap, font=F(11), text_color=MUTED, anchor="w").pack(anchor="w")
            lab = ctk.CTkLabel(box, text="—", font=F(14, True), anchor="w", text_color=TEXT)
            lab.pack(anchor="w")
            self._fig[key] = lab
        self.detail = ctk.CTkLabel(self, text=" ", anchor="w", font=F(12), text_color=MUTED, justify="left",
                                   wraplength=820)
        self.detail.grid(row=3, column=0, columnspan=2, sticky="w", padx=PAD, pady=(6, 12))
        self.stats = self._fig["data"]                     # kept so older code that reads .stats still works

    # -- internals
    def _set_state(self, state):
        label, col, bar = self.STATES[state]
        if self._state == "preparing" and state != "preparing":
            self.bar.stop()
            self.bar.configure(mode="determinate")
        self._state = state
        self.chip.configure(text=f" {label} ", text_color=col, fg_color=_tint(CARD2, col, 0.16) if col != MUTED else CARD2)
        self.bar.configure(progress_color=bar)
        self.title.configure(text_color=TEXT)

    def _figures(self, pct="—", data="—", speed="—", eta="—"):
        for k, v in (("pct", pct), ("data", data), ("speed", speed), ("eta", eta)):
            self._fig[k].configure(text=v)

    # -- public API
    def idle(self, text="Idle", state=None):
        """Back to rest. `state` (done / failed / cancelled / warn) colours the outcome; default is plain idle."""
        keep_bar = state == "done"
        self._set_state(state if state in self.STATES else "idle")
        self.title.configure(text=text if text != "Idle" else "No download running")
        self.bar.set(1 if keep_bar else 0)
        self._figures()
        self.detail.configure(text=" ")
        self.cancel.configure(state="disabled")
        if self.pause:
            self.pause.configure(text="⏸  Pause", state="disabled")

    def begin(self, text):
        """A transfer starts. Until real byte counts arrive the bar just animates, so it never looks stuck."""
        previous = self._state
        self.title.configure(text=text)
        self.cancel.configure(state="normal")
        if self.pause:
            self.pause.configure(text="⏸  Pause", state="normal")
        if text.startswith("Downloading"):
            self._set_state("downloading")
            self.bar.set(0)
            self._figures(pct="0%")
            return
        self._set_state("preparing")
        if previous != "preparing":                        # never start a second animation loop
            self.bar.configure(mode="indeterminate")
            self.bar.start()
        self._figures()
        self.detail.configure(text="Asking the sender what is available right now…")

    def pausing(self):
        self._set_state("pausing")
        self.title.configure(text="Pausing — finishing the current chunk…")
        if self.pause:
            self.pause.configure(text="Pausing…", state="disabled")

    def paused(self, text):
        """Show a paused transfer: keep the bar and numbers, offer Resume and Cancel."""
        self._set_state("paused")
        self.title.configure(text=text)
        self.cancel.configure(state="normal")
        if self.pause:
            self.pause.configure(text="▶  Resume", state="normal")

    def update_stats(self, done, total, speed, eta, detail=" "):
        if self._state != "downloading":
            self._set_state("downloading")
        frac = min(1.0, done / total) if total else 0
        self.bar.set(frac)
        self._figures(pct=f"{frac * 100:.1f}%", data=f"{human(done)}" + (f" of {human(total)}" if total else ""),
                      speed=f"{human(speed)}/s", eta=fmt_eta(eta))
        self.detail.configure(text=detail or " ")


# ---------------------------------------------------------------- address kinds (LAN cable, Wi-Fi, Tailscale …)
KIND_ICON = {"lan": "🔌", "wifi": "📶", "hotspot": "📡", "tailscale": "🔒", "bluetooth": "🔷",
             "virtual": "🧩", "other": "🌐", "link": "🔗", "custom": "✎"}
KIND_COLOR = {"lan": "#60a5fa", "wifi": "#2dd4bf", "hotspot": "#fbbf24", "tailscale": "#a78bfa", "bluetooth": "#60a5fa",
              "virtual": MUTED, "other": MUTED, "link": "#fb923c", "custom": MUTED}
KIND_NOTE = {"lan": "Devices on the same router / switch", "wifi": "Devices on the same Wi-Fi",
             "hotspot": "Devices connected to this PC's hotspot", "tailscale": "Your Tailscale devices (encrypted)",
             "bluetooth": "Bluetooth network", "virtual": "VM / container adapter, rarely what you want",
             "other": "Devices on this network", "link": "Free https link, works from any network",
             "custom": "Typed address"}


def kind_name(kind):
    return "Public link" if kind == "link" else KIND_LABEL.get(kind, "Custom")


class Badge(ctk.CTkLabel):
    """A small rounded tag such as '🔌 LAN cable', tinted with the colour of its kind."""

    def __init__(self, master, kind="other", text=None, bg=CARD2, **kw):
        self._bg = bg
        super().__init__(master, text="", corner_radius=7, font=F(12), height=22, **kw)
        self.set_kind(kind, text)

    def set_kind(self, kind, text=None):
        col = KIND_COLOR.get(kind, MUTED)
        self.configure(text=f" {KIND_ICON.get(kind, '')}  {text or kind_name(kind)} ", text_color=col,
                       fg_color=_tint(self._bg, col, 0.16))


def _tint(bg, col, a):
    from .anim import lerp_color
    return lerp_color(bg, col, a)
