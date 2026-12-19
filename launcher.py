#!/usr/bin/env python3
"""Frozen Cookies — Launcher (Instalação, Integridade e Iniciação).

Interface minimalista em dark mode (inspirada em Zen/Arc) usando apenas stdlib + Tkinter,
garantindo execução mesmo antes da instalação de PySide6, cryptography ou PyInstaller.

Uso:
    python launcher.py           # abre a interface gráfica
    python launcher.py --check   # imprime relatório JSON de integridade no stdout
"""
from __future__ import annotations

import ast
import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, scrolledtext

ROOT = Path(__file__).resolve().parent
APP_TITLE = "Frozen Cookies"
APP_VERSION = "0.1.0"
DEFAULT_URL = "https://duckduckgo.com"

REQUIRED_MODULES = (
    "core.py",
    "app_paths.py",
    "key_manager.py",
    "cookie_manager.py",
    "security_manager.py",
    "native_browser.py",
    "migrate_to_user_data.py",
    "build_windows.py",
)
REQUIRED_DEPS = ("cryptography", "PySide6", "PyInstaller", "yt_dlp")
EXE_PATH = ROOT / "dist" / "FrozenCookies" / "FrozenCookies.exe"
CODECS_CONFIG_PATH = ROOT / "launcher_codecs.json"

# Paleta dark matte / frosted accent (baixo contraste agressivo, hierarquia limpa)
COLORS = {
    "bg": "#0d1117",
    "sidebar": "#11161e",
    "card": "#161b22",
    "card_hover": "#1c222b",
    "border": "#262c36",
    "text": "#e6edf3",
    "muted": "#8b949e",
    "accent": "#58a6ff",
    "accent_hover": "#79c0ff",
    "accent_text": "#09111a",
    "ok": "#3fb950",
    "warn": "#d29922",
    "err": "#f85149",
    "log_bg": "#0a0e13",
}


def run_integrity_checks() -> dict:
    """Executa checagens reais de arquivos, sintaxe, legados, deps e build."""
    items: list[dict] = []

    # 1. Módulos Python e sintaxe
    bad_syntax = []
    missing_mods = []
    for name in REQUIRED_MODULES:
        path = ROOT / name
        if not path.is_file():
            missing_mods.append(name)
            continue
        try:
            ast.parse(path.read_text(encoding="utf-8", errors="replace"), filename=name)
        except SyntaxError as exc:
            bad_syntax.append(f"{name}:L{exc.lineno}")
    if not missing_mods and not bad_syntax:
        items.append({
            "key": "modules",
            "title": "Módulos principais",
            "status": "ok",
            "detail": f"{len(REQUIRED_MODULES)}/{len(REQUIRED_MODULES)} presentes e com sintaxe válida",
        })
    else:
        detail = []
        if missing_mods:
            detail.append("ausentes: " + ", ".join(missing_mods))
        if bad_syntax:
            detail.append("sintaxe: " + ", ".join(bad_syntax))
        items.append({
            "key": "modules",
            "title": "Módulos principais",
            "status": "err",
            "detail": "; ".join(detail),
        })

    # 2. Configuração categorias.json
    cfg_path = ROOT / "categorias.json"
    if cfg_path.is_file():
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
            cats = len(cfg.get("categories", {}))
            items.append({
                "key": "config",
                "title": "Configuração (categorias.json)",
                "status": "ok",
                "detail": f"JSON válido ({cats} categorias)",
            })
        except Exception as exc:
            items.append({
                "key": "config",
                "title": "Configuração (categorias.json)",
                "status": "err",
                "detail": f"JSON inválido: {exc}",
            })
    else:
        items.append({
            "key": "config",
            "title": "Configuração (categorias.json)",
            "status": "warn",
            "detail": "Ausente (será recriado no primeiro uso)",
        })

    # 3. Artefatos legados descontinuados (*.enc e salt.bin)
    legacy = []
    if (ROOT / "salt.bin").is_file():
        legacy.append("salt.bin")
    frozen = ROOT / "frozen_cookies"
    if frozen.is_dir():
        legacy.extend(f"frozen_cookies/{p.name}" for p in sorted(frozen.glob("*.enc")))
    if not legacy:
        items.append({
            "key": "legacy",
            "title": "Higiene de legados",
            "status": "ok",
            "detail": "Nenhum resíduo salt.bin ou *.enc encontrado",
        })
    else:
        items.append({
            "key": "legacy",
            "title": "Higiene de legados",
            "status": "warn",
            "detail": f"{len(legacy)} arquivo(s) legado(s): {', '.join(legacy[:3])}",
        })

    # 4. Dependências Python
    dep_status = {d: bool(importlib.util.find_spec(d)) for d in REQUIRED_DEPS}
    missing_deps = [d for d, ok in dep_status.items() if not ok]
    if not missing_deps:
        items.append({
            "key": "deps",
            "title": "Dependências Python",
            "status": "ok",
            "detail": "cryptography, PySide6, PyInstaller e yt-dlp disponíveis",
        })
    else:
        items.append({
            "key": "deps",
            "title": "Dependências Python",
            "status": "warn",
            "detail": "Faltando neste Python: " + ", ".join(missing_deps),
        })

    # 5. Executável compilado
    if EXE_PATH.is_file():
        size_mb = EXE_PATH.stat().st_size / (1024 * 1024)
        items.append({
            "key": "exe",
            "title": "Build portátil (Windows)",
            "status": "ok",
            "detail": f"FrozenCookies.exe pronto ({size_mb:.1f} MB)",
        })
    else:
        items.append({
            "key": "exe",
            "title": "Build portátil (Windows)",
            "status": "warn",
            "detail": "dist/FrozenCookies/FrozenCookies.exe não encontrado",
        })

    # 6. Banco de versões SQLite
    db_path = ROOT / "version_db" / "versions.db"
    latest_tag = None
    if db_path.is_file():
        try:
            conn = sqlite3.connect(str(db_path))
            row = conn.execute("SELECT tag, summary FROM versions ORDER BY id DESC LIMIT 1").fetchone()
            conn.close()
            if row:
                latest_tag = row[0]
        except sqlite3.Error:
            pass

    codecs_cfg = load_codecs_config()
    return {
        "python": sys.executable,
        "latest_tag": latest_tag,
        "deps": dep_status,
        "legacy_files": legacy,
        "exe_exists": EXE_PATH.is_file(),
        "codecs_config_enabled": codecs_cfg["enabled"],
        "media_tools": detect_media_tools(),
        "items": items,
    }


