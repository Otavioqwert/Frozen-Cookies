"""Motor isolado e privado de captura e extração de streams de vídeo.

Arquitetura em camadas (menor invasividade primeiro):
1. Captura passiva por Content-Type real (fetch/XHR/video no JS, sem consumir o corpo).
2. Captura passiva de ResourceTypeMedia na rede (sem bloquear manifestos JS).
3. Resolução sob demanda com yt-dlp em modo privado (sem cookies, sem cache em disco).
4. Fallback manual com teste prévio via stream_proxy.py (loopback + token).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

_MEDIA_MIME_PREFIXES = (
    "video/",
    "audio/mpegurl",
)
_MEDIA_MIME_SUBSTRINGS = (
    "mpegurl",
    "dash+xml",
    "vnd.apple.mpegurl",
    "x-mpegurl",
)

# Script JS passivo (não altera resposta, não consome body, não grava nada em disco).
MEDIA_CAPTURE_JS = r"""
(() => {
  if (window.__fcMediaCaptureHook) return;
  window.__fcMediaCaptureHook = true;
  const PREFIX = "__FC_MEDIA_FOUND__:";
  const STREAM_RE = /\.(m3u8|mp4|mpd|webm|mkv|mov)(\?|#|$)|videoplayback|\/(master|playlist|manifest|hls\/|dash\/|get_video)|[?&](mime=video|format=(m3u8|mpd)|type=(m3u8|mpd|video)|ext=(m3u8|mp4))/i;
  const IGNORE_RE = /\.(js|mjs|css|png|jpe?g|gif|webp|svg|ico|woff2?|ttf|otf|vtt|srt|ass|txt|xml|html?|ts|m4s)(\?|#|$)|\/(embed|video\.g|episodio|thumb|thumbnail|poster|sprite|favicon|analytics|beacon)(\/|\?|#|$)/i;
  const MEDIA_MIME_RE = /(mpegurl|dash\+xml|^video\/)/i;
  const seen = new Map();

  function report(raw, mime = "") {
    try {
      if (!raw || typeof raw !== "string") return;
      const abs = new URL(raw, window.location.href).href;
      if (!/^https?:\/\//i.test(abs)) return;
      const cleanPath = abs.split("?")[0];
      const byMime = Boolean(mime && MEDIA_MIME_RE.test(mime.split(";")[0].trim()));
      if (!byMime) {
        if (IGNORE_RE.test(cleanPath) || /\.json(\?|#|$)/i.test(cleanPath)) return;
        if (!STREAM_RE.test(abs)) return;
      }
      const now = Date.now();
      const prev = seen.get(abs) || 0;
      if (now - prev < 3000) return;
      seen.set(abs, now);
      if (seen.size > 40) seen.clear();
      console.debug(PREFIX + JSON.stringify({
        url: abs,
        ref: window.location.href,
        mime: byMime ? mime.split(";")[0].trim() : "",
      }));
    } catch (_e) {}
  }

  if (typeof window.fetch === "function") {
    const origFetch = window.fetch;
    window.fetch = function(input, init) {
      let reqUrl = "";
      try {
        reqUrl = (typeof input === "string") ? input : (input && input.url ? input.url : "");
        if (reqUrl) report(reqUrl, "");
      } catch (_e) {}
      const p = origFetch.apply(this, arguments);
      try {
        if (p && typeof p.then === "function") {
          p.then((res) => {
            try {
              const ct = res && res.headers ? (res.headers.get("content-type") || "") : "";
              const finalUrl = (res && res.url) ? res.url : reqUrl;
              if (finalUrl && ct && MEDIA_MIME_RE.test(ct.split(";")[0].trim())) {
                report(finalUrl, ct);
              }
            } catch (_e) {}
          }, () => {});
        }
      } catch (_e) {}
      return p;
    };
  }

  if (window.XMLHttpRequest && window.XMLHttpRequest.prototype) {
    const origOpen = window.XMLHttpRequest.prototype.open;
    const origSend = window.XMLHttpRequest.prototype.send;
    window.XMLHttpRequest.prototype.open = function(method, url) {
      try {
        this.__fcReqUrl = (typeof url === "string") ? url : String(url || "");
        report(this.__fcReqUrl, "");
      } catch (_e) {}
      return origOpen.apply(this, arguments);
    };
    window.XMLHttpRequest.prototype.send = function() {
      try {
        this.addEventListener("readystatechange", function() {
          if (this.readyState === 2 || this.readyState === 4) {
            try {
              const ct = this.getResponseHeader("content-type") || "";
              const u = this.responseURL || this.__fcReqUrl || "";
              if (u && ct && MEDIA_MIME_RE.test(ct.split(";")[0].trim())) {
                report(u, ct);
              }
            } catch (_e) {}
          }
        });
      } catch (_e) {}
      return origSend.apply(this, arguments);
    };
  }

  function scanVideo(el) {
    try {
      if (!el) return;
      const u = el.currentSrc || el.getAttribute("src") || "";
      if (u && !/^blob:/i.test(u)) report(u, "");
      const src = el.querySelector && el.querySelector("source[src]");
      if (src) report(src.getAttribute("src") || "", src.getAttribute("type") || "");
    } catch (_e) {}
  }

  for (const evt of ["play", "loadstart", "loadedmetadata", "click"]) {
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

  // Verificacao dinamica single-act a cada 5s (stateless: zero historico/array).
  let lastAlertAt = 0;
  function checkPlaybackHealth() {
    try {
      const now = Date.now();
      if (now - lastAlertAt < 5000) return;
      const v = document.querySelector && document.querySelector("video");
      if (v) {
        const stalled = v.error !== null || v.networkState === 3 || (v.paused === false && v.readyState < 2);
        if (stalled) {
          const u = v.currentSrc || v.getAttribute("src") || "";
          if (u && !/^blob:/i.test(u)) {
            lastAlertAt = now;
            report(u, "");
            return;
          }
          lastAlertAt = now;
          console.debug("__FC_VIDEO_UNSUPPORTED__:" + window.location.href);
          return;
        }
      }
      const errEl = document.querySelector && document.querySelector(".jw-error, .vjs-error, .ytp-error");
      if (errEl && /224003|cannot be played|not supported/i.test((errEl.innerText || "").slice(0, 200))) {
        lastAlertAt = now;
        console.debug("__FC_VIDEO_UNSUPPORTED__:" + window.location.href);
      }
    } catch (_e) {}
  }
  setInterval(checkPlaybackHealth, 5000);
})();
"""


def is_media_mime(content_type: str | None) -> bool:
    """Retorna True se o Content-Type indicar stream de vídeo, HLS ou DASH."""
    raw = (content_type or "").split(";", 1)[0].strip().lower()
    if not raw:
        return False
    if raw.startswith(("text/", "image/", "font/")):
        return False
    if raw in ("application/json", "application/javascript", "application/xml"):
        return False
    if any(raw.startswith(p) for p in _MEDIA_MIME_PREFIXES):
        return True
    return any(s in raw for s in _MEDIA_MIME_SUBSTRINGS)


def find_ytdlp() -> str | None:
    """Localiza yt-dlp no PATH ou em pastas padrão do Windows."""
    found = shutil.which("yt-dlp") or shutil.which("yt-dlp.exe")
    if found:
        return found
    home = os.environ.get("USERPROFILE", "")
    for cand in (
        Path(home) / "scoop" / "shims" / "yt-dlp.exe",
        Path(home) / "AppData" / "Local" / "Programs" / "yt-dlp" / "yt-dlp.exe",
    ):
        if cand.is_file():
            return str(cand)
    return None


def find_js_runtime() -> tuple[str, str] | None:
    """Retorna (nome, caminho) de runtime JS disponível para o yt-dlp."""
    for name in ("deno", "node", "bun"):
        found = shutil.which(name)
        if found:
            return (name, found)
    return None


def _pick_best_format(info: dict[str, Any]) -> tuple[str, str, str]:
    """Escolhe a melhor URL reproduzível diretamente no VLC a partir do JSON do yt-dlp."""
    direct = str(info.get("url") or "").strip()
    if direct.startswith(("http://", "https://")):
        return (direct, str(info.get("ext") or ""), str(info.get("protocol") or ""))

    formats = info.get("formats") or []
    candidates: list[tuple[int, int, str, str, str]] = []
    for fmt in formats:
        if not isinstance(fmt, dict):
            continue
        f_url = str(fmt.get("url") or "").strip()
        if not f_url.startswith(("http://", "https://")):
            continue
        vcodec = str(fmt.get("vcodec") or "none")
        acodec = str(fmt.get("acodec") or "none")
        if vcodec == "none":
            continue
        proto = str(fmt.get("protocol") or "").lower()
        ext = str(fmt.get("ext") or "").lower()
        has_audio = 1 if acodec != "none" else 0
        is_hls = 1 if "m3u8" in proto or ext == "m3u8" else 0
        height = int(fmt.get("height") or 0)
        score = (has_audio * 1000) + (is_hls * 200) + (1 if ext == "mp4" else 0) * 50
        candidates.append((score, height, f_url, ext, proto))

    if not candidates:
        return ("", "", "")
    candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
    _, _, best_url, best_ext, best_proto = candidates[0]
    return (best_url, best_ext, best_proto)


def build_ytdlp_command(
    url: str,
    referer: str = "",
    proxy_url: str = "",
    ytdlp_path: str | None = None,
) -> list[str]:
    """Monta comando yt-dlp isolado e sem cookies/cache em disco."""
    exe = ytdlp_path or find_ytdlp()
    if not exe:
        raise FileNotFoundError("yt-dlp não encontrado no sistema.")
    args = [
        exe,
        "--no-cookies",
        "--no-cookies-from-browser",
        "--no-cache-dir",
        "--no-playlist",
        "--no-warnings",
        "--socket-timeout",
        "12",
        "-J",
    ]
    js_rt = find_js_runtime()
    if js_rt:
        name, path = js_rt
        args.extend(["--js-runtimes", f"{name}:{path}"])
    if referer and referer.strip().startswith(("http://", "https://")):
        args.extend(["--referer", referer.strip()])
    if proxy_url and proxy_url.strip():
        p = proxy_url.strip()
        if "://" not in p:
            p = f"http://{p}"
        args.extend(["--proxy", p])
    args.append(url.strip())
    return args


def resolve_with_ytdlp(
    url: str,
    referer: str = "",
    proxy_url: str = "",
    timeout: int = 20,
) -> dict[str, Any]:
    """Resolve URL de página/embed com yt-dlp sob demanda, sem persistir dados."""
    target = (url or "").strip()
    if not target.startswith(("http://", "https://")):
        return {"ok": False, "detail": "URL inválida (use http:// ou https://)."}
    exe = find_ytdlp()
    if not exe:
        return {"ok": False, "detail": "yt-dlp não encontrado no PATH."}

    try:
        cmd = build_ytdlp_command(target, referer=referer, proxy_url=proxy_url, ytdlp_path=exe)
    except Exception as exc:
        return {"ok": False, "detail": f"Erro ao montar comando yt-dlp: {exc}"}

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=creationflags,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "detail": f"yt-dlp excedeu o tempo limite ({timeout}s)."}
    except Exception as exc:
        return {"ok": False, "detail": f"Falha ao executar yt-dlp: {exc}"}

    if proc.returncode != 0:
        err_line = (proc.stderr or proc.stdout or "").strip().splitlines()
        msg = err_line[-1][:220] if err_line else f"código {proc.returncode}"
        return {"ok": False, "detail": f"yt-dlp falhou: {msg}"}

    try:
        data = json.loads(proc.stdout)
    except Exception as exc:
        return {"ok": False, "detail": f"Resposta inválida do yt-dlp: {exc}"}

    best_url, ext, proto = _pick_best_format(data)
    if not best_url:
        return {"ok": False, "detail": "yt-dlp não retornou uma URL de stream reproduzível."}

    headers = data.get("http_headers") or {}
    out_ref = str(headers.get("Referer") or headers.get("referer") or referer or "").strip()
    title = str(data.get("title") or "").strip()[:80]
    kind = ext.upper() if ext else (proto or "stream")
    return {
        "ok": True,
        "url": best_url,
        "referer": out_ref,
        "title": title,
        "ext": ext,
        "protocol": proto,
        "detail": f"yt-dlp OK ({kind})" + (f": {title}" if title else ""),
    }
