"""
Handova core (no GUI, standard library only).

* Share        : rclone `serve webdav` (localhost) + a tracking reverse proxy in front of it
                 (one Share = one port + one PIN + its own files; run as many as you like)
* ShareWatcher : notices files added / moved / deleted / changed inside a share and tells receivers
                 instantly (long-poll endpoint /__fb__/changes) so their file list refreshes itself
* ShareProxy   : PIN check, brute-force lock, per-client stats (who / what / speed / progress),
                 block list, and a simple HTML file browser for phones (Android / iOS browsers)
* helpers      : rclone discovery, Tailscale, firewall rules, QR payloads, settings

Can run on its own (Termux / Linux / macOS / Windows):
    python fb_core.py serve /path/one /path/two --port 8765 --pin 123456
"""
import base64
import glob
import hmac
import html
import http.client
import itertools
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse

APP_NAME = "Handova"
CONFIG_DIR_NAME = "FileBridge"  # Preserve the existing per-user settings directory.
DEFAULT_PORT = 8765
PORT_SPAN = 16                                   # "Nearby" looks for senders on DEFAULT_PORT .. +15
SCAN_PORTS = range(DEFAULT_PORT, DEFAULT_PORT + PORT_SPAN)
AUTH_USER = "fb"
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
IS_WIN = os.name == "nt"


# ------------------------------------------------------------------ misc helpers
def find_rclone(custom=None):
    """Order: user-chosen path > bundled/next to app > PATH > WinGet folders."""
    exe = "rclone.exe" if IS_WIN else "rclone"
    if custom and os.path.isfile(custom):
        return custom
    here = os.path.dirname(os.path.abspath(sys.argv[0]))
    for base in (getattr(sys, "_MEIPASS", None), here):
        if base and os.path.isfile(os.path.join(base, exe)):
            return os.path.join(base, exe)
    p = shutil.which("rclone")
    if p:
        return p
    local = os.environ.get("LOCALAPPDATA", "")
    if local:
        cands = [os.path.join(local, "Microsoft", "WinGet", "Links", "rclone.exe")]
        cands += glob.glob(os.path.join(local, "Microsoft", "WinGet", "Packages",
                                        "Rclone.Rclone*", "**", "rclone.exe"), recursive=True)
        for c in cands:
            if os.path.isfile(c):
                return c
    return None


def rclone_version(path, timeout=10):
    try:
        r = subprocess.run([path, "version"], capture_output=True, text=True, timeout=timeout, creationflags=NOWIN)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.splitlines()[0].strip()
    except Exception:
        pass
    return None


def rclone_source(path, custom=None):
    if not path:
        return "not found"
    norm = lambda p: os.path.normcase(os.path.abspath(p))
    if custom and norm(path) == norm(custom):
        return "custom location (Settings)"
    mp = getattr(sys, "_MEIPASS", None)
    if mp and norm(path).startswith(norm(mp)):
        return "bundled inside this app"
    if norm(os.path.dirname(path)) == norm(os.path.dirname(sys.argv[0])):
        return "next to the app"
    return "installed on this PC"


def ascii_label(s):
    return (s or "").encode("ascii", "ignore").decode().replace("\r", " ").replace("\n", " ").strip()


def human(n):
    n = float(n or 0)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024


def fmt_eta(s):
    if s is None or s < 0:
        return "--"
    s = int(s)
    h, r = divmod(s, 3600)
    m, s = divmod(r, 60)
    return f"{h}h {m:02d}m" if h else (f"{m}m {s:02d}s" if m else f"{s}s")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def port_open(host, port, timeout=1.0):
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def config_dir():
    d = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), CONFIG_DIR_NAME)
    os.makedirs(d, exist_ok=True)
    return d


