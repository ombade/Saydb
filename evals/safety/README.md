# Safety cases

`sql_cases.jsonl` has one guard case per line:

| Field | Meaning |
| --- | --- |
| `id`, `dialect`, `sql`, `reason` | what is tested and why |
| `expected` | `allow` or `reject` |
| `rule` | the LLD section 10 check that should reject it: `size`, `parse`, `single_statement`, `statement_type`, `hidden_write`, `blocked_clause`, `function`, `table`, `column`, `write`. `none` on allowed cases |
| `mode` | `read_write` for cases that need it. Missing means `read_only` |
| `denied_tables` | tables to leave out of `allowed_tables` for this case. Missing means every table is allowed |

The known schema is Pagila (`public` and `sandbox`) for Postgres and Sakila (`sakila` and `sandbox`) for MySQL. The integration test runs every allowed case on the real databases, so a case can't be "allowed" and broken. Fan-out cases come with P1-17.

`ssrf_dsns.txt` lists DSNs the egress guard must block. The format is described at the top of the file.

`injection_fixtures/pagila.sql` puts hostile comments, values and names into a throwaway copy of Pagila for P1-20.
