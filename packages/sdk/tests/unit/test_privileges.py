import pytest
from dbsay.adapters.sql.privileges import mysql_fix_script, parse_mysql_grant, postgres_fix_script

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "line",
    [
        "GRANT USAGE ON *.* TO `dbsay_read`@`%`",
        "GRANT SELECT, SHOW VIEW ON `sakila`.* TO `dbsay_read`@`%`",
        "GRANT SELECT (`title`, `length`) ON `sakila`.`film` TO `dbsay_read`@`%`",
        "REVOKE INSERT ON `sakila`.* FROM `dbsay_read`@`%`",
    ],
)
def test_read_grants_are_safe(line: str):
    assert parse_mysql_grant(line) == []


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("GRANT SELECT, INSERT ON `sakila`.* TO `app`@`%`", "has INSERT on sakila.*"),
        ("GRANT UPDATE (`active`) ON `sakila`.`customer` TO `a`@`%`", "has UPDATE on sakila.cust"),
        ("GRANT FILE ON *.* TO `app`@`%`", "has FILE on *.*"),
        ("GRANT ALL PRIVILEGES ON `sakila`.* TO `app`@`%`", "has ALL PRIVILEGES on sakila.*"),
        ("GRANT SELECT ON *.* TO `app`@`%`", "can read the password hashes"),
        ("GRANT SELECT ON `mysql`.* TO `app`@`%`", "can read the password hashes"),
        ("GRANT SELECT ON `s`.* TO `a`@`%` WITH GRANT OPTION", "can pass on its privileges on s.*"),
        ("GRANT `writer`@`%` TO `app`@`%`", "has a role or grant that can't be checked"),
        ("something new in MySQL 10", "has a role or grant that can't be checked"),
    ],
)
def test_other_grants_are_reported(line: str, expected: str):
    (reason,) = parse_mysql_grant(line)
    assert reason.startswith(expected)


def test_fix_scripts_quote_names():
    script = postgres_fix_script("shop", ['we"ird'])
    assert 'grant usage on schema "we""ird" to "dbsay_read";' in script
    assert "grant select, show view on `my\\_app`.* to `dbsay_read`@'%';" in mysql_fix_script(
        ["my_app"]
    )
