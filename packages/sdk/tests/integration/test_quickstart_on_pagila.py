"""The README quickstart, run as written against the local Pagila, with a scripted model.

Unit and integration tests never call a real model, so the client gets a fake one and the hash
embedder; everything else is real: settings from the environment, the egress guard, the
privilege check, ingestion, the guard and the read-only execution.
"""

import contextlib
import io
import json
import re
from pathlib import Path

import pytest
from dbsay.embeddings.fake import FakeEmbedder
from dbsay.evals.local import load_settings
from dbsay.llm import FakeLLMClient, LLMResponse, ToolCall

pytestmark = pytest.mark.integration

README = Path(__file__).parents[4] / "README.md"
FILMS_PER_CATEGORY = (
    "select c.name, count(*) as films from category c"
    " join film_category fc on fc.category_id = c.category_id group by c.name order by c.name"
)


def quickstart_code() -> str:
    blocks = re.findall(r"```python\n(.*?)```", README.read_text(encoding="utf-8"), re.DOTALL)
    assert len(blocks) == 1, "the README should have exactly one Python block, the quickstart"
    return str(blocks[0])


def scripted_model() -> FakeLLMClient:
    submit = json.dumps({"sql": FILMS_PER_CATEGORY, "explanation": "Counts films per category."})
    return FakeLLMClient(
        [
            json.dumps({"status": "complete", "assumptions": []}),
            LLMResponse(tool_calls=(ToolCall(id="c1", name="submit_sql", arguments=submit),)),
        ]
    )


def test_the_readme_quickstart_runs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    settings = load_settings()
    password = settings.passwords["read"]
    port = settings.ports["pagila"]
    variables = {
        "DBSAY_READ_DSN": f"postgresql://dbsay_read:{password}@127.0.0.1:{port}/pagila",
        "DBSAY_LLM__BASE_URL": "https://llm.example/v1",
        "DBSAY_LLM__API_KEY": "unused",
        "DBSAY_LLM__MODEL": "scripted",
        "DBSAY_STATE_PATH": str(tmp_path),
        "DBSAY_INGESTION__DESCRIBE_TABLES": "false",
        "DBSAY_EGRESS__ENABLED": "false",  # the local database is on loopback
        "DBSAY_EGRESS__REQUIRE_TLS": "false",  # and has no certificate
    }
    for name, value in variables.items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(tmp_path)  # no dbsay.toml here
    monkeypatch.setattr("dbsay.client._llm_client", lambda _: scripted_model())
    monkeypatch.setattr("dbsay.client._embedder", lambda _: FakeEmbedder())

    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        exec(compile(quickstart_code(), str(README), "exec"), {})  # noqa: S102 - our own README

    lines = output.getvalue().splitlines()
    assert lines[0].startswith("select c.name, count(*)")
    assert "('Action', 149)" in lines
    assert len(lines) == 1 + 16  # the SQL, then one row per Pagila category
