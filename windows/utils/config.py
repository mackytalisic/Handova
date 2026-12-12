"""Persistent user configuration paths and JSON helpers."""
import json
import os

CONFIG_DIR_NAME = "FileBridge"  # Preserve the established per-user settings directory.

def config_dir():
    path = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), CONFIG_DIR_NAME)
    os.makedirs(path, exist_ok=True)
    return path

def load_json(name, default):
    try:
        with open(os.path.join(config_dir(), name), encoding="utf-8") as stream:
            return json.load(stream)
    except Exception:
        return default

def save_json(name, data):
    with open(os.path.join(config_dir(), name), "w", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2)
