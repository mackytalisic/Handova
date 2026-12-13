"""
PasSend core (no GUI, standard library only).

* Share        : read-only `dufs` servers (localhost) + a tracking reverse proxy in front of them;
                 the proxy answers folder listings itself (see sharetree.py)
                 (one Share = one port + one PIN + its own files; run as many as you like)
* ShareWatcher : notices files added / moved / deleted / changed inside a share and tells receivers
                 instantly (long-poll endpoint /__fb__/changes) so their file list refreshes itself
* ShareProxy   : PIN check, brute-force lock, per-client stats (who / what / speed / progress),
                 block list, and a simple HTML file browser for phones (Android / iOS browsers)
* helpers      : dufs discovery, Tailscale, firewall rules, QR payloads, settings

Can run on its own (Termux / Linux / macOS / Windows):
    python -m windows.core.transfer serve /path/one /path/two --port 8765 --pin 123456
"""
import atexit
import base64
import glob
import hmac
import html
import http.client
import ipaddress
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
import urllib.error
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse

APP_NAME = "PasSend"
from ..utils.config import CONFIG_DIR_NAME, config_dir, load_json, save_json
from . import e2e
from .sharetree import ShareTree
DEFAULT_PORT = 8765
PORT_SPAN = 16                                   # "Nearby" looks for senders on DEFAULT_PORT .. +15
SCAN_PORTS = range(DEFAULT_PORT, DEFAULT_PORT + PORT_SPAN)
AUTH_USER = "fb"
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# Every dufs process PasSend starts is remembered here so none can outlive the app: Share.stop() ends its own,
# and stop_child_processes() (also run at interpreter exit) is the safety net for anything still running.
_CHILDREN, _CHILDREN_LOCK = set(), threading.Lock()


def _track_child(proc):
    with _CHILDREN_LOCK:
        _CHILDREN.add(proc)


def stop_processes(procs, grace=3.0):
    """Ask every process to exit, wait for them together (at most `grace` seconds), and kill the stragglers."""
    procs = [p for p in procs if p is not None]
    for p in procs:
        try:
            if p.poll() is None:
                p.terminate()
        except Exception:
            pass

    deadline = time.monotonic() + grace
    alive = []
    for p in procs:
        try:
            p.wait(max(0.0, deadline - time.monotonic()))
        except Exception:
            alive.append(p)

    for p in alive:
        try:
            p.kill()
        except Exception:
            pass
    kill_deadline = time.monotonic() + 2.0
    still_alive = []
    for p in alive:
        try:
            p.wait(max(0.0, kill_deadline - time.monotonic()))
        except Exception:
            try:
                if p.poll() is None:
                    still_alive.append(p)
            except Exception:
                still_alive.append(p)

    with _CHILDREN_LOCK:
        _CHILDREN.difference_update(procs)
        _CHILDREN.update(still_alive)


def stop_child_processes():
    """Stop every dufs process this app started that is still running (app shutdown safety net)."""
    with _CHILDREN_LOCK:
        procs = list(_CHILDREN)
    stop_processes(procs)


atexit.register(stop_child_processes)
IS_WIN = os.name == "nt"


# ------------------------------------------------------------------ misc helpers
def find_dufs(custom=None):
    """Order: user-chosen path > bundled/next to app > PATH > WinGet folders."""
    exe = "dufs.exe" if IS_WIN else "dufs"
    if custom and os.path.isfile(custom):
        return custom
    here = os.path.dirname(os.path.abspath(sys.argv[0]))
    executable_dir = os.path.dirname(os.path.abspath(sys.executable)) if getattr(sys, "frozen", False) else None
    source_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for base in (executable_dir, getattr(sys, "_MEIPASS", None), here, source_root):
        if not base:
            continue
        for relative in (os.path.join("bin", exe), os.path.join("windows", "bin", exe), exe):
            candidate = os.path.join(base, relative)
            if os.path.isfile(candidate):
                return candidate
    p = shutil.which("dufs")
    if p:
        return p
    local = os.environ.get("LOCALAPPDATA", "")
    if local:
        cands = [os.path.join(local, "Handova", "bin", exe), os.path.join(local, "Microsoft", "WinGet", "Links", exe)]
        cands += glob.glob(os.path.join(local, "Microsoft", "WinGet", "Packages",
                                        "sigoden.Dufs*", "**", exe), recursive=True)
        for c in cands:
            if os.path.isfile(c):
                return c
    return None


def dufs_version(path, timeout=10):
    try:
        r = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=timeout, creationflags=NOWIN)
        out = r.stdout.strip()
        if r.returncode == 0 and out.lower().startswith("dufs"):
            return out.splitlines()[0].strip()
    except Exception:
        pass
    return None


def dufs_source(path, custom=None):
    if not path:
        return "not found"
    norm = lambda p: os.path.normcase(os.path.abspath(p))
    if custom and norm(path) == norm(custom):
        return "custom location (Settings)"
    app = os.path.dirname(os.path.abspath(sys.executable)) if getattr(sys, "frozen", False) else \
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    for base in (app, getattr(sys, "_MEIPASS", None)):
        if base and norm(path).startswith(norm(base) + os.sep):
            return "bundled inside this app"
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



