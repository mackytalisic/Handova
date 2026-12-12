"""Tests the REAL fb_core changes (visitor IP behind a public link, https sources). Run: python tests/test_fbcore.py"""
import base64, http.client, http.server, os, socket, sys, threading, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from windows.core import transfer as fc
fails = []
def check(n, c, x=""):
    print(("PASS " if c else "FAIL ") + n + (f"   {x}" if x and not c else "")); (not c) and fails.append(n)

# parse_payload / helpers
d = fc.parse_payload("https://quiet-river.trycloudflare.com 123456")
check("parse: https link + pin word", d == {"host": "quiet-river.trycloudflare.com", "port": 443, "pin": "123456", "name": "quiet-river.trycloudflare.com", "scheme": "https"}, str(d))
d = fc.parse_payload("https://x.trycloudflare.com/?pin=999&name=Bob%20PC")
check("parse: https link with ?pin & name (QR form)", d and d["pin"] == "999" and d["name"] == "Bob PC" and d["scheme"] == "https", str(d))
check("parse: old formats unchanged", fc.parse_payload("1.2.3.4:8765 111")["port"] == 8765 and fc.parse_payload("filebridge://1.2.3.4:9000?pin=5")["pin"] == "5")
check("parse: garbage -> None", fc.parse_payload("hello") is None and fc.parse_payload("https://") is None)
s = {"host": "a.trycloudflare.com", "port": 443, "scheme": "https"}
check("source_url / addr for https", fc.source_url(s) == "https://a.trycloudflare.com:443" and fc.source_addr(s) == "https://a.trycloudflare.com")
check("source_url / addr for plain http (no scheme key)", fc.source_url({"host": "1.2.3.4", "port": 8765}) == "http://1.2.3.4:8765" and fc.source_addr({"host": "1.2.3.4", "port": 8765}) == "1.2.3.4:8765")
check("http_conn picks HTTPS for links", isinstance(fc.http_conn(s, 5), http.client.HTTPSConnection) and type(fc.http_conn({"host": "h", "port": 1}, 5)) is http.client.HTTPConnection)

# ShareProxy with a fake inner server behind it
class Inner(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        b = b"hello"; self.send_response(200); self.send_header("Content-Length", "5"); self.end_headers(); self.wfile.write(b)
inner = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Inner); threading.Thread(target=inner.serve_forever, daemon=True).start()
events = []
def free():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p
port = free()
px = fc.ShareProxy(port, inner.server_address[1], "fb", "424242", on_event=lambda k, ip: events.append((k, ip))).start()
good = "Basic " + base64.b64encode(b"fb:424242").decode(); bad = "Basic " + base64.b64encode(b"fb:000000").decode()
def req(hdrs, src="127.0.0.1"):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5, source_address=(src, 0)); c.request("GET", "/f.txt", headers=hdrs)
    r = c.getresponse(); r.read(); c.close(); return r.status

check("proxy: tunnel visitor is identified by CF-Connecting-IP", req({"Authorization": good, "CF-Connecting-IP": "203.0.113.50"}) == 200 and ("connected", "203.0.113.50") in events, str(events))
for _ in range(8): req({"Authorization": bad, "CF-Connecting-IP": "198.51.100.9"})
check("proxy: attacker behind the link gets locked out (429)", req({"Authorization": good, "CF-Connecting-IP": "198.51.100.9"}) == 429)
check("proxy: ...but another visitor on the same link is NOT locked out", req({"Authorization": good, "CF-Connecting-IP": "203.0.113.50"}) == 200)
check("proxy: no header from this PC -> still 127.0.0.1 (old behaviour)", req({"Authorization": good}) == 200 and ("connected", "127.0.0.1") in events)
check("proxy: junk header ignored", req({"Authorization": good, "CF-Connecting-IP": "not-an-ip"}) == 200)
# spoof attempt: a connection NOT from this PC's loopback address must not be able to pick its own identity
before = len(events)
check("proxy: header from a non-loopback peer is IGNORED (no spoofing)", req({"Authorization": good, "CF-Connecting-IP": "8.8.8.8"}, src="127.0.0.2") == 200
      and ("connected", "127.0.0.2") in events and ("connected", "8.8.8.8") not in events, str(events[before:]))
px.block("203.0.113.50")
check("proxy: blocking a link visitor blocks only them", req({"Authorization": good, "CF-Connecting-IP": "203.0.113.50"}) == 403 and req({"Authorization": good, "CF-Connecting-IP": "203.0.113.51"}) == 200)
# SSH link: only X-Forwarded-For is believed (rightmost entry), and then CF-Connecting-IP is NOT (a visitor could forge it)
px.visitor_header = "X-Forwarded-For"
check("proxy(ssh): visitor identified by the edge's X-Forwarded-For entry", req({"Authorization": good, "X-Forwarded-For": "203.0.113.77"}) == 200 and ("connected", "203.0.113.77") in events, str(events))
check("proxy(ssh): a forged leading X-Forwarded-For entry is ignored", req({"Authorization": good, "X-Forwarded-For": "8.8.8.8, 203.0.113.78"}) == 200 and ("connected", "203.0.113.78") in events and ("connected", "8.8.8.8") not in events)
n = len(events)
check("proxy(ssh): forged CF-Connecting-IP is ignored", req({"Authorization": good, "CF-Connecting-IP": "9.9.9.9"}) == 200 and ("connected", "9.9.9.9") not in events[n:])
px.visitor_header = "CF-Connecting-IP"
px.stop()
print("\n%d failure(s)" % len(fails) if fails else "\nALL PASSED"); sys.exit(1 if fails else 0)
