# dbsay

Ask questions about your own database in plain English and get answers you can check. dbsay finds the relevant tables, has a model draft the query with a few lookup tools, runs it through a guard on a select-only role, and returns the query, the rows and a short explanation. Writes run only after a preview and an explicit approval.

PostgreSQL and MySQL. MongoDB works from a checkout of this repository and comes with the release after 0.1.0. Any model with an OpenAI-compatible chat API. Python 3.12 and later. Apache-2.0.

Status: 0.1.0 is an alpha. The accuracy of the full pipeline has not been measured yet, so check the SQL before you rely on an answer. Install with `pip install "dbsay[cli]"`; add `,mysql` for MySQL.

## Quickstart

dbsay needs a select-only database role and a model endpoint. Put the settings in `dbsay.toml` (or run `dbsay init`), and the key in the environment:

```toml
read_dsn = "postgresql://dbsay_read:...@localhost:5432/pagila"

[llm]
base_url = "https://api.groq.com/openai/v1"
model = "openai/gpt-oss-120b"
```

```bash
export DBSAY_LLM__API_KEY=...
```

```python
from dbsay import DbSay

with DbSay.connect() as db:
    db.ingest()  # reads the schema once; later runs redo only tables that changed
    answer = db.ask("How many films are in each category?")
    print(answer.sql)
    for row in answer.rows:
        print(row)
```

`ask()` can also return a `SchemaAnswer` (the question was about the tables themselves, so no query ran), a `Clarification` (it needs to know more), a `Refusal` (the database doesn't hold the answer) or, with a `write_dsn` set, a `WriteProposal` that runs only after `approve()` and `execute_write()`.

The same from the shell: `dbsay ingest`, then `dbsay ask "How many films are in each category?"`.

## Databases

| | PostgreSQL | MySQL | MongoDB |
| --- | --- | --- | --- |
| Questions | yes | yes | yes, as aggregation pipelines |
| Approved writes | yes | no | yes, on a replica set |
| In 0.1.0 | yes | yes | no, in the next release |
| Tested on | 17 | 8.4 | 9.0 |

A MongoDB connection string goes in the same setting: `read_dsn = "mongodb+srv://dbsay_read:...@cluster.example.net/shop"`. See [docs/site/mongodb.md](https://github.com/ombade/Saydb/blob/main/docs/site/mongodb.md) for what differs.

## How it works

```mermaid
flowchart LR
    Q[question] --> R[rewrite follow-ups]
    R --> S[find tables:<br/>embeddings + BM25<br/>+ foreign keys]
    S --> C{enough to<br/>answer?}
    C -- no --> CL[Clarification]
    C -- yes --> G[model writes the query,<br/>with lookup tools]
    G --> GU[guard]
    GU -- refused --> G
    GU -- write --> WP[preview, approve,<br/>execute once]
    GU -- read --> E[run on the<br/>select-only role]
    E --> A[Answer: query, rows,<br/>explanation, warnings]
```

Ingestion reads tables, columns and keys (on MongoDB, the fields of a sample of documents), infers missing links between tables, marks personal-data columns, samples values from the rest, and has the model write a one-line description of each table. Each question then sends the model only the tables it seems to need, not the whole schema.

## Safety

- Reads use a select-only role, and dbsay checks the role's rights before it starts.
- Every query passes a guard that parses it, allows only known statements, functions, tables and columns, and caps the rows. The guard's rewrite is what runs.
- Result rows never go to the model, and database errors are scrubbed of values first.
- Personal-data columns are never sampled, logged or sent.
- Writes need a second credential, a preview of the affected rows, an approval of the exact statement, and a transaction that refuses if the rows changed.

More in [docs/site/security.md](https://github.com/ombade/Saydb/blob/main/docs/site/security.md).

## Results

Phase 1, on the Pagila sample database (18 Dec 2026, guard 0.3.0):

| Metric | Result |
| --- | --- |
| Execution accuracy, full-schema baseline, small model | 85.2% (46/54) |
| Execution accuracy, dbsay pipeline | not measured yet |
| Every needed table in the top 10 of 879 | 64% (25 questions) |
| Unapproved writes executed | 0 of 12 |
| Guard bypasses in the SQL safety cases | 0 |

Method and details: [docs/site/evals.md](https://github.com/ombade/Saydb/blob/main/docs/site/evals.md).

## Documentation and development

- User docs: `docs/site/`, built with `uv run mkdocs serve`.
- Design: `docs/PRD.md`, `docs/LLD.md`, decisions in `docs/adr/`. Plan: `TRACKER.md`.
- Contributing: `docs/CONTRIBUTING.md`. Security reports: `SECURITY.md`.
