#!/usr/bin/env python3
"""Offline regression checks: temp data dirs only, no external sites.

Run: python tests/run_offline_checks.py
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMP_BASE = Path(tempfile.gettempdir()) / "frozen_cookies_offline_checks"
TEMP_BASE.mkdir(parents=True, exist_ok=True)


def child_env(data_dir: Path, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["FROZEN_COOKIES_DATA_DIR"] = str(data_dir)
    if extra:
        env.update(extra)
    return env


def run_child(name: str, code: str, data_dir: Path, extra: dict[str, str] | None = None) -> None:
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(ROOT),
        env=child_env(data_dir, extra),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
    )
    if result.returncode != 0:
        print(f"FAIL {name}: rc={result.returncode}\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}")
        raise SystemExit(1)
    print(f"PASS {name}")


def test_encryption_and_migration() -> None:
    data = TEMP_BASE / "encryption"
    data.mkdir(exist_ok=True)
    code = r'''
import lzma, json
import cookie_manager, key_manager
cookies = [{"raw": "session=secret; Domain=unit.test; Path=/"}]
assert cookie_manager.salvar_cookie_frio("unit.test", cookies, force=True)
f = cookie_manager.FROZEN_DIR / "unit.test.lzma"
assert b"secret" not in lzma.decompress(f.read_bytes()), "plaintext leaked"
assert cookie_manager.carregar_cookie_frio("unit.test") == cookies
tampered = bytearray(f.read_bytes())
tampered[len(tampered)//2] ^= 1
f.write_bytes(tampered)
before = f.read_bytes()
assert cookie_manager.carregar_cookie_frio("unit.test") is None
assert f.read_bytes() == before, "tampered file rewritten"
legacy = {"domain": "legacy.test", "created": "now", "cookies": cookies}
lf = cookie_manager.FROZEN_DIR / "legacy.test.lzma"
raw_legacy = lzma.compress(json.dumps(legacy).encode())
lf.write_bytes(raw_legacy)
assert cookie_manager.carregar_cookie_frio("legacy.test") is None, "legacy plaintext accepted"
assert lf.read_bytes() == raw_legacy, "legacy file unexpectedly rewritten"
# Legacy artifact cleanup (*.enc and salt.bin)
salt = cookie_manager.DATA_DIR / "salt.bin"
salt.write_bytes(b"legacy-salt")
enc = cookie_manager.FROZEN_DIR / "old.test_20260101_000000.enc"
enc.write_bytes(b"legacy-enc")
res = cookie_manager.limpar_artefatos_legados()
assert not salt.exists() and not enc.exists() and len(res["removed"]) == 2
assert not res["errors"]
print("OK")
'''
    run_child("encryption/tamper/legacy reject & cleanup", code, data)


def test_missing_key_guard() -> None:
    data = TEMP_BASE / "missing_key"
    data.mkdir(exist_ok=True)
    frozen = data / "frozen_cookies"
    frozen.mkdir(exist_ok=True)
    (frozen / "unit.test.lzma").write_bytes(b"not-a-real-cookie")
    code = r'''
import key_manager
'''
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(ROOT),
        env=child_env(data),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
    )
    if result.returncode == 0 or "MasterKeyError" not in result.stderr or (data / "master.key").exists():
        print("FAIL missing-key guard", result.returncode, result.stderr[-800:])
        raise SystemExit(1)
    print("PASS missing-key guard")


def test_app_paths() -> None:
    data = TEMP_BASE / "paths"
    data.mkdir(exist_ok=True)
    code = r'''
import os, sys
from pathlib import Path
import app_paths
tmp = Path(os.environ["TEST_TMP"])
res = tmp / "res"
res.mkdir(exist_ok=True)
(res / "categorias.json").write_text('{"default_category":"interaction_only","categories":{}}', encoding="utf-8")
os.environ.pop("FROZEN_COOKIES_DATA_DIR", None)
os.environ["LOCALAPPDATA"] = str(tmp / "local")
sys.frozen = True
sys._MEIPASS = str(res)
assert app_paths.data_dir() == tmp / "local" / "FrozenCookies"
assert app_paths.resource_dir() == res
cfg = app_paths.data_dir() / "categorias.json"
app_paths.ensure_config(cfg)
assert cfg.read_text(encoding="utf-8").startswith("{")
os.environ["FROZEN_COOKIES_DATA_DIR"] = str(tmp / "override")
assert app_paths.data_dir() == (tmp / "override").resolve()
print("OK")
'''
    # Note: child_env always sets FROZEN_COOKIES_DATA_DIR; remove inside code as above.
    run_child("app_paths frozen/env/resource resolution", code, data, {"TEST_TMP": str(data)})


def test_ui_security_offscreen() -> None:
    data = TEMP_BASE / "ui"
    data.mkdir(exist_ok=True)
    code = r'''
from PySide6.QtCore import QUrl
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWidgets import QApplication
app = QApplication.instance() or QApplication([])
import native_browser
w = native_browser.BrowserWindow("http://127.0.0.1:1/")
s = w.page.settings()
for name, expected in (
    ("JavascriptCanOpenWindows", False),
    ("JavascriptCanAccessClipboard", False),
    ("ScreenCaptureEnabled", False),
    ("ReadingFromCanvasEnabled", False),
    ("NavigateOnDropEnabled", False),
    ("AllowRunningInsecureContent", False),
    ("WebRTCPublicInterfacesOnly", True),
):
    attr = getattr(QWebEngineSettings.WebAttribute, name)
    assert s.testAttribute(attr) == expected, name
class D:
    cancelled = False
    def url(self): return QUrl("https://unit.invalid/a.exe")
    def suggestedFileName(self): return "a.exe"
    def cancel(self): self.cancelled = True
d = D(); w.on_download_requested(d); assert d.cancelled
class C:
    rejected = False
    def rejectCertificate(self): self.rejected = True
c = C(); w._certificate_error(c)
assert c.rejected and "CERTIFICADO" in w.security_indicator.text()
w.on_feature_permission_requested(QUrl("https://unit.invalid"), QWebEnginePage.Feature.Geolocation)
w.url_changed(QUrl("https://unit.invalid/"))
assert w.site_host_label.text() == "unit.invalid"
assert "HTTPS" in w.security_indicator.text()
w.close()
print("OK")
'''
    run_child(
        "UI security handlers offscreen",
        code,
        data,
        {"QT_QPA_PLATFORM": "offscreen"},
    )


def test_identity_pill_and_scrollbars_offscreen() -> None:
    data = TEMP_BASE / "identity_pill"
    data.mkdir(exist_ok=True)
    result = subprocess.run(
        [sys.executable, str(ROOT / "tests" / "menu_scroll_check.py")],
        cwd=str(ROOT),
        env=child_env(data, {"QT_QPA_PLATFORM": "offscreen"}),
        capture_output=True,
        timeout=120,
    )
    if result.returncode != 0 or b"IDENTITY/SCROLL CHECK OK" not in result.stdout:
        print("FAIL identity pill/scrollbars", result.returncode)
        print(result.stdout.decode("utf-8", "replace")[-2000:])
        print(result.stderr.decode("utf-8", "replace")[-1000:])
        raise SystemExit(1)
    print("PASS identity pill Ctrl+arrows / dock corners / hidden scrollbars")


def test_built_exe_if_present() -> None:
    app_dir = ROOT / "dist" / "FrozenCookies"
    exe = app_dir / "FrozenCookies.exe"
    if not exe.exists():
        print("SKIP built exe (dist not built)")
        return
    for name in ("QtWebEngineProcess.exe", "icudtl.dat", "qtwebengine_resources.pak"):
        if not any(app_dir.rglob(name)):
            print(f"FAIL built exe missing {name}")
            raise SystemExit(1)
    for mode, marker in (("--selftest", "SELFTEST_OK"), ("--smoke", "SMOKE_OK")):
        data = TEMP_BASE / ("exe_" + mode.strip("-"))
        data.mkdir(exist_ok=True)
        log = data / "result.log"
        env = child_env(data, {"QT_QPA_PLATFORM": "offscreen", "FROZEN_SELFTEST_LOG": str(log)})
        result = subprocess.run(
            [str(exe), mode],
            cwd=str(app_dir),
            env=env,
            capture_output=True,
            timeout=120,
        )
        text = log.read_text(encoding="utf-8") if log.exists() else ""
        if result.returncode != 0 or marker not in text:
            print(f"FAIL built exe {mode}: rc={result.returncode} log={text[-500:]}")
            print(result.stderr.decode("utf-8", "replace")[-500:])
            raise SystemExit(1)
        print(f"PASS built exe {mode}")


def main() -> int:
    test_encryption_and_migration()
    test_missing_key_guard()
    test_app_paths()
    test_ui_security_offscreen()
    test_identity_pill_and_scrollbars_offscreen()
    test_built_exe_if_present()
    print("ALL OFFLINE CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
