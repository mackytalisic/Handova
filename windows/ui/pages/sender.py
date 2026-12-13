"""The Send tab: per-share configuration (ShareCfg) and the SenderPage that lists/edits/runs them."""
import ipaddress

from ...core import e2e, netsetup

from .. import state
from ..common import *
from ..anim import alive, fade, flash_copied
from ..dialogs import NetworkGuideDialog, QRShowDialog, ShareOptionsDialog, SharingDetailsDialog
from ..state import HIST
from ..status_panel import StatusPanel
from ..widgets import Badge, KIND_NOTE, ProgressPanel, kind_name

# ---------------------------------------------------------------- sender page
class ShareCfg:
    """One share = one port + one PIN + its own list of files / folders."""

    def __init__(self, name, port, pin, items=None):
        self.name, self.port, self.pin = name, int(port), pin
        self.items = list(dict.fromkeys(items or []))
        self.live = None                    # fb_core.Share while it is running
        self.starting = False
        self.pending = None                               # the Share being started (not live yet)
        self.stop_flag = False
        self.host = ""                      # the main address it was started on (for Copy / QR)
        self.addrs = []                     # one dict per local address: ip, kind, on (listening now), err
        self.seen_version = 0
        self.event_text = " "
        self.report = None                  # netsetup.Report: the live setup / status of this share
        self.setup = None                   # netsetup.AutoSetup: owns the router mapping + public link
        self.chosen = ""                    # the address picked in "Your address" when it was started
        self.want_link = False              # a public link was ticked in the start dialog

    def to_json(self):
        return {"name": self.name, "port": self.port, "pin": self.pin, "items": self.items}


