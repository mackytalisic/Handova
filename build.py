"""
Handova build script  ->  dist/Handova.zip (portable) and dist/Handova-Setup.exe (installer)

dufs is tiny (about 2 MB) and Windows outputs bundle it automatically now, so there is nothing to
install separately on first run.

  python build.py                 open clickable options (ZIP only by default)
  python build.py --no-bundle     omit dufs from Windows outputs anyway (not the APK)
  python build.py --dufs PATH   use this dufs.exe in Windows outputs
  python build.py --package-only ZIP an existing dist/Handova folder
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
import tkinter as tk
from tkinter import messagebox, ttk
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
WIN = os.name == "nt"
EXE = "dufs.exe" if WIN else "dufs"
APP_DIST = os.path.join(HERE, "dist")
APP_BUILD = os.path.join(HERE, "build")
APP_VERSION = "1.0.0"
INNO_SCRIPT = os.path.join(HERE, "installer", "Handova.iss")
BUNDLE_ASSETS = "assets"        # where icons land in the built app: <app>/assets (no windows/ folder)


def assets_dir():
    """Source icons: <project>/assets if present, else the original windows/assets."""
    top = os.path.join(HERE, "assets")
    return top if os.path.isdir(top) else os.path.join(HERE, "windows", "assets")

# Modules Handova never imports. If a rebuilt app ever reports a missing module, remove it from here first.
EXCLUDED_MODULES = (
    "numpy", "cv2",                                        # large, never used
    "PIL._avif", "PIL._webp", "PIL._imagingcms", "PIL.ImageCms",   # Pillow codecs/colour management not used
    "sqlite3", "unittest", "pydoc", "doctest", "lib2to3", "distutils", "setuptools",
    "pkg_resources", "idlelib", "turtle", "turtledemo", "tkinter.test", "ensurepip",
)

# Data PyInstaller copies for Tcl/Tk that Handova does not need (hundreds of tiny files).
# Paths are relative to the folder that holds the app's supporting files; missing ones are ignored.
PRUNE_PATHS = (
    "_tcl_data/tzdata", "_tcl_data/msgs", "_tk_data/msgs",   # PyInstaller 6 names
    "tcl/tzdata", "tcl/msgs", "tk/msgs",                      # older names
)


def make_portable_zip(app_dir):
    """Package the onedir build for extraction anywhere, without a runtime temp extract."""
    dist = os.path.dirname(app_dir)
    target = os.path.join(dist, "Handova.zip")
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
    """Clear this project's PyInstaller workspace and named Handova dist outputs."""
    if os.path.abspath(APP_DIST) == os.path.abspath(HERE):
        raise ValueError("--dist-dir cannot be the project root")

    _remove_build_target(APP_BUILD, HERE)
    for name in ("Handova", "Handova.zip", "Handova-Setup.exe",
                 "Handova-android-release.apk", "Handova.exe"):
        _remove_build_target(os.path.join(APP_DIST, name), APP_DIST)
    os.makedirs(APP_DIST, exist_ok=True)


def choose_build_options():
    """Show clickable build choices. Portable ZIP is selected by default.
    dufs is tiny, so Windows outputs always bundle it -- there is no checkbox for that any more."""
    root = tk.Tk()
    root.title("Build Handova")
    root.resizable(False, False)
    root.geometry("410x270")
    include_zip = tk.BooleanVar(value=True)
    include_installer = tk.BooleanVar(value=False)
    include_apk = tk.BooleanVar(value=False)
    result = {"cancelled": True}

    frame = ttk.Frame(root, padding=18)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text="Choose build outputs", font=("Segoe UI", 12, "bold")).pack(anchor="w")
    ttk.Label(frame, text="The portable ZIP is selected by default.").pack(anchor="w", pady=(3, 8))
    ttk.Checkbutton(frame, text="Portable ZIP (.zip)", variable=include_zip).pack(anchor="w", pady=3)
    ttk.Checkbutton(frame, text="Windows installer (.exe)", variable=include_installer).pack(anchor="w", pady=3)
    ttk.Checkbutton(frame, text="Android app (.apk)", variable=include_apk).pack(anchor="w", pady=3)
    ttk.Separator(frame).pack(fill="x", pady=10)
    ttk.Label(frame, text="dufs (about 2 MB) is always bundled with Windows outputs.",
             foreground="#555").pack(anchor="w")

    buttons = ttk.Frame(frame)
    buttons.pack(fill="x", side="bottom", pady=(15, 0))

    def start_build():
        if not include_zip.get() and not include_installer.get() and not include_apk.get():
            messagebox.showinfo("Choose an output", "Select at least one build output.", parent=root)
            return
        result.update(cancelled=False, include_zip=include_zip.get(),
                      include_installer=include_installer.get(), include_apk=include_apk.get())
        root.destroy()

    ttk.Button(buttons, text="Cancel", command=root.destroy).pack(side="right")
    ttk.Button(buttons, text="Build", command=start_build).pack(side="right", padx=(0, 8))
    root.protocol("WM_DELETE_WINDOW", root.destroy)
    root.mainloop()
    return None if result["cancelled"] else result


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
    """Compile installer/Handova.iss into dist/Handova-Setup.exe (Program Files + uninstaller)."""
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
        subprocess.check_call([iscc, "/Q", f"/DAppVersion={version}", f"/DSourceDir={app_dir}",
                               f"/DOutputDir={dist}", f"/DIconFile={ico}", INNO_SCRIPT])
    finally:
        shutil.rmtree(icon_dir, ignore_errors=True)
    return os.path.join(dist, "Handova-Setup.exe")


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

    png = os.path.join(assets_dir(), "handova.png")
    icon_dir = tempfile.mkdtemp(prefix="handova-icon-", dir=APP_BUILD)
    ico = os.path.join(icon_dir, "handova.ico")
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
    target = os.path.join(APP_DIST, "Handova-android-release.apk")
    print("\nAndroid APK build ->", target)
    if dry_run:
        print(" ".join(f'"{c}"' if " " in c else c for c in cmd))
        return
    subprocess.check_call(cmd, cwd=HERE)


