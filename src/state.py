"""
Shared, mutable app-wide state: the on-disk settings snapshot read at startup, the shared
History store, and the detected rclone path.

`RCLONE` is read from here as `state.RCLONE` (not imported by value) everywhere it is used,
so that when `App.set_rclone` / `App.redetect_rclone` update it, every other module sees the
new value immediately -- there is exactly one place that owns this value.
"""
from .common import History, find_rclone, load_json

SETTINGS0 = load_json("settings.json", {})
RCLONE = find_rclone(SETTINGS0.get("rclone_path"))      # custom (Settings) > bundled > PATH > WinGet
HIST = History()
