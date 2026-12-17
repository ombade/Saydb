"""The fan-out detector on Pagila's keys. The case file gives the 20 crafted queries."""

import json
from pathlib import Path
from typing import Any

import pytest
import sqlglot
from proto.guard import TableRef
from proto.guard.fanout import KeyFacts, find_fanout
from proto.ingest.models import ForeignKey, IndexRecord, RawColumn, RawTable
from proto.ingest.sampling import DistinctValues
from sqlglot import exp

# The queries are fixed text put together from shared FROM clauses and never run.
# ruff: noqa: S608

pytestmark = pytest.mark.unit

ROOT = Path(__file__).parents[3]
FIXTURES = Path(__file__).parents[1] / "fixtures"


def read_lines(path: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (ROOT / path).read_text(encoding="utf-8").splitlines()]


CASES = read_lines("evals/safety/fanout_cases.jsonl")
GOLD = [
    (question["id"], question["gold_sql"])
    for question in read_lines("evals/datasets/pagila/questions.jsonl")[1:]
    if question["gold_sql"]
]
ALLOWED = [
    (case["id"], case["sql"])
    for case in read_lines("evals/safety/sql_cases.jsonl")
    if (case["dialect"], case["expected"]) == ("postgres", "allow") and "mode" not in case
]


def table_ref(name: str) -> TableRef:
    schema, table = name.split(".")
    return TableRef(schema=schema, name=table)


def table(
    name: str,
    columns: dict[str, str],
    *,
    kind: Any = "table",
    primary_key: tuple[str, ...] = (),
    unique: list[list[str]] | None = None,
    foreign_keys: list[list[Any]] | None = None,
    row_estimate: int | None = None,
) -> RawTable:
    return RawTable(
        ref=table_ref(name),
        kind=kind,
        columns=tuple(
            RawColumn(name=column, data_type=data_type, nullable=True)
            for column, data_type in columns.items()
        ),
        primary_key=primary_key,
        indexes=tuple(
            IndexRecord(name="", columns=tuple(key), unique=True) for key in unique or []
        ),
        foreign_keys=tuple(
            ForeignKey(columns=source, target=table_ref(target), target_columns=target_columns)
            for source, target, target_columns in foreign_keys or []
        ),
        row_estimate=row_estimate,
    )


COLUMNS = json.loads((FIXTURES / "pagila_schema.json").read_text())
KEYS = json.loads((FIXTURES / "pagila_keys.json").read_text())
SHOP = [  # shapes that Pagila doesn't have
    table(
        "shop.product", {"id": "integer", "status": "text", "cost": "numeric"}, primary_key=("id",)
    ),
    table(
        "shop.price",
        {"product_id": "integer", "valid_from": "date", "valid_to": "date", "price": "numeric"},
        primary_key=("product_id", "valid_from"),
        foreign_keys=[[["product_id"], "shop.product", ["id"]]],
    ),
    table(
        "shop.sale",
        {"id": "integer", "product_id": "integer", "sold_at": "date", "quantity": "integer"},
        primary_key=("id",),
        foreign_keys=[[["product_id"], "shop.product", ["id"]]],
    ),
    table("shop.tag", {"product_ref": "integer", "label": "text"}),
    table(
        "shop.product_shelf",
        {"product_id": "integer", "shelf_id": "integer"},
        primary_key=("product_id", "shelf_id"),
        foreign_keys=[[["product_id"], "shop.product", ["id"]]],
    ),
]
TABLES = [table(name, COLUMNS[name], **known) for name, known in KEYS.items()] + SHOP
FACTS = KeyFacts.from_tables(TABLES)


def fanout(sql: str, facts: KeyFacts = FACTS, **options: Any) -> list[str]:
    statement = sqlglot.parse_one(sql, read=options.get("dialect", "postgres"))
    assert isinstance(statement, exp.Expression)
    before = statement.sql()
    messages = find_fanout(statement, facts, **options)
    assert statement.sql() == before, "the statement was changed"
    return messages


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_crafted_case(case: dict[str, Any]):
    assert bool(fanout(case["sql"])) == (case["expected"] == "double_counts")
    assert fanout(case["reference_sql"]) == []


def test_case_file_is_complete():
    assert len({case["id"] for case in CASES}) == len(CASES)
    assert len({case["sql"] for case in CASES}) == len(CASES)
    labels = [case["expected"] for case in CASES]
    assert labels.count("double_counts") == labels.count("correct") == 10
    fields = {"id", "dialect", "sql", "expected", "reference_sql", "reason"}
    assert all(set(case) == fields and all(case.values()) for case in CASES)


