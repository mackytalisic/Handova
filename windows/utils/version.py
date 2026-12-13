"""Application version displayed by the Windows UI."""
from pathlib import Path

from .paths import app_root


try:
    APP_VERSION = (app_root() / "VERSION").read_text(encoding="utf-8").strip()
except OSError:
    APP_VERSION = ""
