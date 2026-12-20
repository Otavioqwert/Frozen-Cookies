"""Manual stream proxy & local loopback HTTP server (100% Python stdlib).

Minimal security core:
- Binds exclusively to the loopback interface on an ephemeral port (never exposed to LAN).
- Protects every stream route with a per-session random token (secrets.token_urlsafe)
  verified with secrets.compare_digest.
- Allows only http/https upstream URLs and blocks loopback/private/link-local SSRF targets.
- Supports optional upstream HTTP proxy and forwards Range headers for VLC seeking.
- Streams in 64 KB chunks with bounded timeouts (no full-file buffering in RAM).
"""
from __future__ import annotations

import ipaddress
import secrets
import socket
import threading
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
SAFE_HEADERS_OUT = ("content-type", "content-length", "content-range", "accept-ranges")


def validate_public_http_url(url: str) -> str:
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

    try:
        _check_ip(host)
    except ValueError as exc:
        if "SSRF" in str(exc):
            raise
        try:
            port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror as gerr:
            raise ValueError(f"Falha ao resolver host: {gerr}") from gerr
        for info in infos:
            _check_ip(info[4][0])
    return target


def _build_opener(proxy_url: str = "") -> urllib.request.OpenerDirector:
    handlers: list[urllib.request.BaseHandler] = []
    proxy = (proxy_url or "").strip()
    if proxy:
        p = urllib.parse.urlsplit(proxy)
        if p.scheme.lower() not in ("http", "https"):
            raise ValueError("Proxy deve usar esquema http ou https.")
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    else:
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


class LocalStreamProxy:
    """Secure loopback-only HTTP proxy serving registered stream URLs to VLC."""

    def __init__(self, upstream_proxy: str = ""):
        self.token = secrets.token_urlsafe(24)
        self.upstream_proxy = (upstream_proxy or "").strip()
        self._lock = threading.Lock()
        self._routes: dict[str, dict[str, str]] = {}
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.port: int = 0

    def start(self) -> int:
        if self._server is not None:
            return self.port
        owner = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):  # noqa: A002
                return  # silent: do not leak URLs/tokens to stdout

            def do_GET(self):
                self._serve(send_body=True)

            def do_HEAD(self):
                self._serve(send_body=False)

            def _serve(self, send_body: bool):
                parts = self.path.split("?", 1)[0].strip("/").split("/")
                if len(parts) != 3 or parts[0] != "s" or not secrets.compare_digest(parts[1], owner.token):
                    self.send_error(403, "Forbidden")
                    return
                stream_id = parts[2]
                with owner._lock:
                    entry = owner._routes.get(stream_id)
                if not entry:
                    self.send_error(404, "Not Found")
                    return

                target_url = entry["url"]
                referer = entry.get("referer", "")
                proxy_url = entry.get("proxy", "") or owner.upstream_proxy

                try:
                    validate_public_http_url(target_url)
                    opener = _build_opener(proxy_url)
                except ValueError as exc:
                    self.send_error(403, str(exc))
                    return

                headers = {"User-Agent": DEFAULT_USER_AGENT}
                if referer:
                    headers["Referer"] = referer
                rng = self.headers.get("Range")
                if rng:
                    headers["Range"] = rng

                req = urllib.request.Request(
                    target_url,
                    headers=headers,
                    method="GET" if send_body else "HEAD",
                )
                try:
                    with opener.open(req, timeout=20) as upstream:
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
                except urllib.error.HTTPError as exc:
                    self.send_response(exc.code)
                    self.send_header("Connection", "close")
                    self.end_headers()
                except (BrokenPipeError, ConnectionResetError):
                    return
                except Exception:
                    try:
                        self.send_error(502, "Upstream stream error")
                    except Exception:
                        pass

        self._server = ThreadingHTTPServer((LOOPBACK_HOST, 0), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self.port

    def register(self, upstream_url: str, referer: str = "", proxy_url: str = "") -> str:
        safe_url = validate_public_http_url(upstream_url)
        port = self.start()
        stream_id = secrets.token_urlsafe(12)
        with self._lock:
            if len(self._routes) >= 16:
                oldest = next(iter(self._routes))
                self._routes.pop(oldest, None)
            self._routes[stream_id] = {
                "url": safe_url,
                "referer": (referer or "").strip(),
                "proxy": (proxy_url or "").strip(),
            }
        return urllib.parse.urlunsplit(("http", f"{LOOPBACK_HOST}:{port}", f"/s/{self.token}/{stream_id}", "", ""))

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
