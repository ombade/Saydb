"""Preview and run an approved change (LLD 11.2, 11.3, 22.5)."""

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from uuid import UUID

import bson
import pymongo
from bson.errors import BSONError
from pymongo.errors import OperationFailure, PyMongoError, WriteConcernError
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

from dbsay.adapters.base import ReadLimits
from dbsay.adapters.mongodb.flatten import flatten, plain
from dbsay.adapters.mongodb.introspect import failed
from dbsay.adapters.mongodb.read import fetch
from dbsay.adapters.mongodb.values import decode
from dbsay.errors import (
    DbSayError,
    GuardRejected,
    QueryFailed,
    QueryTimeout,
    WriteConflict,
    WriteOutcomeUnknown,
    WritesDisabled,
)
from dbsay.guard import GuardContext, GuardedQuery, check
from dbsay.guard.mongo_writes import MongoWrite, parse_change
from dbsay.guard.writes import SAMPLE_COLUMNS
from dbsay.ingestion.pii import has_personal_name, has_personal_values, is_free_text
from dbsay.writes.hashing import hash_ids
from dbsay.writes.models import WriteLimits, WritePreview
from dbsay.writes.preview import shown

if TYPE_CHECKING:
    from pymongo import MongoClient
    from pymongo.synchronous.client_session import ClientSession

    Client = MongoClient[dict[str, Any]]

Document = Mapping[str, Any]
WRITE_CONFLICT = 112
DUPLICATE_KEY = 11000
VALIDATION_FAILED = 121


def check_is_change(guarded: GuardedQuery) -> None:
    """Raises TypeError for anything the guard didn't approve as a change on MongoDB."""
    if not isinstance(guarded, GuardedQuery) or guarded.kind != "write":
        raise TypeError("only a GuardedQuery write can run here")
    if guarded.dialect != "mongodb":
        raise TypeError(f"this change was checked for {guarded.dialect}, not for this connection")


# Preview


def preview_change(
    client: "Client", guarded: GuardedQuery, context: GuardContext, limits: WriteLimits
) -> tuple[WritePreview, str]:
    """Return the preview and the hash of the affected ids. Needs the read credential.

    Raises WritesDisabled on a server without transactions, GuardRejected if the change touches
    too many documents, and QueryFailed or QueryTimeout.
    """
    check_is_change(guarded)
    _check_transactions(client)
    write = parse_change(guarded)
    keys: list[Any] = []
    if write.kind == "insert":
        documents = [decode(document) for document in write.documents]
        affected = len(documents)
        samples = _whole_documents(documents[: limits.sample_rows], write, context, None)
    else:
        keys = _matching_ids(client, write, context, limits.max_rows, limits)
        affected = len(keys)
        documents = _sample(client, write, context, limits)
        samples = (
            [_changed_fields(document, write) for document in documents]
            if write.kind == "update"
            else _whole_documents(documents, write, context, SAMPLE_COLUMNS)
        )
        if write.kind == "update":
            samples = _mask_changes(samples, write, context)
    preview = WritePreview(
        affected_rows=affected, sample_rows=tuple(samples), cascades=(), triggers=()
    )
    return preview, _hash(keys)


def _check_transactions(client: "Client") -> None:
    failure: DbSayError
    try:
        hello = client.admin.command("hello")
    except PyMongoError as error:
        failure = failed("the server can't be asked about transactions", error)
    else:
        if has_transactions(hello):
            return
        failure = WritesDisabled(
            "writes need a MongoDB replica set or a sharded cluster, and this is a single server",
            hint="Only those have transactions, which are how a change is checked and undone.",
        )
    raise failure


def has_transactions(hello: Document) -> bool:
    return "setName" in hello or hello.get("msg") == "isdbgrid"


def _read_query(
    write: MongoWrite, stages: Sequence[Document], context: GuardContext, most: int
) -> GuardedQuery:
    """Send a pipeline made from the change through the guard, as a read."""
    pipeline = [{"$match": write.filter}, *stages]
    query = json.dumps({"collection": write.target.name, "pipeline": pipeline})
    decision = check(query, replace(context, mode="read_only", row_cap=most))
    if decision.guarded is None:
        raise GuardRejected(f"the write can't be previewed: {'; '.join(decision.reasons)}")
    return decision.guarded


