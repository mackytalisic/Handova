"""
All pop-up / child windows: the shared Dialog base class (see its docstring for the open/close
fix) plus every concrete dialog -- Settings, Scan QR (CameraDialog), the QR share window, the
"add a sender" flow, Tailscale / nearby-device pickers, the close-behaviour prompt, the missing-
rclone prompt, and the connection how-to guide.
"""
from . import state
from .common import *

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
                self.iconbitmap(app_asset("handova.ico"))
            self._fb_icon = ImageTk.PhotoImage(brand_image(64))
            self.iconphoto(False, self._fb_icon)
            self._fb_icon_set = True
        except Exception:
            pass

    def label(self, text, **kw):
        return ctk.CTkLabel(self, text=text, anchor="w", font=kw.pop("font", F(13)),
                            text_color=kw.pop("text_color", TEXT), **kw)


class QRShowDialog(Dialog):
    def __init__(self, app, host, port, pin, name=""):
        super().__init__(app, "Share with QR", 420, 600)
        self.host, self.port, self.pin = host, port, pin
        self.name = name or socket.gethostname()
        self.label("Scan to connect", font=F(18, True)).pack(anchor="w", padx=24, pady=(20, 2))
        self.label("Open Handova ▸ Receive ▸ QR on the other device,\nor use the phone-browser code.",
                   text_color=MUTED, justify="left").pack(anchor="w", padx=24)
        self.seg = ctk.CTkSegmentedButton(self, values=["Handova app", "Phone browser"], command=self.render,
                                          selected_color=ACCENT, unselected_color=CARD2, fg_color=CARD2)
        self.seg.set("Handova app")
        self.seg.pack(padx=24, pady=14, fill="x")
        self.img = ctk.CTkLabel(self, text="")
        self.img.pack(pady=4)
        self.caption = self.label("", text_color=MUTED, justify="center", wraplength=360)
        self.caption.pack(pady=(8, 0))
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(pady=16)
        button(row, "💾 Save image", self.save, "ghost", 130).pack(side="left", padx=4)
        button(row, "Close", self.destroy, "primary", 100).pack(side="left", padx=4)
        self.render("Handova app")

    def payload(self, mode):
        if mode == "Handova app":
            return make_payload(self.host, self.port, self.pin, self.name)
        return f"http://{self.host}:{self.port}/"

    def render(self, mode):
        import qrcode
        self.pil = qrcode.make(self.payload(mode), box_size=8, border=2).convert("RGB")
        self.cimg = ctk.CTkImage(self.pil, size=(300, 300))
        self.img.configure(image=self.cimg)
        if mode == "Handova app":
            self.caption.configure(text=f"{self.host}:{self.port}   •   PIN {self.pin}")
        else:
            self.caption.configure(text=f"http://{self.host}:{self.port}/\nUser: {AUTH_USER}   Password (PIN): {self.pin}")

    def save(self):
        p = filedialog.asksaveasfilename(defaultextension=".png", initialfile="handova-qr.png",
                                         filetypes=[("PNG", "*.png")], parent=self)
        if p:
            self.pil.save(p)


