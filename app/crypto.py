"""Symmetric encryption at rest for secrets and alert-channel credentials.

A Fernet key is generated once in ``data/secrets.key`` (0600). Losing that file
makes stored secrets undecryptable; back it up together with the database.
"""
from __future__ import annotations

import threading
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from . import config

KEY_FILE = config.DATA_DIR / "secrets.key"
_lock = threading.Lock()
_fernet: Fernet | None = None


class CryptoError(RuntimeError):
    pass


def _load() -> Fernet:
    global _fernet
    with _lock:
        if _fernet is not None:
            return _fernet
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        if KEY_FILE.exists():
            raw = KEY_FILE.read_bytes().strip()
        else:
            raw = Fernet.generate_key()
            KEY_FILE.write_bytes(raw + b"\n")
            try:
                KEY_FILE.chmod(0o600)
            except OSError:
                pass
        try:
            _fernet = Fernet(raw)
        except Exception as exc:
            raise CryptoError(f"Invalid encryption key in {KEY_FILE}: {exc}") from exc
        return _fernet


def encrypt_text(value: str) -> str:
    return _load().encrypt(str(value).encode("utf-8")).decode("ascii")


def decrypt_text(token: str) -> str:
    try:
        return _load().decrypt(str(token).encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise CryptoError("Stored ciphertext could not be decrypted (was data/secrets.key replaced?)") from exc
    except Exception as exc:
        raise CryptoError(f"Could not decrypt stored value: {exc}") from exc


def key_exists() -> bool:
    return KEY_FILE.exists()
