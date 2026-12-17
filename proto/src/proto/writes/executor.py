"""Run an approved write in one transaction, if it still affects the same rows (LLD 11.3)."""

from collections.abc import Callable

import psycopg
from dbsay.errors import DbSayError, WriteConflict, WriteOutcomeUnknown
from dbsay.guard import GuardContext, GuardedQuery
from dbsay.guard.writes import ParsedWrite, key_select

from proto.writes.database import translate
from proto.writes.hashing import hash_ids
from proto.writes.models import WriteLimits
from proto.writes.preview import guarded_select


def run_write(
    connection: psycopg.Connection,
    guarded: GuardedQuery,
    write: ParsedWrite,
    context: GuardContext,
    *,
    expected_rows: int,
    expected_ids: str,
    limits: WriteLimits,
    before_commit: Callable[[str], None],
) -> str:
    """Run the write and commit it. Return the transaction id, as txid_status() takes it.

    Needs a new connection made with the write credential, and closes it. Every error means that
    nothing was changed, except WriteOutcomeUnknown: then the connection was lost during COMMIT.
    `before_commit` gets the transaction id. If it raises, nothing is committed.
    """
    if not isinstance(guarded, GuardedQuery) or guarded.kind != "write":
        raise TypeError("run_write only accepts a GuardedQuery write")
    failure: DbSayError | None
    try:
        _start(connection, guarded, limits)
        if write.kind != "insert":
            _lock_and_compare(connection, write, context, expected_rows, expected_ids)
        changed = connection.execute(guarded.sql.encode()).rowcount
        if changed != expected_rows:
            raise WriteConflict(
                f"the write changed {changed} rows, but the preview showed {expected_rows}",
                hint="Nothing was changed. Preview the write again.",
            )
        transaction_id = _transaction_id(connection)
        before_commit(transaction_id)
        failure = _commit(connection, limits)
    except psycopg.Error as error:
        failure = translate(error, limits)
    finally:
        connection.close()  # rolls back unless the commit went through
    if failure is not None:
        raise failure
    return transaction_id


def _start(connection: psycopg.Connection, guarded: GuardedQuery, limits: WriteLimits) -> None:
    # In autocommit mode each statement would be final, and there would be nothing to roll back.
    connection.autocommit = False
    connection.read_only = False
    # All statements see the same data. In READ COMMITTED, a change to another table that the
    # WHERE clause reads could swap one row for another after the comparison, with the same count.
    connection.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
    connection.execute(
        "select set_config('search_path', quote_ident(%s), true),"
        " set_config('lock_timeout', %s, true),"
        " set_config('statement_timeout', %s, true),"
        " set_config('idle_in_transaction_session_timeout', %s, true)",
        [
            guarded.default_schema,
            str(limits.lock_timeout_ms),
            str(limits.statement_timeout_ms),
            str(limits.statement_timeout_ms),
        ],
    )


def _lock_and_compare(
    connection: psycopg.Connection,
    write: ParsedWrite,
    context: GuardContext,
    expected_rows: int,
    expected_ids: str,
) -> None:
    # One row more than expected is enough to see that the set is different.
    keys = guarded_select(key_select(write), context, expected_rows)
    # The guard doesn't let a query lock rows, so the lock is added after it. It covers only the
    # target, not the tables in subqueries. Without it another session could change a row between
    # the comparison and the write.
    rows = connection.execute(f"{keys.sql} FOR UPDATE".encode()).fetchall()
    if hash_ids(write.primary_key, rows) != expected_ids:
        raise WriteConflict(
            "the affected rows changed since the preview",
            hint="Nothing was changed. Preview the write again.",
        )


def _transaction_id(connection: psycopg.Connection) -> str:
    row = connection.execute("select txid_current()::text").fetchone()
    assert row is not None  # noqa: S101 - always one row
    return str(row[0])


def _commit(connection: psycopg.Connection, limits: WriteLimits) -> DbSayError | None:
    try:
        connection.commit()
    except psycopg.Error as error:
        # An answer on a live connection is final: a deferred constraint failed, for example.
        if not connection.closed and error.sqlstate is not None:
            return translate(error, limits)
        return WriteOutcomeUnknown(
            "the connection was lost during COMMIT, so the write may or may not have been saved",
            hint="Check the transaction id in the request with txid_status() before trying again.",
        )
    return None