def main():
    global APP_DIST
    ap = argparse.ArgumentParser(description="Build Handova")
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
                    help="flat: everything in the Handova folder (default); internal: PyInstaller's _internal subfolder")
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
            print("Would package the existing app folder:", os.path.join(APP_DIST, "Handova"))
            if a.include_apk:
                build_android_apk(dry_run=True)
            return
        app_dir = os.path.join(APP_DIST, "Handova")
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

    if not a.dry_run:
        clean_build_outputs()

    if not a.skip_install and not a.dry_run:
        install = [sys.executable, "-m", "pip", "install", "-r", os.path.join(HERE, "requirements.txt")]
        install.append("pyinstaller")
        subprocess.check_call(install)

    os.makedirs(APP_DIST, exist_ok=True)
    os.makedirs(APP_BUILD, exist_ok=True)
    icon_temp_dir = None
    windows_icon = os.path.join(assets_dir(), "handova.ico")
    if WIN and not a.dry_run:
        icon_temp_dir, windows_icon = prepare_windows_icon()

    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--noconsole",
           "--collect-all", "customtkinter", "--collect-all", "pyzbar",
           "--name", "Handova",
           "--distpath", APP_DIST, "--workpath", os.path.join(APP_BUILD, "work"),
           "--specpath", APP_BUILD]
    if WIN:
        cmd += ["--icon", windows_icon]
        cmd += ["--hidden-import", "pystray._win32"]
        cmd += ["--add-data", f"{windows_icon}{os.pathsep}{BUNDLE_ASSETS}"]
    cmd += ["--add-data", f"{os.path.join(assets_dir(), 'handova.png')}{os.pathsep}{BUNDLE_ASSETS}"]
    if WIN:
        cmd += ["--hidden-import", "comtypes.persist"]
    if a.layout == "flat":
        cmd += ["--contents-directory", "."]              # no _internal folder: everything beside Handova.exe
    for unused in EXCLUDED_MODULES:
        cmd += ["--exclude-module", unused]
    cmd.append(os.path.join(HERE, "app.py"))
    app_dir = os.path.join(APP_DIST, "Handova")
    print("\n" + " ".join(f'"{c}"' if " " in c else c for c in cmd) + "\n")
    if a.dry_run:
        if a.include_apk:
            build_android_apk(dry_run=True)
        return
    try:
        subprocess.check_call(cmd, cwd=HERE)
        remove_legacy_qrscan(app_dir)
        if rc:                                            # beside the exe, not inside _internal
            os.makedirs(os.path.join(app_dir, "bin"), exist_ok=True)
            shutil.copy2(rc, os.path.join(app_dir, "bin", EXE))
    finally:
        if icon_temp_dir is not None:
            shutil.rmtree(icon_temp_dir, ignore_errors=True)
    contents_dir = app_dir if a.layout == "flat" else os.path.join(app_dir, "_internal")
    freed = prune_bundle(contents_dir)
    if freed:
        print(f"Removed unused Tcl/Tk data: {freed / 1048576:.2f} MiB")
    print_size_report(app_dir)
    refresh_windows_explorer_icon(os.path.join(app_dir, "Handova.exe"))
    stale_onefile = os.path.join(APP_DIST, "Handova.exe")
    if WIN and os.path.isfile(stale_onefile):
        try:
            os.remove(stale_onefile)
        except OSError:
            print("Close the old dist\\Handova.exe to remove that obsolete one-file build.")
    print("\nDone ->", os.path.join(app_dir, "Handova" + (".exe" if WIN else "")))
    print("dufs:", "included in the app folder" if rc else "NOT bundled (--no-bundle was used; install dufs separately)")
    zip_path = make_portable_zip(app_dir)
    installer = make_windows_installer(app_dir, a.version) if a.include_installer else None
    if a.include_zip:
        print("ZIP package ->", zip_path)
    else:
        os.remove(zip_path)
    if installer:
        print("Installer ->", installer)
    if a.include_apk:
        build_android_apk(dry_run=a.dry_run)


if __name__ == "__main__":
    main()
