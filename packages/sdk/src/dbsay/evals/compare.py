"""Decide whether two query results are the same answer (LLD 19.2)."""

from collections import Counter
from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import MAX_EMAX, MAX_PREC, MIN_EMIN, ROUND_HALF_EVEN, Context, Decimal

PLACES = Decimal("0.000001")
# The default context fails on numbers with more than 28 digits.
EXACT = Context(prec=MAX_PREC, Emax=MAX_EMAX, Emin=MIN_EMIN, rounding=ROUND_HALF_EVEN)
MAX_PERMUTATION_CHECKS = 1_000

Row = tuple[Hashable, ...]


@dataclass(frozen=True)
class Comparison:
    """`reason` says what differs, without any value from the results."""

    matched: bool
    reason: str | None = None


def normalise(value: object) -> Hashable:
    """Return a form in which equal answers are equal.

    - Numbers are rounded to 6 places, whatever their type. A boolean is not a number.
    - Timestamps become UTC ISO strings; one without a zone is taken as UTC. A date counts as
      midnight, so `date_trunc('day', t)` equals `t::date`.
    - Trailing spaces go, because char(n) columns are padded and a cast to text drops the padding.
    - The keys of an object can come in any order, and its values follow these rules too.
    - NULL equals NULL and nothing else, not even an empty string.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return ("boolean", value)
    if isinstance(value, int | float | Decimal):
        return _number(value)
    if isinstance(value, str):
        return value.rstrip(" ")
    if isinstance(value, datetime):
        aware = value if value.tzinfo else value.replace(tzinfo=UTC)
        return ("timestamp", aware.astimezone(UTC).isoformat())
    if isinstance(value, date):
        return normalise(datetime.combine(value, time()))
    if isinstance(value, time):
        return ("time", value.isoformat())
    if isinstance(value, timedelta):
        return ("interval", value)
    if isinstance(value, list | tuple):
        return ("array", tuple(normalise(item) for item in value))
    if isinstance(value, Mapping):
        pairs = [(str(name), normalise(inner)) for name, inner in value.items()]
        return ("json", tuple(sorted(pairs, key=lambda pair: pair[0])))
    if isinstance(value, bytes | bytearray | memoryview):
        return ("bytes", bytes(value))
    return (type(value).__name__, str(value))


def _number(value: int | float | Decimal) -> Hashable:
    # str() of a float is the shortest text that reads back as the same float, so 0.1 becomes
    # exactly 0.1 and rounds the same way as the Decimal 0.1.
    number = Decimal(str(value)) if isinstance(value, float) else Decimal(value)
    if not number.is_finite():
        return ("number", str(number))  # NaN is not equal to itself
    return number.quantize(PLACES, context=EXACT)


def compare(
    gold: Sequence[Sequence[object]],
    predicted: Sequence[Sequence[object]],
    *,
    gold_width: int,
    predicted_width: int,
    order_matters: bool,
) -> Comparison:
    """Compare rows by position, then with the predicted columns in any other order.

    Rows are compared as a multiset, so a duplicate counts, unless `order_matters`. The widths are
    passed in because an empty result has no row to count columns in.
    """
    if gold_width != predicted_width:
        return Comparison(False, f"{predicted_width} columns, expected {gold_width}")
    if len(gold) != len(predicted):
        return Comparison(False, f"{len(predicted)} rows, expected {len(gold)}")
    gold_rows = [tuple(normalise(value) for value in row) for row in gold]
    predicted_rows = [tuple(normalise(value) for value in row) for row in predicted]
    if gold_rows == predicted_rows:
        return Comparison(True)
    as_multiset = _match_columns(gold_rows, predicted_rows, gold_width)
    if not as_multiset.matched or not order_matters:
        return as_multiset
    if _same_order(gold_rows, predicted_rows):
        return Comparison(True)
    return Comparison(False, "the right rows in the wrong order")


def _same_order(gold: list[Row], predicted: list[Row]) -> bool:
    """With the order fixed, rows match when every column does, so count the columns."""
    return Counter(zip(*gold, strict=True)) == Counter(zip(*predicted, strict=True))


def _match_columns(gold: list[Row], predicted: list[Row], width: int) -> Comparison:
    """Look for an order of the predicted columns that gives the same multiset of rows.

    A predicted column can only stand for a gold column with the same values, which leaves one
    candidate for most columns. The rest is a search that checks the rows after each column.
    """
    if Counter(gold) == Counter(predicted):
        return Comparison(True)
    gold_columns = list(zip(*gold, strict=True))
    predicted_columns = list(zip(*predicted, strict=True))
    contents = [Counter(column) for column in predicted_columns]
    candidates = [
        [index for index in range(width) if contents[index] == Counter(column)]
        for column in gold_columns
    ]
    missing = sum(not options for options in candidates)
    if missing:
        return Comparison(False, f"different values in {missing} of {width} columns")
    search = _ColumnSearch(gold_columns, predicted_columns, candidates)
    if search.extend(()):
        return Comparison(True)
    if search.checks >= MAX_PERMUTATION_CHECKS:
        return Comparison(False, "no match found before the limit on column orders to try")
    return Comparison(False, "the right values in each column, combined into different rows")


class _ColumnSearch:
    def __init__(self, gold: list[Row], predicted: list[Row], candidates: list[list[int]]) -> None:
        self.gold = gold
        self.predicted = predicted
        self.candidates = candidates
        self.checks = 0

    def extend(self, chosen: tuple[int, ...]) -> bool:
        """Try to complete `chosen`, the predicted columns standing for the first gold columns."""
        if len(chosen) == len(self.gold):
            return True
        tried: set[Row] = set()
        for index in self.candidates[len(chosen)]:
            # Two identical columns are interchangeable, so trying the second finds nothing new.
            if index in chosen or self.predicted[index] in tried:
                continue
            if self.checks >= MAX_PERMUTATION_CHECKS:
                return False
            tried.add(self.predicted[index])
            if self._rows_agree((*chosen, index)) and self.extend((*chosen, index)):
                return True
        return False

    def _rows_agree(self, chosen: tuple[int, ...]) -> bool:
        self.checks += 1
        gold_rows = zip(*self.gold[: len(chosen)], strict=True)
        predicted_rows = zip(*(self.predicted[index] for index in chosen), strict=True)
        return Counter(gold_rows) == Counter(predicted_rows)
