"""The eval ingestion files each database under its own name, which `dbsay.evals.ours` looks up."""

from typing import Any

import pytest
from dbsay.evals import ingest as eval_ingest

pytestmark = pytest.mark.unit


def test_unknown_database_is_refused(monkeypatch: pytest.MonkeyPatch):
    # If the name ever becomes a real sample database, this must not start a paid ingestion.
    monkeypatch.setattr(eval_ingest, "_ingest", lambda *_: pytest.fail("started an ingestion"))
    with pytest.raises(ValueError, match="no sample database 'store'"):
        eval_ingest.ingest_database("store")  # type: ignore[arg-type]


def test_files_the_schema_under_the_database_name(monkeypatch: pytest.MonkeyPatch, tmp_path: Any):
    seen: dict[str, Any] = {}

    class Adapter:
        def __init__(self, connect: Any) -> None:
            pass

        def source(self, schemas: Any) -> Any:
            seen["schemas"] = schemas
            return _Nothing()

    def fake_ingest(source: Any, store: Any, embedder: Any, connection_id: str, **kwargs: Any):
        seen["connection_id"] = connection_id
        seen["concurrency"] = kwargs["options"].concurrency
        seen["model"] = kwargs["model"]
        return "report"

    monkeypatch.setattr(eval_ingest, "load_settings", lambda: None)
    monkeypatch.setattr(eval_ingest, "PostgresAdapter", Adapter)
    monkeypatch.setattr(eval_ingest, "OpenAICompatClient", lambda config: None)
    monkeypatch.setattr(eval_ingest, "FastEmbedder", lambda: None)
    monkeypatch.setattr(eval_ingest, "STATE", tmp_path)
    monkeypatch.setattr(eval_ingest, "ingest", fake_ingest)
    monkeypatch.setenv("GROQ_KEY", "test-key-not-real")

    assert eval_ingest.ingest_database("pagila", cache=False) == "report"
    assert seen == {
        "schemas": ["public"],
        "connection_id": "pagila",
        "concurrency": 1,
        "model": "openai/gpt-oss-20b",
    }


class _Nothing:
    def __enter__(self) -> None:
        return None

    def __exit__(self, *_: object) -> None:
        return None
