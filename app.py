"""
Handova  -  Sender / Receiver file transfer, powered by rclone.
GUI (CustomTkinter). All networking lives in fb_core.py; the GUI itself lives in src/.

This file is now just a launcher -- see src/ for the actual code:
  src/common.py        shared imports, theme colours, small Tk/CTk helpers
  src/state.py          shared app-wide state (settings snapshot, History store, rclone path)
  src/dialogs.py        Dialog base class + every pop-up window (Settings, Scan QR, ...)
  src/widgets.py        small reusable widgets (ProgressPanel)
  src/sender_page.py    the Send tab
  src/receiver_page.py  the Receive tab
  src/history_page.py   the History tab
  src/app.py            the main window (App) and the serve/GUI entry point

Build:  python build.py      (opens build choices; see build.py --help)
"""
from src.app import main

if __name__ == "__main__":
    main()
