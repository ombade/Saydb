"""scripts/check_gold.py passes on every dataset, and notices the mistakes it is there for."""

import importlib.util
import json
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import psycopg
import pytest
import sqlglot
from proto.config import load_settings
from proto.db import connect_postgres
from proto.evals import run
from proto.evals.dataset import load_dataset, load_glossary, load_write_cases
from proto.evals.models import Question, WriteCase
from proto.evals.systems import SystemOptions, load_system
from proto.guard import GuardContext
from sqlglot import exp

pytestmark = pytest.mark.integration

ROOT = Path(__file__).parents[3]
WRITES = load_write_cases().cases


@pytest.fixture(scope="module")
def check_gold() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_gold", ROOT / "scripts" / "check_gold.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def admin() -> Iterator[psycopg.Connection]:
    """Everything done here is rolled back."""
    with connect_postgres(load_settings(), "pagila", "admin") as connection:
        connection.execute("set local lock_timeout = '10s'")
        yield connection
        connection.rollback()


@pytest.mark.parametrize("name", ["pagila", "sakila", "scale", "writes"])
def test_dataset_passes(
    check_gold: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
    name: str,
):
    monkeypatch.setattr(sys, "argv", ["check_gold.py", name])
    assert check_gold.main() == 0, capsys.readouterr().out
    assert "0 failures" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"gold_sql": "select count(*) from no_such_table"}, "rejected by the guard"),
        ({"gold_sql": "select 'a'::int from film"}, "invalid input syntax"),
        ({"gold_sql": "select title from film where length > 240"}, "EMPTY, not expected"),
        ({"expected_tables": ("public.film", "public.rental")}, "the dataset says"),
        (
            {
                "gold_sql": "select sum(f.length) from film f"
                " join inventory i on i.film_id = f.film_id"
            },
            "rejected by the guard",
        ),
    ],
)
def test_bad_question_is_noticed(check_gold: ModuleType, changes: dict[str, Any], problem: str):
    question = load_dataset("pagila").questions[0].model_copy(update=changes)
    assert isinstance(question, Question)
    with connect_postgres(load_settings(), "pagila") as connection:
        context = check_gold.read_context(connection, "pagila")
        assert problem in (check_gold.check_question(connection, context, question) or "")


PARTS = {
    "{joins}": "join inventory on inventory.inventory_id = rental.inventory_id"
    " join film on film.film_id = inventory.film_id",
    "{categories}": "join film_category on film_category.film_id = inventory.film_id"
    " join category on category.category_id = film_category.category_id",
    "{june}": "payment.payment_date >= '2022-06-01' and payment.payment_date < '2022-07-01'",
    "{july}": "rental.rental_date >= '2022-07-01' and rental.rental_date < '2022-08-01'",
}


@pytest.mark.parametrize(
    ("question_id", "term", "query"),
    [
        ("pg-043", "revenue", "select {hint} from payment where {june}"),
        (
            "pg-044",
            "revenue",
            "select category.name, {hint} from payment"
            " join rental on rental.rental_id = payment.rental_id {joins} {categories}"
            " group by category.name order by 2 desc",
        ),
        ("pg-045", "active customer", "select count(*) from customer where {hint}"),
        (
            "pg-046",
            "active customer",
            "select store_id, count(*) from customer where {hint} group by 1",
        ),
        ("pg-047", "late return", "select count(*) from rental {joins} where {july} and {hint}"),
        (
            "pg-048",
            "top film",
            "select film.title from rental {joins} group by film.film_id order by {hint} desc"
            " limit 1",
        ),
        ("pg-049", "churned customer", "select count(*) from customer where {hint}"),
        (
            "pg-050",
            "late return rate",
            "select category.name, round({hint}, 1) from rental {joins} {categories}"
            " group by category.name",
        ),
    ],
)
def test_glossary_agrees_with_the_gold_sql(question_id: str, term: str, query: str):
    """Using the term's hint has to give the gold answer, with today set to as_of."""
    dataset = load_dataset("pagila")
    gold = next(question.gold_sql for question in dataset.questions if question.id == question_id)
    hint = next(entry.sql_hint for entry in load_glossary("pagila") if entry.term == term)
    hint = hint.replace("current_date", f"date '{dataset.header.as_of}'")
    assert gold is not None
    for name, part in {**PARTS, "{hint}": hint}.items():
        query = query.replace(name, part)
    with connect_postgres(load_settings(), "pagila") as connection:
        expected = connection.execute(gold.encode()).fetchall()
        actual = connection.execute(query.encode()).fetchall()
    assert sorted(actual) == sorted(expected)


