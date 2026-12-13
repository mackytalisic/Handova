"""
Receiver side (standard library only): lists a sender over WebDAV and downloads from it.
Works with Windows and Android senders, on the local network or through an https public link.
"""
import base64
import json
import http.client
import os
import re
import socket
import threading
import time
import xml.etree.ElementTree as ET
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from urllib.parse import quote, unquote, urlparse

from . import e2e
from .transfer import AUTH_USER, http_conn

CHUNK = 262144
TRANSFERS = 4
RETRIES = 3
PARTIAL = ".handova-part"
PART_META = PARTIAL + ".json"          # validator (ETag/size/date) that makes a partial file safe to resume
_DAV = {"d": "DAV:"}


class DavError(Exception):
    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


class Cancelled(Exception):
    pass


def _message(status):
    return {401: "wrong PIN", 403: "you were blocked by the sender", 429: "too many wrong PINs",
            404: "not found on the sender"}.get(status, f"the sender answered with error {status}")


class Cancel:
    """Cancel flag that also breaks connections blocked in a read."""

    def __init__(self):
        self.event = threading.Event()
        self.keep = False              # True = pause: stop now but keep partial files so they can be resumed
        self.interrupted = set()       # files cut short by a lost connection (their partial data is kept)
        self._conns = set()
        self._lock = threading.Lock()

    def add(self, conn):
        with self._lock:
            self._conns.add(conn)
        self.check()

    def remove(self, conn):
        with self._lock:
            self._conns.discard(conn)

    def check(self):
        if self.event.is_set():
            raise Cancelled()

    def set(self, keep=False):
        self.keep = bool(keep)
        self.event.set()
        with self._lock:
            conns = list(self._conns)
        for c in conns:
            try:
                if c.sock:
                    c.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def _windows_name(name):
    """Make a remote file name legal on Windows (same look-alike characters rclone used)."""
    name = name.translate({ord(a): b for a, b in zip('<>:"|?*\\', "＜＞：＂｜？＊＼")})
    name = "".join(chr(0x2400 + ord(c)) if ord(c) < 32 else c for c in name)
    if name.endswith((" ", ".")):
        name = name[:-1] + ("␠" if name[-1] == " " else "．")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?", name):
        name = "_" + name
    return name


def discard_partials(files, dest):
    """Delete the resumable partial files of `files` (a download that is cancelled while paused)."""
    for rel in files:
        try:
            part = local_path(dest, rel) + PARTIAL
        except DavError:
            continue
        for p in (part, local_path(dest, rel) + PART_META):
            try:
                os.remove(p)
            except OSError:
                pass


def local_path(dest, rel):
    parts = rel.split("/")
    if any(p in ("", ".", "..") or "\0" in p for p in parts):
        raise DavError(f"The sender offered an unsafe file name: {rel!r}")
    if os.name == "nt":
        parts = [_windows_name(p) for p in parts]
    path = os.path.abspath(os.path.join(dest, *parts))
    if os.name == "nt" and len(path) > 240 and not path.startswith("\\\\?\\"):
        path = ("\\\\?\\UNC\\" + path[2:]) if path.startswith("\\\\") else "\\\\?\\" + path
    return path


