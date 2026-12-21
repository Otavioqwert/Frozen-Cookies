"""Manual stream proxy & local loopback HTTP server (100% Python stdlib).

Minimal security core:
- Binds exclusively to the loopback interface on an ephemeral port (never exposed to LAN).
- Protects every stream route with a per-session random token (secrets.token_urlsafe)
  verified with secrets.compare_digest.
- Allows only http/https upstream URLs and blocks loopback/private/link-local SSRF targets
  (with a short TTL DNS cache to avoid blocking .m3u8 rewrites on every segment).
- Supports optional upstream HTTP proxy (normalizing bare host:port), forwards Range headers,
  rewrites HLS (.m3u8) playlists with high route capacity (4096 segments), exposes a probe()
  diagnostic helper, and reports clear, transparent HTTP/proxy/tunnel errors.
"""
from __future__ import annotations

import ipaddress
import re
import secrets
import socket
import threading
try:
    from session_log import log_event as _fc_log
except Exception:
    def _fc_log(cat, msg, level='INFO', echo=True):
        print(f'[{cat}] {msg}', flush=True)

import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOOPBACK_HOST = ".".join(("127", "0", "0", "1"))
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
CHUNK_SIZE = 65536
READ_TIMEOUT_SEC = 90
PROBE_TIMEOUT_SEC = 12
MAX_PLAYLIST_BYTES = 2 * 1024 * 1024  # 2 MB cap for .m3u8 rewriting
MAX_ROUTES = 4096
TRANSIENT_HTTP_CODES = (429, 502, 503, 504)
RETRY_DELAY_SEC = 0.6
DEFAULT_ROUTE_TTL_SECONDS = 300  # 5 min sem uso -> rota expira automaticamente  # enough for full 24-45 min HLS episodes without evicting early segments
DNS_CACHE_TTL_SEC = 60.0
SAFE_HEADERS_OUT = ("content-type", "content-length", "content-range", "accept-ranges")
_URI_ATTR_RE = re.compile(r'URI="([^"]+)"')

_dns_cache_lock = threading.Lock()
_dns_cache: dict[tuple[str, int], tuple[float, list[str]]] = {}


def normalize_proxy_url(proxy_url: str) -> str:
    """Normalize optional upstream HTTP proxy (accepts bare host:port)."""
    proxy = (proxy_url or "").strip()
    if not proxy:
        return ""
    if "://" not in proxy:
        proxy = f"http://{proxy}"
    p = urllib.parse.urlsplit(proxy)
    if p.scheme.lower() not in ("http", "https"):
        raise ValueError("Proxy deve usar esquema http ou https (urllib nao suporta SOCKS).")
    if not p.hostname:
        raise ValueError("Host do proxy invalido.")
    return proxy


def _check_ip(ip_str: str) -> None:
    addr = ipaddress.ip_address(ip_str)
    if (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    ):
        raise ValueError(f"Destino interno/privado bloqueado (SSRF): {ip_str}")


def validate_public_http_url(url: str, resolve_dns: bool = True) -> str:
    """Validate scheme is http/https and resolved host is not private/loopback/link-local."""
    target = (url or "").strip()
    parts = urllib.parse.urlsplit(target)
    if parts.scheme.lower() not in ("http", "https"):
        raise ValueError("Esquema bloqueado (somente http/https).")
    host = (parts.hostname or "").strip().lower()
    if not host:
        raise ValueError("Host invalido.")
    if host == "localhost" or host.endswith(".localhost"):
        raise ValueError("Destino loopback bloqueado (SSRF).")

    try:
        _check_ip(host)
        return target
    except ValueError as exc:
        if "SSRF" in str(exc):
            raise

    if not resolve_dns:
        return target

    port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
    cache_key = (host, port)
    now = time.monotonic()

    with _dns_cache_lock:
        cached = _dns_cache.get(cache_key)
        if cached and (now - cached[0]) < DNS_CACHE_TTL_SEC:
            for ip_str in cached[1]:
                _check_ip(ip_str)
            return target

    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as gerr:
        raise ValueError(
            f"Falha ao resolver host '{host}' no DNS local ({gerr}). "
            "Pode ser CDN expirado/bloqueado ou link que exige proxy upstream."
        ) from gerr

    resolved_ips = [info[4][0] for info in infos]
    for ip_str in resolved_ips:
        _check_ip(ip_str)

    with _dns_cache_lock:
        if len(_dns_cache) > 512:
            _dns_cache.clear()
        _dns_cache[cache_key] = (now, resolved_ips)
    return target


