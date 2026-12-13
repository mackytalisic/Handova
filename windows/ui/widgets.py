"""Small reusable widgets shared by the pages: the transfer ProgressPanel, address badges and kind metadata."""
from .common import *

# ---------------------------------------------------------------- progress panel (receiver)
class ProgressPanel(ctk.CTkFrame):
    def __init__(self, master, cancel_text, on_cancel, on_pause=None):
        super().__init__(master, fg_color=CARD, corner_radius=14, border_width=1, border_color=LINE)
        self.columnconfigure(0, weight=1)
        self.title = ctk.CTkLabel(self, text="Idle", anchor="w", font=F(14, True))
        self.title.grid(row=0, column=0, sticky="w", padx=18, pady=(14, 0))
        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.grid(row=0, column=1, rowspan=2, padx=18, pady=(12, 0), sticky="e")
        self.pause = None
        if on_pause:                                       # optional Pause / Resume button (receiver only)
            self.pause = button(actions, "⏸  Pause", on_pause, "ghost", 110, state="disabled")
            self.pause.pack(side="left", padx=(0, 8))
        self.cancel = button(actions, cancel_text, on_cancel, "danger", 120, state="disabled")
        self.cancel.pack(side="left")
        self.bar = ctk.CTkProgressBar(self, height=8, progress_color=ACCENT, fg_color=CARD2)
        self.bar.set(0)
        self.bar.grid(row=1, column=0, sticky="ew", padx=18, pady=(10, 8))
        self.stats = ctk.CTkLabel(self, text=" ", anchor="w", font=F(12), text_color=TEXT)
        self.stats.grid(row=2, column=0, columnspan=2, sticky="w", padx=18)
        self.detail = ctk.CTkLabel(self, text=" ", anchor="w", font=F(12), text_color=MUTED)
        self.detail.grid(row=3, column=0, columnspan=2, sticky="w", padx=18, pady=(0, 14))

    def idle(self, text="Idle"):
        self.title.configure(text=text)
        self.bar.set(0)
        self.stats.configure(text=" ")
        self.detail.configure(text=" ")
        self.cancel.configure(state="disabled")
        if self.pause:
            self.pause.configure(text="⏸  Pause", state="disabled")

    def begin(self, text):
        self.title.configure(text=text)
        self.bar.set(0)
        self.cancel.configure(state="normal")
        if self.pause:
            self.pause.configure(text="⏸  Pause", state="normal")

    def pausing(self):
        if self.pause:
            self.pause.configure(text="Pausing…", state="disabled")

    def paused(self, text):
        """Show a paused transfer: keep the bar and numbers, offer Resume and Cancel."""
        self.title.configure(text=text)
        self.cancel.configure(state="normal")
        if self.pause:
            self.pause.configure(text="▶  Resume", state="normal")

    def update_stats(self, done, total, speed, eta, detail=" "):
        frac = min(1.0, done / total) if total else 0
        self.bar.set(frac)
        tot = f" / {human(total)}" if total else ""
        self.stats.configure(text=f"{frac * 100:.1f}%    {human(done)}{tot}    ↓ {human(speed)}/s    ETA {fmt_eta(eta)}")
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
        super().__init__(master, text="", corner_radius=7, font=F(11, True), height=22, **kw)
        self.set_kind(kind, text)

    def set_kind(self, kind, text=None):
        col = KIND_COLOR.get(kind, MUTED)
        self.configure(text=f" {KIND_ICON.get(kind, '')}  {text or kind_name(kind)} ", text_color=col,
                       fg_color=_tint(self._bg, col, 0.16))


def _tint(bg, col, a):
    from .anim import lerp_color
    return lerp_color(bg, col, a)