def dir_size(path):
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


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


def probe_handova(ip, port, timeout=0.5):
    """Returns (hostname, share_name) if a PasSend compatible sender listens on ip:port, else None."""
    if not port_open(ip, port, timeout):
        return None
    try:
        conn = http.client.HTTPConnection(ip, port, timeout=2)
        conn.request("GET", "/")
        resp = conn.getresponse()
        resp.read()
        host = resp.getheader("X-Handova")
        share = resp.getheader("X-Handova-Share") or ""
        conn.close()
        if host is not None:
            return host or ip, share
    except Exception:
        pass
    return None


def find_senders(host, ports=SCAN_PORTS, timeout=1.5):
    """All PasSend shares on one host -> [(port, label)]."""
    from concurrent.futures import ThreadPoolExecutor
    ports = list(ports)
    with ThreadPoolExecutor(max_workers=len(ports)) as ex:
        res = list(ex.map(lambda p: probe_handova(host, p, timeout), ports))
    return [(p, (r[1] or r[0])) for p, r in zip(ports, res) if r]


def scan_nearby(ports=SCAN_PORTS, include_self=False, progress=None, timeout=0.5):
    """Find PasSend shares on the local subnets (Wi-Fi, LAN, hotspot, Bluetooth PAN)."""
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
        r = probe_handova(ip, port, timeout)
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


class UPnPPortMapping:
    """Best-effort UPnP IGD TCP mapping for one live PasSend share."""
    SSDP = ("239.255.255.250", 1900)
    LEASE_SECONDS = 3600

    def __init__(self, port, description="PasSend share"):
        self.port = int(port)
        self.description = description[:64]
        self.location = None
        self.control_url = None
        self.service_type = None
        self.local_ip = None
        self._stop = threading.Event()
        self._renew_thread = None
        self._owns_mapping = False

    @staticmethod
    def _local_ip():
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("192.0.2.1", 9))
            return sock.getsockname()[0]
        finally:
            sock.close()

    def _discover(self, timeout=3.0):
        request = ("M-SEARCH * HTTP/1.1\r\n"
                   "HOST: 239.255.255.250:1900\r\n"
                   'MAN: "ssdp:discover"\r\nMX: 2\r\n'
                   "ST: urn:schemas-upnp-org:device:InternetGatewayDevice:1\r\n\r\n")
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        sock.settimeout(0.35)
        try:
            sock.sendto(request.encode("ascii"), self.SSDP)
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                try:
                    data, _ = sock.recvfrom(8192)
                except socket.timeout:
                    continue
                headers = {}
                for line in data.decode("iso-8859-1", "replace").split("\r\n")[1:]:
                    key, sep, value = line.partition(":")
                    if sep:
                        headers[key.strip().lower()] = value.strip()
                loc = headers.get("location")
                if loc:
                    return loc
        finally:
            sock.close()
        raise RuntimeError("No UPnP router responded. UPnP may be disabled or unsupported.")

    def _service(self):
        self.location = self._discover()
        with urllib.request.urlopen(self.location, timeout=3) as response:
            root = ET.fromstring(response.read(1_000_000))
        base = root.findtext("{*}URLBase") or self.location
        for service in root.findall(".//{*}service"):
            kind = service.findtext("{*}serviceType") or ""
            if kind.startswith("urn:schemas-upnp-org:service:WANIPConnection:") or \
                    kind.startswith("urn:schemas-upnp-org:service:WANPPPConnection:"):
                control = service.findtext("{*}controlURL")
                if control:
                    self.service_type = kind
                    self.control_url = urllib.parse.urljoin(base, control)
                    self.local_ip = self._local_ip()
                    return
        raise RuntimeError("Router responded but has no supported WAN connection service.")

    def _soap(self, action, fields=()):
        if not self.control_url:
            self._service()
        body = "".join(f"<New{key}>{html.escape(str(value))}</New{key}>" for key, value in fields)
        envelope = (('<?xml version="1.0"?>'
                     '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
                     's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
                     f'<s:Body><u:{action} xmlns:u="{self.service_type}">{body}</u:{action}>'
                     '</s:Body></s:Envelope>')).encode("utf-8")
        req = urllib.request.Request(self.control_url, data=envelope, headers={
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPAction": f'"{self.service_type}#{action}"'
        })
        with urllib.request.urlopen(req, timeout=3) as response:
            response.read(65536)

    def _mapping_fields(self):
        return (("RemoteHost", ""), ("ExternalPort", self.port), ("Protocol", "TCP"),
                ("InternalPort", self.port), ("InternalClient", self.local_ip), ("Enabled", 1),
                ("PortMappingDescription", self.description), ("LeaseDuration", self.LEASE_SECONDS))

    def _ensure_port_free(self):
        fields = (("RemoteHost", ""), ("ExternalPort", self.port), ("Protocol", "TCP"))
        try:
            self._soap("GetSpecificPortMappingEntry", fields)
        except urllib.error.HTTPError as e:
            try:
                fault = ET.fromstring(e.read()).findtext(".//{*}errorCode")
            except ET.ParseError:
                fault = None
            if fault == "714":                       # UPnP: no such port mapping entry
                return
            raise RuntimeError(f"Router could not check whether port {self.port} is already mapped.") from e
        raise RuntimeError(f"Router port {self.port} is already mapped. Choose another PasSend share port.")

    def open(self):
        self._service()
        self._ensure_port_free()
        self._soap("AddPortMapping", self._mapping_fields())
        self._owns_mapping = True
        self._renew_thread = threading.Thread(target=self._renew, daemon=True)
        self._renew_thread.start()
        return self.local_ip

    def _renew(self):
        while not self._stop.wait(self.LEASE_SECONDS // 3):
            try:
                self._soap("AddPortMapping", self._mapping_fields())
            except Exception:
                # Leave the UI state alone; a remote client check remains the
                # only end-to-end reachability confirmation.
                pass

    def close(self):
        self._stop.set()
        if self.control_url and self._owns_mapping:
            try:
                fields = (("RemoteHost", ""), ("ExternalPort", self.port), ("Protocol", "TCP"))
                self._soap("DeletePortMapping", fields)
                self._owns_mapping = False
                return True
            except Exception:
                return False
        return True


# ------------------------------------------------------------------ firewall (Windows)
def fw_rule_name(port):
    return f"Handova-{port}"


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
    """List ports with rules named Handova-PORT, including rules from earlier app sessions."""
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
                match = re.fullmatch(r"Handova-(\d+)", value.strip(), re.IGNORECASE)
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
                        f'localport={port} profile=any description="PasSend incoming transfers"')


