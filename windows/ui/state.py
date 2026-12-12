"""
Shared, mutable app-wide state: the on-disk settings snapshot read at startup, the shared
History store, and the detected dufs path.

`DUFS` is read from here as `state.DUFS` (not imported by value) everywhere it is used,
so that when `App.set_dufs` / `App.redetect_dufs` update it, every other module sees the
new value immediately -- there is exactly one place that owns this value.
"""
from .common import History, find_dufs, load_json

SETTINGS0 = load_json("settings.json", {})
DUFS = find_dufs(SETTINGS0.get("dufs_path"))      # custom (Settings) > bundled > PATH > WinGet
HIST = History()