class CameraDialog(Dialog):
    def __init__(self, app, on_result, owner=None):
        super().__init__(app, "Scan QR", 540, 500, owner=owner)
        try:
            import cv2
        except Exception as e:
            self.destroy()
            messagebox.showerror(APP_NAME, f"Camera scanning isn't available: {e}\n\nUse “Import QR image” instead.",
                                 parent=owner or app)
            return
        self.cv2, self.on_result = cv2, on_result
        self.label("Point the camera at the sender's QR code", font=F(15, True)).pack(anchor="w", padx=24, pady=(18, 8))
        self.view = ctk.CTkLabel(self, text="Opening camera…", width=480, height=360, fg_color=CARD2, corner_radius=10)
        self.view.pack(padx=24)
        button(self, "Cancel", self.close, "ghost", 100).pack(pady=14)
        self.cap = None
        self.det = cv2.QRCodeDetector()
        self.running = True
        self.protocol("WM_DELETE_WINDOW", self.close)
        threading.Thread(target=self._open_camera, daemon=True).start()

    def _open_camera(self):
        try:
            cap = self.cv2.VideoCapture(0, self.cv2.CAP_DSHOW) if os.name == "nt" else self.cv2.VideoCapture(0)
        except Exception:
            cap = None
        ui(self._camera_ready, cap)

    def _camera_ready(self, cap):
        if getattr(self, "_fb_closed", False) or not self.winfo_exists():
            try:
                if cap:
                    cap.release()
            except Exception:
                pass
            return
        self.cap = cap
        if not cap or not cap.isOpened():
            try:
                if cap:
                    cap.release()
            except Exception:
                pass
            self.cap = None
            self.view.configure(text="No camera found.\nUse “Import QR image” instead.")
            self.running = False
        else:
            self.after(60, self.tick)

    def tick(self):
        if not self.running or not self.cap:
            return
        ok, frame = self.cap.read()
        if ok:
            data, _, _ = self.det.detectAndDecode(frame)
            if data:
                self.close()
                self.on_result(data)
                return
            rgb = self.cv2.cvtColor(frame, self.cv2.COLOR_BGR2RGB)
            im = Image.fromarray(rgb).resize((480, 360))
            ci = ctk.CTkImage(im, size=(480, 360))
            self.view.configure(image=ci, text="")
            self.view.image = ci
        self.after(40, self.tick)

    def close(self):
        self.running = False
        try:
            if self.cap:
                self.cap.release()
        except Exception:
            pass
        self.destroy()