def _origin_from_referer(referer: str) -> str:
    ref = (referer or "").strip()
    if not ref:
        return ""
    p = urllib.parse.urlsplit(ref)
    if p.scheme.lower() in ("http", "https") and p.netloc:
        return f"{p.scheme}://{p.netloc}"
    return ""


def _build_opener(proxy_url: str = "") -> urllib.request.OpenerDirector:
    handlers: list[urllib.request.BaseHandler] = []
    proxy = normalize_proxy_url(proxy_url)
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    else:
        # Empty dict explicitly ignores stray HTTP_PROXY/HTTPS_PROXY env vars.
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


def _build_headers(referer: str = "", rng: str | None = None) -> dict[str, str]:
    headers = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Accept": "*/*",
    }
    if referer:
        headers["Referer"] = referer
        origin = _origin_from_referer(referer)
        if origin:
            headers["Origin"] = origin
    if rng:
        headers["Range"] = rng
    return headers


def _is_m3u8(url: str, content_type: str) -> bool:
    ct = (content_type or "").lower()
    if "mpegurl" in ct or "x-mpegurl" in ct:
        return True
    path = urllib.parse.urlsplit(url or "").path.lower()
    return path.endswith(".m3u8")


def _describe_http_error(code: int, reason: str = "", has_proxy: bool = False) -> str:
    suffix = f" ({reason})" if reason else ""
    if code == 407:
        return f"HTTP 407{suffix}: proxy upstream exige autenticacao ou recusou credenciais."
    if code == 403:
        via = " via proxy upstream" if has_proxy else ""
        return (
            f"HTTP 403{suffix}: acesso negado{via}. "
            "Pode ser token expirado, IP diferente do navegador, Referer incorreto ou falta de cookie."
        )
    if code == 404:
        return f"HTTP 404{suffix}: URL ou segmento nao encontrado/expirado."
    if code == 429:
        return f"HTTP 429{suffix}: limite de requisicoes atingido no servidor."
    return f"HTTP {code}{suffix} do servidor de video."


def _describe_network_error(exc: Exception, has_proxy: bool = False) -> str:
    msg = str(exc)
    low = msg.lower()
    if "tunnel connection failed" in low and "407" in low:
        return "Proxy upstream recusou tunel HTTPS (407 Proxy Authentication Required)."
    if "tunnel connection failed" in low:
        return f"Proxy upstream recusou tunel HTTPS: {msg}"
    if isinstance(exc, (TimeoutError, socket.timeout)) or "timed out" in low:
        alvo = "proxy upstream/servidor" if has_proxy else "servidor de video"
        return f"Timeout ao aguardar resposta do {alvo}."
    if isinstance(exc, urllib.error.URLError):
        reason = getattr(exc, "reason", msg)
        alvo = "proxy upstream ou servidor" if has_proxy else "servidor de video"
        return f"Falha de rede no {alvo}: {reason}"
    return f"{type(exc).__name__}: {msg}"


class LocalStreamProxy:
    """Secure loopback-only HTTP proxy serving registered stream URLs to VLC."""

    def __init__(self, upstream_proxy: str = "", route_ttl_seconds: float = DEFAULT_ROUTE_TTL_SECONDS):
        self.token = secrets.token_urlsafe(24)
        self.upstream_proxy = normalize_proxy_url(upstream_proxy) if upstream_proxy else ""
        self.route_ttl_seconds = max(1.0, float(route_ttl_seconds))
        self._lock = threading.Lock()
        self._routes: dict[str, dict] = {}
        self._url_to_id: dict[tuple[str, str, str], str] = {}
        self._active_players: set[int] = set()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port: int = 0
        self.last_error: str = ""

    def clear_error(self) -> None:
        self.last_error = ""

    def probe(
        self,
        upstream_url: str,
        referer: str = "",
        proxy_url: str = "",
        timeout: int = PROBE_TIMEOUT_SEC,
    ) -> dict[str, object]:
        """Perform a lightweight upfront connection check before launching VLC."""
        raw_path = urllib.parse.urlsplit((upstream_url or "").strip()).path.lower()
        if raw_path.endswith(("/embed", "/embed/", "/video.g")) or "/embed/" in raw_path:
            detail = (
                "URL de player/iframe HTML (nao e stream direto). "
                "De play no video dentro do navegador para capturar o link de midia real."
            )
            self.last_error = detail
            return {"ok": False, "status": 0, "content_type": "text/html", "kind": "html_page", "detail": detail}

        try:
            norm_proxy = normalize_proxy_url(proxy_url) or self.upstream_proxy
            safe_url = validate_public_http_url(upstream_url, resolve_dns=not bool(norm_proxy))
            opener = _build_opener(norm_proxy)
        except ValueError as exc:
            detail = f"Bloqueado: {exc}"
            self.last_error = detail
            return {"ok": False, "status": 0, "content_type": "", "kind": "invalid", "detail": detail}

        req = urllib.request.Request(
            safe_url,
            headers=_build_headers(referer=referer.strip(), rng="bytes=0-255"),
            method="GET",
        )
        has_proxy = bool(norm_proxy)
        try:
            with opener.open(req, timeout=timeout) as resp:
                status = getattr(resp, "status", 200)
                final_url = resp.geturl() or safe_url
                ct = resp.headers.get("content-type", "")
                head = resp.read(256)
                head_low = head.lstrip().lower()
                is_html = "text/html" in ct.lower() or head_low.startswith((b"<!doctype", b"<html"))
                if is_html:
                    detail = (
                        f"Bloqueado: HTTP {status} retornou pagina HTML ({ct.split(';')[0] or 'text/html'}), "
                        "nao um stream de video. De play no player ou cole o link .m3u8/.mp4/videoplayback."
                    )
                    self.last_error = detail
                    return {
                        "ok": False,
                        "status": status,
                        "content_type": ct,
                        "kind": "html_page",
                        "detail": detail,
                    }
                is_hls = _is_m3u8(final_url, ct) or head.lstrip().startswith(b"#EXTM3U")
                kind = "HLS (.m3u8)" if is_hls else (ct.split(";")[0].strip() or "binario/midia")
                self.last_error = ""
                return {
                    "ok": True,
                    "status": status,
                    "content_type": ct,
                    "kind": kind,
                    "detail": f"OK: HTTP {status} ({kind})",
                }
        except urllib.error.HTTPError as exc:
            detail = _describe_http_error(exc.code, getattr(exc, "reason", ""), has_proxy=has_proxy)
            self.last_error = detail
            return {"ok": False, "status": exc.code, "content_type": "", "kind": "http_error", "detail": detail}
        except Exception as exc:
            detail = _describe_network_error(exc, has_proxy=has_proxy)
            self.last_error = detail
            return {"ok": False, "status": 0, "content_type": "", "kind": "network_error", "detail": detail}

    def _purge_expired_locked(self, now: float | None = None) -> int:
        ts = time.monotonic() if now is None else now
        expired = [
            sid for sid, entry in self._routes.items()
            if ts - float(entry.get("last_used", ts)) > self.route_ttl_seconds
        ]
        for sid in expired:
            entry = self._routes.pop(sid, None)
            if entry:
                k = (entry["url"], entry.get("referer", ""), entry.get("proxy", ""))
                self._url_to_id.pop(k, None)
        return len(expired)

    def _register_locked(self, safe_url: str, referer: str, proxy_url: str) -> str:
        now = time.monotonic()
        self._purge_expired_locked(now)
        key = (safe_url, referer, proxy_url)
        existing = self._url_to_id.get(key)
        if existing and existing in self._routes:
            self._routes[existing]["last_used"] = now
            return existing
        stream_id = secrets.token_urlsafe(12)
        if len(self._routes) >= MAX_ROUTES:
            oldest = next(iter(self._routes))
            old_entry = self._routes.pop(oldest, None)
            if old_entry:
                old_key = (old_entry["url"], old_entry.get("referer", ""), old_entry.get("proxy", ""))
                self._url_to_id.pop(old_key, None)
        self._routes[stream_id] = {
            "url": safe_url,
            "referer": referer,
            "proxy": proxy_url,
            "last_used": now,
        }
        self._url_to_id[key] = stream_id
        return stream_id

    def _local_url(self, stream_id: str) -> str:
        return urllib.parse.urlunsplit(
            ("http", f"{LOOPBACK_HOST}:{self.port}", f"/s/{self.token}/{stream_id}", "", "")
        )

    def _rewrite_m3u8(self, text: str, base_url: str, referer: str, proxy_url: str) -> str:
        out_lines: list[str] = []

        def _wrap_uri(raw_uri: str) -> str:
            abs_url = urllib.parse.urljoin(base_url, raw_uri.strip())
            try:
                safe_abs = validate_public_http_url(abs_url, resolve_dns=not bool(proxy_url))
            except ValueError:
                return raw_uri
            with self._lock:
                sid = self._register_locked(safe_abs, referer, proxy_url)
            return self._local_url(sid)

        for line in text.splitlines():
            stripped = line.strip()
            if not stripped:
                out_lines.append(line)
                continue
            if stripped.startswith("#"):
                out_lines.append(_URI_ATTR_RE.sub(lambda m: f'URI="{_wrap_uri(m.group(1))}"', line))
                continue
            out_lines.append(_wrap_uri(stripped))
        return "\n".join(out_lines) + "\n"

    def start(self) -> int:
        if self._server is not None:
            return self.port
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):  # noqa: A002
                return  # silent: do not leak URLs/tokens to stdout

            def _send_text_error(self, code: int, message: str):
                payload = (message + "\n").encode("utf-8", errors="replace")
                try:
                    self.send_response(code)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Content-Length", str(len(payload)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(payload)
                    self.wfile.flush()
                except Exception:
                    pass

            def do_GET(self):
                self._serve(send_body=True)

            def do_HEAD(self):
                self._serve(send_body=False)

            def _serve(self, send_body: bool):
                parts = self.path.split("?", 1)[0].strip("/").split("/")
                if len(parts) != 3 or parts[0] != "s" or not secrets.compare_digest(parts[1], owner.token):
                    self._send_text_error(403, "Forbidden: token invalido.")
                    return
                stream_id = parts[2]
                with owner._lock:
                    owner._purge_expired_locked()
                    entry = owner._routes.get(stream_id)
                    if entry is not None:
                        entry["last_used"] = time.monotonic()
                if not entry:
                    owner.last_error = "HTTP 404: segmento removido ou rota expirada no proxy local."
                    self._send_text_error(404, owner.last_error)
                    return

                target_url = entry["url"]
                referer = entry.get("referer", "")
                proxy_url = entry.get("proxy", "") or owner.upstream_proxy
                has_proxy = bool(proxy_url)

                try:
                    validate_public_http_url(target_url, resolve_dns=not has_proxy)
                    opener = _build_opener(proxy_url)
                except ValueError as exc:
                    owner.last_error = f"Bloqueado: {exc}"
                    self._send_text_error(403, owner.last_error)
                    return

                headers = _build_headers(referer=referer, rng=self.headers.get("Range"))
                req = urllib.request.Request(
                    target_url,
                    headers=headers,
                    method="GET" if send_body else "HEAD",
                )
                def _open_with_retry():
                    try:
                        return opener.open(req, timeout=READ_TIMEOUT_SEC)
                    except urllib.error.HTTPError as exc:
                        if exc.code in TRANSIENT_HTTP_CODES and send_body:
                            _fc_log("PROXY-ERR", f"HTTP {exc.code} ? 1 nova tentativa em {RETRY_DELAY_SEC}s", level="WARN")
                            time.sleep(RETRY_DELAY_SEC)
                            return opener.open(req, timeout=READ_TIMEOUT_SEC)
                        _fc_log("PROXY-ERR", f"HTTP {exc.code} {exc.reason or ''}".strip(), level="ERROR")
                        raise
                    except (TimeoutError, ConnectionResetError, OSError) as exc:
                        if send_body:
                            _fc_log("PROXY-ERR", f"Rede ({type(exc).__name__}) ? 1 nova tentativa em {RETRY_DELAY_SEC}s", level="WARN")
                            time.sleep(RETRY_DELAY_SEC)
                            return opener.open(req, timeout=READ_TIMEOUT_SEC)
                        raise

                try:
                    with _open_with_retry() as upstream:
                        final_url = upstream.geturl() or target_url
                        ct = upstream.headers.get("content-type", "")
                        if send_body and _is_m3u8(final_url, ct):
                            raw = upstream.read(MAX_PLAYLIST_BYTES + 1)
                            if len(raw) > MAX_PLAYLIST_BYTES:
                                owner.last_error = "Playlist .m3u8 excedeu 2 MB."
                                self._send_text_error(502, owner.last_error)
                                return
                            rewritten = owner._rewrite_m3u8(
                                raw.decode("utf-8", errors="replace"),
                                base_url=final_url,
                                referer=referer,
                                proxy_url=proxy_url,
                            ).encode("utf-8")
                            self.send_response(upstream.status)
                            self.send_header("Content-Type", ct or "application/vnd.apple.mpegurl")
                            self.send_header("Content-Length", str(len(rewritten)))
                            self.send_header("Connection", "close")
                            self.end_headers()
                            self.wfile.write(rewritten)
                            self.wfile.flush()
                            return

                        self.send_response(upstream.status)
                        for hname in SAFE_HEADERS_OUT:
                            hval = upstream.headers.get(hname)
                            if hval:
                                self.send_header(hname.title(), hval)
                        self.send_header("Connection", "close")
                        self.end_headers()
                        if send_body:
                            while True:
                                chunk = upstream.read(CHUNK_SIZE)
                                if not chunk:
                                    break
                                self.wfile.write(chunk)
                                self.wfile.flush()
                except urllib.error.HTTPError as exc:
                    owner.last_error = _describe_http_error(
                        exc.code, getattr(exc, "reason", ""), has_proxy=has_proxy
                    )
                    self._send_text_error(exc.code, owner.last_error)
                except (BrokenPipeError, ConnectionResetError):
                    return
                except Exception as exc:
                    owner.last_error = _describe_network_error(exc, has_proxy=has_proxy)
                    self._send_text_error(502, owner.last_error)

        self._server = ThreadingHTTPServer((LOOPBACK_HOST, 0), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self.port

    def register(self, upstream_url: str, referer: str = "", proxy_url: str = "") -> str:
        norm_proxy = normalize_proxy_url(proxy_url)
        safe_url = validate_public_http_url(upstream_url, resolve_dns=not bool(norm_proxy))
        norm_ref = (referer or "").strip()
        self.start()
        with self._lock:
            stream_id = self._register_locked(safe_url, norm_ref, norm_proxy)
        return self._local_url(stream_id)

    def purge_all(self) -> None:
        """Encerra a sess?o ef?mera: invalida o token e limpa todas as rotas em mem?ria."""
        with self._lock:
            self._routes.clear()
            self._url_to_id.clear()
            self.token = secrets.token_urlsafe(24)
            self.last_error = ""

    def watch_process(self, proc) -> None:
        """Monitora o player externo (VLC/MPV) e limpa rotas/token quando o ?ltimo fechar."""
        pid = getattr(proc, "pid", None)
        if not pid:
            return
        with self._lock:
            self._active_players.add(int(pid))

        def _waiter():
            try:
                proc.wait()
            except Exception:
                pass
            with self._lock:
                self._active_players.discard(int(pid))
                remaining = len(self._active_players)
            if remaining == 0:
                self.purge_all()
                _fc_log("PROXY", "Sess\u00e3o ef\u00eamera encerrada e limpa ap\u00f3s fechar o player.", level="INFO")

        threading.Thread(target=_waiter, daemon=True).start()

    def stop(self) -> None:
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
            self._thread = None
            self.port = 0