def fw_remove(port):
    return _netsh_admin(f'advfirewall firewall delete rule name="{fw_rule_name(port)}"')


# ------------------------------------------------------------------ QR payloads
def make_payload(host, port, pin, name=""):
    q = f"pin={quote(pin)}" + (f"&name={quote(name)}" if name else "")
    return f"handova://{host}:{port}?{q}"


def source_url(s):
    """Base URL of a saved sender (http by default; https for a public link)."""
    return f"{s.get('scheme') or 'http'}://{s['host']}:{s['port']}"


def source_addr(s):
    """How a sender is typed / shown: host:port, or the https link for a public link."""
    if s.get("scheme") == "https":
        return f"https://{s['host']}" + ("" if int(s["port"]) == 443 else f":{s['port']}")
    return f"{s['host']}:{s['port']}"


def http_conn(s, timeout):
    cls = http.client.HTTPSConnection if s.get("scheme") == "https" else http.client.HTTPConnection
    return cls(s["host"], int(s["port"]), timeout=timeout)


_PIN_LABEL_RE = re.compile(r"pin\s*[:=]\s*([^\s]+)", re.I)


def parse_payload(text):
    """Accepts handova://host:port?pin=..&name=..  |  'host[:port] pin'  |  an http(s):// link (+ pin as
    ?pin=.. , a 'PIN: ..' label, or a second word). Returns dict or None.

    The public-link row's own "Copy" button hands out several lines ("https://xxxx.trycloudflare.com",
    "User: fb", "PIN: 123456") so that a person can read it; pasting that whole block back into "Add
    sender" must still find the PIN even though it is no longer simply the second word."""
    t = (text or "").strip()
    try:
        words = t.split()
        if words and words[0].lower().startswith(("http://", "https://")):
            u = urlparse(words[0])
            if not u.hostname:
                return None
            q = parse_qs(u.query)
            scheme = u.scheme.lower()
            pin = q.get("pin", [""])[0]
            if not pin:
                m = _PIN_LABEL_RE.search(t)
                pin = m.group(1) if m else (words[1] if len(words) == 2 else "")
            d = {"host": u.hostname, "port": u.port or (443 if scheme == "https" else 80), "pin": pin,
                 "name": q.get("name", [u.hostname])[0], "scheme": scheme}
            key = e2e.key_from_fragment(u.fragment)         # public links carry the E2E key after '#'; LAN links never do
            if key and scheme == "https":
                d["key"] = e2e.b64u(key)
            return d
        if t.lower().startswith("handova://"):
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


_PASTE_PIN_RE = re.compile(r"(?:password\s*\(pin\)|\bpin)\s*[:=]?\s*([^\s,;]+)", re.I)
_PASTE_URL_RE = re.compile(r"(?:https?|handova)://[^\s<>\"']+", re.I)
_PASTE_HOSTPORT_RE = re.compile(r"(?<![\w.@/-])((?:\d{1,3}\.){3}\d{1,3}|[A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z0-9-]+|localhost)"
                                r"(?::(\d{1,5}))?(?![\w.-])")
_PASTE_MAX = 2000


