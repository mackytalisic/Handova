"""
PasSend build script  ->  dist/PasSend.zip (portable) and dist/PasSend-Setup.exe (installer)

dufs is tiny (about 2 MB) and Windows outputs bundle it automatically now, so there is nothing to
install separately on first run.

  python build.py                 open a terminal menu (ZIP only by default, no GUI window)
  python build.py --no-bundle     omit dufs from Windows outputs anyway (not the APK)
  python build.py --dufs PATH   use this dufs.exe in Windows outputs
  python build.py --package-only ZIP an existing dist/PasSend folder
  python build.py --dist-dir dist-next build into a different output folder
  python build.py --installer     Windows installer (Inno Setup): Program Files + uninstaller
  python build.py --layout internal   keep PyInstaller's _internal folder (default is flat)
  python build.py --apk           build the Android APK only
  python build.py --zip --apk      build the Windows ZIP and Android APK
  python build.py --dry-run       only print what would be done
"""
import argparse
import glob
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
WIN = os.name == "nt"
EXE = "dufs.exe" if WIN else "dufs"
APP_DIST = os.path.join(HERE, "dist")
APP_BUILD = os.path.join(HERE, "build")
APP_NAME = "PasSend"
with open(os.path.join(HERE, "VERSION"), encoding="utf-8") as _version_file:
    APP_VERSION = _version_file.read().strip()
INNO_SCRIPT = os.path.join(HERE, "installer", "PasSend.iss")
BUNDLE_ASSETS = "assets"        # where icons land in the built app: <app>/assets (no windows/ folder)


def _enable_ansi():
    """Turn on ANSI escape-code processing in the classic Windows console (no-op elsewhere
    and on modern Windows Terminal, where it's already on)."""
    if not WIN:
        return
    import ctypes
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.GetStdHandle(-11)
    mode = ctypes.c_uint32()
    if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
        kernel32.SetConsoleMode(handle, mode.value | 0x0004)


def _supports_color():
    if os.environ.get("NO_COLOR"):
        return False
    try:
        return sys.stdout.isatty()
    except Exception:
        return False


_enable_ansi()
_COLOR = _supports_color()


def _c(code):
    return code if _COLOR else ""


C_RESET = _c("\x1b[0m")
C_BOLD = _c("\x1b[1m")
C_DIM = _c("\x1b[2m")
C_CYAN = _c("\x1b[36m")
C_GREEN = _c("\x1b[32m")
C_YELLOW = _c("\x1b[33m")


def _progress_bar(fraction, width=28):
    """A plain-text progress bar, e.g. '[#######---------------] 32%'."""
    fraction = max(0.0, min(1.0, fraction))
    filled = int(round(width * fraction))
    return f"[{'#' * filled}{'-' * (width - filled)}] {int(round(fraction * 100)):3d}%"


class Stages:
    """Prints a '[n/total]' header with a progress bar before each build step, and a
    done/elapsed line after it. All in the same console window -- nothing pops up."""

    def __init__(self, labels, enabled=True):
        self.labels = labels
        self.total = len(labels)
        self.index = 0
        self.enabled = enabled and self.total > 0
        self._t0 = time.time()

    def start(self, label=None):
        if not self.enabled:
            return self
        self.index += 1
        text = label if label is not None else self.labels[self.index - 1]
        bar = _progress_bar((self.index - 1) / self.total)
        print(f"\n{C_BOLD}{C_CYAN}[{self.index}/{self.total}]{C_RESET} {text}")
        print(f"  {C_DIM}{bar}{C_RESET}")
        self._t0 = time.time()
        return self

    def done(self, note=""):
        if not self.enabled:
            return
        elapsed = time.time() - self._t0
        bar = _progress_bar(self.index / self.total)
        extra = f"  {note}" if note else ""
        print(f"  {C_GREEN}{bar}{C_RESET}  done in {elapsed:.1f}s{extra}")


