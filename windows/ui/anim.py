"""Small animation helpers for the desktop UI (Tk has no built-in animation).

Everything here is driven by `after()` on the Tk thread, stops by itself when its widget is destroyed, and a newer
animation on the same widget + key replaces the older one, so rapid clicks never fight each other.

  lerp_color / fade   blend two #rrggbb colours / animate a CTk colour option
  tween               run fn(progress 0..1) over some milliseconds
  Toggle              a switch whose knob slides (drawn with PIL, so the edges are smooth)
  Spinner             a rotating arc for "working…"
  Pulse               a gently breathing "live" dot
  flash_copied        the "✓ Copied" button feedback
"""
import math
import tkinter as tk

from PIL import Image, ImageDraw, ImageTk

from .common import *

FRAME_MS = 16


# ---------------------------------------------------------------- colours + easing
def _rgb(c):
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def lerp_color(a, b, t):
    t = max(0.0, min(1.0, t))
    ra, rb = _rgb(a), _rgb(b)
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(ra, rb))


def ease_out(t):
    return 1 - (1 - t) ** 3


def ease_in_out(t):
    return 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def alive(w):
    try:
        return bool(w.winfo_exists())
    except Exception:
        return False


# ---------------------------------------------------------------- tween
def tween(widget, fn, ms=200, key="tween", ease=ease_out, done=None):
    """Call fn(eased progress 0..1) every frame for `ms` ms on `widget`. A newer tween with the same key
    on the same widget cancels this one. Safe if the widget is destroyed meanwhile."""
    tokens = widget.__dict__.setdefault("_anim_tokens", {})
    token = tokens[key] = tokens.get(key, 0) + 1
    t0 = time.perf_counter()

    def step():
        if tokens.get(key) != token or not alive(widget):
            return
        p = min(1.0, (time.perf_counter() - t0) * 1000 / max(ms, 1))
        try:
            fn(ease(p))
        except tk.TclError:
            return
        if p < 1.0:
            widget.after(FRAME_MS, step)
        elif done:
            done()

    step()


def cancel(widget, key="tween"):
    tokens = widget.__dict__.setdefault("_anim_tokens", {})
    tokens[key] = tokens.get(key, 0) + 1


def fade(widget, option, frm, to, ms=250, ease=ease_out, done=None):
    """Animate a CTk colour option (text_color, fg_color, border_color …) from one colour to another."""
    tween(widget, lambda t: widget.configure(**{option: lerp_color(frm, to, t)}), ms, key="fade:" + option,
          ease=ease, done=done)


def reveal(widgets, option="text_color", frm=CARD2, to=TEXT, ms=380, stagger=70):
    """Fade several widgets in one after another. `to` may be one colour or a list matching `widgets`."""
    for i, w in enumerate(widgets):
        target = to[i] if isinstance(to, (list, tuple)) else to
        try:
            w.configure(**{option: frm})
        except tk.TclError:
            continue
        w.after(i * stagger, lambda w=w, target=target: alive(w) and fade(w, option, frm, target, ms))


def scale_of(widget):
    try:
        return float(ctk.ScalingTracker.get_widget_scaling(widget))
    except Exception:
        return 1.0