class TailscaleDialog(Dialog):
    def __init__(self, app, on_pick, owner=None):
        super().__init__(app, "Tailscale devices", 580, 520, owner=owner)
        self.on_pick = on_pick
        self.found = {}
        self.label("Devices on your Tailscale account", font=F(16, True)).pack(anchor="w", padx=22, pady=(18, 0))
        self.status = self.label("Loading…", text_color=MUTED, wraplength=520, justify="left")
        self.status.pack(anchor="w", padx=22, pady=(0, 8))
        # the button row is packed BEFORE the list so it can never be pushed out of view
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(side="bottom", fill="x", padx=22, pady=16)
        button(row, "Use selected", self.use, "primary", 130).pack(side="right")
        button(row, "↻ Refresh", self.load, "ghost", 100).pack(side="right", padx=8)
        button(row, "Cancel", self.destroy, "flat", 70).pack(side="left")
        f, self.tree, self.ph = make_tree(self, ("dev", "os", "state"), "", show="headings", selectmode="browse")
        for c, t, w in (("dev", "Device", 250), ("os", "OS", 80), ("state", "Status", 170)):
            self.tree.heading(c, text=t, anchor="w")
            self.tree.column(c, width=w, anchor="w")
        f.pack(fill="both", expand=True, padx=22)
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
        v[2] = "● sharing with Handova" if len(res) == 1 else f"● {len(res)} shares"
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
    """Finds Handova senders on Wi-Fi / LAN / hotspot / Bluetooth-PAN subnets."""

    def __init__(self, app, on_pick, owner=None):
        super().__init__(app, "Nearby senders", 580, 560, owner=owner)
        self.on_pick = on_pick
        self.label("Find senders on this network", font=F(16, True)).pack(anchor="w", padx=22, pady=(18, 0))
        self.status = self.label("Scanning…", text_color=MUTED, wraplength=520, justify="left")
        self.status.pack(anchor="w", padx=22, pady=(0, 6))
        self.bar = ctk.CTkProgressBar(self, height=6, progress_color=ACCENT, fg_color=CARD2)
        self.bar.set(0)
        self.bar.pack(fill="x", padx=22, pady=(0, 8))
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(side="bottom", fill="x", padx=22, pady=16)
        button(row, "Use selected", self.use, "primary", 130).pack(side="right")
        button(row, "↻ Scan again", self.scan, "ghost", 120).pack(side="right", padx=8)
        button(row, "Cancel", self.destroy, "flat", 70).pack(side="left")
        self.hint = self.label("", text_color=MUTED, wraplength=520, justify="left")
        self.hint.pack(side="bottom", anchor="w", padx=22)
        f, self.tree, self.ph = make_tree(self, ("name", "addr", "net"), "", show="headings", selectmode="browse")
        for c, t, w in (("name", "Device", 190), ("addr", "Address", 170), ("net", "Network", 150)):
            self.tree.heading(c, text=t, anchor="w")
            self.tree.column(c, width=w, anchor="w")
        f.pack(fill="both", expand=True, padx=22, pady=(0, 6))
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
        from fb_core import KIND_LABEL
        self.bar.set(1)
        for r in res:
            self.tree.insert("", "end", iid=f"{r['ip']}:{r['port']}",
                             values=(r["name"], f"{r['ip']}:{r['port']}", KIND_LABEL.get(r["kind"], "")))
        set_empty(self.ph, not res)
        if res:
            self.status.configure(text=f"Found {len(res)} share(s). Select one and enter its PIN next.", text_color=OK)
        else:
            self.status.configure(text="No Handova senders found.", text_color=WARN)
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
        super().__init__(app, title, 540, 500, owner=owner)
        self.on_ok = on_ok
        self.label(title, font=F(18, True)).pack(anchor="w", padx=26, pady=(20, 2))
        self.label("Scan a QR code, find a sender nearby, or edit the details below.",
                   text_color=MUTED).pack(anchor="w", padx=26)
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", padx=26, pady=14)
        button(row, "📷 Scan QR", self.scan, "ghost", 110).pack(side="left")
        button(row, "🖼 Image", self.import_img, "ghost", 90).pack(side="left", padx=6)
        button(row, "📡 Nearby", self.nearby, "ghost", 100).pack(side="left")
        button(row, "Tailscale", self.ts, "ghost", 100).pack(side="left", padx=6)
        self.label("Address  (ip:port)").pack(anchor="w", padx=26)
        self.addr = entry(self, placeholder_text=f"192.168.1.20:{DEFAULT_PORT}")
        self.addr.pack(fill="x", padx=26, pady=(2, 10))
        self.label("PIN").pack(anchor="w", padx=26)
        self.pin = entry(self)
        self.pin.pack(fill="x", padx=26, pady=(2, 10))
        if pin:
            self.pin.insert(0, pin)
        self.label("Name  (optional)").pack(anchor="w", padx=26)
        self.name = entry(self)
        self.name.pack(fill="x", padx=26, pady=(2, 14))
        button(self, "Save changes" if editing else "Add sender", self.ok, "primary").pack(fill="x", padx=26)
        if addr:
            self.addr.insert(0, addr)
        if name:
            self.name.insert(0, name)
        if addr:
            self.after(300, self.pin.focus)

    def fill(self, text):
        d = parse_payload(text)
        if not d:
            return messagebox.showerror(APP_NAME, "This QR code is not a Handova code.", parent=self)
        self.on_ok(d)
        self.destroy()

    def scan(self):
        try:
            CameraDialog(self.app, lambda t: self.fill(t), owner=self)
        except ImportError:
            messagebox.showerror(APP_NAME, "Camera scanning needs opencv-python-headless.", parent=self)

    def import_img(self):
        p = filedialog.askopenfilename(parent=self, filetypes=[("Images", "*.png *.jpg *.jpeg *.bmp *.webp")])
        if p:
            try:
                t = decode_qr_image(p)
            except ImportError:
                return messagebox.showerror(APP_NAME, "QR import needs opencv-python-headless.", parent=self)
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
            return messagebox.showerror(APP_NAME, "Address and PIN are required.", parent=self)
        if self.name.get().strip():
            d["name"] = self.name.get().strip()
        self.on_ok(d)
        self.destroy()


