"""Frozen Cookies: clean native Qt glass UI with solid contrast, no injected CSS.

Features
--------
- Window with a real hamburger (☰) button that toggles a vertical sidebar.
- Sidebar with search, privacy mode buttons, quick-favicons and "Fechar programa".
- No opaque gray fills, no per-pixel alpha over unpredictable page content.
- Cookie policy preserved from cookie_manager.py (interaction_only default).
- Cookies saved only after user interaction.
- Master‑password encrypted credentials via key_manager.py.

Dependencies: PySide6 + QtWebEngine (installed via pip).
"""
from __future__ import annotations

import importlib
import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from urllib.parse import quote, urlsplit

from PySide6.QtCore import (
    QEasingCurve, QEvent, QParallelAnimationGroup, QPoint, QPropertyAnimation,
    QObject, QRect, QRectF, Qt, QTimer, QUrl, Signal,
)
from PySide6.QtGui import (
    QColor, QDesktopServices, QFont, QIcon, QKeySequence, QLinearGradient,
    QPainter, QShortcut, QPainterPath, QPalette, QPen,
)
from PySide6.QtNetwork import QNetworkCookie
from PySide6.QtWebEngineCore import (
    QWebEngineDownloadRequest, QWebEnginePage, QWebEngineProfile,
    QWebEngineScript, QWebEngineSettings,
    QWebEngineUrlRequestInfo, QWebEngineUrlRequestInterceptor,
)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame,
    QGraphicsOpacityEffect, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
    QLineEdit, QMessageBox, QPushButton,
    QPlainTextEdit, QScrollArea, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from security_manager import SecurityManager, format_bytes, is_embed_player_url, is_media_stream_url
from media_engine import MEDIA_CAPTURE_JS as ENGINE_MEDIA_CAPTURE_JS, find_ytdlp, is_media_mime, resolve_with_ytdlp
from ephemeral_wv2 import check_environment as check_wv2_env, open_ephemeral_window
from session_log import (
    log_event as _fc_log,
    format_events as _fc_format_events,
    get_summary as _fc_log_summary,
    clear_events as _fc_clear_events,
)
from stream_proxy import LocalStreamProxy, validate_public_http_url


BASE = Path(__file__).resolve().parent

# ── Colours & constants ──────────────────────────────────────────────────
SIDEBAR_BG = QColor(18, 27, 40, 248)  # deep dark glass – solid enough for text
TEXT_PRIMARY = QColor(245, 248, 252)  # near‑white
TEXT_SECONDARY = QColor(156, 173, 188)  # muted
ACCENT = QColor(91, 165, 232)  # clean blue accent
BORDER = QColor(255, 255, 255, 35)  # faint border
BUTTON_HOVER = QColor(255, 255, 255, 24)
BUTTON_PRESSED = QColor(255, 255, 255, 30)
BUTTON_SELECTED = QColor(30, 121, 153, 240)
ICON_COLOR = QColor(210, 215, 220)

# Slide direction of the opening/closing menu per dock corner.
DOCK_OUTWARD = {
    "top_left": (-28, -28),
    "top_right": (28, -28),
    "bottom_left": (-28, 28),
    "bottom_right": (28, 28),
}

# Injected into every page/frame so scrollbars are invisible while wheel,
# keyboard and touch scrolling keep working normally.
SCROLLBAR_HIDE_JS = r"""
(function () {
  var STYLE_ID = "__fc_hide_scrollbars";
  var CSS = [
    "html, body, * { scrollbar-width: none !important; -ms-overflow-style: none !important; }",
    "html::-webkit-scrollbar, body::-webkit-scrollbar, *::-webkit-scrollbar { width: 0 !important; height: 0 !important; display: none !important; background: transparent !important; }"
  ].join("\n");
  function apply() {
    var root = document.head || document.documentElement || document.body;
    if (!root) return false;
    var style = document.getElementById(STYLE_ID);
    if (!style) {
      style = document.createElement("style");
      style.id = STYLE_ID;
      root.appendChild(style);
    }
    if (style.textContent !== CSS) style.textContent = CSS;
    return true;
  }
  if (!apply()) {
    document.addEventListener("DOMContentLoaded", apply, { once: true });
  }
})();
"""


def font(size=10, bold=False):
    return QFont("Segoe UI", size, QFont.Weight.DemiBold if bold else QFont.Weight.Normal)


def rounded(painter, rect, radius=14):
    path = QPainterPath()
    path.addRoundedRect(QRectF(rect), radius, radius)
    return path


# ── Glass surface widget ─────────────────────────────────────────────────
class GlassSurface(QWidget):
    """A small frosted‑glass panel with a solid dark background and a faint sheen.

    The background is deliberately opaque‑enough that text and icons remain legible
    over any webpage that may be behind it, avoiding the "feisty" transparent‑over‑busy‑page
    problem entirely.
    """

    def __init__(self, parent=None, radius=16):
        super().__init__(parent)
        self.radius = radius
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAutoFillBackground(False)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = rounded(p, rect, self.radius)

        # Solid dark frosted glass – guarantees contrast regardless of page behind
        p.fillPath(path, SIDEBAR_BG)

        # Subtle top‑edge sheen for depth
        sheen = QLinearGradient(0, 0, 0, 35)
        sheen.setColorAt(0, QColor(255, 255, 255, 12))
        sheen.setColorAt(1, QColor(255, 255, 255, 0))
        p.fillPath(path, sheen)

        # Very faint border so the panel feels distinct but not harsh
        p.setPen(QPen(BORDER, 1))
        p.drawPath(path)


# ── Glass button ─────────────────────────────────────────────────────────
class GlassButton(QWidget):
    """Owner‑painted tiny control; keyboard‑accessible; no external stylesheet."""

    from PySide6.QtCore import Signal
    clicked = Signal()

    def __init__(self, text="", parent=None, hamburger=False, danger=False):
        super().__init__(parent)
        self.text = text
        self.hamburger = hamburger
        self.danger = danger
        self.hovered = self.pressed = self.selected = False
        self.setFixedHeight(36)
        self.setMinimumWidth(36 if hamburger else 80)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(text or "Abrir menu")
        self.setFont(font())

    def setText(self, text: str):
        self.text = text
        self.setAccessibleName(text or "Botão")
        self.update()

    def enterEvent(self, event):
        self.hovered = True
        self.update()

    def leaveEvent(self, event):
        self.hovered = self.pressed = False
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.pressed = True
            self.update()

    def mouseReleaseEvent(self, event):
        fire = self.pressed and self.rect().contains(event.position().toPoint())
        self.pressed = False
        self.update()
        if fire:
            self.clicked.emit()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Space):
            self.clicked.emit()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = rounded(p, self.rect().adjusted(1, 1, -1, -1), 9)

        # Selected / hover / pressed states with solid contrast fills
        if self.selected:
            fill = BUTTON_SELECTED
        elif self.pressed:
            fill = BUTTON_PRESSED
        elif self.hovered:
            fill = BUTTON_HOVER
        else:
            fill = QColor(0, 0, 0, 0)  # transparent – only border/text drawn

        p.fillPath(path, fill)
        p.setPen(QPen(TEXT_PRIMARY if not self.danger else QColor(255, 132, 132), 1.3))
        if self.hamburger:
            x, y = self.width() // 2, self.height() // 2
            for offset in (-5, 0, 5):
                p.drawLine(x - 7, y + offset, x + 7, y + offset)
        else:
            p.setFont(self.font())
            p.drawText(
                self.rect().adjusted(10, 0, -8, 0),
                Qt.AlignmentFlag.AlignVCenter,
                self.text,
            )
        if self.hasFocus():
            p.setPen(QPen(ACCENT, 2))
            p.drawPath(path)


# ── Supporting UI widgets ────────────────────────────────────────────────
class DragLabel(QLabel):
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.window().windowHandle():
            self.window().windowHandle().startSystemMove()


