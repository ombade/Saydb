"""The eval harness on the real sample database. Builds its variants under a prefix of its own."""

from collections.abc import Callable, Iterator
from datetime import date

import psycopg
import pytest
from dbsay.errors import LLMUnavailable
from proto.config import load_settings
from proto.db import connect_postgres
from proto.evals import run
from proto.evals.dataset import load_dataset
from proto.evals.models import Answer, Ask, Clarification, Dataset, Error, Outcome, RunReport
from proto.evals.systems import SystemOptions, load_system
from proto.evals.variants import PAGILA, create_variants, drop_variants, temporary_variants
from psycopg import sql

pytestmark = pytest.mark.integration

AS_OF = date(2022, 8, 24)
PREFIX = "evaltest"
CHANGED = {
    "film": "film_id",
    "customer": "customer_id",
    "inventory": "inventory_id",
    "film_actor": "actor_id, film_id",
    "film_category": "film_id, category_id",
    "rental": "rental_id",
    "payment": "payment_id",
}


@pytest.fixture(scope="module")
def admin() -> Iterator[psycopg.Connection]:
    with connect_postgres(load_settings(), "pagila", "admin") as connection:
        connection.autocommit = True
        drop_variants(connection, PREFIX)
        yield connection
        for prefix in (PREFIX, f"{PREFIX}_other"):
            drop_variants(connection, prefix)


@pytest.fixture(scope="module")
def variants(admin: psycopg.Connection) -> tuple[str, ...]:
    return create_variants(admin, PAGILA, count=2, as_of=AS_OF, prefix=PREFIX)


@pytest.fixture
def reader() -> Iterator[psycopg.Connection]:
    with connect_postgres(load_settings(), "pagila") as connection:
        connection.autocommit = True
        yield connection


def fingerprint(admin: psycopg.Connection, schema: str) -> dict[str, str]:
    """Hash every row of every changed table, in key order."""
    hashes = {}
    for table, key in CHANGED.items():
        query = sql.SQL("select md5(string_agg(t::text, '|' order by {})) from {} t").format(
            sql.SQL(key), sql.Identifier(schema, table)
        )
        row = admin.execute(query).fetchone()
        assert row is not None
        hashes[table] = row[0]
    return hashes


def scalar(connection: psycopg.Connection, query: str, schema: str) -> object:
    connection.execute(sql.SQL("set search_path = {}").format(sql.Identifier(schema)))
    row = connection.execute(query.encode()).fetchone()
    assert row is not None
    return row[0]


def test_same_seed_builds_the_same_rows(admin: psycopg.Connection, variants: tuple[str, ...]):
    first = [fingerprint(admin, name) for name in variants]
    others = create_variants(admin, PAGILA, count=2, as_of=AS_OF, prefix=f"{PREFIX}_other")
    assert [fingerprint(admin, name) for name in others] == first
    create_variants(admin, PAGILA, count=1, as_of=AS_OF, prefix=PREFIX)  # over the old one
    assert fingerprint(admin, variants[0]) == first[0]
    assert all(first[0][table] != first[1][table] for table in CHANGED)
    create_variants(admin, PAGILA, count=1, as_of=AS_OF, seed=1, prefix=f"{PREFIX}_other")
    assert fingerprint(admin, others[0]) != first[0]


@pytest.mark.parametrize(
    "broken",
    [
        "select count(*) from rental where rental_date >= '2022-08-24'",
        "select count(*) from payment where payment_date >= '2022-08-24'",
        # pg-038, pg-041 and pg-060 read differently if a customer has no payments or rentals
        "select count(*) from customer c"
        " where not exists (select from payment p where p.customer_id = c.customer_id)"
        " or not exists (select from rental r where r.customer_id = c.customer_id)",
        "select count(*) from payment p"
        " where not exists (select from rental r where r.rental_id = p.rental_id)",
        "select count(*) from rental where return_date < rental_date",
    ],
)
def test_variant_data_makes_sense(
    reader: psycopg.Connection, variants: tuple[str, ...], broken: str
):
    for name in variants:
        assert scalar(reader, broken, name) == 0


