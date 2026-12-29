"""The structural hash that decides whether a table has to be described again (LLD 8.2)."""

import hashlib
import json

from dbsay.models import RawTable


def structural_hash(table: RawTable) -> str:
    """Hash what a table is, not what's in it. Row counts and plain indexes don't count."""
    shape = {
        "table": str(table.ref),
        "kind": table.kind,
        "comment": table.comment,
        # Presence is measured on a random sample, so it is a little different every time.
        "columns": [
            column.model_dump(mode="json", exclude={"presence"}) for column in table.columns
        ],
        "primary_key": table.primary_key,
        # By content, not by name, so renaming a constraint changes nothing.
        "unique": sorted(index.columns for index in table.indexes if index.unique),
        "foreign_keys": sorted(
            (key.columns, str(key.target), key.target_columns) for key in table.foreign_keys
        ),
    }
    canonical = json.dumps(shape, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode()).hexdigest()
