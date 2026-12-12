"""Small persistent diagnostics log for issues shown in Handova's logs panel."""

from collections import deque
from pathlib import Path
import threading
import time

from .config import config_dir

_LOCK = threading.Lock()
_RECENT = deque(maxlen=800)
_MAX_LOG_BYTES = 1_000_000


def diagnostics_log_path():
    return Path(config_dir()) / "diagnostics.log"


def log_diagnostic(source, message):
    lines = [line.strip() for line in str(message).splitlines() if line.strip()]
    if not lines:
        return
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    entries = [f"{stamp} [{source}] {line}" for line in lines]
    with _LOCK:
        _RECENT.extend(entries)
        try:
            path = diagnostics_log_path()
            if path.exists() and path.stat().st_size >= _MAX_LOG_BYTES:
                rotated = path.with_name(path.name + ".1")
                try:
                    rotated.unlink()
                except FileNotFoundError:
                    pass
                path.replace(rotated)
            with path.open("a", encoding="utf-8") as stream:
                stream.write("\n".join(entries) + "\n")
        except OSError:
            pass


def recent_diagnostics(limit=500):
    try:
        path = diagnostics_log_path()
        old = path.with_name(path.name + ".1")
        lines = []
        if old.is_file():
            lines.extend(old.read_text(encoding="utf-8", errors="replace").splitlines())
        if path.is_file():
            lines.extend(path.read_text(encoding="utf-8", errors="replace").splitlines())
        if lines:
            return lines[-limit:]
    except OSError:
        pass
    with _LOCK:
        return list(_RECENT)[-limit:]
