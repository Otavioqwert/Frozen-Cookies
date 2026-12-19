#!/usr/bin/env python3
# cookie_manager.py
# Gerencia o sistema de "Cookies Frios" (.lzma) com categorias visíveis.
# Pasta base: C:\Users\otavio\Documents\ferramenta  (determinada automaticamente)

import json
import lzma
import hashlib
from pathlib import Path
from datetime import datetime          # <-- FIX: faltava este import (causava NameError)
import key_manager

# --- CAMINHO DA PASTA (auto-detectado) ---
# Usa a pasta onde ESTE arquivo vive; não depende de nome fixo.
import app_paths

DATA_DIR = app_paths.data_dir()
BASE_DIR = DATA_DIR  # backward-compatible alias for older callers
FROZEN_DIR = DATA_DIR / "frozen_cookies"
CONFIG_PATH = DATA_DIR / "categorias.json"

# Ensure user data dirs exist and seed config from bundled resources when frozen.
DATA_DIR.mkdir(parents=True, exist_ok=True)
app_paths.ensure_config(CONFIG_PATH)
FROZEN_DIR.mkdir(parents=True, exist_ok=True)


def carregar_config():
    """Carrega o arquivo de categorias; cria o padrão se não existir."""
    if not CONFIG_PATH.exists():
        padrao = {
            "config_version": "1.0",
            "categories": {
                "max_privacy": {
                    "description": "Máxima privacidade. Nenhum cookie salvo automaticamente.",
                    "cookies_behavior": "block_all",
                    "auto_save_frozen": False,
                    "domains": [],
                },
                "day_to_day": {
                    "description": "Login normal Google/Microsoft/Work.",
                    "cookies_behavior": "allow_essential",
                    "auto_save_frozen": True,
                    "domains": [
                        "google.com", "youtube.com", "microsoft.com",
                        "outlook.com", "github.com",
                    ],
                },
                "custom": {
                    "description": "Sites adicionados pelo usuário.",
                    "cookies_behavior": "user_defined",
                    "auto_save_frozen": True,
                    "domains": [],
                },
            },
        }
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(padrao, f, ensure_ascii=False, indent=4)
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def salvar_config(config):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=4)


def hash_fingerprint(url):
    return hashlib.sha256(url.encode()).hexdigest()[:16]


def dominio_em_categoria(domain, categorias=None):
    if categorias is None:
        categorias = carregar_config()
    default_cat = categorias.get("default_category", "interaction_only")
    for cat_name, cat_data in categorias.get("categories", {}).items():
        if domain in cat_data.get("domains", []):
            return cat_name
    # Se nenhum domínio matcher, retorna a categoria default (interaction_only por padrão)
    return default_cat


def deve_salvar(domain, interaction=False):
    """Retorna True se o domínio deve ter cookie salvo no arquivo frio."""
    config = carregar_config()
    cat = dominio_em_categoria(domain, config)
    cat_cfg = config["categories"].get(cat, {})
    auto = cat_cfg.get("auto_save_frozen", False)
    interaction_required = cat_cfg.get("interaction_required", False)
    if interaction_required and not interaction:
        return False
    return auto


MAX_COOKIE_FILE_BYTES = 1_048_576
MAX_COOKIE_PAYLOAD_BYTES = 5_242_880


def _safe_domain(domain):
    """Accept only a host-like domain suitable for a single storage filename."""
    if not isinstance(domain, str):
        return False
    domain = domain.strip().lower()
    if not domain or len(domain) > 253 or any(ch in domain for ch in r'\/:*?"<>|'):
        return False
    return all(label and len(label) <= 63 and label.replace("-", "").isalnum() for label in domain.split("."))


def _decode_lzma_limited(data):
    """Decode a cookie LZMA file with strict input/output bounds."""
    if len(data) > MAX_COOKIE_FILE_BYTES:
        raise ValueError("arquivo de cookie excede o limite compactado")
    decoder = lzma.LZMADecompressor()
    output = decoder.decompress(data, max_length=MAX_COOKIE_PAYLOAD_BYTES + 1)
    if not decoder.eof or decoder.unused_data or len(output) > MAX_COOKIE_PAYLOAD_BYTES:
        raise ValueError("payload LZMA invalido ou excede o limite")
    return output