class SenderPage(ctk.CTkFrame):
    def __init__(self, app):
        super().__init__(app.body, fg_color="transparent")
        self.app = app
        self.sizes, self.names = {}, {}
        self.ifaces = []                                    # this PC's network addresses [{ip, name, kind}]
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

        # The page scrolls, so a running share's status panel never squeezes the rest off-screen.
        page = ctk.CTkScrollableFrame(self, fg_color="transparent", scrollbar_button_color=LINE,
                                      scrollbar_button_hover_color=LINE_HI)
        page.pack(fill="both", expand=True)
        self.page = page

        page_header(page, "Send", "Each share has its own port, PIN and files. Run as many as you like at the same time.")

        # share chips
        strip = ctk.CTkFrame(page, fg_color="transparent")
        strip.pack(fill="x", pady=(0, 10))
        button(strip, "＋  New share", self.add_share, "ghost", 120).pack(side="right")
        self.chips = ctk.CTkFrame(strip, fg_color="transparent")
        self.chips.pack(side="left", fill="x", expand=True)

        # items
        box = card(page)
        box.pack(fill="both", expand=True)
        top = ctk.CTkFrame(box, fg_color="transparent")
        top.pack(fill="x", padx=PAD, pady=(12, 8))
        section_title(top, "Items in this share").pack(side="left")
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
        f.pack(fill="both", expand=True, padx=PAD, pady=(0, PAD))

        # connection
        net = card(page)
        net.pack(fill="x", pady=12)
        r0 = ctk.CTkFrame(net, fg_color="transparent")
        r0.pack(fill="x", padx=PAD, pady=(PAD, 8))
        ctk.CTkLabel(r0, text="Share name", font=F(12), text_color=MUTED, width=90, anchor="w").pack(side="left")
        self.name = entry(r0, width=220)
        self.name.pack(side="left")
        self.del_btn = button(r0, "Delete share", self.delete_share, "flat", 110)
        self.del_btn.pack(side="right")
        r1 = ctk.CTkFrame(net, fg_color="transparent")
        r1.pack(fill="x", padx=PAD, pady=(0, 8))
        ctk.CTkLabel(r1, text="Your address", font=F(12), text_color=MUTED, width=90, anchor="w").pack(side="left")
        self.ip = ctk.CTkComboBox(r1, values=["…"], width=170, height=CTL_H,
                                  font=mono(14), command=self._ip_changed)
        self.ip.pack(side="left")
        self.ip.bind("<KeyRelease>", lambda e: self._ip_changed())
        self.ip_badge = Badge(r1, "other", bg=CARD)
        self.ip_badge.pack(side="left", padx=10)
        button(r1, "↻ Detect", self.refresh_ips, "ghost", 84).pack(side="left", padx=(0, 6))
        button(r1, "?", lambda: NetworkGuideDialog(self.app), "flat", 34).pack(side="left")
        r2 = ctk.CTkFrame(net, fg_color="transparent")
        r2.pack(fill="x", padx=PAD, pady=(0, PAD))
        ctk.CTkLabel(r2, text="Port", font=F(12), text_color=MUTED, width=90, anchor="w").pack(side="left")
        self.port = entry(r2, width=80)
        self.port.pack(side="left")
        ctk.CTkLabel(r2, text="PIN", font=F(12), text_color=MUTED, width=50, anchor="e").pack(side="left", padx=(16, 8))
        self.pin = entry(r2, width=110)
        self.pin.pack(side="left")
        self.pin_new = button(r2, "⟳", self.new_pin, "ghost", 36)
        self.pin_new.pack(side="left", padx=(6, 0))
        self.pin_copy = button(r2, "⧉", self.copy_pin_field, "ghost", 36)
        self.pin_copy.pack(side="left", padx=6)
        self.start_btn = button(r2, "▶  Start sharing", self.start, "primary", 160)
        self.start_btn.pack(side="right")
        self.stop_btn = button(r2, "■  Stop sharing", lambda: self.stop(None, True), "danger", 160)
        for w in (self.name, self.port, self.pin):
            w.bind("<FocusOut>", lambda e: self._commit_refresh())
            w.bind("<Return>", lambda e: self._commit_refresh())

        # live status (headline, step chips, addresses, fix buttons)
        self.status = StatusPanel(page, self)

        # devices
        dev = card(page)
        dev.pack(fill="x")
        self.dev_card = dev
        dt = ctk.CTkFrame(dev, fg_color="transparent")
        dt.pack(fill="x", padx=PAD, pady=(12, 8))
        section_title(dt, "Connected devices").pack(side="left")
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
        self.dev.tag_configure("dl", foreground=INFO)
        self.dev.tag_configure("idle", foreground=MUTED)
        self.dev.tag_configure("blocked", foreground=BAD)
        f.pack(fill="x", padx=PAD, pady=(0, 6))
        self.event = ctk.CTkLabel(dev, text=" ", text_color=MUTED, font=F(12), anchor="w")
        self.event.pack(fill="x", padx=PAD, pady=(0, 10))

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
        self._teardown(c)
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
                b = ctk.CTkButton(self.chips, text="", height=CTL_H, corner_radius=R_CTL, font=F(13), border_width=1,
                                  hover_color=HOVER, command=lambda c=c: self.select(c))
                b.pack(side="left", padx=(0, 8))
                self._chip_btns[id(c)] = b
        for c in self.cfgs:
            sel, run = c is self.cfg, bool(c.live)
            b = self._chip_btns[id(c)]
            border = ACCENT if sel else LINE
            was = getattr(b, "_sel", None)
            b._sel = sel
            b.configure(text=f"{'●' if run else '○'}  {c.name[:16]}  ·  :{c.port}", fg_color=SEL if sel else CARD,
                        text_color=OK if run else (TEXT if sel else MUTED))
            if was is None or was == sel:
                b.configure(border_color=border)
            else:
                fade(b, "border_color", b.cget("border_color"), border, 220)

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
            self.status.pack(fill="x", pady=(0, 12), before=self.dev_card)
            self.status.show(c)
        else:
            self.stop_btn.pack_forget()
            self.start_btn.pack(side="right")
            self.start_btn.configure(state="disabled" if c.starting else "normal",
                                     text="Starting" if c.starting else "▶  Start sharing")
            if c.starting:
                self._dots(c, 0)
            self.status.pack_forget()
        self._refresh_chips()

    def _dots(self, c, n):
        """'Starting' · 'Starting.' · 'Starting..' … while the share comes up."""
        if not (c.starting and c is self.cfg and alive(self.start_btn)):
            c.dots_on = False
            return
        if n == 0 and getattr(c, "dots_on", False):                 # one loop per start is enough
            return
        c.dots_on = True
        self.start_btn.configure(text="Starting" + "." * (n % 4))
        self.after(280, lambda: self._dots(c, n + 1))

    # ---- items of the selected share
    def _refresh_list(self):
        c = self.cfg
        self.tree.delete(*self.tree.get_children())
        self._missing_shown = set()
        self._last_refresh, self._pending_refresh = time.time(), False
        for p in c.items:
            if not os.path.exists(p):                       # moved / renamed / deleted outside PasSend
                self._missing_shown.add(p)
                self.tree.insert("", "end", iid=p, text="⚠  " + p, values=("Missing", ""), tags=("missing",))
                continue
            isdir = os.path.isdir(p)
            self.tree.insert("", "end", iid=p, text=file_icon(p, isdir) + "  " + p,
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
        before = list(c.items)
        for p in paths:
            p = os.path.normpath(p)
            if p not in c.items:
                c.items.append(p)
        if c.live:
            self._update_live_items(c, before)
        self._save()
        self._refresh_list()

    def _update_live_items(self, cfg, before):
        try:
            cfg.live.update_items(cfg.items)
        except Exception as e:
            cfg.items = before
            messagebox.showerror(APP_NAME, f"Could not update the active share. {e}")
            return False
        return True

    def add_files(self):
        self._add(filedialog.askopenfilenames(title="Select files to send"))

    def add_folder(self):
        p = filedialog.askdirectory(title="Select folder to send")
        if p:
            self._add([p])

    def remove_sel(self):
        before = list(self.cfg.items)
        for i in self.tree.selection():
            if i in self.cfg.items:
                self.cfg.items.remove(i)
        if self.cfg.live:
            self._update_live_items(self.cfg, before)
        self._save()
        self._refresh_list()

    def clear(self):
        before = list(self.cfg.items)
        self.cfg.items.clear()
        if self.cfg.live:
            self._update_live_items(self.cfg, before)
        self._save()
        self._refresh_list()

    def _lock(self, running):
        for b in self.btns:
            b.configure(state="normal")
        self.del_btn.configure(state="normal")

    # ---- network fields
    def refresh_ips(self):
        def work():
            v = network_interfaces()
            ui(self._set_ips, v)
        threading.Thread(target=work, daemon=True).start()

    def _set_ips(self, ifs):
        if not alive(self):
            return
        self.ifaces = ifs
        ips = [d["ip"] for d in ifs] or ["127.0.0.1"]
        self.ip.configure(values=ips)
        if not self.cfg.live and self.ip.get() not in ips:      # keep the person's pick while it still exists
            self.ip.set(ips[0])
        self._ip_changed()

    def _ip_changed(self, _value=None):
        """The address box holds only the IP; what kind of connection it is (LAN cable, Wi-Fi …) is the badge beside it."""
        ip = self.ip.get().strip()
        d = next((d for d in getattr(self, "ifaces", []) if d["ip"] == ip), None)
        self.ip_badge.set_kind(d["kind"] if d else "custom", kind_name(d["kind"]) if d else "Custom")

    def new_pin(self):
        if self.cfg.live:
            return
        self.pin.delete(0, "end")
        self.pin.insert(0, self._rand_pin())
        self._commit()

    def host(self):
        return self.ip.get().strip()

    def copy_pin_field(self):
        copy_text(self, self.pin.get().strip() or self.cfg.pin)
        flash_copied(self.pin_copy, "✓")

    def copy_pin(self, c):
        copy_text(self, c.pin)
        self._note(c, "Copied the PIN")

    def copy_address(self, c, a):
        if a["key"] == "link":
            text = f"{a.get('secret') or a['value']}\nUser: {AUTH_USER}\nPIN: {c.pin}"
        else:
            text = f"{a['host']} {c.pin}"
        copy_text(self, text)
        self._note(c, f"Copied {a['label']} address")

    def show_qr_for(self, c, a):
        try:
            if a["key"] == "link":
                QRShowDialog(self.app, "", c.port, c.pin, f"{socket.gethostname()} - {c.name}", url=a.get("secret") or a["value"])
            else:
                host, port = a["host"].rsplit(":", 1)
                QRShowDialog(self.app, host, int(port), c.pin, f"{socket.gethostname()} - {c.name}")
        except ImportError:
            show_error(self.app, "QR needs the 'qrcode' package (pip install qrcode).")

    def copy_errors(self, c):
        if c.report:
            copy_text(self, c.report.error_text() or c.report.all_text())
            self._note(c, "Error details copied to the clipboard")

    def open_details(self, c):
        SharingDetailsDialog(self.app, self, c)

    def _note(self, c, text):
        c.event_text = f"{time.strftime('%H:%M:%S')}   {text}"
        if c is self.cfg:
            self.event.configure(text=c.event_text)
            fade(self.event, "text_color", TEXT, MUTED, 1200)

    # ---- run
    def start(self):
        c = self.cfg
        if c.live or c.starting:
            return
        if not self.app.need_dufs():
            return
        err = self._commit(strict=True)
        if err:
            return show_error(self.app, err)
        if not c.items:
            return messagebox.showinfo(APP_NAME, "Add at least one file or folder to this share first.")
        items = [p for p in c.items if os.path.exists(p)]
        if not items:
            return show_error(self.app, "None of this share's files or folders exist any more.")
        if len(items) < len(c.items):
            messagebox.showwarning(APP_NAME, f"{len(c.items) - len(items)} missing item(s) will not be shared.")
        avail = [d["ip"] for d in self.ifaces]
        saved = self.app.settings.get("share_binds") or {}
        saved_ips = [i for i in saved.get("ips", []) if i in avail]
        saved_link = bool(saved.get("link"))
        if self.app.settings.get("share_ask") is False and (saved_ips or saved_link):
            return self._begin(c, items, saved_ips, saved_link, False)
        mine = self.host()
        picked = {mine} if mine in avail else set(avail[:1])        # "Your address" is pre-ticked
        ShareOptionsDialog(self.app, c.name, c.port, self.ifaces, picked, saved_link,
                           lambda ips, link, remember: self._begin(c, items, ips, link, remember))

    def _begin(self, c, items, ips, link, remember):
        if c.live or c.starting:
            return
        self.app.settings["share_binds"] = {"ips": ips, "link": link}
        if remember:
            self.app.settings["share_ask"] = False
        save_json("settings.json", self.app.settings)
        c.want_link = link
        c.starting = True
        self._sync()
        mine = self.host()
        main = mine if mine in ips else (ips[0] if ips else "")
        share = Share(items, c.port, c.pin, on_event=lambda k, ip, c=c: ui(self._event, c, k, ip), dufs=state.DUFS,
                      on_transfer=lambda ip, name, done, total, c=c: self._transfer(c, ip, name, done, total),
                      name=c.name, e2e=self.app.settings.get("public_e2e", True) is not False)

        c.pending = share                                       # lets shutdown() stop a share that is still starting

        def work():
            try:
                share.start(ips)
                ui(self._started, c, share, ips, main)
            except Exception as e:
                ui(self._start_failed, c, str(e))
        threading.Thread(target=work, daemon=True).start()

    def _start_failed(self, c, msg):
        c.starting, c.pending = False, None
        self.app.release_firewall_port(c.port)
        self._sync()
        show_error(self.app, f"“{c.name}” could not start.", details=msg)

    def _started(self, c, share, ips, main):
        c.live, c.starting, c.stop_flag, c.pending = share, False, False, None
        c.host = c.chosen = main
        c.seen_version = share.watcher.version if share.watcher else 0
        errs = share.proxy.bind_errors
        # every detected address gets a row so it can be switched on later; virtual adapters only when chosen
        c.addrs = [dict(ip=d["ip"], kind=d["kind"], on=d["ip"] in share.proxy.listeners and d["ip"] in ips,
                        err=errs.get(d["ip"], "")) for d in self.ifaces if d["kind"] != "virtual" or d["ip"] in ips]
        for ip in ips:                                          # chosen but no longer detected (e.g. typed / adapter went away)
            if not any(x["ip"] == ip for x in c.addrs):
                c.addrs.append(dict(ip=ip, kind="other", on=ip in share.proxy.listeners, err=errs.get(ip, "")))
        r = c.report = netsetup.Report(c.port, c.name)
        r.chosen_host = c.chosen or None
        c.setup = setup = netsetup.AutoSetup(r, {
            "ensure_firewall": lambda: self._ensure_firewall(c.port),
            "need_firewall": lambda: any(a["on"] for a in c.addrs),
            "is_live": lambda: c.live is share,
            "changed": lambda: ui(self._status_changed, c),
            "tunnel_provider": lambda: self.app.settings.get("tunnel_provider", "cloudflare")})
        if c is self.cfg:
            self.dev.delete(*self.dev.get_children())
            set_empty(self.dph, True)
        self._sync()
        threading.Thread(target=setup.run, args=(False, "always" if c.want_link else "off"), daemon=True).start()

    def _ensure_firewall(self, port):
        """Worker thread: make sure the inbound rule exists (Windows shows its admin prompt for the add)."""
        if fw_exists(port):
            ui(self.app._record_firewall_port, port, True)
            return True, ""
        if not fw_add(port):
            return False, "Windows did not accept the request (the administrator prompt was declined or blocked)."
        for _ in range(30):
            if fw_exists(port):
                ui(self.app._record_firewall_port, port, True)
                return True, ""
            time.sleep(1)
        return False, "The rule did not appear within 30 seconds."

    def _status_changed(self, c):
        r = c.report
        if not (c.live and r):
            return
        if c is self.cfg:
            self.status.show(c)
            self._refresh_chips()

    def recheck(self, c):
        if c and c.live and c.setup and not c.report.running:
            threading.Thread(target=c.setup.recheck, daemon=True).start()

    def create_link(self, c):
        if c and c.live and c.setup and not c.report.running:
            threading.Thread(target=c.setup.start_tunnel, daemon=True).start()

    def stop_link(self, c):
        if c and c.setup:
            threading.Thread(target=c.setup.stop_tunnel, daemon=True).start()

    # ---- the addresses a running share can be reached on (each can be stopped / enabled on its own)
    def addresses(self, c):
        """-> one dict per address: key, kind, label, value, host, on, busy, err, ready, good, note."""
        r, out = c.report, []
        for a in c.addrs:
            host = f"{a['ip']}:{c.port}"
            if a["err"]:
                note = "Could not open this address: " + a["err"]
            elif a["on"]:
                note = "Live · " + KIND_NOTE.get(a["kind"], "")
            else:
                note = "Stopped · switch on to let devices connect"
            out.append(dict(key=a["ip"], kind=a["kind"], label=kind_name(a["kind"]), value=host, host=host, on=a["on"],
                            busy=False, err="" if a["on"] else a["err"], ready=True, good=a["on"] and not a["err"],
                            note=note))
        if r is not None:
            tun = r.steps["tunnel"]
            url = r.tunnel_url or ""
            e2e_on = not (c.live and c.live.proxy and not c.live.proxy.e2e_enabled)
            working = r.running and tun.state == "run"
            if working:
                note = tun.detail or "Creating the link…"
            elif url and tun.state == "ok":
                note = ("Live · end-to-end encrypted https link, works from any network" if e2e_on
                        else "Live · https link (not end-to-end encrypted), works from any network")
            elif url:
                note = "Created · not confirmed from this PC yet, checking again automatically. You can copy it now."
            elif tun.state == "fail":
                note = tun.detail
            else:
                note = "Stopped · switch on to create a free https link"
            px = c.live.proxy if c.live else None
            secret = e2e.with_key(url, px.e2e_key) if (url and px and px.e2e_key and e2e_on) else url     # key rides in #fragment only
            out.append(dict(key="link", kind="link", label="Public link", value=url or "No link yet", secret=secret, host="",
                            on=bool(url) or working, busy=working, err="", ready=bool(url) and tun.state in ("ok", "warn"),
                            good=bool(url) and tun.state == "ok", note=note))
        return out

    def toggle_address(self, c, key, on):
        """Switch one address off / on while the share keeps running on the others."""
        if not c.live:
            return
        if key == "link":
            return (self.create_link if on else self.stop_link)(c)
        a = next((x for x in c.addrs if x["ip"] == key), None)
        px = c.live.proxy
        if not a or not px:
            return

        def work():
            err = ""
            try:
                px.listen(key) if on else px.unlisten(key)
            except OSError as e:
                err = e.strerror or str(e)
            ui(done, err)

        def done(err):
            if c.live is None:
                return
            a["on"], a["err"] = bool(on and not err), err
            self._note(c, f"{key} {'enabled' if a['on'] else 'stopped' if not err else 'could not be enabled'}")
            if a["on"] and c.setup and c.report and c.report.steps["firewall"].state == "skip":
                threading.Thread(target=c.setup.fix_firewall, daemon=True).start()      # first local address: open the firewall
            self._status_changed(c)
        threading.Thread(target=work, daemon=True).start()

    def set_all(self, c, on):
        for a in self.addresses(c):
            if a["on"] != on and not a["busy"]:
                self.toggle_address(c, a["key"], on)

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
            if c.setup and c.setup.check_tunnel():
                self._status_changed(c)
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
        if ip in ("127.0.0.1", "::1") and any(c.live and c.report and c.report.tunnel_url for c in self.cfgs):
            return "Public link"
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
        verified = False
        if kind == "connected":
            try:
                if ipaddress.ip_address(ip).is_global and c.report and not c.report.remote_seen:
                    c.report.remote_seen = verified = True      # a real outside device connected: proof
            except ValueError:
                pass
        msg = {"connected": "connected", "auth_failed": "entered a wrong PIN", "locked": "locked out (too many wrong PINs)",
               "blocked": "was blocked"}.get(kind, kind)
        c.event_text = f"{time.strftime('%H:%M:%S')}   {self._label(ip)} {msg}"
        if c is self.cfg:
            self.event.configure(text=c.event_text)
            fade(self.event, "text_color", TEXT, MUTED, 1200)
            if verified:
                self._status_changed(c)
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
        c.live = None
        self._teardown(c)
        self.app.release_firewall_port(c.port)
        if c is self.cfg:
            self.stats.configure(text="")
        self._sync()
        if err:
            show_error(self.app, f"“{c.name}” stopped unexpectedly.", details=err)

    def busy(self):
        return any(c.live or c.starting for c in self.cfgs)

    def shutdown(self):
        threads = []
        for c in self.cfgs:
            if c.live:
                c.live.stop()
            if c.pending:                                   # still starting: its dufs must not outlive the app
                c.pending.stop()
            t = self._teardown(c)
            if t:
                threads.append(t)
        for t in threads:                                   # give the router / tunnel a moment before the app exits
            t.join(6)

    def _teardown(self, c):
        """Remove the router port forward and stop the public link (in the background). Returns the thread."""
        setup, c.setup, c.report = c.setup, None, None
        if not setup:
            return None

        def remove():
            if not setup.stop():
                ui(show_error, self.app, f"PasSend could not confirm removal of port {c.port} from your router. "
                   "Check your router's port-mapping list.", "", None, None, "warning")
        t = threading.Thread(target=remove, daemon=True)
        t.start()
        return t