def run_step(cmd, cwd=None, label=None):
    """Run a subprocess showing a spinner and elapsed time on one line (same window,
    no pop-up). Prints the tail of its output and raises CalledProcessError on failure."""
    label = label or os.path.basename(cmd[0])
    printable = " ".join(f'"{c}"' if " " in c else c for c in cmd)
    print(f"{C_DIM}$ {printable}{C_RESET}")
    start = time.time()
    proc = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, bufsize=1, encoding="utf-8", errors="replace")
    frames = "|/-\\"
    i = 0
    tail = []
    while True:
        line = proc.stdout.readline()
        if line:
            tail.append(line.rstrip("\n"))
            tail = tail[-40:]
        elif proc.poll() is not None:
            break
        else:
            time.sleep(0.08)
        elapsed = time.time() - start
        print(f"\r{label}  {frames[i % len(frames)]}  {elapsed:5.1f}s   ", end="", flush=True)
        i += 1
    rc = proc.wait()
    elapsed = time.time() - start
    if rc != 0:
        print(f"\r{C_YELLOW}{label}  FAILED after {elapsed:.1f}s{C_RESET}" + " " * 12)
        if tail:
            print(C_DIM + "\n".join(tail) + C_RESET)
        raise subprocess.CalledProcessError(rc, cmd)
    print(f"\r{label}  {C_GREEN}done{C_RESET} in {elapsed:.1f}s" + " " * 15)


def assets_dir():
    """Source icons: <project>/assets if present, else the original windows/assets."""
    top = os.path.join(HERE, "assets")
    return top if os.path.isdir(top) else os.path.join(HERE, "windows", "assets")

# Modules PasSend never imports. If a rebuilt app ever reports a missing module, remove it from here first.
EXCLUDED_MODULES = (
    "numpy", "cv2",                                        # large, never used
    "PIL._avif", "PIL._webp", "PIL._imagingcms", "PIL.ImageCms",   # Pillow codecs/colour management not used
    "sqlite3", "unittest", "pydoc", "doctest", "lib2to3", "distutils", "setuptools",
    "pkg_resources", "idlelib", "turtle", "turtledemo", "tkinter.test", "ensurepip",
)

# Data PyInstaller copies for Tcl/Tk that PasSend does not need (hundreds of tiny files).
# Paths are relative to the folder that holds the app's supporting files; missing ones are ignored.
PRUNE_PATHS = (
    "_tcl_data/tzdata", "_tcl_data/msgs", "_tk_data/msgs",   # PyInstaller 6 names
    "tcl/tzdata", "tcl/msgs", "tk/msgs",                      # older names
)


def make_portable_zip(app_dir):
    """Package the onedir build for extraction anywhere, without a runtime temp extract."""
    dist = os.path.dirname(app_dir)
    target = os.path.join(dist, f"{APP_NAME}.zip")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as zf:
        for root, _, files in os.walk(app_dir):
            for filename in files:
                path = os.path.join(root, filename)
                zf.write(path, os.path.relpath(path, dist))
    return target


def remove_legacy_qrscan(app_dir):
    """Keep an old downloaded camera scanner out of newly packaged builds."""
    old_scanner = os.path.join(app_dir, "bin", "qrscan.exe")
    if os.path.isfile(old_scanner):
        os.remove(old_scanner)


def _remove_build_target(path, parent):
    """Remove one build target, refusing the parent itself or paths outside it."""
    parent = os.path.abspath(parent)
    path = os.path.abspath(path)
    try:
        inside_parent = os.path.commonpath((parent, path)) == parent
    except ValueError:
        inside_parent = False
    if path == parent or not inside_parent:
        raise ValueError(f"Refusing to remove path outside the build target: {path}")
    if os.path.islink(path):
        os.unlink(path)
    elif os.path.isdir(path):
        shutil.rmtree(path)
    elif os.path.exists(path):
        os.remove(path)


def clean_build_outputs():
    """Clear this project's PyInstaller workspace and named PasSend dist outputs."""
    if os.path.abspath(APP_DIST) == os.path.abspath(HERE):
        raise ValueError("--dist-dir cannot be the project root")

    _remove_build_target(APP_BUILD, HERE)
    for name in (APP_NAME, f"{APP_NAME}.zip", f"{APP_NAME}-Setup.exe",
                 f"{APP_NAME}-android-release.apk", f"{APP_NAME}.exe"):
        _remove_build_target(os.path.join(APP_DIST, name), APP_DIST)
    os.makedirs(APP_DIST, exist_ok=True)


_BUILD_OPTIONS = [
    # [key, label, checked-by-default]
    ["include_zip", "Portable ZIP (.zip)", True],
    ["include_installer", "Windows installer (.exe)", False],
    ["include_apk", "Android app (.apk)", False],
]


