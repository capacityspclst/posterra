"""Encryption at rest for agent gateway keys."""

from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet


def _fernet(secret: str) -> Fernet:
    """A Fernet cipher keyed from the encryption key. Raises when it isn't set."""
    if not secret:
        raise RuntimeError("POSTERRA_ENCRYPTION_KEY is not set")
    # Any secret string works: derive a valid 32-byte Fernet key from it.
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest()))


def encrypt(secret: str, value: str) -> str:
    """Encrypt a value for storage."""
    return _fernet(secret).encrypt(value.encode()).decode()


def decrypt(secret: str, value: str) -> str:
    """Decrypt a stored value."""
    return _fernet(secret).decrypt(value.encode()).decode()