class DavClient:
    def __init__(self, source):
        self.source = dict(source)
        self.auth = "Basic " + base64.b64encode(f"{AUTH_USER}:{source['pin']}".encode()).decode()
        self.key = None                      # E2E key: only public links (https + #key=...) carry one; LAN senders never do
        if source.get("key"):
            try:
                self.key = e2e.key_from_b64u(source["key"])
            except (ValueError, TypeError):
                self.key = None

    def _open(self, method, path, headers=(), timeout=15, connect=6, cancel=None):
        conn = http_conn(self.source, connect)
        try:
            conn.connect()
            conn.sock.settimeout(timeout)
            if cancel:
                cancel.add(conn)
            h = {"Authorization": self.auth, "Accept-Encoding": "identity", "User-Agent": "PasSend"}
            h.update(headers)
            conn.request(method, path, headers=h)
            return conn, conn.getresponse()
        except BaseException:
            self._close(conn, cancel)
            raise

    @staticmethod
    def _close(conn, cancel):
        if cancel:
            cancel.remove(conn)
        conn.close()

    def list(self, path="", timeout=15, cancel=None):
        """One folder -> [{Name, Path (name only), IsDir, Size, ModTime}]."""
        url = "/" + "".join(quote(p, safe="") + "/" for p in path.split("/") if p)
        conn, r = self._open("PROPFIND", url, {"Depth": "1", "Content-Length": "0"}, timeout, cancel=cancel)
        try:
            body = r.read()
        finally:
            self._close(conn, cancel)
        if r.status != 207:
            raise DavError(_message(r.status), r.status)
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            raise DavError("unreadable answer from the sender")
        me = unquote(url).strip("/")
        out = []
        for resp in root.findall("d:response", _DAV):
            href = resp.findtext("d:href", "", _DAV)
            if href.startswith(("http://", "https://")):
                href = urlparse(href).path
            full = unquote(href).strip("/")
            name = full.rsplit("/", 1)[-1]
            if full == me or name in ("", ".", ".."):
                continue
            isdir = resp.find(".//d:resourcetype/d:collection", _DAV) is not None
            try:
                size = max(int(resp.findtext(".//d:getcontentlength", "0", _DAV)), 0)
            except ValueError:
                size = 0
            try:
                mtime = parsedate_to_datetime(resp.findtext(".//d:getlastmodified", "", _DAV)).timestamp()
            except (TypeError, ValueError, OverflowError):
                mtime = 0
            out.append({"Name": name, "Path": name, "IsDir": isdir, "Size": 0 if isdir else size, "ModTime": mtime})
        return out

    def walk(self, path="", files_only=False, cancel=None, timeout=30):
        """Everything below `path`; each entry's Path is relative to it."""
        out, level = [], [""]
        with ThreadPoolExecutor(TRANSFERS) as pool:
            while level:
                def one(rel):
                    if cancel:
                        cancel.check()
                    try:
                        return rel, self.list(f"{path}/{rel}", timeout, cancel)
                    except DavError as e:
                        if e.status == 404 and rel:          # removed while we were walking
                            return rel, []
                        raise
                nxt = []
                for rel, entries in pool.map(one, level):
                    for e in entries:
                        e["Path"] = f"{rel}/{e['Name']}" if rel else e["Name"]
                        if e["IsDir"]:
                            nxt.append(e["Path"])
                        if not (files_only and e["IsDir"]):
                            out.append(e)
                level = nxt
                if len(out) > 400_000:
                    raise DavError("too many files in this share")
        if cancel:
            cancel.check()
        return out

    def download(self, files, dest, cancel, on_stats=None):
        """files: {path: (size, mtime)}. -> (bytes done, [errors], any_missing). Raises Cancelled."""
        lock = threading.Lock()
        state = {"bytes": 0, "done": 0, "active": {}, "errors": [], "missing": False, "abort": None}
        samples = deque([(time.time(), 0)], maxlen=10)
        total = sum(s for s, _ in files.values())

        def add(n):
            with lock:
                state["bytes"] += n

        def one(rel):
            if state["abort"] or cancel.event.is_set():
                return
            with lock:
                state["active"][rel] = True
            try:
                self._get(rel, files[rel], dest, cancel, add)
                with lock:
                    state["done"] += 1
            except Cancelled:
                pass
            except Exception as e:
                status = getattr(e, "status", 0)
                with lock:
                    state["errors"].append(f"{rel}: {e}")
                    state["missing"] |= status == 404
                    if status in (401, 403, 429) or rel in cancel.interrupted:
                        state["abort"] = e                # stop starting new files: the link is down
            finally:
                with lock:
                    state["active"].pop(rel, None)

        pool = ThreadPoolExecutor(TRANSFERS)
        try:
            pending = [pool.submit(one, rel) for rel in files]
            while True:
                finished = all(f.done() for f in pending)
                if on_stats:
                    with lock:
                        done, count = state["bytes"], state["done"]
                        names = ", ".join(n.rsplit("/", 1)[-1] for n in list(state["active"])[:2])
                    now = time.time()
                    samples.append((now, done))
                    speed = max(done - samples[0][1], 0) / max(now - samples[0][0], 0.001)
                    on_stats(done, total, speed, (total - done) / speed if speed else None, count, names)
                if finished:
                    break
                cancel.event.wait(0.5)
                if cancel.event.is_set():
                    break
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
        cancel.check()
        return state["bytes"], state["errors"], state["missing"]

    @staticmethod
    def _read_meta(meta):
        try:
            with open(meta, encoding="utf-8") as f:
                m = json.load(f)
            return m if isinstance(m, dict) else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _write_meta(meta, size, mtime, tag):
        tmp = meta + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"size": size, "mtime": mtime, "tag": tag}, f)
            os.replace(tmp, meta)
        except OSError:
            pass

    def _get(self, rel, info, dest, cancel, add):
        size, mtime = info
        target = local_path(dest, rel)
        try:                                              # already have it: same size and date
            st = os.stat(target)
            if mtime and st.st_size == size and abs(st.st_mtime - mtime) < 2:
                add(size)
                return
        except OSError:
            pass
        os.makedirs(os.path.dirname(target), exist_ok=True)
        part, meta = target + PARTIAL, target + PART_META
        url = "/" + quote(rel)
        have, tag, failures = 0, None, 0
        finished = keep = False
        try:
            # Resume a partial file from an earlier pause / lost connection, but only if the sender's file is
            # still the one it was taken from (same size and date); otherwise start over.
            m = self._read_meta(meta)
            try:
                psize = os.path.getsize(part)
            except OSError:
                psize = -1
            if 0 < psize < size and m.get("size") == size and m.get("mtime") == mtime:
                have, tag = psize, m.get("tag")
                add(have)
            else:
                open(part, "wb").close()
                self._write_meta(meta, size, mtime, None)
            while True:
                cancel.check()
                before = have
                try:
                    headers = {"Range": f"bytes={have}-"} if have else {}
                    conn, r = self._open("GET", url, headers, 30, 8, cancel)
                    try:
                        if r.status not in (200, 206):
                            raise DavError(_message(r.status), r.status)
                        new_tag = r.getheader("ETag") or r.getheader("Last-Modified")
                        einfo = e2e.parse_header(r.getheader(e2e.HDR_NAME))      # set only on public-link responses
                        if einfo and not self.key:
                            raise DavError("This public link is end-to-end encrypted, but the key is missing. "
                                           "Add the sender again with the full link (the part after #key=) or its QR code.")
                        if self.key and self.source.get("scheme") == "https" and not einfo:
                            raise DavError("The sender did not encrypt this download although the link has a key, "
                                           "so it was refused.")
                        if have and ((r.status == 200 and not einfo) or new_tag != tag):
                            add(-have)
                            have = 0
                            if r.status == 206 or einfo:  # file changed on the sender: start over
                                tag = None
                                raise OSError("the file changed while downloading")
                        tag = new_tag
                        self._write_meta(meta, size, mtime, tag)
                        length = r.getheader("Content-Length")
                        expect = have + int(length) if length is not None else None
                        src = r
                        if einfo:                         # the server restarts on a 64 KiB chunk boundary <= have
                            if einfo["start"] > have:
                                raise OSError("the sender resumed at the wrong position")
                            src = e2e.DecryptReader(r, self.key, einfo["start"], have - einfo["start"])
                            expect = einfo["size"] if einfo["size"] >= 0 else size
                        with open(part, "r+b") as f:
                            f.seek(have)
                            f.truncate()
                            while True:
                                try:
                                    chunk = src.read(CHUNK)
                                except (OSError, http.client.HTTPException):
                                    raise
                                except Exception as ex:   # bad tag / wrong key / tampered or cut stream
                                    raise DavError("The encrypted download failed its integrity check "
                                                   "(wrong key, or the data was altered or cut off).") from ex
                                cancel.check()
                                if not chunk:
                                    break
                                f.write(chunk)
                                have += len(chunk)
                                add(len(chunk))
                        if expect is not None and have != expect:
                            raise OSError("connection closed before the file was complete")
                        if expect is None and have != size:
                            raise OSError("incomplete file")
                    finally:
                        self._close(conn, cancel)
                    break
                except (OSError, http.client.HTTPException) as e:
                    cancel.check()
                    failures = 1 if have > before else failures + 1
                    if failures >= RETRIES:
                        keep = True                       # connection lost: keep the partial file for Resume
                        cancel.interrupted.add(rel)
                        raise DavError(str(e) or type(e).__name__)
                    cancel.event.wait(failures)
            os.replace(part, target)
            finished = True
            if mtime:
                os.utime(target, (mtime, mtime))
        finally:
            if finished or not (keep or (cancel.keep and cancel.event.is_set())):
                for p in (part, meta, meta + ".tmp"):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
