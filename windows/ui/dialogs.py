"""
All pop-up / child windows: the shared Dialog base class (see its docstring for the open/close
fix) plus every concrete dialog -- Settings, optional camera scanner, the QR share window, the
"add a sender" flow, Tailscale / nearby-device pickers, the close-behaviour prompt, the missing-
dufs prompt, and the connection how-to guide.
"""
from . import state
from .common import *
from ..core.transfer import parse_sender_details
from .widgets import KIND_COLOR, KIND_ICON, KIND_NOTE, Badge
from ..utils.diagnostics import log_diagnostic, recent_diagnostics

# ---------------------------------------------------------------- dialogs
class Dialog(ctk.CTkToplevel):
    """A modal window that never shows an unstyled frame, and never leaves a stale grab behind.

    It stays withdrawn while its widgets are built, then maps once the finished layout can be drawn.
    This avoids exposing the native window or CustomTkinter's unstyled widgets during construction.
    Nested dialogs can name their owning dialog, so transient stacking and modal grabs follow the
    actual parent-child chain.

    Construction failing half-way is still handled the same safe way as before: __init_subclass__ wraps
    every dialog's __init__, and if it raises, the half-built withdrawn window is destroyed immediately;
    `_activate` only takes the grab after construction has already succeeded.
    """

    def __init_subclass__(cls, **kw):
        """Wrap every dialog's __init__: if building the window fails half-way, destroy it (so no invisible,
        input-grabbing window is left behind and the app stays closable) and tell the user."""
        super().__init_subclass__(**kw)
        orig = cls.__dict__.get("__init__")
        if orig is None:
            return

        def safe_init(self, *a, **k):
            try:
                orig(self, *a, **k)
            except Exception as e:
                self._abort()
                try:
                    parent = getattr(self, "_fb_owner", None) or getattr(self, "app", None)
                    messagebox.showerror(APP_NAME, f"Could not open this window:\n{e}", parent=parent)
                except Exception:
                    pass
                return
            self._schedule_activation()
        cls.__init__ = safe_init

    def _abort(self):
        try:
            self.destroy()
        except Exception:
            pass

    def destroy(self, restore_owner=True):
        if getattr(self, "_fb_closed", False):
            return
        self._fb_closed = True
        for aid in getattr(self, "_fb_after_ids", ()):
            try:
                self.after_cancel(aid)
            except Exception:
                pass
        getattr(self, "_fb_after_ids", set()).clear()
        try:
            self.grab_release()
        except Exception:
            pass
        try:
            super().destroy()
        except Exception:
            pass
        if not restore_owner:
            return
        previous = getattr(self, "_fb_previous_grab", None)
        try:
            if previous is not None and previous.winfo_exists() and previous.winfo_viewable():
                previous.grab_set()
                previous.focus_force()
            elif self.app.winfo_exists():
                self.app.focus_force()
        except Exception:
            pass

    def __init__(self, app, title, w, h, owner=None):
        owner = owner or app
        # CustomTkinter's Windows title-bar theme helper withdraws, updates, and
        # remaps the window 200 ms after creation. That exposes intermediate
        # paints even though dialogs are built withdrawn, so leave the native
        # title bar alone for these short-lived popups.
        self._deactivate_windows_window_header_manipulation = True
        super().__init__(owner, fg_color=CARD)
        # Tk maps a Toplevel as part of its creation. Withdraw immediately so the
        # operating system cannot paint the blank/native frame while CTk builds it.
        self.withdraw()
        dark_titlebar(self)
        self._fb_reveal_after_paint = os.name == "nt"
        if self._fb_reveal_after_paint:
            # Keep the native window fully transparent during its first mapped
            # paints. Tk's idle flush below lays out CTk widgets; the short hidden
            # map period lets Windows finish its own initial client-area paint.
            try:
                self.attributes("-alpha", 0.0)
            except Exception:
                self._fb_reveal_after_paint = False
        self.app = app
        self._fb_owner = owner
        self._fb_closed = False
        self._fb_after_ids = set()
        try:
            self._fb_previous_grab = self.grab_current()
        except Exception:
            self._fb_previous_grab = None
        self.title(title)
        owner.update_idletasks()
        x = owner.winfo_rootx() + max((owner.winfo_width() - w) // 2, 0)
        y = owner.winfo_rooty() + max((owner.winfo_height() - h) // 3, 0)
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.resizable(False, False)
        self.transient(owner)
        # CTkToplevel schedules its icon update 200 ms after construction. Set the
        # final icon while hidden so that late native title-bar update cannot flicker.
        self._windows_set_titlebar_icon()
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.bind("<Escape>", lambda _e: self.destroy())
        self.bind("<Map>", lambda _e: self._activate(0), add="+")

        self.update_idletasks()

    def _schedule_activation(self):
        if getattr(self, "_fb_closed", False):
            return
        try:
            # Finish geometry and widget drawing before allowing the window to map.
            self.update_idletasks()
            self.deiconify()
            if self._fb_reveal_after_paint:
                self._later(120, self._reveal_after_paint)
            else:
                self._later(0, lambda: self._activate(0))
        except Exception:
            pass

    def _reveal_after_paint(self):
        if self._fb_closed:
            return
        try:
            if not self.winfo_exists():
                return
            self.attributes("-alpha", 1.0)
        except Exception:
            pass
        self._activate(0)

    def _later(self, delay, callback):
        if self._fb_closed:
            return
        holder = []

        def run():
            if holder:
                self._fb_after_ids.discard(holder[0])
            if not self._fb_closed:
                try:
                    if self.winfo_exists():
                        callback()
                except Exception:
                    pass
        try:
            aid = self.after(delay, run)
            holder.append(aid)
            self._fb_after_ids.add(aid)
        except Exception:
            pass

    def _activate(self, tries):
        if getattr(self, "_fb_closed", False):
            return
        try:
            if not self.winfo_exists():
                return
            if not self.winfo_viewable():
                if tries < 30:
                    self._later(40, lambda: self._activate(tries + 1))
                return
            self.lift(self._fb_owner)
            self.focus_force()
            self.grab_set()
        except Exception:
            try:
                self.grab_release()
            except Exception:
                pass
            if tries < 30:
                self._later(40, lambda: self._activate(tries + 1))

    def _windows_set_titlebar_icon(self):
        if getattr(self, "_fb_icon_set", False):
            return
        try:
            if os.name == "nt":
                self.iconbitmap(app_asset("pas_send.ico"))
            self._fb_icon = ImageTk.PhotoImage(brand_image(64))
            self.iconphoto(False, self._fb_icon)
            self._fb_icon_set = True
        except Exception:
            pass

    def label(self, text, **kw):
        return ctk.CTkLabel(self, text=text, anchor="w", font=kw.pop("font", F(13)),
                            text_color=kw.pop("text_color", TEXT), **kw)

    def heading(self, title, subtitle=None, wrap=480):
        """Dialog title plus an optional muted line under it. Returns the subtitle label (or None)."""
        self.label(title, font=F(18, True), wraplength=wrap, justify="left").pack(
            anchor="w", padx=DLG_PAD, pady=(18, 2 if subtitle is not None else 12))
        if subtitle is None:
            return None
        sub = self.label(subtitle, text_color=MUTED, wraplength=wrap, justify="left")
        sub.pack(anchor="w", padx=DLG_PAD, pady=(0, 12))
        return sub

    def footer(self):
        """The action row pinned to the bottom. Pack it before the body so it can never be pushed out of view.
        Convention: main action on the far right, Cancel beside it, secondary tools on the left."""
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(side="bottom", fill="x", padx=DLG_PAD, pady=16)
        return row


class QRShowDialog(Dialog):
    def __init__(self, app, host, port, pin, name="", url=""):
        super().__init__(app, "Share with QR", 420, 600)
        self.host, self.port, self.pin, self.url = host, port, pin, url
        self.name = name or socket.gethostname()
        self.heading("Scan to connect", "Open PasSend ▸ Receive ▸ Scan QR on the other device, "
                     "or use the phone-browser code.", 372)
        self.seg = ctk.CTkSegmentedButton(self, values=["PasSend app", "Phone browser"], command=self.render,
                                          height=CTL_H, font=F(13))
        self.seg.set("Phone browser" if url else "PasSend app")
        self.seg.pack(padx=DLG_PAD, pady=(0, 12), fill="x")
        self.img = ctk.CTkLabel(self, text="")
        self.img.pack(pady=4)
        self.caption = self.label("", text_color=MUTED, justify="center", wraplength=360)
        self.caption.pack(pady=(8, 0))
        row = self.footer()
        button(row, "Save image", self.save, "ghost", 120).pack(side="left")
        button(row, "Close", self.destroy, "primary", 100).pack(side="right")
        self.render("Phone browser" if url else "PasSend app")

    def payload(self, mode):
        if self.url:                                          # public https link
            base, _, frag = self.url.partition("#")           # the E2E key stays in the #fragment, after the query
            frag = f"#{frag}" if frag else ""
            if mode == "PasSend app":                         # same link + PIN: PasSend on a PC reads it; a browser ignores the PIN
                from urllib.parse import quote
                return f"{base}/?pin={quote(self.pin)}&name={quote(self.name)}{frag}"
            return f"{base}/{frag}"
        if mode == "PasSend app":
            return make_payload(self.host, self.port, self.pin, self.name)
        return f"http://{self.host}:{self.port}/"

    def render(self, mode):
        import qrcode
        self.pil = qrcode.make(self.payload(mode), box_size=8, border=2).convert("RGB")
        self.cimg = ctk.CTkImage(self.pil, size=(300, 300))
        self.img.configure(image=self.cimg)
        if mode == "PasSend app":
            self.caption.configure(text=f"{self.host}:{self.port}   •   PIN {self.pin}")
        else:
            where = self.url.partition("#")[0] if self.url else f"http://{self.host}:{self.port}/"
            self.caption.configure(text=f"{where}\nUser: {AUTH_USER}   Password (PIN): {self.pin}")

    def save(self):
        p = filedialog.asksaveasfilename(defaultextension=".png", initialfile="passend-qr.png",
                                         filetypes=[("PNG", "*.png")], parent=self)
        if p:
            self.pil.save(p)


class TailscaleDialog(Dialog):
    def __init__(self, app, on_pick, owner=None):
        super().__init__(app, "Tailscale devices", 580, 520, owner=owner)
        self.on_pick = on_pick
        self.found = {}
        self.status = self.heading("Devices on your Tailscale account", "Loading…", 532)
        # the button row is packed BEFORE the list so it can never be pushed out of view
        row = self.footer()
        button(row, "Use selected", self.use, "primary", 130).pack(side="right")
        button(row, "Cancel", self.destroy, "flat", 80).pack(side="right", padx=8)
        button(row, "↻  Refresh", self.load, "ghost", 100).pack(side="left")
        f, self.tree, self.ph = make_tree(self, ("dev", "os", "state"), "", show="headings", selectmode="browse")
        for c, t, w in (("dev", "Device", 250), ("os", "OS", 80), ("state", "Status", 170)):
            self.tree.heading(c, text=t, anchor="w")
            self.tree.column(c, width=w, anchor="w")
        f.pack(fill="both", expand=True, padx=DLG_PAD)
        self.tree.bind("<Double-1>", lambda e: self.use())
        self.load()

    def load(self):
        self.status.configure(text="Loading…", text_color=MUTED)
        self.tree.delete(*self.tree.get_children())
        self.found = {}
        threading.Thread(target=self._work, daemon=True).start()

    def _work(self):
        st = tailscale_status()
        ui(self._show, st)
        if st:
            for p in st["peers"]:
                if p["online"]:
                    threading.Thread(target=lambda ip=p["ip"]: ui(self._probe, ip, find_senders(ip)),
                                     daemon=True).start()

    def _show(self, st):
        if not self.winfo_exists():
            return
        if not st:
            self.status.configure(text="Tailscale CLI not found. Install Tailscale and sign in, then refresh.",
                                  text_color=WARN)
            return
        peers = sorted(st["peers"], key=lambda p: (not p["online"], p["name"].lower()))
        self.status.configure(text=f"{sum(p['online'] for p in peers)} online of {len(peers)}  ·  "
                                   f"this PC: {st['self']['name']} ({st['self']['ip']})", text_color=MUTED)
        for p in peers:
            self.tree.insert("", "end", iid=p["ip"], values=(f"{p['name']}   {p['ip']}", p["os"],
                                                               "● online" if p["online"] else "offline"))
        set_empty(self.ph, not peers)

    def _probe(self, ip, res):                              # res = [(port, share label), ...]
        if not (self.winfo_exists() and self.tree.exists(ip) and res):
            return
        self.found[ip] = res
        v = list(self.tree.item(ip, "values"))
        v[2] = "● sharing with PasSend" if len(res) == 1 else f"● {len(res)} shares"
        self.tree.item(ip, values=v)
        if len(res) > 1:                                    # one extra row per share (each has its own port + PIN)
            pos = self.tree.index(ip) + 1
            for port, label in res:
                self.tree.insert("", pos, iid=f"{ip}:{port}", values=(f"        ↳ {label}   :{port}", "", "● share"))
                pos += 1

    def use(self):
        sel = self.tree.selection()
        if sel:
            iid = sel[0]
            if ":" in iid:
                addr = iid
            else:
                res = self.found.get(iid)
                addr = f"{iid}:{res[0][0] if res else DEFAULT_PORT}"
            self.on_pick(addr)
            self.destroy()


class NearbyDialog(Dialog):
    """Finds PasSend senders on Wi-Fi / LAN / hotspot / Bluetooth-PAN subnets."""

    def __init__(self, app, on_pick, owner=None):
        super().__init__(app, "Nearby senders", 580, 560, owner=owner)
        self.on_pick = on_pick
        self.status = self.heading("Find senders on this network", "Scanning…", 532)
        self.bar = ctk.CTkProgressBar(self, height=6)
        self.bar.set(0)
        self.bar.pack(fill="x", padx=DLG_PAD, pady=(0, 10))
        row = self.footer()
        button(row, "Use selected", self.use, "primary", 130).pack(side="right")
        button(row, "Cancel", self.destroy, "flat", 80).pack(side="right", padx=8)
        button(row, "↻  Scan again", self.scan, "ghost", 120).pack(side="left")
        self.hint = self.label("", text_color=MUTED, wraplength=532, justify="left")
        self.hint.pack(side="bottom", anchor="w", padx=DLG_PAD)
        f, self.tree, self.ph = make_tree(self, ("name", "addr", "net"), "", show="headings", selectmode="browse")
        for c, t, w in (("name", "Device", 190), ("addr", "Address", 170), ("net", "Network", 150)):
            self.tree.heading(c, text=t, anchor="w")
            self.tree.column(c, width=w, anchor="w")
        f.pack(fill="both", expand=True, padx=DLG_PAD, pady=(0, 6))
        self.tree.bind("<Double-1>", lambda e: self.use())
        self.scan()

    def scan(self):
        self.tree.delete(*self.tree.get_children())
        self.hint.configure(text="")
        self.bar.set(0)
        self.status.configure(text="Scanning Wi-Fi, LAN, hotspot and Bluetooth networks…", text_color=MUTED)
        threading.Thread(target=self._work, daemon=True).start()

    def _work(self):
        res = scan_nearby(progress=lambda n, t: ui(self._prog, n, t))
        ui(self._show, res)

    def _prog(self, n, t):
        if self.winfo_exists():
            self.bar.set(n / max(t, 1))

    def _show(self, res):
        if not self.winfo_exists():
            return
        from ..core.transfer import KIND_LABEL
        self.bar.set(1)
        for r in res:
            self.tree.insert("", "end", iid=f"{r['ip']}:{r['port']}",
                             values=(r["name"], f"{r['ip']}:{r['port']}", KIND_LABEL.get(r["kind"], "")))
        set_empty(self.ph, not res)
        if res:
            self.status.configure(text=f"Found {len(res)} share(s). Select one and enter its PIN next.", text_color=OK)
        else:
            self.status.configure(text="No PasSend senders found.", text_color=WARN)
            self.hint.configure(text="Check that sharing is started, both devices are on the same Wi-Fi / LAN / hotspot, "
                                     "and the sender's firewall allows the port. Guest or public Wi-Fi often blocks "
                                     f"device-to-device traffic. Only ports {DEFAULT_PORT}–{DEFAULT_PORT + PORT_SPAN - 1} "
                                     "are scanned; add other ports by typing the address.")

    def use(self):
        sel = self.tree.selection()
        if sel:
            v = self.tree.item(sel[0], "values")
            ip, port = v[1].rsplit(":", 1)
            self.destroy()
            self.on_pick(ip, int(port), v[0])


class AddSourceDialog(Dialog):
    def __init__(self, app, on_ok, addr="", name="", owner=None, pin="", editing=False):
        title = "Edit sender" if editing else "Add sender"
        super().__init__(app, title, 540, 700, owner=owner)
        self.on_ok = on_ok
        self.heading(title, "Scan a QR code, find a sender nearby, or type the details below.", 492)
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", padx=DLG_PAD, pady=(0, 10))
        sources = (("Image file", self.import_img), ("Paste", self.paste_img), ("Nearby", self.nearby),
                   ("Tailscale", self.ts))
        for i, (text, cmd) in enumerate(sources):
            row.columnconfigure(i, weight=1, uniform="source")
            button(row, text, cmd, "ghost", 60).grid(row=0, column=i, sticky="ew", padx=(0 if i == 0 else 6, 0))
        cam = ctk.CTkFrame(self, fg_color="transparent")
        cam.pack(fill="x", padx=DLG_PAD, pady=(0, 4))
        self.camera_menu = ctk.CTkOptionMenu(cam, values=["Searching for cameras…"], height=CTL_H,
                                             font=F(13), dynamic_resizing=False)
        self.camera_menu.pack(side="left", fill="x", expand=True)
        self.camera_menu.configure(state="disabled")
        self.camera_scan_btn = button(cam, "Scan", self.scan, "ghost", 64)
        self.camera_scan_btn.pack(side="left", padx=(6, 0))
        self.camera_scan_btn.configure(state="disabled")
        self.camera_stop_btn = button(cam, "Stop", self.stop_camera, "flat", 56)
        self.camera_stop_btn.pack(side="left", padx=(4, 0))
        self.camera_stop_btn.configure(state="disabled")
        self.camera_view = ctk.CTkLabel(self, text="", width=224, height=168, fg_color=CARD2, corner_radius=R_CTL)
        self.camera_status = ctk.CTkLabel(self, text="Searching for cameras…", text_color=MUTED, font=F(12), anchor="w")
        self.camera_status.pack(fill="x", padx=DLG_PAD, pady=(0, 6))
        self._camera = None
        self._camera_names = []
        self._camera_frame_pending = False
        self._camera_cancelled = False
        self.bind("<Destroy>", self._camera_destroyed, add="+")
        self._load_cameras()
        self.label("Address  (ip:port)").pack(anchor="w", padx=DLG_PAD)
        self.addr = entry(self, placeholder_text=f"192.168.1.20:{DEFAULT_PORT}")
        self.addr.pack(fill="x", padx=DLG_PAD, pady=(2, 10))
        self.label("PIN").pack(anchor="w", padx=DLG_PAD)
        self.pin = entry(self)
        self.pin.pack(fill="x", padx=DLG_PAD, pady=(2, 10))
        if pin:
            self.pin.insert(0, pin)
        self.label("Name  (optional)").pack(anchor="w", padx=DLG_PAD)
        self.name = entry(self)
        self.name.pack(fill="x", padx=DLG_PAD, pady=(2, 16))
        button(self, "Save changes" if editing else "Add sender", self.ok, "primary").pack(fill="x", padx=DLG_PAD)
        if addr:
            self.addr.insert(0, addr)
        if name:
            self.name.insert(0, name)
        if addr:
            self.after(300, self.pin.focus)

    def fill(self, text):
        d = parse_payload(text)
        if not d:
            return show_error(self.app, "This QR code is not a PasSend code.", owner=self)
        self.on_ok(d)
        self.destroy()

    def _load_cameras(self):
        def work():
            try:
                from ..utils.camera_scanner import list_cameras
                names, error = list_cameras(), None
            except Exception as exc:
                names, error = [], exc
            ui(self._cameras_loaded, names, error)
        threading.Thread(target=work, daemon=True).start()

    def _cameras_loaded(self, names, error):
        if not self.winfo_exists():
            return
        if error:
            log_diagnostic("Camera list", f"{type(error).__name__}: {error}")
        if not names:
            self.camera_menu.configure(values=["No camera found"])
            self.camera_menu.set("No camera found")
            self.camera_status.configure(text="No camera found. Plug in or start a virtual/phone camera, or use Image file or Paste.",
                                         text_color=WARN)
            return
        seen, labels = {}, []
        for name in names:                         # keep duplicate device names distinguishable
            seen[name] = seen.get(name, 0) + 1
            labels.append(name if seen[name] == 1 else f"{name} ({seen[name]})")
        self._camera_names = labels
        self.camera_menu.configure(values=labels, state="normal", command=self._camera_picked)
        # Prefer a phone/virtual camera when one is present, otherwise the first device.
        pick = next((i for i, n in enumerate(labels) if any(k in n.lower() for k in ("virtual", "phone", "droidcam", "iriun", "camo", "poco"))), 0)
        self.camera_menu.set(labels[pick])
        self.camera_scan_btn.configure(state="normal")
        self.camera_status.configure(text="Pick a camera and press Scan. Hold a PasSend QR code in view.", text_color=MUTED)

    def _camera_picked(self, _label):
        if self._camera and self._camera.alive():  # switch camera while scanning
            self._start_camera()

    def scan(self):
        self._start_camera()

    def _start_camera(self):
        label = self.camera_menu.get()
        if label not in self._camera_names:
            return
        previous = self._camera
        if previous:
            previous.stop()
        from ..utils.camera_scanner import CameraScanner
        self._camera_cancelled = False
        self.camera_scan_btn.configure(state="disabled")
        self.camera_stop_btn.configure(state="normal")
        self.camera_view.pack(pady=(0, 4), before=self.camera_status)
        self.camera_status.configure(text="Starting camera…", text_color=MUTED)
        scanner = None

        def on_frame(img):
            if not self._camera_frame_pending:
                self._camera_frame_pending = True
                ui(self._camera_show, scanner, img)

        def on_code(text):
            ui(self._camera_done, scanner, text, None)

        def on_error(exc):
            ui(self._camera_done, scanner, "", exc)
        scanner = self._camera = CameraScanner(self._camera_names.index(label), on_frame, on_code, on_error,
                                               previous=previous)

    def _camera_show(self, scanner, img):
        self._camera_frame_pending = False
        if scanner is not self._camera or not self.winfo_exists():
            return
        photo = ctk.CTkImage(light_image=img, dark_image=img, size=(224, max(1, round(224 * img.height / img.width))))
        self.camera_view.configure(image=photo)
        self.camera_view.image = photo
        self.camera_status.configure(text="Scanning… hold a PasSend QR code in view.", text_color=MUTED)

    def _camera_done(self, scanner, text, error):
        if scanner is not self._camera or not self.winfo_exists():
            return
        self._camera = None
        self._reset_camera_ui()
        if text:
            self.camera_status.configure(text="PasSend QR code detected.", text_color=OK)
            return self.fill(text)
        log_diagnostic("Camera scanner", f"{type(error).__name__}: {error}")
        self.camera_status.configure(text="Camera could not start. See Settings > Diagnostics & Logs.", text_color=WARN)
        show_error(self.app, "The camera could not be opened. Close other apps using it, or pick another camera.",
                   details=str(error), owner=self)

    def _reset_camera_ui(self):
        self.camera_view.configure(image=None)
        self.camera_view.image = None
        self.camera_view.pack_forget()
        self.camera_scan_btn.configure(state="normal")
        self.camera_stop_btn.configure(state="disabled")

    def stop_camera(self):
        if self._camera:
            self._camera.stop()
            self._camera = None
            self._reset_camera_ui()
            self.camera_status.configure(text="Camera scan stopped.", text_color=MUTED)

    def _camera_destroyed(self, event):
        if event.widget is self and self._camera:
            self._camera.stop()
            self._camera = None

    def paste_img(self):
        try:
            text = decode_qr_clipboard()
        except ImportError as e:
            return show_error(self.app, "Clipboard QR support is unavailable.", details=str(e), owner=self)
        except Exception as e:
            return show_error(self.app, "Could not read a QR code from the clipboard.", details=str(e), owner=self)
        if text:
            return self.fill(text)
        try:                                               # no QR image: try sender details copied as text
            clip = self.clipboard_get()
        except Exception:
            clip = None
        if clip is None:
            return messagebox.showwarning(APP_NAME, "Copy a QR image or PasSend address first, then click Paste.", parent=self)
        d, why = parse_sender_details(clip)
        if not d:
            return show_error(self.app, why, title="Can't use the pasted details", kind="warning", owner=self)
        self.addr.delete(0, "end")
        self.addr.insert(0, source_addr(d))
        self.pin.delete(0, "end")
        self.pin.insert(0, d["pin"])
        if d.get("name") and d["name"] != d["host"] and not self.name.get().strip():
            self.name.insert(0, d["name"])

    def import_img(self):
        p = filedialog.askopenfilename(parent=self, filetypes=[("Images", "*.png *.jpg *.jpeg *.bmp *.webp")])
        if p:
            try:
                t = decode_qr_image(p)
            except ImportError:
                return show_error(self.app, "QR image decoding needs pyzbar and Pillow.", owner=self)
            if t:
                self.fill(t)
            else:
                messagebox.showwarning(APP_NAME, "No QR code found in that image.", parent=self)

    def _set_addr(self, a, name=""):
        self.addr.delete(0, "end")
        self.addr.insert(0, a)
        if name and not self.name.get().strip():
            self.name.insert(0, name)
        self.pin.focus()

    def nearby(self):
        NearbyDialog(self.app, lambda ip, port, name: self._set_addr(f"{ip}:{port}", name), owner=self)

    def ts(self):
        TailscaleDialog(self.app, lambda a: self._set_addr(a), owner=self)

    def ok(self):
        a, pin = self.addr.get().strip(), self.pin.get().strip()
        d = parse_payload(f"{a} {pin}") if a and pin else parse_payload(a)
        if not d:
            return show_error(self.app, "Address and PIN are required.", owner=self)
        if self.name.get().strip():
            d["name"] = self.name.get().strip()
        self.on_ok(d)
        self.destroy()


class CloseDialog(Dialog):
    def __init__(self, app, busy, on_choice):
        super().__init__(app, "Close PasSend", 440, 270)
        self.on_choice = on_choice
        msg = ("Sharing and downloads keep going from the system tray." if busy
               else "PasSend can wait in the system tray, ready to share.")
        row = self.footer()
        button(row, "Run in background", lambda: self.pick("tray"), "primary", 160).pack(side="right")
        button(row, "Cancel", self.destroy, "flat", 80).pack(side="right", padx=8)
        button(row, "Quit", lambda: self.pick("quit"), "danger", 80).pack(side="left")
        self.heading("Keep running in the background?", msg, 392)
        self.remember = ctk.CTkCheckBox(self, text="Remember my choice", font=F(13), text_color=MUTED)
        self.remember.pack(anchor="w", padx=DLG_PAD)

    def pick(self, c):
        r = bool(self.remember.get())
        self.destroy()
        self.on_choice(c, r)


class SettingsDialog(Dialog):
    def __init__(self, app):
        super().__init__(app, "Settings", 620, 720)
        button(self.footer(), "Close", self.destroy, "primary", 100).pack(side="right")
        self.heading("Settings")
        body = ctk.CTkScrollableFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=(8, 6))

        def lab(text, **kw):
            py = kw.pop("pady", 0)
            l = ctk.CTkLabel(body, text=text, anchor="w", justify="left", font=kw.pop("font", F(13)),
                             text_color=kw.pop("text_color", TEXT), **kw)
            l.pack(anchor="w", fill="x", padx=16, pady=py)
            return l

        def section(text, first=False):
            if not first:
                ctk.CTkFrame(body, height=1, fg_color=LINE, corner_radius=0).pack(fill="x", padx=16, pady=(0, 14))
            lab(text, font=F(15, True), pady=(0, 2))

        # -- background behaviour
        section("When I close the window", first=True)
        self.close = ctk.CTkOptionMenu(body, values=["Ask every time", "Run in background", "Quit"],
                                       command=self.set_close, width=220, height=CTL_H, font=F(13))
        self.close.set({"ask": "Ask every time", "tray": "Run in background", "quit": "Quit"}[
            app.settings.get("close_action", "ask")])
        self.close.pack(anchor="w", padx=16, pady=(4, 20))

        # -- public link method
        section("Public link method")
        self.tunnel = ctk.CTkOptionMenu(body, values=list(self.TUNNEL_CHOICES),
                                        command=self.set_tunnel, width=320, height=CTL_H, font=F(13))
        self.tunnel.set(next(k for k, v in self.TUNNEL_CHOICES.items()
                             if v == app.settings.get("tunnel_provider", "cloudflare")))
        self.tunnel.pack(anchor="w", padx=16, pady=(4, 2))
        lab("Cloudflare downloads a small helper (about 53 MiB) the first time. SSH uses the OpenSSH client built "
            "into Windows 10/11, so nothing is downloaded. Cloudflare falls back to SSH if it fails (download problem, rate limit). "
            "Applies to the next public link.", text_color=MUTED, font=F(12), wraplength=520, pady=(0, 20))

        # -- dufs (always bundled with the app now; nothing to pick here any more)
        section("File server (dufs)")
        self.rc_state = lab("Checking…", text_color=MUTED, wraplength=520)
        self.rc_loading = ctk.CTkProgressBar(body, mode="indeterminate", height=5)
        self.rc_loading.pack(fill="x", padx=16, pady=(2, 4))
        self.rc_loading.start()
        lab("Bundled with PasSend (about 2 MB) -- there is nothing to configure.", text_color=MUTED, font=F(12),
            wraplength=520, pady=(2, 20))
        self.refresh_rc()

        # -- firewall
        if fw_supported():
            section("Windows Firewall")
            lab("Lets other devices reach this PC while sharing. Needs administrator approval.",
                text_color=MUTED, font=F(12), wraplength=520)
            row = ctk.CTkFrame(body, fg_color="transparent")
            row.pack(anchor="w", padx=16, pady=8)
            self.port = entry(row, width=80)
            self.port.insert(0, str(app.sender.port.get() or DEFAULT_PORT))
            self.port.pack(side="left")
            button(row, "Allow", lambda: self.fw(True), "primary", 80).pack(side="left", padx=6)
            button(row, "Remove rule", lambda: self.fw(False), "ghost", 110).pack(side="left")
            self.fw_state = lab("", text_color=MUTED)
            self.refresh_fw()
            lab("PasSend firewall rules (existing names start with Handova-)", font=F(13, True), pady=(8, 4))
            f, self.fw_rules, self.fw_rules_empty = make_tree(
                body, ("state",), "No PasSend firewall rules found", show="tree headings", selectmode="browse", height=4)
            self.fw_rules.heading("#0", text="Port", anchor="w")
            self.fw_rules.column("#0", width=100, stretch=False)
            self.fw_rules.heading("state", text="Status", anchor="w")
            self.fw_rules.column("state", width=320, anchor="w")
            self.fw_rules.tag_configure("active", foreground=OK)
            self.fw_rules.tag_configure("idle", foreground=WARN)
            self.fw_rules.tag_configure("missing", foreground=MUTED)
            f.pack(fill="x", padx=16, pady=(0, 4))
            row = ctk.CTkFrame(body, fg_color="transparent")
            row.pack(anchor="w", padx=16, pady=(0, 8))
            button(row, "Refresh list", self.refresh_fw_rules, "ghost", 110).pack(side="left")
            button(row, "Remove selected", self.remove_fw_rule, "flat", 130).pack(side="left", padx=6)
            lab("Saved app rules are removed after their share stops, and checked again on next launch.",
                text_color=MUTED, font=F(12), wraplength=520, pady=(4, 16))

        # -- network help
        section("Connection options")
        lab("Same Wi-Fi / router, LAN cable, phone hotspot, Bluetooth network, Tailscale.", text_color=MUTED,
            font=F(12), wraplength=520)
        button(body, "How do I connect?", lambda: NetworkGuideDialog(self.app, owner=self), "ghost", 160).pack(anchor="w", padx=16, pady=8)
        button(body, "Diagnostics & logs", lambda: DiagnosticsDialog(self.app, owner=self), "ghost", 180).pack(
            anchor="w", padx=16, pady=(4, 12))

        # -- cache / app data on disk
        section("Storage")
        lab("PasSend settings and transfer history stay in the existing %APPDATA%\\Handova folder (not the "
            "shared files themselves).", text_color=MUTED, font=F(12), wraplength=520)
        self.cache_state = lab("Checking…", text_color=MUTED, wraplength=520, pady=(4, 2))
        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(anchor="w", padx=16, pady=(4, 2))
        button(row, "Open folder", self.open_cache_dir, "ghost", 110).pack(side="left")
        button(row, "Clear saved history", self.clear_cache_history, "ghost", 150).pack(side="left", padx=6)
        button(row, "Reset settings", self.reset_cache_settings, "flat", 130).pack(side="left")
        lab("Clear saved history removes the Sent / Received lists. Reset settings puts the options above "
            "back to their defaults; your shares and saved senders are kept either way.",
            text_color=MUTED, font=F(12), wraplength=520, pady=(4, 16))
        self.refresh_cache_state()

    TUNNEL_CHOICES = {"Cloudflare (downloads a helper once)": "cloudflare", "SSH (no download)": "ssh"}

    # ---- cache / app data
    def refresh_cache_state(self):
        def work():
            try:
                size = human(dir_size(config_dir()))
            except OSError:
                size = "unknown"
            ui(self._cache_state_show, size)
        threading.Thread(target=work, daemon=True).start()

    def _cache_state_show(self, size):
        if self.winfo_exists():
            self.cache_state.configure(text=f"{config_dir()}   ·   {size} on disk")

    def open_cache_dir(self):
        open_path(config_dir())

    def clear_cache_history(self):
        if not messagebox.askyesno(APP_NAME, "Clear the Sent and Received history lists? This cannot be undone.",
                                   parent=self):
            return
        state.HIST.clear("sent")
        state.HIST.clear("received")
        self.app.history.refresh()
        self.refresh_cache_state()

    def reset_cache_settings(self):
        if not messagebox.askyesno(APP_NAME, "Reset PasSend's settings to their defaults? Your shares and saved "
                                   "senders are kept.", parent=self):
            return
        self.app.settings.clear()
        save_json("settings.json", self.app.settings)
        self.refresh_cache_state()
        self.destroy()
        SettingsDialog(self.app)

    def set_tunnel(self, v):
        self.app.settings["tunnel_provider"] = self.TUNNEL_CHOICES[v]
        save_json("settings.json", self.app.settings)

    def set_close(self, v):
        self.app.settings["close_action"] = {"Ask every time": "ask", "Run in background": "tray", "Quit": "quit"}[v]
        save_json("settings.json", self.app.settings)

    # ---- dufs
    def refresh_rc(self):
        try:
            self.rc_loading.pack(fill="x", padx=16, pady=(2, 4))
            self.rc_loading.start()
        except Exception:
            pass
        def work():
            path = state.DUFS
            ver = dufs_version(path) if path else None
            src = dufs_source(path, self.app.settings.get("dufs_path"))
            if ver:
                ui(self._rc_show, f"{ver}\n{path}\nSource: {src}", MUTED)
            else:
                ui(self._rc_show, "dufs not found -- this build may be missing it; try reinstalling PasSend, or "
                                  "run “winget install sigoden.Dufs”.", WARN)
        threading.Thread(target=work, daemon=True).start()

    def _rc_show(self, text, color):
        if self.winfo_exists():
            try:
                self.rc_loading.stop()
                self.rc_loading.pack_forget()
            except Exception:
                pass
            self.rc_state.configure(text=text, text_color=color)

    # ---- firewall
    def _p(self):
        try:
            return int(self.port.get())
        except ValueError:
            return DEFAULT_PORT

    def refresh_fw(self):
        self.refresh_fw_rules()
        def work():
            ok = fw_exists(self._p())
            ui(lambda: self.fw_state.configure(text=("● Rule active for port " if ok else "○ No rule for port ") + str(self._p()),
                                               text_color=OK if ok else WARN))
        threading.Thread(target=work, daemon=True).start()

    def refresh_fw_rules(self):
        def work():
            tracked = self.app._tracked_firewall_ports()
            actual = fw_rule_ports()
            rows = []
            for port in sorted(tracked | actual):
                if port not in actual:
                    status, tag = "Saved; cleanup pending", "missing"
                elif self.app._firewall_port_in_use(port):
                    status, tag = "Allowed · share is using this port", "active"
                else:
                    status, tag = "Allowed · no active share", "idle"
                rows.append((port, status, tag))
            ui(self._show_fw_rules, rows)
        threading.Thread(target=work, daemon=True).start()

    def _show_fw_rules(self, rows):
        if not self.winfo_exists():
            return
        self.fw_rules.delete(*self.fw_rules.get_children())
        for port, status, tag in rows:
            self.fw_rules.insert("", "end", iid=str(port), text=str(port), values=(status,), tags=(tag,))
        set_empty(self.fw_rules_empty, not rows)

    def remove_fw_rule(self):
        sel = self.fw_rules.selection()
        if not sel:
            return messagebox.showinfo(APP_NAME, "Select a firewall rule first.", parent=self)
        port = int(sel[0])
        if self.app._firewall_port_in_use(port):
            return messagebox.showinfo(APP_NAME, "Stop the share using this port before removing its rule.", parent=self)
        self.app.fw_action(port, False, done=self.refresh_fw)

    def fw(self, add):
        self.fw_state.configure(text="Waiting for administrator approval…", text_color=MUTED)
        self.app.fw_action(self._p(), add, self.refresh_fw)


class DufsMissingDialog(Dialog):
    def __init__(self, app):
        super().__init__(app, "dufs needed", 520, 540)
        self.heading("dufs wasn't found",
                     "PasSend uses dufs to send files. It can download the official copy for you "
                     "(about 2 MB, checked against GitHub's published checksum), or you can point it at one "
                     "you already have.", 472)
        self.msg = self.label("", text_color=WARN, wraplength=472, justify="left")
        self.msg.pack(anchor="w", padx=DLG_PAD)
        self.bar = ctk.CTkProgressBar(self, height=8)
        self.bar.set(0)
        self.copy_btn = button(self, "Copy error", self._copy, "ghost", 110)
        self.err_text = ""
        button(self.footer(), "Close", self.destroy, "flat", 80).pack(side="right")
        col = self.col = ctk.CTkFrame(self, fg_color="transparent")
        col.pack(fill="x", padx=DLG_PAD, pady=16)
        self.auto_btn = button(col, "⬇  Download and set up automatically", self.auto, "primary")
        self.auto_btn.pack(fill="x", pady=4)
        button(col, "Locate dufs.exe…", self.locate, "ghost").pack(fill="x", pady=4)
        button(col, "Install with winget", self.install, "ghost").pack(fill="x", pady=4)
        button(col, "↻  Re-detect", self.redetect, "ghost").pack(fill="x", pady=4)

    # -- automatic download
    def auto(self):
        from ..core import netsetup
        self.auto_btn.configure(state="disabled", text="Downloading…")
        self.copy_btn.pack_forget()
        self.msg.configure(text="Contacting GitHub…", text_color=MUTED)
        self.bar.set(0)
        self.bar.pack(fill="x", padx=DLG_PAD, before=self.col)

        def progress(done, total):
            ui(self._progress, done, total)

        def work():
            try:
                path, ver, verified = netsetup.install_dufs(progress)
                if not dufs_version(path):
                    raise netsetup.InstallError("dufs was downloaded but did not run (“dufs --version” failed). "
                                                "Antivirus may have blocked it.")
                ui(self._installed, path, ver, verified)
            except Exception as e:
                ui(self._install_failed, str(e) if isinstance(e, netsetup.InstallError) else f"{type(e).__name__}: {e}")
        threading.Thread(target=work, daemon=True).start()

    def _progress(self, done, total):
        if not self.winfo_exists():
            return
        if total:
            self.bar.set(done / total)
        self.msg.configure(text=f"Downloading dufs… {human(done)}" + (f" of {human(total)}" if total else ""),
                           text_color=MUTED)

    def _installed(self, path, ver, verified):
        self.app.set_dufs(path, custom=True)
        if self.winfo_exists():
            self.destroy()

    def _install_failed(self, text):
        if not self.winfo_exists():
            return
        self.bar.pack_forget()
        self.auto_btn.configure(state="normal", text="⬇  Try the automatic download again")
        self.err_text = text
        self.msg.configure(text=text, text_color=WARN)
        self.copy_btn.pack(anchor="w", padx=DLG_PAD, pady=(8, 0), before=self.col)

    def _copy(self):
        copy_text(self, self.err_text)
        self.copy_btn.configure(text="Copied ✓")

    def locate(self):
        p = filedialog.askopenfilename(parent=self, title="Select dufs executable",
                                       filetypes=[("dufs", "dufs.exe dufs"), ("All files", "*.*")])
        if not p:
            return

        def work():
            ver = dufs_version(p)
            ui(self._located, p, ver)
        threading.Thread(target=work, daemon=True).start()

    def _located(self, p, ver):
        if ver:
            self.app.set_dufs(p, custom=True)
            self.destroy()
        elif self.winfo_exists():
            self.msg.configure(text="That file didn't respond like dufs.", text_color=WARN)

    def install(self):
        try:
            subprocess.Popen(["winget", "install", "-e", "--id", "sigoden.Dufs", "--accept-source-agreements",
                              "--accept-package-agreements"], creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
            self.msg.configure(text="Installing in a new window… when it finishes, click Re-detect.", text_color=MUTED)
        except Exception:
            self.msg.configure(text="winget isn't available. Use the automatic download instead.", text_color=WARN)

    def redetect(self):
        if self.app.redetect_dufs():
            self.destroy()
        else:
            self.msg.configure(text="Still not found. You may need to restart PasSend after installing.", text_color=WARN)


class DiagnosticsDialog(Dialog):
    def __init__(self, app, owner=None):
        super().__init__(app, "Diagnostics & Logs", 760, 540, owner=owner)
        row = self.footer()
        self.heading("Diagnostics & logs")
        button(row, "Refresh", self.refresh, "ghost", 100).pack(side="left")
        button(row, "Copy logs", self.copy, "ghost", 110).pack(side="left", padx=8)
        button(row, "Close", self.destroy, "primary", 90).pack(side="right")
        self.box = ctk.CTkTextbox(
            self, font=mono(12), border_width=1, wrap="word")
        self.box.pack(fill="both", expand=True, padx=DLG_PAD)
        self.refresh()

    def refresh(self):
        lines = recent_diagnostics()
        self.box.configure(state="normal")
        self.box.delete("1.0", "end")
        self.box.insert("1.0", "\n".join(lines) if lines else "No diagnostics have been recorded.")
        self.box.configure(state="disabled")

    def copy(self):
        copy_text(self, self.box.get("1.0", "end").strip())


# ---------------------------------------------------------------- errors you can copy
class ErrorDialog(Dialog):
    """Replaces the native message box for errors: the text is selectable and has a Copy button."""

    def __init__(self, app, message, details="", title=None, owner=None, kind="error"):
        warn = kind == "warning"
        super().__init__(app, title or APP_NAME, 560, 360, owner=owner)
        self.text = message + (("\n\n" + details) if details else "")
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=DLG_PAD, pady=(18, 10))
        ctk.CTkLabel(head, text="⚠" if warn else "✖", font=F(22, True), text_color=WARN if warn else BAD,
                     width=34).pack(side="left")
        ctk.CTkLabel(head, text=title or ("Something needs attention" if warn else "Something went wrong"),
                     font=F(18, True), anchor="w").pack(side="left", padx=8)
        row = self.footer()
        self.copy_btn = button(row, "⧉  Copy error", self.copy, "ghost", 130)
        self.copy_btn.pack(side="left")
        button(row, "OK", self.destroy, "primary", 90).pack(side="right")
        box = ctk.CTkTextbox(self, font=mono(12), wrap="word", border_width=1)
        box.pack(fill="both", expand=True, padx=DLG_PAD)
        box.insert("1.0", self.text)
        box.configure(state="disabled")                       # read-only, but still selectable (Ctrl+C works)

    def copy(self):
        copy_text(self, self.text)
        self.copy_btn.configure(text="✓  Copied")


# ---------------------------------------------------------------- how should people reach this share?
class AddrChoice(ctk.CTkFrame):
    """One selectable address: icon, address, kind badge, a note, and a sliding switch. Click anywhere to toggle."""

    def __init__(self, master, key, title, kind, note, on, on_change, monospace=True, dim=False):
        super().__init__(master, fg_color=CARD2, corner_radius=R_BOX, border_width=1, border_color=LINE)
        from .anim import Toggle
        self.key, self.kind, self.on_change, self._on, self._hover = key, kind, on_change, bool(on), False
        self.columnconfigure(1, weight=1)
        col = KIND_COLOR.get(kind, MUTED)
        self.icon = ctk.CTkLabel(self, text=KIND_ICON.get(kind, "🌐"), font=F(20), width=44, text_color=col)
        self.icon.grid(row=0, column=0, rowspan=2, padx=(10, 0), pady=10)
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.grid(row=0, column=1, sticky="w", pady=(10, 0))
        self.title = ctk.CTkLabel(top, text=title, text_color=MUTED if dim else TEXT,
                                  font=mono(15, True) if monospace else F(14, True))
        self.title.pack(side="left")
        Badge(top, kind, bg=CARD2).pack(side="left", padx=10)
        self.note = ctk.CTkLabel(self, text=note, font=F(12), text_color=MUTED, anchor="w", justify="left", wraplength=380)
        self.note.grid(row=1, column=1, sticky="w", pady=(0, 10))
        self.switch = Toggle(self, on=on, command=lambda v: self.set(v), bg=CARD2)
        self.switch.grid(row=0, column=2, rowspan=2, padx=16)
        for w in (self, self.icon, self.title, self.note, top):
            w.bind("<Button-1>", lambda e: self.set(not self._on))
            w.bind("<Enter>", lambda e: self._hovering(True))
            w.bind("<Leave>", lambda e: self._hovering(False))
        self._paint(animate=False)

    def _hovering(self, v):
        self._hover = v
        self._paint()

    def _paint(self, animate=True):
        from .anim import fade, lerp_color
        col = KIND_COLOR.get(self.kind, ACCENT)
        border = col if self._on else (LINE_HI if self._hover else LINE)
        bg = lerp_color(CARD2, col, 0.10) if self._on else CARD2
        self.switch.configure(bg=bg)                  # the toggle is a plain Tk label: tint it with the card
        if animate:
            fade(self, "border_color", self.cget("border_color"), border, 160)
            fade(self, "fg_color", self.cget("fg_color"), bg, 160)
        else:
            self.configure(border_color=border, fg_color=bg)

    def set(self, v, animate=True):
        v = bool(v)
        if v == self._on:
            return
        self._on = v
        self.switch.set(v, animate)
        self._paint(animate)
        self.on_change()

    @property
    def selected(self):
        return self._on


class ShareOptionsDialog(Dialog):
    """Pick which addresses this share is reachable on: any number of this PC's network addresses, or all of them,
    and/or a public https link. Each can be stopped / enabled again later from the status panel."""

    def __init__(self, app, share_name, port, ifaces, picked, link, on_ok):
        n = len(ifaces)
        super().__init__(app, "Start sharing", 600, min(720, 262 + 84 * (max(1, n) + 1)))
        self.on_ok, self.rows, self.link_row = on_ok, [], None
        self._app = app
        self.heading(f"Where should “{share_name}” be available?",
                     f"Port {port}. Pick one address, several, or all. Devices can only connect through the "
                     "addresses you switch on, and you can stop or enable each one later.", 552)

        # bottom first so it can never be pushed out of view
        foot = self.footer()
        self.remember = ctk.CTkCheckBox(foot, text="Don't ask again", font=F(13))
        self.remember.pack(side="left")
        self.go_btn = button(foot, "▶  Start sharing", self.go, "primary", 190)
        self.go_btn.pack(side="right")
        button(foot, "Cancel", self.destroy, "flat", 80).pack(side="right", padx=8)
        self.label("Anyone who has an address AND the PIN can download. Connections on your network are not encrypted; "
                   "the public link is encrypted (https) between visitors and the link service.",
                   text_color=MUTED, font=F(12), wraplength=552, justify="left").pack(side="bottom", anchor="w", padx=DLG_PAD)
        self.e2e_switch = ctk.CTkSwitch(self, text="End-to-end encrypt the public link (recommended)", font=F(13),
                                        progress_color=ACCENT)
        if app.settings.get("public_e2e", True) is not False:
            self.e2e_switch.select()
        self.e2e_switch.pack(side="bottom", anchor="w", padx=DLG_PAD, pady=(0, 6))

        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", padx=DLG_PAD, pady=(0, 4))
        ctk.CTkLabel(bar, text="On your network", font=F(13, True)).pack(side="left")
        self.count = ctk.CTkLabel(bar, text="", font=F(12), text_color=MUTED)
        self.count.pack(side="right")
        button(bar, "None", lambda: self._all(False), "flat", 54).pack(side="right", padx=(6, 0))
        button(bar, "Select all", lambda: self._all(True), "ghost", 90).pack(side="right")

        body = ctk.CTkScrollableFrame(self, fg_color="transparent", scrollbar_button_color=LINE,
                                      scrollbar_button_hover_color=LINE_HI)
        body.pack(fill="both", expand=True, padx=(18, 14))
        for d in ifaces:
            r = AddrChoice(body, d["ip"], d["ip"], d["kind"], KIND_NOTE.get(d["kind"], ""), d["ip"] in picked,
                           self._changed, dim=d["kind"] == "virtual")
            r.pack(fill="x", padx=8, pady=4)
            self.rows.append(r)
        if not ifaces:
            self.label("No network address found. Connect to a network, or use the public link below.",
                       text_color=MUTED).pack(padx=16, pady=10)
        ctk.CTkLabel(body, text="From anywhere", font=F(13, True)).pack(anchor="w", padx=12, pady=(12, 0))
        self.link_row = AddrChoice(body, "link", "Public link (https)", "link", KIND_NOTE["link"] + ". Created right after sharing starts.",
                                   link, self._changed, monospace=False)
        self.link_row.pack(fill="x", padx=8, pady=4)
        self._changed(animate=False)

    def _all_rows(self):
        return self.rows + [self.link_row]

    def _all(self, v):
        for r in self._all_rows():
            r.set(v)

    def _changed(self, animate=True):
        n = sum(r.selected for r in self._all_rows())
        total = len(self._all_rows())
        self.count.configure(text=f"{n} of {total} selected")
        self.go_btn.configure(state="normal" if n else "disabled",
                              text=f"▶  Start on {n} address{'es' if n != 1 else ''}" if n else "Pick an address")

    def go(self):
        ips = [r.key for r in self.rows if r.selected]
        link, remember = self.link_row.selected, bool(self.remember.get())
        self._app.settings["public_e2e"] = bool(self.e2e_switch.get())
        save_json("settings.json", self._app.settings)
        self.destroy()
        self.on_ok(ips, link, remember)


# ---------------------------------------------------------------- sharing details (full checklist)
class SharingDetailsDialog(Dialog):
    ICON = {"ok": ("✔", OK), "warn": ("⚠", WARN), "fail": ("✖", BAD), "info": ("ℹ", INFO),
            "skip": ("–", MUTED), "run": ("↻", INFO), "wait": ("·", MUTED)}

    def __init__(self, app, page, cfg):
        super().__init__(app, "Sharing details", 720, 700)
        self.page, self.cfg, self._sig = page, cfg, None
        self.sub = self.heading(f"Sharing details  ·  {cfg.name}", "", 672)
        foot = self.footer()
        self.btn_report = button(foot, "⧉ Copy full report", lambda: self._copy(False), "ghost", 150)
        self.btn_report.pack(side="left")
        self.btn_err = button(foot, "⧉ Copy errors", lambda: self._copy(True), "ghost", 120)
        self.btn_err.pack(side="left", padx=6)
        button(foot, "Close", self.destroy, "primary", 80).pack(side="right")
        self.recheck_btn = button(foot, "↻ Re-check", self._recheck, "ghost", 100)
        self.recheck_btn.pack(side="right", padx=6)
        self.body = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.body.pack(fill="both", expand=True, padx=(18, 12))
        self._tick()

    # -- actions
    def _report(self):
        return self.cfg.report

    def _copy(self, errors_only):
        r = self._report()
        if not r:
            return
        text = (r.error_text() or "No errors. Everything that was checked is fine.") if errors_only else r.all_text()
        copy_text(self, text)
        b = self.btn_err if errors_only else self.btn_report
        b.configure(text="✓ Copied")
        self._later(1500, lambda: b.configure(text="⧉ Copy errors" if errors_only else "⧉ Copy full report"))

    def _recheck(self):
        self.page.recheck(self.cfg)

    def _copy_step(self, step):
        copy_text(self, self._report().step_text(step))

    # -- live redraw (only when something changed)
    def _tick(self):
        r = self._report()
        sig = None if r is None else (r.running, r.tunnel_url, r.public_ip,
                                      tuple((s.state, s.detail, s.error) for s in r.ordered()))
        if sig != self._sig:
            self._sig = sig
            self._draw(r)
        self._later(600, self._tick)

    def _draw(self, r):
        from ..core import netsetup
        for w in self.body.winfo_children():
            w.destroy()
        if r is None:
            self.sub.configure(text="This share isn't running.")
            return
        key, title, sub = netsetup.headline(r)
        self.sub.configure(text=f"{title}. {sub}")
        self.recheck_btn.configure(state="disabled" if r.running else "normal")
        for s in r.ordered():
            if s.key not in netsetup.UI_STEPS:
                continue
            icon, col = self.ICON.get(s.state, ("·", MUTED))
            card = ctk.CTkFrame(self.body, fg_color=CARD2, corner_radius=R_BOX)
            card.pack(fill="x", padx=6, pady=4)
            top = ctk.CTkFrame(card, fg_color="transparent")
            top.pack(fill="x", padx=12, pady=(10, 0))
            ctk.CTkLabel(top, text=icon, font=F(16, True), text_color=col, width=26).pack(side="left")
            ctk.CTkLabel(top, text=s.title, font=F(14, True)).pack(side="left", padx=4)
            if s.state in ("fail", "warn") or s.error:
                button(top, "⧉ Copy", lambda s=s: self._copy_step(s), "flat", 70).pack(side="right")
            ctk.CTkLabel(card, text=s.detail, font=F(12), text_color=TEXT, wraplength=540, justify="left",
                         anchor="w").pack(anchor="w", padx=44, pady=(0, 2))
            if s.error:
                ctk.CTkLabel(card, text=s.error, font=mono(12), text_color=MUTED,
                             wraplength=540, justify="left", anchor="w").pack(anchor="w", padx=44, pady=(0, 2))
            if s.fix and s.state in ("fail", "warn", "info"):
                ctk.CTkLabel(card, text="→ " + s.fix, font=F(12), text_color=INFO, wraplength=540,
                             justify="left", anchor="w").pack(anchor="w", padx=44, pady=(0, 2))
            ctk.CTkFrame(card, height=8, fg_color="transparent").pack()
        extras = ctk.CTkFrame(self.body, fg_color="transparent")
        extras.pack(fill="x", padx=6, pady=(6, 0))
        if r.tailscale_ip:
            ctk.CTkLabel(extras, text=f"Tailscale is active on this PC ({r.tailscale_ip}).", font=F(12),
                         text_color=MUTED).pack(anchor="w", padx=6)
        elif not netsetup.tailscale_installed():
            ctk.CTkLabel(extras, text="Tailscale (optional, encrypted, works across networks) isn't installed.",
                         font=F(12), text_color=MUTED).pack(anchor="w", padx=6)
            button(extras, "Install Tailscale", self._install_ts, "ghost", 150).pack(anchor="w", padx=6, pady=4)
        self.e2e_switch = ctk.CTkSwitch(extras, text="End-to-end encrypt public links (applies at once; the link stays the same)",
                                        font=F(12), progress_color=ACCENT, command=self._set_e2e)
        if self.page.app.settings.get("public_e2e", True) is not False:
            self.e2e_switch.select()
        self.e2e_switch.pack(anchor="w", padx=6, pady=(6, 2))
        if self.page.app.settings.get("share_ask") is False:
            button(extras, "Ask me how to share next time", self._ask_again, "flat", 240).pack(anchor="w", padx=6)

    def _install_ts(self):
        from ..core import netsetup
        try:
            netsetup.install_tailscale()
        except Exception as e:
            show_error(self.app, str(e), owner=self)

    def _set_e2e(self):
        on = bool(self.e2e_switch.get())
        self.page.app.settings["public_e2e"] = on
        save_json("settings.json", self.page.app.settings)
        for c in self.page.cfgs:                          # live shares follow at once: no restart, same address / link
            live = c.live
            if live is not None:
                live.e2e = on
                if live.proxy is not None:
                    live.proxy.e2e_enabled = on           # the next request decides; downloads in flight finish as they are
                self.page._status_changed(c)
        self._sig = None

    def _ask_again(self):
        self.page.app.settings["share_ask"] = True
        save_json("settings.json", self.page.app.settings)
        self._sig = None


class NetworkGuideDialog(Dialog):
    GUIDE = [
        ("Same Wi-Fi / router, or LAN cable",
         "Put both devices on the same network and choose the “Wi-Fi / same router” or “LAN cable” address. "
         "On the receiving device tap Nearby to find the sender automatically. Guest and public Wi-Fi often "
         "block device-to-device traffic."),
        ("Phone hotspot (or PC Mobile Hotspot)",
         "Turn on a hotspot on one device and join the other to it — no internet needed. PasSend lists it as "
         "“Hotspot” (Android 192.168.43.x, iPhone 172.20.10.x, Windows 192.168.137.x) and it behaves like Wi-Fi."),
        ("Bluetooth",
         "Files can't go over raw Bluetooth, but Windows can build a network over it (Personal Area Network). "
         "Pair both devices, then on the other one choose “Join a personal area network”. PasSend shows it as "
         "“Bluetooth PAN”. Expect slow speeds, roughly 1–3 Mbit/s."),
        ("Tailscale / VPN — any network",
         "Install Tailscale on both devices and sign in to the same account. Use the Tailscale button when adding a "
         "sender to pick from your devices. Traffic is encrypted and works across different networks."),
        ("Over the internet",
         "PasSend sets this up for you when you start a share. It adds the firewall rule, asks your router to open the port "
         "(UPnP), and checks from the outside whether it really works. Many ISPs (especially mobile data and some fiber plans) "
         "share one public IP between customers (CGNAT); then no router setting can help, so PasSend can create a free "
         "public https link instead. That link works from any network and in any browser. Direct connections "
         "are not encrypted; use Tailscale or the https link when that matters."),
        ("Can't connect?",
         "The sender's Windows Firewall is the usual cause: Settings ▸ Windows Firewall ▸ Allow. Then check the PIN "
         "and that both devices are on the same network."),
    ]

    def __init__(self, app, owner=None):
        super().__init__(app, "Connection options", 600, 640, owner=owner)
        button(self.footer(), "Close", self.destroy, "primary", 100).pack(side="right")
        self.heading("Ways to connect")
        body = ctk.CTkScrollableFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=(8, 6))
        for t, txt in self.GUIDE:
            ctk.CTkLabel(body, text=t, font=F(14, True), anchor="w").pack(anchor="w", padx=16)
            ctk.CTkLabel(body, text=txt, font=F(12), text_color=MUTED, wraplength=510, justify="left",
                         anchor="w").pack(anchor="w", padx=16, pady=(2, 14))