def choose_build_options():
    """Terminal-only build menu: no GUI window, nothing but `python build.py` needed.
    Portable ZIP is checked by default. dufs is tiny, so Windows outputs always bundle
    it -- there is no checkbox for that any more."""
    options = [row[:] for row in _BUILD_OPTIONS]   # work on a fresh copy each run
    if WIN:
        try:
            return _choose_build_options_arrows(options)
        except Exception:
            pass    # fall back to the plain numbered menu if arrow-key input isn't usable
    return _choose_build_options_numbered(options)


def _render_build_menu(options, idx=None):
    print(f"\n{C_BOLD}Build PasSend{C_RESET}")
    print(f"{C_DIM}dufs (about 2 MB) is always bundled with Windows outputs.{C_RESET}\n")
    for i, (_, label, checked) in enumerate(options):
        marker = f"{C_GREEN}x{C_RESET}" if checked else " "
        cursor = f"{C_CYAN}>{C_RESET}" if i == idx else " "
        number = f"{i + 1}. " if idx is None else ""
        print(f" {cursor} [{marker}] {number}{label}")
    print()


def _choose_build_options_arrows(options):
    """Windows-only arrow-key menu: Up/Down to move, Space to toggle, Enter to build, Esc to cancel."""
    import msvcrt

    idx = 0

    def redraw():
        os.system("cls")
        print(f"{C_DIM}Up/Down to move, Space to toggle, Enter to build, Esc to cancel{C_RESET}")
        _render_build_menu(options, idx)

    redraw()
    while True:
        ch = msvcrt.getch()
        if ch in (b"\xe0", b"\x00"):            # arrow-key prefix
            ch2 = msvcrt.getch()
            if ch2 == b"H":                      # up
                idx = (idx - 1) % len(options)
            elif ch2 == b"P":                    # down
                idx = (idx + 1) % len(options)
            redraw()
        elif ch == b" ":
            options[idx][2] = not options[idx][2]
            redraw()
        elif ch in (b"\r", b"\n"):
            if not any(o[2] for o in options):
                print(f"{C_YELLOW}Select at least one output.{C_RESET}")
                msvcrt.getch()
                redraw()
                continue
            return {key: checked for key, _, checked in options}
        elif ch == b"\x1b":                      # Esc
            return None


def _choose_build_options_numbered(options):
    """Plain terminal fallback for anything without arrow-key input: type a number to
    toggle, Enter with no number to build, 'q' to cancel. Works over any terminal or SSH."""
    while True:
        _render_build_menu(options)
        print("Type a number to toggle, Enter to build with the current selection, or 'q' to cancel.")
        choice = input("> ").strip().lower()
        if choice == "q":
            return None
        if choice == "":
            if not any(o[2] for o in options):
                print("Select at least one output.")
                continue
            return {key: checked for key, _, checked in options}
        if choice.isdigit() and 1 <= int(choice) <= len(options):
            options[int(choice) - 1][2] = not options[int(choice) - 1][2]
        else:
            print(f"Not a valid choice: {choice!r}")


def find_iscc():
    """Locate the Inno Setup command-line compiler."""
    cands = [shutil.which("ISCC")]
    for env in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            cands += [os.path.join(base, "Inno Setup 6", "ISCC.exe"),
                      os.path.join(base, "Programs", "Inno Setup 6", "ISCC.exe")]
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return None


def ensure_iscc():
    iscc = find_iscc()
    if iscc:
        return iscc
    print("Inno Setup was not found. Installing it with winget...")
    try:
        subprocess.call(["winget", "install", "-e", "--id", "JRSoftware.InnoSetup",
                         "--accept-source-agreements", "--accept-package-agreements"])
    except OSError:
        pass
    return find_iscc()


def make_windows_installer(app_dir, version=APP_VERSION):
    """Compile installer/PasSend.iss into dist/PasSend-Setup.exe (Program Files + uninstaller)."""
    if not WIN:
        print("The Windows installer can only be built on Windows.")
        return None
    iscc = ensure_iscc()
    if not iscc:
        sys.exit("Inno Setup (ISCC.exe) was not found. Install it with: winget install JRSoftware.InnoSetup")
    dist = os.path.dirname(app_dir)
    os.makedirs(APP_BUILD, exist_ok=True)
    icon_dir, ico = prepare_windows_icon()
    try:
        run_step([iscc, "/Q", f"/DAppVersion={version}", f"/DSourceDir={app_dir}",
                 f"/DOutputDir={dist}", f"/DIconFile={ico}", INNO_SCRIPT], label="Inno Setup")
    finally:
        shutil.rmtree(icon_dir, ignore_errors=True)
    return os.path.join(dist, f"{APP_NAME}-Setup.exe")


