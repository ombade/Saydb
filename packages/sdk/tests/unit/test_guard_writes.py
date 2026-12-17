"""Step 10 of the guard, and the selects that stand in for a write in its preview."""

from typing import Any

import pytest
from dbsay.guard import GuardContext, GuardDecision, GuardedQuery, check
from dbsay.guard.models import Rejected
from dbsay.guard.writes import key_select, parse_write, preview_select
from dbsay.models import TableRef

pytestmark = pytest.mark.unit

RENTAL = TableRef(schema="sandbox", name="rental")
CUSTOMER = TableRef(schema="sandbox", name="customer")
STOCK = TableRef(schema="sandbox", name="stock")
LOG = TableRef(schema="sandbox", name="log")
CONTEXT = GuardContext(
    tables={
        RENTAL: {
            "rental_id": "integer",
            "rental_date": "timestamp with time zone",
            "customer_id": "integer",
            "return_date": "timestamp with time zone",
        },
        CUSTOMER: {"customer_id": "integer", "email": "text", "active": "integer"},
        STOCK: {"store": "integer", "film": "integer", "default": "integer", "count": "integer"},
        LOG: {"line": "text"},
    },
    primary_keys={
        RENTAL: ("rental_id",),
        CUSTOMER: ("customer_id",),
        STOCK: ("store", "film"),
        LOG: (),
    },
    mode="read_write",
    default_schema="sandbox",
)


def decide(sql: str) -> GuardDecision:
    return check(sql, CONTEXT)


def allowed(sql: str) -> GuardedQuery:
    decision = decide(sql)
    assert decision.guarded is not None, decision.reasons
    assert decision.guarded.kind == "write"
    return decision.guarded


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM rental WHERE rental_id = 4",
        "DELETE FROM sandbox.rental AS r WHERE r.rental_id = 4 OR r.customer_id = 2",
        "DELETE FROM rental WHERE TRUE",  # the preview shows how many rows that is
        "DELETE FROM rental WHERE return_date < NOW() - INTERVAL '1 YEAR'",
        "DELETE FROM rental WHERE customer_id IN (SELECT customer_id FROM customer)",
        "UPDATE rental SET return_date = DEFAULT, customer_id = customer_id + 1 WHERE TRUE",
        "INSERT INTO rental (rental_date, customer_id) VALUES (NOW(), 1), (DEFAULT, 2)",
        'UPDATE stock SET "default" = 1 WHERE "store" = 1 AND film = 2',
    ],
)
def test_allowed(sql: str):
    guarded = allowed(sql)
    assert guarded.sql == sql.replace("NOW()", "CURRENT_TIMESTAMP")
    assert allowed(guarded.sql).sql == guarded.sql


@pytest.mark.parametrize(
    ("sql", "reason"),
    [
        ("delete from rental", "no WHERE clause"),
        ("update rental set customer_id = 1", "no WHERE clause"),
        ("delete from log where line = 'x'", "no primary key"),
        ("insert into log (line) values ('x')", "no primary key"),
        ("insert into log values ('x')", "no primary key"),
        ("with r as (select 1) delete from rental where rental_id = 1", "WITH is not allowed"),
        (
            "delete from rental where customer_id in (with c as (select 1 as x) select x from c)",
            "WITH is not allowed",
        ),
        ("with rental as (select 1) delete from rental where true", "WITH is not allowed"),
        (
            "with gone as (delete from rental where true returning 1) select 1 from gone",
            "single INSERT, UPDATE or DELETE",
        ),
        ("update rental set customer_id = 1 from customer where true", "UPDATE ... FROM"),
        ("update rental, customer set active = 1 where true", "only one table"),
        ("update rental join customer on true set active = 1 where true", "only one table"),
        ("update rental partition (p) set customer_id = 1 where true", "only one table"),
        ("update rental tablesample system (5) set customer_id = 1 where true", "only one table"),
        ("delete from rental using customer where true", "DELETE ... USING"),
        ("delete rental from rental where true", "only one table"),
        ("delete from rental where true limit 5", "LIMIT is not allowed"),
        ("update rental set customer_id = 1 where true order by 1", "ORDER is not allowed"),
        ("delete from rental where true returning rental_id", "RETURNING"),
        ("insert into rental (customer_id) values (1) returning rental_id", "RETURNING"),
        ("insert into rental (customer_id) values (1) on conflict do nothing", "ON CONFLICT"),
        ("insert into rental (customer_id) select customer_id from customer", "INSERT ... SELECT"),
        ("insert into rental (customer_id) table customer", "INSERT ... SELECT"),
        ("insert into rental default values", "DEFAULT VALUES"),
        ("insert into rental values (1, now(), 1, now())", "name the columns"),
        ("insert into rental (customer_id) values (1), (2, 3)", "one value for each"),
        (
            "insert into rental (customer_id) values ((select max(customer_id) from customer))",
            "can't come from",
        ),
        ("insert into rental (customer_id) values (rental_id)", "can't come from"),
        ("insert into rental (customer_id, customer_id) values (1, 2)", "set twice"),
        ("update rental set customer_id = 1, Customer_ID = 2 where true", "set twice"),
        ("update rental set rental_id = 5 where rental_id = 4", "changing the primary key"),
        ("update stock set film = 5 where film = 4", "changing the primary key"),
        ("update rental r set r.customer_id = 1 where true", "without a table name"),
        ("update rental set (customer_id, return_date) = (1, null) where true", "column = value"),
        ("update rental set customer_id[1] = 1 where true", "column = value"),
        (
            "update rental set customer_id = (select max(customer_id) from customer) where true",
            "subqueries in SET",
        ),
        ("update rental set where true", "changes nothing"),
        ("delete from rental where rental_id = $1", "placeholders"),
        ("delete from rental where rental_id = %s", "placeholders"),
        (
            "delete from rental where rental_id in (select rental_id from rental limit 5)",
            "LIMIT and OFFSET",
        ),
        (
            "delete from rental where rental_id in (select rental_id from rental offset 5)",
            "LIMIT and OFFSET",
        ),
        (
            "delete from rental where rental_id in"
            " (select rental_id from rental fetch first 5 rows only)",
            "LIMIT and OFFSET",
        ),
        (
            "delete from rental where rental_id in"
            " (select rental_id from rental tablesample system (5))",
            "TABLESAMPLE",
        ),
        (
            "delete from rental where rental_id in"
            " (select distinct on (customer_id) rental_id from rental)",
            "DISTINCT ON",
        ),
        (
            "delete from rental where rental_id in (select row_number() over () from rental)",
            "window functions",
        ),
    ],
)
def test_rejected_by_the_write_rule(sql: str, reason: str):
    decision = decide(sql)
    assert decision.rule == "write", decision.reasons
    assert reason in decision.reasons[0]