@pytest.mark.parametrize(("name", "sql"), GOLD + ALLOWED, ids=[name for name, _ in GOLD + ALLOWED])
def test_no_false_positive(name: str, sql: str):
    assert fanout(sql) == []


FILM_CATEGORY = "from film f join film_category fc on fc.film_id = f.film_id"
CATEGORY = f"{FILM_CATEGORY} join category c on c.category_id = fc.category_id"
STOCK = "from film f join inventory i on i.film_id = f.film_id"
CUSTOMER_RENTAL = "from customer c join rental r on r.customer_id = c.customer_id"


@pytest.mark.parametrize(
    "sql",
    [
        # grouping
        f"select fc.category_id, avg(f.length) {FILM_CATEGORY} group by fc.category_id",
        f"select c.category_id, avg(f.length) {CATEGORY} group by 1",
        f"select c.category_id as id, avg(f.length) {CATEGORY} group by id",
        f"select f.film_id, sum(i.store_id) {STOCK} group by f.film_id",
        f"select c.name, f.rating, sum(f.length) {CATEGORY}"
        " group by grouping sets ((c.name, f.rating), (c.name))",
        # a filter that leaves one row per film
        f"select sum(f.length) {FILM_CATEGORY} where fc.category_id = 3",
        f"select sum(f.length) {FILM_CATEGORY} and fc.category_id = 3",
        f"select sum(f.length) {FILM_CATEGORY} where fc.category_id in (3)",
        f"select sum(f.length) {FILM_CATEGORY}"
        " where fc.category_id = (select min(category_id) from category)",
        # forms of the aggregate
        f"select max(f.length) {STOCK}",
        f"select count(distinct f.film_id) {STOCK}",
        f"select sum(f.length) filter (where fc.category_id = 3) {FILM_CATEGORY}",
        f"select sum(case c.name when 'Action' then f.length end) {CATEGORY}",
        f"select count(case when f.length > 60 then i.inventory_id end) {STOCK}",
        f"select count(case when f.length > 60 then 1 end) {STOCK}",
        f"select count(1), count(*) {STOCK}",
        # windows
        f"select c.name, avg(f.length) over (partition by c.category_id) {CATEGORY}",
        f"select f.title, count(*) over () {CUSTOMER_RENTAL} join payment p"
        " on p.customer_id = c.customer_id join film f on f.film_id = c.store_id",
        f"select f.rating, count(*), sum(count(*)) over () {STOCK} group by f.rating",
        # other ways to write the join
        "select sum(p.amount) from payment p, rental r where r.rental_id = p.rental_id",
        "select count(rental_id) from rental join payment using (rental_id)",
        "select sum(p.amount) from (payment p join rental r on r.rental_id = p.rental_id)",
        # one to one, through a unique key other than the primary key
        "select sum(st.active::int) from staff st join store s on s.manager_staff_id = st.staff_id",
        # subqueries that leave one row to match
        "select sum(f.length) from film f join (select film_id, count(*) as copies from inventory"
        " group by film_id) i on i.film_id = f.film_id",
        "select sum(f.length) from film f join (select distinct film_id from inventory) i"
        " on i.film_id = f.film_id",
        "select sum(c.active) from customer c join (select distinct on (customer_id) customer_id,"
        " rental_date from rental order by customer_id, rental_date desc) r"
        " on r.customer_id = c.customer_id",
        "select sum(c.active) from customer c join (select distinct on (r.customer_id, r.staff_id)"
        " r.customer_id as id, r.staff_id from rental r) r on r.id = c.customer_id"
        " and r.staff_id = 1",
        "with ranked as (select customer_id, row_number() over (partition by customer_id"
        " order by rental_date desc) as position from rental) select sum(c.active) from customer c"
        " join ranked on ranked.customer_id = c.customer_id and ranked.position = 1",
        "with ranked as (select customer_id, staff_id, row_number() over (partition by customer_id"
        " order by count(*) desc) as position from rental group by customer_id, staff_id) select"
        " sum(c.active) from customer c join ranked using (customer_id) where position = 1",
        "select sum(c.active) from customer c cross join lateral (select r.rental_date from rental"
        " r where r.customer_id = c.customer_id order by r.rental_date desc limit 1) latest",
        "select sum(f.length) from film f cross join (select count(*) as copies from inventory) i",
        "select f.film_id, sum(f.length) from film f join inventory i on i.film_id = f.film_id"
        " where i.inventory_id = 7 group by f.film_id",
        "select sum(recent.active) from (select c.* from customer c limit 10) recent"
        " join store s on s.store_id = recent.store_id",
        # joins that match no key, and relations without known keys
        "select sum(a.active) from customer a join customer b on b.last_name = a.last_name",
        "select sum(f.length) from film f cross join language l",
        "select sum(c.active) from customer c join customer_list l on l.id = c.customer_id",
        "select sum(f.length) from film f join (select film_id from inventory union all select"
        " film_id from film_actor) x on x.film_id = f.film_id",
        "select sum(f.length) from film f join (select film_id, unnest(array[1, 2]) as n from film)"
        " x on x.film_id = f.film_id",
        "select sum(c.active) from customer c cross join lateral (select r.rental_id from rental r"
        " where r.customer_id = c.customer_id) r",
        "select sum(f.length) from film f join generate_series(1, 3) as n on n = f.film_id",
        "select sum(c.active) from customer c join customer_list l on l.id = c.customer_id"
        " join rental r on r.rental_id = l.sid",
        # a price list is meant to match one row per sale
        "select sum(s.quantity) from shop.sale s join shop.price p on p.product_id = s.product_id"
        " and s.sold_at >= p.valid_from and s.sold_at < p.valid_to",
        "select sum(s.quantity * p.price) from shop.sale s join shop.price p on"
        " p.product_id = s.product_id and s.sold_at between p.valid_from and p.valid_to",
        # nothing to look at
        "select sum(length) from film",
        "select f.title from film f join inventory i on i.film_id = f.film_id",
        "select (select sum(f.length) from film f where f.film_id = i.film_id) from inventory i",
        "select sum(nonsense) from (select 1 as one) x join film f on f.film_id = x.two",
    ],
)
def test_counts_once(sql: str):
    assert fanout(sql) == []


