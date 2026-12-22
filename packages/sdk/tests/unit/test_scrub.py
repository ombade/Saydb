"""Messages were copied from Postgres 17 running on Pagila and MySQL 8.4 running on Sakila.

The exceptions are test_bare_values and the cases that say they are made up.
"""

import pytest
from dbsay.security.scrub import scrub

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


SYNTAX_ERROR = (
    "You have an error in your SQL syntax; check the manual that corresponds to your MySQL server"
    " version for the right syntax to use near "
)


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        (
            "Duplicate entry '1' for key 'customer.PRIMARY'",
            "Duplicate entry '<str>' for key 'customer.PRIMARY'",
        ),
        # made up: a value with quotes that imitates the end of the message
        (
            "Duplicate entry 'O'Neil' for key 'x' y' for key 'customer.name'",
            "Duplicate entry '<str>' for key 'customer.name'",
        ),
        ("Incorrect DATE value: 'mary'", "Incorrect DATE value: '<str>'"),
        ("Incorrect TIMESTAMP value: 'mary@x.org'", "Incorrect TIMESTAMP value: '<str>'"),
        # made up: cut short by the server's 512-byte limit, so the closing quote is missing
        ("Incorrect DATE value: 'O'Neil, 12 High Str", "Incorrect DATE value: '<str>'"),
        (
            "Incorrect integer value: 'abc' for column 'store_id' at row 1",
            "Incorrect integer value: '<str>' for column 'store_id' at row 1",
        ),
        (
            "Incorrect datetime value: 'mary@x.org' for column 'create_date' at row 1",
            "Incorrect datetime value: '<str>' for column 'create_date' at row 1",
        ),
        (
            "BIGINT UNSIGNED value is out of range in"
            " '(cast(`sakila`.`film`.`length` as unsigned) - 12345)'",
            "BIGINT UNSIGNED value is out of range in '<str>'",
        ),
        ("Invalid utf8mb4 character string: 'FF'", "Invalid utf8mb4 character string: '<str>'"),
        (f"{SYNTAX_ERROR}''x' at line 1", f"{SYNTAX_ERROR}'<str>'"),
        (f"{SYNTAX_ERROR}'andd length > 5' at line 1", f"{SYNTAX_ERROR}'<str>'"),
        (
            "SELECT command denied to user 'dbsay_read'@'172.30.240.1' for table 'user'",
            "SELECT command denied to user '<str>' for table 'user'",
        ),
        (
            "Unknown column 'mary.smith@sakilacustomer.org' in 'field list'",
            "Unknown column '<email>' in 'field list'",
        ),
    ],
)
def test_mysql_values_are_removed(message: str, expected: str):
    assert scrub(message, "mysql") == expected


@pytest.mark.parametrize(
    "message",
    [
        "Unknown column 'f.title' in 'field list'",
        "Unknown column 'my col 'x' in 'field list'",
        "Table 'sakila.invoices' doesn't exist",
        "Column 'title' in field list is ambiguous",
        "Column 'first_name' cannot be null",
        "Field 'store_id' doesn't have a default value",
        "Data too long for column 'first_name' at row 1",
        "Out of range value for column 'store_id' at row 1",
        "Duplicate column name 'x'",
        "Not unique table/alias: 'f'",
        "Key 'nope' doesn't exist in table 'film'",
        "Incorrect parameter count in the call to native function 'pi'",
        "COLLATION 'latin1_bin' is not valid for CHARACTER SET 'utf8mb4'",
        "Can't find FULLTEXT index matching the column list",
        "Subquery returns more than 1 row",
        "Invalid JSON text in argument 1 to function json_extract:"
        ' "Missing a name for object member." at position 1.',
        "Expression #2 of SELECT list is not in GROUP BY clause and contains nonaggregated column"
        " 'sakila.film.title' which is not functionally dependent on columns in GROUP BY clause;"
        " this is incompatible with sql_mode=only_full_group_by",
        "Cannot delete or update a parent row: a foreign key constraint fails (`sakila`.`film`,"
        " CONSTRAINT `fk_film_language` FOREIGN KEY (`language_id`) REFERENCES `language`"
        " (`language_id`) ON DELETE RESTRICT ON UPDATE CASCADE)",
    ],
)
def test_mysql_names_stay(message: str):
    assert scrub(message, "mysql") == message
