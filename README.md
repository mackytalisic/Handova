# Handova

Handova transfers files between a Windows desktop sender/receiver and an Android companion. The desktop GUI uses Python and CustomTkinter; networking and transfer behavior live in `fb_core.py`. The Android client is a native Java app with Send, Receive, and History pages, nearby discovery, QR pairing, and background transfers.

## Version

Current prerelease: `v1.0.0-rc.1`. The first stable release is planned as `v1.0.0`.

## Repository layout

- `app.py`, `fb_core.py`, `src/` — desktop entry point, transfer core, and GUI.
- `android/app/src/main/` — Android app source and resources.
- `assets/` — Handova product icons.
- `build.py`, `build.bat`, `requirements.txt` — Windows packaging and Python dependencies.
- `README-ANDROID.md` — Android build notes.

## Run and build

Run the desktop app with `python app.py`. Build Windows packages with `python build.py` or `build.bat`. Build the Android APK with `build.bat apk`.

Compatibility identifiers such as the Android application ID, transfer URI and header names, firewall rule names, and existing settings location remain stable for existing installs and peers.

## License

MIT. See [LICENSE](LICENSE).

AI-assisted development: Claude Code (Free) and OpenAI Codex.
