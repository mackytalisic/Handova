"""Engine tests for netsetup.py using fake routers / servers (no real network).  Run:  python tests/test_netsetup.py"""
import hashlib, http.server, io, os, socketserver, stat, sys, tempfile, threading, time, zipfile, urllib.error
os.environ["HANDOVA_TEST_CFG"] = tempfile.mkdtemp(prefix="hv-test-")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "stubs"))      # the stub must win: no rclone needed here
import fb_core
from windows.core import netsetup as ns

fails = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"   {extra}" if extra and not cond else ""))
    if not cond: fails.append(name)

# ---------- nat_summary
check("nat: CGNAT wan -> FAIL", ns.nat_summary("100.72.1.9", "49.1.2.3")[0] == ns.FAIL)
check("nat: private wan (double NAT) -> FAIL", ns.nat_summary("192.168.0.5", "49.1.2.3")[0] == ns.FAIL)
check("nat: public wan != public ip (VPN?) -> WARN not FAIL", ns.nat_summary("49.1.2.3", "5.6.7.8")[0] == ns.WARN)
check("nat: same -> OK", ns.nat_summary("49.1.2.3", "49.1.2.3")[0] == ns.OK)
check("nat: unknown wan -> WARN", ns.nat_summary(None, "49.1.2.3")[0] == ns.WARN)
check("nat: offline -> WARN", ns.nat_summary(None, None)[0] == ns.WARN)

# ---------- fake IGD router
class FakeIGD:
    def __init__(self, only_permanent=False, taken_by=None, wan="49.1.2.3"):
        self.only_permanent, self.taken_by, self.wan, self.maps, self.calls = only_permanent, taken_by, wan, {}, []
        outer = self
        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                body = (f'<root xmlns="urn:schemas-upnp-org:device-1-0"><device><deviceList><device><deviceList><device>'
                        f'<serviceList><service><serviceType>urn:schemas-upnp-org:service:WANIPConnection:1</serviceType>'
                        f'<controlURL>/ctl</controlURL></service></serviceList></device></deviceList></device></deviceList></device></root>').encode()
                self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
            def do_POST(self):
                raw = self.rfile.read(int(self.headers["Content-Length"])).decode()
                act = self.headers["SOAPAction"].strip('"').split("#")[1]
                outer.calls.append(act)
                def err(code, d):
                    b = f"<e><errorCode>{code}</errorCode><errorDescription>{d}</errorDescription></e>".encode()
                    self.send_response(500); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
                def ok(inner=""):
                    b = f"<r>{inner}</r>".encode(); self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
                import re
                g = lambda t: (re.search(f"<{t}>([^<]*)", raw) or [None, ""])[1]
                if act == "GetExternalIPAddress": return ok(f"<NewExternalIPAddress>{outer.wan}</NewExternalIPAddress>")
                if act == "GetSpecificPortMappingEntry":
                    if outer.taken_by: return ok(f"<NewInternalClient>{outer.taken_by}</NewInternalClient>")
                    c = outer.maps.get(g("NewExternalPort"))
                    return ok(f"<NewInternalClient>{c[0]}</NewInternalClient>") if c else err(714, "NoSuchEntryInArray")
                if act == "AddPortMapping":
                    lease = int(g("NewLeaseDuration"))
                    if outer.only_permanent and lease != 0: return err(725, "OnlyPermanentLeasesSupported")
                    outer.maps[g("NewExternalPort")] = (g("NewInternalClient"), lease); return ok()
                if act == "DeletePortMapping":
                    return (outer.maps.pop(g("NewExternalPort")), ok())[1] if g("NewExternalPort") in outer.maps else err(714, "NoSuchEntryInArray")
                err(401, "Invalid Action")
        self.srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), H); self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.loc = f"http://127.0.0.1:{self.srv.server_address[1]}/desc.xml"

def with_igd(igd, fn):
    real = ns.discover_gateways
    ns.discover_gateways = lambda timeout=3.0: ([(igd.loc, "192.168.1.20")], [], ["192.168.1.20"])
    try: return fn()
    finally: ns.discover_gateways = real

igd = FakeIGD()
m = ns.RouterMapping(8800, "t")
with_igd(igd, m.open)
check("upnp: opens mapping", m.opened and igd.maps.get("8800") == ("192.168.1.20", 7200), str(igd.maps))
check("upnp: prefers a EXPIRING lease (crash-safe)", igd.maps["8800"][1] == 7200)
check("upnp: reports router WAN ip", m.external_ip == "49.1.2.3")
check("upnp: close removes + confirms", m.close() is True and "8800" not in igd.maps)