def _matching_ids(
    client: "Client",
    write: MongoWrite,
    context: GuardContext,
    most: int,
    limits: WriteLimits,
    session: "ClientSession | None" = None,
) -> list[Any]:
    """Raises GuardRejected if there are more than `most`."""
    query = _read_query(write, [{"$project": {"_id": 1}}], context, most)
    found = fetch(client, query, ReadLimits(limits.statement_timeout_ms, most), session)
    if len(found) > most:
        raise GuardRejected(
            f"the write affects more than {most} documents, too many for a reviewed write",
            hint="Narrow the filter, or run it in batches.",
        )
    return [document["_id"] for document in found]


def _sample(
    client: "Client", write: MongoWrite, context: GuardContext, limits: WriteLimits
) -> list[dict[str, Any]]:
    stages: list[Document] = [{"$sort": {"_id": 1}}, {"$limit": limits.sample_rows}]
    query = _read_query(write, stages, context, limits.sample_rows)
    return fetch(client, query, ReadLimits(limits.statement_timeout_ms, limits.sample_rows))


def _hash(keys: Sequence[Any]) -> str:
    """As BSON, which writes every type of id in one exact way: text that looks like an ObjectId
    isn't one, and a sub-document can be an id too."""
    return hash_ids(["_id"], [[bson.encode({"_id": key}).hex()] for key in keys])


def _whole_documents(
    documents: Sequence[Document], write: MongoWrite, context: GuardContext, most: int | None
) -> list[dict[str, Any]]:
    columns, rows = flatten(documents)
    columns = columns[:most]
    masked = {
        name
        for position, name in enumerate(columns)
        if _is_personal(name, [row[position] for row in rows], write, context)
    }
    return [
        {name: _cell(value, name in masked) for name, value in zip(columns, row, strict=False)}
        for row in rows
    ]


def _changed_fields(document: Document, write: MongoWrite) -> dict[str, Any]:
    """The id, and each changed field before and after, not masked yet."""
    sample: dict[str, Any] = {"_id": plain(document["_id"])}
    for operator, changes in write.update.items():
        for path, given in changes.items():
            before = _value_at(document, path)
            after = _after(operator, before, plain(decode(given)))
            sample[path] = {"before": before, "after": after}
    return sample


def _value_at(document: Document, path: str) -> Any:  # noqa: ANN401 - any value
    found: Any = document
    for name in path.split("."):
        found = found.get(name) if isinstance(found, Mapping) else None
    return plain(found)


def _after(operator: str, before: Any, given: Any) -> Any:  # noqa: ANN401 - any value
    if operator == "$set":
        return given
    if operator == "$unset":
        return None
    if before is None:
        return given if operator == "$inc" else 0  # what the server does with a missing field
    if isinstance(before, bool) or not isinstance(before, int | float | Decimal):
        return None  # the server will refuse to calculate with it
    if isinstance(before, Decimal) or isinstance(given, Decimal):
        before, given = Decimal(str(before)), Decimal(str(given))
    return before + given if operator == "$inc" else before * given


def _mask_changes(
    samples: list[dict[str, Any]], write: MongoWrite, context: GuardContext
) -> list[dict[str, Any]]:
    masked = set()
    for name in samples[0] if samples else ():
        cells = [sample[name] for sample in samples]
        values = cells if name == "_id" else [value for cell in cells for value in cell.values()]
        if _is_personal(name, values, write, context):
            masked.add(name)
    return [
        {
            name: _cell(value, name in masked)
            if name == "_id"
            else {when: _cell(inner, name in masked) for when, inner in value.items()}
            for name, value in sample.items()
        }
        for sample in samples
    ]


def _is_personal(
    path: str, values: Sequence[object], write: MongoWrite, context: GuardContext
) -> bool:
    data_type = context.tables[write.target].get(path, "string")
    return (
        has_personal_name(write.target.name, path, data_type)
        or is_free_text(path, data_type)
        or has_personal_values([value for value in values if isinstance(value, str)])
    )


def _cell(value: Any, masked: bool) -> Any:  # noqa: ANN401 - any value
    """Arrays and objects only show their size: a field inside them could be personal."""
    if not masked and isinstance(value, list):
        return f"<{len(value)} elements>"
    if not masked and isinstance(value, Mapping):
        return f"<{len(value)} fields>"
    return shown(value, masked)


# Execution


