"""When two results count as the same answer (LLD 19.2)."""

from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from itertools import product
from typing import Any

import pytest
from dbsay.evals.compare import Comparison, compare, normalise

pytestmark = pytest.mark.unit


def same(gold: list[tuple[Any, ...]], predicted: list[tuple[Any, ...]], ordered: bool = False):
    return compare(
        gold,
        predicted,
        gold_width=len(gold[0]),
        predicted_width=len(predicted[0]),
        order_matters=ordered,
    )


def test_order_counts_only_when_the_question_asks_for_one():
    gold = [("India", 60), ("China", 53)]
    predicted = [("China", 53), ("India", 60)]
    assert same(gold, predicted).matched
    assert same(gold, predicted, ordered=True) == Comparison(
        False, "the right rows in the wrong order"
    )
    assert same(gold, list(gold), ordered=True).matched


@pytest.mark.parametrize(
    ("left", "right"),
    [
        (5, Decimal("5.00")),
        (5, 5.0),
        (Decimal("2.98"), 2.98),
        (0.1 + 0.2, Decimal("0.3")),
        (Decimal("115.2720000000000000"), 115.272),
        (Decimal("4.2006674"), 4.2006671),
        (Decimal("0.1234565"), 0.1234565),  # halfway between two roundings
        (0.0, -0.0),
        (10**40, Decimal(10) ** 40),
        (float("nan"), Decimal("NaN")),
        (float("inf"), Decimal("Infinity")),
    ],
)
def test_equal_numbers(left: Any, right: Any):
    assert normalise(left) == normalise(right)
    assert hash(normalise(left)) == hash(normalise(right))


@pytest.mark.parametrize(
    ("left", "right"),
    [
        (Decimal("4.200667"), Decimal("4.200669")),
        (5, "5"),
        (1, True),
        (0, None),
        ("", None),
        (0, False),
        ("G", "g"),
        (" G", "G"),
        (["a", "b"], ["b", "a"]),
        (datetime(2022, 7, 1, 0, 0, 1, tzinfo=UTC), date(2022, 7, 1)),
        (date(2022, 7, 1), "2022-07-01"),
    ],
)
def test_different_values(left: Any, right: Any):
    assert normalise(left) != normalise(right)


def test_null_equals_null():
    assert same([(1, None)], [(1, None)]).matched
    assert not same([(1, None)], [(1, 0)]).matched


def test_timestamps_compare_in_utc_and_a_date_is_its_midnight():
    paris = timezone(timedelta(hours=2))
    utc = datetime(2022, 7, 1, tzinfo=UTC)
    assert normalise(utc) == normalise(datetime(2022, 7, 1, 2, tzinfo=paris))
    assert normalise(utc) == normalise(datetime(2022, 7, 1))
    assert normalise(utc) == normalise(date(2022, 7, 1))


def test_char_padding_is_ignored():
    assert same([("English             ", 86)], [("English", 86)]).matched


def test_array_elements_are_normalised():
    assert normalise([Decimal("1.0"), None]) == normalise([1, None])


def test_duplicates_count():
    gold = [("SUSAN", "DAVIS"), ("SUSAN", "DAVIS"), ("ED", "CHASE")]
    assert not same(gold, [gold[0], gold[2], gold[2]]).matched
    assert same(gold, gold[:2]).reason == "2 rows, expected 3"


def test_columns_may_come_in_another_order():
    gold = [(1, "G", 10), (2, "PG", 20)]
    assert same(gold, [("PG", 20, 2), ("G", 10, 1)]).matched
    assert not same(gold, [("PG", 20, 2), ("G", 10, 1)], ordered=True).matched
    assert same(gold, [("G", 10, 1), ("PG", 20, 2)], ordered=True).matched


def test_another_number_of_columns_fails_even_without_rows():
    assert same([(1,)], [(1, 2)]).reason == "2 columns, expected 1"
    empty = compare([], [], gold_width=1, predicted_width=2, order_matters=False)
    assert not empty.matched
    assert compare([], [], gold_width=1, predicted_width=1, order_matters=False).matched


def test_same_columns_paired_differently_do_not_match():
    result = same([("a", 1), ("b", 2)], [("a", 2), ("b", 1)])
    assert result == Comparison(
        False, "the right values in each column, combined into different rows"
    )


def test_order_of_columns_with_the_same_values_is_found_by_their_rows():
    gold = [(1, 2, "x"), (2, 3, "y"), (3, 1, "z")]
    assert same(gold, [(b, name, a) for a, b, name in gold]).matched


def test_identical_columns_do_not_multiply_the_search():
    gold = [(0,) * 30 + (1, 2), (0,) * 30 + (2, 1)]
    predicted = [(0,) * 30 + (1, 1), (0,) * 30 + (2, 2)]
    assert "different rows" in (same(gold, predicted).reason or "")


def test_search_for_a_column_order_gives_up():
    """Rows with an even number of ones against rows with an odd number: any 7 of the 8 columns
    agree, so every one of the 40,320 orders fails only at the last column."""
    rows = list(product((0, 1), repeat=8))
    even = [row for row in rows if sum(row) % 2 == 0]
    odd = [row for row in rows if sum(row) % 2 == 1]
    result = same(even, odd)
    assert result.reason == "no match found before the limit on column orders to try"


def test_documents_match_whatever_the_order_of_their_keys():
    gold = [({"city": "Leeds", "size": {"w": Decimal("1.50"), "h": 2}},)]
    assert same(gold, [({"size": {"h": 2.0, "w": 1.5}, "city": "Leeds "},)]).matched
    assert not same(gold, [({"size": {"h": 2.0, "w": 1.6}, "city": "Leeds"},)]).matched
    assert not same(gold, [({"city": "Leeds"},)]).matched


def test_a_list_inside_a_document_keeps_its_order():
    gold = [({"tags": ["vip", "new"]},)]
    assert same(gold, [({"tags": ["vip", "new"]},)]).matched
    assert not same(gold, [({"tags": ["new", "vip"]},)]).matched


def test_the_reason_never_holds_a_value():
    reasons = [
        same([("Canada", 5)], [("Norway", 5)]).reason,
        same([("Canada", 5), ("Peru", 6)], [("Canada", 6), ("Peru", 5)]).reason,
    ]
    for reason in reasons:
        assert reason
        assert not any(value in reason for value in ("Canada", "Norway", "Peru", "6"))
