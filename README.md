# Handova

Handova transfers files between a Windows desktop sender/receiver and an Android companion. The desktop GUI uses Python and CustomTkinter; desktop code lives in the `windows/` package. The Android client is a native Java app with Send, Receive, and History pages, nearby discovery, QR pairing, and background transfers.

Receiver QR pairing reads image files and clipboard images with Pillow and pyzbar. Camera scanning runs inside the app (no browser): a camera dropdown lists every Windows DirectShow video device, including phone/virtual cameras such as DroidCam, Iriun, Camo and OBS, and a small live preview shows while scanning. Frames come from a small built-in DirectShow module (`windows/utils/dshow.py`, comtypes only) and are decoded with pyzbar, so no OpenCV or numpy is bundled. Cameras that only exist as Media Foundation devices will not be listed; use Image or Paste for those.

## Version

Current prerelease: `v1.0.0-rc.1`. The first stable release is planned as `v1.0.0`.

## Repository layout

- `app.py`, `windows/` — desktop launcher and package, organized into `ui/`, `core/`, and `utils/`. In a built app, icons are in `assets/` and helper programs in `bin/`, both directly beside `Handova.exe`; there is no `windows/` folder in the build. `assets/` at the project root is used if it exists, otherwise `windows/assets/`.
- `android/app/src/main/` — Android app source and resources.
- `build.py`, `build.bat`, `build/`, `dist/`, `requirements.txt` — Windows packaging configuration and outputs.
- `README-ANDROID.md` — Android build notes.

## Sharing (addresses)

Router port forwarding / public-IP sharing is no longer offered (most ISPs use CGNAT). When you start a share, Handova asks
**which addresses it should be reachable on**: tick one, several or all of this PC's network addresses (LAN cable, Wi-Fi,
Hotspot, Tailscale …) and/or a free public https link. Each ticked address becomes its own listener on the share's port
(`ShareProxy.listen` / `unlisten`, plus an always-on 127.0.0.1 used by the public link).

While the share runs, the Send tab lists every address with its own switch to **stop or enable just that address**
(stopping also cuts downloads that came in through it), plus Copy and QR. The PIN has a Copy button. The Windows Firewall rule
is only added when a network address is on (`netsetup.AutoSetup`, hook `need_firewall`); the public link is created with
cloudflared (default) or SSH, see Settings > Public link method. The old router / NAT / internet steps remain in
`netsetup.py` for tests but are not used by the UI.

**Details** shows every step with its error and fix, and every error window in the app has a **Copy** button. dufs (used only
for sending) is downloaded and checksum-verified from the first-run dialog if it is missing; missing Python packages are offered for install when running from source.

Public link and receivers: a Handova receiver on a PC accepts the link too (type or scan it; the QR "Handova app"
mode carries the PIN). Behind the link, `fb_core` reads the visitor-address header of the provider in use (`CF-Connecting-IP` for Cloudflare, the rightmost `X-Forwarded-For` for SSH), but only when the
connection comes from this PC, so every visitor shows up as their own device and the PIN lockout stays per visitor
and cannot be spoofed. The Android app has not been changed; use a browser, Tailscale or the direct address there.

## Tests

`python tests/test_netsetup.py` runs the engine against fake routers, a fake download site and a fake cloudflared
(using `tests/stubs/fb_core.py`, a test double that must never be shipped).
`python tests/test_fbcore.py` tests the real `fb_core` proxy changes and https-link parsing.

## Run and build

Run the desktop app with `python app.py`. Build Windows packages with `python build.py` or `build.bat`. Build the Android APK with `build.bat apk`.

Compatibility identifiers such as the Android application ID, transfer URI and header names, firewall rule names, and existing settings location remain stable for existing installs and peers.

## License

MIT. See [LICENSE](LICENSE).

AI-assisted development: Claude Code (Free) and OpenAI Codex.
