"""The Postgres store passes the same contract as the SDK's SQLite store, inside one tenant."""

from collections.abc import Iterator
from uuid import uuid4

import pytest
from contract.store_contract import Clock, MakeStore, StoreContract, request
from dbsay.writes.models import WriteState
from dbsay_api.migrate import upgrade
from dbsay_api.platform_db import engine_for, tenant_transaction
from dbsay_api.store import PostgresStateStore
from platform_urls import PlatformUrls
from sqlalchemy import Engine, text

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def engine(platform_database: PlatformUrls) -> Iterator[Engine]:
    upgrade(platform_database.owner)
    engine = engine_for(platform_database.app)
    yield engine
    engine.dispose()


def new_tenant(engine: Engine) -> str:
    tenant = str(uuid4())
    with tenant_transaction(engine, tenant) as connection:
        connection.execute(
            text("insert into tenants (id, name, wrapped_data_key) values (:id, 'test', '\\x00')"),
            {"id": tenant},
        )
    return tenant


class TestContract(StoreContract):
    @pytest.fixture
    def make_store(self, engine: Engine) -> MakeStore:
        # A tenant per test, so tests in one database don't see each other's rows.
        tenant = new_tenant(engine)
        return lambda clock: PostgresStateStore(engine, tenant, clock)


def test_one_tenant_never_sees_anothers_state(engine: Engine):
    ours = PostgresStateStore(engine, new_tenant(engine), Clock())
    theirs = PostgresStateStore(engine, new_tenant(engine), Clock())
    version = ours.create_version("pagila")
    ours.activate(version)
    ours.create_write(request())

    assert theirs.active_version("pagila") is None
    assert theirs.write("w1") is None
    assert theirs.audit_events("w1") == []
    assert theirs.tables(version) == []
    assert not theirs.transition_write(
        "w1", WriteState.PREVIEWED, WriteState.REJECTED, actor="mallory"
    )
    assert ours.write("w1").state == WriteState.PREVIEWED  # type: ignore[union-attr]


def test_tenants_can_use_the_same_ids(engine: Engine):
    ours = PostgresStateStore(engine, new_tenant(engine), Clock())
    theirs = PostgresStateStore(engine, new_tenant(engine), Clock())

    for store in (ours, theirs):
        store.create_write(request())  # same id and idempotency key
        store.activate(store.create_version("pagila"))

    assert ours.active_version("pagila") != theirs.active_version("pagila")
