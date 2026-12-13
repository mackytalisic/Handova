# PasSend

**PasSend is free.** No account, no ads, no subscription, no file-size limit and no cloud upload. It is open source under the MIT license.

PasSend sends files between a Windows PC and an Android phone, in both directions, straight from one device to the other. Share files or folders from either side, protect them with a PIN, and download them on the other device by typing an address, scanning a QR code, or picking the device from a nearby list.

![PasSend on a laptop and two phones](docs/screenshots/overview.png)

## Contents

- [How it works](#how-it-works)
- [Features](#features)
- [Screenshots](#screenshots)
- [Sharing addresses](#sharing-addresses)
- [Build the Android app](#build-the-android-app)
- [Run and build the Windows app](#run-and-build-the-windows-app)
- [Repository layout](#repository-layout)
- [Tests](#tests)
- [License](#license)

## How it works

Every transfer has a **sender** and a **receiver**. Both the Windows app and the Android app can be either, and each has three pages: **Send**, **Receive** and **History**.

1. **Pick what to share (sender).** On the Send page, add files and folders to a share. A share has its own name, port and PIN. You can run several shares at once, and start or stop each one separately.
2. **Choose how it can be reached (sender).** Tick one or more of the device's addresses (LAN cable, Wi-Fi, hotspot, Tailscale/VPN), or a free public `https://` link that works from any network. Then press **Start sharing**.
3. **Give the other person the details (sender).** The share shows its address and PIN with a **Copy** button and a **QR code**. Nothing leaves your device until someone connects with the right PIN.
4. **Connect (receiver).** On the Receive page, add the sender by typing `ip:port` or a public link, scanning its QR code, reading a QR from a photo or screenshot, pasting its copied details, or choosing it from **Nearby**. Enter the PIN.
5. **Pick and download (receiver).** Browse the sender's files as a tree, tick what you want, or search every file, then press **Download selected** or **Download all**. Folders keep their structure, and files already there with the same size are skipped. The list refreshes by itself when the sender's files change.
6. **Watch and control (both sides).** The sender sees each connected device with its status, current file, progress and speed, and can block or unblock a device. The receiver sees percent, size, speed and time left, and can pause or cancel. Both sides keep a **History** of what was sent and received.

Under the hood, the sender runs a small file server protected by the PIN: [dufs](https://github.com/sigoden/dufs) on Windows and a built-in server on Android. The receiver is a client that lists and downloads from it. On the same network, transfers go directly between the two devices over the local network and use no Internet data. A wrong-PIN lockout applies per visitor. The optional public link is created with Cloudflare (or SSH on Windows) and carries the same PIN, so the files are still not open to anyone who only has the link.

```
 Sender (Windows or Android)                     Receiver (Windows or Android)
 ┌───────────────────────────┐   LAN / Wi-Fi    ┌───────────────────────────┐
 │ Share: files + folders    │ ───────────────► │ Add sender: ip:port, QR,  │
 │ Port + PIN                │   or public      │ Nearby, link              │
 │ Address / QR / public link│   https link     │ Pick files → Download     │
 └───────────────────────────┘                  └───────────────────────────┘
```

## Features

### Windows
- Several shares at once, each with its own port, PIN and files.
- Per-address switches: stop or enable one address (LAN, Wi-Fi, Tailscale, public link) without stopping the share.
- Windows Firewall rule added automatically when a network address is on.
- Receiver QR pairing from an image file, a clipboard image, or a live camera. The camera list includes DirectShow devices such as DroidCam, Iriun, Camo and OBS.
- Connected-devices table with block / unblock, live speed and sent totals.
- **Details** shows every setup step with its error and fix. Every error window has a **Copy** button.
- System tray icon, history with search and filters, and a first-run check for the file server.

### Android
- Several shares, each with its own name, port, PIN and files. Folders keep their structure.
- **PIN generator**: choose 4–12 characters, numbers, letters and numbers, or easy-to-read, and see its strength.
- Share on any of the phone's addresses (Wi-Fi, hotspot, LAN, Tailscale/VPN), each with a short guide.
- **Public link (Cloudflare)** per share with Copy and QR. Needs an arm64 phone; `cloudflared` is bundled in the APK.
- Saved senders with status dots, **Scan QR**, **Photo** (QR from a picture or screenshot) and **Nearby** search.
- Search across every file on the sender, multi-select, and a choice of Downloads or any folder, including an SD card.
- Shares and downloads keep running in the background with a notification (with a Stop button for shares).
- Swipe left or right to move between Send, Receive and History.
- Requires Android 10 or later. Both devices should be on the same LAN or VPN, or use the public link.

## Screenshots

### Windows

| Send | Receive |
| --- | --- |
| ![Windows Send page](docs/screenshots/windows-send.png) | ![Windows Receive page](docs/screenshots/windows-receive.png) |

| History |
| --- |
| ![Windows History page](docs/screenshots/windows-history.png) |

### Android

| Send | Sharing | Receive | History |
| --- | --- | --- | --- |
| <img src="docs/screenshots/android-send.png" width="200"> | <img src="docs/screenshots/android-sharing.png" width="200"> | <img src="docs/screenshots/android-receive.png" width="200"> | <img src="docs/screenshots/android-history.png" width="200"> |

*The Windows pages are captured from the app. The Android screens are renderings built from the app's own layout, colors and icons. All file names, devices and PINs shown are sample data.*

## Sharing addresses

Router port forwarding and public-IP sharing are no longer offered, because most ISPs use CGNAT. When you start a share, PasSend asks **which addresses it should be reachable on**: tick one, several or all of the device's network addresses and/or a free public https link. On Windows, each ticked address becomes its own listener on the share's port (`ShareProxy.listen` / `unlisten`, plus an always-on `127.0.0.1` used by the public link).

While the share runs, the Send page lists every address with its own switch to stop or enable just that address (stopping also cuts downloads that came in through it), plus Copy and QR. The Windows Firewall rule is only added when a network address is on (`netsetup.AutoSetup`, hook `need_firewall`). The public link is created with cloudflared (default) or SSH; see Settings > Public link method. The old router / NAT / internet steps remain in `netsetup.py` for tests but are not used by the UI.

Public link and receivers: a PasSend receiver on a PC accepts the link too (type or scan it; the QR "PasSend app" mode carries the PIN). Behind the link, `fb_core` reads the visitor-address header of the provider in use (`CF-Connecting-IP` for Cloudflare, the rightmost `X-Forwarded-For` for SSH), but only when the connection comes from this PC, so every visitor shows up as their own device and the PIN lockout stays per visitor and cannot be spoofed. The Android app offers the same send and receive flows with a native interface.

dufs (used only for sending on Windows) is downloaded and checksum-verified from the first-run dialog if it is missing. Missing Python packages are offered for install when running from source.

## Build the Android app

Install JDK 17 or later and the Android SDK command-line tools. In SDK Manager install `platform-tools`, `platforms;android-35` and `build-tools;35.0.0`, and accept the licenses. The first build downloads cloudflared (pinned version, SHA-256 checked) into `android/tooling`, so it needs Internet access. Then run, on Windows:

```powershell
build.bat apk
```

The same build can be chosen in the regular build dialog or with `python build.py --apk`. The release APK is copied to `dist/PasSend-android-release.apk`. It is signed with the local Android debug key so it installs directly; this is not a Play Store key.

## Run and build the Windows app

Run the desktop app from source with:

```
pip install -r requirements.txt
python app.py
```

Build Windows packages with `python build.py` or `build.bat`. In a built app, icons are in `assets/` and helper programs in `bin/`, both directly beside `PasSend.exe`.

## Repository layout

- `app.py`, `windows/` — desktop launcher and package, organized into `ui/`, `core/` and `utils/`. `assets/` at the project root is used if it exists, otherwise `windows/assets/`.
- `android/app/src/main/` — Android app source and resources.
- `build.py`, `build.bat`, `build/`, `dist/`, `requirements.txt` — Windows packaging configuration and outputs.
- `installer/` — Windows installer script.
- `docs/screenshots/` — images used in this README.

Compatibility identifiers such as the Android application ID, transfer URI and header names, firewall rule names, and existing settings location remain stable for existing installs and peers.

## Version

Current stable release: `v1.0.1`.


## License

PasSend is free and open source under the MIT license. See [LICENSE](LICENSE).

AI-assisted development: Claude Code (Free) and OpenAI Codex.