def load_json(name, default):
    try:
        with open(os.path.join(config_dir(), name), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(name, data):
    with open(os.path.join(config_dir(), name), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def dir_size(path):
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def glob_escape(s):
    for ch in "\\*?[]{}":
        s = s.replace(ch, "\\" + ch)
    return s


# ------------------------------------------------------------------ network / tailscale
def tailscale_cli():
    ts = shutil.which("tailscale")
    if ts:
        return ts
    for c in (r"C:\Program Files\Tailscale\tailscale.exe", r"C:\Program Files (x86)\Tailscale\tailscale.exe",
              "/Applications/Tailscale.app/Contents/MacOS/Tailscale"):
        if os.path.isfile(c):
            return c
    return None


def tailscale_status():
    """{'self': {name, ip}, 'peers': [{name, ip, online, os}]} or None if Tailscale CLI is unavailable."""
    cli = tailscale_cli()
    if not cli:
        return None
    try:
        r = subprocess.run([cli, "status", "--json"], capture_output=True, text=True, timeout=8,
                           creationflags=NOWIN)
        d = json.loads(r.stdout)
    except Exception:
        return None

    def v4(ips):
        for i in ips or []:
            if "." in i:
                return i
        return None

    me = d.get("Self") or {}
    out = {"self": {"name": me.get("HostName", ""), "ip": v4(me.get("TailscaleIPs"))}, "peers": []}
    for p in (d.get("Peer") or {}).values():
        ip = v4(p.get("TailscaleIPs"))
        if ip:
            out["peers"].append({"name": p.get("HostName") or (p.get("DNSName") or "").split(".")[0],
                                 "ip": ip, "online": bool(p.get("Online")), "os": p.get("OS", "")})
    return out


def tailscale_name_map():
    st = tailscale_status()
    if not st:
        return {}
    m = {p["ip"]: p["name"] for p in st["peers"]}
    if st["self"]["ip"]:
        m[st["self"]["ip"]] = st["self"]["name"] + " (this PC)"
    return m


KIND_LABEL = {"tailscale": "Tailscale", "wifi": "Wi-Fi / same router", "lan": "LAN cable", "hotspot": "Hotspot",
              "bluetooth": "Bluetooth PAN", "virtual": "Virtual adapter", "other": "Network"}
KIND_ORDER = ["tailscale", "wifi", "lan", "hotspot", "bluetooth", "other", "virtual"]


def _classify(name, ip):
    n = (name or "").lower()
    try:
        o2 = int(ip.split(".")[1])
    except (IndexError, ValueError):
        o2 = 0
    if "tailscale" in n or (ip.startswith("100.") and 64 <= o2 <= 127):
        return "tailscale"
    if "bluetooth" in n:
        return "bluetooth"
    if ip.startswith(("192.168.137.", "172.20.10.", "192.168.43.")):      # Windows / iPhone / Android hotspot
        return "hotspot"
    if any(k in n for k in ("vethernet", "vmware", "virtualbox", "vbox", "docker", "wsl", "hyper-v", "veth",
                            "br-", "virbr", "zerotier", "utun", "loopback", "tun", "tap")):
        return "virtual"
    if any(k in n for k in ("wi-fi", "wifi", "wlan", "wireless", "wlp")) or n.startswith("wl"):
        return "wifi"
    if "ethernet" in n or n.startswith(("eth", "en")):
        return "lan"
    return "other"


def network_interfaces():
    """[{ip, name, mask, kind}] for every usable IPv4 adapter, best first."""
    out, seen = [], set()

    def add(ip, name, mask, kind=None):
        if ip and ip not in seen and not ip.startswith(("127.", "169.254.", "0.")):
            seen.add(ip)
            out.append({"ip": ip, "name": name, "mask": mask or "255.255.255.0", "kind": kind or _classify(name, ip)})

    try:
        import psutil
        stats = psutil.net_if_stats()
        for name, addrs in psutil.net_if_addrs().items():
            st = stats.get(name)
            if st is not None and not st.isup:
                continue
            for a in addrs:
                if a.family == socket.AF_INET:
                    add(a.address, name, a.netmask)
    except ImportError:
        pass
    if not out:                                           # fallback without psutil
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
                add(info[4][0], "network", None)
        except Exception:
            pass
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            add(s.getsockname()[0], "network", None)
            s.close()
        except Exception:
            pass
    st = tailscale_status()
    if st and st["self"]["ip"]:
        add(st["self"]["ip"], "Tailscale", "255.192.0.0", "tailscale")
    out.sort(key=lambda d: KIND_ORDER.index(d["kind"]))
    return out


def local_ips():
    ifs = network_interfaces()
    per_kind = {}
    for d in ifs:
        per_kind[d["kind"]] = per_kind.get(d["kind"], 0) + 1
    res = []
    for d in ifs:
        label = KIND_LABEL[d["kind"]]
        if per_kind[d["kind"]] > 1:
            label += f" · {d['name']}"
        res.append(f"{d['ip']}  ({label})")
    return res or ["127.0.0.1  (local)"]


def probe_filebridge(ip, port, timeout=0.5):
    """Returns (hostname, share_name) if a Handova sender listens on ip:port, else None."""
    if not port_open(ip, port, timeout):
        return None
    try:
        conn = http.client.HTTPConnection(ip, port, timeout=2)
        conn.request("GET", "/")
        resp = conn.getresponse()
        resp.read()
        host = resp.getheader("X-FileBridge")
        share = resp.getheader("X-FileBridge-Share") or ""
        conn.close()
        if host is not None:
            return host or ip, share
    except Exception:
        pass
    return None


def find_senders(host, ports=SCAN_PORTS, timeout=1.5):
    """All Handova shares on one host -> [(port, label)]."""
    from concurrent.futures import ThreadPoolExecutor
    ports = list(ports)
    with ThreadPoolExecutor(max_workers=len(ports)) as ex:
        res = list(ex.map(lambda p: probe_filebridge(host, p, timeout), ports))
    return [(p, (r[1] or r[0])) for p, r in zip(ports, res) if r]


def scan_nearby(ports=SCAN_PORTS, include_self=False, progress=None, timeout=0.5):
    """Find Handova shares on the local subnets (Wi-Fi, LAN, hotspot, Bluetooth PAN)."""
    import ipaddress
    from concurrent.futures import ThreadPoolExecutor
    ports = list(ports)
    ifs = network_interfaces()
    own = {d["ip"] for d in ifs}
    jobs, nets = [], set()
    for d in ifs:
        if d["kind"] in ("tailscale", "virtual"):
            continue
        try:
            net = ipaddress.ip_network(f"{d['ip']}/{d['mask']}", strict=False)
            if net.num_addresses > 256:
                net = ipaddress.ip_network(f"{d['ip']}/24", strict=False)
        except ValueError:
            continue
        if str(net) in nets:
            continue
        nets.add(str(net))
        for h in net.hosts():
            ip = str(h)
            if include_self or ip not in own:
                jobs += [(ip, port, d["kind"]) for port in ports]
    done, lock = [0], threading.Lock()

    def probe(job):
        ip, port, kind = job
        found = None
        r = probe_filebridge(ip, port, timeout)
        if r:
            host, share = r
            found = {"ip": ip, "port": port, "name": host + (f" \u00b7 {share}" if share else ""), "kind": kind}
        with lock:
            done[0] += 1
            n = done[0]
        if progress and n % 32 == 0:
            progress(n, len(jobs))
        return found

    with ThreadPoolExecutor(max_workers=256) as ex:
        res = [r for r in ex.map(probe, jobs) if r]
    seen, out = set(), []
    for r in sorted(res, key=lambda r: (r["ip"], r["port"])):
        if (r["ip"], r["port"]) not in seen:
            seen.add((r["ip"], r["port"]))
            out.append(r)
    return out


def public_ip():
    try:
        with urllib.request.urlopen("https://api.ipify.org", timeout=6) as r:
            return r.read().decode().strip()
    except Exception:
        return None


# ------------------------------------------------------------------ firewall (Windows)
def fw_rule_name(port):
    return f"FileBridge-{port}"


def fw_supported():
    return IS_WIN


def fw_exists(port):
    if not IS_WIN:
        return True
    try:
        r = subprocess.run(["netsh", "advfirewall", "firewall", "show", "rule", f"name={fw_rule_name(port)}"],
                           capture_output=True, text=True, creationflags=NOWIN, timeout=15)
        output = (r.stdout + r.stderr).lower()
        return r.returncode == 0 and "no rules match" not in output
    except Exception:
        return True


def fw_rule_ports():
    """List ports with rules named FileBridge-PORT, including rules from earlier app sessions."""
    if not IS_WIN:
        return set()
    try:
        r = subprocess.run(["netsh", "advfirewall", "firewall", "show", "rule", "name=all"],
                           capture_output=True, text=True, creationflags=NOWIN, timeout=20)
        if r.returncode != 0:
            return set()
        ports = set()
        for line in r.stdout.splitlines():
            key, sep, value = line.partition(":")
            if sep and key.strip().lower() == "rule name":
                match = re.fullmatch(r"FileBridge-(\d+)", value.strip(), re.IGNORECASE)
                if match and 1 <= int(match.group(1)) <= 65535:
                    ports.add(int(match.group(1)))
        return ports
    except Exception:
        return set()


def _is_admin():
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _netsh_admin(params):
    """Run netsh elevated (UAC prompt unless already admin). Returns False if the user declined."""
    import ctypes
    if _is_admin():
        r = subprocess.run("netsh " + params, capture_output=True, creationflags=NOWIN)
        return r.returncode == 0
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", "netsh", params, None, 0)
    return rc > 32


def fw_add(port):
    n = fw_rule_name(port)
    return _netsh_admin(f'advfirewall firewall add rule name="{n}" dir=in action=allow protocol=TCP '
                        f'localport={port} profile=any description="Handova incoming transfers"')


def fw_remove(port):
    return _netsh_admin(f'advfirewall firewall delete rule name="{fw_rule_name(port)}"')


# ------------------------------------------------------------------ QR payloads
def make_payload(host, port, pin, name=""):
    q = f"pin={quote(pin)}" + (f"&name={quote(name)}" if name else "")
    return f"filebridge://{host}:{port}?{q}"


def parse_payload(text):
    """Accepts filebridge://host:port?pin=..&name=..  or  'host[:port] pin'. Returns dict or None."""
    t = (text or "").strip()
    try:
        if t.lower().startswith("filebridge://"):
            u = urlparse(t)
            q = parse_qs(u.query)
            if not u.hostname:
                return None
            return {"host": u.hostname, "port": u.port or DEFAULT_PORT, "pin": q.get("pin", [""])[0],
                    "name": q.get("name", [u.hostname])[0]}
        parts = t.split()
        if len(parts) == 2:
            host, _, port = parts[0].partition(":")
            return {"host": host, "port": int(port) if port.isdigit() else DEFAULT_PORT,
                    "pin": parts[1], "name": host}
    except Exception:
        pass
    return None


# ------------------------------------------------------------------ proxy
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
       "transfer-encoding", "upgrade"}


class _Srv(ThreadingHTTPServer):
    allow_reuse_address = not IS_WIN      # on Windows reuse would let two apps share a port
    daemon_threads = True
    request_queue_size = 128


PAGE_CSS = ("body{margin:0;background:#0e1013;color:#e7eaf0;font:15px system-ui,Segoe UI,sans-serif}"
            "header{padding:18px 16px;background:#12151a;border-bottom:1px solid #262c37;font-weight:600}"
            "header small{display:block;color:#8b94a5;font-weight:400;margin-top:4px;word-break:break-all}"
            "a{display:flex;justify-content:space-between;gap:12px;padding:14px 16px;color:#e7eaf0;"
            "text-decoration:none;border-bottom:1px solid #1b2029}a:active{background:#1e232c}"
            "span.s{color:#8b94a5;white-space:nowrap}span.n{overflow-wrap:anywhere}")


def render_listing(path, rows):
    esc = html.escape
    cur = unquote(path.split("?")[0])
    out = [f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
           f"<title>Handova</title><style>{PAGE_CSS}</style>"
           f"<header>Handova<small>{esc(cur)}</small></header>"]
    if cur.strip("/"):
        parent = cur.rstrip("/").rsplit("/", 1)[0] + "/"
        out.append(f"<a href='{quote(parent)}'><span class=n>⬆ ..</span></a>")
    for href, is_dir, size in sorted(rows, key=lambda r: (not r[1], r[0].lower())):
        name = href.rstrip("/").rsplit("/", 1)[-1]
        link = quote(href if not is_dir else href.rstrip("/") + "/")
        out.append(f"<a href='{link}'{'' if is_dir else ' download'}><span class=n>"
                   f"{'📁' if is_dir else '📄'} {esc(name)}</span><span class=s>{'' if is_dir else human(size)}</span></a>")
    if len(out) == 1 or (len(out) == 2 and cur.strip("/")):
        out.append("<a><span class=n>(empty)</span></a>")
    return "".join(out).encode("utf-8")


class ShareProxy:
    def __init__(self, port, inner, user, pin, on_event=None, on_transfer=None, watcher=None, label=""):
        self.port, self.inner = port, inner
        self.watcher, self.label = watcher, label
        self.expected = "Basic " + base64.b64encode(f"{user}:{pin}".encode()).decode()
        self.on_event = on_event
        self.on_transfer = on_transfer
        self.lock = threading.Lock()
        self.clients = {}
        self.blocked = set()
        self._fails, self._locked = {}, {}
        self.total_bytes, self.total_speed = 0, 0.0
        self._last_total, self._last_tick = 0, time.time()
        self._rid = itertools.count(1)
        self.httpd = None

    # ---- bookkeeping
    def _event(self, kind, ip):
        if self.on_event:
            try:
                self.on_event(kind, ip)
            except Exception:
                pass

    def touch(self, ip):
        new = False
        with self.lock:
            c = self.clients.get(ip)
            if c is None:
                c = self.clients[ip] = {"ip": ip, "first": time.time(), "last": time.time(), "bytes": 0,
                                        "speed": 0.0, "_lb": 0, "active": {}, "files": 0}
                new = True
            c["last"] = time.time()
        if new:
            self._event("connected", ip)

    def auth_failed(self, ip):
        now = time.time()
        with self.lock:
            dq = self._fails.setdefault(ip, deque())
            dq.append(now)
            while dq and now - dq[0] > 60:
                dq.popleft()
            lock = len(dq) >= 8
            if lock:
                self._locked[ip] = now + 300
        self._event("locked" if lock else "auth_failed", ip)

    def is_locked(self, ip):
        return self._locked.get(ip, 0) > time.time()

    def block(self, ip):
        with self.lock:
            self.blocked.add(ip)
        self._event("blocked", ip)

    def unblock(self, ip):
        with self.lock:
            self.blocked.discard(ip)

    def begin(self, ip, name, total):
        rid = next(self._rid)
        with self.lock:
            c = self.clients[ip]
            c["active"][rid] = [name, 0, total]
            c["files"] += 1
        return rid

    def progress(self, ip, rid, n):
        with self.lock:
            c = self.clients[ip]
            c["bytes"] += n
            c["last"] = time.time()
            if rid in c["active"]:
                c["active"][rid][1] += n
            self.total_bytes += n

    def end(self, ip, rid):
        ent = None
        with self.lock:
            c = self.clients.get(ip)
            if c:
                ent = c["active"].pop(rid, None)
                c["last"] = time.time()
        if ent and ent[1] > 0 and self.on_transfer:
            try:
                self.on_transfer(ip, ent[0], ent[1], ent[2])
            except Exception:
                pass

    def tick(self):
        now = time.time()
        dt = max(now - self._last_tick, 0.001)
        self._last_tick = now
        with self.lock:
            for c in self.clients.values():
                c["speed"] = (c["bytes"] - c["_lb"]) / dt
                c["_lb"] = c["bytes"]
            self.total_speed = (self.total_bytes - self._last_total) / dt
            self._last_total = self.total_bytes

    def snapshot(self):
        with self.lock:
            return [{"ip": c["ip"], "first": c["first"], "last": c["last"], "bytes": c["bytes"],
                     "speed": c["speed"], "files": c["files"], "active": [list(v) for v in c["active"].values()],
                     "blocked": c["ip"] in self.blocked} for c in self.clients.values()]

    # ---- server
    def start(self):
        proxy = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *a):
                pass

            def _deny(self, code, msg=""):
                self.send_response(code)
                self.send_header("Content-Length", "0")
                if code == 401:
                    self.send_header("WWW-Authenticate", 'Basic realm="Handova"')
                    self.send_header("X-FileBridge", ascii_label(socket.gethostname()) or "pc")
                    self.send_header("X-FileBridge-Share", ascii_label(proxy.label))
                self.end_headers()

            def handle_any(self):
                ip = self.client_address[0]
                if ip in proxy.blocked:
                    return self._deny(403)
                if proxy.is_locked(ip):
                    return self._deny(429)
                auth = self.headers.get("Authorization", "")
                if not auth:
                    return self._deny(401)
                if not hmac.compare_digest(auth.encode(), proxy.expected.encode()):
                    proxy.auth_failed(ip)
                    return self._deny(401)
                proxy.touch(ip)
                if self.command == "GET" and self.path.startswith("/__fb__/"):
                    return self.fb_api()
                if self.command == "GET" and self.path.split("?")[0].endswith("/") \
                        and "text/html" in self.headers.get("Accept", ""):
                    return self.browse(auth)
                self.forward(ip)

            do_GET = do_HEAD = do_PROPFIND = do_OPTIONS = handle_any

            def fb_api(self):
                """/__fb__/changes?since=N&wait=25  ->  long-poll: answers when the share's content changed."""
                u = urlparse(self.path)
                if u.path != "/__fb__/changes":
                    return self._deny(404)
                q = parse_qs(u.query)
                try:
                    since = int((q.get("since") or ["0"])[0])
                    wait = min(max(float((q.get("wait") or ["0"])[0]), 0.0), 30.0)
                except ValueError:
                    since, wait = 0, 0.0
                w = proxy.watcher
                ver = w.wait_change(since, wait) if w else 0
                body = json.dumps({"version": ver, "epoch": w.epoch if w else "", "share": proxy.label}).encode()
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass

            def _upstream(self, method, path, headers, body=None):
                conn = http.client.HTTPConnection("127.0.0.1", proxy.inner, timeout=120)
                headers = dict(headers)
                headers["Host"] = f"127.0.0.1:{proxy.inner}"
                conn.request(method, path, body=body, headers=headers)
                return conn, conn.getresponse()

            def browse(self, auth):
                path = self.path.split("?")[0]
                try:
                    conn, r = self._upstream("PROPFIND", path, {"Authorization": auth, "Depth": "1"})
                    data = r.read()
                    conn.close()
                    if r.status != 207:
                        return self._deny(r.status if r.status in (401, 403, 404) else 502)
                    ns = {"d": "DAV:"}
                    rows = []
                    me = unquote(path).rstrip("/")
                    for resp in ET.fromstring(data).findall("d:response", ns):
                        href = unquote(resp.findtext("d:href", namespaces=ns) or "")
                        if href.rstrip("/") == me:
                            continue
                        prop = resp.find("d:propstat/d:prop", ns)
                        is_dir = prop is not None and prop.find("d:resourcetype/d:collection", ns) is not None
                        size = int((prop.findtext("d:getcontentlength", namespaces=ns) or 0) if prop is not None else 0)
                        rows.append((href, is_dir, size))
                    page = render_listing(path, rows)
                except Exception:
                    return self._deny(502)
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(page)))
                self.end_headers()
                self.wfile.write(page)

            def forward(self, ip):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else None
                hdrs = {k: v for k, v in self.headers.items() if k.lower() not in HOP and k.lower() != "host"}
                try:
                    conn, r = self._upstream(self.command, self.path, hdrs, body)
                except Exception:
                    return self._deny(502)
                self.send_response(r.status, r.reason)
                clen = r.getheader("Content-Length")
                for k, v in r.getheaders():
                    if k.lower() in HOP or k.lower() in ("content-length", "date", "server"):
                        continue
                    self.send_header(k, v)
                if clen is not None:
                    self.send_header("Content-Length", clen)
                self.end_headers()
                if self.command == "HEAD":
                    conn.close()
                    return
                track = self.command == "GET" and r.status in (200, 206)
                rid = proxy.begin(ip, unquote(self.path.split("?")[0]).strip("/"), int(clen or 0)) if track else None
                try:
                    while True:
                        chunk = r.read(262144)
                        if not chunk or ip in proxy.blocked:
                            break
                        self.wfile.write(chunk)
                        if track:
                            proxy.progress(ip, rid, len(chunk))
                except OSError:
                    pass
                finally:
                    if track:
                        proxy.end(ip, rid)
                    conn.close()

        self.httpd = _Srv(("0.0.0.0", self.port), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self

    def stop(self):
        if self.httpd:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                pass
            self.httpd = None


# ------------------------------------------------------------------ change detection
class ShareWatcher:
    """Polls the shared paths (standard library only) and bumps `version` whenever a file or folder is
    added, removed, moved, renamed or modified.  Receivers long-poll `wait_change` through the proxy."""
    MAX_ENTRIES = 400_000

    def __init__(self, items, interval=2.0, on_change=None):
        self.items = list(items)
        self.interval = interval
        self.on_change = on_change
        self.epoch = secrets.token_hex(4)           # changes whenever the sender restarts
        self.version = 1
        self.missing = []
        self.cond = threading.Condition()
        self._stop = threading.Event()
        self._sig = None

    @classmethod
    def signature(cls, items):
        """Order-independent fingerprint of everything shared + the list of top-level items that are gone."""
        mask, acc, count, missing = (1 << 63) - 1, 0, 0, []
        for root in items:
            try:
                st = os.stat(root)
            except OSError:
                missing.append(root)
                acc = (acc + hash(("missing", root))) & mask
                continue
            if not os.path.isdir(root):
                acc = (acc + hash((root, st.st_size, st.st_mtime_ns))) & mask
                count += 1
                continue
            stack = [root]
            while stack:
                d = stack.pop()
                try:
                    with os.scandir(d) as it:
                        for e in it:
                            try:
                                isdir = e.is_dir(follow_symlinks=False)
                                s = e.stat(follow_symlinks=False)
                            except OSError:
                                continue
                            acc = (acc + hash((e.path, isdir, 0 if isdir else s.st_size,
                                               0 if isdir else s.st_mtime_ns))) & mask
                            count += 1
                            if isdir:
                                stack.append(e.path)
                except OSError:
                    acc = (acc + hash(("unreadable", d))) & mask
                if count > cls.MAX_ENTRIES:
                    stack.clear()
        return (acc, count), missing

    def start(self):
        self._sig, self.missing = self.signature(self.items)
        threading.Thread(target=self._run, daemon=True).start()
        return self

    def _run(self):
        delay = self.interval
        while not self._stop.wait(delay):
            t0 = time.time()
            try:
                sig, missing = self.signature(self.items)
            except Exception:
                continue
            delay = max(self.interval, (time.time() - t0) * 4)      # big trees are scanned less often
            if sig != self._sig or missing != self.missing:
                self._sig, self.missing = sig, missing
                with self.cond:
                    self.version += 1
                    self.cond.notify_all()
                if self.on_change:
                    try:
                        self.on_change(list(missing))
                    except Exception:
                        pass

    def wait_change(self, since, timeout):
        """Returns at once if `since` is stale, otherwise blocks until the content changes (or timeout)."""
        end = time.time() + timeout
        with self.cond:
            while self.version == since and not self._stop.is_set():
                left = end - time.time()
                if left <= 0:
                    break
                self.cond.wait(left)
            return self.version

    def stop(self):
        self._stop.set()
        with self.cond:
            self.cond.notify_all()


# ------------------------------------------------------------------ share = rclone + proxy
class Share:
    """One port + one PIN + its own list of files/folders.  Start several Shares for several ports."""

    def __init__(self, items, port, pin, on_event=None, rclone=None, on_transfer=None, name="", on_change=None):
        self.items, self.port, self.pin = list(items), port, pin
        self.name = name
        self.on_event = on_event
        self.on_transfer = on_transfer
        self.on_change = on_change
        self.rclone = rclone or find_rclone()
        self.proc = None
        self.proxy = None
        self.watcher = None
        self.tmp = None
        self.log = deque(maxlen=30)

    def _build(self):
        upstream, rules, names, parents = [], [], set(), {}

        def uniq(base):
            base = (base or "root").replace("/", "_").replace("\\", "_").replace(":", "")
            n, i = base, 2
            while n in names:
                n, i = f"{base} ({i})", i + 1
            names.add(n)
            return n

        for p in self.items:
            if not os.path.exists(p):
                continue                                   # moved / deleted since it was added
            if os.path.isdir(p):
                n = uniq(os.path.basename(p.rstrip("/\\")) or os.path.splitdrive(p)[0])
                upstream.append((n, p))
                rules.append(f"+ /{glob_escape(n)}/**")
            else:
                par = os.path.dirname(p)
                if par not in parents:
                    parents[par] = uniq(os.path.basename(par.rstrip("/\\")) or os.path.splitdrive(par)[0])
                    upstream.append((parents[par], par))
                rules.append(f"+ /{glob_escape(parents[par])}/{glob_escape(os.path.basename(p))}")
        if not upstream:
            raise RuntimeError("None of the shared files or folders exist any more.")
        rules.append("- **")
        toks = ['"%s"' % f"{n}={p.replace(chr(92), '/')}".replace('"', '""') for n, p in upstream]
        cfg = os.path.join(self.tmp, "rclone.conf")
        with open(cfg, "w", encoding="utf-8") as f:
            f.write("[share]\ntype = combine\nupstreams = " + " ".join(toks) + "\n")
        flt = os.path.join(self.tmp, "filter.txt")
        with open(flt, "w", encoding="utf-8") as f:
            f.write("\n".join(rules) + "\n")
        return cfg, flt

    def start(self):
        if not self.rclone:
            raise RuntimeError("rclone not found. Install it (winget install Rclone.Rclone) or bundle rclone.exe.")
        self.tmp = tempfile.mkdtemp(prefix="fb_send_")
        try:
            cfg, flt = self._build()
        except Exception:
            self.stop()
            raise
        inner = free_port()
        # --dir-cache-time 1s: folder listings are re-read from disk every second, so a file that was moved,
        # renamed or deleted disappears at once instead of staying listed (and hanging downloads) for 5 minutes.
        cmd = [self.rclone, "serve", "webdav", "share:", "--config", cfg, "--filter-from", flt,
               "--addr", f"127.0.0.1:{inner}", "--user", AUTH_USER, "--pass", self.pin, "--read-only",
               "--dir-cache-time", "1s", "-v"]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                                     encoding="utf-8", errors="replace", creationflags=NOWIN)
        threading.Thread(target=self._read, daemon=True).start()
        for _ in range(60):                       # wait for rclone to listen (max ~6 s)
            if self.proc.poll() is not None:
                break
            if port_open("127.0.0.1", inner, 0.2):
                break
            time.sleep(0.1)
        if self.proc.poll() is not None:
            tail = "\n".join(list(self.log)[-5:])
            self.stop()
            raise RuntimeError("rclone failed to start:\n" + tail)
        try:
            self.watcher = ShareWatcher(self.items, on_change=self.on_change).start()
            self.proxy = ShareProxy(self.port, inner, AUTH_USER, self.pin, self.on_event, self.on_transfer,
                                    watcher=self.watcher, label=self.name).start()
        except OSError as e:
            self.stop()
            raise RuntimeError(f"Port {self.port} is not available ({e.strerror or e}).")
        threading.Thread(target=self._ticker, daemon=True).start()
        return self

    def _read(self):
        try:
            for line in self.proc.stderr:
                self.log.append(line.strip())
        except Exception:
            pass

    def _ticker(self):
        while self.alive():
            time.sleep(1)
            self.proxy.tick()

    def alive(self):
        return bool(self.proc and self.proc.poll() is None and self.proxy and self.proxy.httpd)

    def stop(self):
        if self.watcher:
            self.watcher.stop()
        if self.proxy:
            self.proxy.stop()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
        if self.tmp:
            shutil.rmtree(self.tmp, ignore_errors=True)
            self.tmp = None