def prune_bundle(contents_dir):
    """Delete unused Tcl/Tk data from the built app. Returns the bytes freed."""
    freed = 0
    for rel in PRUNE_PATHS:
        path = os.path.join(contents_dir, *rel.split("/"))
        if not os.path.isdir(path):
            continue
        for root, _, files in os.walk(path):
            for name in files:
                try:
                    freed += os.path.getsize(os.path.join(root, name))
                except OSError:
                    pass
        shutil.rmtree(path, ignore_errors=True)
    return freed


def print_size_report(app_dir, top=8):
    """Print total size, file count and the largest files so size changes are easy to check."""
    entries, total = [], 0
    for root, _, files in os.walk(app_dir):
        for name in files:
            path = os.path.join(root, name)
            size = os.path.getsize(path)
            total += size
            entries.append((size, os.path.relpath(path, app_dir)))
    print(f"\nApp folder: {len(entries)} files, {total / 1048576:.2f} MiB")
    for size, rel in sorted(entries, reverse=True)[:top]:
        print(f"  {size / 1048576:7.2f} MiB  {rel}")


def prepare_windows_icon():
    """Create a disposable ICO for PyInstaller without overwriting the source asset."""
    from PIL import Image

    png = os.path.join(assets_dir(), "pas_send.png")
    icon_dir = tempfile.mkdtemp(prefix="pas-send-icon-", dir=APP_BUILD)
    ico = os.path.join(icon_dir, "pas_send.ico")
    try:
        with Image.open(png) as source, open(ico, "wb") as output:
            source.convert("RGBA").save(
                output, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48),
                                               (64, 64), (128, 128), (256, 256)])
    except Exception:
        shutil.rmtree(icon_dir, ignore_errors=True)
        raise
    return icon_dir, ico


def refresh_windows_explorer_icon(exe_path):
    """Tell Explorer to discard any cached icon for the rebuilt executable."""
    if not WIN:
        return
    import ctypes

    # SHCNE_UPDATEITEM | SHCNF_PATHW refreshes the icon for this exact output path.
    ctypes.windll.shell32.SHChangeNotify(0x00002000, 0x0005, ctypes.c_wchar_p(exe_path), None)


def find_dufs(explicit=None):
    cands = [explicit, os.path.join(HERE, "windows", "bin", EXE), os.path.join(HERE, "bin", EXE), os.path.join(HERE, EXE)]
    local = os.environ.get("LOCALAPPDATA", "")
    if local:
        cands += glob.glob(os.path.join(local, "Microsoft", "WinGet", "Packages", "sigoden.Dufs*", "**", EXE),
                           recursive=True)
    cands.append(shutil.which("dufs"))
    for c in cands:
        if c and os.path.isfile(c):
            return os.path.abspath(c)
    return None


def build_android_apk(dry_run=False):
    """Build the Android release APK using the project's PowerShell build script."""
    if not WIN:
        sys.exit("The Android APK helper currently requires Windows PowerShell.")
    script = os.path.join(HERE, "android", "build-apk.ps1")
    if not os.path.isfile(script):
        sys.exit("Android build script not found: " + script)
    cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script, "-DistDir", APP_DIST]
    target = os.path.join(APP_DIST, f"{APP_NAME}-android-release.apk")
    if dry_run:
        print("\nAndroid APK build ->", target)
        print(" ".join(f'"{c}"' if " " in c else c for c in cmd))
        return
    run_step(cmd, cwd=HERE, label="Android APK build")
    print("APK ->", target)