def run_change(
    client: "Client",
    guarded: GuardedQuery,
    context: GuardContext,
    *,
    expected_rows: int,
    expected_ids: str,
    limits: WriteLimits,
    before_commit: Callable[[str], None],
) -> str:
    """Run the change in a transaction and commit it. Return the id of its session.

    Needs a new client made with the write credential. Every error means that nothing was changed,
    except WriteOutcomeUnknown: then the answer to the commit was lost. `before_commit` gets the
    session id. If it raises, nothing is committed.
    """
    check_is_change(guarded)
    write = parse_change(guarded)
    failure: DbSayError | None
    try:
        with client.start_session() as session:  # leaving it undoes what isn't committed
            session_id = str(UUID(bytes=bytes(session.session_id["id"])))
            # All statements see the same data. A document that another session changes after that
            # makes the change fail with a write conflict, so nothing has to be locked first.
            session.start_transaction(ReadConcern("snapshot"), WriteConcern("majority"))
            with pymongo.timeout(limits.statement_timeout_ms / 1000):
                if write.kind != "insert":
                    _compare(client, write, context, expected_rows, expected_ids, limits, session)
                changed = _apply(client, write, session)
            if changed != expected_rows:
                raise WriteConflict(
                    f"the write changed {changed} documents, but the preview showed"
                    f" {expected_rows}",
                    hint="Nothing was changed. Preview the write again.",
                )
            before_commit(session_id)
            failure = _commit(session, limits)
    except (PyMongoError, BSONError) as error:
        failure = _translate(error, limits)
    if failure is not None:
        raise failure
    return session_id


def _compare(
    client: "Client",
    write: MongoWrite,
    context: GuardContext,
    expected_rows: int,
    expected_ids: str,
    limits: WriteLimits,
    session: "ClientSession",
) -> None:
    try:
        keys = _matching_ids(client, write, context, expected_rows, limits, session)
    except GuardRejected:
        keys = None  # more than expected
    if keys is None or _hash(keys) != expected_ids:
        raise WriteConflict(
            "the affected documents changed since the preview",
            hint="Nothing was changed. Preview the write again.",
        )


def _apply(client: "Client", write: MongoWrite, session: "ClientSession") -> int:
    collection = client[write.target.schema_][write.target.name]
    if write.kind == "insert":
        documents = [decode(document) for document in write.documents]
        return len(collection.insert_many(documents, session=session).inserted_ids)
    chosen = decode(write.filter)
    if write.kind == "delete":
        return collection.delete_many(chosen, session=session).deleted_count
    # Matched and not modified: a document that already has the new value was in the preview too.
    return collection.update_many(chosen, decode(write.update), session=session).matched_count


def _commit(session: "ClientSession", limits: WriteLimits) -> DbSayError | None:
    try:
        with pymongo.timeout(limits.statement_timeout_ms / 1000):
            session.commit_transaction()
    except PyMongoError as error:
        # Only the server's own refusal is final. Without an answer, or when it couldn't confirm
        # that enough members have the change, it may have been saved.
        refused = (
            isinstance(error, OperationFailure)
            and not isinstance(error, WriteConcernError)
            and not error.timeout
            and not error.has_error_label("UnknownTransactionCommitResult")
        )
        if refused:
            return _translate(error, limits)
        return WriteOutcomeUnknown(
            "the connection was lost during the commit, so the write may or may not have been"
            " saved",
            hint="Look for the stored session id in config.transactions before trying again.",
        )
    return None


def _translate(error: PyMongoError | BSONError, limits: WriteLimits) -> DbSayError:
    if isinstance(error, BSONError):
        return QueryFailed(f"the change can't be written as BSON ({type(error).__name__})")
    code = _code(error)
    if code == WRITE_CONFLICT:
        return WriteConflict(
            "another session changed the same documents at the same time", hint="Preview it again."
        )
    if error.timeout:
        return QueryTimeout(f"the change was stopped after {limits.statement_timeout_ms} ms")
    if code == DUPLICATE_KEY:
        return QueryFailed("a document with the same unique value already exists (DuplicateKey)")
    if code == VALIDATION_FAILED:
        return QueryFailed("the collection's validation rules refuse the change")
    return failed("the write failed", error)


def _code(error: PyMongoError) -> int | None:
    if not isinstance(error, OperationFailure):
        return None
    details = error.details or {}
    # insert_many reports the first refused document inside a general error.
    inner = details.get("writeErrors") or [{}]
    return inner[0].get("code") or error.code
