"""Check a guessed reference against the documents (LLD 8.4, PRD 11.1).

As in SQL, the check runs inside the server and only two counts come back.
"""

from typing import TYPE_CHECKING, Any

from pymongo.errors import ExecutionTimeout, PyMongoError

from dbsay.adapters.mongodb.introspect import failed, unwind
from dbsay.ingestion.relationships import OVERLAP_SAMPLE_ROWS, OVERLAP_SAMPLE_VALUES
from dbsay.ingestion.sampling import SAMPLE_TIMEOUT_MS
from dbsay.models import TableRef

if TYPE_CHECKING:
    from pymongo import MongoClient

    Client = MongoClient[dict[str, Any]]


class MongoOverlapReader:
    """Counts how many of a field's values are ids of another collection in the same database."""

    def __init__(self, client: "Client") -> None:
        self._client = client

    def count_overlap(
        self, source: TableRef, column: str, target: TableRef, target_column: str
    ) -> tuple[int, int]:
        """A DBRef only matches the collection it names. (0, 0) means there is nothing to go by."""
        collection = self._client[source.schema_][source.name]
        stages = overlap_stages(column, target, target_column)
        try:
            found = list(collection.aggregate(stages, maxTimeMS=SAMPLE_TIMEOUT_MS))
        except ExecutionTimeout:
            return 0, 0
        except PyMongoError as error:
            failure = failed(f"{source}.{column} can't be compared with {target}", error)
        else:
            return (found[0]["checked"], found[0]["matched"]) if found else (0, 0)
        raise failure


def overlap_stages(path: str, target: TableRef, target_column: str) -> list[dict[str, Any]]:
    """`path` and the names come from the server's own lists, and limits are constants."""
    is_dbref = {"$and": [{"$eq": [{"$type": "$v"}, "object"]}, {"$ne": [_part("$ref"), None]}]}
    names_target = {
        "$and": [
            {"$eq": [_part("$ref"), {"$literal": target.name}]},
            {"$in": [{"$ifNull": [_part("$db"), None]}, [None, {"$literal": target.schema_}]]},
        ]
    }
    return [
        *unwind(path),
        {"$project": {"_id": 0, "v": f"${path.replace('[]', '')}"}},
        {"$match": {"v": {"$ne": None}}},
        {"$limit": OVERLAP_SAMPLE_ROWS},
        {"$group": {"_id": "$v"}},
        {"$limit": OVERLAP_SAMPLE_VALUES},
        {"$project": {"_id": 0, "v": "$_id"}},
        {
            "$project": {
                "named": {"$cond": [is_dbref, names_target, True]},
                "id": {"$cond": [is_dbref, _part("$id"), "$v"]},
            }
        },
        {
            "$lookup": {
                "from": target.name,
                "localField": "id",
                "foreignField": target_column,
                "pipeline": [{"$limit": 1}, {"$project": {"_id": 1}}],
                "as": "found",
            }
        },
        {
            "$group": {
                "_id": None,
                "checked": {"$sum": 1},
                "matched": {
                    "$sum": {"$cond": [{"$and": ["$named", {"$ne": ["$found", []]}]}, 1, 0]}
                },
            }
        },
    ]


def _part(name: str) -> dict[str, Any]:
    """A DBRef's own fields start with a dollar sign, which a field path can't say."""
    return {"$getField": {"field": {"$literal": name}, "input": "$v"}}