def parse_sender_details(text):
    """Read sender details pasted from PasSend's own copied output.

    Returns (source_dict, "") on success or (None, reason) with a short, user-readable reason.
    Understands the copied LAN line ("192.168.1.20:8000 123456"), the public-link block
    ("https://x.trycloudflare.com / User: fb / PIN: 123456"), handova:// links, and the QR caption
    ("192.168.1.20:8000  •  PIN 123456"). Reuses parse_payload so the accepted formats stay in sync."""
    t = (text or "").strip()
    if not t:
        return None, "The clipboard is empty."
    if len(t) > _PASTE_MAX:
        return None, "The clipboard text is too long to be sender details."

    def checked(d, why_no_pin="Found the address but no PIN."):
        if not d or not d.get("host"):
            return None
        host = str(d["host"])
        try:
            ipaddress.ip_address(host)
        except ValueError:
            if not (host.lower() == "localhost" or re.fullmatch(r"[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+", host)) or \
                    re.fullmatch(r"[\d.]+", host):
                return None, f"“{host}” does not look like a valid address."
        try:
            port = int(d.get("port"))
        except (TypeError, ValueError):
            return None, "The port number is not valid."
        if not 1 <= port <= 65535:
            return None, f"Port {port} is not valid (use 1-65535)."
        if not str(d.get("pin") or "").strip():
            return None, why_no_pin
        d["port"] = port
        return d, ""

    # 1) the formats the app already parses (QR text, "host:port pin", link + PIN label)
    r = checked(parse_payload(t))
    if r and r[0]:
        return r
    if r and "valid" not in r[1]:
        return None, r[1]

    # 2) looser reading: pull the PIN label out first, then find the address in what is left
    pin_m = _PASTE_PIN_RE.search(t)
    pin = pin_m.group(1) if pin_m else ""
    rest = (t[:pin_m.start()] + " " + t[pin_m.end():]) if pin_m else t
    rest = re.sub(r"(?im)^\s*user\s*[:=]\s*\S+", " ", rest)
    rest = re.sub(r"[\u2022\u00b7|]", " ", rest)
    url = _PASTE_URL_RE.search(rest)
    if url:
        addr = url.group(0).rstrip(".,;)")
        if addr.lower().startswith("handova://") and "pin=" not in addr.lower() and pin:
            addr += ("&" if "?" in addr else "?") + "pin=" + quote(pin)
        r = checked(parse_payload(addr if "pin=" in addr.lower() or not pin else f"{addr} {pin}"))
    else:
        hp = _PASTE_HOSTPORT_RE.search(rest)
        if not hp:
            return None, ("No sender address found. Copy a sender's address from PasSend's Send tab "
                          "(for example 192.168.1.20:8000 and its PIN).")
        host, port = hp.group(1), hp.group(2)
        if not pin:                                       # "192.168.1.20:8000 123456" with no label
            left = (rest[:hp.start()] + " " + rest[hp.end():]).split()
            pin = left[0] if len(left) == 1 else ""
        r = checked(parse_payload(f"{host}{':' + port if port else ''} {pin}") if pin else
                    {"host": host, "port": int(port) if port else DEFAULT_PORT, "pin": ""})
    if r is None:
        return None, "That text is not in a format PasSend can read as sender details."
    return r if r[0] else (None, r[1])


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


E2E_JS = r"""<script>
(function(){
var m=location.hash.match(/key=([A-Za-z0-9_-]{43})/),K=m&&m[1],C=65536,T=16,H=12;
function b64(s){s=s.replace(/-/g,'+').replace(/_/g,'/');var b=atob(s),u=new Uint8Array(b.length);for(var i=0;i<b.length;i++)u[i]=b.charCodeAt(i);return u}
function cat(a,b){var o=new Uint8Array(a.length+b.length);o.set(a);o.set(b,a.length);return o}
var note=document.getElementById('e2e');
if(note)note.textContent=K?'End-to-end encrypted: files are decrypted in this page.':'This link is missing its #key=... part, so files cannot be decrypted. Open the full link.';
document.querySelectorAll('a[data-d]').forEach(function(a){a.addEventListener('click',function(ev){ev.preventDefault();dl(a).catch(function(e){alert('Download failed: '+(e&&e.message||e))})})});
document.querySelectorAll('a[data-dir]').forEach(function(a){a.href+=location.hash});
async function dl(a){
 if(!K){alert('Open the full link, including the #key=... part.');return}
 var key=await crypto.subtle.importKey('raw',b64(K),'AES-GCM',false,['decrypt']);
 var name=decodeURIComponent(a.getAttribute('data-d').split('/').pop());
 var w=null,parts=[];
 if(window.showSaveFilePicker){var fh=await showSaveFilePicker({suggestedName:name});w=await fh.createWritable()}
 var r=await fetch(a.getAttribute('data-d'),{credentials:'same-origin'});
 if(!r.ok)throw new Error('HTTP '+r.status);
 var hv=r.headers.get('X-Handova-Enc');
 if(!hv)throw new Error('the sender did not encrypt this file');
 var tm=hv.match(/size=(\d+)/),total=tm?+tm[1]:0,got=0,salt=null,idx=0,buf=new Uint8Array(0),sz=a.querySelector('.s');
 async function open(c,fin){var n=new Uint8Array(12);n.set(salt);new DataView(n.buffer).setUint32(8,idx++);
  var p=new Uint8Array(await crypto.subtle.decrypt({name:'AES-GCM',iv:n,additionalData:new Uint8Array([72,86,69,49,fin?1:0])},key,c));
  got+=p.length;if(w)await w.write(p);else parts.push(p);if(sz&&total)sz.textContent=Math.floor(got*100/total)+'%'}
 var rd=r.body.getReader();
 for(;;){var x=await rd.read();
  if(x.value){buf=cat(buf,x.value);
   if(!salt&&buf.length>=H){if(buf[0]!=72||buf[1]!=86||buf[2]!=69||buf[3]!=49)throw new Error('not an encrypted stream');salt=buf.slice(4,12);buf=buf.slice(H)}
   while(salt&&buf.length>C+T){await open(buf.slice(0,C+T),false);buf=buf.slice(C+T)}}
  if(x.done)break}
 if(!salt||buf.length<T)throw new Error('the download ended early');
 await open(buf,true);
 if(w)await w.close();else{var l=document.createElement('a');l.href=URL.createObjectURL(new Blob(parts));l.download=name;document.body.appendChild(l);l.click();setTimeout(function(){URL.revokeObjectURL(l.href);l.remove()},60000)}
 if(sz)sz.textContent='done'}
})();
</script>"""


