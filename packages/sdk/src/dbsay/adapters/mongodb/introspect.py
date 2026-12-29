"""Read the collections of a database: fields, indexes and values (PRD 11.1).

Every command here is fixed. Names come from the server's own lists, and nothing comes from a
model or a user's question.
"""

from collections.abc import Iterator, Mapping, Sequence
from typing import TYPE_CHECKING, Any, Literal

from pymongo.errors import ExecutionTimeout, OperationFailure, PyMongoError

from dbsay.adapters.mongodb.inference import FieldMap, infer_fields, with_validator
from dbsay.errors import QueryFailed
from dbsay.ingestion.sampling import SAMPLE_TIMEOUT_MS
from dbsay.models import IndexRecord, RawColumn, RawTable, TableRef

if TYPE_CHECKING:
    from pymongo import MongoClient
    from pymongo.synchronous.collection import Collection

    Client = MongoClient[dict[str, Any]]
    Documents = Collection[dict[str, Any]]

SAMPLE_DOCUMENTS = 1_000
SAMPLE_BATCH = 100  # documents can be large, and only their types are kept
INFERENCE_TIMEOUT_MS = 30_000

Kind = Literal["collection", "timeseries", "view"]
KINDS: Mapping[str, Kind] = {
    "collection": "collection",
    "timeseries": "timeseries",
    "view": "view",
}


def introspect_mongodb(
    client: "Client", databases: Sequence[str], sample_documents: int = SAMPLE_DOCUMENTS
) -> Iterator[RawTable]:
    """Yield every collection and view, by name. A database is what a schema is in SQL.

    An empty collection without a validator has no fields and is left out. Raises QueryFailed.
    """
    for database in databases:
        for listed in _listed(client, database):
            table = _read(client, database, listed, sample_documents)
            if table.columns:
                yield table


def _listed(client: "Client", database: str) -> list[Mapping[str, Any]]:
    try:
        found = list(client[database].list_collections())
    except PyMongoError as error:
        failure = failed(f"the collections of {database} can't be listed", error)
    else:
        names = [each for each in found if not each["name"].startswith("system.")]
        return sorted(names, key=lambda each: str(each["name"]))
    raise failure


def _read(
    client: "Client", database: str, listed: Mapping[str, Any], sample_documents: int
) -> RawTable:
    name = listed["name"]
    kind = KINDS.get(listed.get("type", "collection"), "collection")
    collection = client[database][name]
    try:
        count = None if kind == "view" else _count(collection)
        found = infer_fields(_sample(collection, kind, count, sample_documents))
        keys = [] if kind == "view" else list(collection.list_indexes())
    except PyMongoError as error:
        failure = failed(f"{database}.{name} can't be read", error)
    else:
        found = with_validator(found, _enforced_schema(listed.get("options", {})))
        return RawTable(
            ref=TableRef(schema=database, name=name),
            kind=kind,
            columns=tuple(_columns(found)),
            # A time-series collection doesn't keep _id unique, and a view can repeat documents.
            primary_key=("_id",) if kind == "collection" else (),
            indexes=tuple(_indexes(keys, found)),
            row_estimate=count,
        )
    raise failure


def _count(collection: "Documents") -> int | None:
    try:
        return int(collection.estimated_document_count(maxTimeMS=SAMPLE_TIMEOUT_MS))
    except OperationFailure:
        return None  # an older server can't count this kind of collection from its metadata


def _sample(
    collection: "Documents", kind: Kind, count: int | None, size: int
) -> Iterator[Mapping[str, Any]]:
    """Random documents, or all of a small collection, so that a second run finds the same.

    A view gets its first documents: sampling it at random would compute all of it.
    """
    small = count is not None and count <= size
    stage = {"$limit": size} if small or kind == "view" else {"$sample": {"size": size}}
    yield from collection.aggregate(
        [stage], batchSize=SAMPLE_BATCH, maxTimeMS=INFERENCE_TIMEOUT_MS, allowDiskUse=False
    )


def _enforced_schema(options: Mapping[str, Any]) -> Mapping[str, Any]:
    """The validator's schema if the server refuses documents that break it, else nothing."""
    enforced = (
        options.get("validationLevel", "strict") == "strict"
        and options.get("validationAction", "error") != "warn"
    )
    schema = options.get("validator", {}).get("$jsonSchema", {}) if enforced else {}
    return schema if isinstance(schema, Mapping) else {}


def _columns(found: FieldMap) -> Iterator[RawColumn]:
    for path, field in found.fields.items():
        yield RawColumn(
            name=path,
            data_type=field.type_name,
            nullable=not (field.required or path == "_id"),
            comment=field.comment,
            presence=found.presence(path),
        )


def _indexes(keys: Sequence[Mapping[str, Any]], found: FieldMap) -> Iterator[IndexRecord]:
    """Indexes on plain fields. Text, geo and wildcard ones say nothing about joins or keys."""
    paths = {path.replace("[]", ""): path for path in found.fields}
    for index in keys:
        names = list(index["key"])
        if index["name"] == "_id_" or not all(
            index["key"][name] in (1, -1) and name in paths for name in names
        ):
            continue
        columns = tuple(paths[name] for name in names)
        yield IndexRecord(
            name=index["name"],
            columns=columns,
            # A unique index on an array's elements still lets one document repeat a value.
            unique=bool(index.get("unique"))
            and "partialFilterExpression" not in index
            and not any("[]" in column for column in columns),
        )


class MongoValueReader:
    """Reads values with a time limit. A slow field yields nothing, not an error."""

    def __init__(self, client: "Client") -> None:
        self._client = client

    def first_values(self, table: TableRef, column: str, limit: int) -> list[str]:
        stages = [*_values(column), {"$limit": limit}]
        return [each["v"] for each in self._run(table, stages)]

    def distinct_values(
        self, table: TableRef, column: str, limit: int, sample_rows: int
    ) -> tuple[list[str], int]:
        stages = [
            *_values(column),
            {"$limit": sample_rows},
            {"$group": {"_id": "$v", "n": {"$sum": 1}}},
            {"$group": {"_id": None, "values": {"$push": "$_id"}, "n": {"$sum": "$n"}}},
            {"$project": {"n": 1, "values": {"$slice": ["$values", limit]}}},
        ]
        found = self._run(table, stages)
        return (found[0]["values"], found[0]["n"]) if found else ([], 0)

    def _run(self, table: TableRef, stages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        collection = self._client[table.schema_][table.name]
        try:
            return list(collection.aggregate(stages, maxTimeMS=SAMPLE_TIMEOUT_MS))
        except ExecutionTimeout:
            return []
        except PyMongoError as error:
            failure = failed(f"the values of {table} can't be read", error)
        raise failure


def _values(path: str) -> list[dict[str, Any]]:
    """Stages that give one document {v: text} for every text value at the path."""
    return [
        *unwind(path),
        {"$project": {"_id": 0, "v": f"${path.replace('[]', '')}"}},
        {"$match": {"v": {"$type": "string"}}},
    ]


def unwind(path: str) -> list[dict[str, Any]]:
    """Stages that open every array on the way to `items[].discounts[].code`."""
    *arrays, _ = path.split("[]")
    opened = ("".join(arrays[: count + 1]) for count in range(len(arrays)))
    return [{"$unwind": f"${parent}"} for parent in opened]


def failed(what: str, error: PyMongoError) -> QueryFailed:
    """The server's own text can quote a document, so only the kind of error is kept."""
    details = error.details if isinstance(error, OperationFailure) else None
    code = (details or {}).get("codeName", type(error).__name__)
    return QueryFailed(f"{what} ({code})")