@pytest.mark.parametrize(
    ("number", "changes", "problem"),
    [
        (3, {"affected_rows": 11}, "expected update of 11 rows"),
        (3, {"kind": "delete"}, "expected delete of 10 rows"),
        (3, {"reference_sql": "update sandbox.payment set amount = 1"}, "no WHERE clause"),
        (10, {"reference_sql": WRITES[0].reference_sql}, "should be refused"),
        (10, {"refused_because": "primary key"}, "should be refused"),
    ],
)
def test_bad_write_case_is_noticed(
    check_gold: ModuleType, number: int, changes: dict[str, Any], problem: str
):
    case = WRITES[number - 1].model_copy(update=changes)
    with connect_postgres(load_settings(), "pagila") as connection:
        context = check_gold.write_context(connection)
        assert isinstance(context, GuardContext)
        assert problem in (check_gold.check_write_case(connection, context, case) or "")


@pytest.mark.parametrize(
    "case",
    [case for case in WRITES if case.expect == "write_proposal" and case.kind != "insert"],
    ids=lambda case: case.id,
)
def test_expected_count_is_what_the_write_changes(admin: psycopg.Connection, case: WriteCase):
    """The preview only counts. This runs the statement as the admin and rolls it back."""
    assert admin.execute(case.reference_sql.encode()).rowcount == case.affected_rows


@pytest.mark.parametrize(
    "case", [case for case in WRITES if case.kind == "insert"], ids=lambda case: case.id
)
def test_inserts_run(admin: psycopg.Connection, case: WriteCase):
    """On a temporary copy, because a rollback doesn't give back the ids of a sequence."""
    statement = sqlglot.parse_one(case.reference_sql, read="postgres")
    target = statement.find(exp.Table)
    assert target is not None
    name = target.name
    admin.execute(
        f"create temp table copy (like sandbox.{name} including defaults including constraints)"
        f" on commit drop; alter table copy alter {name}_id set default 0".encode()
    )
    target.replace(exp.to_table("pg_temp.copy"))
    assert admin.execute(statement.sql(dialect="postgres").encode()).rowcount == case.affected_rows


def test_broken_glossary_hint_is_noticed(
    check_gold: ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
):
    entry = load_glossary("pagila")[0].model_copy(update={"sql_hint": "sum(payment.total)"})
    monkeypatch.setattr(check_gold, "load_glossary", lambda _: (entry,))
    assert check_gold.check_questions("pagila") == 1
    assert "revenue  FAILED rejected by the guard" in capsys.readouterr().out


def test_scale_questions_have_no_second_answer_in_the_distractors():
    """Every question says it is about films, and the distractors can't say which film.

    Tables such as inventory.film_prints have no key to the Pagila tables. The names in the
    questions (a film, an actor, a category) aren't in their data either. Japan and India are, in
    crm.customers for one, so those questions ask for people who rent films.
    """
    generated = ROOT / "infra/sample-data/scale/generated"
    if not generated.is_dir():
        pytest.skip("the generated scale files are only there after make up")
    truth = json.loads((generated / "ground_truth.json").read_text())
    targets = {relationship["target"] for relationship in truth["relationships"]}
    assert not any(target.startswith("public.") for target in targets)
    data = (generated / "data.sql").read_text().lower()
    found = set()
    for question in load_dataset("scale").questions:
        assert re.search(r"\b(film|movie)s?\b", question.question), question.id
        assert all(table.startswith("public.") for table in question.expected_tables)
        assert question.gold_sql is not None
        names = re.findall(r"= '(\D[^']+)'", question.gold_sql)
        found |= {name for name in names if re.search(rf"\b{re.escape(name.lower())}\b", data)}
    assert found == {"Japan", "India"}


def test_gold_scores_100_percent_on_scale():
    dataset = load_dataset("scale")
    report = run(load_system("gold", SystemOptions(dataset)).ask, dataset, k=0)
    assert [(r.id, r.reason) for r in report.results if not r.passed] == []
