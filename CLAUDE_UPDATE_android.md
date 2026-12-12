# Claude update

Paste the update directly below. Summarize changes, changed files, checks and results, and anything still untested.

---

## Android update (Handova for Android)

Scope: Android only. The Windows app was not changed.

### Changes
- **Dist folder**: `android/build-apk.ps1` now writes the APK to `dist\Handova-android-release.apk` (was `dist-handova`). It takes `-DistDir`; `build.py` passes its `--dist-dir` through.
- **QR from a photo (Receive)**: new "Photo" button on the Receive page and in the Add sender sheet. `Net.decodeQr()` reads a QR code from a picture or screenshot (several image sizes, normal and inverted).
- **Swipe between pages**: new `SwipePager` lets a horizontal swipe move between Send, Receive and History, following the finger. Rows that scroll sideways keep their own scrolling.
- **Public IP removed**: the button, `Net.publicIp()` and the related text are gone.
- **Cloudflare public link (Send)**: per-share "Public link (Cloudflare)" switch, usable before or while sharing. A card shows state, link, Copy and a QR code (`https://link/?pin=..&name=..`, same payload as the PC app). Visitors arriving through the link are identified by `CF-Connecting-IP` (only trusted from loopback) and shown as "public link".
- **Cloudflare links on Receive**: a sender can be an `https://` link (typed, pasted with `?pin=`, scanned or read from a photo). `Store.Sender` has a `scheme`; `Net` uses TLS with a hostname check and the right Host header; listing, live-change polling and downloads work over https. Cloudflare error codes get plain messages.
- **How the link works on Android**: cloudflared (arm64, version 2026.11.1) is packaged as `libcloudflared.so`. Android has no `resolv.conf`, so `Tunnel.java` forwards the create-link request (`--quick-service`) and looks up the Cloudflare edge addresses (`--edge`) with Android's resolver. The link is "On" once cloudflared logs "Registered tunnel connection".

### Changed files
- New: `android/app/src/main/java/com/filebridge/android/Tunnel.java`, `SwipePager.java`
- Edited: `Store.java`, `Net.java`, `ShareService.java`, `SendPage.java`, `ReceivePage.java`, `Dialogs.java`, `MainActivity.java`
- Build: `android/app/build.gradle` (downloads cloudflared, SHA-256 check, packages it for arm64, legacy native-lib packaging), `AndroidManifest.xml` (`extractNativeLibs`), `android/build-apk.ps1`, `build.py`
- Docs: `README-ANDROID.md`, this file

### Checks and results
- All Android Java sources compile with `javac --release 17` against the Android 34 `android.jar`. The zxing classes and `R` were stubs, so those calls are not verified against the real library.
- The real cloudflared 2026.11.1 binary (linux-amd64, run on a PC) was tested against a mock quick-service. It accepted `--quick-service` and `--edge`, called `POST /tunnel`, printed the `https://....trycloudflare.com` link and dialed the fixed edge address without a DNS lookup.
- The pinned arm64 SHA-256 (`b155cec3e48e489cfb8e5c602769fb8c771083018d8881d68b4d18a791567c5a`) was computed from my own download of the release, not taken from an official digest.

### Not tested
- No Gradle build and no APK: the sandbox had no Android SDK. The Gradle download task, jniLibs packaging and manifest change are unrun.
- Nothing ran on a phone. Most uncertain: whether Android lets the app start `libcloudflared.so` from its native-library folder, and a real Cloudflare link end to end (phone to PC, phone to phone).
- Photo QR reading, swipe feel and https browsing/downloading are untested on a device.
- Only arm64 phones get public links; other phones see a "not available" message.
- APK size grows by about 38 MB (the binary).