class CloseDialog(Dialog):
    def __init__(self, app, busy, on_choice):
        super().__init__(app, "Close Handova", 440, 270)
        self.on_choice = on_choice
        self.label("Keep running in the background?", font=F(17, True)).pack(anchor="w", padx=26, pady=(22, 4))
        msg = ("Sharing and downloads keep going from the system tray." if busy
               else "Handova can wait in the system tray, ready to share.")
        self.label(msg, text_color=MUTED, wraplength=380, justify="left").pack(anchor="w", padx=26)
        self.remember = ctk.CTkCheckBox(self, text="Remember my choice", font=F(12), text_color=MUTED,
                                        fg_color=ACCENT, border_color=LINE)
        self.remember.pack(anchor="w", padx=26, pady=16)
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", padx=26)
        button(row, "Run in background", lambda: self.pick("tray"), "primary", 160).pack(side="left")
        button(row, "Quit", lambda: self.pick("quit"), "danger", 80).pack(side="left", padx=8)
        button(row, "Cancel", self.destroy, "flat", 70).pack(side="right")

    def pick(self, c):
        r = bool(self.remember.get())
        self.destroy()
        self.on_choice(c, r)


class SettingsDialog(Dialog):
    def __init__(self, app):
        super().__init__(app, "Settings", 620, 720)
        button(self, "Close", self.destroy, "ghost", 100).pack(side="bottom", pady=16)
        body = ctk.CTkScrollableFrame(self, fg_color="transparent", scrollbar_button_color=LINE)
        body.pack(fill="both", expand=True, padx=10, pady=(10, 0))

        def lab(text, **kw):
            py = kw.pop("pady", 0)
            l = ctk.CTkLabel(body, text=text, anchor="w", justify="left", font=kw.pop("font", F(13)),
                             text_color=kw.pop("text_color", TEXT), **kw)
            l.pack(anchor="w", fill="x", padx=16, pady=py)
            return l

        lab("Settings", font=F(20, True), pady=(6, 10))

        # -- background behaviour
        lab("When I close the window", font=F(14, True))
        self.close = ctk.CTkOptionMenu(body, values=["Ask every time", "Run in background", "Quit"], fg_color=CARD2,
                                       button_color=LINE, button_hover_color="#3a4252", command=self.set_close, width=220)
        self.close.set({"ask": "Ask every time", "tray": "Run in background", "quit": "Quit"}[
            app.settings.get("close_action", "ask")])
        self.close.pack(anchor="w", padx=16, pady=(4, 20))

        # -- rclone
        lab("rclone", font=F(14, True))
        self.rc_state = lab("Checking…", text_color=MUTED, wraplength=520)
        self.rc_loading = ctk.CTkProgressBar(body, mode="indeterminate", height=5, progress_color=ACCENT)
        self.rc_loading.pack(fill="x", padx=16, pady=(2, 4))
        self.rc_loading.start()
        self.rc_entry = entry(body, placeholder_text=r"C:\path\to\rclone.exe   (leave empty for automatic)")
        if app.settings.get("rclone_path"):
            self.rc_entry.insert(0, app.settings["rclone_path"])
        self.rc_entry.pack(fill="x", padx=16, pady=(8, 6))
        row = ctk.CTkFrame(body, fg_color="transparent")
        row.pack(anchor="w", padx=16)
        button(row, "Browse…", self.rc_browse, "ghost", 90).pack(side="left")
        button(row, "Apply", self.rc_apply, "primary", 80).pack(side="left", padx=6)
        button(row, "Auto-detect", self.rc_auto, "ghost", 110).pack(side="left")
        lab("Order used when automatic: bundled with the app ▸ next to the app ▸ PATH ▸ WinGet install.",
            text_color=MUTED, font=F(12), wraplength=520, pady=(6, 20))
        self.refresh_rc()

        # -- firewall
        if fw_supported():
            lab("Windows Firewall", font=F(14, True))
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
            lab("Handova firewall rules", font=F(12, True), pady=(8, 2))
            f, self.fw_rules, self.fw_rules_empty = make_tree(
                body, ("state",), "No Handova rules found", show="tree headings", selectmode="browse", height=4)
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
                text_color=MUTED, font=F(11), wraplength=520, pady=(4, 6))

        # -- network help
        lab("Connection options", font=F(14, True))
        lab("Same Wi-Fi / router, LAN cable, phone hotspot, Bluetooth network, Tailscale.", text_color=MUTED,
            font=F(12), wraplength=520)
        button(body, "How do I connect?", lambda: NetworkGuideDialog(self.app, owner=self), "ghost", 160).pack(anchor="w", padx=16, pady=8)

    def set_close(self, v):
        self.app.settings["close_action"] = {"Ask every time": "ask", "Run in background": "tray", "Quit": "quit"}[v]
        save_json("settings.json", self.app.settings)

    # ---- rclone
    def refresh_rc(self):
        try:
            self.rc_loading.pack(fill="x", padx=16, pady=(2, 4))
            self.rc_loading.start()
        except Exception:
            pass
        def work():
            path = state.RCLONE
            ver = rclone_version(path) if path else None
            src = rclone_source(path, self.app.settings.get("rclone_path"))
            if ver:
                ui(self._rc_show, f"{ver}\n{path}\nSource: {src}", MUTED)
            else:
                ui(self._rc_show, "rclone not found — locate it with Browse… or install it (winget install Rclone.Rclone).", WARN)
        threading.Thread(target=work, daemon=True).start()

    def _rc_show(self, text, color):
        if self.winfo_exists():
            try:
                self.rc_loading.stop()
                self.rc_loading.pack_forget()
            except Exception:
                pass
            self.rc_state.configure(text=text, text_color=color)

    def rc_browse(self):
        p = filedialog.askopenfilename(parent=self, title="Select rclone executable",
                                       filetypes=[("rclone", "rclone.exe rclone"), ("All files", "*.*")])
        if p:
            self.rc_entry.delete(0, "end")
            self.rc_entry.insert(0, os.path.normpath(p))

    def rc_apply(self):
        p = self.rc_entry.get().strip().strip('"')
        if not p:
            return self.rc_auto()
        if os.path.isdir(p):
            for n in ("rclone.exe", "rclone"):
                if os.path.isfile(os.path.join(p, n)):
                    p = os.path.join(p, n)
                    break
        self.rc_state.configure(text="Testing…", text_color=MUTED)
        try:
            self.rc_loading.pack(fill="x", padx=16, pady=(2, 4))
            self.rc_loading.start()
        except Exception:
            pass

        def work():
            ver = rclone_version(p) if os.path.isfile(p) else None
            ui(self._rc_applied, p, ver)
        threading.Thread(target=work, daemon=True).start()

    def _rc_applied(self, p, ver):
        if not ver:
            self.refresh_rc()
            return messagebox.showerror(APP_NAME, "That file did not respond like rclone (“rclone version” failed).", parent=self)
        self.app.set_rclone(p, custom=True)
        self.rc_entry.delete(0, "end")
        self.rc_entry.insert(0, p)
        self.refresh_rc()

    def rc_auto(self):
        self.app.set_rclone(None, custom=False)
        self.rc_entry.delete(0, "end")
        self.refresh_rc()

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


