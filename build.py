"""
Handova build script  ->  dist-handova/Handova.zip (portable app folder)

  python build.py                 open clickable options (ZIP only by default)
  python build.py --bundle        bundle rclone with Windows outputs (not the APK)
  python build.py --no-bundle     omit rclone from Windows outputs (not the APK)
  python build.py --rclone PATH   use this rclone.exe in Windows outputs
  python build.py --package-only ZIP an existing dist-handova/Handova folder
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
EXE = "rclone.exe" if WIN else "rclone"
APP_DIST = os.path.join(HERE, "dist-handova")
APP_BUILD = os.path.join(HERE, "build-handova")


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


def choose_build_options(default_bundle=False):
    """Show clickable build choices. Portable ZIP is selected by default."""
    root = tk.Tk()
    root.title("Build Handova")
    root.resizable(False, False)
    root.geometry("410x310")
    include_zip = tk.BooleanVar(value=True)
    include_installer = tk.BooleanVar(value=False)
    include_apk = tk.BooleanVar(value=False)
    bundle_rclone = tk.BooleanVar(value=default_bundle)
    result = {"cancelled": True}

    frame = ttk.Frame(root, padding=18)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text="Choose build outputs", font=("Segoe UI", 12, "bold")).pack(anchor="w")
    ttk.Label(frame, text="The portable ZIP is selected by default.").pack(anchor="w", pady=(3, 8))
    ttk.Checkbutton(frame, text="Portable ZIP (.zip)", variable=include_zip).pack(anchor="w", pady=3)
    ttk.Checkbutton(frame, text="Windows installer (.exe)", variable=include_installer).pack(anchor="w", pady=3)
    ttk.Checkbutton(frame, text="Android app (.apk)", variable=include_apk).pack(anchor="w", pady=3)
    ttk.Separator(frame).pack(fill="x", pady=10)
    bundle_check = ttk.Checkbutton(frame, text="Bundle rclone with Windows ZIP/installer",
                                   variable=bundle_rclone)
    bundle_check.pack(anchor="w", pady=3)

    def update_bundle_state(*_):
        has_windows_output = include_zip.get() or include_installer.get()
        bundle_check.configure(state="normal" if has_windows_output else "disabled")
        if not has_windows_output:
            bundle_rclone.set(False)

    include_zip.trace_add("write", update_bundle_state)
    include_installer.trace_add("write", update_bundle_state)
    update_bundle_state()

    buttons = ttk.Frame(frame)
    buttons.pack(fill="x", side="bottom", pady=(15, 0))

    def start_build():
        if not include_zip.get() and not include_installer.get() and not include_apk.get():
            messagebox.showinfo("Choose an output", "Select at least one build output.", parent=root)
            return
        result.update(cancelled=False, include_zip=include_zip.get(),
                      include_installer=include_installer.get(), include_apk=include_apk.get(),
                      bundle=bundle_rclone.get())
        root.destroy()

    ttk.Button(buttons, text="Cancel", command=root.destroy).pack(side="right")
    ttk.Button(buttons, text="Build", command=start_build).pack(side="right", padx=(0, 8))
    root.protocol("WM_DELETE_WINDOW", root.destroy)
    root.mainloop()
    return None if result["cancelled"] else result


def make_windows_installer(app_dir):
    """Wrap the portable ZIP in a per-user installer when Windows IExpress is available."""
    if not WIN:
        return None
    compiler = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32", "iexpress.exe")
    if not os.path.isfile(compiler):
        print("IExpress not found; ZIP package is still available.")
        return None

    dist = os.path.dirname(app_dir)
    stage = tempfile.mkdtemp(prefix="HandovaSetup-", dir=dist)
    try:
        shutil.copy2(os.path.join(dist, "Handova.zip"), os.path.join(stage, "Handova.zip"))
        script = r'''$ErrorActionPreference = "Stop"
if (Get-Process -Name Handova -ErrorAction SilentlyContinue) { throw "Close Handova before installing." }
$work = Join-Path $env:TEMP ("Handova-install-" + [guid]::NewGuid().ToString("N"))
$install = Join-Path $env:LOCALAPPDATA "Programs\Handova"
try {
    Expand-Archive -LiteralPath (Join-Path $PSScriptRoot "Handova.zip") -DestinationPath $work -Force
    if (Test-Path -LiteralPath $install) { Remove-Item -LiteralPath $install -Recurse -Force }
    New-Item -ItemType Directory -Path $install -Force | Out-Null
    Copy-Item -Path (Join-Path $work "Handova\*") -Destination $install -Recurse -Force
    $programs = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
    New-Item -ItemType Directory -Path $programs -Force | Out-Null
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut((Join-Path $programs "Handova.lnk"))
    $shortcut.TargetPath = Join-Path $install "Handova.exe"
    $shortcut.WorkingDirectory = $install
    $shortcut.Save()
    Write-Host "Handova installed to $install"
} finally {
    if (Test-Path -LiteralPath $work) { Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue }
}
'''
        with open(os.path.join(stage, "install.ps1"), "w", encoding="utf-8") as f:
            f.write(script)
        target = os.path.join(dist, "Handova-Setup.exe")
        sed = os.path.join(stage, "Handova.sed")
        sed_text = f'''[Version]
Class=IEXPRESS
SEDVersion=3
[Options]
PackagePurpose=InstallApp
ShowInstallProgramWindow=1
HideExtractAnimation=1
UseLongFileName=1
InsideCompressed=0
RebootMode=N
TargetName="{target}"
FriendlyName=Handova Setup
AppLaunched=powershell.exe -NoProfile -ExecutionPolicy Bypass -File install.ps1
PostInstallCmdLine=<None>
SourceFiles=SourceFiles
[SourceFiles]
SourceFiles0="{stage}"
[SourceFiles0]
%FILE0%=
%FILE1%=
[Strings]
FILE0="Handova.zip"
FILE1="install.ps1"
'''
        with open(sed, "w", encoding="utf-8") as f:
            f.write(sed_text)
        subprocess.check_call([compiler, "/N", "/Q", sed])
        return target
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def prepare_windows_icon():
    """Create a disposable ICO for PyInstaller without overwriting the source asset."""
    from PIL import Image

    png = os.path.join(HERE, "assets", "handova.png")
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


def find_rclone(explicit=None):
    cands = [explicit, os.path.join(HERE, EXE)]
    local = os.environ.get("LOCALAPPDATA", "")
    if local:
        cands += glob.glob(os.path.join(local, "Microsoft", "WinGet", "Packages", "Rclone.Rclone*", "**", EXE),
                           recursive=True)
    cands.append(shutil.which("rclone"))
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
    cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script]
    target = os.path.join(HERE, "dist-handova", "Handova-android-release.apk")
    print("\nAndroid APK build ->", target)
    if dry_run:
        print(" ".join(f'"{c}"' if " " in c else c for c in cmd))
        return
    subprocess.check_call(cmd, cwd=HERE)


def main():
    ap = argparse.ArgumentParser(description="Build Handova")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--bundle", action="store_true")
    g.add_argument("--no-bundle", action="store_true")
    ap.add_argument("--rclone", help="path to rclone executable to bundle")
    ap.add_argument("--skip-install", action="store_true", help="don't pip install requirements")
    ap.add_argument("--package-only", action="store_true", help="ZIP the existing onedir build without rebuilding")
    ap.add_argument("--dry-run", action="store_true")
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

    if a.dry_run:
        no_windows_outputs_requested = a.include_zip is None and a.include_installer is None
        a.include_zip = (not a.include_apk) if no_windows_outputs_requested else (True if a.include_zip is None else a.include_zip)
        a.include_installer = False if a.include_installer is None else a.include_installer
        a.bundle = bool(a.bundle)
    elif a.include_apk and a.include_zip is None and a.include_installer is None:
        a.include_zip = False
        a.include_installer = False
    elif a.include_zip is None and a.include_installer is None:
        options = choose_build_options(default_bundle=bool(a.bundle))
        if options is None:
            print("Build cancelled.")
            return
        a.include_zip = options["include_zip"]
        a.include_installer = options["include_installer"]
        a.include_apk = options["include_apk"]
        if not a.bundle and not a.no_bundle:
            a.bundle = options["bundle"]
    else:
        a.include_zip = True if a.include_zip is None else a.include_zip
        a.include_installer = False if a.include_installer is None else a.include_installer

    if not a.include_zip and not a.include_installer and not a.include_apk:
        ap.error("select at least one output: --zip, --installer, or --apk")

    if a.package_only:
        if a.dry_run:
            print("Would package the existing dist-handova\\Handova folder.")
            if a.include_apk:
                build_android_apk(dry_run=True)
            return
        app_dir = os.path.join(APP_DIST, "Handova")
        if not os.path.isdir(app_dir):
            sys.exit("Existing app folder not found: " + app_dir)
        zip_path = make_portable_zip(app_dir)
        installer = make_windows_installer(app_dir) if a.include_installer else None
        if a.include_apk:
            build_android_apk(dry_run=a.dry_run)
        if a.include_zip:
            print("ZIP package ->", zip_path)
        else:
            os.remove(zip_path)
        if installer:
            print("Installer ->", installer)
        return

    bundle = True if a.bundle else False

    rc = None
    if bundle and (a.include_zip or a.include_installer):
        if a.rclone and not os.path.isfile(a.rclone):
            sys.exit(f"--rclone file not found: {a.rclone}")
        rc = find_rclone(a.rclone)
        if not rc:
            sys.exit("rclone was not found. Install it (winget install Rclone.Rclone), pass --rclone PATH, "
                     "or put rclone.exe next to build.py. Or build with --no-bundle.")
        print("Bundling rclone:", rc)

    # APK-only builds do not need to rebuild the Windows desktop app.
    if a.include_apk and not a.include_zip and not a.include_installer:
        build_android_apk(dry_run=a.dry_run)
        return

    if not a.skip_install and not a.dry_run:
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-r", os.path.join(HERE, "requirements.txt"),
                               "pyinstaller"])

    os.makedirs(APP_DIST, exist_ok=True)
    os.makedirs(APP_BUILD, exist_ok=True)
    icon_temp_dir = None
    windows_icon = os.path.join(HERE, "assets", "handova.ico")
    if WIN and not a.dry_run:
        icon_temp_dir, windows_icon = prepare_windows_icon()

    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--noconsole",
           "--collect-all", "customtkinter", "--name", "Handova",
           "--distpath", APP_DIST, "--workpath", os.path.join(APP_BUILD, "work"),
           "--specpath", APP_BUILD]
    if WIN:
        cmd += ["--icon", windows_icon]
        cmd += ["--hidden-import", "pystray._win32"]
        cmd += ["--add-data", f"{windows_icon}{os.pathsep}assets"]
    cmd += ["--add-data", f"{os.path.join(HERE, 'assets', 'handova.png')}{os.pathsep}assets"]
    if rc:
        cmd += ["--add-binary", f"{rc}{os.pathsep}."]
    cmd.append(os.path.join(HERE, "app.py"))
    print("\n" + " ".join(f'"{c}"' if " " in c else c for c in cmd) + "\n")
    if a.dry_run:
        if a.include_apk:
            build_android_apk(dry_run=True)
        return
    try:
        subprocess.check_call(cmd, cwd=HERE)
    finally:
        if icon_temp_dir is not None:
            shutil.rmtree(icon_temp_dir, ignore_errors=True)
    app_dir = os.path.join(APP_DIST, "Handova")
    refresh_windows_explorer_icon(os.path.join(app_dir, "Handova.exe"))
    stale_onefile = os.path.join(APP_DIST, "Handova.exe")
    if WIN and os.path.isfile(stale_onefile):
        try:
            os.remove(stale_onefile)
        except OSError:
            print("Close the old dist-handova\\Handova.exe to remove that obsolete one-file build.")
    print("\nDone ->", os.path.join(app_dir, "Handova" + (".exe" if WIN else "")))
    print("rclone:", "included in the app folder" if rc else "NOT bundled (installed separately or set in Settings)")
    zip_path = make_portable_zip(app_dir)
    installer = make_windows_installer(app_dir) if a.include_installer else None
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