igd2 = FakeIGD(only_permanent=True)
m2 = ns.RouterMapping(8801, "t"); with_igd(igd2, m2.open)
check("upnp: falls back to permanent lease on error 725", igd2.maps["8801"][1] == 0)
m2.close()

igd3 = FakeIGD(taken_by="192.168.1.99")
m3 = ns.RouterMapping(8802, "t")
try: with_igd(igd3, m3.open); check("upnp: refuses port owned by another PC", False)
except ns.MappingError as e: check("upnp: refuses port owned by another PC", "already forwarded to 192.168.1.99" in str(e))

try:
    ns.discover_gateways = lambda timeout=3.0: ([], ["x"], ["192.168.1.20"])
    ns.RouterMapping(8803, "t").open(); check("upnp: no router -> MappingError", False)
except ns.MappingError as e: check("upnp: no router -> clear MappingError", "No UPnP router responded" in str(e))

# ---------- dufs installer against a local fake release
import json
def fake_site(good_sum=True, with_sum=True):
    exe = os.urandom(100_000)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z: z.writestr("dufs.exe", exe)
    data = buf.getvalue()
    files = {"/dufs.zip": data}
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            b = files.get(self.path)
            if b is None: self.send_response(404); self.end_headers(); return
            self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    s = socketserver.ThreadingTCPServer(("127.0.0.1", 0), H); s.daemon_threads = True
    threading.Thread(target=s.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{s.server_address[1]}/"
    asset = {"name": "dufs-v9-test.zip", "browser_download_url": url + "dufs.zip"}
    if with_sum: asset["digest"] = "sha256:" + (hashlib.sha256(data).hexdigest() if good_sum else "0" * 64)
    files["/latest"] = json.dumps({"tag_name": "v9", "assets": [asset]}).encode()
    return s, url + "latest"

ns._dufs_asset_suffix = lambda: "-test.zip"
for label, kw, expect in (("verified", {}, True), ("no digest -> flagged unverified", {"with_sum": False}, False)):
    s, ns.DUFS_RELEASE = fake_site(**kw)
    try:
        path, ver, verified = ns.install_dufs()
        check(f"dufs install: {label}", os.path.getsize(path) == 100_000 and verified is expect)
        os.remove(path)
    except Exception as e: check(f"dufs install: {label}", False, repr(e))
    s.shutdown()
s, ns.DUFS_RELEASE = fake_site(good_sum=False)
try: ns.install_dufs(); check("dufs install: BAD checksum is rejected", False)
except ns.InstallError as e: check("dufs install: BAD checksum is rejected", "checksum" in str(e))
s.shutdown()
ns.DUFS_RELEASE = "http://127.0.0.1:9/"
try: ns.install_dufs(); check("dufs install: offline -> readable error", False)
except ns.InstallError as e: check("dufs install: offline -> readable error", "Could not download dufs" in str(e))

# ---------- fake cloudflared
fake_dir = tempfile.mkdtemp(prefix="hv-cloudflared-")
fake = os.path.join(fake_dir, "cloudflared")
real_qexe = ns.QuickTunnel.__dict__["exe_path"]
ns.QuickTunnel.exe_path = classmethod(lambda cls: fake)
real_retry_wait = ns.AutoSetup.RETRY_WAIT
ns.AutoSetup.RETRY_WAIT = (0.0, 0.0)           # keep this mocked workflow fast; timings are defined on the class
def write_fake(body):
    open(fake, "w").write("#!/usr/bin/env python3\n" + body); os.chmod(fake, 0o755)
write_fake("import sys,time\nprint('INF Requesting new quick Tunnel', flush=True)\nprint('INF |  https://fake-demo-abc.trycloudflare.com  |', flush=True)\ntime.sleep(60)\n")
t = ns.QuickTunnel(8900); url = t.start(timeout=10)
check("tunnel: URL parsed from cloudflared output", url == "https://fake-demo-abc.trycloudflare.com")
check("tunnel: alive then stops", t.alive() and (t.stop() or True) and not t.alive())
write_fake("print('ERR failed to request quick Tunnel: dial tcp: lookup api.trycloudflare.com: no such host', flush=True)\n")
try: ns.QuickTunnel(8900).start(timeout=10); check("tunnel: failure surfaces cloudflared's own message", False)
except ns.TunnelError as e: check("tunnel: failure surfaces cloudflared's own message", "no such host" in str(e))
import shutil, subprocess
os.remove(fake); shutil.copy("/bin/sleep", fake); os.chmod(fake, 0o755)       # a real binary at OUR path = a leftover helper
orph = subprocess.Popen([fake, "60"]); time.sleep(0.3)
other = subprocess.Popen(["/bin/sleep", "60"]); time.sleep(0.2)                 # someone else's process must survive
check("tunnel: orphan cleanup finds our copy", ns.QuickTunnel.reap_orphans() >= 1)
time.sleep(0.5); check("tunnel: orphan actually stopped", orph.poll() is not None)
check("tunnel: does NOT touch unrelated programs", other.poll() is None); other.kill(); orph.kill()

# ---------- SSH public link (fake ssh program; the real service is not contacted)
fake_ssh = os.path.join(tempfile.mkdtemp(prefix="hv-ssh-"), "ssh")
def write_ssh(body):
    open(fake_ssh, "w").write("#!/usr/bin/env python3\nimport sys,time\n" + body); os.chmod(fake_ssh, 0o755)
write_ssh("print('Connect to https://admin.localhost.run/ to see traffic', flush=True)\n"
          "print('abc123def.lhr.life tunneled with tls termination, https://abc123def.lhr.life', flush=True)\n"
          "open(sys.argv[0] + '.args', 'w').write(' '.join(sys.argv[1:]))\ntime.sleep(60)\n")
real_find = ns.SshTunnel.find
ns.SshTunnel.find = classmethod(lambda cls: fake_ssh)
st = ns.SshTunnel(8901); url = st.start(timeout=10)
check("ssh: link parsed, service's own admin page ignored", url == "https://abc123def.lhr.life", str(url))
time.sleep(0.3); args = open(fake_ssh + ".args").read()
check("ssh: forwards the share port to the service", "-R 80:127.0.0.1:8901" in args and "nokey@localhost.run" in args, args)
check("ssh: never prompts and uses Handova's own known_hosts", "BatchMode=yes" in args and "tunnel_known_hosts" in args, args)
check("ssh: alive then stops", st.alive() and (st.stop() or True) and not st.alive())
check("ssh: visitor address comes from X-Forwarded-For", ns.SshTunnel.visitor_header == "X-Forwarded-For" and ns.QuickTunnel.visitor_header == "CF-Connecting-IP")
write_ssh("print('nokey@localhost.run: Permission denied (publickey).', flush=True)\n")
try: ns.SshTunnel(8901).start(timeout=10); check("ssh: failure surfaces ssh's own message", False)
except ns.TunnelError as e: check("ssh: failure surfaces ssh's own message", "Permission denied" in str(e))
check("ssh: orphan cleanup runs without error", isinstance(ns.SshTunnel.reap_orphans(), int))

# provider choice + fallback (cloudflared can't be downloaded)
write_ssh("print('https://fallback1.lhr.life', flush=True)\ntime.sleep(60)\n")
real_qfind, real_dl = ns.QuickTunnel.find, ns.download
ns.QuickTunnel.find = classmethod(lambda cls: None)
dl_calls = []
def dead_download(*a, **k): dl_calls.append(a); raise OSError("no route to github")
ns.download = dead_download
rep = ns.Report(8901, "ssh-test")
a = ns.AutoSetup(rep, {"tunnel_provider": lambda: "cloudflare"})
t = a._start_tunnel()
check("fallback: cloudflared download retries 3 times -> SSH link is used",
      isinstance(t, ns.SshTunnel) and t.url == "https://fallback1.lhr.life" and
      len(dl_calls) == ns.AutoSetup.CLOUDFLARE_ATTEMPTS)
t.stop(); dl_calls.clear()
a = ns.AutoSetup(rep, {"tunnel_provider": lambda: "ssh"})
t = a._start_tunnel()
check("provider ssh: used directly, nothing downloaded", isinstance(t, ns.SshTunnel) and not dl_calls)
t.stop()
# cloudflared runs but is rate limited (HTTP 429): still falls back to SSH
ns.download = real_dl; ns.QuickTunnel.find = real_qfind
try: os.remove(fake + ".attempts")
except OSError: pass
write_fake("open(__file__ + '.attempts', 'a').write('x\\n')\n"
           "print('quick tunnel provisioning failed with status 429: [10000] Tunnelstore request failed', flush=True)\n")
t = ns.AutoSetup(rep, {"tunnel_provider": lambda: "cloudflare"})._start_tunnel()
attempt_count = len(open(fake + ".attempts").readlines())
check("fallback: cloudflared 429 retries 3 times -> SSH link is used",
      isinstance(t, ns.SshTunnel) and t.url == "https://fallback1.lhr.life" and
      attempt_count == ns.AutoSetup.CLOUDFLARE_ATTEMPTS)
t.stop()
ns.QuickTunnel.find = classmethod(lambda cls: None); ns.download = dead_download
ns.SshTunnel.find = classmethod(lambda cls: None)
try: ns.AutoSetup(rep, {"tunnel_provider": lambda: "cloudflare"})._start_tunnel(); check("fallback: no ssh either -> cloudflared's error", False)
except ns.HelperUnavailable as e: check("fallback: no ssh either -> cloudflared's error", "cloudflared" in str(e))
try: ns.AutoSetup(rep, {"tunnel_provider": lambda: "ssh"})._start_tunnel(); check("provider ssh without ssh installed -> says how to get it", False)
except ns.HelperUnavailable as e: check("provider ssh without ssh installed -> says how to get it", "OpenSSH" in str(e))
ns.QuickTunnel.find, ns.download, ns.SshTunnel.find = real_qfind, real_dl, real_find
ns.AutoSetup.RETRY_WAIT = real_retry_wait
# a whole run with the SSH provider tells the share which header to trust
ns.SshTunnel.find = classmethod(lambda cls: fake_ssh)
seen = []
rr2 = ns.Report(8910, "hdr")
real_v = ns.verify_url; ns.verify_url = lambda u, tries=8, wait=2.5: (True, "ok")
a = ns.AutoSetup(rr2, {"tunnel_provider": lambda: "ssh", "set_visitor_header": seen.append}); a._tunnel()
ns.verify_url = real_v; ns.SshTunnel.find = real_find
check("ssh run: link shown and share told to trust X-Forwarded-For", rr2.tunnel_url == "https://fallback1.lhr.life" and seen == ["X-Forwarded-For"], str((rr2.tunnel_url, seen)))
a.tunnel.stop()

# ---------- AutoSetup scenarios
srv = fb_core.Share([], 8910, "123456"); srv.start()
def scenario(name, *, wan, pub, reachable, igd=None, router=True, tunnel="auto", tun_ok=True, ts=None):
    fb_core.STATE.update(public_ip=pub, tailscale=ts); fb_core._FW.clear()
    real = (ns.check_reachable, ns.verify_url, ns.discover_gateways)
    ns.check_reachable = lambda ip, port, timeout=8: reachable
    ns.verify_url = lambda u, tries=8, wait=2.5: (tun_ok, "ok" if tun_ok else "HTTP 530")
    if igd:
        ns.discover_gateways = lambda timeout=3.0: ([(igd.loc, "192.168.1.20")], [], ["192.168.1.20"])
    else:
        ns.discover_gateways = lambda timeout=3.0: ([], [], ["192.168.1.20"])
    if igd: igd.wan = wan
    write_fake("import time\nprint('https://scenario-xyz.trycloudflare.com', flush=True)\ntime.sleep(60)\n")
    r = ns.Report(8910, name)
    def fw():
        ok = fb_core.fw_add(8910); return ok, "" if ok else "UAC declined"
    a = ns.AutoSetup(r, {"ensure_firewall": fw})
    a.run(router=router, tunnel=tunnel)
    ns.check_reachable, ns.verify_url, ns.discover_gateways = real
    return r, a

r, a = scenario("direct works", wan="49.1.2.3", pub="49.1.2.3", reachable=(True, "yes"), igd=FakeIGD())
check("flow A (direct ok): internet OK", r.steps["internet"].state == ns.OK)
check("flow A: NO public link made (auto)", r.tunnel_url is None and r.steps["tunnel"].state == ns.SKIP)
check("flow A: headline ok / reachable", ns.headline(r)[0] == "ok" and "reachable" in ns.headline(r)[1].lower())
check("flow A: public address offered + confirmed", any(x["key"] == "public" and x["good"] for x in ns.share_addresses(r)))
check("flow A: firewall rule added", r.steps["firewall"].state == ns.OK)
check("flow A: teardown removes router mapping", a.stop() is True)

r, a = scenario("cgnat", wan="100.70.2.2", pub="49.1.2.3", reachable=(True, "x"), igd=FakeIGD())
check("flow B (CGNAT): CGNAT detected (kept as the real result)", r._saved["nat"][0] == ns.FAIL)
check("flow B: public link created automatically", r.tunnel_url == "https://scenario-xyz.trycloudflare.com" and r.steps["tunnel"].state == ns.OK)
check("flow B: red 'internet' failure turned into explained skip", r.steps["internet"].state == ns.SKIP)
check("flow B: headline ok via link", ns.headline(r)[:2] == ("ok", "Online through a public link"), str(ns.headline(r)))
check("flow B: public IP NOT advertised (it can't work)", not any(x["key"] == "public" for x in ns.share_addresses(r)))
check("flow B: no problems left to report (CGNAT shown as info)", [s.key for s in r.problems()] == [] and r.steps["nat"].state == ns.INFO, str([s.key for s in r.problems()]))
check("flow B: real CGNAT result still in the copied report", "CGNAT" in r.all_text())
r.remote_seen = True
check("flow B: a visitor through the link does NOT turn the headline into 'direct'", ns.headline(r)[1] == "Online through a public link", str(ns.headline(r)))
check("flow B: ...and no unproven 'public IP' address appears", not any(x["key"] == "public" for x in ns.share_addresses(r)))
r.remote_seen = False
a.tunnel.stop(); check("flow B: dead link is noticed", a.check_tunnel() is True and r.steps["tunnel"].state == ns.FAIL and r.tunnel_url is None)
a.stop()

r, a = scenario("no upnp", wan=None, pub="49.1.2.3", reachable=(None, "x"), igd=None)
check("flow C (no UPnP router): router WARN, link created", r.steps["router"].state == ns.WARN and r.tunnel_url)
a.stop()

r, a = scenario("direct only, cgnat", wan="100.70.2.2", pub="49.1.2.3", reachable=(True, ""), igd=FakeIGD(), tunnel="off")
check("flow D (CGNAT, link disabled): no link, honest headline", r.tunnel_url is None and ns.headline(r)[0] == "warn" and "ISP" in ns.headline(r)[1], str(ns.headline(r)))
ns.verify_url = lambda u, tries=8, wait=2.5: (True, "ok")
a.start_tunnel(); check("flow D: manual 'Create public link' works afterwards", r.tunnel_url and ns.headline(r)[0] == "ok")
a.stop_tunnel(); check("flow D: stopping link restores honest direct result", r.steps["internet"].state == ns.FAIL and r.tunnel_url is None)
a.stop()

r, a = scenario("link only", wan=None, pub=None, reachable=(None, ""), router=False, tunnel="always")
check("flow E (public link only): router never touched", all(r.steps[k].state == ns.SKIP for k in ("router", "nat", "internet")) and r.tunnel_url)
a.stop()

r, a = scenario("local only", wan=None, pub=None, reachable=(None, ""), router=False, tunnel="off")
check("flow F (local only): everything skipped, ready on LAN", ns.headline(r)[:2] == ("ok", "Ready on your local network") and r.tunnel_url is None, str(ns.headline(r)))
a.stop()

r, a = scenario("direct, outside test fails", wan="49.1.2.3", pub="49.1.2.3", reachable=(False, "closed"), igd=FakeIGD())
check("flow G (forward set, port closed from outside): link offered as fallback", r.tunnel_url is not None)
a.stop()

r, a = scenario("link broken", wan="100.70.2.2", pub="49.1.2.3", reachable=(True, ""), igd=FakeIGD(), tun_ok=False)
check("flow H (link won't answer): WARN, link still shown", r.steps["tunnel"].state == ns.WARN and r.tunnel_url)
a.stop()

fb_core.STATE["fw_add_ok"] = False
r, a = scenario("fw denied", wan="49.1.2.3", pub="49.1.2.3", reachable=(True, "yes"), igd=FakeIGD())
check("flow I (UAC declined): firewall FAIL carries the error", r.steps["firewall"].state == ns.FAIL and "UAC declined" in r.steps["firewall"].error)
check("flow I: copyable error text mentions it", "UAC declined" in r.error_text() and "fix:" in r.error_text())
check("flow I: full report includes the log", "Log:" in r.all_text())
fb_core.STATE["fw_add_ok"] = True; a.stop()

# no server
fb_core.STATE.update(public_ip=None)
rr = ns.Report(8999, "dead"); aa = ns.AutoSetup(rr, {});
real = ns.time.sleep; ns.time.sleep = lambda s: None
aa.run(router=False, tunnel="auto"); ns.time.sleep = real
check("flow J (nothing listening): server FAIL, no tunnel attempted", rr.steps["server"].state == ns.FAIL and rr.tunnel_url is None and ns.headline(rr)[0] == "bad")

ns.QuickTunnel.exe_path = real_qexe
shutil.rmtree(fake_dir, ignore_errors=True)
print("\n%d failure(s)" % len(fails) if fails else "\nALL PASSED")
sys.exit(1 if fails else 0)
