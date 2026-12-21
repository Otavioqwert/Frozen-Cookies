#!/usr/bin/env python3
"""Build a portable one-folder Windows executable with PyInstaller.

One-folder mode is deliberate: QtWebEngine ships helper executables and data
files (QtWebEngineProcess.exe, icudtl.dat, *.pak) that are fragile in one-file
extraction. The resulting folder is self-contained and plug-and-play.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP_NAME = "FrozenCookies"
DIST = ROOT / "dist"
BUILD = ROOT / "build"
APP_DIR = DIST / APP_NAME
EXE = APP_DIR / f"{APP_NAME}.exe"
REQUIRED_WEBENGINE = (
    "QtWebEngineProcess.exe",
    "icudtl.dat",
    "qtwebengine_resources.pak",
    "qtwebengine_resources_100p.pak",
    "qtwebengine_resources_200p.pak",
)


def run(command: list[str]) -> None:
    print("+", " ".join(command), flush=True)
    subprocess.run(command, cwd=str(ROOT), check=True)


def main() -> int:
    core = ROOT / "core.py"
    config = ROOT / "categorias.json"
    if not core.is_file() or not config.is_file():
        raise SystemExit("core.py or categorias.json not found")

    if APP_DIR.exists():
        shutil.rmtree(APP_DIR)

    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--onedir",
        "--name",
        APP_NAME,
        "--distpath",
        str(DIST),
        "--workpath",
        str(BUILD),
        "--specpath",
        str(ROOT),
        "--add-data",
        f"{config};.",
        "--add-data",
        f"{ROOT / 'frozen_cookies.ico'};.",
        "--add-data",
        f"{ROOT / 'launcher_codecs.json'};.",
        "--icon",
        str(ROOT / "frozen_cookies.ico"),
        "--hidden-import",
        "app_paths",
        "--hidden-import",
        "key_manager",
        "--hidden-import",
        "cookie_manager",
        "--hidden-import",
        "native_browser",
        "--hidden-import",
        "security_manager",
        "--hidden-import",
        "stream_proxy",
        "--hidden-import",
        "media_engine",
        "--hidden-import",
        "session_log",
        "--hidden-import",
        "ephemeral_wv2",
        "--hidden-import",
        "webview",
        "--collect-all",
        "webview",
        "--hidden-import",
        "migrate_to_user_data",
        "--hidden-import",
        "cryptography.fernet",
        "--collect-all",
        "cryptography",
        "--hidden-import",
        "PySide6.QtCore",
        "--hidden-import",
        "PySide6.QtGui",
        "--hidden-import",
        "PySide6.QtWidgets",
        "--hidden-import",
        "PySide6.QtWebEngineWidgets",
        "--hidden-import",
        "PySide6.QtWebEngineCore",
        "--hidden-import",
        "PySide6.QtNetwork",
        "--hidden-import",
        "PySide6.QtWebChannel",
        str(core),
    ]
    run(command)

    if not EXE.is_file():
        raise RuntimeError(f"Executable not produced: {EXE}")

    missing = []
    for name in REQUIRED_WEBENGINE:
        if not any(APP_DIR.rglob(name)):
            missing.append(name)
    if missing:
        raise RuntimeError(f"Bundle missing QtWebEngine files: {missing}")

    readme = ROOT / "README.md"
    if readme.is_file():
        shutil.copy2(readme, APP_DIR / "README.md")

    launcher = APP_DIR / "Iniciar Frozen Cookies.cmd"
    launcher.write_text(
        '@echo off\r\nsetlocal\r\n"%~dp0FrozenCookies.exe" %*\r\n',
        encoding="ascii",
    )

    print(f"Build OK: {EXE}")
    print(f"Portable folder: {APP_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