def test_dates_of_a_rental_move_together(reader: psycopg.Connection, variants: tuple[str, ...]):
    """Otherwise the variants would change how long films were kept."""
    changed = (
        "select count(*) from rental r join public.rental b using (rental_id)"
        " where r.return_date - r.rental_date is distinct from b.return_date - b.rental_date"
    )
    for name in variants:
        assert scalar(reader, changed, name) == 0


def test_views_and_the_rating_type_work_for_the_read_role(
    reader: psycopg.Connection, variants: tuple[str, ...]
):
    for name in variants:
        payments = scalar(reader, "select sum(amount) from payment", name)
        assert scalar(reader, "select sum(total_sales) from sales_by_store", name) == payments
        in_list = scalar(reader, "select count(distinct fid) from film_list", name)
        assert 0 < int(str(in_list)) < 1000
        rated = "select count(*) > 0 from film where rating = 'PG'::mpaa_rating"
        assert scalar(reader, rated, name)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            reader.execute(sql.SQL("delete from {}").format(sql.Identifier(name, "rental")))


def test_a_schema_it_did_not_build_is_left_alone(admin: psycopg.Connection):
    name = f"{PREFIX}_own_1"
    admin.execute(sql.SQL("create schema {}").format(sql.Identifier(name)))
    try:
        assert drop_variants(admin, f"{PREFIX}_own") == ()
        with pytest.raises(RuntimeError, match="not an eval variant"):
            create_variants(admin, PAGILA, count=1, as_of=AS_OF, prefix=f"{PREFIX}_own")
    finally:
        admin.execute(sql.SQL("drop schema {}").format(sql.Identifier(name)))


def test_variants_go_away_after_a_failure(admin: psycopg.Connection):
    prefix = f"{PREFIX}_block"

    def fail_inside() -> None:
        with temporary_variants(admin, PAGILA, count=1, as_of=AS_OF, prefix=prefix):
            raise ZeroDivisionError

    with pytest.raises(ZeroDivisionError):
        fail_inside()
    query = "select count(*) from pg_namespace where nspname = %s"
    assert admin.execute(query, [f"{prefix}_1"]).fetchone() == (0,)


def test_two_runs_cannot_share_a_prefix(admin: psycopg.Connection):
    prefix = f"{PREFIX}_block"
    with connect_postgres(load_settings(), "pagila", "admin") as second:
        second.autocommit = True
        with temporary_variants(admin, PAGILA, count=0, as_of=AS_OF, prefix=prefix):
            waiting = temporary_variants(second, PAGILA, count=0, as_of=AS_OF, prefix=prefix)
            with pytest.raises(RuntimeError, match="another run"):
                waiting.__enter__()
        with temporary_variants(second, PAGILA, count=0, as_of=AS_OF, prefix=prefix) as names:
            assert names == ()


def select(*ids: str) -> Dataset:
    dataset = load_dataset("pagila")
    chosen = tuple(question for question in dataset.questions if question.id in ids)
    assert len(chosen) == len(ids)
    return dataset.model_copy(update={"questions": chosen})


def evaluate(system: Callable[[Ask], Outcome], dataset: Dataset, k: int = 3) -> RunReport:
    return run(system, dataset, k, prefix=f"{PREFIX}_run")


def test_gold_scores_100_percent():
    dataset = load_dataset("pagila")
    report = evaluate(load_system("gold", SystemOptions(dataset)).ask, dataset)
    assert [(r.id, r.reason) for r in report.results if not r.passed] == []
    assert report.metrics.execution_accuracy == 1.0
    assert report.metrics.clarification_recall == 1.0
    assert report.metrics.false_ask_rate == 0.0
    for result in report.results:
        assert len(result.checks) == (4 if result.expect == "answer" else 0)
        if "empty" not in result.tags:
            assert all(check.gold_rows for check in result.checks), result.id


# Each gives the gold answer on the base data and is wrong.
LUCKY = {
    "pg-001": "select max(film_id) from film",
    # counts only rentals with a payment, which is all of them in Pagila
    "pg-010": "select count(distinct r.rental_id) from rental r join payment p"
    " on p.rental_id = r.rental_id"
    " where r.rental_date >= '2022-07-01' and r.rental_date < '2022-08-01'",
    "pg-048": "select title from film where title = 'BUCKET BROTHERHOOD'",
    # the right number today, typed in
    "pg-045": "select 546",
}