# ---------------------------------------------------------------- Toggle
class Toggle(tk.Label):
    """An on/off switch. Clicking calls command(new_state); the knob slides to the new side."""
    W, H, N = 44, 24, 12

    def __init__(self, master, on=False, command=None, bg=CARD2, on_color=OK, off_color="#3a4252"):
        self._sc = scale_of(master)
        super().__init__(master, bg=bg, bd=0, highlightthickness=0, cursor="hand2",
                         width=int(self.W * self._sc), height=int(self.H * self._sc))
        self.command, self._bg, self._on_c, self._off_c = command, bg, on_color, off_color
        self._frames = [self._render(i / (self.N - 1)) for i in range(self.N)]
        self._pos = 1.0 if on else 0.0
        self._on, self._enabled = bool(on), True
        self._paint(self._pos)
        self.bind("<Button-1>", self._click)

    def _render(self, p):
        k, w, h = 4, int(self.W * self._sc), int(self.H * self._sc)
        img = Image.new("RGBA", (w * k, h * k), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((0, 0, w * k - 1, h * k - 1), radius=h * k // 2, fill=lerp_color(self._off_c, self._on_c, p))
        pad = h * k * 0.14
        r = h * k / 2 - pad
        cx = pad + r + (w * k - 2 * (pad + r)) * p
        d.ellipse((cx - r, h * k / 2 - r, cx + r, h * k / 2 + r), fill="#ffffff")
        return ImageTk.PhotoImage(img.resize((w, h), Image.Resampling.LANCZOS))

    def _paint(self, p):
        self.configure(image=self._frames[round(p * (self.N - 1))])

    def _click(self, _e=None):
        if self._enabled and self.command:
            self.command(not self._on)

    def set(self, on, animate=True):
        on = bool(on)
        self._on = on
        target, start = (1.0 if on else 0.0), self._pos
        if not animate or not alive(self):
            self._pos = target
            self._paint(target)
            return

        def move(t):
            self._pos = start + (target - start) * t
            self._paint(self._pos)
        tween(self, move, 170, key="toggle", ease=ease_in_out)

    def enable(self, yes=True):
        self._enabled = bool(yes)
        self.configure(cursor="hand2" if yes else "arrow")

    @property
    def value(self):
        return self._on


# ---------------------------------------------------------------- Spinner
class Spinner(tk.Label):
    """A rotating arc. start() / stop(); it also pauses by itself when the widget is destroyed."""
    N = 24

    def __init__(self, master, size=18, color="#7db4ff", bg=CARD):
        sc = scale_of(master)
        px = max(10, int(size * sc))
        super().__init__(master, bg=bg, bd=0, highlightthickness=0, width=px, height=px)
        self._frames = []
        k = 4
        for i in range(self.N):
            img = Image.new("RGBA", (px * k, px * k), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            w = max(2, px * k // 8)
            d.arc((w, w, px * k - w, px * k - w), 0, 360, fill=lerp_color(bg, color, 0.18), width=w)
            d.arc((w, w, px * k - w, px * k - w), i * 360 / self.N, i * 360 / self.N + 100, fill=color, width=w)
            self._frames.append(ImageTk.PhotoImage(img.resize((px, px), Image.Resampling.LANCZOS)))
        self._i, self._running = 0, False
        self.configure(image=self._frames[0])

    def start(self):
        if not self._running:
            self._running = True
            self._tick()

    def stop(self):
        self._running = False

    def _tick(self):
        if not self._running or not alive(self):
            return
        if self.winfo_ismapped():
            self._i = (self._i + 1) % self.N
            self.configure(image=self._frames[self._i])
        self.after(45, self._tick)


# ---------------------------------------------------------------- Pulse
class Pulse:
    """Make a label's text colour breathe between two colours (for a 'live' dot). One timer per label."""

    def __init__(self, label, bright=OK, dim="#14664a", period=1.8):
        self.label, self.bright, self.dim, self.period = label, bright, dim, period
        self.active = False
        self._t0 = time.perf_counter()

    def set_colors(self, bright, dim):
        self.bright, self.dim = bright, dim

    def start(self):
        if not self.active:
            self.active = True
            self._tick()

    def stop(self, color=None):
        self.active = False
        if color and alive(self.label):
            self.label.configure(text_color=color)

    def _tick(self):
        if not self.active or not alive(self.label):
            return
        if self.label.winfo_ismapped():
            t = (math.sin((time.perf_counter() - self._t0) * 2 * math.pi / self.period) + 1) / 2
            try:
                self.label.configure(text_color=lerp_color(self.dim, self.bright, t))
            except tk.TclError:
                return
        self.label.after(70, self._tick)


# ---------------------------------------------------------------- button feedback
COPIED_BG = "#14532d"


def flash_copied(btn, text="✓ Copied", ms=1400):
    """Show 'Copied' on a button, then fade it back to how it was. Calling it again just restarts the flash."""
    if not hasattr(btn, "_orig"):
        btn._orig = (btn.cget("text"), btn.cget("fg_color"), btn.cget("text_color"))
    label, fg, fg_text = btn._orig
    base = fg if isinstance(fg, str) and fg.startswith("#") else CARD2
    btn.configure(text=text, fg_color=COPIED_BG, text_color="#bbf7d0")

    def back():
        if not alive(btn):
            return
        btn.configure(text=label, text_color=fg_text)
        fade(btn, "fg_color", COPIED_BG, base, 350, done=lambda: btn.configure(fg_color=fg))

    cancel(btn, "copied")
    token = btn._anim_tokens["copied"]

    def later():
        if btn._anim_tokens.get("copied") == token and alive(btn):
            back()
    btn.after(ms, later)
