"""Every adapter method on Pagila and Sakila, through the egress guard as a user would connect."""

from collections.abc import Iterator
from urllib.parse import quote

import pytest
from dbsay.adapters.base import DatabaseAdapter, ReadLimits
from dbsay.adapters.registry import connection_id, open_adapter
from dbsay.config import EgressConfig
from dbsay.errors import EgressBlocked, QueryFailed, WritesDisabled
from dbsay.evals.local import USERS, SqlDatabase, load_settings
from dbsay.guard import GuardContext, GuardedQuery, check
from dbsay.models import Dialect, TableRef
from dbsay.writes.models import WriteLimits
from pydantic import SecretStr

pytestmark = pytest.mark.integration

SCHEMAS: dict[Dialect, str] = {"postgres": "public", "mysql": "sakila"}


def local() -> EgressConfig:
    ports = tuple(load_settings().ports.values())  # .env and the environment can move them
    return EgressConfig(allow_cidrs=("127.0.0.0/8",), allowed_ports=ports, require_tls=False)


def dsn(database: SqlDatabase, role: str = "read") -> SecretStr:
    settings = load_settings()
    scheme, name = ("mysql", "sakila") if database == "sakila" else ("postgresql", database)
    user = USERS[role]  # type: ignore[index]
    password = quote(settings.passwords[role], safe="")  # type: ignore[index]
    port = settings.ports[database]
    return SecretStr(f"{scheme}://{user}:{password}@127.0.0.1:{port}/{name}")


@pytest.fixture(params=["pagila", "sakila"])
def adapter(request: pytest.FixtureRequest) -> Iterator[DatabaseAdapter]:
    adapter = open_adapter(dsn(request.param), None, local())
    yield adapter
    adapter.close()


def guarded(adapter: DatabaseAdapter, sql: str) -> GuardedQuery:
    schema = SCHEMAS[adapter.dialect]
    film = TableRef(schema=schema, name="film")
    context = GuardContext(
        tables={film: {"film_id": "integer", "title": "text", "rating": "text"}},
        default_schema=schema,
        dialect=adapter.dialect,
    )
    decision = check(sql, context)
    assert decision.guarded is not None, decision.reasons
    return decision.guarded


def test_connection_details(adapter: DatabaseAdapter):
    info = adapter.check_connection()
    assert info.dialect == adapter.dialect
    assert info.user.startswith("dbsay_read")
    assert info.default_schema == SCHEMAS[adapter.dialect]
    assert info.server_version[0].isdigit()


def test_the_read_credential_is_clean(adapter: DatabaseAdapter):
    report = adapter.check_privileges()
    assert report.safe, report.reasons


def test_a_source_reads_tables_values_and_overlaps(adapter: DatabaseAdapter):
    schema = SCHEMAS[adapter.dialect]
    with adapter.source([schema]) as source:
        tables = {table.ref.name: table for table in source.tables()}
        film = TableRef(schema=schema, name="film")
        values, rows = source.values.distinct_values(film, "rating", 10, 10_000)
        overlap = source.overlaps.count_overlap(
            TableRef(schema=schema, name="inventory"), "film_id", film, "film_id"
        )
    assert {"film", "rental", "customer"} <= set(tables)
    assert tables["film"].primary_key == ("film_id",)
    assert set(values) == {"G", "PG", "PG-13", "R", "NC-17"}
    assert rows == 1000
    assert overlap[0] == overlap[1] > 0


def test_a_read_runs_with_its_limits(adapter: DatabaseAdapter):
    result = adapter.run_read(
        guarded(adapter, "select title from film order by title"), ReadLimits(row_cap=3)
    )
    assert result.columns == ("title",)
    assert len(result.rows) == 3
    assert result.truncated


def test_only_a_guarded_read_is_accepted(adapter: DatabaseAdapter):
    with pytest.raises(TypeError, match="GuardedQuery"):
        adapter.run_read("select 1")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="GuardedQuery"):
        adapter.explain("select 1")  # type: ignore[arg-type]


def test_explain_runs_nothing_and_estimates(adapter: DatabaseAdapter):
    plan = adapter.explain(guarded(adapter, "select film_id from film where rating = 'G'"))
    assert plan.cost is not None
    assert plan.cost > 0
    if adapter.dialect == "postgres":
        assert plan.estimated_rows is not None
        assert plan.estimated_rows > 0


def test_a_database_error_is_scrubbed(adapter: DatabaseAdapter):
    query = guarded(adapter, "select title from film where film_id = (select film_id from film)")
    with pytest.raises(QueryFailed) as caught:
        adapter.run_read(query)
    assert "127.0.0.1" not in caught.value.message


def test_writes_need_a_write_credential(adapter: DatabaseAdapter):
    assert not adapter.writes_enabled
    query = guarded(adapter, "select 1")
    context = GuardContext(tables={}, dialect=adapter.dialect)
    with pytest.raises(WritesDisabled):
        adapter.preview_write(query, context, WriteLimits())


def test_mysql_has_no_writes_yet_even_with_a_write_credential():
    adapter = open_adapter(dsn("sakila"), dsn("sakila", "write"), local())
    assert not adapter.writes_enabled
    with pytest.raises(WritesDisabled, match="not supported"):
        adapter.preview_write(
            guarded(adapter, "select 1"), GuardContext(tables={}, dialect="mysql"), WriteLimits()
        )


def test_postgres_takes_a_write_credential():
    assert open_adapter(dsn("pagila"), dsn("pagila", "write"), local()).writes_enabled


@pytest.mark.parametrize("database", ["pagila", "sakila"])
def test_the_default_egress_settings_refuse_a_local_database(database: SqlDatabase):
    with pytest.raises(EgressBlocked):
        open_adapter(dsn(database), None, EgressConfig())


def test_read_and_write_must_be_the_same_kind_of_database():
    with pytest.raises(Exception, match="different databases"):
        open_adapter(dsn("pagila"), dsn("sakila", "write"), local())


def test_a_connection_id_does_not_depend_on_the_password():
    first = SecretStr("postgresql://u:one@db.example.com:5432/shop")
    second = SecretStr("postgresql://u:two@db.example.com:5432/shop")
    other = SecretStr("postgresql://u:one@db.example.com:5432/other")
    assert connection_id(first) == connection_id(second) != connection_id(other)
