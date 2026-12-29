# Quickstart

This takes about five minutes with a database you can already reach.

## 1. Install

```bash
pip install "dbsay[cli]"          # PostgreSQL
pip install "dbsay[cli,mysql]"    # and MySQL
pip install "dbsay[cli,mongodb]"  # and MongoDB, from the release after 0.1.0
```

dbsay needs Python 3.12 or later. The first `ingest()` downloads a small embedding model (about 70 MB, `BAAI/bge-small-en-v1.5`) and caches it.

## 2. Make a select-only role

dbsay refuses to start with a role that can change data, unless you set `allow_insecure_read_credentials = true`. For MongoDB see [its own page](mongodb.md#connect). On PostgreSQL:

```sql
CREATE ROLE dbsay_read LOGIN PASSWORD '...';
GRANT CONNECT ON DATABASE pagila TO dbsay_read;
GRANT USAGE ON SCHEMA public TO dbsay_read;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO dbsay_read;
```

If the role has more than SELECT, the error lists what it has and gives a script that takes it away.

## 3. Settings

Run `dbsay init`, which asks for the connection strings and the model and writes `dbsay.toml` readable only by you. Or write it yourself:

```toml
read_dsn = "postgresql://dbsay_read:...@db.example.com:5432/pagila"

[llm]
base_url = "https://api.groq.com/openai/v1"
model = "openai/gpt-oss-120b"
```

Keep the API key out of the file and set it in the environment:

```bash
export DBSAY_LLM__API_KEY=...
```

Every setting can come from the environment the same way: `DBSAY_READ_DSN` sets `read_dsn`, and a double underscore steps into a section. See [configuration](configuration.md).

By default dbsay connects only to public addresses over TLS. For a database on `localhost` or a private network, see [egress](configuration.md#egress).

## 4. Ask

```python
from dbsay import DbSay

with DbSay.connect() as db:
    db.ingest()  # reads the schema once; later runs redo only tables that changed
    answer = db.ask("How many films are in each category?")
    print(answer.sql)
    for row in answer.rows:
        print(row)
```

`ingest()` reads the tables, columns and keys, finds links between tables, and has the model write a one-line description of each table. Before calling the model it shows an estimate of the calls and tokens; pass `confirm=` to decide whether to go on.

`ask()` returns one of four things:

| Result | When |
| --- | --- |
| `Answer` | the query ran: `sql`, `explanation`, `assumptions`, `columns`, `rows`, `warnings` |
| `SchemaAnswer` | the question was about the database itself, such as "what is in the film table?"; no query ran |
| `Clarification` | the question needs more detail, such as which of two "revenue" meanings you want |
| `Refusal` | the database doesn't hold the answer |
| `WriteProposal` | you asked to change data and writes are on; see [writes](concepts/writes.md) |

Every result has a `trace_id`. `print_trace(db.trace(answer.trace_id))` shows each step, the tables found, the prompts' versions, the tokens used and the time taken.

## 5. Follow-up questions

Pass the same `conversation_id` and dbsay rewrites the follow-up into a full question before it searches:

```python
db.ask("Which customers rented the most films in 2022?", conversation_id="c1")
db.ask("And how much did they pay?", conversation_id="c1")
```

## From the command line

```bash
dbsay init
dbsay ingest
dbsay ask "How many films are in each category?"
dbsay ask    # a conversation, one question per line
```

See [command line](cli.md).
