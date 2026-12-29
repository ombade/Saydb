"""What the model is shown for a question about the database itself (LLD 9.10)."""

import json

import pytest
from dbsay.config import BudgetConfig
from dbsay.guard import GuardContext
from dbsay.llm import FakeLLMClient, QuestionBudget
from dbsay.models import (
    ColumnProfile,
    DistinctValues,
    ForeignKey,
    RawColumn,
    RawTable,
    Relationship,
    TableRef,
)
from dbsay.pipeline.structure import answer_structure
from dbsay.tools.schema_lookup import TableDetails

pytestmark = pytest.mark.unit

REPLY = json.dumps({"about_structure": True, "answer": "a", "tables": []})


def ref(name: str) -> TableRef:
    return TableRef(schema="public", name=name)


def details(name: str, **more: object) -> TableDetails:
    column = RawColumn(name="email", data_type="text", nullable=True)
    raw = RawTable(ref=ref(name), kind="table", columns=(column,), **more)  # type: ignore[arg-type]
    return TableDetails(table=raw)


def shown(tables: list[TableDetails], hidden: str | None = None, max_tokens: int = 8_000) -> str:
    refs = frozenset(item.table.ref for item in tables if item.table.ref.name != hidden)
    context = GuardContext(
        tables={item.table.ref: {"email": "text"} for item in tables},
        default_schema="public",
        allowed_tables=refs,
    )
    client = FakeLLMClient([REPLY])
    answer_structure(client, "q", tables, context, QuestionBudget(BudgetConfig()), max_tokens)
    return client.requests[0][0].content


def test_values_are_never_shown_and_personal_columns_are_only_named():
    profile = ColumnProfile(pii="none", distinct=DistinctValues(values=("a@b.c",), complete=True))
    open_column = details("customer").model_copy(update={"profiles": {"email": profile}})
    marked = ColumnProfile(pii="confirmed")
    personal = details("staff").model_copy(update={"profiles": {"email": marked}})

    text = shown([open_column, personal])

    assert "a@b.c" not in text
    assert "email (text, personal data)" in text


def test_links_to_hidden_tables_and_removed_links_are_left_out():
    keys = tuple(
        ForeignKey(columns=("email",), target=ref(name), target_columns=("email",))
        for name in ("staff", "store")
    )
    removed = Relationship(
        source=ref("customer"),
        source_columns=("email",),
        target=ref("customer"),
        target_columns=("email",),
        kind="inferred",
        confirmed=False,
    )
    customer = details("customer", foreign_keys=keys).model_copy(update={"inferred": (removed,)})

    text = shown([customer, details("staff"), details("store")], hidden="staff")

    assert text.count("Link: ") == 1
    assert "Link: public.customer(email) -> public.store(email)" in text


def test_tables_past_the_budget_lose_their_columns_then_all_but_their_name():
    text = shown([details(f"t{n}") for n in range(300)], max_tokens=60)

    assert 0 < text.count("Columns: ") < text.count("(table)")
    assert "Tables in total: 300" in text
    assert "Tables by name only: public.t" in text
    assert "more tables didn't fit" in text


def test_an_estimate_the_database_never_made_is_not_shown():
    assert "rows)" not in shown([details("customer", row_estimate=-1)])


def test_personal_columns_are_named_also_for_a_table_without_its_columns():
    profiles = {"email": ColumnProfile(pii="likely")}
    tables = [details(f"t{n}").model_copy(update={"profiles": profiles}) for n in range(9)]

    assert "Columns with personal data: email" in shown(tables, max_tokens=120)
