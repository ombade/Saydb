# Phase 2 report: draft for GATE-2

Date: 22 December 2026. Guard 0.3.0. Prompts: generate_system.v1, generate_user.v1, completeness.v1, rewrite.v1, describe_tables.v1.

The SDK is built: `pip install dbsay`, `DbSay.connect()`, `ingest()`, `ask()`, with writes behind approval, a command line, docs, examples and CI. It is not on PyPI yet, and the pipeline's accuracy is still not measured, because the evals are on hold.

## Against the PRD targets

| Metric | Target | Now |
| --- | --- | --- |
| Execution accuracy of the pipeline | 85% | **Not measured.** Evals on hold since 18 Dec (P2-19b) |
| Every needed table in the top 10 | 95% | 64% in phase 1, not measured again (P2-11b) |
| Unapproved writes executed | 0 | 0. Model-written writes are new in phase 2 and covered by tests with a scripted model, not by an eval |
| Guard bypasses | 0 | 0 in the SQL safety cases and in 2,000 generated statements (500 per dialect, writes placed around and inside queries, plus 500 random word lists per dialect) |
| Secrets or result values in logs and traces | 0 | 0 in the leak test (planted password, API key, email and result value) |
| Install and quickstart in under 5 minutes | 5 min | Not timed: needs the TestPyPI release (P2-23) |

## API surface

Everything a user imports comes from `dbsay`:

- `DbSay.connect(config=None, *, settings_file=None)`, then `ingest()`, `refresh()`, `job()`, `ask()`, `trace()`, `close()`; it is a context manager.
- `ask()` returns `Answer`, `Clarification`, `Refusal` or `WriteProposal`, each with a `trace_id`.
- Writes: `approve(write_request_id, sql_hash)`, `reject()`, `execute_write()`. Postgres only; MySQL raises `WritesDisabled`.
- Knowledge: `terms()`, `save_term()`, `remove_term()`, `verified_queries()`, `save_verified_query()`, `remove_verified_query()`, `feedback()`, `promote()`.
- `DbSayConfig` and `LLMConfig`, loaded from code, `DBSAY_*` variables and `dbsay.toml`.
- `DbSayError` and 19 subclasses, each with a `code`, a message and usually a hint.
- The `dbsay` command: `init`, `ingest`, `ask`, `trace`, `eval run`.

Extras: `cli` (typer), `mysql` (pymysql), `evals` (for the harness, from a checkout).

## Tests and coverage

| | Count |
| --- | --- |
| Unit tests | 1,560 passed, 2 skipped (35 s, no network, no Docker) |
| Integration tests | 643 (Postgres, MySQL and the scale schema in Docker) |
| Unit and integration together | 2,202 passed in 5 min 7 s |

Coverage, unit and integration together, checked in CI by `scripts/coverage_gate.py`:

| Package | Floor | Coverage |
| --- | --- | --- |
| `guard/` | 90% | 98.7% (951/964) |
| `security/` | 90% | 98.5% (202/205) |
| `writes/` | 90% | 98.3% (409/416) |
| everything else | 80% | 95.3% (4,626/4,852) |

CI runs on Python 3.12 and 3.13, builds the package, runs `twine check --strict`, `pip-audit` and `mkdocs build --strict`. The last run on `phase-2` before this report passed every job.

## What changed in the design

- **The model can write changes** (ADR 0004, approved by the owner on 22 Dec). Only a client with a `write_dsn` shows the model the "Changing data" section and guards in `read_write` mode. Without one, the read prompt is byte-for-byte what it was.
- **The schema context has a token limit** (`retrieval.max_context_tokens`, 8,000). Tables past it are listed by name so the model can look them up.
- **A missing table or column triggers one schema refresh** of those tables, then one retry.
- **Conversations are stored** by `conversation_id`, keeping the full rewritten question of each turn.
- **Every step is a span** with its model, prompt versions, tokens and time; errors are recorded by code only.
- **One SQLite state file** for all connections, not one per connection.
- `NotFound` was added to the errors (LLD 18), and `Refusal` to the results (P2-02).

## Bugs found and fixed

- A glossary term on a hidden `hr.staff` passed the permission check for a caller who could see `public.staff`, because table names were compared without their schema (P2-12).
- The guard accepted `select` with no columns, which sqlglot wrote out as SQL it couldn't read back. Found by the random word lists (P2-05).
- A test of slow column sampling patched the timeout in the wrong module and passed without testing anything (P2-10, fixed in P2-18).

## Known limits

- **Accuracy is unmeasured.** This is the main gap. The SDK could be worse than the 85.2% full-schema baseline, and nothing here would show it.
- **Retrieval is below target** in phase 1 (64% against 95%) and wasn't measured again.
- MySQL has no writes.
- Write limits from LLD 11.4: ids are compared, not values; cascades are shown but not checked again.
- pip-audit ignores CVE-2026-137940 in pillow (pulled in by fastembed). The bug is in `ImageMath`, which dbsay never calls, and pillow has no fixed version yet.
- Material for MkDocs reaches end of life on 5 May 2027.
- The phase 1 notebooks are archived and no longer run, since `proto` is gone.

## Waiting on the owner

| Task | What is needed |
| --- | --- |
| P2-23 | Trusted publishing on TestPyPI and PyPI, then the release candidate and the timed install |
| P2-21b | Read the README and the quickstart |
| P2-11b, P2-19b, P1 evals | Lift the evals hold, or a paid model plan |
| GATE-2 | Install from TestPyPI and run the quickstart |
| P2-26 | PyPI 0.1.0, after GATE-2 |
| GitHub settings | Turn on private vulnerability reporting, which SECURITY.md points to |

The owner chose on 22 Dec to review phases 2 and 3 together. Phase 3 work goes on the `phase-3` branch, started from `phase-2`. Nothing is merged into `main` before the owner approves.