@pytest.mark.parametrize(
    "sql",
    [
        "update rental set loyalty = 1 where rental_id = 4",
        "update rental set customer_id = loyalty where rental_id = 4",
        "update rental set customer_id = 1 where loyalty = 4",
        "update rental r set customer_id = 1 where rental.rental_id = 4",
        "delete from rental where loyalty = 4",
        "delete from rental r where r is not null",
        "delete from rental where ctid = '(0,1)'",
        'update rental set "Customer_ID" = 1 where rental_id = 4',
        "insert into rental (loyalty) values (1)",
    ],
)
def test_unknown_columns(sql: str):
    assert decide(sql).rule == "column"


def test_random_is_stopped_by_the_function_allowlist():
    assert decide("delete from rental where random() < 0.5").rule == "function"


def test_a_table_the_caller_may_not_use_is_rejected_in_a_subquery():
    context = GuardContext(
        tables=CONTEXT.tables,
        primary_keys=CONTEXT.primary_keys,
        allowed_tables=frozenset({RENTAL}),
        mode="read_write",
        default_schema="sandbox",
    )
    sql = "delete from rental where customer_id in (select customer_id from customer)"
    assert check(sql, context).rule == "table"


def selects(sql: str) -> tuple[str, str, list[tuple[str, str]]]:
    write = parse_write(allowed(sql), CONTEXT)
    select, columns = preview_select(write, CONTEXT)
    return (
        key_select(write).sql("postgres"),
        select.sql("postgres"),
        [(column.name, column.role) for column in columns],
    )


def test_delete_becomes_a_select_of_the_same_rows():
    keys, preview, columns = selects("delete from only sandbox.rental r where r.customer_id = 2")
    assert keys == (
        'SELECT r."rental_id" FROM ONLY sandbox.rental AS r WHERE r.customer_id = 2'
        ' ORDER BY r."rental_id"'
    )
    assert preview.startswith('SELECT r."rental_id", r."rental_date", r."customer_id",')
    assert columns[:2] == [("rental_id", "key"), ("rental_date", "value")]


def test_update_becomes_a_select_of_old_and_new_values():
    _, preview, columns = selects(
        'update stock set count = count - 1, "default" = default where film = 2 or film = 3'
    )
    assert preview == (
        'SELECT stock."store", stock."film", stock."count", count - 1, stock."default"'
        ' FROM stock WHERE film = 2 OR film = 3 ORDER BY stock."store", stock."film"'
    )
    assert columns == [
        ("store", "key"),
        ("film", "key"),
        ("count", "before"),
        ("count", "after"),
        ("default", "before"),
    ]


def test_insert_has_no_select():
    write = parse_write(allowed("insert into rental (customer_id) values (1)"), CONTEXT)
    with pytest.raises(ValueError, match="no rows to select"):
        key_select(write)


@pytest.mark.parametrize("sql", ["delete from rental where true", None])
def test_parse_write_needs_a_guarded_write(sql: Any):
    with pytest.raises(TypeError, match="GuardedQuery write"):
        parse_write(sql, CONTEXT)
    read = check("select 1", CONTEXT).guarded
    assert read is not None
    with pytest.raises(TypeError, match="GuardedQuery write"):
        parse_write(read, CONTEXT)


def test_parse_write_checks_against_the_context_it_is_given():
    guarded = allowed("delete from rental where true")
    with pytest.raises(Rejected, match="no primary key"):
        parse_write(guarded, GuardContext(tables=CONTEXT.tables, default_schema="sandbox"))
