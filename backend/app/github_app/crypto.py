"""Encryption at rest for the GitHub App's secrets (its private key, client secret and webhook
secret). Installation tokens are never stored, so they need none."""

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken


class SecretBoxError(Exception):
    """A stored secret could not be decrypted (DATA_ENCRYPTION_KEY changed?)."""


class SecretBox:
    """Authenticated encryption (Fernet: AES-128-CBC + HMAC-SHA256) under a key derived from
    DATA_ENCRYPTION_KEY, a random string of at least 32 characters."""

    MIN_KEY_LENGTH = 32

    def __init__(self, key: str) -> None:
        if len(key) < self.MIN_KEY_LENGTH:
            raise ValueError(f"DATA_ENCRYPTION_KEY must be at least {self.MIN_KEY_LENGTH} characters.")
        self._fernet = Fernet(base64.urlsafe_b64encode(hashlib.sha256(key.encode()).digest()))

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode()).decode()

    def decrypt(self, ciphertext: str) -> str:
        try:
            return self._fernet.decrypt(ciphertext.encode()).decode()
        except InvalidToken as exc:
            raise SecretBoxError(
                "Stored GitHub App secrets cannot be decrypted; was DATA_ENCRYPTION_KEY changed? "
                "Register the GitHub App again."
            ) from exc
