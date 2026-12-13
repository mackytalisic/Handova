"""The Receive tab: pulling files from a sender over WebDAV and tracking per-device progress."""
import ipaddress

from ..common import *
from ..dialogs import AddSourceDialog, NearbyDialog
from ..state import HIST
from ..widgets import ProgressPanel
from ...core.davclient import Cancel, Cancelled, DavClient, DavError, discard_partials
from ...core.transfer import network_interfaces, parse_sender_details

# ---------------------------------------------------------------- receiver page
def _sig(entries):
    """Fingerprint of one folder listing (names, kinds, sizes) used to see whether it changed."""
    return tuple(sorted((e["Name"], bool(e.get("IsDir")), max(e.get("Size", 0), 0)) for e in entries))


def _connection_route(host, port):
    """Describe whether a receiver connection stays on a local subnet or uses a routed uplink."""
    try:
        resolved = socket.getaddrinfo(host.strip("[]"), int(port), socket.AF_INET, socket.SOCK_DGRAM)
        target_ip = resolved[0][4][0]
        target = ipaddress.ip_address(target_ip)
    except (OSError, ValueError, IndexError):
        return "Network route unknown · Internet data may apply"

    try:
        interfaces = network_interfaces()
    except Exception:
        return "Network route unknown · Internet data may apply"
    local_ip = ""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect((target_ip, int(port)))  # UDP connect selects a route; it sends no packet.
        local_ip = probe.getsockname()[0]
    except OSError:
        pass
    finally:
        probe.close()

    source = next((item for item in interfaces if item["ip"] == local_ip), None)
    if source is None:
        source = next((item for item in interfaces
                       if target in ipaddress.ip_network(f"{item['ip']}/{item['mask']}", strict=False)), None)

    local_net = False
    if source is not None:
        try:
            local_net = target in ipaddress.ip_network(f"{source['ip']}/{source['mask']}", strict=False)
        except ValueError:
            pass
    kind = source["kind"] if source else "other"
    if local_net:
        labels = {"wifi": "Local Wi-Fi / same router · no Internet data",
                  "lan": "Local LAN · no Internet data",
                  "hotspot": "Local phone hotspot · no Internet data",
                  "bluetooth": "Local Bluetooth PAN · no Internet data",
                  "tailscale": "Tailscale VPN · data route depends on the peer",
                  "virtual": "Local virtual network · no Internet data",
                  "other": "Local network · no Internet data"}
        return labels.get(kind, labels["other"])

    adapter = {"wifi": "Wi-Fi", "lan": "Ethernet/LAN", "hotspot": "phone hotspot",
               "bluetooth": "Bluetooth PAN", "tailscale": "Tailscale/VPN",
               "virtual": "VPN/virtual adapter", "other": "network"}.get(kind, "network")
    if kind == "tailscale":
        return "Tailscale/VPN · Internet data may apply"
    if target.is_global:
        return f"Internet via {adapter} · Internet data may apply"
    return f"Remote/private network via {adapter} · data use depends on your network"


