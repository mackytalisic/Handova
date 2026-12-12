"""Resolve packaged resources consistently in source and PyInstaller builds."""
from pathlib import Path
import sys

def app_root():
    frozen_root = getattr(sys, "_MEIPASS", None)
    if frozen_root:
        return Path(frozen_root)
    return Path(__file__).resolve().parents[2]

def asset_path(name):
    """Built app: <app>/assets. From source: <project>/assets, or the original windows/assets."""
    root = app_root()
    if getattr(sys, "_MEIPASS", None):
        return str(root / "assets" / name)
    top = root / "assets" / name
    return str(top if top.exists() else root / "windows" / "assets" / name)
