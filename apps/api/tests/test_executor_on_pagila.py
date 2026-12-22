"""Ingestion, a question and a write, end to end through Celery, with every customer-database
call made by an executor task on the local Pagila.

The test process plays the API: it holds no DSN, only the sealed bytes from the platform
database, and sends them to the executor.
"""

import json
import os
import secrets
import time
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from celery.contrib.testing.worker import start_worker
from dbsay import DbSay, DbSayConfig
from dbsay.config import EgressConfig, LLMConfig
from dbsay.embeddings.fake import FakeEmbedder
from dbsay.errors import DecryptionFailed, EgressBlocked, GuardRejected, WriteConflict
from dbsay.evals.local import USERS, connect_postgres, load_settings
from dbsay.guard import GuardContext, TableRef, check
from dbsay.llm import FakeLLMClient, LLMResponse, ToolCall
from dbsay.security.crypto import LocalKeyProvider, new_data_key
from dbsay.types import Answer
from dbsay.writes.models import WriteLimits
from dbsay_api.credentials import (
    SealedConnection,
    load_sealed_connection,
    seal_dsn,
    tenant_context,
)
from dbsay_api.migrate import upgrade
from dbsay_api.platform_db import engine_for, tenant_transaction
from dbsay_api.store import PostgresStateStore
from dbsay_api.worker import executor, wire
from dbsay_api.worker.celery_app import DbSayCelery, WorkerContext, make_celery
from dbsay_api.worker.ingestion import INGEST, Ingestion
from dbsay_api.worker.jobs import CeleryJobRunner
from dbsay_api.worker.remote import RemoteAdapter, schema_read_context
from dbsay_api.worker.snapshot import SnapshotOptions
from dotenv import dotenv_values
from platform_urls import PlatformUrls
from redis import Redis
from sqlalchemy import Engine, text

pytestmark = pytest.mark.integration

FILMS_PER_CATEGORY = (
    "select c.name, count(*) as films from category c"
    " join film_category fc on fc.category_id = c.category_id group by c.name order by c.name"
)
# The executor is allowed loopback only, where the compose databases listen, on their port.
EGRESS = EgressConfig(
    allow_cidrs=("127.0.0.1/32",),
    allowed_ports=(load_settings().ports["pagila"],),
    require_tls=False,
)
SHOP = """
create schema shop;
create table shop.customer (customer_id int primary key, first_name text, active int not null);
insert into shop.customer values (1, 'MARY', 1), (2, 'PATRICIA', 1), (3, 'LINDA', 1);
grant usage on schema shop to dbsay_read, dbsay_write;
grant select on shop.customer to dbsay_read;
grant select, update on shop.customer to dbsay_write;
"""


def redis_url() -> str:
    values = {**dotenv_values(Path(__file__).parents[3] / ".env"), **os.environ}
    port = values.get("DBSAY_REDIS_PORT") or 56379
    return f"redis://:{values['DBSAY_REDIS_PASSWORD']}@127.0.0.1:{port}/0"


def dsn(role: str, database: str = "pagila", host: str = "127.0.0.1") -> str:
    settings = load_settings()
    user, password = USERS[role], settings.passwords[role]  # type: ignore[index]
    return f"postgresql://{user}:{password}@{host}:{settings.ports['pagila']}/{database}"


@pytest.fixture(scope="module")
def keys() -> LocalKeyProvider:
    return LocalKeyProvider(os.urandom(32))


@pytest.fixture(scope="module")
def engine(platform_database: PlatformUrls) -> Iterator[Engine]:
    upgrade(platform_database.owner)
    engine = engine_for(platform_database.app)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def redis() -> Redis:
    return Redis.from_url(redis_url())


@pytest.fixture(scope="module")
def app(engine: Engine, keys: LocalKeyProvider, redis: Redis) -> Iterator[DbSayCelery]:
    """One worker for both queues, with threads: the ingestion task waits on executor tasks."""
    app = make_celery(redis_url())
    ingestion = Ingestion(app, engine, redis, FakeEmbedder())
    app.context = WorkerContext(
        redis=redis, engine=engine, handlers={INGEST: ingestion}, keys=keys, egress=EGRESS
    )
    with start_worker(
        app,
        queues=["pipeline", "executor"],
        pool="threads",
        concurrency=4,
        perform_ping_check=False,
        loglevel="WARNING",
    ):
        yield app


def new_tenant(engine: Engine, keys: LocalKeyProvider) -> str:
    tenant = str(uuid4())
    with tenant_transaction(engine, tenant) as connection:
        connection.execute(
            text("insert into tenants (id, name, wrapped_data_key) values (:id, 'test', :key)"),
            {"id": tenant, "key": keys.wrap(new_data_key(), tenant_context(tenant))},
        )
    return tenant


