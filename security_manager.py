"""In-memory security policy, download validation, and NTFS MotW sanitization.

Hybrid model:
- Chromium / QtWebEngine handles TLS, certificate validation, and network transport.
- SecurityManager centralizes fail-closed policy state (in memory only, no disk allowlists),
  toast anti-spam/replay, pre-download validation, SHA-256 hashing, and Windows
  Zone.Identifier sanitization (keeping ZoneId=3 without HostUrl/ReferrerUrl/HostIpAddress).
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPUTATION_SITES: tuple[tuple[str, str], ...] = (
    ("VirusTotal", "https://www.virustotal.com/gui/file/{sha256}"),
    ("MalwareBazaar", "https://bazaar.abuse.ch/sample/{sha256}/"),
    ("Hybrid Analysis", "https://www.hybrid-analysis.com/sample/{sha256}"),
)

HIGH_RISK_EXTENSIONS = frozenset({
    ".exe", ".msi", ".msix", ".bat", ".cmd", ".ps1", ".psm1",
    ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh", ".hta",
    ".lnk", ".scr", ".jar", ".reg", ".com", ".pif", ".dll", ".sys",
})

WINDOWS_RESERVED_NAMES = frozenset({
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
})

_INVALID_WIN_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

AD_TRACKER_DOMAINS = frozenset({
    "doubleclick.net",
    "googlesyndication.com",
    "googleadservices.com",
    "google-analytics.com",
    "googletagmanager.com",
    "amazon-adsystem.com",
    "taboola.com",
    "outbrain.com",
    "criteo.com",
    "scorecardresearch.com",
    "hotjar.com",
    "clarity.ms",
})


def load_blocklist_file(path: str | Path) -> set[str]:
    """Read an optional local blocklist.txt (one domain per line, # comments)."""
    domains: set[str] = set()
    p = Path(path)
    if not p.is_file():
        return domains
    try:
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            item = line.split("#", 1)[0].strip().lower().lstrip("*.")
            if item and "." in item and " " not in item:
                domains.add(item.rstrip("."))
    except OSError:
        pass
    return domains


def normalize_host(value: str | None) -> str:
    return (value or "").strip().lower().rstrip(".")


_NON_STREAM_EXTS = (
    ".js", ".mjs", ".css", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg",
    ".ico", ".woff", ".woff2", ".ttf", ".otf", ".vtt", ".srt", ".ass", ".txt",
    ".xml", ".html", ".htm", ".ts", ".m4s",
)
_MANIFEST_QUERY_HINTS = (
    "mime=video",
    "format=m3u8",
    "format=mpd",
    "type=m3u8",
    "type=mpd",
    "type=video",
    "ext=m3u8",
    "ext=mp4",
)
_MANIFEST_PATH_HINTS = (
    "/master",
    "/playlist",
    "/manifest",
    "/hls/",
    "/dash/",
    "/get_video",
)
_IGNORE_PATH_HINTS = (
    "/thumb",
    "/thumbnail",
    "/poster",
    "/sprite",
    "/favicon",
    "/analytics",
    "/beacon",
)


def is_embed_player_url(url: str | None) -> bool:
    """Detecta iframes/páginas HTML de player (não são streams diretos para VLC)."""
    raw = (url or "").strip()
    if not raw.startswith(("http://", "https://")):
        return False
    low_path = raw.split("?", 1)[0].split("#", 1)[0].lower()
    return (
        low_path.endswith(("/embed", "/embed/", "/video.g"))
        or "/embed/" in low_path
        or "/episodio/" in low_path
    )


def is_media_stream_url(url: str | None) -> bool:
    """Detecta streams diretos e manifestos HLS/DASH sem poluir com assets ou segmentos .ts/.m4s."""
    raw = (url or "").strip()
    if not raw.startswith(("http://", "https://")):
        return False
    if is_embed_player_url(raw):
        return False
    low = raw.lower()
    base, _, query = low.partition("?")
    path = base.split("#", 1)[0]
    if path.endswith(_NON_STREAM_EXTS):
        return False
    if any(bad in path for bad in _IGNORE_PATH_HINTS):
        return False
    if path.endswith((".mp4", ".m3u8", ".mpd", ".webm", ".mkv", ".mov", ".flv", ".avi")):
        return True
    if "videoplayback" in path:
        return True
    if any(hint in path for hint in _MANIFEST_PATH_HINTS) and not path.endswith(".json"):
        return True
    if query and any(hint in query for hint in _MANIFEST_QUERY_HINTS):
        return True
    return False


def format_bytes(num_bytes: int) -> str:
    if num_bytes is None or num_bytes < 0:
        return "desconhecido"
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024.0
    return f"{value:.1f} TB"


def sanitize_filename(raw_name: str | None) -> str:
    """Strip directory traversal, control/invalid Windows characters, and reserved names."""
    name = (raw_name or "").replace("\\", "/").split("/")[-1]
    name = _INVALID_WIN_CHARS.sub("_", name).strip(" .")
    if not name or name in (".", ".."):
        return "download.bin"
    stem, ext = os.path.splitext(name)
    if stem.upper() in WINDOWS_RESERVED_NAMES:
        name = f"_{stem}{ext}"
    if len(name) > 180:
        max_stem = max(1, 180 - len(ext))
        name = stem[:max_stem] + ext
    return name


@dataclass(frozen=True)
class DownloadCheck:
    safe_name: str
    host: str
    total_bytes: int
    size_label: str
    is_high_risk: bool
    is_large: bool
    size_unknown: bool
    risk_reasons: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class DownloadResult:
    path: str
    sha256: str
    motw_status: str  # "sanitized" | "unavailable" | "skipped"
    motw_detail: str


class SecurityManager:
    """Centralized, zero-persistence security policy manager for Frozen Cookies."""

    def __init__(self, download_dir: str | Path | None = None, warn_size_mb: int = 100):
        self.webgl_allowed_hosts: set[str] = set()
        self.cert_error_hosts: set[str] = set()
        self.toast_seen_by_host: dict[str, set[str]] = {}
        self.last_toast_by_host: dict[str, tuple[str, str]] = {}

        default_dl = Path.home() / "Downloads"
        self.download_dir: Path = Path(download_dir) if download_dir else default_dl
        self.warn_size_mb: int = max(1, int(warn_size_mb))
        self.show_download_dot: bool = True
        self.downloads: list[dict[str, Any]] = []
        self.adblock_enabled: bool = True
        self.blocked_requests_count: int = 0
        self.extra_blocked_domains: set[str] = set()
        self.last_media_urls: list[str] = []
        self.last_media_referers: dict[str, str] = {}
        self.last_embed_urls: list[str] = []
        self.last_embed_referers: dict[str, str] = {}

    # ── In-memory media stream capture (bypasses broken yt-dlp extractors) ─
    def record_media_url(self, url: str | None, referer: str | None = None, force: bool = False) -> None:
        raw = (url or "").strip()
        if not raw or is_embed_player_url(raw):
            return
        if not force and not is_media_stream_url(raw):
            return
        # Deduplicate while keeping newest at the end (max 8 entries in memory).
        if raw in self.last_media_urls:
            self.last_media_urls.remove(raw)
        self.last_media_urls.append(raw)
        if referer and referer.strip().startswith(("http://", "https://")):
            self.last_media_referers[raw] = referer.strip()
        if len(self.last_media_urls) > 8:
            dropped = self.last_media_urls[:-8]
            del self.last_media_urls[:-8]
            for old in dropped:
                self.last_media_referers.pop(old, None)

    def get_latest_media_url(self) -> str | None:
        return self.last_media_urls[-1] if self.last_media_urls else None

    def get_latest_media_referer(self) -> str | None:
        latest = self.get_latest_media_url()
        return self.last_media_referers.get(latest) if latest else None

    def clear_media_urls(self) -> None:
        self.last_media_urls.clear()
        self.last_media_referers.clear()

    def record_embed_url(self, url: str | None, referer: str | None = None) -> None:
        """Guarda em mem?ria URLs de iframes/embeds para uso opcional no yt-dlp ou abertura direta."""
        raw = (url or "").strip()
        if not raw.startswith(("http://", "https://")):
            return
        low = raw.split("?", 1)[0].split("#", 1)[0].lower()
        if low.endswith((".js", ".css", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico")):
            return
        # Ignora hosts conhecidos de an?ncio/rastreamento
        try:
            host = raw.split("://", 1)[1].split("/", 1)[0].split(":", 1)[0]
            if self.should_block_host(host):
                return
        except Exception:
            pass
        if raw in self.last_embed_urls:
            self.last_embed_urls.remove(raw)
        self.last_embed_urls.append(raw)
        if referer and referer.strip().startswith(("http://", "https://")):
            self.last_embed_referers[raw] = referer.strip()
        if len(self.last_embed_urls) > 8:
            dropped = self.last_embed_urls[:-8]
            del self.last_embed_urls[:-8]
            for old in dropped:
                self.last_embed_referers.pop(old, None)

    def clear_embed_urls(self) -> None:
        self.last_embed_urls.clear()
        self.last_embed_referers.clear()

    # ── Lightweight ad/tracker blocker (in memory + optional blocklist.txt) ─
    def load_extra_blocklist(self, path: str | Path) -> int:
        self.extra_blocked_domains = load_blocklist_file(path)
        return len(self.extra_blocked_domains)

    def should_block_host(self, host: str | None) -> bool:
        if not self.adblock_enabled:
            return False
        h = normalize_host(host)
        if not h:
            return False
        parts = h.split(".")
        for i in range(len(parts) - 1):
            candidate = ".".join(parts[i:])
            if candidate in AD_TRACKER_DOMAINS or candidate in self.extra_blocked_domains:
                return True
        return False

    def record_blocked_request(self) -> int:
        self.blocked_requests_count += 1
        return self.blocked_requests_count

    # ── WebGL per-domain (in memory only) ─────────────────────────────────
    def should_allow_webgl(self, host: str | None) -> bool:
        h = normalize_host(host)
        return bool(h) and h in self.webgl_allowed_hosts

    def allow_webgl_for(self, host: str | None) -> None:
        h = normalize_host(host)
        if h:
            self.webgl_allowed_hosts.add(h)

    def revoke_webgl_for(self, host: str | None) -> None:
        h = normalize_host(host)
        if h:
            self.webgl_allowed_hosts.discard(h)

    # ── Certificate errors ────────────────────────────────────────────────
    def mark_cert_error(self, host: str | None) -> str:
        h = normalize_host(host) or "site"
        self.cert_error_hosts.add(h)
        return h

    def has_cert_error(self, host: str | None) -> bool:
        h = normalize_host(host)
        return bool(h) and h in self.cert_error_hosts

    # ── Toast anti-spam & click-replay ────────────────────────────────────
    def record_toast(
        self,
        host: str | None,
        message: str,
        level: str = "info",
        event_key: str | None = None,
        force: bool = False,
    ) -> bool:
        """Record the last toast for `host` and return True if it should be displayed."""
        h = normalize_host(host) or "local"
        self.last_toast_by_host[h] = (message, level)
        if event_key and not force:
            seen = self.toast_seen_by_host.setdefault(h, set())
            if event_key in seen:
                return False
            seen.add(event_key)
        return True

    def get_last_toast(self, host: str | None) -> tuple[str, str] | None:
        h = normalize_host(host) or "local"
        return self.last_toast_by_host.get(h)

    # ── Download settings ─────────────────────────────────────────────────
    @property
    def warn_size_bytes(self) -> int:
        return self.warn_size_mb * 1024 * 1024

    def set_download_dir(self, path: str | Path) -> Path:
        self.download_dir = Path(path)
        return self.download_dir

    def set_warn_size_mb(self, mb: int) -> int:
        self.warn_size_mb = max(1, int(mb))
        return self.warn_size_mb

    # ── Download validation & MotW sanitization ───────────────────────────
    def validate_download(
        self,
        raw_name: str | None,
        host: str | None,
        total_bytes: int = -1,
    ) -> DownloadCheck:
        safe_name = sanitize_filename(raw_name)
        norm_host = normalize_host(host) or "origem desconhecida"
        size_val = int(total_bytes) if total_bytes is not None else -1
        size_unknown = size_val < 0
        is_large = (not size_unknown) and (size_val >= self.warn_size_bytes)

        lower = safe_name.lower()
        parts = lower.split(".")
        final_ext = f".{parts[-1]}" if len(parts) > 1 else ""
        is_high_risk = final_ext in HIGH_RISK_EXTENSIONS
        reasons: list[str] = []

        if is_high_risk:
            reasons.append(f"Extensão executável/script ({final_ext})")
        if len(parts) >= 3 and is_high_risk:
            reasons.append(f"Extensão dupla suspeita (.{parts[-2]}{final_ext})")
        if is_large:
            reasons.append(f"Acima do limite de aviso ({self.warn_size_mb} MB)")
        elif size_unknown:
            reasons.append("Tamanho não informado pelo servidor")

        return DownloadCheck(
            safe_name=safe_name,
            host=norm_host,
            total_bytes=size_val,
            size_label=format_bytes(size_val),
            is_high_risk=is_high_risk,
            is_large=is_large,
            size_unknown=size_unknown,
            risk_reasons=tuple(reasons),
        )

    @staticmethod
    def compute_sha256(path: str | Path) -> str:
        digest = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def sanitize_zone_identifier(path: str | Path) -> tuple[str, str]:
        """Rewrite Windows NTFS Zone.Identifier to keep ZoneId=3 without origin URLs."""
        if os.name != "nt":
            return ("skipped", "não-Windows")
        ads_path = f"{path}:Zone.Identifier"
        try:
            with open(ads_path, "w", encoding="ascii", newline="\r\n") as fh:
                fh.write("[ZoneTransfer]\nZoneId=3\n")
            return ("sanitized", "ZoneId=3 (sem URL)")
        except OSError as exc:
            return ("unavailable", f"ADS indisponível ({exc.strerror or type(exc).__name__})")

    def finalize_download(self, path: str | Path) -> DownloadResult:
        p = Path(path)
        sha256 = self.compute_sha256(p) if p.is_file() else ""
        status, detail = self.sanitize_zone_identifier(p) if p.is_file() else ("unavailable", "arquivo ausente")
        return DownloadResult(
            path=str(p),
            sha256=sha256,
            motw_status=status,
            motw_detail=detail,
        )

    # ── Local downloads manager state (in memory only) ────────────────────
    def reputation_sites(self) -> tuple[tuple[str, str], ...]:
        return REPUTATION_SITES

    @staticmethod
    def find_defender_cli() -> Path | None:
        if os.name != "nt":
            return None
        candidates: list[Path] = []
        pf = os.environ.get("ProgramFiles")
        if pf:
            candidates.append(Path(pf) / "Windows Defender" / "MpCmdRun.exe")
        pd = os.environ.get("ProgramData")
        if pd:
            plat_dir = Path(pd) / "Microsoft" / "Windows Defender" / "Platform"
            if plat_dir.is_dir():
                for child in sorted(plat_dir.iterdir(), reverse=True):
                    exe = child / "MpCmdRun.exe"
                    if exe.is_file():
                        candidates.append(exe)
        for cand in candidates:
            if cand.is_file():
                return cand
        return None

    def scan_with_defender(self, path: str | Path, timeout: int = 120) -> tuple[str, str]:
        """Run Windows Defender CLI scan locally (read-only, no auto-deletion)."""
        target = Path(path)
        if not target.is_file():
            return ("error", "Arquivo ausente")
        cli = self.find_defender_cli()
        if cli is None:
            return ("unavailable", "MpCmdRun.exe não encontrado")
        try:
            proc = subprocess.run(
                [str(cli), "-Scan", "-ScanType", "3", "-File", str(target), "-DisableRemediation"],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            if proc.returncode == 0:
                return ("clean", "Sem ameaças")
            if proc.returncode == 2:
                return ("threat", "AMEAÇA detectada")
            return ("error", f"Código {proc.returncode}")
        except subprocess.TimeoutExpired:
            return ("error", "Tempo esgotado")
        except OSError as exc:
            return ("error", f"Erro ({exc.strerror or type(exc).__name__})")

    def register_download(self, entry: dict[str, Any]) -> dict[str, Any]:
        self.downloads.append(entry)
        return entry

    def active_download_count(self) -> int:
        return sum(1 for item in self.downloads if item.get("status") == "Baixando")

    def clear_finished_downloads(self) -> int:
        before = len(self.downloads)
        self.downloads = [item for item in self.downloads if item.get("status") == "Baixando"]
        return before - len(self.downloads)
