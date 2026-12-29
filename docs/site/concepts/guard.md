# The guard

Every query goes through the guard before it reaches your database: the ones the model writes, the ones its tools try, verified queries you save, and the previews of writes. Adapters accept only the guard's output, so there is no path around it.

The guard parses the SQL with [sqlglot](https://github.com/tobymao/sqlglot) and checks the syntax tree in this order. The first failure stops it, and the reason goes back to the model so it can fix the query.

1. **Size**: at most 20 KB.
2. **Parse**: it has to parse in the connection's dialect.
3. **One statement**: `SELECT 1; DROP TABLE film` is refused.
4. **Statement type**: `SELECT` and set operations of selects. `INSERT`, `UPDATE` and `DELETE` only when writes are on. DDL, `COPY`, `SET`, `GRANT`, `CALL`, `DO`, `MERGE`, `TRUNCATE`, `LOCK` and transaction control are always refused.
5. **Hidden writes**: a `DELETE` inside a CTE or subquery makes the whole statement a write.
6. **Blocked clauses**: `FOR UPDATE` and the other row locks, `SELECT ... INTO`, MySQL `INTO OUTFILE` and `LOAD_FILE`.
7. **Functions**: every function has to be on the dialect's allowlist. `pg_sleep`, `pg_read_file`, `dblink`, `set_config`, `current_setting`, `SLEEP` and `BENCHMARK` are not, nor is anything unknown.
8. **Tables**: each table must exist and be one the caller may read. Both failures give the same message, "unknown table, or not permitted: hr.staff", so the message doesn't reveal which tables exist. System catalogs are refused.
9. **Columns**: each column must exist on its table, and an ambiguous one is refused. So are whole-row references like `to_json(customer)`, which would read every column, personal ones included.
10. **Writes**: one target table with a primary key, a `WHERE` clause, and none of `UPDATE ... FROM`, `INSERT ... SELECT`, `ON CONFLICT`, `RETURNING`, changes to the primary key or subqueries in the new values. Anything not on the list of allowed parts is refused.
11. **Join fan-out**: `SELECT avg(film.length) FROM film JOIN film_category ...` counts a film once per category. The guard follows keys and joins to find aggregates whose rows repeat, and tells the model to aggregate in a subquery first.
12. **Row cap**: adds `LIMIT 1001` (the cap plus one, to tell whether rows were cut) or lowers a larger limit.

The SQL that runs is written out again from the checked tree, without comments. The model's text never runs, so a trick that parses one way and runs another has nothing to hide in.

MySQL has a few extra checks: `/*! ... */` comments (the server runs them, the parser drops them), optimizer hints, `@` variables, and expressions that sqlglot and the server read differently. Every name is quoted in backticks.

The guard has its own version, recorded in each trace and eval report.

## On MongoDB

A pipeline is JSON, so there is no SQL to parse. The guard walks every stage and expression, also in the pipelines inside `$lookup`, `$unionWith` and `$facet`, and follows what the documents look like after each stage. The rules above apply in their MongoDB form: size, strict JSON, a list of allowed stages and operators, collections the caller may read, fields that exist, repeated values after `$unwind` and `$lookup`, and the row cap. It also refuses comparisons between types that never match, because MongoDB answers those with nothing instead of an error. See [MongoDB](../mongodb.md#queries).

## What the guard doesn't replace

The guard is one layer. The select-only role is another: even a statement the guard missed can't change data on that connection. The statement timeout and row cap limit how much a slow or huge query costs.
