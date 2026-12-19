#!/usr/bin/env python3
"""Offscreen checks for the dockable sandwich menu, identity pill and scrollbars.

Serves a long local page, verifies CSS-based scrollbar hiding still allows
scrolling, then exercises the sandwich menu docks (Shift+arrows, four corners,
animated open/close adjusted to the corner), the identity pill (Ctrl+arrows),
text-field safety and the original vertical menu behavior. Temp data dir only.
"""
from __future__ import annotations

import http.server
import os
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("PYTHONUTF8", "1")
if not os.environ.get("FROZEN_COOKIES_DATA_DIR"):
    os.environ["FROZEN_COOKIES_DATA_DIR"] = tempfile.mkdtemp(
        prefix="fc_dock_", dir=tempfile.gettempdir()
    )

from PySide6.QtCore import QEventLoop, Qt, QTimer, QUrl
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

app = QApplication.instance() or QApplication([])
import native_browser

PAGE = b"""<!doctype html><html><body style="margin:0">
<div style="height:3000px">long page</div>
<input id="q" value="hello world">
</body></html>"""


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(PAGE)))
        self.end_headers()
        self.wfile.write(PAGE)

    def log_message(self, *args):
        pass


def wait(ms: int) -> None:
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def js(page, code: str, timeout: int = 4000):
    result = []
    loop = QEventLoop()

    def callback(value):
        result.append(value)
        loop.quit()

    page.runJavaScript(code, callback)
    QTimer.singleShot(timeout, loop.quit)
    loop.exec()
    return result[0] if result else None