def _write_atomically(filename, contents):
    temp = filename.with_suffix(filename.suffix + ".tmp")
    try:
        with temp.open("wb") as stream:
            stream.write(contents)
            stream.flush()
        temp.replace(filename)
    finally:
        if temp.exists():
            temp.unlink(missing_ok=True)


def salvar_cookie_frio(domain, cookies_list, force=False):
    """Persist cookies as DPAPI-bound Fernet ciphertext compressed with LZMA."""
    if not _safe_domain(domain):
        print("[ERRO] Dominio invalido; cookie frio nao foi salvo.")
        return False
    domain = domain.lower()
    if not force and not deve_salvar(domain, interaction=False):
        print(f"[WHITELIST] '{domain}' nao salva cookie frio (categoria sem auto_save).")
        return False
    if not isinstance(cookies_list, list):
        print("[ERRO] Lista de cookies invalida; cookie frio nao foi salvo.")
        return False

    payload = {"version": 1, "domain": domain, "created": datetime.now().isoformat(), "cookies": cookies_list}
    try:
        encrypted = key_manager.encrypt_data(payload)
        # Fernet authentication happens before data is returned to callers.
        compressed = lzma.compress(encrypted)
        if len(compressed) > MAX_COOKIE_FILE_BYTES:
            raise ValueError("arquivo cifrado excede o limite de armazenamento")
        _write_atomically(FROZEN_DIR / f"{domain}.lzma", compressed)
        print(f"[FRIO] Salvo e cifrado em {domain}.lzma")
        return True
    except Exception as exc:
        print(f"[ERRO] Falha ao salvar cookie frio cifrado: {exc}")
        return False


def carregar_cookie_frio(domain):
    """Load a bounded DPAPI/Fernet cookie file; invalid or plaintext legacy files are rejected."""
    if not _safe_domain(domain):
        print("[ERRO] Dominio invalido; cookie frio nao foi carregado.")
        return None
    domain = domain.lower()
    filename = FROZEN_DIR / f"{domain}.lzma"
    if not filename.exists():
        return None
    try:
        decoded = _decode_lzma_limited(filename.read_bytes())
        parsed = key_manager.decrypt_data(decoded)
        if not isinstance(parsed, dict) or parsed.get("domain") != domain or not isinstance(parsed.get("cookies"), list):
            raise ValueError("cookie cifrado invalido ou dominio divergente")
        print(f"[FRIO] Cookies carregados e descifrados para '{domain}'")
        return parsed["cookies"]
    except Exception as exc:
        print(f"[ERRO] Falha ao carregar/descifrar cookie frio: {exc}")
        return None


LEGACY_ROOT_FILES = ("salt.bin",)
LEGACY_FROZEN_GLOBS = ("*.enc",)


def limpar_artefatos_legados(dry_run: bool = False) -> dict:
    """Remove artefatos legados descontinuados (*.enc e salt.bin).

    Credenciais de formulario (.enc) e salt.bin foram descontinuados;
    apenas cookies frios DPAPI/Fernet (.lzma) permanecem suportados.
    """
    removed = []
    errors = []

    candidates = []
    for name in LEGACY_ROOT_FILES:
        path = DATA_DIR / name
        if path.is_file():
            candidates.append(path)
    if FROZEN_DIR.is_dir():
        for pattern in LEGACY_FROZEN_GLOBS:
            candidates.extend(sorted(p for p in FROZEN_DIR.glob(pattern) if p.is_file()))

    for path in candidates:
        if dry_run:
            removed.append(str(path))
            continue
        try:
            path.unlink()
            removed.append(str(path))
            print(f"[CLEAN] Artefato legado removido: {path.name}")
        except OSError as exc:
            errors.append(f"{path}: {exc}")
            print(f"[WARN] Nao foi possivel remover {path.name}: {exc}")

    return {"removed": removed, "errors": errors, "dry_run": dry_run}


if __name__ == "__main__":
    print("BASE_DIR   :", BASE_DIR)
    print("FROZEN_DIR :", FROZEN_DIR)
    print("CONFIG     :", CONFIG_PATH, "existe?" , CONFIG_PATH.exists())
    cfg = carregar_config()
    print("Categorias :", list(cfg["categories"].keys()))
    print("google.com ->", dominio_em_categoria("google.com", cfg))
    print("random.com ->", dominio_em_categoria("random.com", cfg))
    print("OK")
