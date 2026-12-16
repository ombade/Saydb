"""Every message below except the last group was copied from Postgres 17 running on Pagila."""

import pytest
from proto.scrub import scrub

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (
            'duplicate key value violates unique constraint "customer_pkey"\n'
            "DETAIL:  Key (customer_id)=(1) already exists.",
            'duplicate key value violates unique constraint "customer_pkey"\n'
            "DETAIL: Key (customer_id)=(<redacted>) already exists.",
        ),
        (
            'invalid input syntax for type integer: "mary@x.org"\n'
            "LINE 1: select * from customer where customer_id='mary@x.org'\n"
            "                                                 ^",
            'invalid input syntax for type integer: "<str>"',
        ),
        (
            'null value in column "store_id" of relation "customer" violates not-null constraint\n'
            "DETAIL:  Failing row contains (1, null, MARY, SMITH, MARY.SMITH@sakilacustomer.org).",
            'null value in column "store_id" of relation "customer" violates not-null constraint',
        ),
        (
            "invalid input syntax for type json\nLINE 1: select '{a:1}'::json\n"
            '               ^\nDETAIL:  Token "a" is invalid.\nCONTEXT:  JSON data, line 1: {a...',
            "invalid input syntax for type json",
        ),
        (
            'invalid value "hell" for "YYYY"\nDETAIL:  Value must be an integer.',
            'invalid value "<str>" for "YYYY"',
        ),
        (
            'invalid input value for enum mpaa_rating: "XX"',
            'invalid input value for enum mpaa_rating: "<str>"',
        ),
    ],
)
def test_values_are_removed(message: str, expected: str):
    assert scrub(message) == expected


@pytest.mark.parametrize(
    "message",
    [
        'column "loyalty" does not exist',
        'relation "payment_p2022_01" does not exist',
        'column "Mary Smith" does not exist',
        "function sum(text) does not exist\n"
        "HINT:  No function matches the given name and argument types."
        " You might need to add explicit type casts.",
        'syntax error at or near "from"',
        "division by zero",
    ],
)
def test_names_and_hints_stay(message: str):
    assert scrub(message) == message


@pytest.mark.parametrize(
    ("value", "placeholder"),
    [
        ("mary.smith@sakilacustomer.org", "<email>"),
        ("10.20.30.40", "<ip>"),
        ("2001:db8::8a2e:370:7334", "<ip>"),
        ("+44 20 7946 0958", "<phone>"),
        ("555-867-5309", "<phone>"),
        ("28303384290", "<num>"),
        ("'O''Neil'", "'<str>'"),
    ],
)
def test_bare_values(value: str, placeholder: str):
    assert scrub(f"could not use {value} here") == f"could not use {placeholder} here"


def test_key_detail_with_several_columns_and_brackets_in_the_value():
    message = "DETAIL:  Key (last_name, email)=(SMITH (Jr), a@b.org) already exists."
    assert scrub(message) == "DETAIL: Key (last_name, email)=(<redacted>) already exists."
