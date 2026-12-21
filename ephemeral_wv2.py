"""Janela isolada e efêmera baseada no Microsoft Edge WebView2 (via pywebview).

Propósito:
- Reproduzir players web modernos (iframes, HLS/DASH, H.264/AAC nativos do Windows)
  sem compilar QtWebEngine com codecs proprietários.
- Operar em processo separado do PySide6/Qt (evita conflito de event loop).
- Usar uma pasta UserDataFolder temporária exclusiva (private_mode=True) que é
  apagada ao fechar a janela, sem misturar cookies/cache com o navegador principal.

Uso standalone:
    python ephemeral_wv2.py --url "https://..." [--title "..."]
    python ephemeral_wv2.py --check
"""
from __future__ import annotations

import argparse
import atexit
import importlib.util
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

# Script minimalista anti-popup (mantém o player/iframe funcionando naturalmente)
_ANTI_POPUP_JS = r"""
(() => {
  if (window.__fcWv2AntiPopup) return;
  window.__fcWv2AntiPopup = true;
  try {
    window.open = function() { return null; };
  } catch (_e) {}
  try {
    const v = document.querySelector("video");
    if (v) {
      const logState = () => {
        const err = v.error ? v.error.code + ":" + (v.error.message || "") : "none";
        console.log("[WV2-VIDEO] ready=" + v.readyState + " net=" + v.networkState + " err=" + err);
      };
      v.addEventListener("error", logState);
      v.addEventListener("loadedmetadata", logState);
      setTimeout(logState, 1500);
    }
  } catch (_e) {}
})();
"""


def has_pywebview() -> bool:
    """Retorna True se o binding pywebview estiver instalado no Python atual."""
    return importlib.util.find_spec("webview") is not None


def detect_wv2_runtime() -> str | None:
    """Verifica se o Microsoft Edge WebView2 Runtime está presente no Windows."""
    for base in (
        Path(r"C:\Program Files (x86)\Microsoft\EdgeWebView\Application"),
        Path(r"C:\Program Files\Microsoft\EdgeWebView\Application"),
    ):
        if base.is_dir():
            versions = sorted(
                (p.name for p in base.iterdir() if p.is_dir() and p.name[0:1].isdigit()),
                reverse=True,
            )
            if versions:
                return versions[0]
            return "present"
    return None


def validate_http_url(url: str | None) -> str:
    """Permite apenas URLs http:// ou https://."""
    raw = (url or "").strip()
    if not raw.startswith(("http://", "https://")):
        raise ValueError("URL inválida para WebView2 efêmero (use http:// ou https://).")
    if any(ch in raw for ch in ("\r", "\n", "\x00")):
        raise ValueError("URL contém caracteres de controle inválidos.")
    return raw


def check_environment() -> dict[str, Any]:
    """Diagnostica se WebView2 + pywebview estão prontos para uso."""
    runtime = detect_wv2_runtime()
    wv_installed = has_pywebview()
    ok = bool(runtime) and wv_installed
    if not runtime:
        detail = "Microsoft Edge WebView2 Runtime não encontrado no Windows."
    elif not wv_installed:
        detail = (
            f"WebView2 Runtime {runtime} pronto, mas 'pywebview' não está instalado. "
            "Rode: pip install pywebview (ou execute Instalar e Compilar.cmd)."
        )
    else:
        detail = f"WebView2 Runtime {runtime} + pywebview prontos."
    return {
        "ok": ok,
        "runtime": runtime,
        "pywebview": wv_installed,
        "detail": detail,
    }


def _cleanup_dir(path: Path, retries: int = 8, delay: float = 0.25) -> bool:
    """Remove a pasta temporária do WebView2 com tentativas extras (lock do Edge no Windows)."""
    if not path.exists():
        return True
    for _ in range(retries):
        try:
            shutil.rmtree(path, ignore_errors=False)
            return True
        except OSError:
            time.sleep(delay)
    shutil.rmtree(path, ignore_errors=True)
    return not path.exists()


def open_ephemeral_window(url: str, title: str = "Frozen Cookies — Player Efêmero (WebView2)", referer: str = "") -> int:
    """Abre uma janela WebView2 isolada e apaga toda a pasta temporária ao encerrar."""
    safe_url = validate_http_url(url)
    env = check_environment()
    if not env["ok"]:
        print(f"[WV2] {env['detail']}", file=sys.stderr)
        return 2

    import webview  # import tardio para não quebrar o import do módulo sem pywebview

    tmp_dir = Path(tempfile.mkdtemp(prefix="fc_wv2_"))
    atexit.register(_cleanup_dir, tmp_dir)

    try:
        win = webview.create_window(
            title=title[:120],
            url=safe_url,
            width=1100,
            height=680,
            min_size=(480, 320),
            background_color="#0D1117",
            text_select=True,
        )

        def _on_loaded():
            try:
                print(f"[WV2] Carregado: {win.get_current_url() or safe_url}", flush=True)
                win.evaluate_js(_ANTI_POPUP_JS)
            except Exception as exc:
                print(f"[WV2] Erro ao inspecionar pagina: {exc}", flush=True)

        win.events.loaded += _on_loaded
        webview.start(
            gui="edgechromium",
            private_mode=True,
            storage_path=str(tmp_dir),
            http_server=False,
            debug=False,
        )
        return 0
    finally:
        cleaned = _cleanup_dir(tmp_dir)
        status = "limpa" if cleaned else "parcialmente limpa (lock temporário)"
        print(f"[WV2] Sessão efêmera encerrada — pasta temporária {status}.", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Player efêmero isolado em WebView2.")
    parser.add_argument("--url", default="", help="URL http/https para abrir na janela efêmera.")
    parser.add_argument("--title", default="Frozen Cookies — Player Efêmero (WebView2)")
    parser.add_argument("--referer", default="", help="Referer associado (log/diagnostico).")
    parser.add_argument("--check", action="store_true", help="Apenas verifica WebView2 e pywebview.")
    args = parser.parse_args(argv)

    if args.check:
        info = check_environment()
        print(info["detail"])
        return 0 if info["ok"] else 1

    if not args.url:
        print("[WV2] Informe --url ou --check.", file=sys.stderr)
        return 1

    if args.referer:
        print(f"[WV2] Referer associado: {args.referer}", flush=True)
    return open_ephemeral_window(args.url, title=args.title, referer=args.referer)


if __name__ == "__main__":
    raise SystemExit(main())
