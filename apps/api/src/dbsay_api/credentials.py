"""Connection strings at rest (LLD 12.3).

A DSN is sealed with its tenant's data key and bound to its tenant, connection and purpose, so
a ciphertext copied to another row, another tenant or the other credential won't open.
"""

from dataclasses import dataclass
from typing import Literal

from dbsay.errors import DecryptionFailed, NotFound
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
    return keys.unwrap(wrapped_data_key(connection, tenant_id), tenant_context(tenant_id))


def wrapped_data_key(connection: Connection, tenant_id: str) -> bytes:
    """The tenant's data key, still wrapped. Raises DecryptionFailed if it can't be seen."""
    wrapped = connection.execute(
        text("select wrapped_data_key from tenants where id = :id"), {"id": tenant_id}
    ).scalar_one_or_none()
    if wrapped is None:
        raise DecryptionFailed("the workspace's key can't be found")
    return bytes(wrapped)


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


@dataclass(frozen=True)
class SealedConnection:
    """What the executor needs to open a customer database, all of it still encrypted.

    The API reads it from the platform database and sends it in the task message; only the
    executor, which holds the master key, can open it, and it does so in memory.
    """

    tenant_id: str
    connection_id: str
    dialect: str
    wrapped_data_key: bytes
    read_dsn: bytes
    write_dsn: bytes | None

    def __repr__(self) -> str:
        return f"SealedConnection({self.tenant_id}, {self.connection_id}, {self.dialect})"


def load_sealed_connection(
    connection: Connection, tenant_id: str, connection_id: str
) -> SealedConnection:
    """Read a connection row and its tenant's wrapped key. `connection` must be tenant-scoped.

    Raises NotFound if the tenant can't see that connection.
    """
    row = connection.execute(
        text(
            "select t.wrapped_data_key, c.dialect, c.read_dsn_enc, c.write_dsn_enc"
            " from connections c join tenants t on t.id = c.tenant_id"
            " where c.id = cast(:id as uuid) and t.id = cast(:tenant as uuid)"
        ),
        {"id": connection_id, "tenant": tenant_id},
    ).one_or_none()
    if row is None:
        raise NotFound("that connection doesn't exist in this workspace")
    return SealedConnection(
        tenant_id=tenant_id,
        connection_id=connection_id,
        dialect=row.dialect,
        wrapped_data_key=bytes(row.wrapped_data_key),
        read_dsn=bytes(row.read_dsn_enc),
        write_dsn=bytes(row.write_dsn_enc) if row.write_dsn_enc is not None else None,
    )


def open_sealed(keys: KeyProvider, sealed: SealedConnection, purpose: Purpose) -> str | None:
    """Decrypt one DSN of a sealed connection; None if it has no DSN for that purpose.

    Raises DecryptionFailed if the key or any of the ids differ from when it was sealed.
    """
    ciphertext = sealed.read_dsn if purpose == "read" else sealed.write_dsn
    if ciphertext is None:
        return None
    data_key = keys.unwrap(sealed.wrapped_data_key, tenant_context(sealed.tenant_id))
    scope = CredentialScope(sealed.tenant_id, sealed.connection_id, purpose)
    return decrypt(ciphertext, data_key, scope)
