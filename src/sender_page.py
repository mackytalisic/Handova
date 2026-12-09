"""The Send tab: per-share configuration (ShareCfg) and the SenderPage that lists/edits/runs them."""
from . import state
from .common import *
from .dialogs import NetworkGuideDialog, QRShowDialog
from .state import HIST
from .widgets import ProgressPanel

# ---------------------------------------------------------------- sender page
class ShareCfg:
    """One share = one port + one PIN + its own list of files / folders."""

    def __init__(self, name, port, pin, items=None):
        self.name, self.port, self.pin = name, int(port), pin
        self.items = list(dict.fromkeys(items or []))
        self.live = None                    # fb_core.Share while it is running
        self.starting = False
        self.stop_flag = False
        self.host, self.via = "", ""        # address it was started on (for the live banner / QR)
        self.seen_version = 0
        self.event_text = " "
        self.fw_warn = False

    def to_json(self):
        return {"name": self.name, "port": self.port, "pin": self.pin, "items": self.items}


class SenderPage(ctk.CTkFrame):
    def __init__(self, app):
        super().__init__(app.body, fg_color="transparent")
        self.app = app
        self.sizes, self.names = {}, {}
        self.cfgs = []
        for d in load_json("shares.json", []):
            try:
                self.cfgs.append(ShareCfg(d.get("name") or "Share", d["port"], d.get("pin") or self._rand_pin(),
                                          [p for p in d.get("items", []) if isinstance(p, str)]))
            except (KeyError, ValueError, TypeError, AttributeError):
                pass
        if not self.cfgs:
            self.cfgs.append(self._new_cfg())
        self.cfg = self.cfgs[0]
        self._tick_n = 0
        self._missing_shown = set()
        self._last_refresh, self._pending_refresh = 0.0, False
        self._chip_btns = {}

        ctk.CTkLabel(self, text="Send", font=F(26, True)).pack(anchor="w")
        ctk.CTkLabel(self, text="Each share has its own port, PIN and files. Run as many as you like at the same time.",
                     text_color=MUTED, font=F(13)).pack(anchor="w", pady=(0, 10))

        # share chips
        strip = ctk.CTkFrame(self, fg_color="transparent")
        strip.pack(fill="x", pady=(0, 10))
        button(strip, "＋  New share", self.add_share, "ghost", 120).pack(side="right")
        self.chips = ctk.CTkFrame(strip, fg_color="transparent")
        self.chips.pack(side="left", fill="x", expand=True)

        # items
        box = card(self)
        box.pack(fill="both", expand=True)
        top = ctk.CTkFrame(box, fg_color="transparent")
        top.pack(fill="x", padx=16, pady=(14, 8))
        ctk.CTkLabel(top, text="Items in this share", font=F(15, True)).pack(side="left")
        self.summary = ctk.CTkLabel(top, text="", text_color=MUTED, font=F(12))
        self.summary.pack(side="left", padx=10)
        self.btns = [button(top, "Clear", self.clear, "flat", 60), button(top, "Remove", self.remove_sel, "flat", 70),
                     button(top, "＋ Folder", self.add_folder, "ghost", 96), button(top, "＋ Files", self.add_files, "primary", 96)]
        for b in self.btns:
            b.pack(side="right", padx=3)
        f, self.tree, self.ph = make_tree(box, ("type", "size"), "Nothing selected yet\nAdd files or a folder to share",
                                          show="tree headings", selectmode="extended", height=4)
        self.tree.heading("#0", text="Path", anchor="w")
        self.tree.heading("type", text="Type", anchor="w")
        self.tree.heading("size", text="Size", anchor="e")
        self.tree.column("type", width=90, stretch=False)
        self.tree.column("size", width=110, stretch=False, anchor="e")
        self.tree.tag_configure("missing", foreground=BAD)
        f.pack(fill="both", expand=True, padx=14, pady=(0, 14))

        # connection
        net = card(self)
        net.pack(fill="x", pady=12)
        r0 = ctk.CTkFrame(net, fg_color="transparent")
        r0.pack(fill="x", padx=16, pady=(14, 6))
        ctk.CTkLabel(r0, text="Share name", font=F(12), text_color=MUTED, width=90, anchor="w").pack(side="left")
        self.name = entry(r0, width=220)
        self.name.pack(side="left")
        self.del_btn = button(r0, "🗑  Delete share", self.delete_share, "flat", 130)
        self.del_btn.pack(side="right")
        r1 = ctk.CTkFrame(net, fg_color="transparent")
        r1.pack(fill="x", padx=16, pady=(0, 6))
        ctk.CTkLabel(r1, text="Your address", font=F(12), text_color=MUTED, width=90, anchor="w").pack(side="left")
        self.ip = ctk.CTkComboBox(r1, values=["…"], width=290, height=34, fg_color=CARD2, border_color=LINE,
                                  button_color=LINE, button_hover_color="#3a4252", dropdown_fg_color=CARD2, font=F(13))
        self.ip.pack(side="left")
        button(r1, "↻ Detect", self.refresh_ips, "ghost", 84).pack(side="left", padx=6)
        button(r1, "Public IP", self.get_public, "ghost", 84).pack(side="left")
        button(r1, "?", lambda: NetworkGuideDialog(self.app), "flat", 34).pack(side="left", padx=6)
        r2 = ctk.CTkFrame(net, fg_color="transparent")
        r2.pack(fill="x", padx=16, pady=(0, 14))
        ctk.CTkLabel(r2, text="Port", font=F(12), text_color=MUTED, width=90, anchor="w").pack(side="left")
        self.port = entry(r2, width=80)
        self.port.pack(side="left")
        ctk.CTkLabel(r2, text="PIN", font=F(12), text_color=MUTED, width=50, anchor="e").pack(side="left", padx=(16, 8))
        self.pin = entry(r2, width=110)
        self.pin.pack(side="left")
        button(r2, "⟳", self.new_pin, "ghost", 36).pack(side="left", padx=6)
        self.start_btn = button(r2, "▶  Start sharing", self.start, "primary", 160)
        self.start_btn.pack(side="right")
        self.stop_btn = button(r2, "■  Stop sharing", lambda: self.stop(None, True), "danger", 160)
        for w in (self.name, self.port, self.pin):
            w.bind("<FocusOut>", lambda e: self._commit_refresh())
            w.bind("<Return>", lambda e: self._commit_refresh())

        # live info row
        self.live = ctk.CTkFrame(net, fg_color=CARD2, corner_radius=10)
        self.live_lbl = ctk.CTkLabel(self.live, text="", font=F(13), anchor="w", justify="left", wraplength=440)
        self.live_lbl.pack(side="left", padx=14, pady=10)
        button(self.live, "QR", self.show_qr, "primary", 56).pack(side="right", padx=(4, 10), pady=8)
        button(self.live, "Copy", self.copy_info, "ghost", 66).pack(side="right", pady=8)

        # firewall banner
        self.fw_bar = ctk.CTkFrame(self, fg_color="#3a2f12", corner_radius=10, border_width=1, border_color="#6b5316")
        ctk.CTkLabel(self.fw_bar, text="🛡  Windows Firewall may block other devices from connecting.",
                     text_color=WARN, font=F(12)).pack(side="left", padx=14, pady=10)
        button(self.fw_bar, "Dismiss", self.dismiss_fw, "flat", 70).pack(side="right", padx=(0, 8))
        button(self.fw_bar, "Allow in firewall", self.allow_fw, "primary", 140).pack(side="right", padx=4, pady=6)

        # devices
        dev = card(self)
        dev.pack(fill="x")
        self.dev_card = dev
        dt = ctk.CTkFrame(dev, fg_color="transparent")
        dt.pack(fill="x", padx=16, pady=(14, 6))
        ctk.CTkLabel(dt, text="Connected devices", font=F(15, True)).pack(side="left")
        self.stats = ctk.CTkLabel(dt, text="", text_color=MUTED, font=F(12))
        self.stats.pack(side="left", padx=10)
        self.block_btn = button(dt, "Block / unblock", self.block, "flat", 120)
        self.block_btn.pack(side="right")
        f, self.dev, self.dph = make_tree(dev, ("status", "file", "pct", "speed", "sent"),
                                          "Nobody has connected yet", show="tree headings", selectmode="browse", height=4)
        for c, t, w, a in (("#0", "Device", 200, "w"), ("status", "Status", 120, "w"), ("file", "Current file", 260, "w"),
                           ("pct", "Progress", 80, "e"), ("speed", "Speed", 100, "e"), ("sent", "Sent", 90, "e")):
            self.dev.heading(c, text=t, anchor=a)
            self.dev.column(c, width=w, anchor=a, stretch=(c == "file"))
        self.dev.tag_configure("dl", foreground="#7db4ff")
        self.dev.tag_configure("idle", foreground=MUTED)
        self.dev.tag_configure("blocked", foreground=BAD)
        f.pack(fill="x", padx=14, pady=(0, 6))
        self.event = ctk.CTkLabel(dev, text=" ", text_color=MUTED, font=F(12), anchor="w")
        self.event.pack(fill="x", padx=18, pady=(0, 12))

        self.refresh_ips()
        self.load()
        self.after(1000, self._poll)

    # ---- shares (each = port + PIN + files)
    @staticmethod
    def _rand_pin():
        return f"{secrets.randbelow(1000000):06d}"

    def _new_cfg(self):
        used = {c.port for c in self.cfgs}
        port = next((p for p in SCAN_PORTS if p not in used and not port_open("127.0.0.1", p, 0.2)), None)
        if port is None:                                    # all 16 "discoverable" ports taken -> any free one
            port = next(p for p in range(DEFAULT_PORT + PORT_SPAN, 65535) if p not in used)
        names, n = {c.name for c in self.cfgs}, 1
        while f"Share {n}" in names:
            n += 1
        return ShareCfg(f"Share {n}", port, self._rand_pin())

    def _save(self):
        try:
            save_json("shares.json", [c.to_json() for c in self.cfgs])
        except OSError:
            pass

    def _commit(self, strict=False):
        """Copy the name / port / PIN fields into the selected share. Returns an error text, or None."""
        c = self.cfg
        if c.live or c.starting:
            return None
        old_port = c.port
        err = None
        c.name = self.name.get().strip() or c.name
        try:
            port = int(self.port.get())
            if not 1 <= port <= 65535:
                raise ValueError
            clash = next((o for o in self.cfgs if o is not c and o.port == port), None)
            if clash:
                err = f"Port {port} is already used by “{clash.name}”. Every share needs its own port."
            else:
                c.port = port
        except ValueError:
            err = "Invalid port number."
        pin = self.pin.get().strip()
        if len(pin) < 4:
            err = err or "PIN must be at least 4 characters."
        else:
            c.pin = pin
        self._save()
        if c.port != old_port:
            self.app.release_firewall_port(old_port)
        return err

    def _commit_refresh(self):
        self._commit()
        self._refresh_chips()

    def select(self, cfg):
        if cfg is self.cfg:
            return
        self._commit()
        self.cfg = cfg
        self.load()

    def load(self):
        """Show the selected share in the editor."""
        c = self.cfg
        for w, val in ((self.name, c.name), (self.port, str(c.port)), (self.pin, c.pin)):
            w.configure(state="normal")
            w.delete(0, "end")
            w.insert(0, val)
        for p in c.items:
            self.sizes.pop(p, None)                         # re-measure: files may have changed meanwhile
        self._refresh_list()
        self.dev.delete(*self.dev.get_children())
        set_empty(self.dph, True)
        self.stats.configure(text="")
        self.event.configure(text=c.event_text)
        self._sync()

    def add_share(self):
        self._commit()
        c = self._new_cfg()
        self.cfgs.append(c)
        self._save()
        self.cfg = c
        self.load()

    def delete_share(self):
        c = self.cfg
        msg = f"Delete “{c.name}”?" + ("\nIt is running and will be stopped." if c.live else "")
        if not messagebox.askyesno(APP_NAME, msg):
            return
        if c.live:
            c.stop_flag = True
            c.live.stop()
            c.live = None
        self.cfgs.remove(c)
        self.app.release_firewall_port(c.port)
        if not self.cfgs:
            self.cfgs.append(self._new_cfg())
        self.cfg = self.cfgs[0]
        self._save()
        self.load()

    def _refresh_chips(self):
        if set(self._chip_btns) != {id(c) for c in self.cfgs}:          # share added / deleted -> rebuild
            for w in self.chips.winfo_children():
                w.destroy()
            self._chip_btns = {}
            for c in self.cfgs:
                b = ctk.CTkButton(self.chips, text="", height=36, corner_radius=10, font=F(13), border_width=1,
                                  hover_color=CARD2, command=lambda c=c: self.select(c))
                b.pack(side="left", padx=(0, 8))
                self._chip_btns[id(c)] = b
        for c in self.cfgs:
            sel, run = c is self.cfg, bool(c.live)
            self._chip_btns[id(c)].configure(
                text=f"{'●' if run else '○'}  {c.name[:16]}  ·  :{c.port}", fg_color=SEL if sel else CARD,
                border_color=ACCENT if sel else LINE, text_color=OK if run else (TEXT if sel else MUTED))

    def _sync(self):
        """Make buttons / fields / banners match the state of the selected share."""
        c = self.cfg
        running, busy = bool(c.live), bool(c.live or c.starting)
        for w in (self.name, self.port, self.pin):
            w.configure(state="disabled" if busy else "normal")
        self.ip.configure(state="disabled" if running else "normal")
        self._lock(running)
        if running:
            self.start_btn.pack_forget()
            self.stop_btn.pack(side="right")
            self.live_lbl.configure(text=f"●  Sharing on  {c.host}:{c.port}{c.via}\n"
                                         f"PIN  {c.pin}      Phone:  http://{c.host}:{c.port}/")
            self.live.pack(fill="x", padx=16, pady=(0, 14))
        else:
            self.stop_btn.pack_forget()
            self.start_btn.pack(side="right")
            self.start_btn.configure(state="disabled" if c.starting else "normal",
                                     text="Starting…" if c.starting else "▶  Start sharing")
            self.live.pack_forget()
        if running and c.fw_warn:
            self.fw_bar.pack(fill="x", pady=(0, 12), before=self.dev_card)
        else:
            self.fw_bar.pack_forget()
        self._refresh_chips()

    # ---- items of the selected share
    def _refresh_list(self):
        c = self.cfg
        self.tree.delete(*self.tree.get_children())
        self._missing_shown = set()
        self._last_refresh, self._pending_refresh = time.time(), False
        for p in c.items:
            if not os.path.exists(p):                       # moved / renamed / deleted outside Handova
                self._missing_shown.add(p)
                self.tree.insert("", "end", iid=p, text="⚠  " + p, values=("Missing", ""), tags=("missing",))
                continue
            isdir = os.path.isdir(p)
            self.tree.insert("", "end", iid=p, text=("📁  " if isdir else "📄  ") + p,
                             values=("Folder" if isdir else "File", human(self.sizes[p]) if p in self.sizes else "…"))
            if p not in self.sizes:
                threading.Thread(target=self._calc, args=(p,), daemon=True).start()
        set_empty(self.ph, not c.items)
        self._summary()

    def _calc(self, p):
        try:
            s = dir_size(p) if os.path.isdir(p) else os.path.getsize(p)
        except OSError:
            s = 0
        ui(self._got_size, p, s)

    def _got_size(self, p, s):
        self.sizes[p] = s
        if self.tree.exists(p) and p not in self._missing_shown:
            v = list(self.tree.item(p, "values"))
            v[1] = human(s)
            self.tree.item(p, values=v)
        self._summary()

    def _summary(self):
        items = self.cfg.items
        n = len(items)
        tot = sum(self.sizes.get(p, 0) for p in items)
        gone = len(self._missing_shown)
        self.summary.configure(text=(f"{n} item(s) · {human(tot)}" + (f" · {gone} missing" if gone else "")) if n else "")

    def _content_changed(self):
        """The shared files changed on disk -> re-measure and redraw (at most every 5 s while a copy is running)."""
        if time.time() - self._last_refresh < 5:
            self._pending_refresh = True
            return
        for p in self.cfg.items:
            self.sizes.pop(p, None)
        self._refresh_list()

    def _add(self, paths):
        c = self.cfg
        for p in paths:
            p = os.path.normpath(p)
            if p not in c.items:
                c.items.append(p)
        self._save()
        self._refresh_list()

    def add_files(self):
        self._add(filedialog.askopenfilenames(title="Select files to send"))

    def add_folder(self):
        p = filedialog.askdirectory(title="Select folder to send")
        if p:
            self._add([p])

    def remove_sel(self):
        for i in self.tree.selection():
            if i in self.cfg.items:
                self.cfg.items.remove(i)
        self._save()
        self._refresh_list()

    def clear(self):
        self.cfg.items.clear()
        self._save()
        self._refresh_list()

    def _lock(self, running):
        for b in self.btns:
            b.configure(state="disabled" if running else "normal")
        self.del_btn.configure(state="normal")

    # ---- network fields
    def refresh_ips(self):
        def work():
            v = local_ips()
            ui(self._set_ips, v)
        threading.Thread(target=work, daemon=True).start()

    def _set_ips(self, v):
        self.ip.configure(values=v)
        if not self.cfg.live:
            self.ip.set(v[0])

    def get_public(self):
        def work():
            ip = public_ip()
            ui(lambda: self.ip.set(f"{ip}  (Public — needs port forward)") if ip else
               messagebox.showwarning(APP_NAME, "Could not get public IP (offline?)."))
        threading.Thread(target=work, daemon=True).start()

    def new_pin(self):
        if self.cfg.live:
            return
        self.pin.delete(0, "end")
        self.pin.insert(0, self._rand_pin())
        self._commit()

    def host(self):
        return self.ip.get().split()[0]

    def _addr(self):
        self._commit()
        c = self.cfg
        return (c.host if c.live else self.host()), c.port, c.pin

    def copy_info(self):
        host, port, pin = self._addr()
        self.clipboard_clear()
        self.clipboard_append(f"{host}:{port} {pin}")

    def show_qr(self):
        host, port, pin = self._addr()
        try:
            QRShowDialog(self.app, host, port, pin, f"{socket.gethostname()} - {self.cfg.name}")
        except ImportError:
            messagebox.showerror(APP_NAME, "QR needs the 'qrcode' package (pip install qrcode).")

    # ---- run
    def start(self):
        c = self.cfg
        if c.live or c.starting:
            return
        if not self.app.need_rclone():
            return
        err = self._commit(strict=True)
        if err:
            return messagebox.showerror(APP_NAME, err)
        if not c.items:
            return messagebox.showinfo(APP_NAME, "Add at least one file or folder to this share first.")
        items = [p for p in c.items if os.path.exists(p)]
        if not items:
            return messagebox.showerror(APP_NAME, "None of this share's files or folders exist any more.")
        if len(items) < len(c.items):
            messagebox.showwarning(APP_NAME, f"{len(c.items) - len(items)} missing item(s) will not be shared.")
        c.starting = True
        self._sync()
        host = self.host()
        parts = self.ip.get().split(None, 1)
        via = f"  {parts[1]}" if len(parts) > 1 else ""
        share = Share(items, c.port, c.pin, on_event=lambda k, ip, c=c: ui(self._event, c, k, ip), rclone=state.RCLONE,
                      on_transfer=lambda ip, name, done, total, c=c: self._transfer(c, ip, name, done, total),
                      name=c.name)

        def work():
            try:
                share.start()
                ui(self._started, c, share, host, via)
            except Exception as e:
                ui(self._start_failed, c, str(e))
        threading.Thread(target=work, daemon=True).start()

    def _start_failed(self, c, msg):
        c.starting = False
        self.app.release_firewall_port(c.port)
        self._sync()
        messagebox.showerror(APP_NAME, f"“{c.name}”: {msg}")

    def _started(self, c, share, host, via):
        c.live, c.starting, c.stop_flag = share, False, False
        c.host, c.via, c.fw_warn = host, via, False
        c.seen_version = share.watcher.version if share.watcher else 0
        if c is self.cfg:
            self.dev.delete(*self.dev.get_children())
            set_empty(self.dph, True)
        self._sync()
        threading.Thread(target=self._fw_check, args=(c,), daemon=True).start()

    # ---- firewall banner (per share, because every share has its own port)
    def _fw_check(self, c):
        if fw_supported() and not fw_exists(c.port):
            ui(self._fw_flag, c, True)

    def _fw_flag(self, c, flag):
        c.fw_warn = flag
        if c is self.cfg:
            self._sync()

    def dismiss_fw(self):
        self._fw_flag(self.cfg, False)

    def allow_fw(self):
        c = self.cfg
        port = c.port

        def recheck():
            ok = fw_exists(port)
            ui(self._fw_flag, c, not ok and c.fw_warn)
        self.app.fw_action(port, True, lambda: threading.Thread(target=recheck, daemon=True).start())

    # ---- live updates (once a second, on the Tk thread)
    def _poll(self):
        self._tick_n += 1
        now = time.time()
        speed_all, online_all, running = 0.0, 0, 0
        for c in list(self.cfgs):
            sh = c.live
            if not sh:
                continue
            if not sh.alive():
                self._ended(c)
                continue
            running += 1
            px = sh.proxy
            snap = px.snapshot()
            online = sum(1 for x in snap if now - x["last"] < 30 and not x["blocked"])
            speed_all += px.total_speed
            online_all += online
            if sh.watcher and sh.watcher.version != c.seen_version:     # files were added / moved / deleted
                c.seen_version = sh.watcher.version
                if c is self.cfg:
                    self._content_changed()
            if c is self.cfg:
                self._upd(snap, px.total_speed, px.total_bytes, online)
        if self._pending_refresh and now - self._last_refresh >= 5:
            self._content_changed()
        if self._tick_n % 3 == 0:                                         # files moved while not being shared
            gone = {p for p in self.cfg.items if not os.path.exists(p)}
            if gone != self._missing_shown:
                self._refresh_list()
        if self._tick_n % 60 == 1 and running:
            threading.Thread(target=lambda: ui(self.names.update, tailscale_name_map()), daemon=True).start()
        if running:
            self.app.tray_title(f"Sharing {running} share(s) · ↑ {human(speed_all)}/s · {online_all} online")
        else:
            self.app.tray_title("Idle")
        self.after(1000, self._poll)

    def _label(self, ip):
        n = self.names.get(ip)
        return f"{n}  ({ip})" if n else ip

    def _upd(self, snap, speed, total, online):
        self.stats.configure(text=f"↑ {human(speed)}/s  ·  {human(total)} sent  ·  {online} online")
        now = time.time()
        for c in snap:
            if c["blocked"]:
                st, tag = "⛔ Blocked", "blocked"
            elif c["active"]:
                st, tag = "⬇ Downloading", "dl"
            elif now - c["last"] < 30:
                st, tag = "● Connected", ""
            else:
                st, tag = f"Idle {fmt_eta(now - c['last'])}", "idle"
            f, pct = "", ""
            if c["active"]:
                name, d, t = c["active"][0]
                f = name.rsplit("/", 1)[-1] + (f"  (+{len(c['active']) - 1})" if len(c["active"]) > 1 else "")
                pct = f"{d * 100 // t}%" if t else ""
            vals = (st, f, pct, f"{human(c['speed'])}/s" if c["active"] else "", human(c["bytes"]))
            if self.dev.exists(c["ip"]):
                self.dev.item(c["ip"], text=self._label(c["ip"]), values=vals, tags=(tag,))
            else:
                self.dev.insert("", "end", iid=c["ip"], text=self._label(c["ip"]), values=vals, tags=(tag,))
        set_empty(self.dph, not snap)

    def _event(self, c, kind, ip):
        msg = {"connected": "connected", "auth_failed": "entered a wrong PIN", "locked": "locked out (too many wrong PINs)",
               "blocked": "was blocked"}.get(kind, kind)
        c.event_text = f"{time.strftime('%H:%M:%S')}   {self._label(ip)} {msg}"
        if c is self.cfg:
            self.event.configure(text=c.event_text)
        if kind in ("connected", "locked", "auth_failed"):
            self.app.notify(f"[{c.name}] {self._label(ip)} {msg}")

    def _transfer(self, c, ip, name, done, total):          # called from proxy threads
        HIST.add("sent", {"ip": ip, "device": self.names.get(ip) or ip, "share": c.name, "file": name,
                          "bytes": done, "size": total,
                          "status": "complete" if total and done >= total else "interrupted"})

    def block(self):
        sel = self.dev.selection()
        c = self.cfg
        if not (sel and c.live):
            return
        ip, p = sel[0], c.live.proxy
        if ip in p.blocked:
            p.unblock(ip)
        elif messagebox.askyesno(APP_NAME, f"Block {self._label(ip)}?\nIts downloads from this share will stop immediately."):
            p.block(ip)

    def stop(self, c=None, confirm=True):
        c = c or self.cfg
        if not c.live:
            return
        if confirm and not messagebox.askyesno(APP_NAME, f"Stop sharing “{c.name}”?\nAny download in progress will be cancelled."):
            return
        c.stop_flag = True
        c.live.stop()

    def stop_all(self, confirm=True):
        live = [c for c in self.cfgs if c.live]
        if not live:
            return
        if confirm and not messagebox.askyesno(APP_NAME, f"Stop {len(live)} running share(s)?\nAny download in progress will be cancelled."):
            return
        for c in live:
            c.stop_flag = True
            c.live.stop()

    def _ended(self, c):
        sh = c.live
        if not sh:
            return
        err = "" if c.stop_flag else "\n".join(list(sh.log)[-3:])
        c.live, c.fw_warn = None, False
        self.app.release_firewall_port(c.port)
        if c is self.cfg:
            self.stats.configure(text="")
        self._sync()
        if err:
            messagebox.showerror(APP_NAME, f"“{c.name}” stopped unexpectedly:\n\n{err}")

    def busy(self):
        return any(c.live or c.starting for c in self.cfgs)

    def shutdown(self):
        for c in self.cfgs:
            if c.live:
                c.live.stop()
