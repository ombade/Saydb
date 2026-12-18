"""Find out whether a credential can do more than read, and how to replace it if so.

The select-only role is the real safety boundary (PRD section 5), so this asks the database what
the credential may do. It never tries a write to see what happens.
"""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

import psycopg

from dbsay.quoting import quote_identifier

if TYPE_CHECKING:
    import pymysql

NEW_ROLE = "dbsay_read"
EXAMPLES = 3


@dataclass(frozen=True)
class PrivilegeReport:
    """`reasons` is empty when the credential can only read. Otherwise `fix_script` makes one."""

    user: str
    reasons: tuple[str, ...]
    fix_script: str | None

    @property
    def safe(self) -> bool:
        return not self.reasons


# ---- Postgres

# MEMBER also covers roles the user would first have to SET ROLE to.
ROLE_ATTRIBUTES = """
select string_agg(distinct case when rolsuper then 'is a superuser' end, ''),
       string_agg(distinct case when rolcreaterole then 'can create roles' end, ''),
       string_agg(distinct case when rolcreatedb then 'can create databases' end, ''),
       string_agg(distinct case when rolreplication then 'can start replication' end, ''),
       string_agg(distinct case when rolbypassrls then 'bypasses row-level security' end, '')
from pg_catalog.pg_roles
where pg_catalog.pg_has_role(current_user, oid, 'MEMBER')
"""

POWERFUL_ROLES = {
    "pg_read_server_files": "can read server files",
    "pg_write_server_files": "can write server files",
    "pg_execute_server_program": "can run programs on the server",
    "pg_write_all_data": "can write to every table",
    "pg_signal_backend": "can stop other sessions",
}

USER_SCHEMA = "nspname not like 'pg\\_%' and nspname <> 'information_schema'"

WRITABLE_TABLES = f"""
select format('%I.%I', nspname, relname)
from pg_catalog.pg_class c join pg_catalog.pg_namespace n on n.oid = c.relnamespace
where c.relkind in ('r', 'p', 'v', 'm', 'f') and {USER_SCHEMA}
  and (pg_catalog.has_table_privilege(c.oid, 'INSERT, UPDATE, DELETE, TRUNCATE')
       or pg_catalog.has_any_column_privilege(c.oid, 'INSERT, UPDATE'))
order by 1
"""  # noqa: S608 - no outside input

# case forces the order: Postgres may otherwise call has_sequence_privilege on a table and fail.
WRITABLE_SEQUENCES = f"""
select format('%I.%I', nspname, relname)
from pg_catalog.pg_class c join pg_catalog.pg_namespace n on n.oid = c.relnamespace
where {USER_SCHEMA}
  and case when c.relkind = 'S'
           then pg_catalog.has_sequence_privilege(c.oid, 'USAGE, UPDATE') end
order by 1
"""  # noqa: S608 - no outside input

CREATABLE_SCHEMAS = f"""
select quote_ident(nspname) from pg_catalog.pg_namespace
where {USER_SCHEMA} and pg_catalog.has_schema_privilege(oid, 'CREATE')
order by 1
"""  # noqa: S608 - no outside input


def check_postgres(
    connection: psycopg.Connection, schemas: list[str] | None = None
) -> PrivilegeReport:
    """Check the connected user. `schemas` limits the fix script; the default is all of them."""
    row = connection.execute("select current_user, current_database()").fetchone()
    assert row is not None  # noqa: S101 - always one row
    user, database = row

    attributes = connection.execute(ROLE_ATTRIBUTES).fetchone() or ()
    reasons = [reason for reason in attributes if reason]
    granted = connection.execute(
        "select rolname from pg_catalog.pg_roles where rolname = any(%s)"
        " and pg_catalog.pg_has_role(current_user, oid, 'MEMBER') order by 1",
        [list(POWERFUL_ROLES)],
    ).fetchall()
    reasons += [f"{POWERFUL_ROLES[name]} ({name})" for (name,) in granted]
    reasons += _listed(connection, WRITABLE_TABLES, "can change rows in", "tables")
    reasons += _listed(connection, WRITABLE_SEQUENCES, "can advance", "sequences")
    reasons += _listed(connection, CREATABLE_SCHEMAS, "can create objects in", "schemas")
    create = connection.execute(
        "select pg_catalog.has_database_privilege(current_database(), 'CREATE')"
    ).fetchone()
    if create == (True,):
        reasons.append("can create schemas")

    script = None
    if reasons:
        if schemas is None:
            query = f"select nspname from pg_catalog.pg_namespace where {USER_SCHEMA} order by 1"  # noqa: S608
            schemas = [name for (name,) in connection.execute(query)]
        script = postgres_fix_script(database, schemas)
    return PrivilegeReport(user=user, reasons=tuple(reasons), fix_script=script)