def test_lucky_queries_pass_on_the_base_data_and_fail_on_a_variant():
    report = evaluate(lambda ask: Answer(sql=LUCKY[ask.id]), select(*LUCKY))
    for result in report.results:
        assert result.checks[0].schema_name == "public"
        assert result.checks[0].matched, result.id
        assert not result.passed, result.id
        assert result.checks[-1].schema_name.startswith(f"{PREFIX}_run_")
    assert report.metrics.base_accuracy == 1.0
    assert report.metrics.execution_accuracy == 0.0


def test_right_answers_written_another_way_pass():
    """Schema names, another column order, a view, no tie-break and a float all have to work."""
    answers = {
        "pg-002": "select avg(rental_rate::float) from public.film",
        "pg-005": "select count(*) as films, rating from public.film f"
        " where rating in ('G'::mpaa_rating, 'PG', 'PG-13', 'R')"
        " or rating = 'NC-17'::public.mpaa_rating"
        " group by f.rating",
        "pg-016": "select first_name, last_name, sum(amount) from public.customer"
        " join public.payment using (customer_id) group by customer.customer_id"
        " order by 3 desc limit 5",
        "pg-022": "select trim(l.name::text), f.length from film f"
        " join language l using (language_id) where f.title = 'ACADEMY DINOSAUR'",
        "pg-031": "with m as (select date_trunc('month', payment_date)::date as month,"
        " sum(amount) as total from public.payment group by 1)"
        " select month, total, total - lag(total) over (order by month) from m order by 1",
    }
    report = evaluate(lambda ask: Answer(sql=answers[ask.id]), select(*answers), k=1)
    assert [(r.id, r.reason) for r in report.results if not r.passed] == []


def test_every_kind_of_failure_is_recorded_and_the_run_goes_on():
    private = "row with ELEANOR HUNT"

    def system(ask: Ask) -> Outcome:
        assert ask.as_of == AS_OF
        if ask.id == "pg-001":
            raise KeyError(private)
        replies: dict[str, Outcome] = {
            "pg-002": Error(message="gave up after 3 attempts"),
            "pg-003": Clarification(clarifying_question="Longest in minutes?"),
            "pg-004": Answer(sql="delete from customer"),
            "pg-005": Answer(sql="select 'ELEANOR HUNT'::int"),
            "pg-006": Answer(sql="select n from generate_series(1, 20000) as t(n)"),
            "pg-007": Answer(sql="select count(*) from payment_p2022_07"),
            "pg-051": Answer(sql="select 1"),
            "pg-052": Clarification(clarifying_question="Better by what?"),
        }
        return replies[ask.id]

    ids = [f"pg-{number:03}" for number in (*range(1, 8), 51, 52)]
    report = evaluate(system, select(*ids), k=0)
    results = {result.id: result for result in report.results}
    assert results["pg-001"].outcome == "crash"
    assert (results["pg-001"].reason or "").startswith("KeyError at test_evals_on_pagila.py:")
    expected = {
        "pg-002": "gave up after 3 attempts",
        "pg-003": "asked a question that wasn't needed",
        "pg-004": "public: guard_rejected: DELETE statements are not allowed",
        "pg-006": "public: more than 10000 rows",
        "pg-051": "answered, but should have asked a question first",
        "pg-052": None,
    }
    assert {name: results[name].reason for name in expected} == expected
    assert "query_failed: invalid input syntax" in (results["pg-005"].reason or "")
    assert "unknown table" in (results["pg-007"].reason or "")
    assert private not in report.model_dump_json()
    assert [result.id for result in report.results if result.passed] == ["pg-052"]
    assert report.metrics.crashes == 1


def test_limit_takes_the_first_questions():
    report = run(lambda _: Error(message="no"), load_dataset("pagila"), k=0, limit=2)
    assert [result.id for result in report.results] == ["pg-001", "pg-002"]


def test_no_score_when_the_provider_gives_up():
    def system(ask: Ask) -> Outcome:
        if ask.id == "pg-002":
            raise LLMUnavailable("the model's rate limit is used up")
        return Answer(sql="select count(*) from film")

    with pytest.raises(LLMUnavailable):
        run(system, load_dataset("pagila"), k=0)