def add_connection(
    engine: Engine, keys: LocalKeyProvider, tenant: str, read: str, write: str | None = None
) -> SealedConnection:
    connection_id = str(uuid4())
    with tenant_transaction(engine, tenant) as connection:
        values = {
            "id": connection_id,
            "tenant": tenant,
            "read": seal_dsn(connection, keys, tenant, connection_id, "read", read),
            "write": seal_dsn(connection, keys, tenant, connection_id, "write", write)
            if write
            else None,
        }
        connection.execute(
            text(
                "insert into connections"
                " (id, tenant_id, name, dialect, read_dsn_enc, write_dsn_enc, status)"
                " values (:id, :tenant, 'pagila', 'postgres', :read, :write, 'ready')"
            ),
            values,
        )
        return load_sealed_connection(connection, tenant, connection_id)


def wait_for(jobs: CeleryJobRunner, job_id: str, timeout_s: float = 120) -> str:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        status = jobs.status(job_id)
        if not status.active:
            assert status.state == "done", status.error
            return status.message
        time.sleep(0.2)
    raise AssertionError("the ingestion job didn't finish")


@pytest.fixture(scope="module")
def ingested(
    app: DbSayCelery, engine: Engine, keys: LocalKeyProvider, redis: Redis
) -> SealedConnection:
    tenant = new_tenant(engine, keys)
    sealed = add_connection(engine, keys, tenant, dsn("read"))
    jobs = CeleryJobRunner(app, PostgresStateStore(engine, tenant), tenant, redis)
    payload = {"tenant_id": tenant, "connection_id": sealed.connection_id, "schemas": ["public"]}

    message = wait_for(jobs, jobs.submit(INGEST, payload))

    assert message.startswith("2")  # Pagila's public schema has more than 20 tables and views
    return sealed


def test_ingestion_runs_through_the_executor(engine: Engine, ingested: SealedConnection):
    store = PostgresStateStore(engine, ingested.tenant_id)
    version = store.active_version(ingested.connection_id)
    assert version is not None
    tables = {str(table.ref): table for table in store.tables(version)}

    film = {column.name: column for column in tables["public.film"].columns}
    customer = {column.name: column for column in tables["public.customer"].columns}
    assert film["rating"].distinct_values == ("G", "NC-17", "PG", "PG-13", "R")
    assert customer["email"].pii != "none"
    assert customer["email"].distinct_values is None
    assert store.relationships(version)


def test_a_second_snapshot_reads_no_values_of_unchanged_tables(
    app: DbSayCelery, engine: Engine, redis: Redis, ingested: SealedConnection
):
    store = PostgresStateStore(engine, ingested.tenant_id)
    remote = RemoteAdapter(app, redis, ingested)

    snapshot = remote.snapshot(
        ["public"], store.known_tables(ingested.connection_id).keys(), SnapshotOptions()
    )

    assert snapshot.tables
    assert snapshot.first_values == {}
    assert snapshot.distinct_values == {}


def test_a_question_is_answered_through_the_executor(
    app: DbSayCelery, engine: Engine, redis: Redis, ingested: SealedConnection
):
    store = PostgresStateStore(engine, ingested.tenant_id)
    probe = RemoteAdapter(app, redis, ingested)
    info = probe.check_connection()
    remote = RemoteAdapter(
        app, redis, ingested, schema_read_context(store, ingested.connection_id, info, 1000)
    )
    model = FakeLLMClient([complete(), submit(FILMS_PER_CATEGORY)])
    # The API never holds the customer's DSN, so the configuration names none that works.
    config = DbSayConfig(
        read_dsn="postgresql://executor.invalid/remote",  # type: ignore[arg-type]
        llm=LLMConfig(base_url="https://llm.example/v1", api_key="unused", model="scripted"),  # type: ignore[arg-type]
    )
    client = DbSay(
        config,
        remote,
        info,
        llm=model,
        embedder=FakeEmbedder(),
        store=store,
        connection_name=ingested.connection_id,
    )

    answer = client.ask("How many films are in each category?")

    assert isinstance(answer, Answer)
    assert ("Action", 149) in answer.rows


def test_the_executor_refuses_sql_that_skipped_the_guard(
    app: DbSayCelery, ingested: SealedConnection
):
    guard = GuardContext(tables={TableRef(schema="public", name="film"): {"film_id": "integer"}})
    result = app.send_task(
        executor.RUN_READ,
        args=[
            wire.sealed_to_wire(ingested),
            "delete from film",
            wire.context_to_wire(guard),
            {"statement_timeout_ms": 1000, "row_cap": 10},
        ],
    )

    with pytest.raises(GuardRejected):
        wire.unwrap(result.get(timeout=30))


def test_a_blocked_address_is_never_connected_to(
    app: DbSayCelery, engine: Engine, keys: LocalKeyProvider, redis: Redis
):
    tenant = new_tenant(engine, keys)
    sealed = add_connection(engine, keys, tenant, dsn("read", host="169.254.169.254"))

    with pytest.raises(EgressBlocked):
        RemoteAdapter(app, redis, sealed).check_connection()


