"""Test double used by netsetup checks to avoid starting the real rclone-backed share. Never ship it."""
import json, os, socket, tempfile, threading, time
from pathlib import Path

APP_NAME, AUTH_USER, DEFAULT_PORT, PORT_SPAN, NOWIN = "Handova", "handova", 8765, 16, 0
SCAN_PORTS = list(range(DEFAULT_PORT, DEFAULT_PORT + PORT_SPAN))
KIND_LABEL = {}
_CFG = Path(os.environ.get("HANDOVA_TEST_CFG") or tempfile.mkdtemp(prefix="handova-cfg-"))
_FW = set()
STATE = {"public_ip": "203.0.113.7", "tailscale": None, "fw_supported": True, "fw_add_ok": True}


def config_dir():
    _CFG.mkdir(parents=True, exist_ok=True)
    return _CFG


def load_json(name, default):
    try:
        return json.loads((config_dir() / name).read_text("utf-8"))
    except Exception:
        return default


def save_json(name, data):
    (config_dir() / name).write_text(json.dumps(data), "utf-8")


def human(n):
    n = float(n or 0)
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} TB"


def fmt_eta(s):
    return f"{int(s)}s"


def dir_size(p):
    return sum(f.stat().st_size for f in Path(p).rglob("*") if f.is_file())


def local_ips():
    return ["192.168.1.20  (Wi-Fi / same router)", "100.99.1.2  (Tailscale)"]


def network_interfaces():
    return []


def public_ip():
    return STATE["public_ip"]


def tailscale_status():
    return STATE["tailscale"]


def tailscale_name_map():
    return {}


def port_open(host, port, timeout=0.5):
    try:
        socket.create_connection((host, port), timeout).close()
        return True
    except OSError:
        return False


def fw_supported():
    return STATE["fw_supported"]


def fw_exists(port):
    return port in _FW


def fw_add(port):
    if STATE["fw_add_ok"]:
        _FW.add(port)
    return STATE["fw_add_ok"]


def fw_remove(port):
    _FW.discard(port)
    return True


def fw_rule_ports():
    return set(_FW)


def find_rclone(custom=None):
    if custom and os.path.isfile(custom):
        return custom
    return None


def rclone_version(p):
    return "rclone v1.99.0" if p and os.path.isfile(p) else None


def rclone_source(p=None):
    return "test"


def find_senders(ip):
    return []


def scan_nearby(*a, **k):
    return []


def make_payload(host, port, pin, name=""):
    return f"handova://{host}:{port}?pin={pin}&name={name}"


def parse_payload(t):
    return None


def cli():
    pass


class History:
    def __init__(self): self.rows = []
    def add(self, kind, row): self.rows.append((kind, row))
    def flush(self): pass
    def __getattr__(self, n): return lambda *a, **k: []


class UPnPPortMapping:
    def __init__(self, port, name): self.port, self.opened = port, False
    def open(self): raise RuntimeError("legacy UPnP unavailable in tests")
    def close(self): return True


class _Proxy:
    total_speed, total_bytes, blocked = 0.0, 0, set()
    def snapshot(self): return []
    def block(self, ip): self.blocked.add(ip)
    def unblock(self, ip): self.blocked.discard(ip)


class Share:
    def __init__(self, items, port, pin, on_event=None, rclone=None, on_transfer=None, name=""):
        self.port, self.pin, self.log, self.watcher, self.proxy = port, pin, [], None, _Proxy()
        self._srv, self._alive = None, False

    def start(self):
        s = socket.socket()
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", self.port))
        s.listen(5)
        self._srv, self._alive = s, True
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while self._alive:
            try:
                c, _ = self._srv.accept()
                c.close()
            except OSError:
                break

    def alive(self): return self._alive
    def stop(self):
        self._alive = False
        try: self._srv.close()
        except Exception: pass


def source_url(s): return f"{s.get('scheme') or 'http'}://{s['host']}:{s['port']}"
def source_addr(s): return f"{s['host']}:{s['port']}"
def http_conn(s, timeout):
    import http.client
    return http.client.HTTPConnection(s["host"], int(s["port"]), timeout=timeout)
