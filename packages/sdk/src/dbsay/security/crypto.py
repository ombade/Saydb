"""Encrypt stored credentials (LLD 12.3).

Each tenant has a data key. The data key is stored wrapped by a KeyProvider, and the connection
strings are encrypted with the data key. Changing the master key means wrapping the data keys
again, not touching every credential.
"""

import base64
import binascii
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from dbsay.errors import ConfigError, DecryptionFailed

KEY_BYTES = 32
NONCE_BYTES = 12
MASTER_KEY_VARIABLE = "DBSAY_MASTER_KEY"


class KeyProvider(Protocol):
    """Wraps data keys. A key service in the cloud can do this without changing any caller.

    `context` says what the key is for. Unwrapping needs the same context.
    """

    def wrap(self, data_key: bytes, context: Mapping[str, str]) -> bytes: ...

    def unwrap(self, wrapped: bytes, context: Mapping[str, str]) -> bytes: ...


@dataclass(frozen=True)
class CredentialScope:
    """The one place a ciphertext is valid, so it can't be copied to another row."""

    tenant_id: str
    connection_id: str
    purpose: Literal["read", "write"]

    def __post_init__(self) -> None:
        for part in (self.tenant_id, self.connection_id):
            # With a separator inside an id, two scopes could produce the same bytes.
            if not part or "|" in part:
                raise ValueError("a tenant or connection id must not be empty or contain '|'")

    def associated_data(self) -> bytes:
        return f"{self.tenant_id}|{self.connection_id}|{self.purpose}".encode()


class LocalKeyProvider:
    """Wraps data keys with a master key held in this process. For development and the demo."""

    def __init__(self, master_key: bytes) -> None:
        self._cipher = _cipher(master_key)

    @classmethod
    def from_environment(cls, environment: Mapping[str, str] | None = None) -> "LocalKeyProvider":
        """Read the master key, 32 bytes in base64, from DBSAY_MASTER_KEY."""
        values = os.environ if environment is None else environment
        hint = f"set {MASTER_KEY_VARIABLE} to the output of: openssl rand -base64 {KEY_BYTES}"
        try:
            key = base64.b64decode(values.get(MASTER_KEY_VARIABLE, "").strip(), validate=True)
        except binascii.Error:
            key = b""
        if len(key) != KEY_BYTES:
            message = f"{MASTER_KEY_VARIABLE} is missing or is not {KEY_BYTES} bytes of base64"
            raise ConfigError(message, hint=hint)
        return cls(key)

    def wrap(self, data_key: bytes, context: Mapping[str, str]) -> bytes:
        return _seal(self._cipher, data_key, _context_bytes(context))

    def unwrap(self, wrapped: bytes, context: Mapping[str, str]) -> bytes:
        return _open(self._cipher, wrapped, _context_bytes(context))


def new_data_key() -> bytes:
    return os.urandom(KEY_BYTES)


def encrypt(secret: str, data_key: bytes, scope: CredentialScope) -> bytes:
    """Return the nonce followed by the ciphertext. The nonce is new on every call."""
    return _seal(_cipher(data_key), secret.encode(), scope.associated_data())


def decrypt(sealed: bytes, data_key: bytes, scope: CredentialScope) -> str:
    """Raises DecryptionFailed if the bytes, the key or the scope differ from when it was sealed."""
    return _open(_cipher(data_key), sealed, scope.associated_data()).decode()


def _cipher(key: bytes) -> AESGCM:
    if len(key) != KEY_BYTES:  # AESGCM would also take 16 bytes
        raise ValueError(f"an encryption key must have {KEY_BYTES} bytes")
    return AESGCM(key)


def _context_bytes(context: Mapping[str, str]) -> bytes:
    return json.dumps(dict(context), sort_keys=True).encode()


def _seal(cipher: AESGCM, data: bytes, associated_data: bytes) -> bytes:
    nonce = os.urandom(NONCE_BYTES)
    return nonce + cipher.encrypt(nonce, data, associated_data)


def _open(cipher: AESGCM, sealed: bytes, associated_data: bytes) -> bytes:
    try:
        return cipher.decrypt(sealed[:NONCE_BYTES], sealed[NONCE_BYTES:], associated_data)
    except (InvalidTag, ValueError):  # ValueError: too short to hold a nonce
        raise DecryptionFailed("a stored credential could not be decrypted") from None