def test_a_connection_moved_to_another_tenant_does_not_open(
    app: DbSayCelery, engine: Engine, keys: LocalKeyProvider, redis: Redis
):
    sealed = add_connection(engine, keys, new_tenant(engine, keys), dsn("read"))
    other = new_tenant(engine, keys)
    with tenant_transaction(engine, other) as connection:
        wrapped = connection.execute(
            text("select wrapped_data_key from tenants where id = :id"), {"id": other}
        ).scalar_one()
    moved = SealedConnection(
        other, sealed.connection_id, "postgres", bytes(wrapped), sealed.read_dsn, None
    )

    with pytest.raises(DecryptionFailed):
        RemoteAdapter(app, redis, moved).check_connection()


@pytest.fixture(scope="module")
def shop_database() -> Iterator[str]:
    name = f"dbsay_executor_test_{secrets.token_hex(6)}"
    with connect_postgres(load_settings(), "pagila", "admin") as admin:
        admin.autocommit = True
        admin.execute(f"create database {name} template template0".encode())
        try:
            yield name
        finally:
            admin.execute(f"drop database {name} with (force)".encode())


@pytest.fixture
def shop(
    app: DbSayCelery,
    engine: Engine,
    keys: LocalKeyProvider,
    redis: Redis,
    shop_database: str,
) -> RemoteAdapter:
    with _admin(shop_database) as connection:
        connection.execute(b"drop schema if exists shop cascade;" + SHOP.encode())
    sealed = add_connection(
        engine,
        keys,
        new_tenant(engine, keys),
        dsn("read", shop_database),
        dsn("write", shop_database),
    )
    return RemoteAdapter(app, redis, sealed)


def _admin(database: str) -> psycopg.Connection:
    settings = load_settings()
    return psycopg.connect(
        host="127.0.0.1",
        port=settings.ports["pagila"],
        dbname=database,
        user=USERS["admin"],
        password=settings.passwords["admin"],
        autocommit=True,
    )


SHOP_CONTEXT = GuardContext(
    tables={
        TableRef(schema="shop", name="customer"): {
            "customer_id": "integer",
            "first_name": "text",
            "active": "integer",
        }
    },
    primary_keys={TableRef(schema="shop", name="customer"): ("customer_id",)},
    mode="read_write",
    default_schema="shop",
)
DEACTIVATE = "update customer set active = 0 where customer_id = 3"


def active(database: str) -> list[int]:
    with _admin(database) as connection:
        rows = connection.execute(b"select active from shop.customer order by 1, customer_id")
        return [row[0] for row in rows]


def test_a_write_is_previewed_and_run_through_the_executor(shop: RemoteAdapter, shop_database: str):
    guarded = check(DEACTIVATE, SHOP_CONTEXT).guarded
    assert guarded is not None
    limits = WriteLimits()
    preview, ids_hash = shop.preview_write(guarded, SHOP_CONTEXT, limits)
    recorded: list[str] = []

    transaction = shop.run_write(
        guarded,
        SHOP_CONTEXT,
        expected_rows=preview.affected_rows,
        expected_ids=ids_hash,
        limits=limits,
        before_commit=recorded.append,
    )

    assert preview.affected_rows == 1
    assert recorded == [transaction]
    assert active(shop_database) == [0, 1, 1]


def test_a_write_the_api_could_not_record_is_rolled_back(shop: RemoteAdapter, shop_database: str):
    guarded = check(DEACTIVATE, SHOP_CONTEXT).guarded
    assert guarded is not None
    limits = WriteLimits()
    preview, ids_hash = shop.preview_write(guarded, SHOP_CONTEXT, limits)

    def store_is_down(transaction_id: str) -> None:
        raise RuntimeError("the platform database is down")

    with pytest.raises(RuntimeError):
        shop.run_write(
            guarded,
            SHOP_CONTEXT,
            expected_rows=preview.affected_rows,
            expected_ids=ids_hash,
            limits=limits,
            before_commit=store_is_down,
        )
    time.sleep(0.5)  # the executor rolls back as soon as it reads the stop
    assert active(shop_database) == [1, 1, 1]


def test_a_write_whose_rows_changed_is_refused(shop: RemoteAdapter, shop_database: str):
    guarded = check(DEACTIVATE, SHOP_CONTEXT).guarded
    assert guarded is not None
    limits = WriteLimits()
    preview, _ = shop.preview_write(guarded, SHOP_CONTEXT, limits)

    with pytest.raises(WriteConflict):
        shop.run_write(
            guarded,
            SHOP_CONTEXT,
            expected_rows=preview.affected_rows,
            expected_ids="not the hash of these rows",
            limits=limits,
            before_commit=lambda _: None,
        )
    assert active(shop_database) == [1, 1, 1]


def complete() -> str:
    return json.dumps({"status": "complete", "assumptions": []})


def submit(sql: str) -> LLMResponse:
    arguments = json.dumps({"sql": sql, "explanation": "From the category and film tables."})
    return LLMResponse(tool_calls=(ToolCall(id="c1", name="submit_sql", arguments=arguments),))
