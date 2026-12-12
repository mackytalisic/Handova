#!/usr/bin/env python3
"""Minimal stand-in for dufs (GET + Range + Basic auth) for machines without it. Never ship it."""
import base64, http.server, os, sys
from urllib.parse import unquote

if "--version" in sys.argv:
    sys.exit(print("dufs 0.0.0-fake"))
root, port = sys.argv[1], int(sys.argv[sys.argv.index("--port") + 1])
want = "Basic " + base64.b64encode(os.environ["DUFS_AUTH"].split("@")[0].encode()).decode()


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_GET(self):
        if self.headers.get("Authorization") != want:
            return self.send_error(401)
        try:
            with open(os.path.join(root, *unquote(self.path).strip("/").split("/")), "rb") as f:
                data = f.read()
        except OSError:
            return self.send_error(404)
        start = int((self.headers.get("Range") or "bytes=0-")[6:].split("-")[0])
        self.send_response(206 if start else 200)
        self.send_header("Content-Length", str(len(data) - start))
        self.end_headers()
        if self.command == "GET":
            self.wfile.write(data[start:])
    do_HEAD = do_GET


http.server.ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
