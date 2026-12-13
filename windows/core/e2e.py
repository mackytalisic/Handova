"""End-to-end encryption for PUBLIC-LINK (Cloudflare tunnel) transfers only.

Local LAN / hotspot transfers never use this module: they stay plaintext for raw speed.

Stream format (identical in the Python, Java and browser implementations)
  body   = "HVE1" | salt(8 random bytes, new for every response) | chunk_0 | chunk_1 | ...
  chunk  = AES-256-GCM(key, nonce, plaintext_chunk) = ciphertext | 16-byte tag
  nonce  = salt(8) | big-endian uint32 absolute chunk index (file offset // CHUNK)
  aad    = "HVE1" | 0x01 for the last chunk of the file, 0x00 for every other chunk
  Every chunk but the last carries exactly CHUNK (64 KiB) plaintext bytes, so framing needs no length
  fields, a resume can start on any chunk boundary, and a truncated stream fails its integrity check
  (the last chunk it delivers was sealed as "not last").

The key is generated per share session and travels only in the link's URL fragment (#key=<base64url>),
which browsers and HTTP clients never send to the server, Cloudflare or any proxy log. The PIN (HTTP Basic
auth) is separate: it still reaches the edge, but it cannot decrypt anything.

What stays visible to the edge: file names/paths, sizes and the folder listing. File CONTENT does not.
"""
import base64
import os
import re
import struct

MAGIC = b"HVE1"
CHUNK = 64 * 1024
TAG = 16
SALT = 8
HEADER = len(MAGIC) + SALT
KEY_BYTES = 32
HDR_NAME = "X-Handova-Enc"                 # response header: "v1; chunk=65536; start=<plaintext offset>; size=<total>"

_KEY_RE = re.compile(r"(?:^|[&#])key=([A-Za-z0-9_-]{43})(?:&|$)")


def _aesgcm():
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as e:               # fail closed: a public link must never fall back to plaintext
        raise RuntimeError("End-to-end encryption needs the 'cryptography' package (pip install cryptography).") from e
    return AESGCM


def available():
    try:
        _aesgcm()
        return True
    except RuntimeError:
        return False


def new_key():
    return os.urandom(KEY_BYTES)


def b64u(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def key_from_b64u(s):
    k = base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    if len(k) != KEY_BYTES:
        raise ValueError("bad key length")
    return k


def key_from_fragment(fragment):
    """'key=abc...' (with or without the leading '#') -> 32 raw bytes, or None."""
    m = _KEY_RE.search("#" + (fragment or "").lstrip("#"))
    if not m:
        return None
    try:
        return key_from_b64u(m.group(1))
    except ValueError:
        return None


def with_key(url, key):
    """Append the decryption key to a public link as a URL fragment."""
    return f"{url.split('#', 1)[0]}#key={b64u(key)}" if key else url


def strip_key(url):
    return url.split("#", 1)[0]


def enc_length(plain_len):
    chunks = max(1, -(-plain_len // CHUNK))
    return HEADER + plain_len + TAG * chunks


def header_value(start, size):
    return f"v1; chunk={CHUNK}; start={start}; size={size}"


def parse_header(value):
    """-> dict(start=, size=) or None when the value is not a v1 stream header."""
    if not value or not value.strip().lower().startswith("v1"):
        return None
    out = {}
    for part in value.split(";")[1:]:
        k, _, v = part.strip().partition("=")
        if v.isdigit():
            out[k] = int(v)
    if out.get("chunk", CHUNK) != CHUNK:
        return None
    return {"start": out.get("start", 0), "size": out.get("size", -1)}


def _nonce(salt, index):
    return salt + struct.pack(">I", index & 0xFFFFFFFF)


def encrypt_stream(key, read, plain_len, start_offset=0):
    """Generator of ciphertext pieces for `plain_len` plaintext bytes that begin at file offset `start_offset`
    (must be a multiple of CHUNK). `read(n)` returns up to n plaintext bytes ('' / b'' at EOF).
    Raises OSError if the source ends early (the caller then drops the connection)."""
    aes = _aesgcm()(key)
    salt = os.urandom(SALT)
    index = start_offset // CHUNK
    yield MAGIC + salt
    left = plain_len
    while True:
        want = min(CHUNK, left)
        buf = b""
        while len(buf) < want:
            piece = read(want - len(buf))
            if not piece:
                raise OSError("source ended early")
            buf += piece
        left -= len(buf)
        yield aes.encrypt(_nonce(salt, index), buf, MAGIC + (b"\x01" if left == 0 else b"\x00"))
        index += 1
        if left == 0:
            return


class Decryptor:
    """Incremental decrypter: feed() ciphertext as it arrives, finish() at end of stream."""

    def __init__(self, key, start_offset=0):
        self.aes = _aesgcm()(key)
        self.index = start_offset // CHUNK
        self.buf = bytearray()
        self.salt = None
        self.done = False

    def _open(self, chunk, final):
        pt = self.aes.decrypt(_nonce(self.salt, self.index), bytes(chunk), MAGIC + (b"\x01" if final else b"\x00"))
        self.index += 1
        return pt

    def feed(self, data):
        self.buf += data
        out = []
        if self.salt is None:
            if len(self.buf) < HEADER:
                return b""
            if bytes(self.buf[:4]) != MAGIC:
                raise ValueError("not an encrypted PasSend stream")
            self.salt = bytes(self.buf[4:HEADER])
            del self.buf[:HEADER]
        full = CHUNK + TAG
        while len(self.buf) > full:              # more data follows, so this chunk cannot be the last one
            out.append(self._open(self.buf[:full], False))
            del self.buf[:full]
        return b"".join(out)

    def finish(self):
        if self.salt is None or len(self.buf) < TAG:
            raise ValueError("encrypted stream ended early")
        pt = self._open(self.buf, True)           # fails if the stream was cut at a chunk boundary
        self.buf.clear()
        self.done = True
        return pt


class DecryptReader:
    """File-like wrapper: read(n) returns decrypted bytes from a response carrying an encrypted stream.
    `skip` plaintext bytes are dropped first (resume from the middle of a chunk)."""

    def __init__(self, resp, key, start_offset=0, skip=0, step=262144):
        self.resp, self.dec, self.skip, self.step = resp, Decryptor(key, start_offset), skip, step
        self.out = bytearray()
        self.eof = False

    def read(self, n=-1):
        while not self.eof and (n < 0 or len(self.out) < n):
            raw = self.resp.read(self.step)
            if raw:
                data = self.dec.feed(raw)
            else:
                data = self.dec.finish()
                self.eof = True
            if self.skip and data:
                cut = min(self.skip, len(data))
                data, self.skip = data[cut:], self.skip - cut
            self.out += data
        if n < 0 or n >= len(self.out):
            n = len(self.out)
        piece = bytes(self.out[:n])
        del self.out[:n]
        return piece
