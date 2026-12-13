"""
Handova automatic internet-sharing setup + diagnostics (no GUI code in here).

What it does for one running share, in order, reporting each step as it goes:

  1. server    the share is really listening on its port
  2. firewall  an inbound Windows Firewall rule exists (asks the app to add it)
  3. router    asks the router (UPnP / IGD) to forward the TCP port, with several fallbacks
  4. nat       compares the router's WAN address with the public IP to spot CGNAT / double NAT
  5. internet  asks an outside service whether the port is reachable from the internet
  6. tunnel    when direct access is impossible (CGNAT, no UPnP ...): a free public https link, either
               Cloudflare "trycloudflare.com" (cloudflared, downloaded once; the default) or SSH (the
               OpenSSH client already in Windows, nothing to download). If the download fails, SSH is used.

Also here: install_dufs() (downloads dufs when it is missing) and Tailscale detection.

Everything is standard library, runs in worker threads and never touches Tk.
"""
import hashlib
import ipaddress
import json
import os
import platform
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

from .transfer import fw_supported, port_open, public_ip, tailscale_status
from ..utils.config import config_dir

OK, WARN, FAIL, SKIP, RUN, WAIT, INFO = "ok", "warn", "fail", "skip", "run", "wait", "info"

STEPS = (("server", "Share server"),
         ("firewall", "Windows Firewall"),
         ("router", "Router port forwarding"),
         ("nat", "Connection type"),
         ("internet", "Internet reachability"),
         ("tunnel", "Public link"))

# The steps the app shows. Router port forwarding / NAT / internet tests are no longer offered (most ISPs use CGNAT now);
# the engine for them below is kept only so old callers and tests keep working.
UI_STEPS = ("server", "firewall", "tunnel")

SHORT = {"server": "Server", "firewall": "Firewall", "router": "Router", "nat": "Network",
         "internet": "Internet", "tunnel": "Public link"}

_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")


# ---------------------------------------------------------------- report
class Step:
    def __init__(self, key, title):
        self.key, self.title = key, title
        self.state, self.detail, self.error, self.fix = WAIT, "Waiting…", "", ""


class Report:
    """The live result of the setup for one share. Written by worker threads, read by the UI."""

    def __init__(self, port, name=""):
        self.port, self.name = port, name
        self.steps = {k: Step(k, t) for k, t in STEPS}
        self.public_ip = None
        self.wan_ip = None
        self.local_ip = None              # LAN address of the adapter that reaches the router
        self.chosen_host = None           # the address the person picked in the "Your address" box
        self.tailscale_ip = None
        self.tunnel_url = None
        self.remote_seen = False          # a client from a public address really connected
        self.running = False
        self.started = time.time()
        self.log = []
        self._saved = {}                  # step key -> its real result, while a public link makes it moot

    def set(self, key, state, detail="", error="", fix=""):
        s = self.steps[key]
        s.state, s.detail, s.error, s.fix = state, detail, error, fix
        self._saved.pop(key, None)
        self.log.append(f"{time.strftime('%H:%M:%S')}  [{state.upper():4}] {s.title}: {detail}"
                        + (f"\n            {error}" if error else ""))

    def demote(self, key, state, detail, fix=""):
        """Show a failed step as plain information because the public link makes it beside the point.
        The real result is kept (and still appears in the copied report) until restore()."""
        s = self.steps[key]
        if key not in self._saved:
            self._saved[key] = (s.state, s.detail, s.error, s.fix)
        real = self._saved[key]
        s.state, s.detail, s.fix = state, detail, fix
        s.error = "" if real[1] == detail else f"Direct result was: [{real[0].upper()}] {real[1]}"
        self.log.append(f"{time.strftime('%H:%M:%S')}  [{state.upper():4}] {s.title}: {detail}  ({s.error})")

    def restore(self, key):
        if key in self._saved:
            s = self.steps[key]
            s.state, s.detail, s.error, s.fix = self._saved.pop(key)

    def ordered(self):
        return [self.steps[k] for k, _ in STEPS]

    def problems(self):
        """Steps that failed or warned (skipped / waiting / running ones are not problems)."""
        return [s for s in self.ordered() if s.state in (FAIL, WARN)]

    def step_text(self, s):
        lines = [f"[{s.state.upper()}] {s.title}: {s.detail}"]
        if s.error:
            lines.append("    error: " + s.error.replace("\n", "\n           "))
        if s.fix:
            lines.append("    fix:   " + s.fix)
        return "\n".join(lines)

    def error_text(self):
        """Just the things that went wrong, ready to paste into a message."""
        bad = self.problems()
        if not bad:
            return ""
        head = f"Handova  ·  share “{self.name}” (port {self.port})  ·  {time.strftime('%Y-%m-%d %H:%M:%S')}"
        return head + "\n\n" + "\n\n".join(self.step_text(s) for s in bad)

    def all_text(self, extra=None):
        """A plain-text report people can paste into a message when asking for help."""
        lines = ["Handova sharing report", time.strftime("%Y-%m-%d %H:%M:%S"),
                 f"System: {platform.platform()}",
                 f"Share: {self.name}  ·  port {self.port}",
                 f"Public IP: {self.public_ip or 'unknown'}   Router WAN IP: {self.wan_ip or 'unknown'}   "
                 f"Local IP: {self.local_ip or 'unknown'}"]
        if self.tailscale_ip:
            lines.append(f"Tailscale IP: {self.tailscale_ip}")
        if self.tunnel_url:
            lines.append(f"Public link: {self.tunnel_url}")
        lines.append("")
        lines += [self.step_text(s) for s in self.ordered()]
        if extra:
            lines += ["", extra]
        if self.log:
            lines += ["", "Log:"] + self.log[-60:]
        return "\n".join(lines)


# ---------------------------------------------------------------- small helpers
def is_public(ip):
    try:
        return ipaddress.ip_address(ip).is_global
    except ValueError:
        return False


def is_cgnat(ip):
    try:
        return ipaddress.ip_address(ip) in _CGNAT_NET
    except ValueError:
        return False


