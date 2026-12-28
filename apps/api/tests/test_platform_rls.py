"""Row-level security on the platform database: one tenant can never reach another's rows."""

from collections.abc import Iterator
from uuid import uuid4

import pytest
from dbsay_api.migrate import downgrade, upgrade
from dbsay_api.platform_db import engine_for, tenant_transaction
from platform_urls import PlatformUrls
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError, ProgrammingError

pytestmark = pytest.mark.integration

TENANT_A = str(uuid4())
TENANT_B = str(uuid4())
USER = str(uuid4())
PLATFORM_TABLES = {
    "alembic_version", "users", "tenants", "memberships", "connections", "schema_versions",
    "db_tables", "relationships", "chunks", "ingestion_jobs", "glossary_terms",
    "verified_queries", "table_permissions", "conversations", "messages", "write_requests",
    "audit_log", "traces", "usage_daily", "invites", "conversation_turns",
    "sql_history", "saved_queries", "dashboards",
}  # fmt: skip


@pytest.fixture(scope="module")
def app_engine(platform_database: PlatformUrls) -> Iterator[Engine]:
    upgrade(platform_database.owner)
    engine = engine_for(platform_database.app)
    with engine.begin() as connection:
        connection.execute(
            text("insert into users (id, github_id) values (:id, '1001')"), {"id": USER}
        )
    for tenant in (TENANT_A, TENANT_B):
        with tenant_transaction(engine, tenant) as connection:
            connection.execute(
                text(
                    "insert into tenants (id, name, wrapped_data_key) values (:id, :name, '\\x00')"
                ),
                {"id": tenant, "name": f"tenant {tenant[:4]}"},
            )
            connection.execute(
                text("insert into memberships (tenant_id, user_id, role) values (:t, :u, 'admin')"),
                {"t": tenant, "u": USER},
            )
    yield engine
    engine.dispose()


def add_connection(engine: Engine, tenant: str, name: str = "pagila") -> str:
    connection_id = str(uuid4())
    with tenant_transaction(engine, tenant) as connection:
        connection.execute(
            text(
                "insert into connections (id, tenant_id, name, dialect, read_dsn_enc, status)"
                " values (:id, :t, :name, 'postgres', '\\x01', 'ready')"
            ),
            {"id": connection_id, "t": tenant, "name": name},
        )
    return connection_id


def visible_connections(engine: Engine, tenant: str | None) -> set[str]:
    with tenant_transaction(engine, tenant) as connection:
        return {str(row.id) for row in connection.execute(text("select id from connections"))}


def test_a_tenant_sees_only_its_own_rows(app_engine: Engine):
    mine = add_connection(app_engine, TENANT_A)

    assert mine in visible_connections(app_engine, TENANT_A)
    assert mine not in visible_connections(app_engine, TENANT_B)


def test_a_forged_tenant_id_can_not_be_written(app_engine: Engine):
    with pytest.raises(ProgrammingError, match="row-level security"):  # noqa: SIM117
        with tenant_transaction(app_engine, TENANT_B) as connection:
            connection.execute(
                text(
                    "insert into connections (id, tenant_id, name, dialect, read_dsn_enc, status)"
                    " values (:id, :t, 'stolen', 'postgres', '\\x01', 'ready')"
                ),
                {"id": str(uuid4()), "t": TENANT_A},
            )


def test_another_tenants_rows_can_not_be_changed_or_deleted(app_engine: Engine):
    theirs = add_connection(app_engine, TENANT_A)

    with tenant_transaction(app_engine, TENANT_B) as connection:
        updated = connection.execute(
            text("update connections set name = 'mine now' where id = :id"), {"id": theirs}
        )
        deleted = connection.execute(text("delete from connections where id = :id"), {"id": theirs})

    assert updated.rowcount == 0
    assert deleted.rowcount == 0
    assert theirs in visible_connections(app_engine, TENANT_A)


