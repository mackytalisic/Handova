"""Small reusable widgets shared by the pages (currently just the transfer ProgressPanel)."""
from .common import *

# ---------------------------------------------------------------- progress panel (receiver)
class ProgressPanel(ctk.CTkFrame):
    def __init__(self, master, cancel_text, on_cancel):
        super().__init__(master, fg_color=CARD, corner_radius=14, border_width=1, border_color=LINE)
        self.columnconfigure(0, weight=1)
        self.title = ctk.CTkLabel(self, text="Idle", anchor="w", font=F(14, True))
        self.title.grid(row=0, column=0, sticky="w", padx=18, pady=(14, 0))
        self.cancel = button(self, cancel_text, on_cancel, "danger", 120, state="disabled")
        self.cancel.grid(row=0, column=1, rowspan=2, padx=18, pady=(12, 0), sticky="e")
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

    def begin(self, text):
        self.title.configure(text=text)
        self.bar.set(0)
        self.cancel.configure(state="normal")

    def update_stats(self, done, total, speed, eta, detail=" "):
        frac = min(1.0, done / total) if total else 0
        self.bar.set(frac)
        tot = f" / {human(total)}" if total else ""
        self.stats.configure(text=f"{frac * 100:.1f}%    {human(done)}{tot}    ↓ {human(speed)}/s    ETA {fmt_eta(eta)}")
        self.detail.configure(text=detail or " ")