class ReceiverPage(ctk.CTkFrame):
    DUMMY = "::dummy"
    SETTINGS_FILE = "receiver-settings.json"

    def __init__(self, app):
        super().__init__(app.body, fg_color="transparent")
        self.app = app
        self.sources = load_json("senders.json", [])
        self.status = {}
        self._route_gen = 0
        self.cur = self.env = None
        self.nodes, self.root_entries, self.index = {}, [], None
        self.sigs = {}                                   # folder path -> signature of the listing shown
        self.job, self.cancelled, self._sj = None, False, None
        self.working = False                             # a download (incl. its preparation) is running
        self.paused = None                               # a paused / interrupted download that can be resumed
        self._plan = None                                # what the running download is (saved when it pauses)
        self.queue = []                                  # downloads waiting for the running one to finish
        self._watch_gen = 0                              # bumped to stop the live-update watcher
        self._refreshing = self._again = False
        self._indexing = self._reindex = False
        self.last_sync = ""
        self.dest = os.path.join(os.path.expanduser("~"), "Downloads")
        saved = load_json(self.SETTINGS_FILE, {})
        if isinstance(saved, dict) and isinstance(saved.get("dest"), str) and saved["dest"].strip():
            self.dest = os.path.normpath(saved["dest"])      # the folder picked last time

        page_header(self, "Receive", "1  Add a sender (type, scan, nearby, or paste its copied details)   ·   "
                    "2  Pick files   ·   3  Download. The list updates by itself.")
        main = ctk.CTkFrame(self, fg_color="transparent")
        main.pack(fill="both", expand=True)
        main.columnconfigure(1, weight=1)
        main.rowconfigure(0, weight=1)

        left = card(main, width=300)
        left.grid(row=0, column=0, sticky="ns", padx=(0, 12))
        left.pack_propagate(False)
        section_title(left, "Senders").pack(anchor="w", padx=PAD, pady=(12, 8))
        f, self.src, self.sph = make_tree(left, ("addr",), "No senders yet\nClick Add or scan a QR",
                                          show="tree", selectmode="browse")
        self.src.column("#0", width=130)
        self.src.column("addr", width=130, anchor="e", stretch=False)
        self.src.tag_configure("ok", foreground=OK)
        self.src.tag_configure("bad", foreground=BAD)
        self.src.tag_configure("wait", foreground=WARN)
        self.src.tag_configure("none", foreground=MUTED)
        f.pack(fill="both", expand=True, padx=12)
        self._active_sel = None
        self.src.bind("<<TreeviewSelect>>", self.on_select)
        self.src.bind("<Control-v>", lambda _e: self.paste_details() or "break")
        self.src.bind("<Control-V>", lambda _e: self.paste_details() or "break")
        add = ctk.CTkFrame(left, fg_color="transparent")
        add.pack(fill="x", padx=12, pady=(10, 6))
        button(add, "＋  Add sender", self.add_source, "primary", 110).pack(side="left", fill="x", expand=True)
        button(add, "📋 Paste", self.paste_details, "ghost", 70).pack(side="left", padx=(6, 0))
        button(add, "Scan QR", self.quick_scan, "ghost", 76).pack(side="left", padx=(6, 0))
        self.paste_note = ctk.CTkLabel(left, text="", anchor="w", justify="left", font=F(12), wraplength=268)
        self._note_job = None
        row = self._btn_row = ctk.CTkFrame(left, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=(0, 12))
        actions = (("Edit", self.edit_source, "ghost"), ("Nearby", self.nearby, "ghost"),
                   ("Refresh", self.connect, "ghost"), ("Remove", self.remove_source, "flat"))
        for i, (text, cmd, kind) in enumerate(actions):
            row.columnconfigure(i, weight=1, uniform="sender")
            button(row, text, cmd, kind, 40, height=CTL_H_SM, font=F(12)).grid(
                row=0, column=i, sticky="ew", padx=(0 if i == 0 else 4, 0))

        right = card(main)
        right.grid(row=0, column=1, sticky="nsew")
        top = ctk.CTkFrame(right, fg_color="transparent")
        top.pack(fill="x", padx=PAD, pady=(12, 8))
        self.conn = ctk.CTkLabel(top, text="Select a sender to connect", anchor="w", text_color=MUTED, font=F(13))
        self.conn.pack(side="left")
        self.search = entry(top, width=230, placeholder_text="🔍  Search files…")
        self.search.pack(side="right")
        self.auto_switch = ctk.CTkSwitch(top, text="Auto refresh", font=F(12), progress_color=ACCENT, width=110,
                                         command=self._toggle_auto)
        if self.app.settings.get("auto_refresh", True) is not False:
            self.auto_switch.select()
        self.auto_switch.pack(side="right", padx=(0, 12))
        self.search.bind("<KeyRelease>", self.on_search)
        self.route_info = ctk.CTkLabel(right, text="", anchor="w", text_color=MUTED, font=F(12), wraplength=760)
        self.route_info.pack(fill="x", padx=PAD, pady=(0, 6))
        f, self.tree, self.ph = make_tree(right, ("size",), "Connect to a sender to see its files",
                                          show="tree headings", selectmode="extended")
        self.tree.heading("#0", text="Name", anchor="w")
        self.tree.heading("size", text="Size", anchor="e")
        self.tree.column("size", width=110, anchor="e", stretch=False)
        f.pack(fill="both", expand=True, padx=PAD)
        self.tree.bind("<<TreeviewOpen>>", self.on_open)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._sel_summary(), add="+")
        bar = ctk.CTkFrame(right, fg_color="transparent")
        bar.pack(fill="x", padx=PAD, pady=(8, 12))
        # destination on its own line, so the download buttons never get squeezed at the minimum window size
        dest_row = ctk.CTkFrame(bar, fg_color="transparent")
        dest_row.pack(fill="x", pady=(0, 6))
        self.dest_btn = button(dest_row, "", self.pick_dest, "flat", anchor="w", height=CTL_H_SM)
        self.dest_btn.pack(side="left", fill="x", expand=True)
        self.open_btn = button(dest_row, "Open folder", self.open_dest, "ghost", 100, height=CTL_H_SM, font=F(12))
        self.open_btn.pack(side="right", padx=(8, 0))
        self.dl_sel = button(bar, "⬇  Download selected", lambda: self.download(False), "primary", 180)
        self.dl_sel.pack(side="right")
        self.dl_all = button(bar, "Download all", lambda: self.download(True), "ghost", 120)
        self.dl_all.pack(side="right", padx=(0, 8))
        self.sel_info = ctk.CTkLabel(bar, text="", anchor="w", font=F(12), text_color=MUTED)
        self.sel_info.pack(side="left", fill="x", expand=True)
        self.q_bar = bar
        self.q_panel = ctk.CTkFrame(right, fg_color=CARD2, corner_radius=R_BOX)
        qh = ctk.CTkFrame(self.q_panel, fg_color="transparent")
        qh.pack(fill="x", padx=10, pady=(6, 0))
        self.q_title = ctk.CTkLabel(qh, text="", font=F(13, True), anchor="w")
        self.q_title.pack(side="left")
        clear = button(qh, "Clear all", self.clear_queue, "flat", 70)
        clear.configure(height=CTL_H_SM)
        clear.pack(side="right")
        self.q_rows = ctk.CTkScrollableFrame(self.q_panel, fg_color="transparent", height=96)
        self.q_rows.pack(fill="x", padx=4, pady=(0, 6))
        self._dest_label()
        self._queue_ui()
        self._sync_buttons()

        self.prog = ProgressPanel(self, "■  Cancel", self.cancel, self.toggle_pause)
        self.prog.pack(fill="x", pady=(12, 0))
        self._refresh_sources()
        self._restore_paused()

    # ---- senders list
    def _refresh_sources(self):
        sel = self.src.selection()
        self.src.delete(*self.src.get_children())
        for i, s in enumerate(self.sources):
            st = self.status.get(i, "none")
            self.src.insert("", "end", iid=str(i), text=f"●  {s['name']}", values=(f"{s['host']}",), tags=(st,))
        if sel and self.src.exists(sel[0]):
            self.src.selection_set(sel[0])
        set_empty(self.sph, not self.sources)

    def on_select(self, _=None):
        sel = self.src.selection()
        if sel and sel[0] != self._active_sel:      # ignore re-selects caused by list refreshes
            self._active_sel = sel[0]
            self.connect()

    def add_source(self):
        AddSourceDialog(self.app, self._added)

    def nearby(self):
        NearbyDialog(self.app, lambda ip, port, name: AddSourceDialog(self.app, self._added, addr=f"{ip}:{port}", name=name))

    def quick_scan(self):
        AddSourceDialog(self.app, self._added)

    # ---- paste sender details copied from PasSend (Send tab copy buttons, public link block, QR caption)
    def _flash_note(self, text, color, ms=9000):
        if self._note_job:
            self.after_cancel(self._note_job)
        self.paste_note.configure(text=text, text_color=color)
        self.paste_note.pack(fill="x", padx=14, pady=(0, 8), before=self._btn_row)
        self._note_job = self.after(ms, self._clear_note)

    def _clear_note(self):
        self._note_job = None
        self.paste_note.pack_forget()

    def paste_details(self):
        try:
            text = self.clipboard_get()
        except Exception:                                   # empty clipboard, or an image / file instead of text
            text = None
        if text is None:
            reason = "The clipboard has no text. Copy the sender's address and PIN from PasSend first (or use Scan QR for an image)."
            d = None
        else:
            d, reason = parse_sender_details(text)
        if not d:
            self._flash_note("✖  Nothing added: " + reason, BAD)
            return show_error(self.app, reason, title="Can't use the pasted details", kind="warning",
                              details="PasSend reads text copied from its own Send tab, for example:\n"
                                      "  192.168.1.20:8000 123456\n"
                                      "  https://example.trycloudflare.com  +  PIN: 123456\n"
                                      "  handova://192.168.1.20:8000?pin=123456")
        for i, old in enumerate(self.sources):               # same sender already listed -> reuse it
            if (old.get("host"), int(old.get("port", 0)), old.get("scheme") or "http") == \
                    (d["host"], d["port"], d.get("scheme") or "http"):
                if d.get("key") and old.get("key") != d["key"]:      # a new public link session has a new key
                    old["key"] = d["key"]
                    save_json("senders.json", self.sources)
                if old.get("pin") != d["pin"]:
                    if self.working:
                        return show_error(self.app, "Finish or cancel the active download before changing a sender's PIN.",
                                          kind="warning")
                    old["pin"] = d["pin"]
                    save_json("senders.json", self.sources)
                    self._flash_note(f"✔  Updated the PIN for {old.get('name', d['host'])}", OK)
                    self._active_sel = None                  # let the re-select below reconnect with the new PIN
                else:
                    self._flash_note(f"✔  {old.get('name', d['host'])} is already in your list", OK)
                self._refresh_sources()
                self.src.selection_set(str(i))
                self.on_select()
                return
        self._added(d)
        self._flash_note(f"✔  Added {d['name']} ({source_addr(d)}). Connecting…", OK)

    def _scanned(self, text):
        d = parse_payload(text)
        if d:
            self._added(d)
        else:
            show_error(self.app, "This QR code is not a PasSend code.")

    def _added(self, src):
        self.sources.append(src)
        save_json("senders.json", self.sources)
        self._refresh_sources()
        self.src.selection_set(str(len(self.sources) - 1))

    def edit_source(self):
        sel = self.src.selection()
        if not sel:
            return messagebox.showinfo(APP_NAME, "Select a sender to edit.", parent=self.app)
        if self.working:
            return messagebox.showinfo(APP_NAME, "Finish or cancel the active download before editing a sender.",
                                       parent=self.app)
        idx = int(sel[0])
        src = self.sources[idx]
        AddSourceDialog(self.app, lambda updated: self._save_source_edit(idx, updated),
                        addr=source_addr(src), name=src.get("name", ""),
                        pin=src.get("pin", ""), editing=True)

    def _save_source_edit(self, idx, src):
        if not (0 <= idx < len(self.sources)):
            return
        selected = bool(self.src.selection() and int(self.src.selection()[0]) == idx)
        old = self.sources[idx]
        if not src.get("key") and old.get("key") and (old.get("host"), old.get("port"), old.get("scheme")) == \
                (src.get("host"), src.get("port"), src.get("scheme")):
            src["key"] = old["key"]                          # editing name/PIN must not drop the E2E key
        self.sources[idx] = src
        self.status.pop(idx, None)
        save_json("senders.json", self.sources)
        self._refresh_sources()
        if selected:
            self._watch_gen += 1
            self.cur = self.env = None
            self._clear_tree()
            self._sync_buttons()
            self.conn.configure(text="Connecting with updated sender details…", text_color=MUTED)
            self.connect()

    def remove_source(self):
        sel = self.src.selection()
        if sel and messagebox.askyesno(APP_NAME, "Remove this sender?"):
            self._watch_gen += 1
            self.sources.pop(int(sel[0]))
            self.status.clear()
            save_json("senders.json", self.sources)
            self.cur = self.env = self._active_sel = None
            self._clear_tree()
            self._sync_buttons()
            self.conn.configure(text="Select a sender to connect", text_color=MUTED)
            self.route_info.configure(text="")
            self._refresh_sources()

    # ---- listing
    @staticmethod
    def _ls(client, path, recursive=False, files_only=False, timeout=15, cancel=None):
        """-> (ok, entries | error text, looks_like_not_found). Every request is bounded by a timeout."""
        try:
            if recursive:
                return True, client.walk(path, files_only, cancel), False
            data = client.list(path, timeout, cancel)
            return True, [e for e in data if not (files_only and e["IsDir"])], False
        except Cancelled:
            raise
        except DavError as e:
            return False, str(e), e.status == 404
        except Exception as e:
            return False, str(e) or type(e).__name__, False

    # ---- connect / verify
    def connect(self):
        sel = self.src.selection()
        if not sel:
            return
        self._route_gen += 1
        route_gen = self._route_gen
        self.route_info.configure(text="Checking network route…")
        self._watch_gen += 1                                # stop watching the previous sender
        idx = int(sel[0])
        s = self.sources[idx]
        self.status[idx] = "wait"
        self._refresh_sources()
        self.conn.configure(text=f"Connecting to {s['host']}:{s['port']} …", text_color=MUTED)
        self._clear_tree()
        self.index = None
        self.search.delete(0, "end")

        def work():
            try:
                client = DavClient(s)
                t0 = time.time()
                entries = client.list("", timeout=8)
                ms = int((time.time() - t0) * 1000)
                ui(self._conn_result, idx, client, (entries, ms), None, route_gen)
                ui(self._start_index, idx, client)
            except DavError as e:
                if e.status in (401, 403):
                    why = "wrong PIN (or you were blocked)"
                elif e.status == 429:
                    why = "too many wrong PINs — wait 5 minutes"
                else:
                    why = str(e)[:140]
                ui(self._conn_result, idx, None, None, why, route_gen)
            except OSError:
                ui(self._conn_result, idx, None, None,
                   "can't reach the sender. Check IP/port and that sharing is on. "
                   "On the sender's Windows PC use Settings ▸ Firewall ▸ Allow", route_gen)
            except Exception as e:
                ui(self._conn_result, idx, None, None, str(e), route_gen)
        threading.Thread(target=work, daemon=True).start()

    def _conn_result(self, idx, env, data, why, route_gen):
        sel = self.src.selection()
        self.status[idx] = "bad" if why else "ok"
        self._refresh_sources()
        if not (sel and int(sel[0]) == idx and route_gen == self._route_gen):
            return
        if why:
            self.route_info.configure(text="")
            self.conn.configure(text=f"✖  {why}", text_color=BAD)
            return
        entries, ms = data
        # Android's phone share previously returned the share root itself as a
        # WebDAV child. Keep placeholders out of both the tree and its count.
        entries = [e for e in entries if e.get("Name") not in (None, "", ".")]
        self.cur, self.env, self.root_entries = idx, env, entries
        self.last_sync = ""
        s = self.sources[idx]
        item_count = len(entries)
        self.conn.configure(text=f"✔  Connected to {s['name']}  ·  {ms} ms  ·  {item_count} item(s)", text_color=OK)
        self._sync_buttons()
        threading.Thread(target=self._route_worker, args=(idx, route_gen, s["host"], s["port"]),
                         daemon=True).start()
        self._show_root()
        self._start_watch(idx)

    def _route_worker(self, idx, route_gen, host, port):
        route = _connection_route(host, port)
        ui(self._show_route, idx, route_gen, route)

    def _show_route(self, idx, route_gen, route):
        sel = self.src.selection()
        if route_gen == self._route_gen and self.cur == idx and sel and int(sel[0]) == idx:
            self.route_info.configure(text=route, text_color=OK if "no Internet data" in route else WARN)

    # ---- search index (whole share, built in the background)
    def _start_index(self, idx, env):
        if self._indexing:
            self._reindex = True
            return
        self._indexing = True
        threading.Thread(target=self._build_index, args=(idx, env), daemon=True).start()

    def _build_index(self, idx, env):
        ok, data, _ = self._ls(env, "", recursive=True)
        rows = [(e["Path"], e.get("IsDir", False), max(e.get("Size", 0), 0)) for e in data] if ok else []
        ui(self._index_ready, idx, rows)

    def _index_ready(self, idx, data):
        self._indexing = False
        if self._reindex and self.cur == idx:               # files changed while indexing -> index again
            self._reindex = False
            return self._start_index(idx, self.env)
        self._reindex = False
        if self.cur == idx:
            self.index = data
            if self.search.get().strip():
                self._do_search()

    # ---- live updates: the sender pushes "something changed", then we re-list what is on screen
    def _toggle_auto(self):
        on = bool(self.auto_switch.get())
        self.app.settings["auto_refresh"] = on
        save_json("settings.json", self.app.settings)
        if on and self.cur is not None and self.env is not None:
            self._start_watch(self.cur)
        elif not on:
            self._watch_gen += 1                             # stops the watcher; Refresh still reloads on demand

    def _start_watch(self, idx):
        self._watch_gen += 1
        if self.app.settings.get("auto_refresh", True) is False:
            return
        threading.Thread(target=self._watch, args=(self._watch_gen, idx, dict(self.sources[idx])), daemon=True).start()

    def _watch(self, gen, idx, s):
        auth = "Basic " + base64.b64encode(f"{AUTH_USER}:{s['pin']}".encode()).decode()
        last, since, mode, fails = None, 0, "push", 0
        while gen == self._watch_gen:
            try:
                if mode == "push":
                    conn = http_conn(s, 40)
                    try:
                        conn.request("GET", f"/__fb__/changes?since={since}&wait=25", headers={"Authorization": auth})
                        r = conn.getresponse()
                        body = r.read()
                    finally:
                        conn.close()
                    if r.status == 404:                      # older sender without push -> poll instead
                        mode = "poll"
                        continue
                    if r.status != 200:
                        raise OSError(f"HTTP {r.status}")
                    j = json.loads(body)
                    cur = (j.get("epoch"), j.get("version"))
                    since = j.get("version", 0)
                    recovered, fails = fails > 0, 0
                    if gen == self._watch_gen and (recovered or (last is not None and cur != last)):
                        ui(self._auto_refresh, gen, idx, True)
                    last = cur
                else:
                    time.sleep(6)
                    if gen == self._watch_gen:
                        ui(self._auto_refresh, gen, idx, False)
            except Exception:
                fails += 1
                since = 0                                    # next answer comes back immediately
                if fails == 3:
                    ui(self._link_lost, gen, idx)
                time.sleep(min(2 * fails, 15))

    def _link_lost(self, gen, idx):
        if gen == self._watch_gen and self.cur == idx:
            self.conn.configure(text="⚠  Connection to the sender lost — retrying…", text_color=WARN)

    def _open_dirs(self):
        out = {""}
        if self.search.get().strip():
            return out
        for iid, (path, isdir, _) in self.nodes.items():
            if isdir and self.tree.exists(iid) and self.tree.item(iid, "open"):
                out.add(path)
        return out

    def _auto_refresh(self, gen, idx, push=False):
        if gen != self._watch_gen or self.cur != idx or self.env is None:
            return
        if self._refreshing:
            self._again = self._again or push
            return
        self._refreshing = True
        threading.Thread(target=self._refresh_work, args=(gen, idx, self.env, self._open_dirs(), push), daemon=True).start()

    def _refresh_work(self, gen, idx, env, dirs, push):
        listing, bad = {}, False
        for path in sorted(dirs):
            ok, data, _ = self._ls(env, path)
            if ok:
                listing[path] = data
            elif path == "":
                bad = True
                break                                        # folders that vanished are dropped via their parent
        ui(self._apply_refresh, gen, idx, listing, bad, push)

    def _apply_refresh(self, gen, idx, listing, bad, push):
        self._refreshing = False
        if gen != self._watch_gen or self.cur != idx:
            return
        if bad:
            self.conn.configure(text="⚠  Can't reach the sender — retrying…", text_color=WARN)
            return
        listing[""] = [e for e in listing[""] if e.get("Name") not in (None, "", ".")]
        self.root_entries = listing[""]
        searching = bool(self.search.get().strip())
        changed = False
        if not searching:
            y, sel = self.tree.yview()[0], list(self.tree.selection())
            changed = self._sync_dir("", "", listing)
            if changed:
                keep = [i for i in sel if self.tree.exists(i)]
                if keep:
                    self.tree.selection_set(keep)
                self.tree.yview_moveto(y)
            set_empty(self.ph, not self.root_entries)
        if changed:
            self.last_sync = time.strftime("%H:%M:%S")
        if changed or push:
            self.index = None                                # stale; rebuilt now (search) or on the next search
            if searching:
                self._start_index(idx, self.env)
        s = self.sources[idx]
        if not searching:
            self.conn.configure(text=f"✔  Connected to {s['name']}  ·  {len(self.root_entries)} item(s)"
                                     + (f"  ·  updated {self.last_sync}" if self.last_sync else ""), text_color=OK)
        if self._again:
            self._again = False
            self._auto_refresh(gen, idx, True)

    def _sync_dir(self, parent, path, listing):
        """Bring one folder (and every open sub-folder) in line with `listing`. True if anything changed."""
        entries = listing.get(path)
        if entries is None:
            return False
        sig = _sig(entries)
        kids = self.tree.get_children(parent)
        only_dummy = len(kids) == 1 and kids[0].endswith(self.DUMMY)
        changed = self.sigs.get(path) != sig
        if changed or only_dummy:
            self.sigs[path] = sig
            for k in kids:
                self._drop(k)
            self._fill(parent, entries, path)
        for k in self.tree.get_children(parent):
            info = self.nodes.get(k)
            if info and info[1] and info[0] in listing:      # a folder that was open -> keep it open + refresh it
                self.tree.item(k, open=True)
                changed = self._sync_dir(k, info[0], listing) or changed
        return changed

    def _drop(self, iid):
        stack = [iid]
        while stack:
            i = stack.pop()
            stack.extend(self.tree.get_children(i))
            self.nodes.pop(i, None)
        self.tree.delete(iid)

    # ---- tree
    def _clear_tree(self):
        self.tree.delete(*self.tree.get_children())
        self.nodes.clear()
        self.sigs.clear()
        set_empty(self.ph, True)
        if hasattr(self, "sel_info"):
            self._sel_summary()

    def _show_root(self):
        self._clear_tree()
        self.sigs[""] = _sig(self.root_entries)
        self._fill("", self.root_entries, "")
        set_empty(self.ph, not self.root_entries)

    def _fill(self, parent, entries, base):
        for e in sorted(entries, key=lambda x: (not x.get("IsDir"), x["Name"].lower())):
            path = f"{base}/{e['Name']}" if base else e["Name"]
            iid = "p:" + path
            isdir = e.get("IsDir", False)
            self.tree.insert(parent, "end", iid=iid, text=file_icon(e["Name"], isdir) + "  " + e["Name"],
                             values=("" if isdir else human(e.get("Size", 0)),))
            self.nodes[iid] = (path, isdir, max(e.get("Size", 0), 0))
            if isdir:
                self.tree.insert(iid, "end", iid=iid + self.DUMMY, text="…")

    def on_open(self, _):
        iid = self.tree.focus()
        kids = self.tree.get_children(iid)
        if len(kids) == 1 and kids[0].endswith(self.DUMMY) and iid in self.nodes:
            path, env = self.nodes[iid][0], self.env

            def work():
                ok, data, nf = self._ls(env, path)
                ui(self._opened, iid, path, ok, data, nf)
            threading.Thread(target=work, daemon=True).start()

    def _opened(self, iid, path, ok, data, nf):
        if not self.tree.exists(iid):
            return
        self.tree.delete(*self.tree.get_children(iid))
        if ok:
            self.sigs[path] = _sig(data)
            self._fill(iid, data, path)
        else:
            self.tree.insert(iid, "end", text="(this folder was moved or deleted)" if nf else "(failed to list)")
            if nf:                                           # the sender changed: bring the whole list up to date
                self._auto_refresh(self._watch_gen, self.cur, True)

    # ---- search
    def on_search(self, _=None):
        if self._sj:
            self.after_cancel(self._sj)
        self._sj = self.after(250, self._do_search)

    def _do_search(self):
        if self.cur is None:
            return
        q = self.search.get().strip().lower()
        if not q:
            self._show_root()
            self._auto_refresh(self._watch_gen, self.cur, False)
            s = self.sources[self.cur]
            return self.conn.configure(text=f"✔  Connected to {s['name']}  ·  {len(self.root_entries)} item(s)", text_color=OK)
        if self.index is None:
            self._start_index(self.cur, self.env)
            return self.conn.configure(text="Indexing the sender's files… results appear in a moment", text_color=WARN)
        hits = [e for e in self.index if q in e[0].lower()]
        self._clear_tree()
        for path, isdir, size in hits[:500]:
            iid = "p:" + path
            self.tree.insert("", "end", iid=iid, text=file_icon(path, isdir) + "  " + path, values=("" if isdir else human(size),))
            self.nodes[iid] = (path, isdir, size)
        set_empty(self.ph, not hits)
        self.ph.configure(text="No matches")
        self.conn.configure(text=f"{len(hits)}{'+' if len(hits) > 500 else ''} match(es) for “{q}”", text_color=TEXT)

    # ---- download
    def _sync_buttons(self):
        state = "normal" if (self.cur is not None and self.env is not None) else "disabled"
        for b in (self.dl_sel, self.dl_all):
            b.configure(state=state)
        self._sel_summary()

    def _sel_summary(self):
        if self.cur is None or self.env is None:
            return self.sel_info.configure(text="Connect to a sender to download")
        picks = [self.nodes[i] for i in self.tree.selection() if i in self.nodes]
        if not picks:
            return self.sel_info.configure(text="Select files or folders, or use Download all")
        folders = sum(1 for p in picks if p[1])
        size = sum(p[2] for p in picks if not p[1])
        text = f"{len(picks)} selected"
        if size:
            text += f"  ·  {human(size)}"
        if folders:
            text += "  +  folder contents" if size else f"  ·  {folders} folder(s), size known on download"
        self.sel_info.configure(text=text)

    def pick_dest(self):
        d = filedialog.askdirectory(initialdir=self.dest, title="Download to")
        if d:
            self.dest = os.path.normpath(d)
            self._dest_label()
            try:
                save_json(self.SETTINGS_FILE, {"dest": self.dest})
            except Exception:
                pass

    def open_dest(self):
        """Open the download folder in Explorer; create it first if nothing has been saved there yet."""
        ok, why = open_folder(self.dest, create=True)
        if not ok:
            show_error(self.app, why, title="Can't open the folder", kind="warning")

    def _dest_label(self):
        p = self.dest
        self.dest_btn.configure(text="📂  Save to  " + (p if len(p) < 52 else "…" + p[-50:]))

    def download(self, everything):
        if self.cur is None or self.env is None:
            return messagebox.showinfo(APP_NAME, "Connect to a sender first.")
        if everything:
            picks = [("", True, 0)]
        else:
            picks = [self.nodes[i] for i in self.tree.selection() if i in self.nodes]
            if not picks:
                return messagebox.showinfo(APP_NAME, "Select files or folders to download.")
        if self.working or self.paused:                  # something is already downloading: line this one up
            item = {"src": dict(self.sources[self.cur]), "dest": self.dest, "picks": [list(p) for p in picks]}
            if any((q["src"].get("host"), q["src"].get("port"), q["dest"], q["picks"]) ==
                   (item["src"].get("host"), item["src"].get("port"), item["dest"], item["picks"]) for q in self.queue):
                return messagebox.showinfo(APP_NAME, "That download is already in the queue.", parent=self.app)
            self.queue.append(item)
            self._queue_ui()
            return
        self._begin_job(picks, self.env, self.dest, dict(self.sources[self.cur]), False, [])

    def _queue_ui(self):
        """Show how many downloads are waiting and relabel the buttons to say they will queue."""
        n = len(self.queue)
        busy = self.working or bool(self.paused)
        self.dl_sel.configure(text="＋  Queue selected" if busy else "⬇  Download selected")
        self.dl_all.configure(text="Queue all" if busy else "Download all")
        for w in self.q_rows.winfo_children():
            w.destroy()
        if not n:
            self.q_panel.pack_forget()
            return
        self.q_title.configure(text=f"Queue  ·  {n} waiting")
        for item in self.queue:
            row = ctk.CTkFrame(self.q_rows, fg_color="transparent")
            row.pack(fill="x")
            x = button(row, "✕", lambda it=item: self.cancel_queued(it), "flat", 28)
            x.configure(height=CTL_H_SM)
            x.pack(side="right")
            names = [p[0].rsplit("/", 1)[-1] or "everything" for p in item["picks"]]
            what = ", ".join(names[:2]) + (f" +{len(names) - 2} more" if len(names) > 2 else "")
            d = item["dest"]
            ctk.CTkLabel(row, text=f"{item['src'].get('name', '?')}  ·  {what}  →  {d if len(d) < 30 else '…' + d[-28:]}",
                         anchor="w", font=F(12), text_color=TEXT).pack(side="left", fill="x", expand=True, padx=(6, 0))
        if not self.q_panel.winfo_ismapped():
            self.q_panel.pack(fill="x", padx=PAD, pady=(0, 12), after=self.q_bar)

    def cancel_queued(self, item):
        """Remove one waiting download from the queue (the running one is cancelled with Cancel)."""
        if item in self.queue:
            self.queue.remove(item)
        self._queue_ui()

    def clear_queue(self):
        self.queue.clear()
        self._queue_ui()

    def _start_next(self):
        """Start the next queued download once nothing is running or paused."""
        if self.working or self.paused or not self.queue:
            return
        item = self.queue.pop(0)
        self._queue_ui()
        try:
            self._begin_job([tuple(x) for x in item["picks"]], DavClient(item["src"]), item["dest"], item["src"], False, [])
        except Exception as e:
            ui(self.prog.idle, f"Skipped a queued download: {e}")
            self.after(0, self._start_next)

    def _begin_job(self, picks, env, dest, src, resuming, files):
        self.working, self.cancelled = True, False
        self.job = Cancel()
        self.paused = None
        self._plan = {"src": src, "dest": dest, "picks": [list(p) for p in picks], "files": list(files)}
        self._queue_ui()
        self.prog.begin("Resuming the download…" if resuming else "Checking the files on the sender…")
        threading.Thread(target=self._run, args=(picks, env, dest, src, resuming), daemon=True).start()

    def _run(self, picks, env, dest, src, resuming=False):
        job = self.job
        files, missing = {}, []
        t0, done_bytes, total = time.time(), 0, 0
        what = [p or "(everything)" for p, _, _ in picks][:8]

        def log(status):
            HIST.add("received", {"src": src["name"], "host": src["host"], "items": what, "files": len(files),
                                  "bytes": done_bytes, "size": total, "secs": round(time.time() - t0, 1),
                                  "dest": dest, "status": status})
        try:
            # 1) ask the sender again what exists *now*: the tree on screen may be out of date because files
            #    were moved / renamed / deleted. Anything gone is skipped instead of hanging the download.
            parents = {}
            for path, isdir, size in picks:
                if self.cancelled:
                    raise Cancelled()
                if isdir:
                    ok, data, nf = self._ls(env, path, recursive=True, files_only=True, cancel=job)
                    if not ok:
                        if nf:
                            missing.append(path or "(everything)")
                            continue
                        raise RuntimeError(data[-200:])
                    for e in data:
                        files[f"{path}/{e['Path']}" if path else e["Path"]] = (e["Size"], e["ModTime"])
                else:
                    par, _, name = path.rpartition("/")
                    if par not in parents:
                        ok, data, nf = self._ls(env, par, files_only=True, cancel=job)
                        if not ok and not nf:
                            raise RuntimeError(data[-200:])
                        parents[par] = {e["Name"]: (e["Size"], e["ModTime"]) for e in data} if ok else {}
                    if name in parents[par]:
                        files[path] = parents[par][name]
                    else:
                        missing.append(path)
            if self.cancelled:
                raise Cancelled()
            self._plan["files"] = list(files)
            if not files:
                if missing:
                    ui(self._done, "Those files were moved or deleted on the sender — the list was refreshed.", False)
                    ui(self._after_missing)
                else:
                    ui(self._done, "Nothing to download.", False)
                return

            # 2) copy
            total = sum(size for size, _ in files.values())
            os.makedirs(dest, exist_ok=True)
            ui(self.prog.begin, f"Downloading {len(files)} file(s)" + (f"  ({len(missing)} skipped: moved or deleted)" if missing else ""))

            def stats(done, all_bytes, speed, eta, count, names):
                nonlocal done_bytes
                done_bytes = done
                ui(self.prog.update_stats, done, all_bytes, speed, eta, f"{count} of {len(files)} files   ·   {names}")

            done_bytes, errs, gone = env.download(files, dest, job, stats)
            if job.interrupted and not gone:                 # link went down: keep the partial files for Resume
                log("interrupted")
                ui(self._paused, "Connection lost — download paused. Press Resume when the sender is reachable.")
            elif not errs:
                done_bytes = total
                log("complete")
                note = f"   ({len(missing)} item(s) skipped: moved or deleted on the sender)" if missing else ""
                ui(self._done, f"Done ✔  saved to {dest}{note}", True)
                if missing:
                    ui(self._after_missing)
            else:
                log("failed")
                if gone:
                    ui(self._done, "Some files were moved or deleted on the sender while downloading — list refreshed.", False)
                    ui(self._after_missing)
                else:
                    ui(self._done, "Failed: " + errs[-1], False)
        except Cancelled:
            if job.keep:                                     # Pause (or quitting): partial files are kept
                log("interrupted")
                ui(self._paused, "Download paused. Press Resume to continue where it stopped.")
            else:
                log("cancelled")
                ui(self._done, "Cancelled", False)
        except Exception as e:
            if resuming and not self.cancelled:              # sender still unreachable: stay resumable
                ui(self._paused, f"Can't reach the sender yet ({str(e)[:100] or type(e).__name__}). "
                                 "Check the connection, then press Resume.")
                return
            log("cancelled" if self.cancelled else "failed")
            ui(self._done, "Cancelled" if self.cancelled else f"Failed: {e}", False)

    def _after_missing(self):
        if self.cur is not None:
            self._auto_refresh(self._watch_gen, self.cur, True)

    # ---- pause / resume (partial files stay next to the destination and are continued with HTTP Range)
    PAUSE_FILE = "paused-download.json"

    def _save_paused(self):
        try:
            save_json(self.PAUSE_FILE, self._plan)
        except Exception:
            pass

    def _clear_paused(self):
        self.paused = self._plan = None
        try:
            os.remove(os.path.join(config_dir(), self.PAUSE_FILE))
        except OSError:
            pass

    def _restore_paused(self):
        """A download paused (or interrupted) before the app was closed can still be resumed."""
        p = load_json(self.PAUSE_FILE, None)
        if not (isinstance(p, dict) and isinstance(p.get("src"), dict) and isinstance(p.get("picks"), list)
                and p.get("dest") and p["picks"]):
            return
        self.paused = self._plan = p
        self._queue_ui()
        n = len(p.get("files") or [])
        self.prog.paused(f"Paused download{f' ({n} file(s))' if n else ''} to {p['dest']} — press Resume to continue")

    def _paused(self, msg):
        self.working = False
        self.job = None
        self.paused = self._plan
        self._save_paused()
        self.prog.paused(msg)
        self._queue_ui()

    def toggle_pause(self):
        if self.working and self.job and not self.cancelled:
            self.prog.pausing()
            self.job.set(keep=True)
        elif self.paused and not self.working:
            self.resume()

    def resume(self):
        p = self.paused
        if not p:
            return
        # Use the sender's current details if it was edited meanwhile (its IP or PIN may have changed).
        saved = p["src"]
        same = [s for s in self.sources if s.get("name") == saved.get("name")]
        src = dict(next((s for s in same if s.get("host") == saved.get("host")), same[0] if same else saved))
        try:
            picks = [tuple(x) for x in p["picks"]]
            self._begin_job(picks, DavClient(src), p["dest"], src, True, p.get("files") or [])
        except Exception as e:
            self.paused = p
            messagebox.showerror(APP_NAME, f"Can't resume this download: {e}", parent=self.app)

    def _done(self, msg, ok):
        self.working = False
        self.job = None
        self._clear_paused()
        self.prog.idle(msg, "done" if ok else "cancelled" if msg == "Cancelled"
                       else "failed" if msg.startswith("Failed") else "warn")
        if ok:
            self.app.notify("Download complete")
        self._queue_ui()
        self._start_next()

    def cancel(self):
        if self.paused and not self.working:
            if messagebox.askyesno(APP_NAME, "Cancel the paused download and delete its partial files?"):
                p = self.paused
                try:
                    discard_partials(p.get("files") or [], p["dest"])
                except Exception:
                    pass
                HIST.add("received", {"src": p["src"].get("name", ""), "host": p["src"].get("host", ""),
                                      "items": [x[0] or "(everything)" for x in p["picks"]][:8],
                                      "files": len(p.get("files") or []), "bytes": 0, "size": 0, "secs": 0,
                                      "dest": p["dest"], "status": "cancelled"})
                self._done("Cancelled", False)
            return
        if not self.working:
            return
        if messagebox.askyesno(APP_NAME, "Cancel the download?"):
            self.cancelled = True
            if self.job:
                self.job.set()

    def busy(self):
        return self.working or bool(self.queue)

    def shutdown(self):
        self._watch_gen += 1
        self.queue.clear()
        if self.job and self._plan and not self.cancelled:   # quitting mid-download: keep it resumable
            self._save_paused()
            self.job.set(keep=True)
        else:
            self.cancelled = True
            if self.job:
                self.job.set()
