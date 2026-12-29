"""The schema in the prompt: best tables first, the rest named, hidden ones nowhere."""

import pytest
from dbsay.guard import GuardContext
from dbsay.models import ColumnProfile, DistinctValues, RawColumn, RawTable, TableRef
from dbsay.retrieval.context import estimate_tokens, schema_context
from dbsay.tools.schema_lookup import TableDetails, describe_table

pytestmark = pytest.mark.unit


def details(name: str, columns: int = 3) -> TableDetails:
    table = RawTable(
        ref=TableRef(schema="shop", name=name),
        kind="table",
        columns=tuple(
            RawColumn(name=f"{name}_column_{n}", data_type="integer", nullable=True)
            for n in range(columns)
        ),
    )
    return TableDetails(table=table)


TABLES = [details("customer"), details("rental", 40), details("store"), details("secret")]
CONTEXT = GuardContext(
    tables={item.table.ref: {} for item in TABLES},
    allowed_tables=frozenset(item.table.ref for item in TABLES[:3]),
    default_schema="shop",
)


def test_everything_fits_in_a_large_budget():
    described, left_out = schema_context(TABLES, CONTEXT, 100_000)
    assert [text.split("\n")[0] for text in described] == [
        "table shop.customer",
        "table shop.rental",
        "table shop.store",
    ]
    assert left_out == []


def test_tables_past_the_budget_are_named_and_order_is_kept():
    first = estimate_tokens(schema_context(TABLES[:1], CONTEXT, 100_000)[0][0])
    described, left_out = schema_context(TABLES, CONTEXT, first + 50)
    assert [text.split("\n")[0] for text in described] == [
        "table shop.customer",
        "table shop.store",
    ]
    assert left_out == ["shop.rental"]


def test_the_best_table_is_described_even_if_it_is_too_long():
    described, left_out = schema_context(TABLES[1:3], CONTEXT, 1)
    assert described[0].startswith("table shop.rental")
    assert left_out == ["shop.store"]


def test_a_hidden_table_is_neither_described_nor_named():
    described, left_out = schema_context(TABLES, CONTEXT, 1)
    assert "secret" not in "\n".join(described + left_out)


def test_mongodb_fields_show_their_values_as_json_and_how_often_they_occur():
    ref = TableRef(schema="shop", name="orders")
    column = RawColumn(name="items[].size", data_type="string", nullable=True, presence=0.35)
    values = DistinctValues(values=("men's", 'the "big" one'), complete=True)
    text = describe_table(
        TableDetails(
            table=RawTable(ref=ref, kind="collection", columns=(column,)),
            profiles={"items[].size": ColumnProfile(pii="none", distinct=values)},
        ),
        GuardContext(tables={ref: {}}, dialect="mongodb"),
    )
    assert text.splitlines()[0] == "collection shop.orders"
    assert text.splitlines()[-1] == (
        "  items[].size string, in 35% of documents, "
        r'''values: "men's", "the \"big\" one"'''
    )