def _listed(connection: psycopg.Connection, query: str, verb: str, noun: str) -> list[str]:
    names = [name for (name,) in connection.execute(query.encode()).fetchall()]
    if not names:
        return []
    more = ", ..." if len(names) > EXAMPLES else ""
    return [f"{verb} {len(names)} {noun}: {', '.join(names[:EXAMPLES])}{more}"]


def postgres_fix_script(database: str, schemas: list[str], role: str = NEW_ROLE) -> str:
    """Return SQL that creates a select-only role. The password is left for the user to fill in."""
    name = quote_identifier(role, "postgres")
    lines = [
        "-- Run as an administrator, then use this role as the read credential.",
        f"create role {name} login password '<choose a password>';",
        f"grant connect on database {quote_identifier(database, 'postgres')} to {name};",
    ]
    for schema in (quote_identifier(schema, "postgres") for schema in schemas):
        lines += [
            f"grant usage on schema {schema} to {name};",
            f"grant select on all tables in schema {schema} to {name};",
            "-- Covers tables created later by the user who runs this line.",
            f"alter default privileges in schema {schema} grant select on tables to {name};",
        ]
    return "\n".join(lines) + "\n"


# ---- MySQL

READ_PRIVILEGES = {"USAGE", "SELECT", "SHOW VIEW", "SHOW DATABASES"}
GRANT_LINE = re.compile(
    r"^GRANT (?P<privileges>.+?) ON (?P<target>.+?) TO .+?(?P<option> WITH GRANT OPTION)?$"
)
COLUMN_LIST = re.compile(r"\s*\([^)]*\)")
SYSTEM_SCHEMAS = ("mysql", "information_schema", "performance_schema", "sys")


def check_mysql(
    connection: "pymysql.Connection", schemas: list[str] | None = None
) -> PrivilegeReport:
    """Check the connected user. `schemas` limits the fix script; the default is all of them."""
    with connection.cursor() as cursor:
        cursor.execute("select current_user()")
        (user,) = cursor.fetchone() or ("unknown",)
        cursor.execute("show grants for current_user()")
        reasons = tuple(
            reason for (line,) in cursor.fetchall() for reason in parse_mysql_grant(line)
        )
        script = None
        if reasons:
            if schemas is None:
                cursor.execute("show databases")
                schemas = [name for (name,) in cursor.fetchall() if name not in SYSTEM_SCHEMAS]
            script = mysql_fix_script(schemas)
    return PrivilegeReport(user=user, reasons=reasons, fix_script=script)


def parse_mysql_grant(line: str) -> list[str]:
    """Return what is unsafe about one line of SHOW GRANTS. Lines it can't read count as unsafe."""
    if line.startswith("REVOKE "):
        return []  # a partial revoke only takes privileges away
    match = GRANT_LINE.match(line)
    if match is None:
        # GRANT `role`@`%` TO `user`@`%` has no ON. What the role may do isn't listed here.
        return ["has a role or grant that can't be checked; grant the privileges directly"]
    privileges = [
        name.strip() for name in COLUMN_LIST.sub("", match["privileges"]).upper().split(",")
    ]
    target = match["target"].replace("`", "")
    reasons = []
    extra = [name for name in privileges if name not in READ_PRIVILEGES]
    if extra:
        more = ", ..." if len(extra) > EXAMPLES else ""
        reasons.append(f"has {', '.join(extra[:EXAMPLES])}{more} on {target}")
    if "SELECT" in privileges and (target == "*.*" or target.startswith("mysql.")):
        reasons.append(f"can read the password hashes in mysql.user (SELECT on {target})")
    if match["option"]:
        reasons.append(f"can pass on its privileges on {target}")
    return reasons


def mysql_fix_script(schemas: list[str], role: str = NEW_ROLE) -> str:
    """Return SQL that creates a select-only user. The password is left for the user to fill in."""
    user = f"{quote_identifier(role, 'mysql')}@'%'"
    lines = [
        "-- Run as an administrator, then use this user as the read credential.",
        f"create user {user} identified by '<choose a password>';",
    ]
    # _ and % are wildcards in a database-level grant, so an unescaped my_app also matches myXapp.
    for schema in schemas:
        pattern = quote_identifier(re.sub(r"([_%])", r"\\\1", schema), "mysql")
        lines.append(f"grant select, show view on {pattern}.* to {user};")
    return "\n".join(lines) + "\n"