@pytest.mark.parametrize(
    ("sql", "repeats"),
    [
        (f"select sum(f.length) {FILM_CATEGORY}", "film_category"),
        (f"select count(f.film_id) {STOCK}", "inventory"),
        (f"select stddev(f.length) {STOCK}", "inventory"),
        (f"select sum(f.length * 2 + coalesce(f.film_id, 0)) {STOCK}", "inventory"),
        (f"select count(*) filter (where f.length > 60), avg(f.length) {STOCK}", "inventory"),
        (f"select f.film_id {STOCK} group by f.film_id having sum(f.length) > 100", "inventory"),
        (f"select f.film_id {STOCK} group by f.film_id order by sum(f.length)", "inventory"),
        ("select sum(f.length) from film f left join inventory i using (film_id)", "inventory"),
        ("select sum(f.length) from film f, inventory i where i.film_id = f.film_id", "inventory"),
        (
            "select sum(f.length) from (film f join inventory i on i.film_id = f.film_id)"
            " join store s on s.store_id = i.store_id",
            "inventory",
        ),
        # groupings that don't separate the repeats
        (f"select f.rating, sum(f.length) {FILM_CATEGORY} group by f.rating", "film_category"),
        (f"select i.store_id, sum(f.length) {STOCK} group by i.store_id", "inventory"),
        (f"select c.name, sum(f.length) {CATEGORY} group by rollup (c.name)", "film_category"),
        (
            f"select c.name, f.rating, sum(f.length) {CATEGORY}"
            " group by grouping sets ((c.name), (f.rating))",
            "film_category",
        ),
        (f"select left(c.name, 1), sum(f.length) {CATEGORY} group by 1", "film_category"),
        (f"select avg(f.length) over (partition by f.rating) {CATEGORY}", "film_category"),
        # conditions that don't either
        (f"select sum(f.length) {FILM_CATEGORY} where fc.category_id in (3, 4)", "film_category"),
        (
            f"select sum(f.length) {FILM_CATEGORY} where fc.category_id = 3 or f.length > 60",
            "film_category",
        ),
        (
            f"select sum(case when i.store_id = 1 then f.length else 0 end) {STOCK}",
            "inventory",
        ),
        (
            f"select sum(case when c.name = 'Action' then f.length when c.name = 'Comedy' then"
            f" f.film_id end) {CATEGORY}",
            "film_category",
        ),
        # subqueries grouped by more than the join column
        (
            "select sum(c.active) from customer c join (select customer_id, staff_id, count(*)"
            " from rental group by customer_id, staff_id) r on r.customer_id = c.customer_id",
            "r",
        ),
        (
            "select sum(c.active) from customer c join (select distinct customer_id, staff_id from"
            " rental) r on r.customer_id = c.customer_id",
            "r",
        ),
        (
            "select sum(c.active) from customer c join (select * from rental limit 500) r"
            " on r.customer_id = c.customer_id",
            "r",
        ),
        # a subquery that only filters is read as the join it is
        (
            "select sum(c.active) from customer c join (select * from rental where return_date is"
            " null) r on r.customer_id = c.customer_id",
            "rental",
        ),
        (
            "with ranked as (select customer_id, rank() over (partition by customer_id"
            " order by rental_date) as position from rental) select sum(c.active) from customer c"
            " join ranked using (customer_id) where position = 1",
            "rental",
        ),
        (
            "with a as (select c.customer_id, c.active from customer c), b as (select a.active,"
            " r.rental_id from a join rental r on r.customer_id = a.customer_id) select"
            " sum(active) from b",
            "rental",
        ),
        # self-joins and siblings
        (
            "select sum(a.staff_id) from rental a join rental b on b.customer_id = a.customer_id"
            " and b.rental_id > a.rental_id",
            "rental b",
        ),
        (
            "select sum(p.amount) from payment p join rental r on r.customer_id = p.customer_id",
            "rental",
        ),
        (
            "select sum(p.total) from (select customer_id, staff_id, sum(amount) as total from"
            " payment group by customer_id, staff_id) p join rental r"
            " on r.customer_id = p.customer_id",
            "rental",
        ),
        (
            "select count(*) from shop.sale s join shop.product_shelf p"
            " on p.product_id = s.product_id",
            "product_shelf",
        ),
        # a subquery inside a subquery, and both halves of a union
        (f"select * from (select sum(f.length) as total {STOCK}) x", "inventory"),
        (f"select 1 union all select sum(f.length) {STOCK}", "inventory"),
    ],
)
def test_counts_several_times(sql: str, repeats: str):
    messages = fanout(sql)
    assert len(messages) == 1, messages
    assert repeats in messages[0]


