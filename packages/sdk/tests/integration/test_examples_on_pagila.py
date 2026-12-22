"""The examples in examples/, run against the local Pagila with a scripted model."""

import contextlib
import importlib.util
import io
import json
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import nbformat
import pytest
from dbsay.errors import LLMUnavailable
from dbsay.llm import FakeLLMClient, LLMResponse, ToolCall
from fastapi.testclient import TestClient

pytestmark = pytest.mark.integration

UseModel = Callable[[FakeLLMClient], None]
EXAMPLES = Path(__file__).parents[4] / "examples"
FILMS_PER_CATEGORY = (
    "select c.name, count(*) as films from category c"
    " join film_category fc on fc.category_id = c.category_id group by c.name order by c.name"
)
LONGEST_AVERAGE = (
    "select c.name, avg(f.length) as average_length from category c"
    " join film_category fc on fc.category_id = c.category_id"
    " join film f on f.film_id = fc.film_id group by c.name order by average_length desc limit 1"
)


def complete() -> str:
    return json.dumps({"status": "complete", "assumptions": []})


def submit(sql: str) -> LLMResponse:
    arguments = json.dumps({"sql": sql, "explanation": "From the category and film tables."})
    return LLMResponse(tool_calls=(ToolCall(id="c1", name="submit_sql", arguments=arguments),))


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, EXAMPLES / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_script_prints_a_table(pagila_client: UseModel, capsys: pytest.CaptureFixture[str]):
    pagila_client(FakeLLMClient([complete(), submit(FILMS_PER_CATEGORY)]))

    code = load("ask").main(["How many films are in each category?"])

    lines = capsys.readouterr().out.splitlines()
    assert code == 0
    assert "name | films" in lines
    assert "Action | 149" in lines


def test_the_script_explains_its_arguments(capsys: pytest.CaptureFixture[str]):
    assert load("ask").main([]) == 2
    assert "examples/ask.py" in capsys.readouterr().out


def test_the_http_service_answers(pagila_client: UseModel):
    pagila_client(FakeLLMClient([complete(), submit(FILMS_PER_CATEGORY)]))

    with TestClient(load("fastapi_app").create_app()) as client:
        response = client.post("/ask", json={"question": "How many films are in each category?"})

    body = response.json()
    assert response.status_code == 200
    assert body["kind"] == "answer"
    assert ["Action", 149] in body["rows"]


def test_the_http_service_reports_errors_by_code(pagila_client: UseModel):
    # The model goes down after the completeness check; the service has to answer with the
    # error's code and message, not a stack trace.
    pagila_client(FakeLLMClient([complete(), LLMUnavailable("the model endpoint is down")]))

    with TestClient(load("fastapi_app").create_app()) as client:
        response = client.post("/ask", json={"question": "How many films are in each category?"})

    assert response.status_code == 422
    assert response.json()["detail"] == {
        "code": "llm_unavailable",
        "message": "the model endpoint is down",
    }


def test_the_notebook_runs_top_to_bottom(pagila_client: UseModel):
    rewritten = json.dumps(
        {
            "standalone_question": "Which category has the longest films on average?",
            "changed": True,
        }
    )
    pagila_client(
        FakeLLMClient(
            [complete(), submit(FILMS_PER_CATEGORY), rewritten, complete(), submit(LONGEST_AVERAGE)]
        )
    )
    notebook = nbformat.read(EXAMPLES / "walkthrough.ipynb", as_version=4)
    namespace: dict[str, object] = {}

    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        for cell in notebook.cells:
            if cell.cell_type == "code":
                exec(compile(cell.source, "walkthrough.ipynb", "exec"), namespace)  # noqa: S102 - our own example

    assert namespace["follow_up"].kind == "answer"  # type: ignore[attr-defined]
    assert "generate" in output.getvalue()
