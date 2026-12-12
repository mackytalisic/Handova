"""
Handova  -  Sender / Receiver file transfer, powered by dufs.
GUI (CustomTkinter). The desktop application is organized in the windows package.

This file is just a launcher. If a Python package is missing it offers to install everything in
requirements.txt for you (source runs only; the packaged Handova.exe already contains them).

  windows/core/        transfer server, firewall, UPnP, diagnostics, and tunnels
  windows/ui/          desktop window, dialogs, and pages
  windows/utils/       config, paths, and QR image helpers

Build:  python build.py      (opens build choices; see build.py --help)
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def _install_requirements(missing):
    """Ask (plain Tk, no extra packages needed) and run pip. Returns True when the app should be restarted."""
    import tkinter as tk
    from tkinter import messagebox
    req = os.path.join(HERE, "requirements.txt")
    root = tk.Tk()
    root.withdraw()
    try:
        if not messagebox.askyesno("Handova", f"Handova needs a few Python packages that are missing ({missing}).\n\n"
                                   "Install them now? (needs an internet connection)"):
            return False
        cmd = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "-r", req]
        try:
            run = subprocess.run(cmd, capture_output=True, text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError as e:
            run = subprocess.CompletedProcess(cmd, 1, "", str(e))
        if run.returncode == 0:
            return True
        log = (run.stdout + "\n" + run.stderr).strip()[-3000:]
        win = tk.Toplevel(root)
        win.title("Handova - install failed")
        tk.Label(win, text="The packages could not be installed. You can copy this text:", anchor="w").pack(fill="x", padx=10, pady=(10, 0))
        box = tk.Text(win, width=90, height=20, wrap="word")
        box.insert("1.0", f"Command: {' '.join(cmd)}\n\n{log}")
        box.pack(padx=10, pady=8)
        def copy():
            root.clipboard_clear(); root.clipboard_append(box.get("1.0", "end")); root.update()
        row = tk.Frame(win); row.pack(pady=(0, 10))
        tk.Button(row, text="Copy", command=copy).pack(side="left", padx=4)
        tk.Button(row, text="Close", command=win.destroy).pack(side="left", padx=4)
        win.grab_set()
        root.wait_window(win)
        return False
    finally:
        root.destroy()


def _load_main():
    try:
        from windows.ui.app import main
        return main
    except ModuleNotFoundError as e:
        if getattr(sys, "frozen", False) or (e.name or "").split(".")[0] == "windows":
            raise
        if _install_requirements(e.name):
            os.execv(sys.executable, [sys.executable] + sys.argv)      # restart with the new packages
        sys.exit(1)


def main():
    _load_main()()


if __name__ == "__main__":
    main()
