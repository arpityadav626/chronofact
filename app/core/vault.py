"""
Encrypted evidence vault (AES-256-GCM).

* Key: CHRONOFACT_VAULT_KEY_B64 (urlsafe base64 of 32 random bytes). Generate with `python -m app.core.vault`.
* production  -> key is mandatory; ingestion refuses to store plaintext.
* development -> without a key, exhibits are stored in plaintext and a warning is logged.
* File layout: b"CFV1" | 12-byte nonce | ciphertext+tag. The evidence id (taken from the file name prefix
  "EV-XXXXXXXX_") is bound as AAD, so a ciphertext cannot be swapped between exhibits.
* All digests are computed over the PLAINTEXT, so the ledger hash always refers to the original exhibit.
"""
import base64
import logging
import os
import re
import secrets
from pathlib import Path
from typing import Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import IS_PRODUCTION

logger = logging.getLogger("chronofact.vault")
MAGIC = b"CFV1"
_EID = re.compile(r"^(EV-[0-9A-Fa-f]+)_")


class VaultError(Exception):
    """Vault key missing/invalid or ciphertext failed authentication."""


def _key() -> Optional[bytes]:
    raw = os.getenv("CHRONOFACT_VAULT_KEY_B64", "").strip()
    if not raw:
        return None
    try:
        key = base64.urlsafe_b64decode(raw.encode("ascii"))
    except Exception as exc:
        raise VaultError("CHRONOFACT_VAULT_KEY_B64 is not valid base64") from exc
    if len(key) != 32:
        raise VaultError("Vault key must decode to exactly 32 bytes")
    return key


def evidence_id_from_path(path: Path) -> str:
    m = _EID.match(Path(path).name)
    if not m:
        raise VaultError(f"Cannot derive evidence id from file name {Path(path).name!r}")
    return m.group(1).upper()


def is_encrypted_bytes(data: bytes) -> bool:
    return data[:4] == MAGIC


def encryption_enabled() -> bool:
    return _key() is not None


def store(path: Path, evidence_id: str, plaintext: bytes) -> bool:
    """Write an exhibit (exclusive create). Returns True if it was encrypted."""
    key = _key()
    if key is None:
        if IS_PRODUCTION:
            raise VaultError("CHRONOFACT_VAULT_KEY_B64 is required in production; refusing to store plaintext evidence.")
        logger.warning("Vault key not set: storing %s as PLAINTEXT (development only).", evidence_id)
        data, enc = plaintext, False
    else:
        nonce = os.urandom(12)
        data = MAGIC + nonce + AESGCM(key).encrypt(nonce, plaintext, evidence_id.encode("ascii"))
        enc = True
    with open(path, "xb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    return enc


def load(path: Path) -> bytes:
    """Return the PLAINTEXT of an exhibit (decrypting when needed). Raises VaultError on tamper/key problems."""
    raw = Path(path).read_bytes()
    if not is_encrypted_bytes(raw):
        return raw
    key = _key()
    if key is None:
        raise VaultError("Exhibit is encrypted but no vault key is configured.")
    if len(raw) < 4 + 12 + 16:
        raise VaultError("Encrypted exhibit is truncated.")
    try:
        return AESGCM(key).decrypt(raw[4:16], raw[16:], evidence_id_from_path(path).encode("ascii"))
    except InvalidTag as exc:
        raise VaultError("AES-GCM authentication failed: ciphertext was modified or the key is wrong.") from exc


# Backwards-compatible names
def protect_file(evidence_id: str, plaintext: bytes) -> bytes:
    key = _key()
    if key is None:
        raise VaultError("Vault key not configured. Set CHRONOFACT_VAULT_KEY_B64.")
    nonce = os.urandom(12)
    return MAGIC + nonce + AESGCM(key).encrypt(nonce, plaintext, evidence_id.encode("ascii"))


def open_protected_file(evidence_id: str, protected: bytes) -> bytes:
    key = _key()
    if key is None:
        raise VaultError("Vault key not configured.")
    try:
        return AESGCM(key).decrypt(protected[4:16], protected[16:], evidence_id.encode("ascii"))
    except InvalidTag as exc:
        raise VaultError("AES-GCM authentication failed.") from exc


def generate_vault_key() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")


if __name__ == "__main__":
    print(generate_vault_key())
