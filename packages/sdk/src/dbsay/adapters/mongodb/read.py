"""Run and explain checked pipelines (LLD 9.7, 22.4)."""

import json
import time
from itertools import islice
from typing import TYPE_CHECKING, Any

import pymongo
from bson.errors import BSONError
from pymongo.errors import PyMongoError

from dbsay.adapters.base import ExplainResult, ReadLimits, ReadResult
from dbsay.adapters.mongodb.flatten import flatten, plain
from dbsay.adapters.mongodb.introspect import failed
from dbsay.adapters.mongodb.values import decode
from dbsay.adapters.sql.common import timeout_error
from dbsay.errors import DbSayError, QueryFailed
from dbsay.guard import GuardedQuery

if TYPE_CHECKING:
    from pymongo import MongoClient
    from pymongo.synchronous.client_session import ClientSession

    Client = MongoClient[dict[str, Any]]

NO_DISK = "QueryExceededMemoryLimitNoDiskUseAllowed"
# $year and the like have no error name of their own on text, only a number: "Location5157904".
WRONG_TYPE = ("ConversionFailure", "TypeMismatch", "Location")


def check_is_read(guarded: GuardedQuery) -> None:
    """Raises TypeError for anything the guard didn't approve as a read on MongoDB."""
    if not isinstance(guarded, GuardedQuery) or guarded.kind != "read":
        raise TypeError("only a GuardedQuery read can run here")
    if guarded.dialect != "mongodb":
        raise TypeError(f"this query was checked for {guarded.dialect}, not for this connection")


def run_pipeline(client: "Client", guarded: GuardedQuery, limits: ReadLimits) -> ReadResult:
    """Raises QueryTimeout, or QueryFailed with the kind of error and none of the server's text."""
    started = time.monotonic()
    found = fetch(client, guarded, limits)
    columns, rows = flatten(found[: limits.row_cap])
    return ReadResult(
        columns=columns,
        rows=rows,
        truncated=len(found) > limits.row_cap,
        elapsed_ms=(time.monotonic() - started) * 1000,
    )


def fetch(
    client: "Client",
    guarded: GuardedQuery,
    limits: ReadLimits,
    session: "ClientSession | None" = None,
) -> list[dict[str, Any]]:
    """The documents as the driver gives them, one more than the row cap if there are more."""
    check_is_read(guarded)
    query = json.loads(guarded.sql)
    found: list[dict[str, Any]] | DbSayError
    try:
        # One limit for the whole read. The driver sends what is left of it as maxTimeMS and stops
        # waiting when it is over, also when the server doesn't answer any more.
        with (
            pymongo.timeout(limits.statement_timeout_ms / 1000),
            client[guarded.default_schema][query["collection"]].aggregate(
                decode(query["pipeline"]), session=session, allowDiskUse=False
            ) as cursor,
        ):
            found = list(islice(cursor, limits.row_cap + 1))
    except (PyMongoError, BSONError) as error:
        found = _translate(error, limits)
    if isinstance(found, DbSayError):
        raise found  # not in the except block, which would attach the server's own text
    return found


def explain_pipeline(client: "Client", guarded: GuardedQuery, limits: ReadLimits) -> ExplainResult:
    """The chosen plan. MongoDB gives no row estimate and no cost."""
    check_is_read(guarded)
    query = json.loads(guarded.sql)
    command = {
        "aggregate": query["collection"],
        "pipeline": decode(query["pipeline"]),
        "cursor": {},
        "allowDiskUse": False,
    }
    plan: dict[str, Any] | DbSayError
    try:
        with pymongo.timeout(limits.statement_timeout_ms / 1000):
            plan = client[guarded.default_schema].command(
                "explain", command, verbosity="queryPlanner"
            )
    except (PyMongoError, BSONError) as error:
        plan = _translate(error, limits)
    if isinstance(plan, DbSayError):
        raise plan
    # The rest names the server, its version and its settings.
    shown = {key: value for key, value in plan.items() if key in ("queryPlanner", "stages")}
    return ExplainResult(plan=json.dumps(plain(shown), default=str), estimated_rows=None, cost=None)


def _translate(error: PyMongoError | BSONError, limits: ReadLimits) -> DbSayError:
    if isinstance(error, BSONError):
        return QueryFailed(f"the result can't be read ({type(error).__name__})")
    if error.timeout:
        return timeout_error(limits)
    failure = failed("the query failed", error)
    if NO_DISK in failure.message:
        failure.hint = "It sorts or groups too much at once. Narrow it, for example to one month."
    elif any(f"({name}" in failure.message for name in WRONG_TYPE):
        failure.hint = (
            "A field probably holds another type in some documents, such as a date stored as text."
            " $convert with onError handles both."
        )
    return failure
