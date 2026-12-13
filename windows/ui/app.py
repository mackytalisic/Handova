"""The main window: navigation between pages, the system tray, and close/quit behaviour."""
from PIL import ImageDraw

from . import state
from .common import *
from .dialogs import CloseDialog, DufsMissingDialog, SettingsDialog
from .pages.history import HistoryPage
from .pages.receiver import ReceiverPage
from .pages.sender import SenderPage
from .state import HIST

# ---------------------------------------------------------------- app
_INSTANCE_LOCK = None


def acquire_single_instance():
    """Hold a per-user OS file lock for the lifetime of the GUI process."""
    global _INSTANCE_LOCK
    lock_path = os.path.join(config_dir(), "gui-instance.lock")
    lock_file = open(lock_path, "a+b")
    try:
        if os.name == "nt":
            import msvcrt
            lock_file.seek(0, os.SEEK_END)
            if lock_file.tell() == 0:
                lock_file.write(b"\0")
                lock_file.flush()
            lock_file.seek(0)
            msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (ImportError, OSError):
        lock_file.close()
        return False
    _INSTANCE_LOCK = lock_file
    return True


# ---------------------------------------------------------------- sidebar icons
def nav_icon(name, color, size=18):
    """A small line icon drawn with PIL, so every sidebar item shares one size, weight and baseline."""
    k = 8                                              # draw large, then let CTkImage scale it down
    img = Image.new("RGBA", (24 * k, 24 * k), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    def line(*pts, w=2):
        xy = [(x * k, y * k) for x, y in pts]
        d.line(xy, fill=color, width=w * k, joint="curve")
        for x, y in (xy[0], xy[-1]):                   # round caps
            r = w * k / 2
            d.ellipse((x - r, y - r, x + r, y + r), fill=color)

    def ring(box, w=2):
        d.ellipse([v * k for v in box], outline=color, width=w * k)

    if name in ("send", "recv"):
        line((4, 15), (4, 20), (20, 20), (20, 15))     # tray
        line((12, 4), (12, 15))
        tip = 4 if name == "send" else 15
        arm = 9 if name == "send" else 10
        line((7, arm), (12, tip), (17, arm))
    elif name == "hist":
        ring((3, 3, 21, 21))
        line((12, 7), (12, 12), (16, 14))
    else:                                              # settings: two sliders
        line((4, 8), (20, 8))
        line((4, 16), (20, 16))
        for cx, cy in ((15, 8), (9, 16)):
            d.ellipse([(cx - 3) * k, (cy - 3) * k, (cx + 3) * k, (cy + 3) * k], fill=SIDE, outline=color,
                      width=2 * k)
    return ctk.CTkImage(img, size=(size, size))


class App(ctk.CTk):
    def __init__(self):
        # Avoid CustomTkinter's delayed Windows title-bar redraw during startup.
        self._deactivate_windows_window_header_manipulation = True
        super().__init__(fg_color=BG)
        self._shutting_down = False
        self.withdraw()
        dark_titlebar(self)
        self._startup_alpha = os.name == "nt"
        if self._startup_alpha:
            try:
                self.attributes("-alpha", 0.0)
            except Exception:
                self._startup_alpha = False
        self.title(f"{APP_NAME} v{APP_VERSION}")
        self._app_icon = ImageTk.PhotoImage(brand_image(64))
        self.iconphoto(True, self._app_icon)
        if os.name == "nt":
            try:
                self.iconbitmap(app_asset("pas_send.ico"))
            except Exception:
                pass
        self.geometry("1180x800")
        self.minsize(1040, 720)
        self._build_loading_screen()
        self.after(120, self._show_loading_screen)

    def _build_loading_screen(self):
        self._loading = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        self._loading.place(relx=0, rely=0, relwidth=1, relheight=1)
        center = ctk.CTkFrame(self._loading, fg_color="transparent")
        center.place(relx=0.5, rely=0.5, anchor="center")
        logo = ctk.CTkImage(brand_image(96), size=(48, 48))
        ctk.CTkLabel(center, image=logo, text="").pack(pady=(0, 14))
        ctk.CTkLabel(center, text=APP_NAME, font=F(24, True), text_color=TEXT).pack()
        ctk.CTkLabel(center, text="Getting things ready…", font=F(13), text_color=MUTED).pack(pady=(6, 18))
        self._loading_progress = ctk.CTkProgressBar(center, width=220, height=5, mode="indeterminate")
        self._loading_progress.pack()

    def _show_loading_screen(self):
        try:
            self.deiconify()
            if self._startup_alpha:
                self.attributes("-alpha", 1.0)
            self._loading_progress.start()
            # Let the loading animation become visible before startup work begins.
            self.after(100, self._initialize_shell)
        except Exception:
            self._initialize_shell()

    def _initialize_shell(self):
        self.settings = load_json("settings.json", {})
        self._fw_removing = set()
        self.tray = None
        style_tree(self)

        side = ctk.CTkFrame(self, fg_color=SIDE, corner_radius=0, width=200)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        ctk.CTkFrame(self, fg_color=LINE, corner_radius=0, width=1).pack(side="left", fill="y")
        logo = ctk.CTkImage(brand_image(96), size=(34, 34))
        head = ctk.CTkFrame(side, fg_color="transparent")
        head.pack(fill="x", padx=PAD, pady=(22, 24))
        ctk.CTkLabel(head, image=logo, text="").pack(side="left")
        ctk.CTkLabel(head, text=APP_NAME, font=F(18, True)).pack(side="left", padx=(10, 6))
        ctk.CTkLabel(head, text=f"v{APP_VERSION}", font=F(11), text_color=MUTED).pack(side="left", pady=(5, 0))

        def nav_button(key, text, cmd):
            icons = (nav_icon(key, MUTED), nav_icon(key, TEXT))
            b = ctk.CTkButton(side, text=text, image=icons[0], compound="left", anchor="w", height=40,
                              corner_radius=R_CTL, font=F(14), fg_color="transparent", hover_color=HOVER,
                              text_color=MUTED, border_spacing=8, command=cmd)
            b.icons = icons
            return b

        self.nav = {}
        for key, text in (("send", "Send"), ("recv", "Receive"), ("hist", "History")):
            b = nav_button(key, text, lambda k=key: self.show(k))
            b.pack(fill="x", padx=12, pady=2)
            self.nav[key] = b
        nav_button("settings", "Settings", lambda: SettingsDialog(self)).pack(side="bottom", fill="x", padx=12,
                                                                              pady=PAD)

        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.pack(side="right", fill="both", expand=True, padx=24, pady=20)

        # Build the larger pages in separate event-loop turns so the loading
        # animation can keep updating between them, including on slower PCs.
        self.after(25, self._initialize_sender)

    def _initialize_sender(self):
        self.sender = SenderPage(self)
        self.after(25, self._initialize_receiver)

    def _initialize_receiver(self):
        self.receiver = ReceiverPage(self)
        self.after(25, self._initialize_history)

    def _initialize_history(self):
        self.history = HistoryPage(self)
        self.show("send")

        # Let the complete widget tree paint under the loader, then reveal it in
        # one step so startup never exposes partially constructed controls.
        self._loading.lift()
        self.update_idletasks()
        self._loading_progress.stop()
        self._loading.destroy()

        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(100, self.pump)
        self.after(800, self.cleanup_firewall_rules)
        try:                                                  # a public-link helper left running by a crashed session
            from ..core import netsetup
            threading.Thread(target=netsetup.QuickTunnel.reap_orphans, daemon=True).start()
            threading.Thread(target=netsetup.SshTunnel.reap_orphans, daemon=True).start()
        except Exception:
            pass
        if not state.DUFS:
            self.after(500, lambda: DufsMissingDialog(self))

    def show(self, key):
        pages = {"send": self.sender, "recv": self.receiver, "hist": self.history}
        for p in pages.values():
            p.pack_forget()
        pages[key].pack(fill="both", expand=True)
        if key == "hist":
            self.history.refresh()
        for k, b in self.nav.items():
            on = k == key
            b.configure(fg_color=SEL if on else "transparent", text_color=TEXT if on else MUTED, image=b.icons[on])

    def pump(self):
        try:
            while True:
                fn, a = UIQ.get_nowait()
                try:
                    fn(*a)
                except Exception as e:      # never let one bad callback kill the loop
                    print("UI error:", e, file=sys.stderr)
        except queue.Empty:
            pass
        self.after(80, self.pump)

    # ---- dufs location
    def set_dufs(self, path, custom):
        if custom:
            self.settings["dufs_path"] = path
        else:
            self.settings.pop("dufs_path", None)
        save_json("settings.json", self.settings)
        state.DUFS = find_dufs(self.settings.get("dufs_path"))
        return state.DUFS

    def redetect_dufs(self):
        state.DUFS = find_dufs(self.settings.get("dufs_path"))
        return bool(state.DUFS)

    def need_dufs(self):
        if state.DUFS and os.path.isfile(state.DUFS):
            return True
        DufsMissingDialog(self)
        return False

    # ---- firewall helper (shared by sender banner + settings)
    def _tracked_firewall_ports(self):
        ports = self.settings.get("firewall_ports", [])
        try:
            return {int(p) for p in ports if 1 <= int(p) <= 65535}
        except (TypeError, ValueError):
            return set()

    def _record_firewall_port(self, port, allowed):
        ports = self._tracked_firewall_ports()
        if allowed:
            ports.add(int(port))
        else:
            ports.discard(int(port))
        self.settings["firewall_ports"] = sorted(ports)
        try:
            save_json("settings.json", self.settings)
        except OSError:
            pass

    def _firewall_port_in_use(self, port):
        return any(c.port == int(port) and (c.starting or c.live is not None)
                   for c in getattr(getattr(self, "sender", None), "cfgs", ()))

    def release_firewall_port(self, port, force=False):
        port = int(port)
        if (not fw_supported() or port not in self._tracked_firewall_ports() or port in self._fw_removing
                or (not force and self._firewall_port_in_use(port))):
            return
        self._fw_removing.add(port)
        self.fw_action(port, False, done=lambda p=port: self._fw_removing.discard(p), automatic=True)

    def cleanup_firewall_rules(self, force=False):
        if not fw_supported():
            return
        tracked = self._tracked_firewall_ports()
        if force:
            # The process may exit before its UI queue drains, so launch removals
            # directly; keep the saved list until a later launch confirms cleanup.
            def remove_before_exit():
                for port in sorted(tracked):
                    try:
                        fw_remove(port)
                    except Exception:
                        pass
            threading.Thread(target=remove_before_exit, daemon=True).start()
            return

        def discover_and_queue():
            ports = tracked | fw_rule_ports()
            ui(self._queue_firewall_cleanup, ports)
        threading.Thread(target=discover_and_queue, daemon=True).start()

    def _queue_firewall_cleanup(self, ports):
        for port in sorted(ports):
            # Adopt existing Handova-PORT rules so earlier sessions are
            # cleaned up too and any failed removal remains scheduled for retry.
            self._record_firewall_port(port, True)
            self.release_firewall_port(port)

    def fw_action(self, port, add, done=None, automatic=False):
        port = int(port)
        def work():
            ok = fw_exists(port) == add
            if not ok:
                requested = (fw_add if add else fw_remove)(port)
                if requested:
                    for _ in range(25):
                        if fw_exists(port) == add:
                            ok = True
                            break
                        time.sleep(1)
            ui(self._fw_action_done, port, add, ok, done, automatic)

        threading.Thread(target=work, daemon=True).start()

    def _fw_action_done(self, port, add, ok, done, automatic):
        if ok:
            self._record_firewall_port(port, add)
        elif not automatic:
            messagebox.showinfo(APP_NAME, "Firewall change wasn't confirmed. Nothing was recorded as complete.")
        if done:
            done()

    # ---- tray / background
    def _ensure_tray(self):
        if self.tray is not None:
            return self.tray
        try:
            import pystray
            menu = pystray.Menu(
                pystray.MenuItem(f"Open {APP_NAME}", lambda: ui(self.restore), default=True),
                pystray.MenuItem("Stop sharing", lambda: ui(self.sender.stop_all, True), visible=lambda i: self.sender.busy()),
                pystray.MenuItem("Quit", lambda: ui(self.quit_app)))
            self.tray = pystray.Icon(APP_NAME, brand_image(64), APP_NAME, menu)
            self.tray.run_detached()
        except Exception:
            self.tray = False
        return self.tray

    def tray_title(self, text):
        if self.tray:
            try:
                self.tray.title = f"{APP_NAME} — {text}"
            except Exception:
                pass

    def notify(self, text):
        if self.tray and not self.winfo_viewable():
            try:
                self.tray.notify(text, APP_NAME)
            except Exception:
                pass

    def hide_to_tray(self):
        if self._ensure_tray():
            self.withdraw()
            self.tray_title("Sharing" if self.sender.busy() else "Idle")
            try:
                self.tray.notify("Still running in the background. Click the tray icon to reopen.", APP_NAME)
            except Exception:
                pass
        else:
            self.iconify()

    def restore(self):
        self.deiconify()
        self.lift()
        self.focus_force()

    def on_close(self):
        def close_children(parent):
            # Nested dialogs are Tk children of their owner, not direct children of App.
            # Close deepest first and suppress focus/grab restoration while shutting down.
            try:
                children = list(parent.winfo_children())
            except Exception:
                return
            for child in children:
                close_children(child)
                try:
                    if isinstance(child, Dialog):
                        child.destroy(restore_owner=False)
                    elif isinstance(child, ctk.CTkToplevel):
                        child.grab_release()
                        child.destroy()
                except Exception:
                    pass

        close_children(self)
        try:                                                 # last-resort: never let a stray grab block closing
            self.grab_release()
        except Exception:
            pass
        busy = self.sender.busy() or self.receiver.busy()
        act = self.settings.get("close_action", "ask")
        if act == "ask":
            CloseDialog(self, busy, self._choice)
        else:
            self._choice(act, False)

    def _choice(self, choice, remember):
        if remember:
            self.settings["close_action"] = choice
            save_json("settings.json", self.settings)
        if choice == "tray":
            self.hide_to_tray()
        else:
            self.quit_app()

    def quit_app(self):
        if (self.sender.busy() or self.receiver.busy()) and not messagebox.askyesno(
                APP_NAME, "A share or download is active. Quit anyway?"):
            return
        self._shutting_down = True
        self.sender.shutdown()
        self.receiver.shutdown()
        self.cleanup_firewall_rules(force=True)
        HIST.flush()
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        # Last-resort safety net: sender.shutdown() already asked every running share's public link to
        # stop, but if one was still mid-start (downloading cloudflared, waiting for its URL...) when the
        # window closed, reap it here too instead of leaving cloudflared.exe / the ssh tunnel running
        # after PasSend itself has exited. The same goes for any dufs a share did not get to stop.
        try:
            from ..core import netsetup, transfer
            transfer.stop_child_processes()
            netsetup.QuickTunnel.reap_orphans()
            netsetup.SshTunnel.reap_orphans()
        except Exception:
            pass
        self.destroy()


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "serve":
        cli()
    else:
        if not acquire_single_instance():
            if os.name == "nt":
                import ctypes
                ctypes.windll.user32.MessageBoxW(None, f"{APP_NAME} is already running.", APP_NAME, 0x40)
            else:
                print(f"{APP_NAME} is already running.")
            return
        App().mainloop()
