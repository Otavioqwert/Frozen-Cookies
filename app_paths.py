"""Resolve bundled read-only resources and persistent user data paths.

Development run (source folder): data stays beside the source files, preserving
existing behavior. Frozen build: data goes to %LOCALAPPDATA%/FrozenCookies so it
is writable and persistent outside Program Files. FROZEN_COOKIES_DATA_DIR
overrides the data directory for tests or explicit deployment.
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

APP_NAME = "FrozenCookies"
ENV_DATA_DIR = "FROZEN_COOKIES_DATA_DIR"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def resource_dir() -> Path:
    """Directory containing bundled read-only files (config, assets)."""
    meipass = getattr(sys, "_MEIPASS", None)
    if is_frozen() and meipass:
        return Path(meipass)
    return Path(__file__).resolve().parent


def data_dir() -> Path:
    """Writable directory for master.key, cookies, credentials and config."""
    override = os.environ.get(ENV_DATA_DIR)
    if override:
        return Path(override).expanduser().resolve()
    if is_frozen():
        base = os.environ.get("LOCALAPPDATA")
        if not base:
            base = str(Path.home() / "AppData" / "Local")
        return Path(base) / APP_NAME
    return Path(__file__).resolve().parent


def ensure_config(config_path: Path) -> None:
    """Copy the bundled categorias.json to the data dir when missing."""
    if config_path.exists():
        return
    bundled = resource_dir() / "categorias.json"
    if bundled.exists():
        config_path.parent.mkdir(parents=True, exist_ok=True)
        if bundled.resolve() != config_path.resolve():
            shutil.copy2(bundled, config_path)
