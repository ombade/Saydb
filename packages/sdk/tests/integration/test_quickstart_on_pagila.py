"""The README quickstart, run as written against the local Pagila, with a scripted model."""

import contextlib
import io
import json
import re
from collections.abc import Callable
from pathlib import Path

import pytest
from dbsay.llm import FakeLLMClient, LLMResponse, ToolCall

pytestmark = pytest.mark.integration

UseModel = Callable[[FakeLLMClient], None]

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


def test_the_readme_quickstart_runs(pagila_client: UseModel):
    pagila_client(scripted_model())

    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        exec(compile(quickstart_code(), str(README), "exec"), {})  # noqa: S102 - our own README

    lines = output.getvalue().splitlines()
    assert lines[0].startswith("select c.name, count(*)")
    assert "('Action', 149)" in lines
    assert len(lines) == 1 + 16  # the SQL, then one row per Pagila category
