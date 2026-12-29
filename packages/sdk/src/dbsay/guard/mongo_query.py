"""The text form of a MongoDB query, for everything that carries SQL as text elsewhere."""

import json
from collections.abc import Mapping, Sequence
from typing import Any


def write_query(collection: str, pipeline: Sequence[Mapping[str, Any]]) -> str:
    """One stage per line: readable for people, and few tokens for a model."""
    stages = ",\n".join(f"  {_text(stage)}" for stage in pipeline)
    listed = f"[\n{stages}\n]" if stages else "[]"
    return f'{{"collection": {_text(collection)}, "pipeline": {listed}}}'


def write_change(collection: str, changes: Mapping[str, Any]) -> str:
    """One change, such as `{"delete_many": {"filter": {...}}}`. The guard refuses several."""
    parts = "".join(f',\n  "{method}": {_text(given)}' for method, given in changes.items())
    return f'{{"collection": {_text(collection)}{parts}}}'


def _text(value: object) -> str:
    # The order of keys stays: $sort reads it.
    return json.dumps(value, ensure_ascii=False)