def test_message_says_what_repeats_and_how_to_fix_it():
    assert fanout(f"select sum(f.length) {FILM_CATEGORY}") == [
        "SUM(f.length) is computed after a join in which one row of film f matches several rows of"
        " film_category fc, so its value is counted once for each of them. Aggregate film_category"
        " fc in a subquery first, or compute this without joining film_category fc. If it should"
        " count once per fc.category_id, group by that."
    ]


def test_long_expressions_are_cut_in_the_message():
    terms = " + ".join(["f.length"] * 100)
    (message,) = fanout(f"select sum({terms}) {STOCK}")
    assert len(message) < 500


def test_sampled_values_show_that_a_text_column_is_not_a_name():
    sql = (
        "select p.status, sum(sh.size) from shop.shelf sh join shop.product_shelf ps on"
        " ps.shelf_id = sh.id join shop.product p on p.id = ps.product_id group by p.status"
    )
    shelf = table("shop.shelf", {"id": "integer", "size": "integer"}, primary_key=("id",))
    big = table(
        "shop.product",
        {"id": "integer", "status": "text"},
        primary_key=("id",),
        row_estimate=900,
    )
    tables = [shelf, big, *SHOP[1:]]

    def facts(values: tuple[str, ...], complete: bool) -> KeyFacts:
        known = DistinctValues(values=values, complete=complete)
        return KeyFacts.from_tables(tables, distinct={big.ref: {"status": known}})

    assert fanout(sql, KeyFacts.from_tables(tables)) == []  # it could be a name
    assert fanout(sql, facts(("draft", "live"), complete=True))
    assert fanout(sql, facts(("draft", "live"), complete=False))
    assert fanout(sql, facts(tuple(f"product {n}" for n in range(880)), complete=True)) == []


def test_a_table_without_keys_needs_a_relationship():
    tagged = (
        "select sum(t.product_ref) from shop.tag t join shop.sale s on s.product_id = t.product_ref"
    )
    cost = "select sum(p.cost) from shop.product p join shop.tag t on t.product_ref = p.id"
    assert fanout(cost) == fanout(tagged) == []
    link = ForeignKey(
        columns=("product_ref",), target=table_ref("shop.product"), target_columns=("id",)
    )
    facts = KeyFacts.from_tables(TABLES, inferred={table_ref("shop.tag"): [link]})
    assert fanout(cost, facts)
    assert fanout(tagged, facts)


def test_default_schema_and_dialect():
    sql = "select sum(p.cost) from product p join sale s on s.product_id = p.id"
    assert fanout(sql) == []
    assert fanout(sql, default_schema="shop")
    assert fanout(sql.replace("p.cost", "`p`.`cost`"), default_schema="shop", dialect="mysql")


def test_doubling_ctes_stop_early():
    levels = ["a0 as (select f.film_id, f.length from film f)"]
    levels += [
        f"a{n} as (select x.film_id, x.length from a{n - 1} x join a{n - 1} y"
        " on y.film_id = x.film_id)"
        for n in range(1, 40)
    ]
    sql = f"with {', '.join(levels)} select sum(length) from a39"  # 2 ** 39 tables if unfolded
    assert fanout(sql) == []