# ── Frameless resize affordance ─────────────────────────────────────────
class ResizeGrip(QWidget):
    """Visible handle used exclusively to move the window."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(34, 34)
        self._points_left = False
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        self.setToolTip("Arraste para mover a janela")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.window().windowHandle():
            self.window().windowHandle().startSystemMove()
            event.accept()
        else:
            super().mousePressEvent(event)

    def set_points_left(self, points_left):
        if self._points_left != points_left:
            self._points_left = points_left
            self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(18, 27, 40, 245))
        p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 7, 7)
        pen = QPen(QColor(245, 248, 252), 2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        if self._points_left:
            p.translate(self.width(), 0)
            p.scale(-1, 1)
        p.drawLine(8, 9, 24, 9)
        p.drawLine(24, 9, 24, 25)
        p.drawLine(13, 14, 19, 14)
        p.drawLine(19, 14, 19, 20)


class DownloadDot(QWidget):
    """Tiny blue circle under the grip, visible only while downloads are active."""

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(14, 14)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Download em andamento · Clique para abrir o gerenciador local")
        self.hide()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor("#3B82F6"))
        p.setPen(QPen(QColor("#93C5FD"), 1.2))
        p.drawEllipse(QRectF(2.0, 2.0, 10.0, 10.0))


class DownloadsManagerDialog(QDialog):
    """Pure native Qt downloads manager (no CSS, no HTML, no browser page)."""

    def __init__(self, security_manager, parent=None, on_open_url=None):
        super().__init__(parent)
        self.security = security_manager
        self._on_open_url = on_open_url
        self.setWindowTitle("Frozen Cookies — Downloads (Local)")
        self.resize(880, 360)

        layout = QVBoxLayout(self)
        self.info_label = QLabel("")
        layout.addWidget(self.info_label)

        self.guide_label = QLabel("")
        self.guide_label.setWordWrap(True)
        self.guide_label.hide()
        layout.addWidget(self.guide_label)

        self.table = QTableWidget(0, 6, self)
        self.table.setHorizontalHeaderLabels(
            ["Arquivo", "Status", "Tamanho / Prog.", "MotW", "SHA-256", "Defender"]
        )
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in (1, 2, 3, 4, 5):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.table)

        btn_row = QHBoxLayout()
        self.copy_sha_btn = QPushButton("Copiar SHA-256", self)
        self.copy_sha_btn.clicked.connect(self._copy_sha256)
        self.sites_btn = QPushButton("Sites de consulta…", self)
        self.sites_btn.clicked.connect(self._show_reputation_sites)
        self.defender_btn = QPushButton("Verificar (Defender)", self)
        self.defender_btn.clicked.connect(self._scan_defender)
        open_btn = QPushButton("Abrir pasta", self)
        open_btn.clicked.connect(self._open_folder)
        clear_btn = QPushButton("Limpar concluídos", self)
        clear_btn.clicked.connect(self._clear_finished)
        close_btn = QPushButton("Fechar", self)
        close_btn.clicked.connect(self.close)
        btn_row.addWidget(self.copy_sha_btn)
        btn_row.addWidget(self.sites_btn)
        btn_row.addWidget(self.defender_btn)
        btn_row.addWidget(open_btn)
        btn_row.addWidget(clear_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

    def _selected_entry(self):
        items = list(reversed(self.security.downloads))
        row = self.table.currentRow()
        if row < 0 or row >= len(items):
            return None
        return items[row]

    def _copy_sha256(self):
        entry = self._selected_entry()
        if entry is None:
            QMessageBox.information(self, "Copiar SHA-256", "Selecione um download na tabela primeiro.")
            return
        full_hash = entry.get("sha256_full", "")
        if not full_hash:
            QMessageBox.information(self, "Copiar SHA-256", "SHA-256 ainda não disponível para este item.")
            return
        QApplication.clipboard().setText(full_hash)
        self.info_label.setText(f"SHA-256 copiado para a área de transferência: {full_hash[:16]}…")

    def _show_reputation_sites(self):
        entry = self._selected_entry()
        if entry is None or not entry.get("sha256_full"):
            QMessageBox.information(
                self,
                "Sites de consulta",
                "Selecione um download concluído (com SHA-256) para consultar pelo hash.",
            )
            return
        full_hash = entry["sha256_full"]
        QApplication.clipboard().setText(full_hash)

        picker = QDialog(self)
        picker.setWindowTitle("Consultar SHA-256 em site externo")
        picker.resize(540, 240)
        p_layout = QVBoxLayout(picker)
        p_layout.addWidget(
            QLabel(
                f"SHA-256 copiado: {full_hash[:24]}…\n"
                "Escolha um site abaixo. Cada link pede confirmação antes de abrir:"
            )
        )

        def _confirm_and_open(site_label: str, url: str):
            confirm = QMessageBox(picker)
            confirm.setWindowTitle("Confirmar redirecionamento")
            confirm.setText(f"Tem certeza que quer acessar esse link?\n\n{site_label}\n{url}")
            confirm.setIcon(QMessageBox.Icon.Warning)
            confirm.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            confirm.setDefaultButton(QMessageBox.StandardButton.No)
            confirm.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
            if confirm.exec() != QMessageBox.StandardButton.Yes:
                return
            picker.accept()
            if self._on_open_url is not None:
                self._on_open_url(url)
            else:
                QDesktopServices.openUrl(QUrl(url))

        for label, tmpl in self.security.reputation_sites():
            url = tmpl.format(sha256=full_hash)
            btn = QPushButton(f"Abrir {label} (por hash)", picker)
            btn.setToolTip(url)
            btn.clicked.connect(lambda checked=False, lbl=label, u=url: _confirm_and_open(lbl, u))
            p_layout.addWidget(btn)

        cancel_row = QHBoxLayout()
        cancel_row.addStretch(1)
        close_picker = QPushButton("Fechar", picker)
        close_picker.clicked.connect(picker.reject)
        cancel_row.addWidget(close_picker)
        p_layout.addLayout(cancel_row)
        picker.exec()

    def _scan_defender(self):
        entry = self._selected_entry()
        if entry is None:
            QMessageBox.information(self, "Verificar (Defender)", "Selecione um download na tabela primeiro.")
            return
        file_path = entry.get("path", "")
        if not file_path or not Path(file_path).is_file():
            QMessageBox.warning(self, "Verificar (Defender)", "Arquivo não encontrado no disco.")
            return
        if entry.get("defender") == "Verificando…":
            return
        entry["defender"] = "Verificando…"
        self.refresh()

        import threading

        def _worker():
            status, detail = self.security.scan_with_defender(file_path)
            def _apply():
                entry["defender"] = detail
                if status == "threat":
                    entry["status"] = "AMEAÇA"
                self.refresh()
            QTimer.singleShot(0, self, _apply)

        threading.Thread(target=_worker, daemon=True).start()

    def _open_folder(self):
        try:
            self.security.download_dir.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.security.download_dir)))
        except Exception:
            pass

    def _clear_finished(self):
        self.security.clear_finished_downloads()
        self.refresh()

    def refresh(self, select_latest: bool = False, guided: bool = False):
        items = list(reversed(self.security.downloads))
        self.info_label.setText(
            f"Pasta inicial: {self.security.download_dir}   |   "
            f"Aviso de tamanho: >= {self.security.warn_size_mb} MB   |   "
            f"Registros desta rodada: {len(items)} (não salvo em disco)"
        )
        if guided and items:
            self.guide_label.setText(
                f"Arquivo selecionado: {items[0].get('name', '')} — escolha uma ação abaixo: "
                "1) Copiar SHA-256  ·  2) Sites de consulta… (pede confirmação antes de abrir)  ·  "
                "3) Verificar (Defender)"
            )
            self.guide_label.show()
        elif not items:
            self.guide_label.hide()
        current_row = self.table.currentRow()
        self.table.setRowCount(len(items))
        for row, entry in enumerate(items):
            values = (
                entry.get("name", ""),
                entry.get("status", ""),
                entry.get("progress", ""),
                entry.get("motw", ""),
                entry.get("sha256", ""),
                entry.get("defender", "—"),
            )
            for col, text in enumerate(values):
                self.table.setItem(row, col, QTableWidgetItem(str(text)))
        if items and (select_latest or current_row < 0 or current_row >= len(items)):
            self.table.selectRow(0)
        if guided and items:
            self.copy_sha_btn.setFocus()


class ResizeEdge(QWidget):
    """Invisible hit target that delegates resizing to the window manager."""
    def __init__(self, parent, edges, cursor):
        super().__init__(parent)
        self.edges = edges
        self.setCursor(cursor)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)

    def mousePressEvent(self, event):
        window = self.window()
        if (event.button() == Qt.MouseButton.LeftButton and not window.isMaximized()
                and window.windowHandle()):
            window.windowHandle().startSystemResize(self.edges)
            event.accept()
        else:
            super().mousePressEvent(event)


# ── Main browser window ──────────────────────────────────────────────────

UNSUPPORTED_VIDEO_JS = r"""
(() => {
  if (window.__fcUnsupportedVideoHook) return;
  window.__fcUnsupportedVideoHook = true;
  const PREFIX = "__FC_VIDEO_UNSUPPORTED__:";
  const ERROR_RE = /não é suportado|nao e suportado|not supported|formato de v[ií]deo|no video with supported format|cannot be played|error code:\s*(?:224003|102630)|224003|102630/i;

  function candidateUrl(videoEl) {
    let url = "";
    if (videoEl) {
      url = videoEl.currentSrc || videoEl.getAttribute("src") || "";
      if (!url) {
        const srcEl = videoEl.querySelector("source[src]");
        if (srcEl) url = srcEl.getAttribute("src") || "";
      }
    }
    if (!url || /^blob:/i.test(url) || /^data:/i.test(url)) {
      url = window.location.href;
    }
    return url;
  }

  function isVideoUnsupported(el) {
    if (!el || !el.closest) return null;
    const directVideo = el.closest("video");
    if (directVideo && (directVideo.error !== null || directVideo.networkState === 3)) {
      return candidateUrl(directVideo);
    }
    const errBox = el.closest(".ytp-error, .vjs-error, [role='alert'], div, section");
    if (errBox) {
      const txt = (errBox.innerText || "").slice(0, 320);
      if (ERROR_RE.test(txt)) {
        const nearVideo = errBox.querySelector("video") || document.querySelector("video");
        return candidateUrl(nearVideo);
      }
    }
    const player = el.closest(".html5-video-player, .video-js, [data-testid*='video']");
    if (player) {
      const v = player.querySelector("video");
      if (v && (v.error !== null || v.networkState === 3)) {
        return candidateUrl(v);
      }
    }
    return null;
  }

  document.addEventListener("click", (ev) => {
    try {
      const url = isVideoUnsupported(ev.target);
      if (url && /^https?:\/\//i.test(url)) {
        console.debug(PREFIX + url);
      }
    } catch (_e) {}
  }, true);
})();
"""

MEDIA_CAPTURE_JS = r"""
(() => {
  if (window.__fcMediaCaptureHook) return;
  window.__fcMediaCaptureHook = true;
  const PREFIX = "__FC_MEDIA_FOUND__:";
  const STREAM_RE = /\.(m3u8|mp4|mpd|webm|mkv|mov)(\?|#|$)|videoplayback|\/(master|playlist|manifest|hls\/|dash\/|get_video)|[?&](mime=video|format=(m3u8|mpd)|type=(m3u8|mpd|video)|ext=(m3u8|mp4))/i;
  const IGNORE_RE = /\.(js|mjs|css|png|jpe?g|gif|webp|svg|ico|woff2?|ttf|otf|vtt|srt|ass|txt|xml|json|html?|ts|m4s)(\?|#|$)|\/(embed|video\.g|episodio|thumb|thumbnail|poster|sprite|favicon|analytics|beacon)(\/|\?|#|$)/i;
  const seen = new Map();

  function report(raw) {
    try {
      if (!raw || typeof raw !== "string") return;
      const abs = new URL(raw, window.location.href).href;
      if (!/^https?:\/\//i.test(abs)) return;
      if (IGNORE_RE.test(abs.split("?")[0])) return;
      if (!STREAM_RE.test(abs)) return;
      const now = Date.now();
      const prev = seen.get(abs) || 0;
      if (now - prev < 3000) return;
      seen.set(abs, now);
      if (seen.size > 40) seen.clear();
      console.debug(PREFIX + JSON.stringify({ url: abs, ref: window.location.href }));
    } catch (_e) {}
  }

  if (typeof window.fetch === "function") {
    const origFetch = window.fetch;
    window.fetch = function(input, init) {
      try {
        const u = (typeof input === "string") ? input : (input && input.url ? input.url : "");
        report(u);
      } catch (_e) {}
      return origFetch.apply(this, arguments);
    };
  }

  if (window.XMLHttpRequest && window.XMLHttpRequest.prototype) {
    const origOpen = window.XMLHttpRequest.prototype.open;
    window.XMLHttpRequest.prototype.open = function(method, url) {
      try { report(typeof url === "string" ? url : String(url || "")); } catch (_e) {}
      return origOpen.apply(this, arguments);
    };
  }

  function scanVideo(el) {
    try {
      if (!el) return;
      const u = el.currentSrc || el.getAttribute("src") || "";
      if (u && !/^blob:/i.test(u)) report(u);
      const src = el.querySelector && el.querySelector("source[src]");
      if (src) report(src.getAttribute("src") || "");
    } catch (_e) {}
  }

  for (const evt of ["play", "loadstart", "click"]) {
    document.addEventListener(evt, (ev) => {
      try {
        const t = ev.target;
        if (t && t.tagName === "VIDEO") scanVideo(t);
        else if (t && t.closest) {
          const v = t.closest("video") || (document.querySelector && document.querySelector("video"));
          if (v) scanVideo(v);
        }
      } catch (_e) {}
    }, true);
  }
})();
"""


def find_external_player() -> str | None:
    """Resolve player externo (launcher_codecs.json -> PATH -> caminhos padrão Windows)."""
    candidates_cfg = [
        BASE / "launcher_codecs.json",
        Path.cwd() / "launcher_codecs.json",
        Path(sys.executable).resolve().parent / "launcher_codecs.json",
    ]
    for cfg_path in candidates_cfg:
        if cfg_path.is_file():
            try:
                raw = json.loads(cfg_path.read_text(encoding="utf-8"))
                player = str(raw.get("external_player", "") or "").strip()
                if player and Path(player).is_file():
                    return str(Path(player))
            except Exception:
                pass
    for name in ("vlc", "mpv"):
        found = shutil.which(name)
        if found:
            return found
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    home = os.environ.get("USERPROFILE", "")
    for cand in (
        Path(pf) / "VideoLAN" / "VLC" / "vlc.exe",
        Path(pf86) / "VideoLAN" / "VLC" / "vlc.exe",
        Path(home) / "scoop" / "shims" / "vlc.exe",
        Path(pf) / "mpv" / "mpv.exe",
        Path(home) / "scoop" / "shims" / "mpv.exe",
    ):
        if cand.is_file():
            return str(cand)
    return None


AD_COSMETIC_CSS = (
    "ins.adsbygoogle, .adsbygoogle, [id^='google_ads_'], [id^='div-gpt-ad'], "
    ".taboola, .outbrain, [data-ad-slot], [data-ad-client], "
    "iframe[src*='doubleclick.net'], iframe[src*='googlesyndication.com'] "
    "{ display: none !important; visibility: hidden !important; pointer-events: none !important; }"
)

AD_COSMETIC_CSS_JS = f"""
(() => {{
  const STYLE_ID = "fc-cosmetic-adblock";
  const CSS_TEXT = {AD_COSMETIC_CSS!r};
  function apply() {{
    if (document.getElementById(STYLE_ID)) return;
    const parent = document.head || document.documentElement;
    if (!parent) return;
    const style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent = CSS_TEXT;
    parent.appendChild(style);
  }}
  apply();
  document.addEventListener("DOMContentLoaded", apply, {{ once: true }});
}})();
"""


class AdBlockInterceptor(QWebEngineUrlRequestInterceptor):
    """Bloqueador nativo leve de anúncios/trackers e captura direta de streams."""
    media_captured = Signal(str)

    def __init__(self, security: SecurityManager, parent=None, capture_direct: bool = True):
        super().__init__(parent)
        self.security = security
        self.capture_direct = bool(capture_direct)

    def interceptRequest(self, info: QWebEngineUrlRequestInfo):
        req_url = info.requestUrl()
        url_str = req_url.toString()
        is_media_type = False
        is_main_frame = False
        is_subframe = False
        try:
            rtype = info.resourceType()
            is_media_type = rtype == QWebEngineUrlRequestInfo.ResourceType.ResourceTypeMedia
            is_main_frame = rtype == QWebEngineUrlRequestInfo.ResourceType.ResourceTypeMainFrame
            is_subframe = rtype == QWebEngineUrlRequestInfo.ResourceType.ResourceTypeSubFrame
        except Exception:
            pass
        if not is_main_frame and (is_media_stream_url(url_str) or is_media_type):
            ref_str = ""
            try:
                init = info.initiator()
                if init.isValid() and init.scheme() in ("http", "https") and init.host():
                    ref_str = f"{init.scheme()}://{init.host()}/"
            except Exception:
                ref_str = ""
            before_count = len(self.security.last_media_urls)
            before_last = self.security.get_latest_media_url()
            self.security.record_media_url(url_str, referer=ref_str, force=is_media_type)
            after_last = self.security.get_latest_media_url()
            is_new = bool(after_last and (len(self.security.last_media_urls) != before_count or after_last != before_last))
            if is_new:
                _fc_log("MEDIA", f"Capturado: {req_url.scheme()}://{req_url.host()}{req_url.path()}", level="OK")
                self.media_captured.emit(after_last)
            # Bloqueia apenas reprodu??o direta (<video> ResourceTypeMedia), deixando
            # fetch/XHR de manifestos HLS/DASH e redirects terminarem naturalmente.
            if self.capture_direct and is_media_type:
                _fc_log("MEDIA-BLOCK", f"{req_url.scheme()}://{req_url.host()}{req_url.path()}", level="INFO")
                info.block(True)
                return
        if not self.security.adblock_enabled:
            return
        if is_main_frame:
            return
        host = req_url.host()
        if self.security.should_block_host(host):
            seen = getattr(self, "_logged_adblock_hosts", None)
            if seen is None:
                seen = set()
                self._logged_adblock_hosts = seen
            if host not in seen:
                seen.add(host)
                _fc_log("ADBLOCK", f"Bloqueado: {host} (pr\u00f3ximos deste host omitidos)", level="INFO")
            info.block(True)
            self.security.record_blocked_request()
            return
        if is_subframe and url_str.startswith(("http://", "https://")):
            ref_str = ""
            try:
                init = info.initiator()
                if init.isValid() and init.scheme() in ("http", "https") and init.host():
                    ref_str = f"{init.scheme()}://{init.host()}/"
            except Exception:
                ref_str = ""
            if hasattr(self.security, "record_embed_url"):
                before_e = len(getattr(self.security, "last_embed_urls", ()))
                self.security.record_embed_url(url_str, referer=ref_str)
                if len(self.security.last_embed_urls) != before_e:
                    _fc_log("EMBED", f"Detectado: {req_url.scheme()}://{req_url.host()}{req_url.path()}", level="INFO")


class SecureWebPage(QWebEnginePage):
    """Subclasse que bloqueia esquemas nao-HTTP e avisa o usuario."""
    unsupported_video_clicked = Signal(str)
    media_found_js = Signal(str, str, str)

    def acceptNavigationRequest(self, url, navigation_type, is_main_frame):
        scheme = url.scheme().lower()
        if scheme not in ("http", "https"):
            # Avise visualmente via indicador de dominio
            _fc_log("SECURITY", f"Navega\u00e7\u00e3o bloqueada para esquema: {scheme}", level="WARN")
            # Tentar atualizar indicador se existir
            return False
        return super().acceptNavigationRequest(url, navigation_type, is_main_frame)

    def createWindow(self, window_type):
        _fc_log("SECURITY", "Janela popup bloqueada automaticamente.", level="INFO")
        return None

    def javaScriptConsoleMessage(self, level, message, line_number, source_id):
        if isinstance(message, str):
            prefix = "__FC_VIDEO_UNSUPPORTED__:"
            if message.startswith(prefix):
                target = message[len(prefix):].strip()
                if target.startswith(("http://", "https://")):
                    self.unsupported_video_clicked.emit(target)
                    return
            media_prefix = "__FC_MEDIA_FOUND__:"
            if message.startswith(media_prefix):
                raw_json = message[len(media_prefix):].strip()
                try:
                    data = json.loads(raw_json)
                    m_url = str(data.get("url", "") or "").strip()
                    m_ref = str(data.get("ref", "") or "").strip()
                    m_mime = str(data.get("mime", "") or "").strip()
                    if m_url.startswith(("http://", "https://")):
                        self.media_found_js.emit(m_url, m_ref, m_mime)
                        return
                except Exception:
                    return
        if isinstance(message, str):
            noise_keys = (
                ("Permissions policy violation: encrypted-media", "js-policy-encrypted-media"),
                ("Encrypted Media access has been blocked", "js-eme-blocked"),
                ("Permissions policy violation: bluetooth", "js-policy-bluetooth"),
                ("Permissions policy violation: accelerometer", "js-policy-accel"),
                ("deviceorientation events are blocked", "js-deviceorient"),
                ("devicemotion events are blocked", "js-devicemotion"),
                ("Error with Permissions-Policy header: Unrecognized feature", "js-policy-header"),
                ("Unrecognized feature:", "js-unrec-feature"),
                ("Mixed Content:", "js-mixed-content"),
                ("because its MIME type ('image/gif') is not executable", "js-gif-pixel"),
            )
            for needle, key in noise_keys:
                if needle in message:
                    seen_js = getattr(self, "_logged_js_noise", None)
                    if seen_js is None:
                        seen_js = set()
                        self._logged_js_noise = seen_js
                    if key in seen_js:
                        return
                    seen_js.add(key)
                    _fc_log("JS-NOISE", f"{needle} (repeti\u00e7\u00f5es omitidas)", level="INFO")
                    return
        super().javaScriptConsoleMessage(level, message, line_number, source_id)

class BrowserWindow(QWidget):
    _async_toast_sig = Signal(str, str, bool)
    def __init__(self, url="https://duckduckgo.com", manager=None):
        super().__init__()
        self._async_toast_sig.connect(self._on_async_toast)
        self.stream_proxy = LocalStreamProxy()
        self.manager = manager
        self.mode = "interaction_only"
        self.interacted = set()
        self.cookies = {}
        self.loaded_domains = set()
        self.cookie_error = False
        self.setWindowTitle("Frozen Cookies")
        # Frameless window – no native _ [ ] X title bar
        self.setWindowFlags(
            Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint
        )
        self.resize(1220, 840)
        self.setMinimumSize(460, 600)

        # Web engine – off‑the‑record, no persistent cookies / cache
        self.profile = QWebEngineProfile(self)
        self.profile.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies
        )
        self.profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)

        self.view = QWebEngineView(self)
        self.page = SecureWebPage(self.profile, self.view)
        self.view.setPage(self.page)
        self._install_scrollbar_hiding()
        self.page.unsupported_video_clicked.connect(self._prompt_external_player)
        self.page.media_found_js.connect(self._on_media_found_js)

        # ── Security defaults (fail closed) ───────────────────────────────
        web_settings = self.page.settings()
        for attr_name, value in (
            ("JavascriptCanOpenWindows", False),
            ("JavascriptCanAccessClipboard", False),
            ("JavascriptCanPaste", False),
            ("ScreenCaptureEnabled", False),
            ("ReadingFromCanvasEnabled", False),
            ("WebGLEnabled", False),
            ("NavigateOnDropEnabled", False),
            ("AllowRunningInsecureContent", False),
            ("LocalContentCanAccessFileUrls", False),
            ("LocalContentCanAccessRemoteUrls", False),
            ("WebRTCPublicInterfacesOnly", True),
        ):
            attr = getattr(QWebEngineSettings.WebAttribute, attr_name, None)
            if attr is not None:
                try:
                    web_settings.setAttribute(attr, value)
                except (AttributeError, TypeError):
                    pass
        try:
            web_settings.setUnknownUrlSchemePolicy(
                QWebEngineSettings.UnknownUrlSchemePolicy.DisallowUnknownUrlSchemes
            )
        except (AttributeError, TypeError):
            pass
        try:
            self.profile.setPersistentPermissionsPolicy(
                QWebEngineProfile.PersistentPermissionsPolicy.StoreInMemory
            )
        except (AttributeError, TypeError):
            pass
        self.page.featurePermissionRequested.connect(self.on_feature_permission_requested)
        self.page.certificateError.connect(self._certificate_error)
        self.profile.downloadRequested.connect(self.on_download_requested)

        # Browser identity chrome: create before the first urlChanged callback.
        self.site_identity = GlassSurface(self, radius=10)
        # Prevent focus outline and accidental page scrolling
        self.site_identity.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.site_identity.setCursor(Qt.CursorShape.PointingHandCursor)
        identity_layout = QHBoxLayout(self.site_identity)
        identity_layout.setContentsMargins(10, 4, 10, 4)
        identity_layout.setSpacing(8)
        self.security_indicator = QLabel("●  LOCAL")
        self.security_indicator.setFont(font(9, True))
        self.security_indicator.setStyleSheet("color: #C4D0DB; background: transparent;")
        self.security_indicator.setCursor(Qt.CursorShape.PointingHandCursor)
        self.site_host_label = QLabel("Nova guia")
        self.site_host_label.setFont(font(9))
        self.site_host_label.setStyleSheet("color: #F5F8FC; background: transparent;")
        self.site_host_label.setCursor(Qt.CursorShape.PointingHandCursor)
        identity_layout.addWidget(self.security_indicator)
        identity_layout.addWidget(self.site_host_label)
        self.site_identity.setFixedHeight(34)
        self.site_identity.setMinimumWidth(170)
        self.site_identity.setMaximumWidth(420)
        # Floating identity pill (HTTPS/host). Ctrl+arrows move it.
        self.identity_pos = QPoint(74, 19)
        self._identity_follows_dock = True
        self.identity_step = 40
        self._identity_anim = None
        self._view_key_pending = False
        self._view_key_token = 0

        # Compact visual toast anchored below/above the HTTP(S) identity pill.
        self.security_toast = GlassSurface(self, radius=9)
        self.security_toast.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.security_toast.setCursor(Qt.CursorShape.PointingHandCursor)
        toast_layout = QHBoxLayout(self.security_toast)
        toast_layout.setContentsMargins(10, 5, 10, 5)
        toast_layout.setSpacing(6)
        self.toast_label = QLabel("")
        self.toast_label.setFont(font(9))
        self.toast_label.setWordWrap(True)
        self.toast_label.setStyleSheet("color: #F5F8FC; background: transparent;")
        self.toast_label.setCursor(Qt.CursorShape.PointingHandCursor)
        toast_layout.addWidget(self.toast_label)
        self.toast_action_btn = QPushButton("")
        self.toast_action_btn.setFont(font(8, bold=True))
        self.toast_action_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toast_action_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.toast_action_btn.setStyleSheet(
            "QPushButton { background: #38BDF8; color: #09111A; border: none; "
            "border-radius: 5px; padding: 3px 9px; }"
            "QPushButton:hover { background: #7DD3FC; }"
        )
        self.toast_action_btn.clicked.connect(self._on_toast_action)
        self.toast_action_btn.hide()
        toast_layout.addWidget(self.toast_action_btn)
        self._toast_action_callback = None
        self.security_toast.setMaximumWidth(460)
        self.security_toast.hide()

        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.setInterval(4500)
        self._toast_timer.timeout.connect(self.security_toast.hide)
        self._toast_seen_by_host = {}
        self._last_toast_by_host = {}
        self._current_host = ""
        self._webgl_allowed_hosts = set()  # in-memory only; auto-reset per domain

        self._is_loading = False
        self._load_progress = 0
        self._load_pulse_on = True
        self._load_pulse_timer = QTimer(self)
        self._load_pulse_timer.setInterval(420)
        self._load_pulse_timer.timeout.connect(self._tick_load_pulse)

        self.view.urlChanged.connect(self.url_changed)
        self.view.loadStarted.connect(self._on_load_started)
        self.view.loadProgress.connect(self._on_load_progress)
        self.view.loadFinished.connect(self._on_load_finished)

        # Dynamic cookie capture: track every cookie as it arrives/leaves.
        store = self.profile.cookieStore()
        store.cookieAdded.connect(self.cookie_added)
        store.cookieRemoved.connect(self.cookie_removed)

        # ── Chrome (hamburger + compact panel) ─────────────────────────────
        # Hamburger button – top‑left
        self.toggle_surface = GlassSurface(self, radius=12)
        self.toggle_surface.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.toggle_surface.setFixedSize(40, 40)
        tgl_layout = QVBoxLayout(self.toggle_surface)
        tgl_layout.setContentsMargins(2, 2, 2, 2)
        self.toggle = GlassButton(hamburger=True)
        # Prevent focus rectangle and accidental page scroll when Shift+arrows are used for docking
        self.toggle.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.toggle.setToolTip("Menu · Alt+M")
        self.toggle.clicked.connect(self.toggle_menu)
        tgl_layout.addWidget(self.toggle)

        # Panel – vertical sidebar with smooth scroll when window is compact
        self.panel = GlassSurface(self)
        self.panel.hide()
        self.panel_effect = QGraphicsOpacityEffect(self.panel)
        self.panel_effect.setOpacity(1.0)
        self.panel.setGraphicsEffect(self.panel_effect)
        panel_outer = QVBoxLayout(self.panel)
        panel_outer.setContentsMargins(6, 10, 6, 10)
        panel_outer.setSpacing(0)

        self.panel_scroll = QScrollArea(self.panel)
        self.panel_scroll.setWidgetResizable(True)
        self.panel_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.panel_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.panel_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.panel_scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            "QScrollBar:vertical { background: transparent; width: 6px; margin: 2px 0; }"
            "QScrollBar::handle:vertical { background: rgba(196, 208, 219, 95); border-radius: 3px; min-height: 28px; }"
            "QScrollBar::handle:vertical:hover { background: rgba(196, 208, 219, 155); }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }"
        )
        self.panel_scroll.viewport().setStyleSheet("background: transparent;")
        self.panel_content = QWidget()
        self.panel_content.setObjectName("panelContent")
        self.panel_content.setStyleSheet("#panelContent { background: transparent; }")
        self.panel_scroll.setWidget(self.panel_content)
        panel_outer.addWidget(self.panel_scroll)

        pl_layout = QVBoxLayout(self.panel_content)
        pl_layout.setContentsMargins(16, 12, 12, 12)
        pl_layout.setSpacing(8)

        heading = DragLabel("frozen cookies")
        heading.setFont(font(16, True))
        heading.setToolTip("Arraste para mover a janela")
        self.color_label(heading)
        pl_layout.addWidget(heading)

        subtitle = QLabel("Seu espaço. Sua privacidade.")
        subtitle.setFont(font(9))
        self.color_label(subtitle)
        pl_layout.addWidget(subtitle)
        pl_layout.addSpacing(10)

        # Address / search bar (explicit contrast so parent stylesheet never washes out typing)
        self.address = QLineEdit()
        self.address.setPlaceholderText("Pesquisar ou acessar site")
        self.address.setFont(font(10))
        self.address.setMinimumHeight(36)
        self.address.setFrame(False)
        self.address.setStyleSheet(
            "QLineEdit {"
            "  background-color: #0F1A26;"
            "  color: #F5F8FC;"
            "  border: 1px solid rgba(196, 208, 219, 90);"
            "  border-radius: 8px;"
            "  padding: 6px 10px;"
            "  selection-background-color: #2563EB;"
            "  selection-color: #FFFFFF;"
            "}"
            "QLineEdit:focus {"
            "  border: 1px solid #38BDF8;"
            "}"
        )
        palette = self.address.palette()
        palette.setColor(QPalette.ColorRole.Base, QColor("#0F1A26"))
        palette.setColor(QPalette.ColorRole.Text, QColor("#F5F8FC"))
        palette.setColor(QPalette.ColorRole.PlaceholderText, QColor("#94A3B8"))
        self.address.setPalette(palette)
        self.address.returnPressed.connect(self.navigate)
        pl_layout.addWidget(self.address)

        # Buttons row: Search + Back / Reload
        row = QHBoxLayout()
        self.add_button(row, "Pesquisar  →", self.navigate)
        self.add_button(row, "← Voltar", self.view.back)
        self.add_button(row, "↻ Atualizar", self.view.reload)
        pl_layout.addLayout(row)

        # ── Privacy profile buttons (from categorias.json) ─────────────────
        self.add_label(pl_layout, "PERFIS DE PRIVACIDADE")
        self.mode_buttons = {}
        manager = self.get_manager()
        self.category_labels = {
            "interaction_only": "✓  Somente após interação",
            "max_privacy": "◌  Sem salvar cookies",
            "day_to_day": "☀  Dia a dia (logins)",
            "credential_save": "⚿  Salvamento de credenciais",
        }
        categories = []
        if manager is not None:
            try:
                categories = list(manager.carregar_config().get("categories", {}).keys())
            except Exception as exc:
                print(f"[FRIO] Categorias indisponíveis: {exc}")
        if not categories:
            categories = ["interaction_only", "max_privacy"]
        for mode in categories:
            text = self.category_labels.get(mode, f"☰  {mode}")
            b = self.add_button(pl_layout, text, lambda m=mode: self.set_mode(m))
            self.mode_buttons[mode] = b
        self.mode = None
        self.set_mode("interaction_only")

        # ── Quick favicons / shortcuts ────────────────────────────────────
        self.add_label(pl_layout, "ATALHOS")
        self.add_button(pl_layout, "◉  DuckDuckGo", lambda: self.view.setUrl(QUrl("https://duckduckgo.com")))
        self.add_button(pl_layout, "◈  GitHub", lambda: self.view.setUrl(QUrl("https://github.com")))

        # ── Downloads (manual validation + MotW sanitization) ─────────────
        self.security = SecurityManager()
        self.security.load_extra_blocklist(BASE / "blocklist.txt")
        self.adblock_interceptor = AdBlockInterceptor(self.security, self, capture_direct=True)
        self.adblock_interceptor.media_captured.connect(self._on_media_captured)
        self.profile.setUrlRequestInterceptor(self.adblock_interceptor)
        self._downloads_dialog = None
        self.add_label(pl_layout, "DOWNLOADS")
        self.downloads_button = self.add_button(pl_layout, "⤓  Downloads", self.open_downloads_manager)
        self.dl_dot_button = self.add_button(pl_layout, "●  Bolinha download: ATIVA", self.toggle_download_dot)
        dl_label = self.security.download_dir.name or str(self.security.download_dir)
        if len(dl_label) > 20:
            dl_label = dl_label[:19] + "…"
        self.dl_dir_button = self.add_button(pl_layout, f"◫  Pasta: {dl_label}", self.choose_download_dir)
        self.dl_limit_button = self.add_button(
            pl_layout, f"◷  Aviso tam.: {self.security.warn_size_mb} MB", self.configure_download_limit
        )

        pl_layout.addSpacing(12)

        # ── System controls ───────────────────────────────────────────────
        self._webgl_enabled = False
        self.webgl_button = self.add_button(pl_layout, "◰  WebGL: BLOQUEADO", self.toggle_webgl)
        self.session_log_button = self.add_button(
            pl_layout, "\u2261  Log da sess\u00e3o", self.show_session_log_dialog
        )
        self.external_player_button = self.add_button(
            pl_layout, "▸  Abrir no player externo", lambda: self._open_in_external_player()
        )
        self.capture_direct_button = self.add_button(
            pl_layout, "▸  Captura direta: ATIVA", self.toggle_capture_direct
        )
        self.adblock_button = self.add_button(
            pl_layout, "⛨  Bloqueador: ATIVO", self.toggle_adblock
        )
        self.add_button(pl_layout, "⤢  Maximizar / restaurar", self.toggle_maximized)
        self.add_button(pl_layout, "Fechar programa", self.close, danger=True)

        # ── Keyboard shortcuts ────────────────────────────────────────────
        self.shortcuts = []
        for keys, action in [
            ("Alt+M", self.toggle_menu),
            ("Escape", self.hide_menu),
            ("Ctrl+L", self.focus_search),
            ("F11", self.toggle_maximized),
        ]:
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.activated.connect(action)
            self.shortcuts.append(shortcut)

        # Sandwich menu dock: top_left | top_right | bottom_left | bottom_right
        self.dock = "top_left"
        self._sandwich_open = False
        self._sandwich_anim = None
        self._sandwich_anim_id = 0
        self._dock_keys_down = set()

        # Event filter – prevent menu clicks from counting as site interaction
        QApplication.instance().installEventFilter(self)

        self.grip = ResizeGrip(self)
        self.download_dot = DownloadDot(self)
        self.download_dot.clicked.connect(lambda: self.open_downloads_manager(guided=True))
        T, B, L, R = (Qt.Edge.TopEdge, Qt.Edge.BottomEdge,
                      Qt.Edge.LeftEdge, Qt.Edge.RightEdge)
        self.resize_edges = [
            ResizeEdge(self, T, Qt.CursorShape.SizeVerCursor),
            ResizeEdge(self, B, Qt.CursorShape.SizeVerCursor),
            ResizeEdge(self, L, Qt.CursorShape.SizeHorCursor),
            ResizeEdge(self, R, Qt.CursorShape.SizeHorCursor),
            ResizeEdge(self, T | L, Qt.CursorShape.SizeFDiagCursor),
            ResizeEdge(self, B | R, Qt.CursorShape.SizeFDiagCursor),
            ResizeEdge(self, T | R, Qt.CursorShape.SizeBDiagCursor),
            ResizeEdge(self, B | L, Qt.CursorShape.SizeBDiagCursor),
        ]

        # Position chrome initially
        self.position_chrome()

        # Load the requested URL
        self.view.setUrl(QUrl.fromUserInput(url))

    # ── Helpers ──────────────────────────────────────────────────────────

    @staticmethod
    def color_label(label):
        pal = label.palette()
        pal.setColor(QPalette.ColorRole.WindowText, TEXT_PRIMARY)
        label.setPalette(pal)

    @staticmethod
    def add_label(layout, text):
        lbl = QLabel(text)
        lbl.setFont(font(8, True))
        pal = lbl.palette()
        pal.setColor(QPalette.ColorRole.WindowText, TEXT_PRIMARY)
        lbl.setPalette(pal)
        layout.addSpacing(6)
        layout.addWidget(lbl)

    @staticmethod
    def add_button(layout, text, action, danger=False):
        btn = GlassButton(text, danger=danger)
        btn.clicked.connect(action)
        layout.addWidget(btn)
        return btn

    # ── Chrome geometry ──────────────────────────────────────────────────

    def position_chrome(self, animate_identity=False):
        # Browser view fills the window
        self.view.setGeometry(self.rect())
        btn, panel = self._sandwich_rects()
        self.toggle_surface.move(btn.topLeft())
        # Real-domain/security identity remains visible in the browser chrome.
        if hasattr(self, "site_identity"):
            self._place_identity(animate=animate_identity)
            self.site_identity.raise_()
        if hasattr(self, "security_toast") and self.security_toast.isVisible():
            self._position_toast()
            self.security_toast.raise_()
        # Compact panel docked together with the hamburger button
        if self._sandwich_anim is None:
            self.panel.setGeometry(panel)
        self.panel.raise_()
        self.toggle_surface.raise_()
        if hasattr(self, "grip"):
            grip_x = 10 if self.dock.endswith("right") else self.width() - 44
            self.grip.move(grip_x, 10)
            self.grip.set_points_left(self.dock.endswith("right"))
            self.grip.raise_()
            if hasattr(self, "download_dot"):
                dot_x = grip_x + (self.grip.width() - self.download_dot.width()) // 2
                dot_y = self.grip.y() + self.grip.height() + 6
                self.download_dot.move(dot_x, dot_y)
                self._update_download_dot()
            w, h, m = self.width(), self.height(), 7
            geometries = [
                (m, 0, max(0, w - 2*m), m), (m, h-m, max(0, w - 2*m), m),
                (0, m, m, max(0, h - 2*m)), (w-m, m, m, max(0, h - 2*m)),
                (0, 0, m, m), (w-m, h-m, m, m),
                (w-m, 0, m, m), (0, h-m, m, m),
            ]
            for edge, geometry in zip(self.resize_edges, geometries):
                edge.setGeometry(*geometry)
                edge.raise_()

    def resizeEvent(self, event):
        self._stop_sandwich_anim()
        self.panel_effect.setOpacity(1.0)
        if not self._sandwich_open:
            self.panel.hide()
        self.position_chrome()
        super().resizeEvent(event)

    # ── Floating identity pill (HTTPS / domain) ──────────────────────────

    def _identity_size(self):
        hint = self.site_identity.sizeHint()
        return min(max(hint.width(), 170), 420), 34

    def _clamp_identity_pos(self, x, y):
        width, height = self._identity_size()
        max_x = max(8, self.width() - width - 8)
        max_y = max(8, self.height() - height - 8)
        return QPoint(min(max(x, 8), max_x), min(max(y, 8), max_y))

    def _identity_geometry(self, pos=None):
        width, height = self._identity_size()
        if pos is None:
            pos = self._default_identity_pos() if self._identity_follows_dock else self.identity_pos
        base = pos
        max_x = max(8, self.width() - width - 8)
        max_y = max(8, self.height() - height - 8)
        x = min(max(base.x(), 8), max_x)
        y = min(max(base.y(), 8), max_y)
        return QRect(x, y, width, height)

    def _stop_identity_anim(self):
        if self._identity_anim is not None:
            try:
                self._identity_anim.finished.disconnect()
            except (RuntimeError, TypeError):
                pass
            self._identity_anim.stop()
            self._identity_anim.deleteLater()
            self._identity_anim = None

    def _place_identity(self, animate=False):
        target = self._identity_geometry()
        self._stop_identity_anim()
        if (not animate or not self.site_identity.isVisible()
                or self.site_identity.geometry() == target):
            self.site_identity.setGeometry(target)
            return
        start = self.site_identity.geometry()
        anim = QPropertyAnimation(self.site_identity, b"geometry", self)
        anim.setDuration(200)
        anim.setStartValue(start)
        anim.setEndValue(target)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.finished.connect(self._finish_identity_anim)
        self._identity_anim = anim
        anim.start()

    def _finish_identity_anim(self):
        anim = self._identity_anim
        self._identity_anim = None
        if anim is not None:
            anim.deleteLater()
        self.site_identity.setGeometry(self._identity_geometry())
        if hasattr(self, "security_toast") and self.security_toast.isVisible():
            self._position_toast()

    def move_identity_by(self, dx, dy):
        """Move the identity pill, clamped inside the window."""
        current = self._identity_geometry()
        point = self._clamp_identity_pos(current.x() + dx, current.y() + dy)
        self._identity_follows_dock = False
        self.identity_pos = point
        self._stop_identity_anim()
        self.site_identity.setGeometry(self._identity_geometry(point))
        self.site_identity.raise_()
        if hasattr(self, "security_toast") and self.security_toast.isVisible():
            self._position_toast()
            self.security_toast.raise_()
            self.panel.raise_()
            self.toggle_surface.raise_()
        return True

    def _position_toast(self):
        """Place the security toast below or above site_identity based on its vertical position."""
        if not hasattr(self, "security_toast") or not hasattr(self, "site_identity"):
            return
        pill = self._identity_geometry()
        max_tw = min(420, max(190, self.width() - 16))
        self.security_toast.setMaximumWidth(max_tw)
        self.toast_label.setMaximumWidth(max(120, max_tw - 22))
        self.toast_label.adjustSize()
        hint = self.security_toast.sizeHint()
        tw = min(max(hint.width(), 190), max_tw)
        th = max(hint.height(), 30)
        if pill.center().y() <= self.height() / 2:
            ty = pill.bottom() + 6
        else:
            ty = pill.top() - th - 6
        tx = min(max(pill.x(), 8), max(8, self.width() - tw - 8))
        ty = min(max(ty, 8), max(8, self.height() - th - 8))
        self.security_toast.setGeometry(tx, ty, tw, th)

    def show_toast(
        self,
        message,
        event_key=None,
        level="info",
        force=False,
        host=None,
        action_text=None,
        action_callback=None,
        duration_ms=4500,
    ):
        """Show a short-lived visual notice anchored to the HTTP(S) pill with per-host anti-spam."""
        if not hasattr(self, "security_toast"):
            return
        target_host = (host or self._current_host or self.view.url().host() or "local").lower()
        self._last_toast_by_host[target_host] = (message, level)
        if event_key and not force:
            seen = self._toast_seen_by_host.setdefault(target_host, set())
            if event_key in seen:
                return
            seen.add(event_key)
        colors = {
            "warn": "#FFB454",
            "danger": "#FF6B6B",
            "ok": "#7FE0AA",
            "info": "#C4D0DB",
        }
        color = colors.get(level, "#F5F8FC")
        self.toast_label.setStyleSheet(f"color: {color}; background: transparent;")
        self.toast_label.setText(message)
        if level == "danger" and not action_text and hasattr(self, "show_session_log_dialog"):
            action_text = "Ver log"
            action_callback = self.show_session_log_dialog
        _fc_log("TOAST", message, level="ERROR" if level == "danger" else ("WARN" if level == "warn" else "INFO"), echo=False)
        if hasattr(self, "toast_action_btn"):
            if action_text and callable(action_callback):
                self._toast_action_callback = action_callback
                self.toast_action_btn.setText(action_text)
                self.toast_action_btn.show()
            else:
                self._toast_action_callback = None
                self.toast_action_btn.hide()
        self._position_toast()
        self.security_toast.show()
        self.security_toast.raise_()
        if hasattr(self, "panel"):
            self.panel.raise_()
        if hasattr(self, "toggle_surface"):
            self.toggle_surface.raise_()
        self._toast_timer.start(duration_ms)

    def _on_toast_action(self):
        cb = getattr(self, "_toast_action_callback", None)
        self._toast_action_callback = None
        if hasattr(self, "_toast_timer"):
            self._toast_timer.stop()
        if hasattr(self, "security_toast"):
            self.security_toast.hide()
        if callable(cb):
            cb()

    def _on_media_found_js(self, url: str, ref: str, mime: str = ""):
        target = (url or "").strip()
        if not target.startswith(("http://", "https://")):
            return
        ref_origin = ""
        if ref and ref.startswith(("http://", "https://")):
            rp = urlsplit(ref)
            if rp.scheme in ("http", "https") and rp.netloc:
                ref_origin = f"{rp.scheme}://{rp.netloc}/"
        before_count = len(self.security.last_media_urls)
        before_last = self.security.get_latest_media_url()
        self.security.record_media_url(target, referer=ref_origin, force=is_media_mime(mime))
        after_last = self.security.get_latest_media_url()
        if after_last and (len(self.security.last_media_urls) != before_count or after_last != before_last):
            tp = urlsplit(after_last)
            _fc_log("MEDIA-JS", f"Capturado: {tp.scheme}://{tp.netloc}{tp.path}", level="OK")
            self._on_media_captured(after_last)

    def _on_media_captured(self, url: str):
        target = (url or "").strip()
        if not target.startswith(("http://", "https://")):
            return
        mode_note = " (reprodução interna bloqueada)" if self.adblock_interceptor.capture_direct else ""
        self.show_toast(
            f"Stream capturado{mode_note}. Abrir no VLC?",
            level="ok",
            force=True,
            action_text="Abrir",
            action_callback=lambda u=target: self._open_in_external_player(u),
            duration_ms=10000,
        )

    def toggle_capture_direct(self):
        new_state = not bool(self.adblock_interceptor.capture_direct)
        self.adblock_interceptor.capture_direct = new_state
        label = "ATIVA" if new_state else "INATIVA"
        self.capture_direct_button.setText(f"▸  Captura direta: {label}")
        msg = (
            "Captura direta ATIVA: streams vão para o aviso/VLC sem tocar no app."
            if new_state
            else "Captura direta INATIVA: streams podem tocar normalmente no app."
        )
        self.show_toast(msg, level="info", force=True)

    def _prompt_external_player(self, url: str):
        target = (url or "").strip()
        if not target.startswith(("http://", "https://")):
            return
        self.show_toast(
            "Quer executar vídeo em player externo?",
            level="warn",
            force=True,
            action_text="Abrir",
            action_callback=lambda u=target: self._open_in_external_player(u),
            duration_ms=8000,
        )

    def _launch_vlc(self, target_url: str, player: str, label: str = "", referer: str = ""):
        name = Path(player).stem
        args = [player]
        if "vlc" in name.lower():
            args.extend([
                "--network-caching=3000",
                "--http-reconnect",
                "--file-caching=1000",
            ])
            if referer:
                args.append(f"--http-referrer={referer}")
        args.append(target_url)
        try:
            proc = subprocess.Popen(args, cwd=str(BASE))
            if label == "proxy local" and hasattr(self, "stream_proxy") and hasattr(self.stream_proxy, "watch_process"):
                self.stream_proxy.watch_process(proc)
            suffix = f" ({label})" if label else ""
            self.show_toast(f"Abrindo no {name}{suffix}…", level="ok", force=True)
        except Exception as exc:
            self.show_toast(f"Falha ao abrir {name}: {exc}", level="danger", force=True)

    def _on_async_toast(self, message: str, level: str, offer_log: bool):
        if offer_log:
            self.show_toast(
                message,
                level=level,
                force=True,
                action_text="Ver log",
                action_callback=self.show_session_log_dialog,
                duration_ms=7000,
            )
        else:
            self.show_toast(message, level=level, force=True)

    def show_session_log_dialog(self):
        """Abre painel ef\u00eamero de diagn\u00f3stico da sess\u00e3o (funciona tamb\u00e9m na build .exe)."""
        dlg = QDialog(self)
        dlg.setWindowTitle("Log da sess\u00e3o (somente RAM)")
        dlg.resize(780, 480)
        layout = QVBoxLayout(dlg)

        summary_lbl = QLabel(_fc_log_summary())
        summary_lbl.setWordWrap(True)
        layout.addWidget(summary_lbl)

        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("Filtro:"))
        filter_combo = QComboBox()
        filter_combo.addItem("Todos", "ALL")
        filter_combo.addItem("Erros / Avisos", "ERRORS")
        filter_combo.addItem("M\u00eddia / Embed", "MEDIA")
        filter_combo.addItem("WV2 / Proxy", "WV2_PROXY")
        filter_combo.addItem("Seguran\u00e7a / AdBlock", "SEC_AD")
        filter_row.addWidget(filter_combo)
        filter_row.addStretch(1)
        layout.addLayout(filter_row)

        text_box = QPlainTextEdit()
        text_box.setReadOnly(True)
        text_box.setStyleSheet("font-family: Consolas, 'Courier New', monospace; font-size: 11px;")
        layout.addWidget(text_box, 1)

        def _refresh():
            grp = str(filter_combo.currentData() or "ALL")
            summary_lbl.setText(_fc_log_summary())
            text_box.setPlainText(_fc_format_events(grp))
            sb = text_box.verticalScrollBar()
            sb.setValue(sb.maximum())

        filter_combo.currentIndexChanged.connect(_refresh)

        btn_row = QHBoxLayout()
        refresh_btn = QPushButton("Atualizar")
        refresh_btn.clicked.connect(_refresh)
        copy_btn = QPushButton("Copiar")
        def _copy():
            QApplication.clipboard().setText(text_box.toPlainText())
            summary_lbl.setText(_fc_log_summary() + "  \u2022  Copiado!")
        copy_btn.clicked.connect(_copy)
        export_btn = QPushButton("Exportar .txt")
        def _export():
            path, _ = QFileDialog.getSaveFileName(
                dlg, "Exportar log da sess\u00e3o", str(Path.home() / "frozen_cookies_log.txt"), "Texto (*.txt)"
            )
            if path:
                Path(path).write_text(_fc_log_summary() + "\n\n" + text_box.toPlainText(), encoding="utf-8")
                summary_lbl.setText(f"Exportado para: {Path(path).name}")
        export_btn.clicked.connect(_export)
        clear_btn = QPushButton("Limpar")
        def _clear():
            _fc_clear_events()
            _refresh()
        clear_btn.clicked.connect(_clear)
        close_btn = QPushButton("Fechar")
        close_btn.clicked.connect(dlg.accept)
        btn_row.addWidget(refresh_btn)
        btn_row.addWidget(copy_btn)
        btn_row.addWidget(export_btn)
        btn_row.addWidget(clear_btn)
        btn_row.addStretch(1)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

        _refresh()
        dlg.exec()

    def _launch_ephemeral_wv2(self, target_url: str, referer: str = "", proxy_url: str = "", use_local_proxy: bool = False) -> tuple[bool, str]:
        """Abre URL em janela isolada WebView2 (processo separado, pasta temporária descartável)."""
        target = (target_url or "").strip()
        if not target.startswith(("http://", "https://")):
            return (False, "URL inválida para WV2 efêmero (use http:// ou https://).")
        env_info = check_wv2_env()
        if not env_info.get("ok"):
            return (False, str(env_info.get("detail") or "WebView2/pywebview indisponível."))
        launch_url = target
        if use_local_proxy and not is_embed_player_url(target) and hasattr(self, "stream_proxy"):
            try:
                safe_u = validate_public_http_url(target, resolve_dns=not bool(proxy_url))
                launch_url = self.stream_proxy.register(safe_u, referer=referer, proxy_url=proxy_url)
                _fc_log("WV2", f"Usando proxy local com Referer={referer or '(vazio)'}", level="INFO")
            except Exception as exc:
                return (False, f"Falha ao preparar proxy local para WV2: {exc}")
        script = BASE / "ephemeral_wv2.py"
        if getattr(sys, "frozen", False):
            cmd = [sys.executable, "--wv2", launch_url]
        elif script.is_file():
            cmd = [sys.executable, str(script), "--url", launch_url]
            if referer:
                cmd.extend(["--referer", referer])
        else:
            return (False, "ephemeral_wv2.py não encontrado na pasta do app.")
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(BASE),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            def _watch_wv2_logs():
                saw_ready = False
                if proc.stdout is not None:
                    for raw_line in proc.stdout:
                        line = (raw_line or "").strip()
                        if not line:
                            continue
                        cat = "WV2-VIDEO" if "[WV2-VIDEO]" in line else "WV2"
                        clean_line = line.replace("[WV2-VIDEO]", "").replace("[WV2]", "").strip()
                        _fc_log(cat, clean_line, level="INFO")
                        if not saw_ready and ("Iniciando" in clean_line or "Abrindo" in clean_line or "readyState" in clean_line):
                            saw_ready = True
                            self._async_toast_sig.emit("WV2 ef\u00eamero ativo.", "ok", False)
                err_txt = ""
                if proc.stderr is not None:
                    try:
                        err_txt = (proc.stderr.read() or "").strip()
                    except Exception:
                        err_txt = ""
                rc = proc.wait()
                if rc not in (0, None):
                    tail = err_txt.splitlines()
                    msg = tail[-1][:220] if tail else f"c\u00f3digo {rc}"
                    _fc_log("WV2-ERR", msg, level="ERROR")
                    self._async_toast_sig.emit(f"WV2 ef\u00eamero falhou: {msg}", "danger", True)
                elif not saw_ready:
                    _fc_log("WV2", "Processo WV2 ef\u00eamero encerrado (c\u00f3digo 0).", level="INFO")
            threading.Thread(target=_watch_wv2_logs, daemon=True).start()
            if hasattr(self, "stream_proxy") and hasattr(self.stream_proxy, "watch_process"):
                self.stream_proxy.watch_process(proc)
            self.show_toast("Iniciando WV2 ef\u00eamero...", level="info", force=True)
            return (True, "WV2 ef\u00eamero iniciado \u2014 acompanhe em Log da sess\u00e3o.")
        except Exception as exc:
            return (False, f"Falha ao abrir WV2 efêmero: {exc}")

    def _open_in_external_player(self, url: str | None = None):
        """Abre diálogo manual para enviar stream direto ou via proxy local seguro ao VLC."""
        player = find_external_player()
        if not player:
            self.show_toast(
                "Nenhum player externo (VLC/MPV) configurado no launcher.",
                level="warn",
                force=True,
            )
            return

        captured = self.security.get_latest_media_url() if hasattr(self, "security") else None
        captured_ref = (
            self.security.get_latest_media_referer()
            if hasattr(self, "security") and hasattr(self.security, "get_latest_media_referer")
            else None
        )
        candidate_arg = (url or "").strip()
        if candidate_arg and is_embed_player_url(candidate_arg):
            candidate_arg = ""
        initial_url = (captured or candidate_arg or "").strip()
        page_url = (self.view.url().toString() or "").strip()
        parsed_page = urlsplit(page_url)
        fallback_referer = (
            f"{parsed_page.scheme}://{parsed_page.netloc}/"
            if parsed_page.scheme in ("http", "https") and parsed_page.netloc
            else ""
        )
        default_referer = (captured_ref or fallback_referer).strip()

        dlg = QDialog(self)
        dlg.setWindowTitle("Extrator manual → VLC (proxy local)")
        dlg.setMinimumWidth(520)
        layout = QVBoxLayout(dlg)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)

        info = QLabel(
            "Cole a URL direta do stream (.mp4, .m3u8, videoplayback). "
            "Se o navegador capturou uma mídia real ao dar play, ela já vem preenchida."
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        captured_list = (
            list(reversed(self.security.last_media_urls))
            if hasattr(self, "security") and hasattr(self.security, "last_media_urls")
            else []
        )
        media_combo = None
        if captured_list:
            layout.addWidget(QLabel(f"Mídias capturadas nesta sessão ({len(captured_list)}):"))
            media_combo = QComboBox()
            for m_url in captured_list:
                mp = urlsplit(m_url)
                short_lbl = f"{mp.netloc}{mp.path}"
                if len(short_lbl) > 72:
                    short_lbl = short_lbl[:69] + "…"
                media_combo.addItem(short_lbl, m_url)
            layout.addWidget(media_combo)

        embed_list = (
            list(reversed(self.security.last_embed_urls))
            if hasattr(self, "security") and hasattr(self.security, "last_embed_urls")
            else []
        )
        embed_combo = None
        if embed_list:
            layout.addWidget(QLabel(f"Embeds / iframes detectados ({len(embed_list)}):"))
            embed_row = QHBoxLayout()
            embed_combo = QComboBox()
            for e_url in embed_list:
                ep = urlsplit(e_url)
                elbl = f"{ep.netloc}{ep.path}"
                if len(elbl) > 64:
                    elbl = elbl[:61] + "..."
                embed_combo.addItem(elbl, e_url)
            embed_open_btn = QPushButton("Abrir na aba")
            embed_open_btn.setToolTip("Abre o iframe fora da pagina pai para contornar X-Frame-Options.")
            embed_row.addWidget(embed_combo, 1)
            embed_row.addWidget(embed_open_btn)
            layout.addLayout(embed_row)

            def _pick_embed_to_fields():
                picked = embed_combo.currentData()
                if not picked:
                    return
                url_edit.setText(picked)
                eref_map = getattr(self.security, "last_embed_referers", {})
                if picked in eref_map:
                    ref_edit.setText(eref_map[picked])

            def _open_embed_in_tab():
                picked = embed_combo.currentData()
                if picked and picked.startswith(("http://", "https://")):
                    self.view.setUrl(QUrl(picked))
                    dlg.accept()

            embed_combo.activated.connect(lambda _i: _pick_embed_to_fields())
            embed_open_btn.clicked.connect(_open_embed_in_tab)

        layout.addWidget(QLabel("URL do stream (http/https):"))
        url_edit = QLineEdit(initial_url)
        url_edit.setPlaceholderText("Dê play no vídeo primeiro ou cole .m3u8 / .mp4 / videoplayback")
        layout.addWidget(url_edit)

        layout.addWidget(QLabel("Referer opcional:"))
        ref_edit = QLineEdit(default_referer)
        layout.addWidget(ref_edit)

        if media_combo is not None:
            def _on_pick_media(idx: int):
                picked = media_combo.itemData(idx)
                if not picked:
                    return
                url_edit.setText(picked)
                ref_map = getattr(self.security, "last_media_referers", {})
                if picked in ref_map:
                    ref_edit.setText(ref_map[picked])
            media_combo.currentIndexChanged.connect(_on_pick_media)

        layout.addWidget(QLabel("Proxy HTTP upstream opcional (vazio = direto):"))
        proxy_edit = QLineEdit("")
        proxy_edit.setPlaceholderText("ex.: host:porta (deixe vazio para videoplayback)")
        layout.addWidget(proxy_edit)

        use_local_proxy = QCheckBox("Usar servidor proxy local seguro (loopback + token)")
        use_local_proxy.setChecked(True)
        layout.addWidget(use_local_proxy)

        last_err = getattr(self.stream_proxy, "last_error", "") if hasattr(self, "stream_proxy") else ""
        initial_status = (
            "0 mídias reais capturadas — dê play no vídeo dentro do navegador e reabra este diálogo."
            if not initial_url
            else (f"Último erro do proxy: {last_err}" if last_err else "")
        )
        status_lbl = QLabel(initial_status)
        status_lbl.setWordWrap(True)
        layout.addWidget(status_lbl)

        wv2_row = QHBoxLayout()
        wv2_row.addWidget(QLabel("Alvo do WV2 efêmero:"))
        wv2_target_combo = QComboBox()
        wv2_target_combo.addItem("Página atual (recomendado p/ embeds)", "page")
        wv2_target_combo.addItem("URL do campo (stream/proxy)", "field")
        if embed_combo is not None:
            wv2_target_combo.addItem("Embed selecionado", "embed")
        wv2_row.addWidget(wv2_target_combo, 1)
        layout.addLayout(wv2_row)

        btn_row = QHBoxLayout()
        wv2_btn = QPushButton("WV2 efêmero")
        wv2_btn.setToolTip("Abre URL/embed em janela isolada WebView2 (H.264/AAC + iframes) e apaga tudo ao fechar.")
        btn_row.addWidget(wv2_btn)
        ytdlp_btn = QPushButton("Resolver (yt-dlp)")
        ytdlp_btn.setEnabled(bool(find_ytdlp()))
        ytdlp_btn.setToolTip("Usa yt-dlp local sob demanda sem cookies nem cache em disco.")
        btn_row.addWidget(ytdlp_btn)
        test_btn = QPushButton("Testar conexão")
        btn_row.addWidget(test_btn)
        log_dlg_btn = QPushButton("Log")
        log_dlg_btn.setToolTip("Abre o log da sess\u00e3o (erros, proxy, WV2, embeds).")
        log_dlg_btn.clicked.connect(self.show_session_log_dialog)
        btn_row.addWidget(log_dlg_btn)
        btn_row.addStretch(1)
        cancel_btn = QPushButton("Cancelar")
        cancel_btn.clicked.connect(dlg.reject)
        open_btn = QPushButton(f"Abrir no {Path(player).stem}")
        open_btn.setDefault(True)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(open_btn)
        layout.addLayout(btn_row)

        class _DialogAsyncBridge(QObject):
            done = Signal(str, object)

        bridge = _DialogAsyncBridge(dlg)
        _busy = {"active": False}

        def _set_busy(active: bool, msg: str = ""):
            _busy["active"] = active
            for b in (ytdlp_btn, test_btn, open_btn):
                try:
                    b.setEnabled((not active) and (bool(find_ytdlp()) if b is ytdlp_btn else True))
                except RuntimeError:
                    return
            if msg:
                try:
                    status_lbl.setText(msg)
                except RuntimeError:
                    return

        def _run_async(kind: str, msg: str, fn):
            if _busy["active"]:
                return
            _set_busy(True, msg)
            def _worker():
                try:
                    payload = fn()
                except Exception as exc:
                    payload = {"ok": False, "detail": f"Erro: {exc}", "_exc": exc}
                try:
                    bridge.done.emit(kind, payload)
                except RuntimeError:
                    pass
            threading.Thread(target=_worker, daemon=True).start()

        def _on_async_done(kind: str, payload):
            _set_busy(False)
            try:
                if not dlg.isVisible():
                    return
            except RuntimeError:
                return
            if kind == "test":
                status_lbl.setText(str(payload.get("detail", "")))
            elif kind == "ytdlp":
                if payload.get("ok"):
                    url_edit.setText(str(payload.get("url") or ""))
                    if payload.get("referer"):
                        ref_edit.setText(str(payload.get("referer")))
                status_lbl.setText(str(payload.get("detail") or "Falha desconhecida no yt-dlp."))
            elif kind == "submit":
                if not payload.get("ok"):
                    status_lbl.setText(str(payload.get("detail", "Stream inv?lido.")))
                    return
                raw_url = str(payload.get("raw_url") or "")
                referer = str(payload.get("referer") or "")
                up_proxy = str(payload.get("up_proxy") or "")
                try:
                    safe_url = validate_public_http_url(raw_url, resolve_dns=not bool(up_proxy))
                    if use_local_proxy.isChecked():
                        if hasattr(self.stream_proxy, "clear_error"):
                            self.stream_proxy.clear_error()
                        local_url = self.stream_proxy.register(safe_url, referer=referer, proxy_url=up_proxy)
                        self._launch_vlc(local_url, player, "proxy local")
                    else:
                        self._launch_vlc(safe_url, player, "direto", referer=referer)
                    dlg.accept()
                except ValueError as exc:
                    status_lbl.setText(f"Bloqueado: {exc}")
                except Exception as exc:
                    status_lbl.setText(f"Erro: {exc}")

        bridge.done.connect(_on_async_done)

        def _test_connection():
            raw_url = url_edit.text().strip()
            referer = ref_edit.text().strip()
            up_proxy = proxy_edit.text().strip()
            _run_async(
                "test",
                "Testando conex?o?",
                lambda: self.stream_proxy.probe(raw_url, referer=referer, proxy_url=up_proxy),
            )

        def _submit():
            raw_url = url_edit.text().strip()
            referer = ref_edit.text().strip()
            up_proxy = proxy_edit.text().strip()
            if not raw_url:
                status_lbl.setText("Cole uma URL de stream ou d? play no v?deo primeiro.")
                return
            def _do_probe():
                res = self.stream_proxy.probe(raw_url, referer=referer, proxy_url=up_proxy)
                return {
                    **res,
                    "raw_url": raw_url,
                    "referer": referer,
                    "up_proxy": up_proxy,
                }
            _run_async("submit", "Validando stream?", _do_probe)

        def _resolve_ytdlp():
            raw_target = (url_edit.text().strip() or page_url).strip()
            referer = ref_edit.text().strip()
            up_proxy = proxy_edit.text().strip()
            if not raw_target:
                status_lbl.setText("Nenhuma URL dispon?vel para resolver com yt-dlp.")
                return
            _run_async(
                "ytdlp",
                "Resolvendo com yt-dlp (modo privado, sem cookies/cache)?",
                lambda: resolve_with_ytdlp(raw_target, referer=referer, proxy_url=up_proxy),
            )

        def _open_wv2():
            mode = wv2_target_combo.currentData()
            if mode == "page":
                raw_target = page_url
                use_lp = False
            elif mode == "embed" and embed_combo is not None:
                raw_target = str(embed_combo.currentData() or "").strip()
                use_lp = False
            else:
                raw_target = (url_edit.text().strip() or page_url).strip()
                use_lp = bool(use_local_proxy.isChecked())
            referer = ref_edit.text().strip()
            up_proxy = proxy_edit.text().strip()
            ok, msg = self._launch_ephemeral_wv2(
                raw_target,
                referer=referer,
                proxy_url=up_proxy,
                use_local_proxy=use_lp,
            )
            status_lbl.setText(msg)
            if ok:
                dlg.accept()

        wv2_btn.clicked.connect(_open_wv2)
        ytdlp_btn.clicked.connect(_resolve_ytdlp)
        test_btn.clicked.connect(_test_connection)
        open_btn.clicked.connect(_submit)
        dlg.exec()

    def _replay_host_toast(self):
        """Re-show the last security notice for the current site when clicking the HTTP(S) pill."""
        host = (self._current_host or self.view.url().host() or "local").lower()
        saved = self._last_toast_by_host.get(host)
        if saved:
            msg, level = saved
            self.show_toast(msg, level=level, force=True, host=host)
            return
        state = "ATIVO" if self._webgl_enabled else "BLOQUEADO"
        level = "warn" if self._webgl_enabled else "info"
        self.show_toast(f"Sem alertas em {host} · WebGL: {state}.", level=level, force=True, host=host)

    # ── Sandwich menu: dock corners + animated open/close ────────────────

    def _sandwich_rects(self):
        """Button and panel rects for the current dock corner."""
        w, h = self.width(), self.height()
        m, btn, pw = 16, 40, 318
        right = self.dock.endswith("right")
        bottom = self.dock.startswith("bottom")
        btnx = w - m - btn if right else m
        btny = h - m - btn if bottom else m
        if bottom:
            anchor = btny - 10
            ph = min(760, max(220, anchor - 8))
            pany = anchor - ph
        else:
            ph = min(760, max(220, h - 86))
            pany = btny + btn + 14
        panx = w - m - pw if right else m
        panx = min(max(panx, 8), max(8, w - pw - 8))
        pany = max(8, pany)
        return QRect(btnx, btny, btn, btn), QRect(panx, pany, pw, ph)

    def _stop_sandwich_anim(self):
        self._sandwich_anim_id += 1
        if self._sandwich_anim is not None:
            try:
                self._sandwich_anim.finished.disconnect()
            except (RuntimeError, TypeError):
                pass
            self._sandwich_anim.stop()
            self._sandwich_anim.deleteLater()
            self._sandwich_anim = None

    def _finish_sandwich_anim(self, anim_id, opening):
        if anim_id != self._sandwich_anim_id:
            return
        anim = self._sandwich_anim
        self._sandwich_anim = None
        if anim is not None:
            anim.deleteLater()
        self.panel_effect.setOpacity(1.0)
        _, target = self._sandwich_rects()
        if opening:
            if self._sandwich_open:
                self.panel.setGeometry(target)
        elif not self._sandwich_open:
            self.panel.hide()
            self.panel.setGeometry(target)

    def show_menu(self):
        self._stop_sandwich_anim()
        self._sandwich_open = True
        _, target = self._sandwich_rects()
        self.panel_effect.setOpacity(1.0)
        if self.panel.isVisible():
            self.panel.setGeometry(target)
            self.panel.raise_()
        else:
            dx, dy = DOCK_OUTWARD[self.dock]
            start = target.translated(dx, dy)
            self.panel.setGeometry(start)
            self.panel_effect.setOpacity(0.0)
            self.panel.show()
            self.panel.raise_()
            group = QParallelAnimationGroup(self)
            geo = QPropertyAnimation(self.panel, b"geometry", group)
            geo.setDuration(180)
            geo.setStartValue(start)
            geo.setEndValue(target)
            geo.setEasingCurve(QEasingCurve.Type.OutCubic)
            fade = QPropertyAnimation(self.panel_effect, b"opacity", group)
            fade.setDuration(180)
            fade.setStartValue(0.0)
            fade.setEndValue(1.0)
            fade.setEasingCurve(QEasingCurve.Type.OutCubic)
            group.addAnimation(geo)
            group.addAnimation(fade)
            anim_id = self._sandwich_anim_id
            group.finished.connect(lambda: self._finish_sandwich_anim(anim_id, True))
            self._sandwich_anim = group
            group.start()
        self.toggle_surface.raise_()
        self.address.setFocus()

    def hide_menu(self):
        self._sandwich_open = False
        self._stop_sandwich_anim()
        if not self.panel.isVisible():
            self.panel_effect.setOpacity(1.0)
            self.view.setFocus()
            return
        start = self.panel.geometry()
        dx, dy = DOCK_OUTWARD[self.dock]
        end = start.translated(dx, dy)
        group = QParallelAnimationGroup(self)
        geo = QPropertyAnimation(self.panel, b"geometry", group)
        geo.setDuration(130)
        geo.setStartValue(start)
        geo.setEndValue(end)
        geo.setEasingCurve(QEasingCurve.Type.InCubic)
        fade = QPropertyAnimation(self.panel_effect, b"opacity", group)
        fade.setDuration(130)
        fade.setStartValue(self.panel_effect.opacity())
        fade.setEndValue(0.0)
        fade.setEasingCurve(QEasingCurve.Type.InCubic)
        group.addAnimation(geo)
        group.addAnimation(fade)
        anim_id = self._sandwich_anim_id
        group.finished.connect(lambda: self._finish_sandwich_anim(anim_id, False))
        self._sandwich_anim = group
        group.start()
        self.view.setFocus()

    def toggle_menu(self):
        if self._sandwich_open:
            self.hide_menu()
        else:
            self.show_menu()

    def focus_search(self):
        self.show_menu()
        self.address.setFocus()
        self.address.selectAll()

    def set_dock_from_key(self, key):
        right = self.dock.endswith("right")
        bottom = self.dock.startswith("bottom")
        if key == Qt.Key.Key_Right:
            right = True
        elif key == Qt.Key.Key_Left:
            right = False
        elif key == Qt.Key.Key_Down:
            bottom = True
        elif key == Qt.Key.Key_Up:
            bottom = False
        else:
            return False
        name = ("bottom_" if bottom else "top_") + ("right" if right else "left")
        if name == self.dock:
            return False
        self.dock = name
        self._stop_sandwich_anim()
        self.panel_effect.setOpacity(1.0)
        if not self._sandwich_open:
            self.panel.hide()
        self._identity_follows_dock = True
        self.position_chrome(animate_identity=True)
        return True

    def _default_identity_pos(self):
        btn, _ = self._sandwich_rects()
        width, height = self._identity_size()
        if self.dock.endswith("right"):
            x = btn.x() - 18 - width
        else:
            x = btn.x() + btn.width() + 18
        y = btn.y() + (btn.height() - height) // 2
        return self._clamp_identity_pos(x, y)

    def toggle_maximized(self):
        self.showNormal() if self.isMaximized() else self.showMaximized()

    # ── Navigation ───────────────────────────────────────────────────────
    def navigate(self):
        value = self.address.text().strip()
        if not value:
            return
        if " " not in value and ("." in value or value.startswith(("http://", "https://", "localhost"))):
            url = QUrl.fromUserInput(value)
            if url.scheme() not in ("http", "https"):
                return
        else:
            url = QUrl("https://duckduckgo.com/?q=" + quote(value, safe=""))
        self.view.setUrl(url)
        self.hide_menu()

    # ── Privacy mode ─────────────────────────────────────────────────────
    def set_mode(self, mode):
        self.mode = mode
        for key, btn in getattr(self, "mode_buttons", {}).items():
            btn.selected = key == mode
            btn.update()
        # QtWebEngine has no reliable global cookie-block switch. In the strict
        # profile we clear the current jar, skip restoration, and remove each
        # cookie as soon as the store reports it.
        if mode == "max_privacy":
            self.profile.cookieStore().deleteAllCookies()
            self.cookies.clear()
            print("[FRIO] Perfil máx_privacy: sessão limpa; novos cookies são removidos.")
        elif mode == "interaction_only":
            print("[FRIO] Perfil: cookies salvos somente após interação.")
        elif mode == "day_to_day":
            print("[FRIO] Perfil dia a dia: salvar automaticamente.")

    # ── Event filtering – menu interaction does NOT count as site interaction ─
    @staticmethod
    def _focus_is_text_input(widget):
        return isinstance(widget, QLineEdit)

    def _page_has_text_focus(self, callback):
        code = (
            "(function(){var e=document.activeElement; if(!e) return false;"
            "var t=(e.tagName||'').toLowerCase();"
            "return t==='input'||t==='textarea'||t==='select'||"
            "e.isContentEditable||e.getAttribute('role')==='textbox';})()"
        )
        self.page.runJavaScript(code, lambda result: callback(bool(result)))

    @staticmethod
    def _is_dock_key(event):
        mods = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        return mods == Qt.KeyboardModifier.ShiftModifier and event.key() in (
            Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down,
        )

    def _handle_sandwich_key(self, event):
        """Shift+arrows dock the sandwich menu in one of four corners."""
        if not self._is_dock_key(event):
            return False
        focus = QApplication.focusWidget()
        if self._focus_is_text_input(focus):
            # Keep Shift+arrows for text selection in the address bar.
            return False
        if focus is not None and focus is not self and not self.isAncestorOf(focus):
            return False
        # Shift+arrows belong to the chrome, including over editable web content.
        # Consume even a no-op at the current edge: never forward it to the site.
        self._dock_keys_down.add(event.key())
        self.set_dock_from_key(event.key())
        event.accept()
        return True

    def _handle_identity_key(self, event):
        mods = event.modifiers()
        ctrl = Qt.KeyboardModifier.ControlModifier
        blocked = (
            Qt.KeyboardModifier.ShiftModifier
            | Qt.KeyboardModifier.AltModifier
            | Qt.KeyboardModifier.MetaModifier
        )
        if not (mods & ctrl) or (mods & blocked):
            return False
        delta = {
            Qt.Key.Key_Left: (-self.identity_step, 0),
            Qt.Key.Key_Right: (self.identity_step, 0),
            Qt.Key.Key_Up: (0, -self.identity_step),
            Qt.Key.Key_Down: (0, self.identity_step),
        }.get(event.key())
        if delta is None:
            return False
        focus = QApplication.focusWidget()
        if self._focus_is_text_input(focus):
            # Keep Shift+arrows for text selection in the address bar.
            return False
        view = getattr(self, "view", None)
        in_view = view is not None and (
            focus is view
            or (focus is not None and (focus is view.focusProxy() or view.isAncestorOf(focus)))
        )
        if in_view:
            # Only move when no editable field inside the page has focus. The key
            # event still reaches the page so typing/selection is unaffected.
            # QtWebEngine delivers the same key twice (QWindow + focus proxy), so
            # keep a single async check in flight per key press.
            if self._view_key_pending:
                return False
            self._view_key_pending = True
            self._view_key_token += 1
            token = self._view_key_token

            def maybe_move(editable):
                if token != self._view_key_token:
                    return
                self._view_key_pending = False
                if not editable:
                    self.move_identity_by(*delta)

            def expire():
                if token == self._view_key_token:
                    self._view_key_pending = False

            try:
                self._page_has_text_focus(maybe_move)
            except RuntimeError:
                self._view_key_pending = False
                return False
            QTimer.singleShot(700, expire)
            return False
        if focus is not None and focus is not self and not self.isAncestorOf(focus):
            return False
        self.move_identity_by(*delta)
        return True

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.WindowDeactivate and obj is self:
            self._dock_keys_down.clear()
        if event.type() == QEvent.Type.KeyRelease and event.key() in self._dock_keys_down:
            # Match the press even when Shift was released before the arrow.
            if not event.isAutoRepeat():
                self._dock_keys_down.discard(event.key())
            event.accept()
            return True
        if event.type() == QEvent.Type.ShortcutOverride and self._is_dock_key(event):
            focus = QApplication.focusWidget()
            if (not self._focus_is_text_input(focus)
                    and (focus is None or focus is self or self.isAncestorOf(focus))):
                event.accept()
                return True
        if event.type() == QEvent.Type.KeyPress:
            if self._handle_sandwich_key(event):
                return True
            if self._handle_identity_key(event):
                return True
        if event.type() == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            if hasattr(self, "site_identity") and obj in (
                self.site_identity,
                self.security_indicator,
                self.site_host_label,
            ):
                self._replay_host_toast()
                return True
            if hasattr(self, "security_toast") and obj in (
                self.security_toast,
                self.toast_label,
            ):
                self._toast_timer.stop()
                self.security_toast.hide()
                return True
        if event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress, QEvent.Type.TouchBegin):
            target = obj
            while target is not None:
                if target is self.view:
                    host = self.view.url().host()
                    if host:
                        self.interacted.add(host)
                    break
                target = target.parent() if hasattr(target, "parent") else None
        return False

    # ── Security handlers ────────────────────────────────────────────────
    def on_feature_permission_requested(self, origin, feature):
        """Explicitly deny camera/mic/location/notifications etc. by default."""
        try:
            self.page.setFeaturePermission(
                origin,
                feature,
                QWebEnginePage.PermissionPolicy.PermissionDeniedByUser,
            )
        except (AttributeError, TypeError):
            pass
        host = (origin.host() or origin.toString() or "site").lower()
        feat_name = getattr(feature, "name", str(feature))
        try:
            print(f"[SECURITY] Permissao negada: {host} feature={feature}")
        except Exception:
            print("[SECURITY] Permissao negada")
        self.show_toast(
            f"Permissão negada em {host}: {feat_name}.",
            event_key=f"perm:{feat_name}",
            level="warn",
            host=host,
        )

    def _start_download_dot_linger(self, duration_ms: int = 20000):
        timer = getattr(self, "_dl_dot_linger_timer", None)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self._update_download_dot)
            self._dl_dot_linger_timer = timer
        timer.start(duration_ms)

    def _update_download_dot(self):
        active = self.security.active_download_count()
        linger = getattr(self, "_dl_dot_linger_timer", None)
        linger_active = bool(linger is not None and linger.isActive())
        if hasattr(self, "downloads_button"):
            self.downloads_button.setText(f"⤓  Downloads ({active} ativos)" if active else "⤓  Downloads")
            self.downloads_button.update()
        if hasattr(self, "download_dot"):
            should_show = (active > 0 or linger_active) and self.security.show_download_dot
            if should_show:
                if active > 0:
                    self.download_dot.setToolTip(
                        "Download em andamento · Clique para abrir o gerenciador local"
                    )
                else:
                    self.download_dot.setToolTip(
                        "Download concluído · Clique para verificar o arquivo (SHA-256 / sites / Defender)"
                    )
                self.download_dot.show()
                self.download_dot.raise_()
            else:
                self.download_dot.hide()
        if getattr(self, "_downloads_dialog", None) is not None and self._downloads_dialog.isVisible():
            self._downloads_dialog.refresh()

    def toggle_download_dot(self):
        self.security.show_download_dot = not self.security.show_download_dot
        if hasattr(self, "dl_dot_button"):
            self.dl_dot_button.setText(
                "●  Bolinha download: ATIVA" if self.security.show_download_dot else "○  Bolinha download: OCULTA"
            )
            self.dl_dot_button.update()
        self._update_download_dot()

    def choose_download_dir(self):
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Pasta inicial de downloads",
            str(self.security.download_dir),
        )
        if chosen:
            folder = self.security.set_download_dir(chosen)
            label = folder.name or str(folder)
            if len(label) > 20:
                label = label[:19] + "…"
            self.dl_dir_button.setText(f"◫  Pasta: {label}")
            self.dl_dir_button.update()
            self.show_toast(f"Pasta de download definida: {folder.name or folder}.", level="info", force=True)

    def configure_download_limit(self):
        value, ok = QInputDialog.getInt(
            self,
            "Limite de aviso de download",
            "Avisar quando o arquivo for igual ou maior que (MB):",
            self.security.warn_size_mb,
            1,
            102400,
            10,
        )
        if ok:
            mb = self.security.set_warn_size_mb(value)
            self.dl_limit_button.setText(f"◷  Aviso tam.: {mb} MB")
            self.dl_limit_button.update()
            self.show_toast(f"Aviso de download grande ajustado para {mb} MB.", level="info", force=True)

    def open_downloads_manager(self, guided: bool = False):
        dlg = getattr(self, "_downloads_dialog", None)
        if dlg is None:
            dlg = DownloadsManagerDialog(
                self.security,
                self,
                on_open_url=lambda u: self.view.setUrl(QUrl(u)),
            )
            self._downloads_dialog = dlg
        dlg.refresh(select_latest=guided, guided=guided)
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    def on_download_requested(self, download):
        """Confirm downloads manually, validate name/ext/size, and sanitize MotW on finish."""
        try:
            raw_name = download.downloadFileName() if hasattr(download, "downloadFileName") else ""
            if not raw_name and hasattr(download, "suggestedFileName"):
                raw_name = download.suggestedFileName()
            host = download.url().host() if hasattr(download, "url") else ""
            total = download.totalBytes() if hasattr(download, "totalBytes") else -1
        except Exception:
            raw_name, host, total = "", "", -1

        check = self.security.validate_download(raw_name, host, total)
        target_host = (host or self._current_host or "origem").lower()

        lines = [
            f"Arquivo: {check.safe_name}",
            f"Origem: {check.host}",
            f"Tamanho: {check.size_label}",
        ]
        if check.risk_reasons:
            lines.append("")
            lines.append("Alertas:")
            for reason in check.risk_reasons:
                lines.append(f"• {reason}")
        lines.append("")
        lines.append("Deseja baixar este arquivo? (Zone.Identifier será sanitizado para ZoneId=3 sem URL)")

        box = QMessageBox(self)
        box.setWindowTitle("Confirmar download")
        box.setText("\n".join(lines))
        box.setIcon(QMessageBox.Icon.Warning if (check.is_high_risk or check.is_large) else QMessageBox.Icon.Question)
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        box.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        if box.exec() != QMessageBox.StandardButton.Yes:
            try:
                download.cancel()
            except Exception:
                pass
            self.security.register_download({
                "name": check.safe_name,
                "host": check.host,
                "status": "Cancelado",
                "progress": check.size_label,
                "motw": "—",
                "sha256": "—",
                "path": "",
            })
            self._update_download_dot()
            print(f"[SECURITY] Download cancelado pelo usuario: {check.safe_name} de {check.host}")
            self.show_toast(
                f"Download cancelado: {check.safe_name}.",
                event_key=f"dl_cancel:{check.safe_name}",
                level="info",
                force=True,
                host=target_host,
            )
            return

        initial_path = str(self.security.download_dir / check.safe_name)
        chosen_path, _ = QFileDialog.getSaveFileName(self, "Salvar download", initial_path)
        if not chosen_path:
            try:
                download.cancel()
            except Exception:
                pass
            self.show_toast(f"Download cancelado: {check.safe_name}.", level="info", force=True, host=target_host)
            return

        dest = Path(chosen_path)
        try:
            download.setDownloadDirectory(str(dest.parent))
            download.setDownloadFileName(dest.name)
        except Exception:
            pass

        entry = self.security.register_download({
            "name": dest.name,
            "host": check.host,
            "status": "Baixando",
            "progress": f"0 B / {check.size_label}",
            "motw": "pendente",
            "sha256": "—",
            "path": str(dest),
        })

        def _update_progress():
            try:
                rec = download.receivedBytes()
                tot = download.totalBytes()
                entry["progress"] = f"{format_bytes(rec)} / {format_bytes(tot)}"
            except Exception:
                pass
            self._update_download_dot()

        def _on_finished():
            state = None
            try:
                state = download.state()
            except Exception:
                pass
            completed_state = getattr(QWebEngineDownloadRequest.DownloadState, "DownloadCompleted", None)
            cancelled_state = getattr(QWebEngineDownloadRequest.DownloadState, "DownloadCancelled", None)
            if state == completed_state:
                final_path = dest
                try:
                    d_dir = download.downloadDirectory()
                    d_name = download.downloadFileName()
                    if d_dir and d_name:
                        final_path = Path(d_dir) / d_name
                except Exception:
                    pass
                entry["path"] = str(final_path)
                result = self.security.finalize_download(final_path)
                entry["status"] = "Concluído"
                entry["motw"] = result.motw_detail
                entry["sha256"] = result.sha256[:12] + "…" if result.sha256 else "—"
                entry["sha256_full"] = result.sha256
                entry["defender"] = "—"
                level = "ok" if result.motw_status in ("sanitized", "skipped") else "warn"
                print(
                    f"[SECURITY] Download concluido: {final_path.name} "
                    f"motw={result.motw_status} sha256={result.sha256[:16]}"
                )
                self._start_download_dot_linger()
                self.show_toast(
                    f"Concluído: {final_path.name} · {result.motw_detail} · Quer verificar? Clique na bolinha azul.",
                    level=level,
                    force=True,
                    host=target_host,
                )
            elif state == cancelled_state:
                entry["status"] = "Cancelado"
                entry["motw"] = "—"
            else:
                entry["status"] = "Erro"
                entry["motw"] = "—"
            self._update_download_dot()

        try:
            download.receivedBytesChanged.connect(_update_progress)
            download.totalBytesChanged.connect(_update_progress)
            download.isFinishedChanged.connect(_on_finished)
        except Exception:
            pass
        try:
            download.accept()
        except Exception as exc:
            entry["status"] = "Erro"
            print(f"[SECURITY] Falha ao aceitar download: {exc}")
        self._update_download_dot()

    def _apply_webgl_state(self, enabled: bool) -> bool:
        """Apply WebGLEnabled to profile+page settings and sync the menu label."""
        attr = getattr(QWebEngineSettings.WebAttribute, "WebGLEnabled", None)
        if attr is None:
            self._webgl_enabled = False
            return False
        for target_settings in (self.profile.settings(), self.page.settings()):
            try:
                target_settings.setAttribute(attr, enabled)
            except (AttributeError, TypeError):
                pass
        actual = self.page.settings().testAttribute(attr)
        self._webgl_enabled = actual
        if hasattr(self, "webgl_button"):
            self.webgl_button.setText(
                "◰  WebGL: ATIVO (desativar)" if actual else "◰  WebGL: BLOQUEADO"
            )
            self.webgl_button.update()
        return actual

    def toggle_webgl(self):
        """Exige confirmação explícita por domínio (somente em memória); auto-reset ao trocar de site."""
        attr = getattr(QWebEngineSettings.WebAttribute, "WebGLEnabled", None)
        if attr is None:
            print("[SECURITY] WebGLEnabled nao disponivel nesta versao do QtWebEngine.")
            self.show_toast("WebGL indisponível nesta versão do QtWebEngine.", level="info", force=True)
            return

        host = (self.view.url().host() or "").lower()
        display_host = host or "este site"

        if self._webgl_enabled:
            if host:
                self._webgl_allowed_hosts.discard(host)
            actual = self._apply_webgl_state(False)
            print(f"[SECURITY] WebGL desativado pelo usuario em {display_host} (testAttribute={actual}).")
            self.show_toast(
                f"WebGL desativado para {display_host}.",
                event_key="webgl_disabled",
                level="info",
                force=True,
                host=host or "local",
            )
            try:
                self.view.triggerPageAction(QWebEnginePage.WebAction.ReloadAndBypassCache)
            except Exception:
                self.view.reload()
            return

        box = QMessageBox(self)
        box.setWindowTitle("Permissão de WebGL")
        box.setText(
            f"Ativar WebGL (renderização de GPU) somente para {display_host} nesta rodada?\n\n"
            "Permanece ativo enquanto você estiver neste site (inclusive ao recarregar), "
            "é redefinido automaticamente ao trocar de domínio e não é salvo ao fechar o programa."
        )
        box.setIcon(QMessageBox.Icon.Question)
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        box.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        choice = box.exec()

        if choice == QMessageBox.StandardButton.Yes:
            if host:
                self._webgl_allowed_hosts.add(host)
            actual = self._apply_webgl_state(True)
            print(f"[SECURITY] WebGL ativado explicitamente em {display_host} (testAttribute={actual}).")
            self.show_toast(
                f"WebGL ativo para {display_host} (em memória).",
                event_key="webgl_enabled",
                level="warn",
                force=True,
                host=host or "local",
            )
            # Força recarregamento sem cache para o renderer reaplicar o atributo WebGL
            try:
                self.view.triggerPageAction(QWebEnginePage.WebAction.ReloadAndBypassCache)
            except Exception:
                self.view.reload()
        else:
            if host:
                self._webgl_allowed_hosts.discard(host)
            actual = self._apply_webgl_state(False)
            print(f"[SECURITY] WebGL recusado pelo usuario em {display_host} (testAttribute={actual}).")
            self.show_toast(
                f"WebGL mantido bloqueado em {display_host}.",
                event_key="webgl_denied",
                level="info",
                force=True,
                host=host or "local",
            )

    def _certificate_error(self, error):
        """Reject any certificate error; never bypass, and show a visible warning."""
        host = ""
        try:
            host = error.url().host() if hasattr(error, "url") else ""
        except Exception:
            host = ""
        target_host = (host or self._current_host or "site").lower()
        if not hasattr(self, "_cert_error_hosts"):
            self._cert_error_hosts = set()
        self._cert_error_hosts.add(target_host)
        try:
            self.security_indicator.setText("!  CERTIFICADO")
            self.security_indicator.setStyleSheet("color: #FF6B6B; background: transparent;")
            self.site_identity.setToolTip(
                "Erro de certificado: a conexao NAO e confiavel. A navegacao foi rejeitada."
                " · Clique para ver último aviso · Ctrl + setas move este indicador"
            )
            self.site_identity.adjustSize()
            self.position_chrome()
        except Exception:
            pass
        try:
            error.rejectCertificate()
        except Exception:
            pass
        print(f"[SECURITY] Erro de certificado rejeitado em {target_host}.")
        self.show_toast(
            f"Certificado inválido rejeitado em {target_host}.",
            event_key="cert_error",
            level="danger",
            host=target_host,
        )

    # ── Page cosmetics ───────────────────────────────────────────────────
    def _install_scrollbar_hiding(self):
        """Hide page scrollbars via CSS while keeping real scrolling."""
        script = QWebEngineScript()
        script.setName("frozen-cookies-hide-scrollbars")
        script.setSourceCode(SCROLLBAR_HIDE_JS)
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setRunsOnSubFrames(True)
        self.page.scripts().insert(script)

        video_script = QWebEngineScript()
        video_script.setName("frozen-cookies-unsupported-video")
        video_script.setSourceCode(UNSUPPORTED_VIDEO_JS)
        video_script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        video_script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        video_script.setRunsOnSubFrames(True)
        self.page.scripts().insert(video_script)

        media_script = QWebEngineScript()
        media_script.setName("frozen-cookies-media-capture")
        media_script.setSourceCode(ENGINE_MEDIA_CAPTURE_JS)
        media_script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        media_script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        media_script.setRunsOnSubFrames(True)
        self.page.scripts().insert(media_script)

        self._adblock_script = QWebEngineScript()
        self._adblock_script.setName("frozen-cookies-cosmetic-adblock")
        self._adblock_script.setSourceCode(AD_COSMETIC_CSS_JS)
        self._adblock_script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        self._adblock_script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        self._adblock_script.setRunsOnSubFrames(True)
        self.page.scripts().insert(self._adblock_script)

    def _sync_adblock_label(self):
        if not hasattr(self, "adblock_button") or not hasattr(self, "security"):
            return
        if self.security.adblock_enabled:
            n = self.security.blocked_requests_count
            suffix = f" ({n})" if n else ""
            self.adblock_button.setText(f"⛨  Bloqueador: ATIVO{suffix}")
        else:
            self.adblock_button.setText("⛨  Bloqueador: OFF")

    def toggle_adblock(self):
        if not hasattr(self, "security"):
            return
        self.security.adblock_enabled = not self.security.adblock_enabled
        enabled = self.security.adblock_enabled
        if hasattr(self, "_adblock_script"):
            scripts = self.page.scripts()
            if enabled and not scripts.contains(self._adblock_script):
                scripts.insert(self._adblock_script)
            elif not enabled and scripts.contains(self._adblock_script):
                scripts.remove(self._adblock_script)
        if enabled:
            self.page.runJavaScript(AD_COSMETIC_CSS_JS)
            self.show_toast("Bloqueador de anúncios ativado.", level="ok", force=True)
        else:
            self.page.runJavaScript(
                "var el = document.getElementById('fc-cosmetic-adblock'); if (el) el.remove();"
            )
            self.show_toast("Bloqueador de anúncios desativado.", level="warn", force=True)
        self._sync_adblock_label()

    # ── Cookie persistence ───────────────────────────────────────────────
    def get_manager(self):
        if self.manager is None and not self.cookie_error:
            try:
                self.manager = importlib.import_module("cookie_manager")
            except Exception as exc:
                self.cookie_error = True
                print(f"[FRIO] Persistência indisponível: {exc}")
        return self.manager

    def url_changed(self, url):
        host = url.host()
        norm_host = host.lower()
        prev_host = self._current_host
        host_changed = bool(norm_host) and (norm_host != prev_host)
        if host_changed and hasattr(self, "security"):
            self.security.clear_media_urls()
        if norm_host:
            self._current_host = norm_host
        scheme = url.scheme().lower()
        self.site_host_label.setText(host or "Nova guia")
        if not getattr(self, "_is_loading", False):
            self._apply_security_indicator(url)
        # WebGL per-domain (in-memory): auto-reset when switching to a different domain.
        if host_changed:
            should_allow = norm_host in self._webgl_allowed_hosts
            was_enabled = self._webgl_enabled
            actual = self._apply_webgl_state(should_allow)
            if was_enabled and not actual:
                print(f"[SECURITY] WebGL redefinido para BLOQUEADO ao trocar para {norm_host}.")
                self.show_toast(
                    f"WebGL bloqueado automaticamente em {norm_host}.",
                    event_key="webgl_auto_reset",
                    level="info",
                    host=norm_host,
                )
        self.position_chrome(animate_identity=True)
        if not host or host in self.loaded_domains:
            return
        self.loaded_domains.add(host)
        manager = self.get_manager()
        if manager is None:
            return
        if self.mode == "max_privacy":
            return
        for item in manager.carregar_cookie_frio(host) or []:
            if not isinstance(item, dict) or "raw" not in item:
                continue
            for cookie in QNetworkCookie.parseCookies(item["raw"].encode("utf-8")):
                domain = cookie.domain().lstrip(".")
                if not domain or host == domain or host.endswith("." + domain):
                    self.profile.cookieStore().setCookie(cookie, url)

    def _apply_security_indicator(self, url):
        """Atualiza o selo HTTP(S) / CERTIFICADO preservando erros TLS."""
        scheme = url.scheme().lower()
        norm_host = url.host().lower()
        cert_hosts = getattr(self, "_cert_error_hosts", set())
        if scheme == "https" and norm_host in cert_hosts:
            self.security_indicator.setText("!  CERTIFICADO")
            self.security_indicator.setStyleSheet("color: #FF6B6B; background: transparent;")
            self.site_identity.setToolTip(
                "Erro de certificado: a conexao NAO e confiavel. A navegacao foi rejeitada."
                " · Clique para ver último aviso · Ctrl + setas move este indicador"
            )
        elif scheme == "https":
            self.security_indicator.setText("●  HTTPS")
            self.security_indicator.setStyleSheet("color: #7FE0AA; background: transparent;")
            self.site_identity.setToolTip("Conexao HTTPS. Isso protege o transporte, mas nao garante que o site seja legítimo. · Clique para ver último aviso · Ctrl + setas move este indicador")
        elif scheme == "http":
            self.security_indicator.setText("!  HTTP")
            self.security_indicator.setStyleSheet("color: #FFB454; background: transparent;")
            self.site_identity.setToolTip("Conexao sem HTTPS: dados podem ser observados ou alterados na rede. · Clique para ver último aviso · Ctrl + setas move este indicador")
        else:
            label = scheme.upper() if scheme else "LOCAL"
            self.security_indicator.setText(f"●  {label}")
            self.security_indicator.setStyleSheet("color: #C4D0DB; background: transparent;")
            self.site_identity.setToolTip("Esquema de pagina: " + (scheme or "local") + " · Clique para ver último aviso · Ctrl + setas move este indicador")

    def _tick_load_pulse(self):
        if not getattr(self, "_is_loading", False):
            self._load_pulse_timer.stop()
            return
        url = self.view.url()
        if url.scheme().lower() == "https" and url.host().lower() in getattr(self, "_cert_error_hosts", set()):
            self._apply_security_indicator(url)
            return
        self._load_pulse_on = not self._load_pulse_on
        dot = "●" if self._load_pulse_on else "○"
        color = "#38BDF8" if self._load_pulse_on else "#1E6FA8"
        pct = self._load_progress
        label = f"{dot}  {pct}%" if 0 < pct < 100 else f"{dot}  CARREGANDO"
        self.security_indicator.setText(label)
        self.security_indicator.setStyleSheet(f"color: {color}; background: transparent;")

    def _on_load_started(self):
        self._is_loading = True
        self._load_progress = 0
        self._load_pulse_on = False
        self._tick_load_pulse()
        self._load_pulse_timer.start()

    def _on_load_progress(self, progress: int):
        if not getattr(self, "_is_loading", False):
            return
        self._load_progress = max(0, min(100, int(progress)))
        url = self.view.url()
        if url.scheme().lower() == "https" and url.host().lower() in getattr(self, "_cert_error_hosts", set()):
            return
        dot = "●" if self._load_pulse_on else "○"
        color = "#38BDF8" if self._load_pulse_on else "#1E6FA8"
        label = f"{dot}  {self._load_progress}%" if 0 < self._load_progress < 100 else f"{dot}  CARREGANDO"
        self.security_indicator.setText(label)
        self.security_indicator.setStyleSheet(f"color: {color}; background: transparent;")

    def _on_load_finished(self, _ok: bool):
        self._is_loading = False
        self._load_progress = 100
        self._load_pulse_timer.stop()
        self._apply_security_indicator(self.view.url())
        self.position_chrome(animate_identity=True)

    @staticmethod
    def cookie_key(cookie):
        return (cookie.domain(), cookie.path(), bytes(cookie.name()))

    def cookie_added(self, cookie):
        # Keep the in-memory mirror current instead of discovering cookies only
        # at shutdown. Strict privacy deletes received cookies immediately.
        if self.mode == "max_privacy":
            self.profile.cookieStore().deleteCookie(cookie)
            return
        self.cookies[self.cookie_key(cookie)] = QNetworkCookie(cookie)

    def cookie_removed(self, cookie):
        self.cookies.pop(self.cookie_key(cookie), None)

    def closeEvent(self, event):
        if hasattr(self, "stream_proxy"):
            self.stream_proxy.stop()
        QApplication.instance().removeEventFilter(self)
        self._stop_identity_anim()
        self._stop_sandwich_anim()
        self.panel_effect.setOpacity(1.0)
        self.panel.hide()
        manager = self.get_manager()
        if manager is not None and self.mode != "max_privacy" and self.mode is not None:
            config = manager.carregar_config()
            for host in self.loaded_domains:
                interacted = host in self.interacted
                # The active menu profile is global for this browser session.
                # Fall back to the domain category only if no menu choice exists.
                category = self.mode or manager.dominio_em_categoria(host, config)
                policy = config.get("categories", {}).get(category, {})
                if not policy.get("auto_save_frozen", False):
                    continue
                if policy.get("interaction_required", False) and not interacted:
                    continue
                records = []
                for cookie in self.cookies.values():
                    domain = cookie.domain().lstrip(".")
                    if host == domain or host.endswith("." + domain):
                        raw = bytes(cookie.toRawForm(QNetworkCookie.RawForm.Full)).decode("utf-8", errors="replace")
                        records.append({"raw": raw})
                manager.salvar_cookie_frio(host, records, force=True)
        event.accept()


# ── Public entry‑point ───────────────────────────────────────────────────
def start_browser(url="https://duckduckgo.com"):
    import ctypes
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("FrozenCookies.Browser")
    except Exception:
        pass
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("Frozen Cookies")
    try:
        import app_paths
        ico = app_paths.resource_dir() / "frozen_cookies.ico"
        if not ico.is_file():
            ico = Path(__file__).resolve().parent / "frozen_cookies.ico"
        if ico.is_file():
            icon = QIcon(str(ico))
            app.setWindowIcon(icon)
    except Exception:
        icon = None
    window = BrowserWindow(url)
    if icon is not None:
        window.setWindowIcon(icon)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(start_browser())