def default_codecs_config() -> dict:
    return {
        "enabled": False,
        "codecs_dir": "",
        "external_player": "",
        "chromium_flags": "",
    }


def load_codecs_config() -> dict:
    cfg = default_codecs_config()
    if CODECS_CONFIG_PATH.is_file():
        try:
            raw = json.loads(CODECS_CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg["enabled"] = bool(raw.get("enabled", False))
                cfg["codecs_dir"] = str(raw.get("codecs_dir", "") or "").strip()
                cfg["external_player"] = str(raw.get("external_player", "") or "").strip()
                cfg["chromium_flags"] = str(raw.get("chromium_flags", "") or "").strip()
        except Exception:
            pass
    return cfg


def save_codecs_config(cfg: dict) -> None:
    payload = {
        "enabled": bool(cfg.get("enabled", False)),
        "codecs_dir": str(cfg.get("codecs_dir", "") or "").strip(),
        "external_player": str(cfg.get("external_player", "") or "").strip(),
        "chromium_flags": str(cfg.get("chromium_flags", "") or "").strip(),
    }
    CODECS_CONFIG_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def clear_codecs_config() -> bool:
    if CODECS_CONFIG_PATH.is_file():
        CODECS_CONFIG_PATH.unlink()
        return True
    return False


def detect_media_tools(extra_player: str = "") -> dict[str, str | None]:
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    home = os.environ.get("USERPROFILE", "")
    fallback_paths = {
        "ffmpeg": [
            Path(home) / "scoop" / "shims" / "ffmpeg.exe",
        ],
        "mpv": [
            Path(pf) / "mpv" / "mpv.exe",
            Path(home) / "scoop" / "shims" / "mpv.exe",
        ],
        "vlc": [
            Path(pf) / "VideoLAN" / "VLC" / "vlc.exe",
            Path(pf86) / "VideoLAN" / "VLC" / "vlc.exe",
            Path(home) / "scoop" / "shims" / "vlc.exe",
        ],
    }
    extra = Path(extra_player.strip()) if extra_player.strip() else None
    result: dict[str, str | None] = {}
    for name in ("ffmpeg", "mpv", "vlc"):
        found = shutil.which(name)
        if not found:
            for cand in fallback_paths.get(name, []):
                if cand.is_file():
                    found = str(cand)
                    break
        if not found and extra and extra.is_file() and extra.stem.lower() == name:
            found = str(extra)
        result[name] = found
    ytdlp_bin = shutil.which("yt-dlp")
    if ytdlp_bin:
        result["yt-dlp"] = ytdlp_bin
    elif importlib.util.find_spec("yt_dlp"):
        result["yt-dlp"] = "módulo Python (yt_dlp)"
    else:
        result["yt-dlp"] = None
    return result


def build_launch_env(cfg: dict) -> dict | None:
    """Retorna env customizado apenas quando a config opcional de codecs está ativa."""
    if not cfg.get("enabled"):
        return None
    codecs_dir = str(cfg.get("codecs_dir", "") or "").strip()
    chromium_flags = str(cfg.get("chromium_flags", "") or "").strip()
    if not codecs_dir and not chromium_flags:
        return None
    env = os.environ.copy()
    if codecs_dir and Path(codecs_dir).is_dir():
        current_path = env.get("PATH", "")
        env["PATH"] = f"{codecs_dir}{os.pathsep}{current_path}" if current_path else codecs_dir
    if chromium_flags:
        current_flags = env.get("QTWEBENGINE_CHROMIUM_FLAGS", "").strip()
        env["QTWEBENGINE_CHROMIUM_FLAGS"] = f"{current_flags} {chromium_flags}".strip()
    return env


def cleanup_legacy_artifacts() -> list[str]:
    """Remove salt.bin e frozen_cookies/*.enc sem depender de pacotes externos."""
    removed = []
    salt = ROOT / "salt.bin"
    if salt.is_file():
        salt.unlink()
        removed.append("salt.bin")
    frozen = ROOT / "frozen_cookies"
    if frozen.is_dir():
        for enc in sorted(frozen.glob("*.enc")):
            if enc.is_file():
                enc.unlink()
                removed.append(f"frozen_cookies/{enc.name}")
    return removed


class HoverButton(tk.Button):
    def __init__(self, master, bg_normal, bg_hover, fg, **kwargs):
        self._bg_normal = bg_normal
        self._bg_hover = bg_hover
        super().__init__(
            master,
            bg=bg_normal,
            fg=fg,
            activebackground=bg_hover,
            activeforeground=fg,
            relief="flat",
            bd=0,
            cursor="hand2",
            highlightthickness=0,
            **kwargs,
        )
        self.bind("<Enter>", lambda _e: self.configure(bg=self._bg_hover))
        self.bind("<Leave>", lambda _e: self.configure(bg=self._bg_normal))


class FrozenLauncher(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP_TITLE} — Launcher")
        self.geometry("820x560")
        self.minsize(740, 500)
        self.configure(bg=COLORS["bg"])
        ico = ROOT / "frozen_cookies.ico"
        if ico.is_file():
            try:
                import ctypes
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("FrozenCookies.Launcher")
            except Exception:
                pass
            try:
                self.iconbitmap(default=str(ico))
            except Exception:
                pass

        self.report: dict = {}
        self.active_page = "home"
        self.busy = False
        self.clean_on_launch = tk.BooleanVar(value=True)
        self.url_var = tk.StringVar(value=DEFAULT_URL)
        codecs_cfg = load_codecs_config()
        self.codecs_enabled = tk.BooleanVar(value=codecs_cfg["enabled"])
        self.codecs_dir_var = tk.StringVar(value=codecs_cfg["codecs_dir"])
        self.external_player_var = tk.StringVar(value=codecs_cfg["external_player"])
        self.chromium_flags_var = tk.StringVar(value=codecs_cfg["chromium_flags"])

        self._build_layout()
        self.refresh_status()

    def _build_layout(self):
        # Sidebar compacta (padrão Zen/Arc)
        self.sidebar = tk.Frame(self, bg=COLORS["sidebar"], width=210)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        brand = tk.Frame(self.sidebar, bg=COLORS["sidebar"])
        brand.pack(fill="x", padx=20, pady=(26, 22))
        tk.Label(
            brand, text="◆  Frozen Cookies", bg=COLORS["sidebar"], fg=COLORS["text"],
            font=("Segoe UI", 12, "bold"), anchor="w",
        ).pack(fill="x")
        tk.Label(
            brand, text=f"Launcher v{APP_VERSION} · Privacidade local",
            bg=COLORS["sidebar"], fg=COLORS["muted"],
            font=("Segoe UI", 9), anchor="w",
        ).pack(fill="x", pady=(4, 0))

        self.nav_buttons: dict[str, HoverButton] = {}
        for key, label in (
            ("home", "●  Iniciar"),
            ("integrity", "✓  Integridade"),
            ("codecs", "▸  Codecs (opcional)"),
            ("install", "↓  Instalação & Build"),
        ):
            btn = HoverButton(
                self.sidebar,
                bg_normal=COLORS["sidebar"],
                bg_hover=COLORS["card_hover"],
                fg=COLORS["text"],
                text=label,
                font=("Segoe UI", 10),
                anchor="w",
                padx=18,
                pady=10,
                command=lambda k=key: self.show_page(k),
            )
            btn.pack(fill="x", padx=10, pady=2)
            self.nav_buttons[key] = btn

        # Rodapé da sidebar: resumo rápido
        self.sidebar_summary = tk.Label(
            self.sidebar, text="Verificando...", bg=COLORS["sidebar"], fg=COLORS["muted"],
            font=("Segoe UI", 9), justify="left", anchor="sw",
        )
        self.sidebar_summary.pack(side="bottom", fill="x", padx=20, pady=20)

        # Separador sutil de 1px
        tk.Frame(self, bg=COLORS["border"], width=1).pack(side="left", fill="y")

        # Área principal
        self.content = tk.Frame(self, bg=COLORS["bg"])
        self.content.pack(side="left", fill="both", expand=True)

        self.pages: dict[str, tk.Frame] = {}
        self._build_home_page()
        self._build_integrity_page()
        self._build_codecs_page()
        self._build_install_page()
        self.show_page("home")

    def _build_home_page(self):
        frame = tk.Frame(self.content, bg=COLORS["bg"])
        self.pages["home"] = frame

        tk.Label(
            frame, text="Pronto para navegar", bg=COLORS["bg"], fg=COLORS["text"],
            font=("Segoe UI", 22, "bold"), anchor="w",
        ).pack(fill="x", padx=32, pady=(32, 6))
        tk.Label(
            frame, text="Inicie o navegador em modo privado, verifique a integridade e mantenha resíduos legados fora do disco.",
            bg=COLORS["bg"], fg=COLORS["muted"], font=("Segoe UI", 10), anchor="w", wraplength=520, justify="left",
        ).pack(fill="x", padx=32, pady=(0, 24))

        # Card principal (glass-inspired matte surface)
        card = tk.Frame(frame, bg=COLORS["card"], highlightbackground=COLORS["border"], highlightthickness=1)
        card.pack(fill="x", padx=32, pady=(0, 18))

        tk.Label(
            card, text="URL inicial", bg=COLORS["card"], fg=COLORS["muted"],
            font=("Segoe UI", 9, "bold"), anchor="w",
        ).pack(fill="x", padx=20, pady=(18, 6))

        entry = tk.Entry(
            card, textvariable=self.url_var, bg=COLORS["log_bg"], fg=COLORS["text"],
            insertbackground=COLORS["accent"], relief="flat", font=("Segoe UI", 10),
            highlightbackground=COLORS["border"], highlightthickness=1,
        )
        entry.pack(fill="x", padx=20, ipady=8)

        chk = tk.Checkbutton(
            card, text="Limpar artefatos legados (salt.bin e *.enc) antes de iniciar",
            variable=self.clean_on_launch, bg=COLORS["card"], fg=COLORS["muted"],
            selectcolor=COLORS["log_bg"], activebackground=COLORS["card"],
            activeforeground=COLORS["text"], font=("Segoe UI", 9), anchor="w",
        )
        chk.pack(fill="x", padx=18, pady=(14, 16))

        actions = tk.Frame(frame, bg=COLORS["bg"])
        actions.pack(fill="x", padx=32, pady=(4, 18))

        HoverButton(
            actions, bg_normal=COLORS["accent"], bg_hover=COLORS["accent_hover"], fg=COLORS["accent_text"],
            text="Iniciar Frozen Cookies", font=("Segoe UI", 11, "bold"), padx=24, pady=12,
            command=self.launch_browser,
        ).pack(side="left")

        HoverButton(
            actions, bg_normal=COLORS["card"], bg_hover=COLORS["card_hover"], fg=COLORS["text"],
            text="Testes offline", font=("Segoe UI", 10), padx=18, pady=12,
            command=lambda: self._run_command_async([sys.executable, str(ROOT / "tests" / "run_offline_checks.py")], "Testes offline"),
        ).pack(side="left", padx=(12, 0))

        self.home_pills = tk.Frame(frame, bg=COLORS["bg"])
        self.home_pills.pack(fill="x", padx=32, pady=(8, 12))

        self.status_banner = tk.Label(
            frame, text="", bg=COLORS["bg"], fg=COLORS["muted"],
            font=("Segoe UI", 9), anchor="w", wraplength=520, justify="left",
        )
        self.status_banner.pack(fill="x", padx=32, pady=(6, 0))

    def _build_integrity_page(self):
        frame = tk.Frame(self.content, bg=COLORS["bg"])
        self.pages["integrity"] = frame

        header = tk.Frame(frame, bg=COLORS["bg"])
        header.pack(fill="x", padx=32, pady=(28, 14))
        tk.Label(
            header, text="Integridade do sistema", bg=COLORS["bg"], fg=COLORS["text"],
            font=("Segoe UI", 18, "bold"), anchor="w",
        ).pack(side="left")
        HoverButton(
            header, bg_normal=COLORS["card"], bg_hover=COLORS["card_hover"], fg=COLORS["text"],
            text="Reverificar", font=("Segoe UI", 9), padx=14, pady=7,
            command=self.refresh_status,
        ).pack(side="right")
        HoverButton(
            header, bg_normal=COLORS["card"], bg_hover=COLORS["card_hover"], fg=COLORS["warn"],
            text="Limpar legados", font=("Segoe UI", 9), padx=14, pady=7,
            command=self.do_cleanup_legacy,
        ).pack(side="right", padx=(0, 8))

        self.integrity_list = tk.Frame(frame, bg=COLORS["bg"])
        self.integrity_list.pack(fill="both", expand=True, padx=32, pady=(0, 20))

    def _build_codecs_page(self):
        frame = tk.Frame(self.content, bg=COLORS["bg"])
        self.pages["codecs"] = frame

        tk.Label(
            frame, text="Codecs de vídeo (opcional)", bg=COLORS["bg"], fg=COLORS["text"],
            font=("Segoe UI", 18, "bold"), anchor="w",
        ).pack(fill="x", padx=32, pady=(26, 4))
        tk.Label(
            frame,
            text=(
                "PySide6/QtWebEngine do PyPI vem sem codecs proprietários (H.264/MP4, AAC, Widevine) — "
                "apenas formatos abertos (VP9, AV1, WebM, Opus). Por padrão nada é alterado."
            ),
            bg=COLORS["bg"], fg=COLORS["muted"], font=("Segoe UI", 9),
            anchor="w", wraplength=540, justify="left",
        ).pack(fill="x", padx=32, pady=(0, 12))

        # Card: ferramentas de mídia detectadas no sistema
        det_card = tk.Frame(frame, bg=COLORS["card"], highlightbackground=COLORS["border"], highlightthickness=1)
        det_card.pack(fill="x", padx=32, pady=(0, 10))
        det_top = tk.Frame(det_card, bg=COLORS["card"])
        det_top.pack(fill="x", padx=16, pady=(10, 4))
        tk.Label(
            det_top, text="Ferramentas detectadas", bg=COLORS["card"], fg=COLORS["text"],
            font=("Segoe UI", 9, "bold"), anchor="w",
        ).pack(side="left")
        HoverButton(
            det_top, bg_normal=COLORS["log_bg"], bg_hover=COLORS["card_hover"], fg=COLORS["muted"],
            text="Redetectar", font=("Segoe UI", 8), padx=10, pady=3,
            command=self._refresh_codecs_detected,
        ).pack(side="right")
        self.codecs_detected_label = tk.Label(
            det_card, text="Verificando...", bg=COLORS["card"], fg=COLORS["muted"],
            font=("Consolas", 8), anchor="w", justify="left", wraplength=500,
        )
        self.codecs_detected_label.pack(fill="x", padx=16, pady=(0, 10))

        # Card: config opcional local (launcher_codecs.json)
        card = tk.Frame(frame, bg=COLORS["card"], highlightbackground=COLORS["border"], highlightthickness=1)
        card.pack(fill="x", padx=32, pady=(0, 12))

        tk.Checkbutton(
            card, text="Ativar configuração opcional ao iniciar pelo launcher",
            variable=self.codecs_enabled, bg=COLORS["card"], fg=COLORS["text"],
            selectcolor=COLORS["log_bg"], activebackground=COLORS["card"],
            activeforeground=COLORS["text"], font=("Segoe UI", 9, "bold"), anchor="w",
        ).pack(fill="x", padx=14, pady=(10, 8))

        def _add_path_row(label_text: str, var: tk.StringVar, browse_cmd):
            tk.Label(
                card, text=label_text, bg=COLORS["card"], fg=COLORS["muted"],
                font=("Segoe UI", 8), anchor="w",
            ).pack(fill="x", padx=16, pady=(2, 2))
            row = tk.Frame(card, bg=COLORS["card"])
            row.pack(fill="x", padx=16, pady=(0, 6))
            tk.Entry(
                row, textvariable=var, bg=COLORS["log_bg"], fg=COLORS["text"],
                insertbackground=COLORS["accent"], relief="flat", font=("Segoe UI", 9),
                highlightbackground=COLORS["border"], highlightthickness=1,
            ).pack(side="left", fill="x", expand=True, ipady=4)
            HoverButton(
                row, bg_normal=COLORS["log_bg"], bg_hover=COLORS["card_hover"], fg=COLORS["text"],
                text="Procurar…", font=("Segoe UI", 8), padx=10, pady=4,
                command=browse_cmd,
            ).pack(side="left", padx=(8, 0))

        _add_path_row(
            "Pasta de codecs / FFmpeg (opcional — adicionada ao PATH só nesta execução):",
            self.codecs_dir_var,
            self._pick_codecs_dir,
        )
        _add_path_row(
            "Player externo opcional (ex.: mpv.exe ou vlc.exe, para abrir URLs H.264/AAC):",
            self.external_player_var,
            self._pick_external_player,
        )

        tk.Label(
            card, text="Flags extras do Chromium (QTWEBENGINE_CHROMIUM_FLAGS, opcional):",
            bg=COLORS["card"], fg=COLORS["muted"], font=("Segoe UI", 8), anchor="w",
        ).pack(fill="x", padx=16, pady=(2, 2))
        tk.Entry(
            card, textvariable=self.chromium_flags_var, bg=COLORS["log_bg"], fg=COLORS["text"],
            insertbackground=COLORS["accent"], relief="flat", font=("Consolas", 9),
            highlightbackground=COLORS["border"], highlightthickness=1,
        ).pack(fill="x", padx=16, pady=(0, 12), ipady=4)

        actions = tk.Frame(frame, bg=COLORS["bg"])
        actions.pack(fill="x", padx=32, pady=(0, 8))
        HoverButton(
            actions, bg_normal=COLORS["accent"], bg_hover=COLORS["accent_hover"], fg=COLORS["accent_text"],
            text="Salvar config", font=("Segoe UI", 9, "bold"), padx=16, pady=8,
            command=self._save_codecs,
        ).pack(side="left")
        HoverButton(
            actions, bg_normal=COLORS["card"], bg_hover=COLORS["card_hover"], fg=COLORS["text"],
            text="Abrir URL no player", font=("Segoe UI", 9), padx=14, pady=8,
            command=self._open_in_external_player,
        ).pack(side="left", padx=(8, 0))
        HoverButton(
            actions, bg_normal=COLORS["card"], bg_hover=COLORS["card_hover"], fg=COLORS["warn"],
            text="Restaurar padrão", font=("Segoe UI", 9), padx=14, pady=8,
            command=self._reset_codecs,
        ).pack(side="left", padx=(8, 0))

        self.codecs_status = tk.Label(
            frame, text="", bg=COLORS["bg"], fg=COLORS["muted"],
            font=("Segoe UI", 9), anchor="w", wraplength=540, justify="left",
        )
        self.codecs_status.pack(fill="x", padx=32, pady=(2, 0))
        self._refresh_codecs_detected()

    def _refresh_codecs_detected(self):
        tools = detect_media_tools(self.external_player_var.get())
        parts = [f"{name}: {'OK (' + path + ')' if path else 'não encontrado'}" for name, path in tools.items()]
        self.codecs_detected_label.configure(text="\n".join(parts))
        if hasattr(self, "codecs_status"):
            found_count = sum(1 for v in tools.values() if v)
            self.codecs_status.configure(
                text=f"Detecção atualizada ({found_count}/{len(tools)} encontrada(s)).",
                fg=COLORS["ok"] if found_count else COLORS["muted"],
            )

    def _pick_codecs_dir(self):
        chosen = filedialog.askdirectory(title="Selecionar pasta de codecs / FFmpeg")
        if chosen:
            self.codecs_dir_var.set(chosen)

    def _pick_external_player(self):
        chosen = filedialog.askopenfilename(
            title="Selecionar player externo (ex.: mpv.exe, vlc.exe)",
            filetypes=[("Executáveis", "*.exe"), ("Todos os arquivos", "*.*")],
        )
        if chosen:
            self.external_player_var.set(chosen)

    def _save_codecs(self):
        cfg = {
            "enabled": self.codecs_enabled.get(),
            "codecs_dir": self.codecs_dir_var.get().strip(),
            "external_player": self.external_player_var.get().strip(),
            "chromium_flags": self.chromium_flags_var.get().strip(),
        }
        save_codecs_config(cfg)
        estado = "ativada" if cfg["enabled"] else "salva (desativada)"
        self.codecs_status.configure(
            text=f"Configuração {estado} em {CODECS_CONFIG_PATH.name}.",
            fg=COLORS["ok"] if cfg["enabled"] else COLORS["muted"],
        )
        self._log(f"[CODECS] Config {estado}.")
        self.refresh_status()

    def _reset_codecs(self):
        removed = clear_codecs_config()
        defaults = default_codecs_config()
        self.codecs_enabled.set(defaults["enabled"])
        self.codecs_dir_var.set(defaults["codecs_dir"])
        self.external_player_var.set(defaults["external_player"])
        self.chromium_flags_var.set(defaults["chromium_flags"])
        msg = "Padrão restaurado (launcher_codecs.json removido)." if removed else "Já está no padrão (sem config extra)."
        self.codecs_status.configure(text=msg, fg=COLORS["muted"])
        self._log(f"[CODECS] {msg}")
        self.refresh_status()

    def _open_in_external_player(self):
        player = self.external_player_var.get().strip()
        url = self.url_var.get().strip() or DEFAULT_URL
        if not player or not Path(player).is_file():
            self.codecs_status.configure(
                text="Configure um executável válido de player externo (ex.: mpv.exe ou vlc.exe) antes.",
                fg=COLORS["warn"],
            )
            return
        try:
            subprocess.Popen([player, url], cwd=str(ROOT))
            self.codecs_status.configure(text=f"Aberto no player externo → {url}", fg=COLORS["ok"])
            self._log(f"[CODECS] Player externo: {player} {url}")
        except Exception as exc:
            self.codecs_status.configure(text=f"Falha ao abrir player: {exc}", fg=COLORS["err"])

    def _build_install_page(self):
        frame = tk.Frame(self.content, bg=COLORS["bg"])
        self.pages["install"] = frame

        tk.Label(
            frame, text="Instalação & Build", bg=COLORS["bg"], fg=COLORS["text"],
            font=("Segoe UI", 18, "bold"), anchor="w",
        ).pack(fill="x", padx=32, pady=(28, 4))
        tk.Label(
            frame, text=f"Python ativo: {sys.executable}", bg=COLORS["bg"], fg=COLORS["muted"],
            font=("Consolas", 8), anchor="w",
        ).pack(fill="x", padx=32, pady=(0, 14))

        row = tk.Frame(frame, bg=COLORS["bg"])
        row.pack(fill="x", padx=32, pady=(0, 14))

        for label, cmd in (
            ("Instalar dependências", [sys.executable, "-m", "pip", "install", "cryptography", "PySide6", "PyInstaller", "yt-dlp"]),
            ("Compilar executável", [sys.executable, str(ROOT / "build_windows.py")]),
            ("Rodar selftest", [sys.executable, str(ROOT / "core.py"), "--selftest"]),
        ):
            HoverButton(
                row, bg_normal=COLORS["card"], bg_hover=COLORS["card_hover"], fg=COLORS["text"],
                text=label, font=("Segoe UI", 9), padx=14, pady=9,
                command=lambda c=cmd, l=label: self._run_command_async(c, l),
            ).pack(side="left", padx=(0, 8))

        self.log_box = scrolledtext.ScrolledText(
            frame, bg=COLORS["log_bg"], fg=COLORS["text"], font=("Consolas", 9),
            relief="flat", highlightbackground=COLORS["border"], highlightthickness=1,
            state="disabled", wrap="word",
        )
        self.log_box.pack(fill="both", expand=True, padx=32, pady=(0, 24))

    def show_page(self, key: str):
        self.active_page = key
        for k, page in self.pages.items():
            page.pack_forget()
            btn = self.nav_buttons[k]
            if k == key:
                btn._bg_normal = COLORS["card"]
                btn.configure(bg=COLORS["card"], fg=COLORS["accent"])
            else:
                btn._bg_normal = COLORS["sidebar"]
                btn.configure(bg=COLORS["sidebar"], fg=COLORS["text"])
        self.pages[key].pack(fill="both", expand=True)

    def _log(self, text: str):
        def _append():
            self.log_box.configure(state="normal")
            self.log_box.insert("end", text + "\n")
            self.log_box.see("end")
            self.log_box.configure(state="disabled")
        self.after(0, _append)

    def refresh_status(self):
        self.report = run_integrity_checks()
        items = self.report["items"]
        ok_count = sum(1 for i in items if i["status"] == "ok")
        tag = self.report.get("latest_tag") or "—"
        self.sidebar_summary.configure(text=f"Integridade: {ok_count}/{len(items)} OK\nSnapshot: {tag}")

        # Atualizar pills da Home
        for child in self.home_pills.winfo_children():
            child.destroy()
        for item in items:
            color = COLORS[item["status"]]
            pill = tk.Frame(
                self.home_pills, bg=COLORS["card"],
                highlightbackground=COLORS["border"], highlightthickness=1,
            )
            pill.pack(side="left", padx=(0, 8), pady=(0, 8))
            tk.Label(
                pill, text=f"● {item['title']}", bg=COLORS["card"], fg=color,
                font=("Segoe UI", 8, "bold"), padx=10, pady=5,
            ).pack()

        # Atualizar cards da aba Integridade
        for child in self.integrity_list.winfo_children():
            child.destroy()
        badge_text = {"ok": "OK", "warn": "ATENÇÃO", "err": "ERRO"}
        for item in items:
            color = COLORS[item["status"]]
            card = tk.Frame(
                self.integrity_list, bg=COLORS["card"],
                highlightbackground=COLORS["border"], highlightthickness=1,
            )
            card.pack(fill="x", pady=(0, 10))
            top = tk.Frame(card, bg=COLORS["card"])
            top.pack(fill="x", padx=16, pady=(12, 2))
            tk.Label(
                top, text=item["title"], bg=COLORS["card"], fg=COLORS["text"],
                font=("Segoe UI", 10, "bold"),
            ).pack(side="left")
            tk.Label(
                top, text=badge_text[item["status"]], bg=COLORS["card"], fg=color,
                font=("Segoe UI", 8, "bold"),
            ).pack(side="right")
            tk.Label(
                card, text=item["detail"], bg=COLORS["card"], fg=COLORS["muted"],
                font=("Segoe UI", 9), anchor="w", justify="left",
            ).pack(fill="x", padx=16, pady=(0, 12))

    def do_cleanup_legacy(self):
        removed = cleanup_legacy_artifacts()
        msg = f"Removidos {len(removed)} arquivo(s) legado(s)." if removed else "Nenhum artefato legado encontrado."
        self.status_banner.configure(text=msg, fg=COLORS["ok"])
        self._log(f"[CLEAN] {msg}")
        self.refresh_status()

    def _run_command_async(self, cmd: list[str], label: str):
        if self.busy:
            self.status_banner.configure(text="Aguarde a operação atual terminar.", fg=COLORS["warn"])
            return
        self.show_page("install")
        self.busy = True
        self._log(f"\n> {label}: {' '.join(cmd)}")

        def worker():
            try:
                proc = subprocess.Popen(
                    cmd, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    text=True, encoding="utf-8", errors="replace",
                )
                assert proc.stdout is not None
                for line in proc.stdout:
                    self._log(line.rstrip())
                rc = proc.wait()
                self._log(f"[{label}] Finalizado com código {rc}.")
            except Exception as exc:
                self._log(f"[{label}] Erro: {exc}")
            finally:
                self.busy = False
                self.after(0, self.refresh_status)

        threading.Thread(target=worker, daemon=True).start()

    def launch_browser(self):
        url = self.url_var.get().strip() or DEFAULT_URL
        if self.clean_on_launch.get():
            removed = cleanup_legacy_artifacts()
            if removed:
                self._log(f"[CLEAN] Removidos antes de iniciar: {', '.join(removed)}")

        if EXE_PATH.is_file():
            cmd = [str(EXE_PATH), url]
            mode = "FrozenCookies.exe"
        elif all(self.report.get("deps", {}).get(d) for d in ("cryptography", "PySide6")):
            cmd = [sys.executable, str(ROOT / "core.py"), url]
            mode = "core.py"
        else:
            self.show_page("install")
            self._log("[AVISO] Dependências ausentes e executável não encontrado. Use 'Instalar dependências' primeiro.")
            return

        codecs_cfg = load_codecs_config()
        launch_env = build_launch_env(codecs_cfg)
        try:
            subprocess.Popen(cmd, cwd=str(ROOT), env=launch_env)
            suffix = " (codecs opcionais ativos)" if launch_env is not None else ""
            self.status_banner.configure(text=f"Iniciado via {mode}{suffix} → {url}", fg=COLORS["ok"])
            self.refresh_status()
        except Exception as exc:
            self.status_banner.configure(text=f"Falha ao iniciar: {exc}", fg=COLORS["err"])


def main() -> int:
    if "--check" in sys.argv:
        print(json.dumps(run_integrity_checks(), ensure_ascii=False, indent=2))
        return 0
    app = FrozenLauncher()
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
