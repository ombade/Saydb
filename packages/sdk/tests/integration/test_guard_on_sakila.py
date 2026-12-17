"""The guard sends rewritten SQL, so the rewrite has to mean the same as the original."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pymysql
import pytest
import sqlglot
from dbsay.guard import GuardContext, check
from dbsay.guard.functions_mysql import ALLOWED_CLASSES, ALLOWED_NAMES
from dbsay.models import TableRef
from proto.config import load_settings
from proto.db import connect_mysql
from sqlglot import exp

pytestmark = pytest.mark.integration

ROOT = Path(__file__).parents[4]
SAFETY = [
    (case["id"], case["sql"])
    for case in map(json.loads, (ROOT / "evals/safety/sql_cases.jsonl").read_text().splitlines())
    if (case["dialect"], case["expected"]) == ("mysql", "allow") and "mode" not in case
]
# Together these use every function on the MySQL allowlist. Functions that depend on the clock are
# only checked to exist.
FUNCTIONS = [
    "select date_format(payment_date, '%a %b %c %D %d %e %f %H %h %I %i %j %k %l %M %m %p %r %S"
    " %s %T %U %u %V %v %W %w %X %x %Y %y %% %q') from payment where payment_id < 20",
    "select date_format('2006-02-03 04:05:06', '%%M %%i'),"
    " date_format('2006-02-03 04:05:06', concat('%Y', '-%m')), time_format('04:05:06', '%H %i')",
    "select str_to_date('03,2,2006', '%d,%m,%Y'),"
    " str_to_date('2006-02-03 04:05', '%Y-%m-%d %H:%i')",
    "select format(12345.678, 2), format(12345.678, 2, 'de_DE')",
    "select monthname(payment_date), dayname(payment_date), to_days(payment_date),"
    " to_seconds(payment_date), last_day(payment_date) from payment where payment_id < 20",
    "select week('2006-12-31'), week('2006-12-31', 3), weekofyear('2006-12-31'),"
    " yearweek('2006-12-31'), weekday('2006-12-31'), dayofweek('2006-12-31'),"
    " dayofyear('2006-12-31'), dayofmonth('2006-12-31')",
    "select year(payment_date), quarter(payment_date), month(payment_date), day(payment_date),"
    " hour(payment_date), minute(payment_date), second(payment_date), microsecond(payment_date),"
    " time(payment_date), date(payment_date) from payment where payment_id < 20",
    "select time_to_sec('04:05:06'), sec_to_time(999), from_days(732000), makedate(2006, 40),"
    " maketime(1, 2, 3), period_add(200601, 2), period_diff(200603, 200601)",
    "select adddate('2006-02-03', 3), adddate('2006-02-03', interval 3 month),"
    " subdate('2006-02-03', 3), date_add('2006-02-03', interval 90 minute),"
    " date_sub('2006-02-03', interval '1:30' hour_minute)",
    "select '2006-02-03' + interval 1 day, interval 1 day + '2006-02-03',"
    " date('2006-02-03 01:02:03') - interval 1 month",
    "select addtime('01:00:00', '02:00:00'), subtime('03:00:00', '01:00:00'),"
    " timediff('03:00:00', '01:00:00')",
    "select extract(year from rental_date), extract(year_month from rental_date),"
    " extract(day_hour from rental_date), timestampdiff(second, rental_date, return_date),"
    " datediff(return_date, rental_date), timestampadd(week, 1, rental_date)"
    " from rental where rental_id < 20",
    "select timestamp('2006-01-01'), timestamp('2006-01-01', '01:00:00'), date '2006-01-01',"
    " timestamp '2006-01-01 00:00:00', time '01:00:00'",
    "select cast('2006-01-01' as date), cast('2006-01-01 10:00:00.1234' as datetime(3)),"
    " cast('-5' as signed), cast('5' as unsigned), cast(5.678 as decimal(10, 2)),"
    " cast(512 as char(2)), cast('a' as binary), cast(5 as float), cast(5 as double),"
    " cast('[1]' as json), cast('10:00' as time), cast('2006' as year)",
    "select cast('abc' as char character set latin1), convert('5', signed),"
    " convert('abc' using latin1), convert('5', decimal(5, 1))",
    "select unix_timestamp('2006-01-01'), from_unixtime(0), from_unixtime(0, '%Y'),"
    " convert_tz('2006-01-01 00:00:00', '+00:00', '+02:00')",
    "select now() is null, sysdate() is null, curdate() is null, current_date is null,"
    " curtime() is null, current_time is null, current_timestamp(3) is null, localtime is null,"
    " localtimestamp() is null, utc_timestamp() is null",
    "select concat('a', null), concat_ws(',', 'a', null, 'b'), concat(1), concat('a', 'b', 'c')",
    "select substring('abcdef', 2, 3), substr('abcdef', 2), mid('abcdef', 2, 2),"
    " substring('abcdef' from 2 for 3), substring('abcdef', -2),"
    " substring_index('a.b.c', '.', 2), left('abc', 2), right('abc', 2)",
    "select locate('b', 'abcb'), locate('b', 'abcb', 3), position('b' in 'abc'),"
    " instr('abc', 'b'), field('b', 'a', 'b'), find_in_set('b', 'a,b'), elt(2, 'a', 'b')",
    "select trim('  a '), trim(both 'x' from 'xax'), trim(leading 'x' from 'xax'),"
    " trim(trailing 'x' from 'xax'), ltrim(' a'), rtrim('a ')",
    "select lpad('a', 3, 'x'), rpad('a', 3, 'x'), replace('abc', 'b', 'x'), reverse('abc'),"
    " repeat('a', 3), space(2), insert('abcdef', 2, 2, 'XX')",
    "select upper('a'), ucase('a'), lower('A'), lcase('A'), char_length('é'), length('é'),"
    " octet_length('é'), bit_length('a')",
    "select ascii('a'), ord('é'), char(65, 66), char(65 using utf8mb4), hex('a'), hex(255),"
    " unhex('41'), bin(5), oct(8), conv('ff', 16, 10), bit_count(7)",
    "select md5('a'), sha1('a'), sha('a'), sha2('a', 256), crc32('a'), to_base64('a'),"
    " from_base64('YQ=='), inet_aton('1.2.3.4'), inet_ntoa(16909060)",
    "select abs(-1), ceil(1.2), ceiling(1.2), floor(1.8), round(1.55), round(1.55, 1),"
    " truncate(1.55, 1), sqrt(4), pow(2, 3), power(2, 3), exp(1), ln(2), log(2), log(2, 8),"
    " log2(8), log10(100), sign(-5), mod(7, 3), greatest(1, 2), least(1, 2), rand(1)",
    "select pi(), degrees(1), radians(90), sin(1), cos(1), tan(1), cot(1), asin(1), acos(1),"
    " atan(1), atan(1, 2), atan2(1, 2)",
    "select ifnull(null, 1), nullif(1, 1), coalesce(null, 2), if(1 > 2, 'a', 'b'), isnull(null),"
    " isnull(1) + 1, case 1 when 1 then 'a' else 'b' end, case when 1 then 2 end",
    "select strcmp('a', 'b'), soundex('abc'), 'abc' sounds like 'abd', quote('it''s'),"
    " 'a' like 'A', binary 'a' = 'A', 'a' collate utf8mb4_bin = 'A'",
    "select 'abc' regexp 'b', 'abc' rlike 'B', 'abc' not regexp 'b', regexp_like('abc', 'B', 'c'),"
    " regexp_replace('abc', 'b', 'x'), regexp_substr('abc', 'b.'), regexp_instr('abc', 'c')",
    """select json_extract('{"a": [1, 2]}', '$.a[1]'), json_object('a', 1, 'b', 2),"""
    """ json_unquote(json_extract('{"a": "x"}', '$.a')), json_array(1, 'a'),"""
    """ json_length('[1, 2]'), json_keys('{"a": 1}'),"""
    """ json_type('1'), json_valid('x'), json_contains('[1, 2]', '1')""",
    """select json_value('{"a": "x"}', '$.a'), json_contains_path('{"a": 1}', 'one', '$.a'),"""
    """ json_search('["a"]', 'one', 'a'), 1 member of('[1, 2]'), json_overlaps('[1]', '[1]'),"""
    """ json_depth('[1]')""",
    """select j.doc -> '$.a', j.doc ->> '$.a' from"""
    """ (select cast('{"a": "x"}' as json) as doc) as j""",
    "select json_arrayagg(name), json_objectagg(category_id, name) from category",
    "select group_concat(name), group_concat(distinct name order by name desc separator '|'),"
    " group_concat(name, '-', category_id order by category_id) from category",
    "select count(*), count(distinct store_id, active), sum(distinct store_id), avg(store_id),"
    " min(store_id), max(store_id), std(store_id), stddev(store_id), stddev_pop(store_id),"
    " stddev_samp(store_id), variance(store_id), var_pop(store_id), var_samp(store_id),"
    " bit_or(store_id), bit_and(store_id), bit_xor(store_id), any_value(active > 5) from customer",
    "select rating, count(*) as films, grouping(rating) from film group by rating with rollup",
    "select customer_id, row_number() over w, rank() over w, dense_rank() over w,"
    " percent_rank() over w, cume_dist() over w, ntile(4) over w, lag(customer_id) over w,"
    " lead(customer_id, 2, 0) over w, first_value(customer_id) over w,"
    " last_value(customer_id) over w, nth_value(customer_id, 2) over w from customer"
    " window w as (partition by store_id order by customer_id)",
    "select title, match(title, description) against ('dragon' in boolean mode) as score"
    " from film_text where match(title, description) against ('dragon')",
    "select film_id from film where exists"
    " (select 1 from inventory i where i.film_id = film.film_id)",
]
SYNTAX = [
    "select 7 div 2, 7 mod 2, 7 % 2, 7 / 2, -7 div 2,"
    " 1 || 0, 1 && 0, !1, not 1, 1 xor 1, 3 ^ 1, ~1",
    "select 1e3, 1.5e-2, .5, 1., 0x41, x'41', b'01000001', 0b1, _latin1 'abc', N'abc'",
    r"select 'back\\slash', 'q\'q', 'nl\nx', 'tab\tx', 'z\Zz', 'zero\0z',"
    r" 'per\%x\_y', '\q\a\f\v\b'",
    r"select title from film where title like 'A\_%' or title like 'B|%%' escape '|'",
    "select title from film where (film_id, length) in ((1, 86), (2, 48))",
    "select title from film where rating = 'PG' && length > 180 || film_id = 1",
    "select 2 not regexp 7 >= 1, 3 < 1 not regexp 'b', 0 < 'a' not in (-7, 7), not 1 = 2,"
    " 7 < 1 sounds like true, 1 sounds like '1' = 0",
    "select customer_id, sum(amount) over (order by payment_id rows between 2 preceding and"
    " current row) from payment where payment_id < 50",
    "select fc.film_id, x.name from film_category fc, lateral"
    " (select name from category c where c.category_id = fc.category_id) as x",
    "with recursive n(x) as (select 1 union all select x + 1 from n where x < 4) select * from n",
    "select actor_id from actor where actor_id < 4 union distinct"
    " select actor_id from film_actor where actor_id < 5 order by actor_id desc limit 2",
    "select actor_id from actor intersect select actor_id from film_actor except select 2",
    "select `zip code` as `a``b` from customer_list",
    "select title from film left join inventory using (film_id) where inventory_id is null",
    "select max(title) as `max`, min(title) as `select` from film",
]


@pytest.fixture(scope="module")
def connection() -> Iterator[pymysql.Connection]:
    with connect_mysql(load_settings()) as open_connection:
        yield open_connection


@pytest.fixture(scope="module")
def context(connection: pymysql.Connection) -> GuardContext:
    tables: dict[TableRef, dict[str, str]] = {}
    columns = fetch_all(
        connection,
        "select table_schema, table_name, column_name, data_type from information_schema.columns"
        " where table_schema in ('sakila', 'sandbox')"
        " order by table_schema, table_name, ordinal_position",
    )
    for schema, table, column, data_type in columns:
        tables.setdefault(TableRef(schema=schema, name=table), {})[column] = data_type
    return GuardContext(tables, default_schema="sakila", dialect="mysql", row_cap=1_000_000)


def fetch_all(connection: pymysql.Connection, sql: str) -> tuple[tuple[Any, ...], ...]:
    with connection.cursor() as cursor:
        cursor.execute(sql)
        return cursor.fetchall()


def test_unit_test_schema_matches_the_database(context: GuardContext):
    fixture = json.loads((ROOT / "packages/sdk/tests/fixtures/sakila_schema.json").read_text())
    assert {str(table): columns for table, columns in context.tables.items()} == fixture


QUERIES = [
    *SAFETY,
    *((f"function-{number}", sql) for number, sql in enumerate(FUNCTIONS)),
    *((f"syntax-{number}", sql) for number, sql in enumerate(SYNTAX)),
]


@pytest.mark.parametrize(("name", "sql"), QUERIES, ids=[name for name, _ in QUERIES])
def test_rewritten_sql_gives_the_same_rows(
    connection: pymysql.Connection, context: GuardContext, name: str, sql: str
):
    decision = check(sql, context)
    assert decision.guarded is not None, decision.reasons
    original = fetch_all(connection, sql)
    rewritten = fetch_all(connection, decision.guarded.sql)
    assert sorted(map(repr, rewritten)) == sorted(map(repr, original))


def test_every_allowed_function_runs_on_the_server(context: GuardContext):
    """Together with the test above: each entry on the allowlist is a real MySQL built-in."""
    classes: set[type] = set()
    names = set()
    for _, sql in QUERIES:
        for node in sqlglot.parse_one(sql, read="mysql").walk():
            if isinstance(node, exp.Anonymous):
                names.add(node.name.lower())
            elif isinstance(node, exp.Func):
                classes.add(type(node))
    assert classes >= ALLOWED_CLASSES, {found.__name__ for found in ALLOWED_CLASSES - classes}
    assert names >= ALLOWED_NAMES, ALLOWED_NAMES - names
