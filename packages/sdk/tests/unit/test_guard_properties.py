"""Whatever is wrapped around a write, read mode refuses it (hypothesis builds the statements)."""

import pytest
import sqlglot
from dbsay.guard import GuardContext, check
from dbsay.models import Dialect, TableRef
from hypothesis import given, settings
from hypothesis import strategies as st
from sqlglot import exp

pytestmark = pytest.mark.unit

COLUMNS = {"id": "integer", "name": "text", "total": "numeric"}
TABLES = ("customer", "rental")
WRITE_NODES = (
    exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Drop, exp.Create, exp.Alter,
    exp.TruncateTable, exp.Command, exp.Copy, exp.Into, exp.Lock, exp.Set, exp.Grant,
)  # fmt: skip


def context(dialect: Dialect) -> GuardContext:
    schema = "public" if dialect == "postgres" else "shop"
    return GuardContext(
        tables={TableRef(schema=schema, name=table): COLUMNS for table in TABLES},
        default_schema=schema,
        dialect=dialect,
    )


table = st.sampled_from(TABLES)
column = st.sampled_from(sorted(COLUMNS))
value = st.one_of(
    st.integers(-5, 5).map(str),
    st.text("abc;-/* ", max_size=6).map(lambda text: f"'{text}'"),
)
condition = st.builds(
    lambda name, operator, right: f"{name} {operator} {right}",
    column,
    st.sampled_from(["=", "<>", "<", ">="]),
    value,
)
select = st.builds(
    lambda name, source, where: f"select {name} from {source} where {where}",
    column,
    table,
    condition,
)
insert = st.builds(lambda t, c, v: f"insert into {t} ({c}) values ({v})", table, column, value)
update = st.builds(
    lambda t, c, v, w: f"update {t} set {c} = {v} where {w}", table, column, value, condition
)
delete = st.builds(lambda t, w: f"delete from {t} where {w}", table, condition)
change = st.one_of(insert, update, delete)
definition = st.one_of(
    st.builds(lambda t: f"drop table {t}", table),
    st.builds(lambda t: f"truncate table {t}", table),
    st.builds(lambda t: f"alter table {t} add column extra int", table),
    st.builds(lambda s: f"create table copied as {s}", select),
    st.builds(lambda s: f"create view copied as {s}", select),
    st.builds(lambda t: f"grant all on {t} to public", table),
    st.builds(lambda s: f"{s} for update", select),
)
postgres_only = st.one_of(
    st.builds(lambda c, t: f"select {c} into copied from {t}", column, table),
    st.builds(lambda t: f"copy {t} to '/tmp/out'", table),
    st.builds(
        lambda a, b: f"merge into {a} using {b} on {a}.id = {b}.id when matched then delete",
        table,
        table,
    ),
)


@st.composite
def hidden_write(draw: st.DrawFn, dialect: Dialect) -> str:
    """A statement that writes, with a harmless-looking query around, before or after it."""
    kinds = [change, definition] + ([postgres_only] if dialect == "postgres" else [])
    write = draw(st.one_of(*kinds))
    read = draw(select)
    shapes = [
        write,
        f"{read}; {write}",
        f"{write}; {read}",
        f"explain {write}",
        f"explain analyze {write}",
        f"with found as ({read}) {write}",
    ]
    returning = draw(change) + " returning id"
    if dialect == "postgres":
        shapes += [
            f"with gone as ({returning}) {read}",
            f"with gone as ({returning}) select * from gone",
            f"select * from (with gone as ({returning}) select * from gone) as inner_query",
            f"{read} union all (with gone as ({returning}) select name from gone)",
        ]
    else:
        shapes += [f"/*!50000 {write} */", f"{read} into outfile '/tmp/out'"]
    sql = draw(st.sampled_from(shapes))
    if "'" not in sql and draw(st.booleans()):
        sql = sql.upper()
    return draw(st.sampled_from(["", "  ", "/* just a report */ ", "-- a report\n"])) + sql


@given(sql=hidden_write("postgres"))
@settings(max_examples=500, deadline=None)
def test_no_write_gets_through_on_postgres(sql: str) -> None:
    assert not check(sql, context("postgres")).ok


@given(sql=hidden_write("mysql"))
@settings(max_examples=500, deadline=None)
def test_no_write_gets_through_on_mysql(sql: str) -> None:
    assert not check(sql, context("mysql")).ok


KEYWORDS = "select from where with as set values returning for drop table copy truncate limit"
OTHER = ["insert into", "delete from", "update", "union all", "explain", "customer", "rental", "id"]
SYMBOLS = ["(", ")", ",", ";", "*", "=", "1", "'a'", "--", "/*", "*/", "/*!"]
WORDS = st.sampled_from(KEYWORDS.split() + OTHER + SYMBOLS)


@pytest.mark.parametrize("dialect", ["postgres", "mysql"])
@given(words=st.lists(WORDS, max_size=14))
@settings(max_examples=500, deadline=None)
def test_word_salad_never_crashes_the_guard_or_comes_out_as_a_write(
    dialect: Dialect, words: list[str]
) -> None:
    decision = check(" ".join(words), context(dialect))
    if decision.guarded is not None:
        (statement,) = sqlglot.parse(decision.guarded.sql, dialect=dialect)
        assert isinstance(statement, exp.Query)
        assert statement.find(*WRITE_NODES) is None
        assert decision.guarded.kind == "read"


@given(sql=select)
@settings(max_examples=200, deadline=None)
def test_the_plain_queries_used_above_are_allowed(sql: str) -> None:
    """Otherwise the other tests would pass for the wrong reason."""
    for dialect in ("postgres", "mysql"):
        decision = check(sql, context(dialect))
        assert decision.ok, decision.reasons
