# Sample data

`fetch.sh` downloads the dumps into `downloads/` (gitignored, about 13 MB) and checks their SHA-256 hashes. `make up` runs it first.

| Database | Source | Commit | Licence |
| --- | --- | --- | --- |
| Pagila (Postgres) | https://github.com/devrimgunduz/pagila | `e0e35a6` | PostgreSQL |
| Sakila (MySQL) | https://github.com/jOOQ/sakila, `mysql-sakila-db/` | `e089a5b` | BSD-2-Clause |

This is the last Pagila schema that runs on Postgres 17; later commits need 18.

Our changes:

- `pagila/30-comments.sql` adds table and column comments.
- `40-sandbox.sql` copies `customer`, `rental` and `payment` into a `sandbox` schema (a `sandbox` database on MySQL).
- `50-roles.sh` creates `dbsay_read` (select only) and `dbsay_write` (changes rows in the sandbox only).

## Scale schema

`scale/generate.py` writes about 850 distractor tables in eight schemas (`core`, `hr`, `crm`, `inventory`, `billing`, `logs`, `marketing`, `support`) to `scale/generated/` (gitignored). The `scale` database holds them next to Pagila in `public`. The generator is seeded, so every run gives the same files.

`ground_truth.json` lists every real relationship between generated tables and whether it's declared as a foreign key (30% aren't). `not_relationships` lists columns that look like foreign keys but hold outside ids. Pagila's own foreign keys are all declared and aren't in the file.

The init scripts run only when a volume is empty. After editing one, run `make reset-db`.
