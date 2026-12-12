"""End-to-end Share -> DavClient test.  Run:  python tests/test_transfer.py [path\\to\\dufs.exe]
Without a path it uses an installed / bundled dufs, else (not on Windows) the fake one."""
import base64, http.client, os, sys, tempfile, threading
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from windows.core import transfer as fc
from windows.core.davclient import Cancel, Cancelled, DavClient, DavError, local_path

dufs = sys.argv[1] if len(sys.argv) > 1 else fc.find_dufs()
if not dufs and os.name != "nt":
    dufs = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_dufs.py")
if not dufs:
    sys.exit("dufs.exe not found: pass its path.")
print("using", dufs, fc.dufs_version(dufs))
fails = []
def check(n, c, x=""):
    print(("PASS " if c else "FAIL ") + n + (f"   {x}" if x and not c else "")); (not c) and fails.append(n)

def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f: f.write(data)

def read(path):
    with open(path, "rb") as f: return f.read()

top = tempfile.mkdtemp(prefix="hv-e2e-")
big = os.urandom(5_000_000)
odd = "sp ace #%&+ [x] ünï.txt"
write(f"{top}/src/Folder/sub/{odd}", b"odd")
write(f"{top}/src/Folder/big.bin", big)
write(f"{top}/src/Folder/empty", b"")
write(f"{top}/src/loose/picked.txt", b"picked")
write(f"{top}/src/loose/SECRET.txt", b"secret")
write(f"{top}/src/other/Folder/two.txt", b"two")

sent = []
port = fc.free_port()
share = fc.Share([f"{top}/src/Folder", f"{top}/src/loose/picked.txt", f"{top}/src/other/Folder"], port, "p@ss:1",
                 dufs=dufs, on_transfer=lambda ip, name, done, total: sent.append((name, done))).start()
try:
    src = {"host": "127.0.0.1", "port": port, "pin": "p@ss:1"}
    c = DavClient(src)
    check("root lists every share, duplicate names kept apart", sorted(e["Name"] for e in c.list()) == ["Folder", "Folder (2)", "loose"])
    check("only the picked file is listed", [e["Name"] for e in c.list("loose")] == ["picked.txt"])
    found = {e["Path"]: (e["Size"], e["ModTime"]) for e in c.walk("", files_only=True)}
    check("recursive walk", set(found) == {f"Folder/sub/{odd}", "Folder/big.bin", "Folder/empty", "loose/picked.txt", "Folder (2)/two.txt"}, str(set(found)))

    def status(path, method="GET", pin="p@ss:1"):
        h = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        h.request(method, path, headers={"Authorization": "Basic " + base64.b64encode(f"fb:{pin}".encode()).decode()})
        r = h.getresponse(); r.read(); h.close(); return r.status
    for bad in ("/loose/SECRET.txt", "/loose/%2e%2e/loose/SECRET.txt", "/Folder/..%2Floose%2FSECRET.txt", "/nope"):
        check(f"blocked: {bad}", status(bad) == 404)
    check("uploads / deletes refused", status("/Folder/x", "PUT") >= 400 and status("/Folder/empty", "DELETE") >= 400)
    check("wrong PIN -> 401", status("/", pin="bad") == 401)
    check("browser page for a folder", status("/Folder/") == 200)

    stats = []
    done, errs, gone = c.download(found, f"{top}/out", Cancel(), lambda *a: stats.append(a))
    check("download: no errors", not errs and not gone, str(errs))
    check("download: contents match", read(f"{top}/out/Folder/big.bin") == big and read(f"{top}/out/Folder/sub/{odd}") == b"odd"
          and read(f"{top}/out/Folder/empty") == b"" and read(f"{top}/out/loose/picked.txt") == b"picked")
    check("download: progress reaches the total", stats and stats[-1][0] == stats[-1][1] == done)
    check("sender recorded the transfer", any(n == "Folder/big.bin" and d == len(big) for n, d in sent), str(sent))
    n = len(sent)
    c.download(found, f"{top}/out", Cancel())
    check("second run skips unchanged files", len(sent) == n)

    _, errs, gone = c.download({"Folder/vanished": (1, 0)}, f"{top}/out", Cancel())
    check("deleted file is reported as missing", gone and errs)
    job = Cancel(); job.set()
    try: c.download(found, f"{top}/out2", job); check("cancel", False)
    except Cancelled: check("cancel", True)
    check("cancel leaves no partial files", not any(f.endswith(".handova-part") for _, _, fs in os.walk(f"{top}/out2") for f in fs))
    try: local_path(top, "../evil"); check("unsafe remote name rejected", False)
    except DavError: check("unsafe remote name rejected", True)
finally:
    share.stop()
check("dufs stopped", all(p.wait(5) is not None for p in share.procs))
print("\nALL PASSED" if not fails else f"\n{len(fails)} FAILED"); sys.exit(bool(fails))
