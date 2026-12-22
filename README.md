# dbsay

Ask questions about your own database in plain English and get answers you can check. dbsay retrieves the relevant tables, drafts SQL with a small tool-using agent, runs every query through a syntax-tree guard on a select-only role, and shows the SQL with an explanation. Writes run only after a preview and an explicit approval. It ships as an open-source Python SDK and a hosted dashboard.

Status: work in progress. Nothing is released yet. Design: `docs/PRD.md` and `docs/LLD.md`. Plan: `TRACKER.md`.

Licence: Apache-2.0.

## Quickstart

Not on PyPI yet; install from a checkout with `pip install -e packages/sdk`.

dbsay needs a select-only database role and an OpenAI-compatible model endpoint. Put the settings in `dbsay.toml`, or in `DBSAY_*` environment variables:

```toml
read_dsn = "postgresql://dbsay_read:...@localhost:5432/pagila"

[llm]
base_url = "https://api.groq.com/openai/v1"
api_key = "..."
model = "openai/gpt-oss-120b"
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

`ask()` can also return a `Clarification` (it needs to know more), a `Refusal` (the database doesn't hold the answer) or, with a `write_dsn` set, a `WriteProposal` that runs only after `approve()` and `execute_write()`.
