# dbsay

Ask questions about your own database in plain English and get answers you can check. dbsay finds the relevant tables, has a model draft the query with a few lookup tools, runs it through a guard on a select-only role, and returns the query, the rows and a short explanation. Writes run only after a preview and an explicit approval.

PostgreSQL, MySQL and MongoDB. Any model with an OpenAI-compatible chat API. Python 3.12 and later. Apache-2.0.

Status: 0.1.0 is an alpha. The accuracy of the full pipeline has not been measured yet, so check the SQL before you rely on an answer.

## Quickstart

```bash
pip install "dbsay[cli]"          # add ,mysql for MySQL or ,mongodb for MongoDB
```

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

`ask()` can also return a `Clarification` (it needs to know more), a `Refusal` (the database doesn't hold the answer) or, with a `write_dsn` set, a `WriteProposal` that runs only after `approve()` and `execute_write()`.

The same from the shell: `dbsay ingest`, then `dbsay ask "How many films are in each category?"`.

## Safety

- Reads use a select-only role, and dbsay checks the role's rights before it starts.
- Every query passes a guard that parses it, allows only known statements, functions, tables and columns, and caps the rows. The guard's rewrite is what runs.
- Result rows never go to the model, and database errors are scrubbed of values first.
- Personal-data columns are never sampled, logged or sent.
- Writes need a second credential, a preview of the affected rows, an approval of the exact statement, and a transaction that refuses if the rows changed.

On MongoDB, `answer.sql` holds an aggregation pipeline as JSON: https://github.com/ombade/Saydb/blob/main/docs/site/mongodb.md

Documentation, design and source: https://github.com/ombade/Saydb
Security reports: https://github.com/ombade/Saydb/blob/main/SECURITY.md
