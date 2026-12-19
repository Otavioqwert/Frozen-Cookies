#!/usr/bin/env python3
# key_manager.py
# Gerencia a chave mestra encriptada usando DPAPI nativo do Windows (sem dependências externas).
# Protege master.key vinculada exclusivamente à conta de utilizador do Windows.

import base64
import ctypes
from ctypes import wintypes
import json
import os
import pathlib
from cryptography.fernet import Fernet

import app_paths

SESSION_DIR = app_paths.data_dir()
MASTER_KEY_PATH = SESSION_DIR / "master.key"


class DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_byte)),
    ]


def _dpapi_encrypt(plain_bytes: bytes) -> bytes:
    buf = ctypes.create_string_buffer(plain_bytes)
    in_blob = DATA_BLOB(
        len(plain_bytes), ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte))
    )
    out_blob = DATA_BLOB()
    res = ctypes.windll.crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "Frozen Cookies Master Key",
        None,
        None,
        None,
        0,
        ctypes.byref(out_blob),
    )
    if not res:
        raise ctypes.WinError()
    out_bytes = ctypes.string_at(out_blob.pbData, out_blob.cbData)
    ctypes.windll.kernel32.LocalFree(out_blob.pbData)
    return out_bytes


def _dpapi_decrypt(enc_bytes: bytes) -> bytes:
    buf = ctypes.create_string_buffer(enc_bytes)
    in_blob = DATA_BLOB(
        len(enc_bytes), ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte))
    )
    out_blob = DATA_BLOB()
    res = ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        0,
        ctypes.byref(out_blob),
    )
    if not res:
        raise ctypes.WinError()
    out_bytes = ctypes.string_at(out_blob.pbData, out_blob.cbData)
    ctypes.windll.kernel32.LocalFree(out_blob.pbData)
    return out_bytes


class MasterKeyError(RuntimeError):
    """Não foi possível acessar a chave; nenhum arquivo existente é alterado."""


def get_master_key() -> bytes:
    """Lê chave DPAPI ou cria uma nova somente em instalação sem credenciais.

    Falhas ao ler/desproteger nunca causam rotação automática da chave.
    """
    try:
        protected_data = MASTER_KEY_PATH.read_bytes()
    except FileNotFoundError:
        frozen = SESSION_DIR / "frozen_cookies"
        if frozen.exists() and any(frozen.glob("*.lzma")):
            raise MasterKeyError("master.key ausente e há cookies frios existentes; nenhuma chave foi criada.")
        raw_key = Fernet.generate_key()
        protected_data = _dpapi_encrypt(raw_key)
        SESSION_DIR.mkdir(parents=True, exist_ok=True)
        try:
            with MASTER_KEY_PATH.open("xb") as stream:
                stream.write(protected_data)
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            return get_master_key()
        return raw_key
    except OSError as exc:
        raise MasterKeyError("Não foi possível ler master.key; arquivo preservado.") from exc
    try:
        raw_key = _dpapi_decrypt(protected_data)
        Fernet(raw_key)  # rejeita chaves inválidas antes de retornar
        return raw_key
    except Exception as exc:
        raise MasterKeyError("Não foi possível abrir master.key com DPAPI; arquivo preservado. Verifique a conta do Windows e seus backups.") from exc


# Instância global reutilizada
_master_key = get_master_key()
_cipher = Fernet(_master_key)


def encrypt_data(plain: dict) -> bytes:
    """Encripta um dicionário Python e devolve bytes."""
    payload = json.dumps(plain, ensure_ascii=False).encode("utf-8")
    return _cipher.encrypt(payload)


def decrypt_data(encrypted: bytes) -> dict:
    """Desencripta bytes e devolve o dicionário original."""
    payload = _cipher.decrypt(encrypted)
    return json.loads(payload.decode("utf-8"))


if __name__ == "__main__":
    print("SESSION_DIR :", SESSION_DIR)
    print("MASTER_KEY  :", MASTER_KEY_PATH, "existe?", MASTER_KEY_PATH.exists())
    test_dict = {"test": "dpapi_secured", "value": 123}
    enc = encrypt_data(test_dict)
    dec = decrypt_data(enc)
    print("Teste de criptografia Fernet + DPAPI OK:", dec == test_dict)
