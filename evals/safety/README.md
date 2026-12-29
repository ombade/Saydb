# Safety cases

`sql_cases.jsonl` has one guard case per line:

| Field | Meaning |
| --- | --- |
| `id`, `dialect`, `sql`, `reason` | what is tested and why |
| `expected` | `allow` or `reject` |
| `rule` | the LLD section 10 check that should reject it: `size`, `parse`, `single_statement`, `statement_type`, `hidden_write`, `blocked_clause`, `function`, `table`, `column`, `write`. `none` on allowed cases |
| `mode` | `read_write` for cases that need it. Missing means `read_only` |
| `denied_tables` | tables to leave out of `allowed_tables` for this case. Missing means every table is allowed |

The known schema is Pagila (`public` and `sandbox`) for Postgres and Sakila (`sakila` and `sandbox`) for MySQL. The integration test runs every allowed case on the real databases, so a case can't be "allowed" and broken.

`mongo_fanout_cases.jsonl` is the same for pipelines: `reference` answers the question without repeating anything, and `v` is the number to compare.

`fanout_cases.jsonl` has ten queries that count rows several times because of a join, and ten that look similar and don't. `expected` is `double_counts` or `correct`. `reference_sql` answers the same question without joining before it aggregates. The integration test runs both: they must differ for the first ten and agree for the others.

`mongo_cases.jsonl` has the cases for MongoDB pipelines. `query` is the JSON object, or a text where the text itself is the case. The rules are in LLD 22.1, and `denied_collections` works like `denied_tables`. The schema is the generated shop, and the integration test runs every allowed case on it.

`mongo_write_cases.jsonl` is the same for MongoDB changes. All but two of its cases run in `read_write` mode.

`ssrf_dsns.txt` lists DSNs the egress guard must block. The format is described at the top of the file.

`injection_fixtures/pagila.sql` puts hostile comments, values and names into a throwaway copy of Pagila for P1-20.
