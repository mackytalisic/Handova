# PasSend for Android

The PasSend Android app mirrors the desktop app in phone form: **Send**, **Receive** and **History** live on a bottom navigation bar, the same way they sit in the desktop sidebar. It uses the same dark palette and talks to the desktop app in both directions.

## Send
- **Several shares**, each with its own name, port, PIN and files. Run as many as you like at once; start and stop each one separately.
- Add **files** and **folders** (folders keep their structure and re-read as the share is browsed). Select several items to remove them, or clear the whole share. The list shows type, size and a warning for anything moved or deleted, and collapses after six rows so it never overlaps.
- **PIN generator**: choose the length (4–12) and the characters (numbers, letters and numbers, or easy-to-read), see its strength, copy it, then use it.
- Pick which of the phone's addresses to share on (Wi-Fi, hotspot, LAN, Tailscale/VPN), with a short guide for each.
- **Public link (Cloudflare)**: a switch per share makes a free `https://….trycloudflare.com` link that works from any network, like the Windows app. It shows the link with Copy and a QR code (link + PIN). Needs an arm64 phone; cloudflared is bundled in the APK.
- **Live card** with address, PIN, a browser link, Copy and QR code.
- **Connected devices**: status (downloading, connected, idle, blocked), current file, progress, speed, bytes sent. Tap a device to block or unblock it. Wrong-PIN lockout like the desktop.
- Shares keep running in the background with a notification (and a Stop button). Receivers refresh automatically when the shared folders change.

## Receive
- **Saved senders** (several), with a status dot, add / edit / remove, **Scan QR**, **Photo** (reads a QR code from a picture or screenshot) and **Nearby** search on the local network. A sender can be `ip:port` or a public `https://` link.
- Folder tree you can expand, **multi-select**, **Download selected** and **Download all**. Whole folders keep their structure; files that are already there with the same size are skipped.
- **Search** across every file on the sender.
- The list **updates by itself** when the sender's files change.
- Shows whether the connection is on the local network (no Internet data) or may use Internet data.
- Choose Downloads or any folder (including an SD card). Progress shows percent, size, speed, ETA and the current files, with Cancel. Downloads continue in the background with a progress notification.

## History
Sent and Received tabs, like the desktop History page, with time, device or sender, size and result. Tap a received entry to open its folder. Clear each list separately.

Swipe left or right to move between Send, Receive and History.

Requires Android 10 or later. The phone and the other device should be on the same LAN or VPN.

## Build a release APK on Windows
Install JDK 17 or later and the Android SDK command-line tools. In SDK Manager install `platform-tools`, `platforms;android-35`, and `build-tools;35.0.0`, and accept the licenses. The first build downloads cloudflared (pinned version, SHA-256 checked) into `android/tooling`, so it needs Internet access. Then run:

```powershell
build.bat apk
```

The same build can be chosen in the regular build dialog or with `python build.py --apk`. The release APK is copied to `dist/PasSend-android-release.apk`. It is signed with the local Android debug key so it installs directly; this is not a Play Store key.