def main() -> int:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/"
        w = native_browser.BrowserWindow(url)
        w.show()
        app.processEvents()
        loop = QEventLoop()
        w.page.loadFinished.connect(lambda ok: loop.quit())
        QTimer.singleShot(8000, loop.quit)
        w.view.setUrl(QUrl(url))
        loop.exec()
        wait(300)

        # ── Scrollbars hidden via CSS, scrolling still works ────────────
        assert js(w.page, "!!document.getElementById('__fc_hide_scrollbars')") is True
        assert js(w.page, "getComputedStyle(document.documentElement).scrollbarWidth") == "none"
        assert js(w.page, "getComputedStyle(document.body).scrollbarWidth") == "none"
        assert js(
            w.page,
            "Array.from(document.getElementById('__fc_hide_scrollbars').sheet.cssRules)"
            ".some(function(r){return r.selectorText && r.selectorText.indexOf('::-webkit-scrollbar')>=0"
            " && r.style.display==='none';})",
        ) is True
        assert js(w.page, "window.scrollTo(0,700); window.scrollY") > 0
        assert js(
            w.page,
            "(function(){var d=document.createElement('div');"
            "d.style.cssText='position:fixed;left:0;top:0;width:100px;height:100px;overflow:auto';"
            "var c=document.createElement('div');c.style.height='500px';d.appendChild(c);"
            "document.body.appendChild(d);d.scrollTop=120;var v=d.scrollTop;d.remove();return v;})()",
        ) > 0

        W = w.width()
        H = w.height()

        # ── Sandwich menu docks: Shift+arrows, four corners ──────────────
        w.toggle.setFocus()
        app.processEvents()
        assert w.dock == "top_left"
        assert tuple(w.toggle_surface.pos().toTuple()) == (16, 16)

        QTest.keyClick(w.toggle, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
        app.processEvents()
        wait(320)
        app.processEvents()
        assert w.dock == "top_right"
        assert w.toggle_surface.x() == W - 16 - 40
        btn, panel = w._sandwich_rects()
        assert panel.x() == W - 16 - 318
        assert w.site_identity.isVisible()

        QTest.keyClick(w.toggle, Qt.Key.Key_Down, Qt.KeyboardModifier.ShiftModifier)
        app.processEvents()
        wait(320)
        app.processEvents()
        assert w.dock == "bottom_right"
        assert w.toggle_surface.y() == H - 16 - 40

        QTest.keyClick(w.toggle, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
        app.processEvents()
        wait(320)
        app.processEvents()
        assert w.dock == "bottom_left"
        assert w.toggle_surface.x() == 16

        QTest.keyClick(w.toggle, Qt.Key.Key_Up, Qt.KeyboardModifier.ShiftModifier)
        app.processEvents()
        wait(320)
        app.processEvents()
        assert w.dock == "top_left"
        assert tuple(w.toggle_surface.pos().toTuple()) == (16, 16)

        # The window-move grip icon points to its actual top corner.
        right_image = w.grip.grab().toImage()
        assert w.grip.x() == w.width() - 44 and not w.grip._points_left
        w.set_dock_from_key(Qt.Key.Key_Right)
        app.processEvents()
        left_image = w.grip.grab().toImage()
        assert w.grip.x() == 10 and w.grip._points_left
        # Anti-aliasing can differ by one channel when mirrored; the glyph is symmetric.
        for y in range(5, 29):
            for x in range(5, 29):
                left = left_image.pixelColor(x, y)
                right = right_image.pixelColor(33 - x, y)
                assert max(abs(a - b) for a, b in zip(
                    (left.red(), left.green(), left.blue()),
                    (right.red(), right.green(), right.blue()),
                )) <= 1
        w.set_dock_from_key(Qt.Key.Key_Down)
        assert w.grip.x() == 10 and w.grip._points_left
        w.set_dock_from_key(Qt.Key.Key_Left)
        assert w.grip.x() == w.width() - 44 and not w.grip._points_left
        w.set_dock_from_key(Qt.Key.Key_Up)

        # Every corner keeps the identity vertically centered, with an 18px gap.
        for key in (Qt.Key.Key_Right, Qt.Key.Key_Down, Qt.Key.Key_Left, Qt.Key.Key_Up):
            w.set_dock_from_key(key)
            wait(250)
            btn, _ = w._sandwich_rects()
            pill = w.site_identity.geometry()
            assert pill.y() == btn.y() + (btn.height() - pill.height()) // 2
            if w.dock.endswith("right"):
                assert pill.x() + pill.width() + 18 == btn.x()
            else:
                assert pill.x() == btn.x() + btn.width() + 18

        # Dock change while open re-docks the panel without breaking state.
        w.show_menu()
        app.processEvents()
        assert w.panel.isVisible() and w._sandwich_open
        w.toggle.setFocus()
        app.processEvents()
        QTest.keyClick(w.toggle, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
        app.processEvents()
        wait(320)
        app.processEvents()
        assert w.dock == "top_right"
        assert w.panel.isVisible() and w._sandwich_open
        btn2, panel2 = w._sandwich_rects()
        assert w.panel.geometry() == panel2
        QTest.keyClick(w.toggle, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
        app.processEvents()
        wait(320)
        app.processEvents()
        assert w.dock == "top_left"

        # ── Open/close animated, adjusted to the corner ───────────────────
        w.hide_menu()
        wait(350)
        app.processEvents()
        assert not w.panel.isVisible() and not w._sandwich_open
        assert w.panel_effect.opacity() == 1.0
        w.show_menu()
        app.processEvents()
        assert w.panel.isVisible() and w._sandwich_open
        assert QApplication.focusWidget() is w.address
        wait(350)
        app.processEvents()
        btn3, panel3 = w._sandwich_rects()
        assert w.panel.geometry() == panel3
        assert w._sandwich_anim is None
        # rapid toggle during animation settles correctly
        w.toggle_menu()
        app.processEvents()
        assert not w._sandwich_open
        w.toggle_menu()
        app.processEvents()
        wait(350)
        app.processEvents()
        assert w.panel.isVisible() and w._sandwich_open
        w.hide_menu()
        wait(350)
        app.processEvents()
        assert not w.panel.isVisible()

        # ── Identity pill: Ctrl+arrows, never stealing text editing ──────
        identity = w.site_identity
        w.toggle.setFocus()
        app.processEvents()
        g0 = identity.geometry()
        QTest.keyClick(w.toggle, Qt.Key.Key_Right, Qt.KeyboardModifier.ControlModifier)
        app.processEvents()
        assert tuple(identity.geometry().topLeft().toTuple()) == (g0.x() + 40, g0.y())
        for _ in range(20):
            QTest.keyClick(w.toggle, Qt.Key.Key_Left, Qt.KeyboardModifier.ControlModifier)
            QTest.keyClick(w.toggle, Qt.Key.Key_Up, Qt.KeyboardModifier.ControlModifier)
        app.processEvents()
        assert tuple(identity.geometry().topLeft().toTuple()) == (8, 8)

        w.address.setText("abcdef")
        w.address.setFocus()
        w.address.setCursorPosition(3)
        app.processEvents()
        before = identity.geometry()
        QTest.keyClick(w.address, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
        app.processEvents()
        assert w.address.selectedText() == "d" and identity.geometry() == before
        QTest.keyClick(w.address, Qt.Key.Key_Right, Qt.KeyboardModifier.ControlModifier)
        app.processEvents()
        assert identity.geometry() == before and w.dock == "top_left"

        # Web input: Shift docks without reaching the site; Ctrl stays native.
        w.view.setFocus()
        app.processEvents()
        js(w.page, "document.getElementById('q').focus(); true")
        js(w.page, """
            window.shiftArrowEvents = 0;
            for (const type of ['keydown', 'keyup']) {
                document.addEventListener(type, e => {
                    if (e.key.startsWith('Arrow')) window.shiftArrowEvents++;
                }, true);
            }
            document.getElementById('q').value = 'abcdef';
            document.getElementById('q').setSelectionRange(2, 2);
            true;
        """)
        target = w.view.focusProxy() or w.view
        QTest.keyPress(target, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
        QTest.keyRelease(target, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier)
        wait(250)
        assert w.dock == "top_right"
        assert js(w.page, "window.shiftArrowEvents") == 0
        assert js(w.page, "document.getElementById('q').selectionEnd") == 2
        before = identity.geometry()
        QTest.keyClick(w.view, Qt.Key.Key_Down, Qt.KeyboardModifier.ControlModifier)
        wait(250)
        app.processEvents()
        assert identity.geometry() == before and w.dock == "top_right"
        w.set_dock_from_key(Qt.Key.Key_Left)

        # Non-editable page focus: Shift+Right re-docks exactly once.
        js(w.page, "window.shiftArrowEvents = 0; true")
        js(w.page, "document.getElementById('q').blur(); document.body.focus(); true")
        QTest.keyClick(w.view, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
        wait(300)
        app.processEvents()
        assert w.dock == "top_right"
        scroll_before = js(w.page, "window.scrollY")
        for _ in range(3):
            QTest.keyClick(w.view.focusProxy() or w.view, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
        wait(200)
        assert js(w.page, "window.shiftArrowEvents") == 0
        assert js(w.page, "window.scrollY") == scroll_before
        QTest.keyClick(w.view, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
        wait(300)
        app.processEvents()
        assert w.dock == "top_left"
        pill_before = identity.geometry()
        QTest.keyClick(w.view, Qt.Key.Key_Down, Qt.KeyboardModifier.ControlModifier)
        wait(300)
        app.processEvents()
        assert identity.geometry().y() == pill_before.y() + 40

        # ── Dynamic open/growth animation on URL change ─────────────────
        initial_width = w._identity_size()[0]
        w.url_changed(QUrl("https://very-long-subdomain-name-for-identity-pill.example.com/path"))
        assert w._identity_anim is not None
        wait(300)
        app.processEvents()
        assert w._identity_anim is None
        assert identity.geometry() == w._identity_geometry()
        assert identity.height() == 34 and identity.width() > initial_width
        w.url_changed(QUrl("https://a.example/"))
        w.url_changed(QUrl("https://another-long-host-for-testing.example.org/"))
        wait(320)
        app.processEvents()
        assert w._identity_anim is None
        assert identity.geometry() == w._identity_geometry()

        # Resize keeps dock and pill inside the window.
        w.resize(500, 620)
        app.processEvents()
        g = identity.geometry()
        assert g.right() <= w.width() - 8 + 1 and g.bottom() <= w.height() - 8 + 1
        btnf, panelf = w._sandwich_rects()
        assert btnf.right() <= w.width() and panelf.right() <= w.width() + 1
        assert panelf.bottom() <= w.height() + 1

        # Automatic alignment survives host-width changes and window resizing.
        w.resize(1000, 700)
        app.processEvents()
        w.set_dock_from_key(Qt.Key.Key_Right)
        w.set_dock_from_key(Qt.Key.Key_Down)
        w.url_changed(QUrl("https://alignment-test.example.org/"))
        wait(300)
        btn, _ = w._sandwich_rects()
        pill = identity.geometry()
        assert pill.x() + pill.width() + 18 == btn.x()
        assert pill.y() == btn.y() + (btn.height() - pill.height()) // 2
        w.resize(900, 700)
        app.processEvents()
        btn, _ = w._sandwich_rects()
        assert identity.x() + identity.width() + 18 == btn.x()
        assert identity.y() == btn.y() + 3

        w.close()
        print("IDENTITY/SCROLL CHECK OK")
        return 0
    finally:
        server.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
