"""Buffer efemero (somente RAM por padrao) de logs da sessao para o Frozen Cookies.

Permite diagnostico transparente tanto no terminal (modo dev) quanto na interface
compilada (--windowed), com higienizacao basica de parametros sensiveis em URLs.
"""
from __future__ import annotations

from collections import deque
from datetime import datetime
from pathlib import Path
import re
import sys
import threading

MAX_EVENTS = 500

_SENSITIVE_QS_RE = re.compile(
    r"([?&](?:token|sig|signature|key|auth|access_token|session|cookie|expires)=)([^&#\s]+)",
    re.IGNORECASE,
)

_LOCK = threading.Lock()
_EVENTS: deque[tuple[str, str, str, str]] = deque(maxlen=MAX_EVENTS)
_COUNTERS = {
    "errors": 0,
    "warns": 0,
    "media": 0,
    "embeds": 0,
    "adblock": 0,
    "js_noise": 0,
}
_TEMP_LOG_PATH: Path | None = None
_LISTENERS: list = []

_GROUP_CATEGORIES = {
    "ALL": None,
    "ERRORS": None,
    "MEDIA": {"MEDIA", "MEDIA-JS", "MEDIA-BLOCK", "EMBED"},
    "WV2_PROXY": {"WV2", "WV2-VIDEO", "WV2-ERR", "PROXY", "PROXY-ERR"},
    "SEC_AD": {"SECURITY", "ADBLOCK", "JS-NOISE", "FRIO"},
}


def sanitize_log_text(text: str) -> str:
    """Mascara valores de query strings sensiveis antes de exibir/exportar."""
    raw = str(text or "")
    return _SENSITIVE_QS_RE.sub(r"\1***", raw)


def enable_temp_file_log(path: str | Path) -> Path:
    """Ativa espelho opcional em arquivo (somente quando usuario passa --debug-log)."""
    global _TEMP_LOG_PATH
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        _TEMP_LOG_PATH = p
    log_event("SYS", f"Log temporario ativado em: {p}", level="INFO", echo=True)
    return p


def register_listener(fn) -> None:
    with _LOCK:
        if fn not in _LISTENERS:
            _LISTENERS.append(fn)


def unregister_listener(fn) -> None:
    with _LOCK:
        if fn in _LISTENERS:
            _LISTENERS.remove(fn)


def log_event(category: str, message: str, level: str = "INFO", echo: bool = True) -> None:
    """Registra evento no buffer em RAM e espelha no stdout se houver console."""
    cat = (category or "SYS").strip().upper()
    lvl = (level or "INFO").strip().upper()
    clean_msg = sanitize_log_text(message).strip()
    if not clean_msg:
        return
    ts = datetime.now().strftime("%H:%M:%S")
    entry = (ts, lvl, cat, clean_msg)

    with _LOCK:
        _EVENTS.append(entry)
        if lvl in ("ERROR", "ERRO", "DANGER"):
            _COUNTERS["errors"] += 1
        elif lvl in ("WARN", "AVISO"):
            _COUNTERS["warns"] += 1
        if cat in ("MEDIA", "MEDIA-JS"):
            _COUNTERS["media"] += 1
        elif cat == "EMBED":
            _COUNTERS["embeds"] += 1
        elif cat == "ADBLOCK":
            _COUNTERS["adblock"] += 1
        elif cat == "JS-NOISE":
            _COUNTERS["js_noise"] += 1
        temp_path = _TEMP_LOG_PATH
        listeners = list(_LISTENERS)

    line = f"[{ts}] [{cat}] {clean_msg}"
    if echo and sys.stdout is not None:
        try:
            print(line, flush=True)
        except Exception:
            pass
    if temp_path is not None:
        try:
            with temp_path.open("a", encoding="utf-8", errors="replace") as f:
                f.write(f"[{lvl}] {line}\n")
        except Exception:
            pass
    for fn in listeners:
        try:
            fn(entry)
        except Exception:
            pass


def get_events(group: str = "ALL") -> list[tuple[str, str, str, str]]:
    grp = (group or "ALL").upper()
    allowed = _GROUP_CATEGORIES.get(grp)
    with _LOCK:
        items = list(_EVENTS)
    if grp == "ERRORS":
        return [e for e in items if e[1] in ("ERROR", "ERRO", "DANGER", "WARN", "AVISO")]
    if allowed is not None:
        return [e for e in items if e[2] in allowed]
    return items


def format_events(group: str = "ALL") -> str:
    rows = get_events(group)
    if not rows:
        return "Nenhum evento registrado para este filtro ainda."
    return "\n".join(f"[{ts}] [{lvl:<5}] [{cat}] {msg}" for ts, lvl, cat, msg in rows)


def get_summary() -> str:
    with _LOCK:
        c = dict(_COUNTERS)
        total = len(_EVENTS)
    return (
        f"Eventos: {total} | "
        f"Erros: {c['errors']} | "
        f"Avisos: {c['warns']} | "
        f"Streams: {c['media']} | "
        f"Embeds: {c['embeds']} | "
        f"AdBlock (hosts): {c['adblock']} | "
        f"JS-Noise (tipos): {c['js_noise']}"
    )


def clear_events() -> None:
    with _LOCK:
        _EVENTS.clear()
        for k in _COUNTERS:
            _COUNTERS[k] = 0