def local_ipv4s():
    """Every usable LAN address of this PC (the one that routes to the internet first)."""
    ips = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("203.0.113.1", 9))             # no packet is sent; just asks the OS for the route
        ips.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        import psutil
        for addrs in psutil.net_if_addrs().values():
            for a in addrs:
                if a.family == socket.AF_INET:
                    ips.append(a.address)
    except Exception:
        try:
            ips += [i[4][0] for i in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
        except OSError:
            pass
    out = []
    for ip in ips:
        if ip.startswith(("127.", "169.254.", "0.")) or is_cgnat(ip) or ip in out:
            continue
        out.append(ip)
    return out


def primary_local_ip():
    ips = local_ipv4s()
    return ips[0] if ips else None


def _http(url, data=None, headers=None, timeout=4, method=None):
    """LAN / test requests: never through a proxy (we are talking to the router or testing reachability)."""
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    with _NO_PROXY.open(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def download(url, dest, progress=None, timeout=60):
    """Stream `url` to `dest` (through a .part file, so a half download never looks finished).
    progress(done_bytes, total_bytes_or_0) is called while it runs. Uses the system proxy settings."""
    part = dest + ".part"
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "Handova"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r, open(part, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = r.read(1 << 16)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
            if total and done < total:
                raise OSError(f"download ended early ({done} of {total} bytes)")
        os.replace(part, dest)
    finally:
        if os.path.exists(part):
            try:
                os.remove(part)
            except OSError:
                pass
    return dest


def _fetch_text(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "Handova"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


class Throttle:
    """Wrap a progress callback so the UI is not flooded (at most one call per `every` seconds)."""

    def __init__(self, fn, every=0.25):
        self.fn, self.every, self.last = fn, every, 0.0

    def __call__(self, done, total):
        now = time.time()
        if self.fn and (now - self.last >= self.every or (total and done >= total)):
            self.last = now
            self.fn(done, total)


def fmt_bytes(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


# ---------------------------------------------------------------- requirement: dufs
DUFS_RELEASE = "https://api.github.com/repos/sigoden/dufs/releases/latest"   # (module variable so tests can point it elsewhere)


class InstallError(Exception):
    pass


def bin_dir():
    """Writable helper directory: beside the executable when frozen, package-local in development."""
    if getattr(sys, "frozen", False):
        preferred = Path(sys.executable).resolve().parent / "bin"
    else:
        # netsetup.py -> windows/core -> windows -> project root
        preferred = Path(__file__).resolve().parents[2] / "windows" / "bin"

    def writable(path):
        try:
            path.mkdir(parents=True, exist_ok=True)
            probe = path / ".handova-write-check"
            probe.write_bytes(b"")
            probe.unlink()
            return path
        except OSError:
            return None

    result = writable(preferred)
    if result:
        return str(result)
    if os.name == "nt":
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        fallback = local / "Handova" / "bin"
    else:
        fallback = Path.home() / ".local" / "share" / "Handova" / "bin"
    result = writable(fallback)
    if not result:
        raise InstallError(f"Handova cannot write its helper directory: {preferred} or {fallback}")
    return str(result)


def tools_dir():
    """Compatibility alias for the portable helper directory."""
    return bin_dir()


def dufs_target():
    return os.path.join(bin_dir(), "dufs.exe" if os.name == "nt" else "dufs")


def legacy_tools_dir():
    """Location used by older Handova builds; read only for migration compatibility."""
    return os.path.join(str(config_dir()), "tools")


def _dufs_asset_suffix():
    m = platform.machine().lower()
    arch = {"amd64": "x86_64", "x86_64": "x86_64", "arm64": "aarch64", "aarch64": "aarch64",
            "x86": "i686", "i386": "i686", "i686": "i686"}.get(m)
    if os.name != "nt" or not arch:
        raise InstallError(f"There is no automatic dufs download for this system ({sys.platform} / {m}). "
                           "Install dufs yourself and use “Locate dufs…”.")
    return f"-{arch}-pc-windows-msvc.zip"


def install_dufs(progress=None):
    """Download the official dufs release from GitHub into Handova's portable bin folder.
    -> (path, version_text, checksum_verified). Raises InstallError with a readable message."""
    suffix = _dufs_asset_suffix()
    tmp = tempfile.mkdtemp(prefix="handova-dufs-")
    try:
        try:
            release = json.loads(_fetch_text(DUFS_RELEASE))
            asset = next(a for a in release["assets"] if a["name"].endswith(suffix))
            archive = download(asset["browser_download_url"], os.path.join(tmp, "dufs.zip"), Throttle(progress))
        except Exception as e:
            raise InstallError(f"Could not download dufs from GitHub\n{type(e).__name__}: {e}\n"
                               "Check your internet connection (or a proxy / antivirus blocking the download).")
        digest = str(asset.get("digest") or "")
        verified = digest.startswith("sha256:")
        if verified:
            h = hashlib.sha256()
            with open(archive, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            if h.hexdigest() != digest[7:].lower():
                raise InstallError("The downloaded dufs failed its security checksum, so it was NOT installed. "
                                   "Try again; if it keeps happening, your network may be altering downloads.")
        target = dufs_target()
        staged = target + ".new"
        try:
            with zipfile.ZipFile(archive) as z:
                member = next((n for n in z.namelist() if n.rsplit("/", 1)[-1] == "dufs.exe"), None)
                if not member:
                    raise InstallError("The downloaded archive does not contain dufs.exe.")
                with z.open(member) as src, open(staged, "wb") as dst:
                    shutil.copyfileobj(src, dst)
        except zipfile.BadZipFile:
            raise InstallError("The downloaded dufs file is damaged. Try again.")
        try:
            os.replace(staged, target)
        except OSError as e:
            raise InstallError(f"Could not save dufs to {target}\n{e}\n(Is a share running with the old copy? Stop it and retry.)")
        return target, release.get("tag_name") or "latest", verified
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- UPnP / IGD
class UPnPError(Exception):
    def __init__(self, code, desc, action=""):
        self.code, self.desc, self.action = code, desc, action
        super().__init__(f"{action or 'UPnP'} failed: error {code} {desc}".strip())


class MappingError(Exception):
    pass


_ST = ("urn:schemas-upnp-org:device:InternetGatewayDevice:1",
       "urn:schemas-upnp-org:device:InternetGatewayDevice:2",
       "urn:schemas-upnp-org:service:WANIPConnection:1",
       "upnp:rootdevice")


def _ssdp_one(bind_ip, timeout, out, errors):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        if bind_ip != "0.0.0.0":                         # leave through THIS adapter, not whichever Windows prefers
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(bind_ip))
        s.bind((bind_ip, 0))
        s.settimeout(0.4)
        for st in _ST:
            msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\n"
                   f"MX: 2\r\nST: {st}\r\n\r\n").encode()
            for _ in range(2):
                s.sendto(msg, ("239.255.255.250", 1900))
        end = time.time() + timeout
        while time.time() < end:
            try:
                data, _addr = s.recvfrom(65507)
            except socket.timeout:
                continue
            except OSError:
                break
            m = re.search(rb"(?im)^location:\s*(\S+)", data)
            if m:
                out.append((m.group(1).decode(), bind_ip))
    except OSError as e:
        errors.append(f"{bind_ip}: {e}")
    finally:
        s.close()


def discover_gateways(timeout=3.0):
    """Ask every LAN adapter for UPnP gateways. Returns ([(location_url, our_ip), ...], [errors], [ips tried])."""
    ips = local_ipv4s() or ["0.0.0.0"]
    found, errors, threads = [], [], []
    for ip in ips:
        t = threading.Thread(target=_ssdp_one, args=(ip, timeout, found, errors), daemon=True)
        t.start()
        threads.append(t)
    for t in threads:
        t.join(timeout + 1)
    uniq = []
    for item in found:
        if item not in uniq:
            uniq.append(item)
    return uniq, errors, ips


def _strip_ns(xml_text):
    return re.sub(r'\sxmlns(:\w+)?="[^"]+"', "", xml_text)


def describe_gateway(location):
    """Return [(service_type, absolute_control_url)] for the WAN connection services of a gateway."""
    root = ET.fromstring(_strip_ns(_http(location)))
    base = (root.findtext("URLBase") or location).strip()
    found = []
    for svc in root.iter("service"):
        st = (svc.findtext("serviceType") or "").strip()
        ctl = (svc.findtext("controlURL") or "").strip()
        if ctl and ("WANIPConnection" in st or "WANPPPConnection" in st):
            found.append((st, urllib.parse.urljoin(base, ctl)))
    found.sort(key=lambda x: ("WANIPConnection:2" not in x[0], "WANIP" not in x[0]))
    return found


def soap(control_url, service, action, args=None, timeout=5):
    inner = "".join(f"<{k}>{v}</{k}>" for k, v in (args or {}).items())
    body = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            f'<u:{action} xmlns:u="{service}">{inner}</u:{action}></s:Body></s:Envelope>')
    headers = {"Content-Type": 'text/xml; charset="utf-8"', "SOAPAction": f'"{service}#{action}"'}
    try:
        return _http(control_url, body.encode(), headers, timeout, "POST")
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8", "replace")
        code = re.search(r"<errorCode>\s*(\d+)", text)
        desc = re.search(r"<errorDescription>\s*([^<]*)", text)
        raise UPnPError(code.group(1) if code else str(e.code), desc.group(1).strip() if desc else e.reason, action)


class RouterMapping:
    """Opens (and later removes) one TCP port forward on the router. Same open()/close() shape as before."""

    # A renewable 2-hour lease first: if Handova is killed or the PC crashes, the router drops the
    # forward by itself instead of leaving the port open forever. Routers that only accept
    # permanent mappings (UPnP error 725) get a permanent one, which close() removes.
    LEASES = (7200, 0)

    def __init__(self, port, name):
        self.port, self.name = int(port), name
        self.external_ip = None
        self.local_ip = None
        self.gateway = None
        self.adopted = False
        self._ctl = self._svc = None
        self._lease = 0
        self._stop = threading.Event()
        self.opened = False

    # -- discovery + AddPortMapping
    def open(self):
        gws, errors, tried = discover_gateways()
        if not gws:
            extra = ("; " + "; ".join(errors[:2])) if errors else ""
            raise MappingError(
                f"No UPnP router responded (asked on {len(tried)} network adapter(s): {', '.join(tried)}){extra}. "
                "UPnP may be turned off in the router, blocked by it, or the router isn't the first device "
                "behind your ISP.")
        problems = []
        for location, ours in gws:
            host = urllib.parse.urlparse(location).hostname
            try:
                services = describe_gateway(location)
            except Exception as e:
                problems.append(f"{host}: could not read router description ({e})")
                continue
            if not services:
                problems.append(f"{host}: no WAN connection service in its UPnP description")
                continue
            for svc, ctl in services:
                try:
                    self._try_service(svc, ctl, ours, host)
                    return
                except UPnPError as e:
                    problems.append(f"{host}: {e}")
                except Exception as e:
                    problems.append(f"{host}: {type(e).__name__}: {e}")
        raise MappingError("The router refused to forward the port.\n" + "\n".join(problems))

    def _try_service(self, svc, ctl, ours, host):
        try:
            ext = re.search(r"<NewExternalIPAddress>([^<]*)", soap(ctl, svc, "GetExternalIPAddress"))
            self.external_ip = ext.group(1).strip() if ext and ext.group(1).strip() else None
        except Exception:
            self.external_ip = None
        existing = self._entry(ctl, svc)
        if existing:
            if existing.get("client") == ours:
                self._set(ctl, svc, ours, host, 0, adopted=True)       # left over from an earlier run
                return
            raise UPnPError("718", f"port {self.port} is already forwarded to {existing.get('client')}", "AddPortMapping")
        last = None
        for lease in self.LEASES:
            try:
                soap(ctl, svc, "AddPortMapping", {
                    "NewRemoteHost": "", "NewExternalPort": self.port, "NewProtocol": "TCP",
                    "NewInternalPort": self.port, "NewInternalClient": ours, "NewEnabled": 1,
                    "NewPortMappingDescription": self.name[:60] or "Handova", "NewLeaseDuration": lease})
                self._set(ctl, svc, ours, host, lease)
                return
            except UPnPError as e:
                last = e
        raise last

    def _entry(self, ctl, svc):
        try:
            text = soap(ctl, svc, "GetSpecificPortMappingEntry",
                        {"NewRemoteHost": "", "NewExternalPort": self.port, "NewProtocol": "TCP"})
        except Exception:
            return None
        m = re.search(r"<NewInternalClient>([^<]*)", text)
        return {"client": m.group(1).strip()} if m else None

    def _set(self, ctl, svc, ours, host, lease, adopted=False):
        self._ctl, self._svc, self.local_ip, self.gateway = ctl, svc, ours, host
        self._lease, self.adopted, self.opened = lease, adopted, True
        if lease:
            threading.Thread(target=self._renew, args=(ours,), daemon=True).start()

    def _renew(self, ours):
        while not self._stop.wait(self._lease * 0.4):
            try:
                soap(self._ctl, self._svc, "AddPortMapping", {
                    "NewRemoteHost": "", "NewExternalPort": self.port, "NewProtocol": "TCP",
                    "NewInternalPort": self.port, "NewInternalClient": ours, "NewEnabled": 1,
                    "NewPortMappingDescription": self.name[:60] or "Handova", "NewLeaseDuration": self._lease})
            except Exception:
                pass

    def close(self):
        """Remove the forward. True when the router confirms (or it was never opened)."""
        self._stop.set()
        if not self.opened:
            return True
        try:
            soap(self._ctl, self._svc, "DeletePortMapping",
                 {"NewRemoteHost": "", "NewExternalPort": self.port, "NewProtocol": "TCP"})
        except UPnPError as e:
            if e.code == "714":                          # NoSuchEntryInArray: already gone
                self.opened = False
                return True
            return False
        except Exception:
            return False
        self.opened = False
        return True


# ---------------------------------------------------------------- internet reachability
def check_reachable(ip, port, timeout=8):
    """Is `port` open from the internet? -> (True|False|None, detail). None = couldn't confirm."""
    try:
        data = json.loads(_http(f"https://ifconfig.co/port/{port}", headers={"Accept": "application/json",
                                                                           "User-Agent": "Handova"},
                                timeout=timeout))
        if data.get("reachable") is True:
            return True, "An outside server connected to your share successfully."
        if data.get("reachable") is False:
            st = data.get("status") or "closed"
            return False, f"An outside server could not connect to port {port} ({st})."
        outside_err = "unexpected reply"
    except Exception as e:
        outside_err = f"{type(e).__name__}: {e}"
    try:                                                   # fallback: knock on our own public address
        socket.create_connection((ip, port), 3).close()
        return None, ("The public address answers from inside your own network, but the outside test service "
                      f"was unavailable ({outside_err}), so this isn't proof. Try from mobile data.")
    except OSError:
        return None, f"Could not run an outside test ({outside_err}). Try opening the address from another network."


def verify_url(url, tries=8, wait=2.5, timeout=8):
    """Does the public tunnel link answer? Any HTTP reply (even 401 'PIN required') means yes.
    -> (True|False, detail)"""
    last = ""
    for i in range(tries):
        # Direct first; then through the system proxy / VPN settings, because a PC that only reaches the web
        # through a proxy can never confirm the link with a proxy-less request (the link itself may be fine).
        for via_proxy in (False, True):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Handova"})
                opener = urllib.request.build_opener() if via_proxy else _NO_PROXY
                with opener.open(req, timeout=timeout) as r:
                    r.read(1)
                return True, "The link answered."
            except urllib.error.HTTPError as e:
                if e.code < 500:                            # 401 = our PIN prompt = the tunnel works
                    return True, f"The link answered (HTTP {e.code})."
                last = f"HTTP {e.code}"
            except Exception as e:
                last = f"{type(e).__name__}: {e}"
                if not via_proxy and not urllib.request.getproxies():
                    break                                   # no proxy configured: a second try would be identical
        time.sleep(wait)
    return False, last


# ---------------------------------------------------------------- orchestration
def nat_summary(wan, public):
    """-> (state, detail, fix) comparing the router's WAN address with the public IP."""
    if not public:
        return WARN, "Could not look up your public IP (offline?).", "Check the internet connection and re-check."
    if wan and is_cgnat(wan):
        return FAIL, (f"CGNAT: your router's WAN address is {wan} (carrier-grade NAT), your public IP "
                      f"{public} is shared with other customers."), \
            "Direct port forwarding cannot work on this connection. A free public link works around it."
    if wan and not is_public(wan):
        return FAIL, (f"Double NAT: your router's WAN address is {wan}, which is private. "
                      f"Another router/modem sits between it and the internet."), \
            "Put the first modem in bridge mode, forward the port on it too, or use a public link / Tailscale."
    if wan and wan != public:
        return WARN, (f"Router WAN {wan} differs from the public IP {public}. Either a VPN is active on this PC "
                      "or your ISP is translating the connection."), \
            "Turn off any VPN and re-check. If it stays like this, use a public link / Tailscale."
    if wan:
        return OK, f"Direct public IP ({public}). Port forwarding can work.", ""
    return WARN, f"Public IP is {public}, but the router did not report its WAN address, so CGNAT can't be ruled out.", \
        "If the outside test fails, your ISP probably uses CGNAT. A free public link works around it."


# ---------------------------------------------------------------- Cloudflare quick tunnel (public link)
class TunnelError(Exception):
    retryable = True                                    # False: trying again cannot help (nothing to run it with)


class HelperUnavailable(TunnelError):
    """The tunnel program is missing and could not be downloaded (or is not offered for this system)."""


class UnsupportedHelper(HelperUnavailable):
    """No tunnel program exists for this system, so retrying is pointless."""
    retryable = False


class _ProcessTunnel:
    """A public-link helper program we start and watch. Subclasses say which program, how to call it and how
    to recognise the address it prints."""

    NAME = "tunnel"                                     # shown in error messages
    URL_RE = None                                       # regex whose first match in the output is the public link
    visitor_header = None                               # header in which the link's edge reports the visitor's IP

    def __init__(self, port):
        self.port, self.url, self.proc = int(port), None, None
        self.tail = []
        self.registered = False                         # the helper reported an established connection to its service
        self._stopped = False                           # set by stop(): a start still in flight must not leave a process
        self._plock = threading.Lock()

    def ensure_binary(self, progress=None):
        raise NotImplementedError

    def discard_binary(self, exe):
        """The program could not be launched: drop our own copy so the next attempt gets a fresh one.
        True when a damaged copy was removed (and a re-download can help)."""
        return False

    def command(self, exe):
        raise NotImplementedError

    def accept_url(self, url):
        return True

    def start(self, progress=None, status=None, timeout=60):
        self.url, self.tail, self.registered = None, [], False
        exe = self.ensure_binary(progress)
        if self._stopped:
            raise TunnelError("Stopped.")
        if status:
            status("Starting the tunnel…")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            with self._plock:                           # serialize launch with stop() so stop cannot race past Popen
                if self._stopped:
                    raise TunnelError("Stopped.")
                proc = subprocess.Popen(
                    self.command(exe), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, errors="replace", creationflags=flags)
                self.proc = proc
        except OSError as e:
            err = TunnelError(f"Could not start {self.NAME}: {e}\n"
                              "Antivirus software sometimes blocks it. Allow it, then try again.")
            err.bad_binary = self.discard_binary(exe)
            raise err
        found = threading.Event()

        def reader():
            for line in proc.stdout:
                self.tail = (self.tail + [line.rstrip()])[-12:]
                if "registered tunnel connection" in line.lower():
                    self.registered = True
                if self.url:
                    continue
                for m in self.URL_RE.finditer(line):
                    if self.accept_url(m.group(0)):
                        self.url = m.group(0)
                        found.set()
                        break
            found.set()                                     # process ended
        threading.Thread(target=reader, daemon=True).start()
        found.wait(timeout)
        if not self.url:
            tail = "\n".join(self.tail[-6:])
            self.stop()
            raise TunnelError("The tunnel did not come up" + (" (timed out)." if not tail else ".")
                              + ("\n" + tail if tail else ""))
        return self.url

    def alive(self):
        return bool(self.proc and self.proc.poll() is None)

    def stop(self):
        with self._plock:
            self._stopped = True
            p, self.proc, self.url = self.proc, None, None
        self._end(p)

    @staticmethod
    def _end(p):
        """Terminate the process, wait for it, and kill it if it does not go."""
        if p and p.poll() is None:
            try:
                p.terminate()
                p.wait(3)
            except Exception:
                try:
                    p.kill()
                    p.wait(2)
                except Exception:
                    pass


class QuickTunnel(_ProcessTunnel):
    """Free https://xxxx.trycloudflare.com link that forwards to the local share. No router, no account,
    works behind CGNAT. cloudflared is downloaded once into Handova's portable bin folder."""

    BASE = "https://github.com/cloudflare/cloudflared/releases/latest/download/"
    NAME = "cloudflared"
    URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
    visitor_header = "CF-Connecting-IP"

    # -- the helper program
    @classmethod
    def exe_path(cls):
        return os.path.join(bin_dir(), "cloudflared.exe" if os.name == "nt" else "cloudflared")

    @classmethod
    def find(cls):
        local = cls.exe_path()
        if os.path.isfile(local):
            return local
        legacy = os.path.join(legacy_tools_dir(), "cloudflared.exe" if os.name == "nt" else "cloudflared")
        if os.path.isfile(legacy):
            try:
                shutil.copy2(legacy, local)
                return local
            except OSError:
                return legacy
        return shutil.which("cloudflared")

    @classmethod
    def asset_name(cls):
        m = platform.machine().lower()
        arch = {"amd64": "amd64", "x86_64": "amd64", "arm64": "amd64" if sys.platform == "win32" else "arm64",
                "aarch64": "arm64", "x86": "386", "i386": "386", "i686": "386"}.get(m)
        if sys.platform == "win32" and arch:
            return f"cloudflared-windows-{arch}.exe"      # Windows on ARM runs the amd64 build
        if sys.platform.startswith("linux") and arch:
            return f"cloudflared-linux-{arch}"
        raise UnsupportedHelper("Automatic public-link download isn't supported on this system. "
                                "Install cloudflared yourself and put it on PATH.")

    @staticmethod
    def _looks_valid(path):
        try:
            with open(path, "rb") as f:
                magic = f.read(4)
            if os.name != "nt" and magic.startswith(b"#!"):
                return os.access(path, os.X_OK)       # also allow executable wrappers used on Unix-like systems
            good = magic[:2] == b"MZ" if os.name == "nt" else magic == b"\x7fELF"
            return good and os.path.getsize(path) >= 1_000_000
        except OSError:
            return False

    @classmethod
    def _is_ours(cls, path):
        return os.path.normcase(os.path.abspath(path)) == os.path.normcase(os.path.abspath(cls.exe_path()))

    def discard_binary(self, exe):
        cls = type(self)
        if not cls._is_ours(exe):                       # a cloudflared the person installed themselves: leave it
            return False
        _silent_remove(exe)
        return not os.path.exists(exe)

    def ensure_binary(self, progress=None):
        cls = type(self)
        found = cls.find()
        if found and (not cls._is_ours(found) or cls._looks_valid(found)):
            return found
        if found:                                       # our copy is truncated or not a program: fetch a fresh one
            _silent_remove(found)
        asset = cls.asset_name()
        target = cls.exe_path()
        try:
            download(cls.BASE + asset, target, progress)
            if not cls._looks_valid(target):
                raise HelperUnavailable("The downloaded cloudflared file looks damaged or incomplete.")
            if os.name != "nt":
                os.chmod(target, 0o755)
        except TunnelError:
            _silent_remove(target)
            raise
        except Exception as e:
            _silent_remove(target)
            raise HelperUnavailable(f"Could not download the public-link helper (cloudflared) from GitHub.\n"
                                    f"{type(e).__name__}: {e}\n"
                                    "Check your internet connection, or whether antivirus / a proxy blocks it.")
        return target

    def command(self, exe):
        return [exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.port}"]

    @classmethod
    def reap_orphans(cls):
        """Stop cloudflared copies left behind by an earlier Handova that was killed. Only touches OUR copy."""
        try:
            import psutil
        except Exception:
            return 0
        mine, found = os.path.normcase(os.path.abspath(cls.exe_path())), []
        for p in psutil.process_iter(["exe"]):
            try:
                exe = p.info.get("exe")
                if exe and os.path.normcase(os.path.abspath(exe)) == mine:
                    found.append(p)
            except Exception:
                pass
        _terminate_and_wait(found)
        return len(found)


class SshTunnel(_ProcessTunnel):
    """Public https link through the OpenSSH client that ships with Windows 10/11, so nothing is downloaded.
    It asks localhost.run to forward a random https address to the local share (no account, no key)."""

    HOST, USER = "localhost.run", "nokey"
    NAME = "ssh"
    URL_RE = re.compile(r"https://[a-z0-9][a-z0-9-]*\.(?:lhr\.life|localhost\.run)\b", re.I)
    visitor_header = "X-Forwarded-For"
    _NOT_LINKS = {"admin", "www", "docs", "localhost"}   # pages the service prints about itself

    @classmethod
    def known_hosts(cls):
        return os.path.join(config_dir(), "tunnel_known_hosts").replace("\\", "/")   # Handova's own file

    @classmethod
    def find(cls):
        found = shutil.which("ssh")
        if found:
            return found
        root = os.environ.get("SystemRoot")
        if root:
            builtin = os.path.join(root, "System32", "OpenSSH", "ssh.exe")
            if os.path.isfile(builtin):
                return builtin
        return None

    def ensure_binary(self, progress=None):
        found = self.find()
        if not found:
            raise UnsupportedHelper(
                "The SSH client is not installed on this PC.\n"
                "On Windows: Settings > System > Optional features > Add a feature > OpenSSH Client.")
        return found

    def accept_url(self, url):
        return url.split("//", 1)[1].split(".", 1)[0].lower() not in self._NOT_LINKS

    def command(self, exe):
        return [exe, "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
                "-o", f"UserKnownHostsFile={self.known_hosts()}",
                "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=3",
                "-o", "ExitOnForwardFailure=yes", "-o", "ConnectTimeout=20",
                "-R", f"80:127.0.0.1:{self.port}", f"{self.USER}@{self.HOST}"]

    @classmethod
    def reap_orphans(cls):
        """Stop ssh tunnels left behind by an earlier Handova. Only ours: they carry our known_hosts file."""
        try:
            import psutil
        except Exception:
            return 0
        marker, found = cls.known_hosts(), []
        for p in psutil.process_iter(["cmdline"]):
            try:
                if any(marker in arg for arg in (p.info.get("cmdline") or [])):
                    found.append(p)
            except Exception:
                pass
        _terminate_and_wait(found)
        return len(found)


def _terminate_and_wait(procs, grace=3):
    """psutil processes: ask them to exit, wait a moment, then kill whatever is left."""
    import psutil
    for p in procs:
        try:
            p.terminate()
        except Exception:
            pass
    try:
        _, alive = psutil.wait_procs(procs, timeout=grace)
    except Exception:
        alive = procs
    for p in alive:
        try:
            p.kill()
        except Exception:
            pass
    if alive:
        try:
            psutil.wait_procs(alive, timeout=2)
        except Exception:
            pass


def _silent_remove(path):
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


# ---------------------------------------------------------------- Tailscale
def tailscale_installed():
    if shutil.which("tailscale"):
        return True
    return any(os.path.isfile(os.path.join(base, "Tailscale", "tailscale.exe"))
               for base in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")) if base)


def install_tailscale():
    """Open winget in its own window to install Tailscale (it needs a sign-in afterwards)."""
    if not shutil.which("winget"):
        raise InstallError("winget isn't available on this PC. Download Tailscale from tailscale.com/download.")
    subprocess.Popen(["winget", "install", "-e", "--id", "Tailscale.Tailscale",
                      "--accept-source-agreements", "--accept-package-agreements"],
                     creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))


# ---------------------------------------------------------------- the checklist runner
class AutoSetup:
    """Runs the whole checklist for one share. hooks (all optional, called from the worker thread):

        ensure_firewall() -> (ok, detail)     add/confirm the Windows Firewall rule (may block while UAC shows)
        is_live() -> bool                     False once the share was stopped: abort quietly
        changed()                             something in the report changed: redraw
        legacy_mapping() -> object            fb_core's old UPnPPortMapping, used as a last fallback

    run(router=True, tunnel="auto"):
        router  try the router (UPnP) + the internet test
        hooks (optional): tunnel_provider() -> "cloudflare" | "ssh"; set_visitor_header(name)
        tunnel  "off"    never create a public link
                "auto"   create one only when direct access evidently can't work (CGNAT, no UPnP, closed port)
                "always" always create one
    """

    def __init__(self, report, hooks):
        self.r, self.h = report, hooks
        self.mapping = None
        self.tunnel = None
        self._lock = threading.RLock()                    # one action at a time (run / re-check / link)
        self._router_on, self._tunnel_mode = True, "auto"
        # Tunnel start/stop can be triggered from several places at once (the checklist running in its own
        # thread, the public-link switch, and the app closing). These guard against the races that used to
        # leave an orphaned cloudflared.exe running, or a stale tunnel that "won't come back" after flipping
        # the switch off then on quickly: _tunnel_lock protects self.tunnel itself, and every tunnel-start
        # captures _tunnel_gen up front so it can tell, even mid-flight, whether a stop() superseded it.
        self._tunnel_lock = threading.Lock()
        self._tunnel_gen = 0
        self._closed = threading.Event()                  # set by stop(): the share is tearing down for good
        self._verifying, self._verify_n, self._next_verify = False, 0, 0.0   # background "did it answer yet?" loop

    def _live(self):
        if self._closed.is_set():
            return False
        f = self.h.get("is_live")
        return f() if f else True

    def _chg(self):
        f = self.h.get("changed")
        if f:
            f()

    def _step(self, key, state, detail="", error="", fix=""):
        self.r.set(key, state, detail, error, fix)
        self._chg()

    # -- public actions
    def run(self, router=True, tunnel="auto", mapping=None):
        with self._lock:
            self._router_on, self._tunnel_mode = router, tunnel
            r = self.r
            r.running = True
            r.local_ip = primary_local_ip() or r.local_ip
            self._chg()
            try:
                self._server()
                self._firewall()
                if not self._live():
                    return
                if router:
                    self._router(mapping or self.mapping)
                    if not self._live():
                        return
                    self._nat()
                    self._internet()
                else:
                    for k in ("router", "nat", "internet"):
                        self._step(k, SKIP, "Not used: router port forwarding is not offered.")
                if not self._live():
                    return
                up = bool(self.tunnel and self.tunnel.alive())       # a link that is already running stays checked
                if r.steps["server"].state != FAIL and (tunnel == "always" or up or (tunnel == "auto" and self._needs_link())):
                    self._tunnel()
                else:
                    self._step("tunnel", SKIP, "Not used." if tunnel == "off" else "Not needed: direct access works.")
                self._tailscale()
            except Exception as e:                          # never let the checklist kill the app
                for s in r.ordered():
                    if s.state in (RUN, WAIT):
                        self._step(s.key, FAIL, "Setup stopped unexpectedly.", f"{type(e).__name__}: {e}")
            finally:
                r.running = False
                self._chg()

    def recheck(self):
        """Run everything again, keeping the router mapping and the public link that already exist."""
        self.run(self._router_on, self._tunnel_mode, self.mapping)

    def start_tunnel(self):
        """The 'Create public link' button."""
        with self._lock:
            self._tunnel_mode = "always"                     # a later re-check keeps the link the person asked for
            self.r.running = True
            self._chg()
            try:
                self._tunnel()
            except Exception as e:
                self._step("tunnel", FAIL, "Could not create the public link.", f"{type(e).__name__}: {e}")
            finally:
                self.r.running = False
                self._chg()

    def stop_tunnel(self):
        """The 'Stop public link' button/switch. Deliberately does NOT wait on the big checklist lock: a
        tunnel that is still being created (download in progress, waiting for its URL...) must die right
        away, not whenever that in-flight attempt happens to finish -- otherwise flipping the switch off
        then back on quickly lags, and the new link can fail to come up at all."""
        with self._tunnel_lock:
            self._tunnel_gen += 1                           # supersede any start already in flight
            t, self.tunnel = self.tunnel, None
        self._tunnel_mode = "off"                            # a re-check must not bring back a link that was stopped
        self.r.tunnel_url = None
        if t:
            t.stop()
        for k in ("nat", "internet"):                       # their real (failed) results matter again
            self.r.restore(k)
        self._step("tunnel", SKIP, "Stopped.")

    def check_tunnel(self):
        """Call regularly from the UI. True when the link died and the report changed."""
        t = self.tunnel
        if t and not t.alive() and self.r.tunnel_url:
            with self._tunnel_lock:
                if self.tunnel is t:
                    self.tunnel = None
            self.r.tunnel_url = None
            self._step("tunnel", FAIL, "The public link stopped.", "\n".join(t.tail[-6:]),
                       "Click “Create public link” to get a new one (the address changes each time).")
            return True
        self._maybe_reverify(t)
        return False

    REVERIFY_WAIT = (4, 8, 15, 30)                          # seconds between background re-checks, then every 30

    def _maybe_reverify(self, t):
        """A link that was created but did not answer yet is checked again by itself (Cloudflare can need a
        minute, and DNS caches may lag), instead of staying on "waiting" until the person clicks Re-check."""
        r = self.r
        if not (t and t is self.tunnel and t.alive() and t.url and r.tunnel_url == t.url):
            return
        if r.running or r.steps["tunnel"].state != WARN or self._verifying or time.time() < self._next_verify:
            return
        self._verifying = True
        gen, url = self._tunnel_gen, t.url

        def work():
            try:
                ok, d = verify_url(url, tries=2, wait=2, timeout=8)
                if gen != self._tunnel_gen or t is not self.tunnel or self._closed.is_set():
                    return
                if ok:
                    self._tunnel_result(url, True, d)
                else:
                    self._verify_n += 1
                    self._tunnel_result(url, False, d)
            except Exception:
                pass
            finally:
                wait = self.REVERIFY_WAIT[min(self._verify_n, len(self.REVERIFY_WAIT) - 1)]
                self._next_verify = time.time() + wait
                self._verifying = False
        threading.Thread(target=work, daemon=True).start()

    def stop(self):
        """Tear everything down. True when the router confirmed the port forward is gone."""
        self._closed.set()
        with self._tunnel_lock:
            self._tunnel_gen += 1                           # supersede any start already in flight
            t, self.tunnel = self.tunnel, None
        self.r.tunnel_url = None
        if t:
            t.stop()
        m, self.mapping = self.mapping, None
        return bool(m.close()) if m else True

    # -- steps
    def _needs_link(self):
        """True when direct access evidently can't work, so a public link is the way to get online."""
        st = self.r.steps
        if st["internet"].state == OK:
            return False
        if st["router"].state == OK and st["nat"].state in (OK, WARN) and st["internet"].state == WARN:
            return False                                   # port is open, the outside test just couldn't run
        return True

    def _server(self):
        r = self.r
        self._step("server", RUN, "Checking…")
        for _ in range(8):
            if port_open("127.0.0.1", r.port, 0.5):
                return self._step("server", OK, f"Listening on port {r.port}.")
            time.sleep(0.4)
        self._step("server", FAIL, f"Nothing is accepting connections on port {r.port}.",
                   "The share's local server did not answer.", "Stop and start the share, or pick another port.")

    def fix_firewall(self):
        """Run the firewall step again (e.g. after a local address was switched on)."""
        with self._lock:
            self._firewall()

    def _firewall(self):
        if not fw_supported():
            return self._step("firewall", SKIP, "Not needed on this system.")
        need = self.h.get("need_firewall")
        if need and not need():
            return self._step("firewall", SKIP, "Not needed: no local network address is switched on.")
        self._step("firewall", RUN, "Adding an inbound rule… (approve the Windows prompt if it appears)")
        ensure = self.h.get("ensure_firewall")
        try:
            ok, detail = ensure() if ensure else (False, "No firewall helper available.")
        except Exception as e:
            ok, detail = False, f"{type(e).__name__}: {e}"
        if ok:
            self._step("firewall", OK, f"Inbound rule for TCP {self.r.port} is active.")
        else:
            self._step("firewall", FAIL, "Could not add the Windows Firewall rule.", detail,
                       "Approve the administrator prompt, then click Re-check. Or add an inbound TCP rule "
                       "for this port in Windows Firewall.")

    def _router(self, mapping):
        r = self.r
        if mapping is not None and getattr(mapping, "opened", False):
            self.mapping = mapping
            return self._router_ok(mapping)
        self._step("router", RUN, "Looking for your router (UPnP)…")
        m = RouterMapping(r.port, f"Handova {r.name}")
        err = ""
        try:
            m.open()
            self.mapping = m
            return self._router_ok(m)
        except MappingError as e:
            err = str(e)
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
        legacy = self.h.get("legacy_mapping")
        if legacy:
            try:
                lm = legacy()
                lm.open()
                lm.opened = True
                lm.external_ip = getattr(lm, "external_ip", None)
                self.mapping = lm
                self._step("router", OK, "Router accepted the port (compatibility mode).")
                return
            except Exception as e:
                err += f"\nCompatibility mode: {e}"
        lan = r.local_ip or "this PC's LAN IP"
        self._step("router", WARN, err.splitlines()[0][:150], err,
                   f"Enable UPnP in your router, or forward TCP {r.port} to {lan} in its admin page. "
                   "Or skip the router entirely with a public link / Tailscale.")

    def _router_ok(self, m):
        r = self.r
        r.wan_ip = getattr(m, "external_ip", None)
        r.local_ip = getattr(m, "local_ip", None) or r.local_ip
        gw = getattr(m, "gateway", None)
        how = "reused an earlier mapping" if getattr(m, "adopted", False) else "port forwarded"
        self._step("router", OK, f"Router{(' ' + gw) if gw else ''} {how}: TCP {r.port} → {r.local_ip or 'this PC'}.")

    def _nat(self):
        r = self.r
        self._step("nat", RUN, "Comparing router and public addresses…")
        r.public_ip = public_ip()
        state, detail, fix = nat_summary(r.wan_ip, r.public_ip)
        self._step("nat", state, detail, "", fix)

    def _internet(self):
        r = self.r
        nat = r.steps["nat"]
        if nat.state == FAIL:
            return self._step("internet", FAIL, "Not reachable directly (see Connection type).", "", nat.fix)
        if not r.public_ip:
            return self._step("internet", WARN, "Skipped: no public IP.", "", "Re-check once you're online.")
        self._step("internet", RUN, "Testing from the internet…")
        ok, detail = check_reachable(r.public_ip, r.port)
        if ok is True:
            self._step("internet", OK, detail)
        elif ok is False:
            router = r.steps["router"]
            fix = ("Check that the router forward points to this PC and the PC's firewall allows the port."
                   if router.state == OK else
                   f"Forward TCP {r.port} in your router to {r.local_ip or 'this PC'}, then re-check. "
                   "Or use a public link / Tailscale.")
            self._step("internet", FAIL, detail, "", fix)
        else:
            self._step("internet", WARN, detail, "", "")

    def _provider(self):
        f = self.h.get("tunnel_provider")
        return "ssh" if (f() if f else "cloudflare") == "ssh" else "cloudflare"

    def _spawn_tunnel(self, cls, port, gen):
        """Create the helper process and publish it to self.tunnel immediately -- even before it has produced
        a URL -- so a concurrent stop_tunnel()/stop() can terminate it right away instead of leaving it to run
        on as an orphan. If a stop already happened (gen is stale) the freshly spawned process is killed before
        it even starts, instead of being left running unreferenced."""
        t = cls(port)
        with self._tunnel_lock:
            stale = gen != self._tunnel_gen
            if not stale:
                self.tunnel = t
        if stale:
            t.stop()
            raise TunnelError("Stopped.")
        return t

    def _discard_tunnel(self, t):
        """Forget a helper that failed to come up and make sure its process is gone."""
        with self._tunnel_lock:
            if self.tunnel is t:
                self.tunnel = None
        t.stop()

    def _pause(self, secs, gen):
        """Sleep before a retry; False when the link was stopped meanwhile (so the retry must not happen)."""
        end = time.time() + secs
        while time.time() < end:
            if gen != self._tunnel_gen or self._closed.is_set():
                return False
            time.sleep(0.25)
        return gen == self._tunnel_gen and not self._closed.is_set()

    CLOUDFLARE_ATTEMPTS = 3
    RETRY_WAIT = (2.0, 5.0)                                 # seconds before the 2nd and 3rd Cloudflare attempt

    def _start_tunnel(self, gen=None):
        """Start the preferred public-link helper. Cloudflare (downloaded once) is the default: a failed start is
        retried (a damaged helper is replaced first), and if it still gives no link we fall back to the SSH client
        already on the PC. "ssh" never downloads anything. `gen` is the stop-generation the caller started under."""
        port = self.r.port
        if gen is None:                                  # keep direct callers on the current start generation
            gen = self._tunnel_gen

        def prog(done, total):
            self._step("tunnel", RUN, "Downloading the tunnel helper (one time)… "
                       + fmt_bytes(done) + (f" of {fmt_bytes(total)}" if total else ""))

        def status(s):
            self._step("tunnel", RUN, s)

        if self._provider() == "ssh":
            t = self._spawn_tunnel(SshTunnel, port, gen)
            try:
                t.start(status=status)
            except Exception:
                self._discard_tunnel(t)
                raise
            return t
        first, attempt, replaced = None, 0, False
        while attempt < self.CLOUDFLARE_ATTEMPTS:
            attempt += 1
            t = self._spawn_tunnel(QuickTunnel, port, gen)
            try:
                t.start(progress=Throttle(prog), status=status)
                return t
            except Exception as e:                        # download failed, rate limit (429), blocked, timeout ...
                self._discard_tunnel(t)
                if not isinstance(e, TunnelError):
                    raise
                first = e
                if gen != self._tunnel_gen or not e.retryable:
                    break
                if getattr(e, "bad_binary", False):       # the helper would not even launch: its copy was removed
                    if replaced:
                        break
                    replaced, attempt = True, attempt - 1  # a fresh download is not one of the retries
                    status("The tunnel helper could not run. Downloading a fresh copy…")
                    continue
                if attempt < self.CLOUDFLARE_ATTEMPTS:
                    status(f"Cloudflare did not give a link. Retrying ({attempt + 1} of {self.CLOUDFLARE_ATTEMPTS})…")
                    if not self._pause(self.RETRY_WAIT[min(attempt, len(self.RETRY_WAIT)) - 1], gen):
                        break
        if not SshTunnel.find() or gen != self._tunnel_gen:
            raise first
        self._step("tunnel", RUN, "Cloudflare did not give a link. Trying SSH instead…")
        t = self._spawn_tunnel(SshTunnel, port, gen)
        try:
            t.start(status=status)
        except TunnelError as second:
            self._discard_tunnel(t)
            raise TunnelError(f"{first}\n\nThe SSH fallback also failed:\n{second}")
        except Exception:
            self._discard_tunnel(t)
            raise
        return t

    def _tunnel(self):
        r = self.r
        t = self.tunnel
        if t and t.alive() and t.url:                       # already up: just confirm it still answers
            # Generous on purpose: a share that is mid-transfer can be slow to answer this one health-check
            # request even though the tunnel itself is fine, and a spurious "did not answer" here used to
            # flip a perfectly good public link to a warning for no reason.
            ok, d = verify_url(t.url, tries=3, wait=2, timeout=15)
            return self._tunnel_result(t.url, ok, d)
        if r.steps["server"].state == FAIL:
            return self._step("tunnel", FAIL, "The share itself isn't running, so there is nothing to link to.", "",
                              "Fix the share server first.")
        self._step("tunnel", RUN, "Preparing the public link…")
        gen = self._tunnel_gen
        try:
            t = self._start_tunnel(gen)
        except TunnelError as e:
            if gen != self._tunnel_gen:                      # stopped while we were connecting: say nothing alarming
                return self._step("tunnel", SKIP, "Stopped.")
            msg = str(e)
            return self._step("tunnel", FAIL, msg.splitlines()[0][:150], msg,
                              "Check your internet connection and any antivirus or firewall, then click Create public "
                              "link again. Settings lets you switch the public link method (Cloudflare or SSH).")
        setter = self.h.get("set_visitor_header")
        if setter:
            setter(t.visitor_header)                         # tell the share which header to trust for visitor IPs
        with self._tunnel_lock:
            stale = gen != self._tunnel_gen
            if not stale:
                self.tunnel = t
        if stale:                                            # stopped right as the link came up: shut it down quietly
            t.stop()
            return self._step("tunnel", SKIP, "Stopped.")
        r.tunnel_url = t.url
        self._verify_n, self._next_verify = 0, time.time() + 3
        self._step("tunnel", RUN, "Link created. Checking that it answers…")
        ok, d = verify_url(t.url)
        if gen != self._tunnel_gen:
            t.stop()
            r.tunnel_url = None
            return self._step("tunnel", SKIP, "Stopped.")
        self._tunnel_result(t.url, ok, d)

    def _tunnel_result(self, url, ok, detail):
        r = self.r
        if ok:
            self._step("tunnel", OK, f"Public link is live: {url}")
            if r.steps["internet"].state in (FAIL, WARN):    # the link makes the direct tests beside the point
                r.demote("internet", SKIP, "Direct access isn't available here. The public link works instead.")
            if r.steps["nat"].state in (FAIL, WARN):
                n = r.steps["nat"]
                r.demote("nat", INFO, n.detail, "Not a problem now: the public link works around it.")
            self._chg()
        else:
            t = self.tunnel
            seen = bool(t and getattr(t, "registered", False))
            msg = ("Link created and connected to the service, but this PC could not reach it yet."
                   if seen else "The link was created but did not answer yet.")
            n = self._verify_n
            self._step("tunnel", WARN, msg + (f" Checking again automatically (attempt {n + 1})…" if n else ""),
                       detail,
                       "Handova keeps checking by itself. You can already copy the link and try it from another "
                       "network (for example mobile data). If it never answers, a proxy, VPN or DNS filter on this PC "
                       "may block the link service; Re-check or switch the method in Settings.")

    def _tailscale(self):
        try:
            st = tailscale_status()
            self.r.tailscale_ip = (st or {}).get("self", {}).get("ip") or None
        except Exception:
            self.r.tailscale_ip = None
        self._chg()


# ---------------------------------------------------------------- what the status panel shows
def share_addresses(r):
    """The ways to reach this share right now -> [dict(key, label, value, host, note, good)].
    `host` is "ip:port" for Handova receivers (empty for the https link)."""
    st, out = r.steps, []
    if r.public_ip and st["router"].state == OK and st["nat"].state != FAIL and st["internet"].state != SKIP:
        sure = st["internet"].state == OK or (r.remote_seen and not r.tunnel_url)
        out.append(dict(key="public", label="Internet", value=f"{r.public_ip}:{r.port}", host=f"{r.public_ip}:{r.port}",
                        note="confirmed from outside" if sure else "not confirmed from outside yet", good=sure))
    if r.tunnel_url:
        out.append(dict(key="link", label="Public link", value=r.tunnel_url, host="",
                        note="https, works from any network", good=True))
    if r.tailscale_ip:
        out.append(dict(key="tailscale", label="Tailscale", value=f"{r.tailscale_ip}:{r.port}",
                        host=f"{r.tailscale_ip}:{r.port}", note="the other device needs Tailscale too", good=True))
    lan = r.chosen_host or r.local_ip
    if lan:
        out.append(dict(key="local", label="Local network", value=f"{lan}:{r.port}", host=f"{lan}:{r.port}",
                        note="same Wi-Fi / network only", good=True))
    return out


def primary_host(r, fallback):
    """The address Handova's own Copy / QR should hand out: a public one when it really works."""
    for a in share_addresses(r):
        if a["key"] == "public" and a["good"]:
            return r.public_ip
    for a in share_addresses(r):
        if a["key"] == "public":
            return r.public_ip
    return fallback


def headline(report):
    """-> (colour_key, title, subtitle). colour_key is 'ok' | 'info' | 'warn' | 'bad' | 'busy'."""
    if report is None:
        return "busy", "Starting…", ""
    st = report.steps
    if report.running:
        cur = next((s for s in report.ordered() if s.state == RUN), None)
        return "busy", "Setting up your share…", (cur.detail if cur else "Checking firewall, router and internet access.")
    if st["server"].state == FAIL:
        return "bad", "The share isn't answering", st["server"].detail
    # a visitor from a public address only proves DIRECT access when there is no public link they could have used
    direct = st["internet"].state == OK or (report.remote_seen and not report.tunnel_url)
    if direct:
        sub = "Anyone with the address and PIN can connect. Direct connections are not encrypted."
        if report.tunnel_url:
            sub = "A public link is also available. Anyone with the address and PIN can connect."
        return "ok", "Online. Reachable from the internet", sub
    if report.tunnel_url and st["tunnel"].state == OK:
        return "ok", "Online through a public link", "Share the https link below. It works from any network."
    if report.tunnel_url:
        return "info", "Public link created. Waiting for it to answer", st["tunnel"].detail
    if st["tunnel"].state == FAIL and st["router"].state != OK:
        return "bad", "Couldn't get online", st["tunnel"].detail
    if st["firewall"].state == FAIL:
        return "warn", "Windows Firewall may block other devices", st["firewall"].fix
    if st["nat"].state == FAIL:
        return "warn", "Local network only. Your ISP blocks direct access", \
            "Create a public link below to share over the internet."
    if st["router"].state == OK and st["internet"].state == WARN:
        return "info", "Port opened. Couldn't confirm from outside", "Try the address from another network (mobile data)."
    if st["internet"].state == FAIL:
        return "warn", "Port is open but not reachable from outside", st["internet"].fix
    if st["router"].state == WARN:
        return "warn", "Local network ready. Internet access not set up", st["router"].detail
    if st["server"].state == OK:
        return "ok", "Ready on your local network", "Devices on the same Wi-Fi / LAN can connect now."
    return "busy", "Starting…", ""