def test_a_row_can_not_be_moved_to_another_tenant(app_engine: Engine):
    mine = add_connection(app_engine, TENANT_A)

    with pytest.raises(ProgrammingError, match="row-level security"):  # noqa: SIM117
        with tenant_transaction(app_engine, TENANT_A) as connection:
            connection.execute(
                text("update connections set tenant_id = :b where id = :id"),
                {"b": TENANT_B, "id": mine},
            )


def test_without_a_tenant_nothing_is_visible(app_engine: Engine):
    add_connection(app_engine, TENANT_A)

    assert visible_connections(app_engine, None) == set()


def test_a_raw_connection_without_the_setting_sees_nothing(app_engine: Engine):
    add_connection(app_engine, TENANT_A)

    with app_engine.connect() as connection:
        rows = connection.execute(text("select count(*) from connections")).scalar_one()

    assert rows == 0


def test_the_tenant_setting_does_not_outlive_its_transaction(app_engine: Engine):
    add_connection(app_engine, TENANT_A)
    visible_connections(app_engine, TENANT_A)

    # Same pool, likely the same server connection: the setting must be gone.
    with app_engine.connect() as connection:
        setting = connection.execute(text("select app_tenant()")).scalar_one()

    assert setting is None


def test_a_person_sees_their_memberships_in_every_tenant(app_engine: Engine):
    with tenant_transaction(app_engine, None, USER) as connection:
        tenants = {
            str(row.tenant_id)
            for row in connection.execute(text("select tenant_id from memberships"))
        }

    assert tenants == {TENANT_A, TENANT_B}


def test_the_audit_log_is_append_only(app_engine: Engine):
    with tenant_transaction(app_engine, TENANT_A) as connection:
        connection.execute(
            text(
                "insert into audit_log (tenant_id, actor, action, details)"
                " values (:t, 'u', 'approve', '{}')"
            ),
            {"t": TENANT_A},
        )
    for statement in ("update audit_log set action = 'nothing'", "delete from audit_log"):
        with pytest.raises(ProgrammingError, match="permission denied"):  # noqa: SIM117
            with tenant_transaction(app_engine, TENANT_A) as connection:
                connection.execute(text(statement))


def test_the_app_role_can_not_get_around_the_policies(app_engine: Engine):
    with app_engine.connect() as connection:
        role = connection.execute(
            text("select rolsuper, rolbypassrls from pg_roles where rolname = current_user")
        ).one()
        owns = connection.execute(
            text(
                "select count(*) from pg_tables"
                " where schemaname = 'public' and tableowner = current_user"
            )
        ).scalar_one()

    assert (role.rolsuper, role.rolbypassrls) == (False, False)
    assert owns == 0


def test_the_app_role_can_not_change_the_schema(app_engine: Engine):
    with pytest.raises(DBAPIError, match=r"permission denied|must be owner"):  # noqa: SIM117
        with app_engine.begin() as connection:
            connection.execute(text("alter table connections disable row level security"))


def test_every_table_with_a_tenant_has_a_forced_policy(app_engine: Engine):
    with app_engine.connect() as connection:
        unprotected = (
            connection.execute(
                text(
                    """
                select c.relname from pg_class c
                join pg_namespace n on n.oid = c.relnamespace
                where n.nspname = 'public' and c.relkind = 'r'
                  and (c.relname = 'tenants' or exists (
                      select 1 from pg_attribute a
                      where a.attrelid = c.oid and a.attname = 'tenant_id'))
                  and not (c.relrowsecurity and c.relforcerowsecurity
                           and exists (select 1 from pg_policy p where p.polrelid = c.oid))
                """
                )
            )
            .scalars()
            .all()
        )

    assert unprotected == []


def test_the_migrations_go_down_and_up_again(platform_database: PlatformUrls, app_engine: Engine):
    app_engine.dispose()
    downgrade(platform_database.owner)
    upgrade(platform_database.owner)

    with app_engine.connect() as connection:
        tables = set(
            connection.execute(
                text("select tablename from pg_tables where schemaname = 'public'")
            ).scalars()
        )

    assert tables == PLATFORM_TABLES