# ------------------------------------------------------------------ history
class History:
    """Persistent 'sent' / 'received' logs (history.json in the Handova config folder)."""
    LIMIT = 5000

    def __init__(self, fname="history.json"):
        self.fname = fname
        self.lock = threading.RLock()
        d = load_json(fname, {})
        self.data = {"sent": list(d.get("sent", [])), "received": list(d.get("received", []))}
        self.version = 0
        self._timer = None

    def add(self, kind, entry):
        entry.setdefault("ts", time.time())
        with self.lock:
            lst = self.data[kind]
            lst.append(entry)
            if len(lst) > self.LIMIT:
                del lst[: len(lst) - self.LIMIT]
            self.version += 1
            if self._timer is None:
                self._timer = threading.Timer(3.0, self.flush)
                self._timer.daemon = True
                self._timer.start()

    def items(self, kind):
        with self.lock:
            return list(reversed(self.data[kind]))        # newest first

    def clear(self, kind):
        with self.lock:
            self.data[kind] = []
            self.version += 1
        self.flush()

    def flush(self):
        with self.lock:
            self._timer = None
            try:
                save_json(self.fname, self.data)
            except OSError:
                pass


# ------------------------------------------------------------------ CLI (Termux / headless)
def cli():
    import argparse
    ap = argparse.ArgumentParser(description="Handova headless sender")
    sub = ap.add_subparsers(dest="cmd")
    s = sub.add_parser("serve", help="share files/folders")
    s.add_argument("paths", nargs="+")
    s.add_argument("--port", type=int, default=DEFAULT_PORT)
    s.add_argument("--pin", default=f"{secrets.randbelow(1000000):06d}")
    s.add_argument("--name", default="", help="label shown to receivers (run several `serve` commands for several ports)")
    a = ap.parse_args()
    if a.cmd != "serve":
        return ap.print_help()
    paths = [os.path.abspath(os.path.expanduser(p)) for p in a.paths]
    for p in paths:
        if not os.path.exists(p):
            sys.exit(f"Not found: {p}")
    share = Share(paths, a.port, a.pin, name=a.name,
                  on_event=lambda k, ip: print(f"[{time.strftime('%H:%M:%S')}] {k}: {ip}", flush=True),
                  on_change=lambda missing: print(f"[{time.strftime('%H:%M:%S')}] shared files changed"
                                                  + (f" ({len(missing)} item(s) missing)" if missing else ""), flush=True))
    try:
        share.start()
    except Exception as e:
        sys.exit(str(e))
    ips = [x.split()[0] for x in local_ips()]
    print("Sharing:", *paths, sep="\n  ")
    for ip in ips:
        print(f"\n  Handova address : {ip}:{a.port}\n  Phone browser      : http://{ip}:{a.port}/")
    print(f"  User / PIN         : {AUTH_USER} / {a.pin}\n\nCtrl+C to stop.\n")
    try:
        while share.alive():
            time.sleep(2)
            for c in share.proxy.snapshot():
                if c["active"]:
                    n, d, t = c["active"][0]
                    pct = f"{d * 100 // t}%" if t else ""
                    print(f"  {c['ip']}  {n}  {pct}  {human(c['speed'])}/s  sent {human(c['bytes'])}")
    except KeyboardInterrupt:
        pass
    finally:
        share.stop()


if __name__ == "__main__":
    cli()
