from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
from dataclasses import dataclass

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def hash_api_key(raw_key: str, salt: bytes | None = None) -> bytes:
    """Hash a Meridian API key with SHA-256 (salted if salt provided, or deterministic)."""
    if salt is None:
        return hashlib.sha256(raw_key.encode("utf-8")).digest()
    return hashlib.pbkdf2_hmac("sha256", raw_key.encode("utf-8"), salt, 100_000)


def verify_api_key_hash(raw_key: str, expected_hash: bytes) -> bool:
    """Constant-time comparison of an API key against its stored SHA-256 digest."""
    candidate = hash_api_key(raw_key)
    return hmac.compare_digest(candidate, expected_hash)


def generate_api_key(prefix_tag: str = "mk_live_") -> tuple[str, str, bytes]:
    """Generate a new API key returning (raw_key, lookup_prefix, key_hash)."""
    secret_part = secrets.token_urlsafe(32)
    raw_key = f"{prefix_tag}{secret_part}"
    prefix = raw_key[:12]
    return raw_key, prefix, hash_api_key(raw_key)


@dataclass(frozen=True)
class EncryptedEnvelope:
    ciphertext: bytes
    nonce: bytes
    encrypted_data_key: bytes
    key_version: int = 1


class EnvelopeCrypto:
    """AES-GCM envelope encryption: master key wraps a per-org data encryption key (DEK)."""

    def __init__(self, master_key_b64: str, key_version: int = 1) -> None:
        raw = base64.b64decode(master_key_b64)
        if len(raw) not in (16, 24, 32):
            raw = hashlib.sha256(raw).digest()
        self._master_key = raw
        self._key_version = key_version

    @property
    def key_version(self) -> int:
        return self._key_version

    def _wrap_dek(self, dek: bytes) -> bytes:
        nonce = os.urandom(12)
        aes = AESGCM(self._master_key)
        wrapped = aes.encrypt(nonce, dek, None)
        return nonce + wrapped

    def _unwrap_dek(self, blob: bytes) -> bytes:
        nonce, wrapped = blob[:12], blob[12:]
        aes = AESGCM(self._master_key)
        return aes.decrypt(nonce, wrapped, None)

    def encrypt_secret(self, plaintext: str, aad: str = "") -> EncryptedEnvelope:
        dek = AESGCM.generate_key(bit_length=256)
        nonce = os.urandom(12)
        aad_bytes = aad.encode("utf-8") if aad else None
        ciphertext = AESGCM(dek).encrypt(nonce, plaintext.encode("utf-8"), aad_bytes)
        # Prefix payload nonce to ciphertext so DB stores ciphertext + wrapped DEK
        combined = nonce + ciphertext
        return EncryptedEnvelope(
            ciphertext=combined,
            nonce=nonce,
            encrypted_data_key=self._wrap_dek(dek),
            key_version=self._key_version,
        )

    def decrypt_secret(
        self,
        encrypted_secret: bytes,
        encrypted_data_key: bytes,
        aad: str = "",
    ) -> str:
        dek = self._unwrap_dek(encrypted_data_key)
        nonce, ciphertext = encrypted_secret[:12], encrypted_secret[12:]
        aad_bytes = aad.encode("utf-8") if aad else None
        plain = AESGCM(dek).decrypt(nonce, ciphertext, aad_bytes)
        return plain.decode("utf-8")
