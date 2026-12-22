"""Connection strings at rest (LLD 12.3).

A DSN is sealed with its tenant's data key and bound to its tenant, connection and purpose, so
a ciphertext copied to another row, another tenant or the other credential won't open.
"""

from typing import Literal

from dbsay.errors import DecryptionFailed
from dbsay.security.crypto import CredentialScope, KeyProvider, decrypt, encrypt
from sqlalchemy import Connection, text

Purpose = Literal["read", "write"]


def tenant_context(tenant_id: str) -> dict[str, str]:
    """What a tenant's data key is wrapped for; unwrapping needs the same."""
    return {"tenant_id": tenant_id}


def tenant_data_key(connection: Connection, keys: KeyProvider, tenant_id: str) -> bytes:
    """Unwrap the tenant's data key. `connection` must be scoped to that tenant.

    Raises DecryptionFailed if the tenant can't be seen or its key doesn't unwrap.
    """
    wrapped = connection.execute(
        text("select wrapped_data_key from tenants where id = :id"), {"id": tenant_id}
    ).scalar_one_or_none()
    if wrapped is None:
        raise DecryptionFailed("the workspace's key can't be found")
    return keys.unwrap(bytes(wrapped), tenant_context(tenant_id))


def seal_dsn(
    connection: Connection,
    keys: KeyProvider,
    tenant_id: str,
    connection_id: str,
    purpose: Purpose,
    dsn: str,
) -> bytes:
    """Encrypt a DSN for one connection row and one purpose."""
    data_key = tenant_data_key(connection, keys, tenant_id)
    return encrypt(dsn, data_key, CredentialScope(tenant_id, connection_id, purpose))


def open_dsn(
    connection: Connection,
    keys: KeyProvider,
    tenant_id: str,
    connection_id: str,
    purpose: Purpose,
    sealed: bytes,
) -> str:
    """Decrypt a DSN. Raises DecryptionFailed if anything differs from when it was sealed."""
    data_key = tenant_data_key(connection, keys, tenant_id)
    return decrypt(sealed, data_key, CredentialScope(tenant_id, connection_id, purpose))