def main():
    global APP_DIST
    ap = argparse.ArgumentParser(description=f"Build {APP_NAME}")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--bundle", action="store_true", help="bundle dufs with Windows outputs (the default now)")
    g.add_argument("--no-bundle", action="store_true", help="omit dufs from Windows outputs")
    ap.add_argument("--dufs", help="path to dufs executable to bundle")
    ap.add_argument("--skip-install", action="store_true", help="don't pip install requirements")
    ap.add_argument("--package-only", action="store_true", help="ZIP the existing onedir build without rebuilding")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--dist-dir", default=APP_DIST,
                    help="output directory (default: dist); use another path if an existing build is locked")
    ap.add_argument("--layout", choices=("flat", "internal"), default="flat",
                    help="flat: everything in the PasSend folder (default); internal: PyInstaller's _internal subfolder")
    ap.add_argument("--version", default=APP_VERSION, help="version shown in the installer")
    ap.add_argument("--zip", dest="include_zip", action="store_true", default=None,
                    help="include the portable ZIP in the output")
    ap.add_argument("--no-zip", dest="include_zip", action="store_false",
                    help="omit the portable ZIP from the output")
    ap.add_argument("--installer", dest="include_installer", action="store_true", default=None,
                    help="include the Windows installer in the output")
    ap.add_argument("--no-installer", dest="include_installer", action="store_false",
                    help="omit the Windows installer from the output")
    ap.add_argument("--apk", dest="include_apk", action="store_true",
                    help="build the Android debug APK")
    a = ap.parse_args()

    APP_DIST = os.path.abspath(a.dist_dir if os.path.isabs(a.dist_dir) else os.path.join(HERE, a.dist_dir))

    if a.dry_run:
        no_windows_outputs_requested = a.include_zip is None and a.include_installer is None
        a.include_zip = (not a.include_apk) if no_windows_outputs_requested else (True if a.include_zip is None else a.include_zip)
        a.include_installer = False if a.include_installer is None else a.include_installer
    elif a.include_apk and a.include_zip is None and a.include_installer is None:
        a.include_zip = False
        a.include_installer = False
    elif a.include_zip is None and a.include_installer is None:
        options = choose_build_options()
        if options is None:
            print("Build cancelled.")
            return
        a.include_zip = options["include_zip"]
        a.include_installer = options["include_installer"]
        a.include_apk = options["include_apk"]
    else:
        a.include_zip = True if a.include_zip is None else a.include_zip
        a.include_installer = False if a.include_installer is None else a.include_installer

    if not a.include_zip and not a.include_installer and not a.include_apk:
        ap.error("select at least one output: --zip, --installer, or --apk")

    if a.package_only:
        if a.dry_run:
            print("Would package the existing app folder:", os.path.join(APP_DIST, APP_NAME))
            if a.include_apk:
                build_android_apk(dry_run=True)
            return
        app_dir = os.path.join(APP_DIST, APP_NAME)
        if not os.path.isdir(app_dir):
            sys.exit("Existing app folder not found: " + app_dir)
        remove_legacy_qrscan(app_dir)
        zip_path = make_portable_zip(app_dir)
        installer = make_windows_installer(app_dir, a.version) if a.include_installer else None
        if a.include_apk:
            build_android_apk(dry_run=a.dry_run)
        if a.include_zip:
            print("ZIP package ->", zip_path)
        else:
            os.remove(zip_path)
        if installer:
            print("Installer ->", installer)
        return

    bundle = not a.no_bundle                              # dufs is tiny, so Windows outputs bundle it by default

    rc = None
    if bundle and (a.include_zip or a.include_installer):
        if a.dufs and not os.path.isfile(a.dufs):
            sys.exit(f"--dufs file not found: {a.dufs}")
        rc = find_dufs(a.dufs)
        if not rc:
            sys.exit("dufs was not found. Install it (winget install sigoden.Dufs), pass --dufs PATH, "
                     "or use the bundled windows/bin/dufs.exe. Or build with --no-bundle.")
        print("Bundling dufs:", rc)

    # APK-only builds do not need to rebuild the Windows desktop app.
    if a.include_apk and not a.include_zip and not a.include_installer:
        build_android_apk(dry_run=a.dry_run)
        return

    steps = ["Clean previous build output"]
    if not a.skip_install:
        steps.append("Install Python dependencies")
    steps.append("Build the Windows app (PyInstaller)")
    steps.append("Trim unused Tcl/Tk data")
    if a.include_zip:
        steps.append("Package portable ZIP")
    if a.include_installer:
        steps.append("Build Windows installer")
    if a.include_apk:
        steps.append("Build Android APK")
    stages = Stages(steps, enabled=not a.dry_run)

    stages.start()
    if not a.dry_run:
        clean_build_outputs()
    stages.done()

    if not a.skip_install and not a.dry_run:
        stages.start()
        install = [sys.executable, "-m", "pip", "install", "-r", os.path.join(HERE, "requirements.txt")]
        install.append("pyinstaller")
        run_step(install, cwd=HERE, label="pip install")
        stages.done()

    os.makedirs(APP_DIST, exist_ok=True)
    os.makedirs(APP_BUILD, exist_ok=True)
    icon_temp_dir = None
    windows_icon = os.path.join(assets_dir(), "pas_send.ico")
    if WIN and not a.dry_run:
        icon_temp_dir, windows_icon = prepare_windows_icon()

    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--noconsole",
           "--collect-all", "customtkinter", "--collect-all", "pyzbar",
           "--name", APP_NAME,
           "--distpath", APP_DIST, "--workpath", os.path.join(APP_BUILD, "work"),
           "--specpath", APP_BUILD]
    if WIN:
        cmd += ["--icon", windows_icon]
        cmd += ["--hidden-import", "pystray._win32"]
        cmd += ["--add-data", f"{windows_icon}{os.pathsep}{BUNDLE_ASSETS}"]
    cmd += ["--add-data", f"{os.path.join(assets_dir(), 'pas_send.png')}{os.pathsep}{BUNDLE_ASSETS}"]
    cmd += ["--add-data", f"{os.path.join(HERE, 'VERSION')}{os.pathsep}."]
    cmd += ["--hidden-import", "cryptography.hazmat.primitives.ciphers.aead"]      # public-link end-to-end encryption
    if WIN:
        cmd += ["--hidden-import", "comtypes.persist"]
    if a.layout == "flat":
        cmd += ["--contents-directory", "."]              # no _internal folder: everything beside PasSend.exe
    for unused in EXCLUDED_MODULES:
        cmd += ["--exclude-module", unused]
    cmd.append(os.path.join(HERE, "app.py"))
    app_dir = os.path.join(APP_DIST, APP_NAME)
    if a.dry_run:
        print("\n" + " ".join(f'"{c}"' if " " in c else c for c in cmd) + "\n")
        if a.include_apk:
            build_android_apk(dry_run=True)
        return

    stages.start()
    try:
        run_step(cmd, cwd=HERE, label="PyInstaller")
        remove_legacy_qrscan(app_dir)
        if rc:                                            # beside the exe, not inside _internal
            os.makedirs(os.path.join(app_dir, "bin"), exist_ok=True)
            shutil.copy2(rc, os.path.join(app_dir, "bin", EXE))
    finally:
        if icon_temp_dir is not None:
            shutil.rmtree(icon_temp_dir, ignore_errors=True)
    stages.done()

    stages.start()
    contents_dir = app_dir if a.layout == "flat" else os.path.join(app_dir, "_internal")
    freed = prune_bundle(contents_dir)
    stages.done(f"freed {freed / 1048576:.2f} MiB" if freed else "nothing to trim")
    print_size_report(app_dir)
    refresh_windows_explorer_icon(os.path.join(app_dir, f"{APP_NAME}.exe"))
    stale_onefile = os.path.join(APP_DIST, f"{APP_NAME}.exe")
    if WIN and os.path.isfile(stale_onefile):
        try:
            os.remove(stale_onefile)
        except OSError:
            print("Close the old dist\\PasSend.exe to remove that obsolete one-file build.")
    print(f"\n{C_GREEN}Done ->{C_RESET}", os.path.join(app_dir, APP_NAME + (".exe" if WIN else "")))
    print("dufs:", "included in the app folder" if rc else "NOT bundled (--no-bundle was used; install dufs separately)")

    if a.include_zip:
        stages.start()
        zip_path = make_portable_zip(app_dir)
        stages.done()
        print("ZIP package ->", zip_path)
    else:
        zip_path = make_portable_zip(app_dir)
        os.remove(zip_path)

    if a.include_installer:
        stages.start()
        installer = make_windows_installer(app_dir, a.version)
        stages.done()
        print("Installer ->", installer)

    if a.include_apk:
        stages.start()
        build_android_apk(dry_run=a.dry_run)
        stages.done()


if __name__ == "__main__":
    main()