def render_listing(path, rows, e2e_page=False):
    esc = html.escape
    cur = unquote(path.split("?")[0])
    out = [f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
           f"<title>PasSend</title><style>{PAGE_CSS}</style>"
           f"<header>PasSend<small>{esc(cur)}</small></header>"]
    if e2e_page:
        out.append("<div id=e2e style='padding:10px 16px;color:#8b94a5;font-size:13px'></div>")
    if cur.strip("/"):
        parent = cur.rstrip("/").rsplit("/", 1)[0] + "/"
        out.append(f"<a href='{quote(parent)}'{' data-dir=1' if e2e_page else ''}><span class=n>⬆ ..</span></a>")
    for href, is_dir, size in sorted(rows, key=lambda r: (not r[1], r[0].lower())):
        name = href.rstrip("/").rsplit("/", 1)[-1]
        link = quote(href if not is_dir else href.rstrip("/") + "/")
        mark = (" data-dir=1" if is_dir else f" data-d='{link}'") if e2e_page else ("" if is_dir else " download")
        out.append(f"<a href='{link}'{mark}><span class=n>"
                   f"{'📁' if is_dir else '📄'} {esc(name)}</span><span class=s>{'' if is_dir else human(size)}</span></a>")
    if len(out) == 1 or (len(out) == 2 and cur.strip("/")):
        out.append("<a><span class=n>(empty)</span></a>")
    if e2e_page:
        out.append(E2E_JS)
    return "".join(out).encode("utf-8")


