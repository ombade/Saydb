"""Stored connection strings open only in the row, tenant and purpose they were sealed for."""

import os
from collections.abc import Iterator
from uuid import uuid4

import pytest
from dbsay.errors import DecryptionFailed
from dbsay.security.crypto import LocalKeyProvider, new_data_key
from dbsay_api.credentials import open_dsn, seal_dsn, tenant_context
from dbsay_api.migrate import upgrade
from dbsay_api.platform_db import engine_for, tenant_transaction
from dbsay_api.rotate_master_key import rotate
from platform_urls import PlatformUrls
from sqlalchemy import Engine, create_engine, text

pytestmark = pytest.mark.integration

DSN = "postgresql://dbsay_read:hunter2@db.example.com/pagila"  # gitleaks:allow


@pytest.fixture(scope="module")
def engine(platform_database: PlatformUrls) -> Iterator[Engine]:
    upgrade(platform_database.owner)
    engine = engine_for(platform_database.app)
    yield engine
    engine.dispose()


def new_tenant(engine: Engine, keys: LocalKeyProvider) -> str:
    tenant = str(uuid4())
    with tenant_transaction(engine, tenant) as connection:
        connection.execute(
            text("insert into tenants (id, name, wrapped_data_key) values (:id, 'test', :key)"),
            {"id": tenant, "key": keys.wrap(new_data_key(), tenant_context(tenant))},
        )
    return tenant


def sealed_connection(engine: Engine, keys: LocalKeyProvider, tenant: str) -> tuple[str, bytes]:
    connection_id = str(uuid4())
    with tenant_transaction(engine, tenant) as connection:
        sealed = seal_dsn(connection, keys, tenant, connection_id, "read", DSN)
        connection.execute(
            text(
                "insert into connections (id, tenant_id, name, dialect, read_dsn_enc, status)"
                " values (:id, :tenant, 'pagila', 'postgres', :dsn, 'ready')"
            ),
            {"id": connection_id, "tenant": tenant, "dsn": sealed},
        )
    return connection_id, sealed


@pytest.fixture
def keys() -> LocalKeyProvider:
    return LocalKeyProvider(os.urandom(32))


def test_a_dsn_opens_where_it_was_sealed(engine: Engine, keys: LocalKeyProvider):
    tenant = new_tenant(engine, keys)
    connection_id, sealed = sealed_connection(engine, keys, tenant)

    with tenant_transaction(engine, tenant) as connection:
        assert open_dsn(connection, keys, tenant, connection_id, "read", sealed) == DSN


def test_the_stored_bytes_do_not_hold_the_dsn(engine: Engine, keys: LocalKeyProvider):
    _, sealed = sealed_connection(engine, keys, new_tenant(engine, keys))

    assert b"hunter2" not in sealed
    assert b"db.example.com" not in sealed


def test_a_dsn_moved_to_another_connection_does_not_open(engine: Engine, keys: LocalKeyProvider):
    tenant = new_tenant(engine, keys)
    _, sealed = sealed_connection(engine, keys, tenant)
    other, _ = sealed_connection(engine, keys, tenant)

    with tenant_transaction(engine, tenant) as connection:
        connection.execute(
            text("update connections set read_dsn_enc = :dsn where id = :id"),
            {"dsn": sealed, "id": other},
        )
        moved = connection.execute(
            text("select read_dsn_enc from connections where id = :id"), {"id": other}
        ).scalar_one()
        with pytest.raises(DecryptionFailed):
            open_dsn(connection, keys, tenant, other, "read", bytes(moved))


def test_a_read_dsn_does_not_open_as_the_write_dsn(engine: Engine, keys: LocalKeyProvider):
    tenant = new_tenant(engine, keys)
    connection_id, sealed = sealed_connection(engine, keys, tenant)

    with tenant_transaction(engine, tenant) as connection, pytest.raises(DecryptionFailed):
        open_dsn(connection, keys, tenant, connection_id, "write", sealed)


def test_a_dsn_does_not_open_in_another_tenant(engine: Engine, keys: LocalKeyProvider):
    ours, theirs = new_tenant(engine, keys), new_tenant(engine, keys)
    connection_id, sealed = sealed_connection(engine, keys, ours)

    with tenant_transaction(engine, theirs) as connection, pytest.raises(DecryptionFailed):
        open_dsn(connection, keys, theirs, connection_id, "read", sealed)


def keep_only(platform_database: PlatformUrls, *tenants: str) -> None:
    """Rotation covers every tenant in the database, so drop those earlier tests left."""
    admin = create_engine(platform_database.admin)
    try:
        with admin.begin() as connection:
            connection.execute(
                text("delete from tenants where not (id = any(cast(:keep as uuid[])))"),
                {"keep": list(tenants)},
            )
    finally:
        admin.dispose()


def test_rotation_moves_every_tenant_to_the_new_key(
    platform_database: PlatformUrls, engine: Engine, keys: LocalKeyProvider
):
    tenant = new_tenant(engine, keys)
    connection_id, sealed = sealed_connection(engine, keys, tenant)
    keep_only(platform_database, tenant)
    new_keys = LocalKeyProvider(os.urandom(32))

    assert rotate(platform_database.admin, keys, new_keys) == 1

    with tenant_transaction(engine, tenant) as connection:
        assert open_dsn(connection, new_keys, tenant, connection_id, "read", sealed) == DSN
        with pytest.raises(DecryptionFailed):
            open_dsn(connection, keys, tenant, connection_id, "read", sealed)


def test_rotation_changes_nothing_if_one_key_does_not_unwrap(
    platform_database: PlatformUrls, engine: Engine, keys: LocalKeyProvider
):
    tenant = new_tenant(engine, keys)
    connection_id, sealed = sealed_connection(engine, keys, tenant)
    stranger = new_tenant(engine, LocalKeyProvider(os.urandom(32)))  # another master key
    keep_only(platform_database, tenant, stranger)

    with pytest.raises(DecryptionFailed):
        rotate(platform_database.admin, keys, LocalKeyProvider(os.urandom(32)))

    with tenant_transaction(engine, tenant) as connection:
        assert open_dsn(connection, keys, tenant, connection_id, "read", sealed) == DSN
