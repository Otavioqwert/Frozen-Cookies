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
import sqlite3
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import scrolledtext

ROOT = Path(__file__).resolve().parent
APP_TITLE = "Frozen Cookies"
APP_VERSION = "0.1.0"
DEFAULT_URL = "https://duckduckgo.com"

REQUIRED_MODULES = (
    "core.py",
    "app_paths.py",
    "key_manager.py",
    "cookie_manager.py",
    "native_browser.py",
    "migrate_to_user_data.py",
    "build_windows.py",
)
REQUIRED_DEPS = ("cryptography", "PySide6", "PyInstaller")
EXE_PATH = ROOT / "dist" / "FrozenCookies" / "FrozenCookies.exe"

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
            "detail": "cryptography, PySide6 e PyInstaller disponíveis",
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

    return {
        "python": sys.executable,
        "latest_tag": latest_tag,
        "deps": dep_status,
        "legacy_files": legacy,
        "exe_exists": EXE_PATH.is_file(),
        "items": items,
    }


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
            ("Instalar dependências", [sys.executable, "-m", "pip", "install", "cryptography", "PySide6", "PyInstaller"]),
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

        try:
            subprocess.Popen(cmd, cwd=str(ROOT))
            self.status_banner.configure(text=f"Iniciado via {mode} → {url}", fg=COLORS["ok"])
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