class RcloneMissingDialog(Dialog):
    def __init__(self, app):
        super().__init__(app, "rclone needed", 520, 360)
        self.label("rclone wasn't found", font=F(18, True)).pack(anchor="w", padx=26, pady=(22, 4))
        self.label("Handova uses rclone to move the files. Point it at an existing rclone.exe, "
                   "or let Windows install it.", text_color=MUTED, wraplength=470, justify="left").pack(anchor="w", padx=26)
        self.msg = self.label("", text_color=WARN, wraplength=470, justify="left")
        self.msg.pack(anchor="w", padx=26, pady=(8, 0))
        button(self, "Close", self.destroy, "flat", 80).pack(side="bottom", pady=16)
        col = ctk.CTkFrame(self, fg_color="transparent")
        col.pack(fill="x", padx=26, pady=16)
        button(col, "Locate rclone.exe…", self.locate, "primary").pack(fill="x", pady=4)
        button(col, "Install with winget", self.install, "ghost").pack(fill="x", pady=4)
        button(col, "↻  Re-detect", self.redetect, "ghost").pack(fill="x", pady=4)

    def locate(self):
        p = filedialog.askopenfilename(parent=self, title="Select rclone executable",
                                       filetypes=[("rclone", "rclone.exe rclone"), ("All files", "*.*")])
        if not p:
            return

        def work():
            ver = rclone_version(p)
            ui(self._located, p, ver)
        threading.Thread(target=work, daemon=True).start()

    def _located(self, p, ver):
        if ver:
            self.app.set_rclone(p, custom=True)
            self.destroy()
        elif self.winfo_exists():
            self.msg.configure(text="That file didn't respond like rclone.")

    def install(self):
        try:
            subprocess.Popen(["winget", "install", "-e", "--id", "Rclone.Rclone", "--accept-source-agreements",
                              "--accept-package-agreements"], creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
            self.msg.configure(text="Installing in a new window… when it finishes, click Re-detect.", text_color=MUTED)
        except Exception:
            self.msg.configure(text="winget isn't available. Download rclone from rclone.org and use Locate.", text_color=WARN)

    def redetect(self):
        if self.app.redetect_rclone():
            self.destroy()
        else:
            self.msg.configure(text="Still not found. You may need to restart Handova after installing.", text_color=WARN)


class NetworkGuideDialog(Dialog):
    GUIDE = [
        ("Same Wi-Fi / router, or LAN cable",
         "Put both devices on the same network and choose the “Wi-Fi / same router” or “LAN cable” address. "
         "On the receiving device tap 📡 Nearby to find the sender automatically. Guest and public Wi-Fi often "
         "block device-to-device traffic."),
        ("Phone hotspot (or PC Mobile Hotspot)",
         "Turn on a hotspot on one device and join the other to it — no internet needed. Handova lists it as "
         "“Hotspot” (Android 192.168.43.x, iPhone 172.20.10.x, Windows 192.168.137.x) and it behaves like Wi-Fi."),
        ("Bluetooth",
         "Files can't go over raw Bluetooth, but Windows can build a network over it (Personal Area Network). "
         "Pair both devices, then on the other one choose “Join a personal area network”. Handova shows it as "
         "“Bluetooth PAN”. Expect slow speeds, roughly 1–3 Mbit/s."),
        ("Tailscale / VPN — any network",
         "Install Tailscale on both devices and sign in to the same account. Use the Tailscale button when adding a "
         "sender to pick from your devices. Traffic is encrypted and works across different networks."),
        ("Over the internet",
         "Use Tailscale if you can. Otherwise forward the port on your router and share your Public IP. "
         "Handova traffic itself is not encrypted."),
        ("Can't connect?",
         "The sender's Windows Firewall is the usual cause: Settings ▸ Windows Firewall ▸ Allow. Then check the PIN "
         "and that both devices are on the same network."),
    ]

    def __init__(self, app, owner=None):
        super().__init__(app, "Connection options", 600, 640, owner=owner)
        button(self, "Close", self.destroy, "primary", 100).pack(side="bottom", pady=16)
        body = ctk.CTkScrollableFrame(self, fg_color="transparent", scrollbar_button_color=LINE)
        body.pack(fill="both", expand=True, padx=10, pady=(12, 0))
        ctk.CTkLabel(body, text="Ways to connect", font=F(20, True), anchor="w").pack(anchor="w", padx=16, pady=(0, 10))
        for t, txt in self.GUIDE:
            ctk.CTkLabel(body, text=t, font=F(14, True), anchor="w").pack(anchor="w", padx=16)
            ctk.CTkLabel(body, text=txt, font=F(12), text_color=MUTED, wraplength=510, justify="left",
                         anchor="w").pack(anchor="w", padx=16, pady=(2, 14))
