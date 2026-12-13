"""Create a source and project-context ZIP for the Handova Claude handoff."""

from __future__ import annotations

import os
import re
import tempfile
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent
ARCHIVE = ROOT / "dist" / "Handova-source.zip"

ROOT_FILES = (
    ".gitignore",
    "AGENTS.md",
    "CLAUDE.md",
    "CONTEXT.md",
    "LICENSE",
    "README.md",
    "README-ANDROID.md",
    "VERSION",
    "app.py",
    "build.bat",
    "build.py",
    "zip-source.bat",
    "zip_source.py",
)

RECURSIVE_ROOTS = (
    "android",
    "assets",
    "installer",
    "windows",
)

EXACT_FILES = (
    "_config/repository-map.md",
    "_tools/graphify.py",
    "graphify-out/GRAPH_REPORT.md",
    "graphify-out/graph.json",
    "01_planning/AGENTS.md",
    "01_planning/CONTEXT.md",
    "01_planning/output/plan.md",
    "02_implementation/AGENTS.md",
    "02_implementation/CONTEXT.md",
    "02_implementation/output/handoff.md",
    "03_review/AGENTS.md",
    "03_review/CONTEXT.md",
    "03_review/output/review.md",
    "vault/index.md",
)

RECURSIVE_CONTEXT_ROOTS = (
    "vault/domain",
    "vault/decisions",
    "vault/specs",
)

EXCLUDED_DIRS = {
    ".agents",
    ".aws",
    ".claude",
    ".codex",
    ".git",
    ".gradle",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    "__pycache__",
    "avd",
    "build",
    "dist",
    "env",
    "node_modules",
    "sdk",
    "test",
    "tests",
    "tooling",
    "venv",
    ".vscode",
    "_generated",
}

EXCLUDED_EXTENSIONS = {
    ".aab",
    ".apk",
    ".class",
    ".dll",
    ".exe",
    ".msi",
    ".pdb",
    ".pyc",
    ".so",
    ".dylib",
    ".zip",
    ".7z",
    ".rar",
}

EXCLUDED_NAMES = {
    "credentials.json",
    "keystore.properties",
    "local.properties",
    "secrets.json",
}

SECRET_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".token")
TEST_FILE = re.compile(r"^(?:test(?:_|[^a-z0-9])|.*_test\.)", re.IGNORECASE)


def is_excluded_file(path: Path) -> bool:
    name = path.name
    lower_name = name.lower()

    if path.is_symlink():
        return True
    if path.suffix.lower() in EXCLUDED_EXTENSIONS:
        return True
    if lower_name in EXCLUDED_NAMES or lower_name.endswith(SECRET_SUFFIXES):
        return True
    if lower_name.startswith(".env") and lower_name not in {".env.example", ".env.sample"}:
        return True
    if lower_name.startswith("claude_update_"):
        return True
    if TEST_FILE.match(name):
        return True
    if lower_name in {"id_rsa", "id_ed25519", "credentials", "secrets"}:
        return True
    return False


def walk_source_directory(relative_root: str) -> list[Path]:
    start = ROOT / relative_root
    if not start.is_dir() or start.is_symlink():
        return []

    found: list[Path] = []
    for current, directories, filenames in os.walk(start, followlinks=False):
        current_path = Path(current)
        directories[:] = sorted(
            name
            for name in directories
            if name.lower() not in EXCLUDED_DIRS
            and not (current_path / name).is_symlink()
        )
        for filename in filenames:
            path = current_path / filename
            if path.is_file() and not is_excluded_file(path):
                found.append(path)
    return found


def collect_source_files() -> list[Path]:
    files: set[Path] = set()

    for relative in ROOT_FILES:
        path = ROOT / relative
        if path.is_file() and not is_excluded_file(path):
            files.add(path)

    for relative in EXACT_FILES:
        path = ROOT / relative
        if path.is_file() and not is_excluded_file(path):
            files.add(path)

    # Include root-level maintained requirements manifests without packaging local files.
    for path in ROOT.glob("requirements*.txt"):
        if path.is_file() and not is_excluded_file(path):
            files.add(path)

    for relative in (*RECURSIVE_ROOTS, *RECURSIVE_CONTEXT_ROOTS):
        files.update(walk_source_directory(relative))

    return sorted(files, key=lambda item: item.relative_to(ROOT).as_posix().lower())


def create_archive() -> tuple[Path, list[Path]]:
    files = collect_source_files()
    if not files:
        raise RuntimeError("No maintained source files were found to archive.")

    ARCHIVE.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix=".Handova-source-",
            suffix=".zip",
            dir=ARCHIVE.parent,
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)

        with zipfile.ZipFile(
            temporary_path,
            mode="w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=3,
        ) as archive:
            for path in files:
                relative = path.relative_to(ROOT).as_posix()
                archive.write(path, f"Handova/{relative}")

        os.replace(temporary_path, ARCHIVE)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()

    return ARCHIVE, files


def main() -> int:
    try:
        archive, files = create_archive()
    except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
        print(f"Could not create the Handova source ZIP: {exc}")
        return 1

    print(f"Created {archive.relative_to(ROOT)} ({len(files)} files)")
    print("Archive entries:")
    for path in files:
        print(f"  Handova/{path.relative_to(ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