class ShareProxy:
    def __init__(self, port, inner, user, pin, on_event=None, on_transfer=None, watcher=None, label="",
                 tree=None, backends=None, inner_auth=None):
        # tree/backends: Share mode (virtual folders, one dufs per real folder). Otherwise forward to `inner`.
        self.port, self.inner = port, inner
        self.tree, self.backends, self.inner_auth = tree, backends or {}, inner_auth
        self.share_state = (self.tree, self.backends)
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
        self.listeners = {}                        # bind address -> server; one per address that is switched on
        self.bind_errors = {}                      # bind address -> why it could not be opened
        self._llock = threading.RLock()
        self._handler = None
        self.visitor_header = "CF-Connecting-IP"   # set by the public-link provider in use
        # Per-session end-to-end key. It is used ONLY for requests that arrive through the public tunnel; LAN
        # requests are always plaintext. None when the 'cryptography' package is missing: tunnel file requests
        # are then refused (503) instead of leaking plaintext.
        self.e2e_key = e2e.new_key() if e2e.available() else None
        # Settings "public_e2e" (default on). Off = tunnel requests are served like LAN ones (plain over https).
        # True until Share.start applies the setting, so a request that races the start is never sent in plaintext.
        self.e2e_enabled = True

    @property
    def httpd(self):
        """Truthy while the proxy runs (the loopback listener stays up even if every address is switched off)."""
        with self._llock:
            return next(iter(self.listeners.values()), None)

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
    def start(self, binds=None):
        """binds: addresses to listen on (None = every address). 127.0.0.1 is always added, because the share's
        own checks and the public link connect through it. Each address can later be switched with listen() /
        unlisten()."""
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
                    self.send_header("X-Handova", ascii_label(socket.gethostname()) or "pc")
                    self.send_header("X-Handova-Share", ascii_label(proxy.label))
                self.end_headers()

            def visitor_ip(self):
                """Who is really asking. A public link (cloudflared) connects from this PC itself, so every visitor
                would look like 127.0.0.1 and share one PIN lockout. The link's edge puts the visitor's address in
                one header (CF-Connecting-IP for Cloudflare, X-Forwarded-For for SSH); only that header is
                believed, and only when the connection comes from this PC, so nobody on the network can fake it.
                For X-Forwarded-For the rightmost entry is used: it is the one the edge added."""
                ip = self.client_address[0]
                if ip in ("127.0.0.1", "::1"):
                    name = proxy.visitor_header
                    fwd = (self.headers.get(name) or "").strip()
                    if name.lower() == "x-forwarded-for":
                        fwd = fwd.rsplit(",", 1)[-1].strip()
                    if fwd:
                        try:
                            return str(ipaddress.ip_address(fwd))
                        except ValueError:
                            pass
                return ip

            def is_tunnel(self):
                """True when this request came in through the public tunnel: cloudflared (or the SSH helper)
                connects from this PC and its edge adds the visitor header. Direct LAN / hotspot connections come
                from another address and never qualify, so they stay plaintext."""
                return proxy.e2e_enabled and self.client_address[0] in ("127.0.0.1", "::1") and bool(
                    self.headers.get(proxy.visitor_header or "CF-Connecting-IP"))

            def handle_any(self):
                if getattr(self.server, "closing", False):        # this address was just switched off
                    return self._deny(503)
                ip = self.visitor_ip()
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
                if proxy.tree and not (self.command == "GET" and self.path.startswith("/__fb__/")):
                    return self.virtual(ip)
                if self.command == "GET" and self.path.startswith("/__fb__/"):
                    return self.fb_api()
                if self.command == "GET" and self.path.split("?")[0].endswith("/") \
                        and "text/html" in self.headers.get("Accept", ""):
                    return self.browse(auth)
                self.forward(ip)

            do_GET = do_HEAD = do_PROPFIND = do_OPTIONS = handle_any

            def _send(self, code, ctype, body, extra=()):
                try:
                    self.send_response(code)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(body)))
                    for k, v in extra:
                        self.send_header(k, v)
                    self.end_headers()
                    if self.command != "HEAD":
                        self.wfile.write(body)
                except OSError:
                    pass

            def virtual(self, ip):
                """Share mode: list folders here, let dufs send the bytes of an allowed file."""
                tree, backends = proxy.share_state
                path = self.path.split("?")[0]            # drop queries: dufs ?zip / ?q must stay unreachable
                if self.command == "OPTIONS":
                    return self._send(200, "text/plain", b"", (("DAV", "1"), ("Allow", "GET, HEAD, OPTIONS, PROPFIND")))
                if self.command == "PROPFIND":
                    n = int(self.headers.get("Content-Length") or 0)
                    if n:
                        self.rfile.read(min(n, 65536))
                    body = tree.propfind(path, self.headers.get("Depth", "1"))
                    if body is None:
                        return self._deny(404)
                    return self._send(207, "application/xml; charset=utf-8", body)
                node = tree.resolve(path)
                if not node:
                    return self._deny(404)
                if node["dir"]:
                    kids = tree.children(path)
                    if kids is None:
                        return self._deny(404)
                    base = unquote(path).rstrip("/") + "/"
                    page = render_listing(path, [(base + n, d, s) for n, d, s, _ in kids], self.is_tunnel())
                    return self._send(200, "text/html; charset=utf-8", page)
                inner = backends.get(node["root"])
                if not inner:
                    return self._deny(502)
                self.forward(ip, inner, "/" + quote("/".join(node["rel"]), safe="/"))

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

            def _upstream(self, method, path, headers, body=None, inner=None):
                inner = inner or proxy.inner
                conn = http.client.HTTPConnection("127.0.0.1", inner, timeout=120)
                headers = dict(headers)
                headers["Host"] = f"127.0.0.1:{inner}"
                if proxy.inner_auth:                      # dufs has its own secret, not the PIN
                    headers = {k: v for k, v in headers.items() if k.lower() != "authorization"}
                    headers["Authorization"] = proxy.inner_auth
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
                    page = render_listing(path, rows, self.is_tunnel())
                except Exception:
                    return self._deny(502)
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(page)))
                self.end_headers()
                self.wfile.write(page)

            def send_encrypted(self, ip, conn, r):
                """Public-link file download: the body is sealed in 64 KiB AES-256-GCM chunks (see e2e.py), so
                the plaintext never reaches the tunnel's edge. Progress is counted in plaintext bytes."""
                try:
                    clen = int(r.getheader("Content-Length"))
                    first, total = 0, clen
                    cr = r.getheader("Content-Range") or ""
                    mm = re.match(r"bytes (\d+)-\d+/(\d+)", cr)
                    if r.status == 206 and mm:
                        first, total = int(mm.group(1)), int(mm.group(2))
                    if first % e2e.CHUNK:
                        raise ValueError("unaligned start")
                except (TypeError, ValueError):
                    conn.close()
                    return self._deny(502)
                self.send_response(200, "OK")
                skip = HOP | {"content-length", "content-range", "date", "server", "accept-ranges", "content-type"}
                for k, v in r.getheaders():
                    if k.lower() not in skip:
                        self.send_header(k, v)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(e2e.enc_length(clen)))
                self.send_header(e2e.HDR_NAME, e2e.header_value(first, total))
                self.end_headers()
                rid = proxy.begin(ip, unquote(self.path.split("?")[0]).strip("/"), clen)
                try:
                    for i, piece in enumerate(e2e.encrypt_stream(proxy.e2e_key, r.read, clen, first)):
                        if ip in proxy.blocked or getattr(self.server, "closing", False):
                            break
                        self.wfile.write(piece)
                        if i:
                            proxy.progress(ip, rid, len(piece) - e2e.TAG)
                except OSError:
                    pass
                finally:
                    proxy.end(ip, rid)
                    conn.close()

            def forward(self, ip, inner=None, upstream_path=None):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else None
                hdrs = {k: v for k, v in self.headers.items() if k.lower() not in HOP and k.lower() != "host"}
                enc, start = False, 0
                if self.command == "GET" and self.is_tunnel() and not (upstream_path or self.path).split("?")[0].endswith("/"):
                    if not proxy.e2e_key:
                        return self._deny(503)                  # never serve a public-link file unencrypted
                    enc = True
                    m = re.fullmatch(r"bytes=(\d+)-", (self.headers.get("Range") or "").strip())
                    hdrs = {k: v for k, v in hdrs.items() if k.lower() not in ("range", "if-range", "accept-encoding")}
                    hdrs["Accept-Encoding"] = "identity"
                    if m:                                       # resume: restart at the chunk boundary below the offset
                        start = int(m.group(1)) // e2e.CHUNK * e2e.CHUNK
                        if start:
                            hdrs["Range"] = f"bytes={start}-"
                try:
                    conn, r = self._upstream(self.command, upstream_path or self.path, hdrs, body, inner)
                except Exception:
                    return self._deny(502)
                if enc and r.status in (200, 206):
                    return self.send_encrypted(ip, conn, r)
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
                        if not chunk or ip in proxy.blocked or getattr(self.server, "closing", False):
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

        self._handler = H
        hosts = list(dict.fromkeys(binds or ["0.0.0.0"]))
        if "0.0.0.0" not in hosts and "127.0.0.1" not in hosts:
            hosts.append("127.0.0.1")
        for h in hosts:
            try:
                self.listen(h)
            except OSError as e:
                if h in ("0.0.0.0", "127.0.0.1"):           # nothing can work without these
                    self.stop()
                    raise
                self.bind_errors[h] = e.strerror or str(e)    # one adapter failing must not stop the others
        if not self.listeners:
            raise OSError(f"Could not open port {self.port} on any address.")
        return self

    def listen(self, host):
        """Start accepting connections on one address. Raises OSError when it cannot be opened."""
        with self._llock:
            if host in self.listeners:
                return
            srv = _Srv((host, self.port), self._handler)
            srv.closing = False
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            self.listeners[host] = srv
            self.bind_errors.pop(host, None)

    def unlisten(self, host):
        """Stop accepting on one address and cut the downloads that came in through it."""
        with self._llock:
            srv = self.listeners.pop(host, None)
        if srv:
            srv.closing = True
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:
                pass

    def listening(self, host):
        with self._llock:
            return host in self.listeners

    def stop(self):
        for h in list(self.listeners):
            self.unlisten(h)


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
        self._items_lock = threading.RLock()

    def update_items(self, items):
        with self._items_lock:
            self.items = list(items)
        with self.cond:
            self.version += 1
            self.cond.notify_all()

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
                with self._items_lock:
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


