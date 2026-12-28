"""The text form of a MongoDB query, for everything that carries SQL as text elsewhere."""

import json
from collections.abc import Mapping, Sequence
from typing import Any


def write_query(collection: str, pipeline: Sequence[Mapping[str, Any]]) -> str:
    """One stage per line: readable for people, and few tokens for a model."""
    stages = ",\n".join(f"  {_text(stage)}" for stage in pipeline)
    listed = f"[\n{stages}\n]" if stages else "[]"
    return f'{{"collection": {_text(collection)}, "pipeline": {listed}}}'


def _text(value: object) -> str:
    # The order of keys stays: $sort reads it.
    return json.dumps(value, ensure_ascii=False)
