#!/usr/bin/env python3
"""Frozen Cookies entry point.

Usage:
    FrozenCookies.exe [url]
    FrozenCookies.exe --version
    FrozenCookies.exe --selftest   (imports + crypto round-trip, no window)
    FrozenCookies.exe --smoke      (offscreen window smoke test, local URL only)
"""
from __future__ import annotations

import os
import sys
import traceback

DEFAULT_URL = "https://duckduckgo.com"
APP_VERSION = "0.1.0"


def _log(message: str) -> None:
    """Print and optionally append to FROZEN_SELFTEST_LOG (windowed builds lack stdout)."""
    try:
        print(message)
    except Exception:
        pass
    path = os.environ.get("FROZEN_SELFTEST_LOG")
    if path:
        try:
            with open(path, "a", encoding="utf-8") as stream:
                stream.write(message + "\n")
                stream.flush()
        except OSError:
            pass


def selftest() -> int:
    """Verify packaged paths, module imports and DPAPI/Fernet round-trip."""
    try:
        import app_paths

        _log("data_dir=" + str(app_paths.data_dir()))
        import key_manager
        import cookie_manager
        import native_browser  # noqa: F401 - import check

        probe = {"selftest": True, "value": 123}
        token = key_manager.encrypt_data(probe)
        if key_manager.decrypt_data(token) != probe:
            raise RuntimeError("crypto round-trip mismatch")
        if not cookie_manager.CONFIG_PATH.exists():
            raise RuntimeError("config not found: " + str(cookie_manager.CONFIG_PATH))
        if not cookie_manager.FROZEN_DIR.is_dir():
            raise RuntimeError("frozen_cookies directory missing")
        _log("SELFTEST_OK")
        return 0
    except Exception:
        _log("SELFTEST_FAILED\n" + traceback.format_exc())
        return 1


def smoke() -> int:
    """Create the real BrowserWindow offscreen against a local URL and exit."""
    try:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication(sys.argv)
        import native_browser

        window = native_browser.BrowserWindow("http://127.0.0.1:1/")
        window.show()
        QTimer.singleShot(700, app.quit)
        app.exec()
        window.close()
        _log("SMOKE_OK")
        return 0
    except Exception:
        _log("SMOKE_FAILED\n" + traceback.format_exc())
        return 2


def start_browser(url: str = DEFAULT_URL):
    from native_browser import start_browser as run_native_browser

    return run_native_browser(url)


def main(argv=None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--version" in args or "-v" in args:
        try:
            print(APP_VERSION)
        except Exception:
            pass
        return 0
    if "--selftest" in args:
        return selftest()
    if "--smoke" in args:
        return smoke()
    if "--cleanup-legacy" in args:
        import cookie_manager

        res = cookie_manager.limpar_artefatos_legados(dry_run="--dry-run" in args)
        _log(f"CLEANUP_LEGACY removed={len(res['removed'])} errors={len(res['errors'])} dry_run={res['dry_run']}")
        return 0 if not res["errors"] else 3
    url = next((arg for arg in args if not arg.startswith("--")), DEFAULT_URL)
    return start_browser(url)


if __name__ == "__main__":
    if "--debug-log" in sys.argv:
        import tempfile
        try:
            from pathlib import Path as _P
            from session_log import enable_temp_file_log
            enable_temp_file_log(_P(tempfile.gettempdir()) / "frozen_cookies_debug.log")
        except Exception:
            pass
    if len(sys.argv) >= 3 and sys.argv[1] == "--wv2":
        from ephemeral_wv2 import open_ephemeral_window
        raise SystemExit(open_ephemeral_window(sys.argv[2]))
    raise SystemExit(main())