# ------------------------------------------------------------------ share = dufs + proxy
class Share:
    """One port + one PIN + its own list of files/folders.  Start several Shares for several ports."""

    def __init__(self, items, port, pin, on_event=None, dufs=None, on_transfer=None, name="", on_change=None, e2e=True):
        self.items, self.port, self.pin = list(items), port, pin
        self.e2e = bool(e2e)                              # encrypt public-link downloads end to end (LAN is never encrypted)
        self.name = name
        self.on_event = on_event
        self.on_transfer = on_transfer
        self.on_change = on_change
        self.dufs = dufs or find_dufs()
        self.procs = []
        self.proxy = None
        self.watcher = None
        self.tmp = None
        self._stopped = False                             # set by stop(): a start still in flight must give up
        self.log = deque(maxlen=30)
        self._items_lock = threading.RLock()

    def start(self, binds=None):
        """binds: the local addresses to share on (None = all). See ShareProxy.start."""
        if not self.dufs:
            raise RuntimeError("dufs not found. Install it (winget install sigoden.Dufs) or bundle dufs.exe.")
        tree = ShareTree(self.items)
        if not tree.mounts:
            raise RuntimeError("None of the shared files or folders exist any more.")
        self.tmp = tempfile.mkdtemp(prefix="fb_send_")
        secret = secrets.token_hex(24)
        # Inherited DUFS_* variables could switch on uploads / deletes: start from a clean slate.
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("DUFS_")}
        env["DUFS_AUTH"] = f"{AUTH_USER}:{secret}@/"
        backends = {}
        try:
            for root in tree.roots():
                if self._stopped:
                    raise RuntimeError("Sharing was stopped before it finished starting.")
                inner = free_port()
                cmd = [self.dufs, root, "--bind", "127.0.0.1", "--port", str(inner)]    # read-only by default
                proc = subprocess.Popen(cmd, env=env, cwd=self.tmp, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                        encoding="utf-8", errors="replace", creationflags=NOWIN)
                self.procs.append(proc)
                _track_child(proc)
                if self._stopped:                         # stop() ran while this dufs was being launched
                    raise RuntimeError("Sharing was stopped before it finished starting.")
                threading.Thread(target=self._read, args=(proc,), daemon=True).start()
                backends[root] = inner
                for _ in range(60):                       # wait for dufs to listen (max ~6 s)
                    if proc.poll() is not None or port_open("127.0.0.1", inner, 0.2):
                        break
                    time.sleep(0.1)
                if proc.poll() is not None or not port_open("127.0.0.1", inner, 0.5):
                    time.sleep(0.1)
                    tail = "\n".join(list(self.log)[-5:]) or f"exit code {proc.poll()}"
                    raise RuntimeError("dufs failed to start:\n" + tail)
            self.watcher = ShareWatcher(self.items, on_change=self.on_change).start()
            self.proxy = ShareProxy(self.port, None, AUTH_USER, self.pin, self.on_event, self.on_transfer,
                                    watcher=self.watcher, label=self.name, tree=tree, backends=backends,
                                    inner_auth="Basic " + base64.b64encode(f"{AUTH_USER}:{secret}".encode()).decode()
                                    ).start(binds)
            self.proxy.e2e_enabled = self.e2e
            if self._stopped:                             # stop() came in while the proxy was starting
                raise RuntimeError("Sharing was stopped before it finished starting.")
        except OSError as e:
            self.stop()
            raise RuntimeError(f"Could not start sharing on port {self.port} ({e.strerror or e}).")
        except Exception:
            self.stop()
            raise
        threading.Thread(target=self._ticker, daemon=True).start()
        return self

    def _read(self, proc):
        try:
            for line in proc.stdout:                      # keep draining so dufs never blocks on its log
                self.log.append(line.strip())
        except Exception:
            pass

    def _ticker(self):
        while self.alive():
            time.sleep(1)
            if self.proxy:
                self.proxy.tick()

    def alive(self):
        return bool(self.procs and all(p.poll() is None for p in self.procs) and self.proxy and self.proxy.httpd)

    def update_items(self, items):
        """Replace a live share's selected items without closing its public listener."""
        items = list(dict.fromkeys(items))
        tree = ShareTree(items)
        with self._items_lock:
            if self._stopped or not self.proxy:
                raise RuntimeError("This share is no longer running.")
            if not tree.mounts:
                self.proxy.tree = tree
                self.proxy.share_state = (tree, self.proxy.backends)
                self.items = items
                self.watcher.update_items(items)
                return
            backends = dict(self.proxy.backends)
            for root in tree.roots():
                if root in backends:
                    continue
                inner = free_port()
                proc = subprocess.Popen([self.dufs, root, "--bind", "127.0.0.1", "--port", str(inner)],
                                        cwd=self.tmp, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                        creationflags=NOWIN)
                self.procs.append(proc)
                _track_child(proc)
                threading.Thread(target=self._read, args=(proc,), daemon=True).start()
                for _ in range(60):
                    if proc.poll() is not None or port_open("127.0.0.1", inner, 0.2):
                        break
                    time.sleep(0.1)
                if proc.poll() is not None or not port_open("127.0.0.1", inner, 0.5):
                    raise RuntimeError("Could not add the selected item to the active share.")
                backends[root] = inner
            self.proxy.tree = tree
            self.proxy.backends = backends
            self.proxy.share_state = (tree, backends)
            self.items = items
            self.watcher.update_items(items)

    def stop(self):
        with self._items_lock:
            self._stopped = True
            try:
                if self.watcher:
                    self.watcher.stop()
                if self.proxy:
                    self.proxy.stop()
            finally:                                      # the dufs processes must end even if the above raised
                stop_processes(self.procs)                # terminate, wait, then kill any that ignore it
                if self.tmp:
                    shutil.rmtree(self.tmp, ignore_errors=True)   # remove only after its dufs children exit
                    self.tmp = None


# ------------------------------------------------------------------ history
class History:
    """Persistent 'sent' / 'received' logs (history.json in the existing app config folder)."""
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
    ap = argparse.ArgumentParser(description="PasSend headless sender")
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
        print(f"\n  PasSend address : {ip}:{a.port}\n  Phone browser      : http://{ip}:{a.port}/")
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
