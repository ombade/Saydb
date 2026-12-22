# Command line

Install with the `cli` extra: `pip install "dbsay[cli]"`. Every command reads `./dbsay.toml` and `DBSAY_*` variables; `--config PATH` points at another file.

| Command | What it does |
| --- | --- |
| `dbsay init [--path dbsay.toml] [--force]` | asks for the connection strings, model endpoint and model name, and writes the settings file with mode 0600. Connection strings are typed hidden. The API key is not written; set `DBSAY_LLM__API_KEY`. |
| `dbsay ingest [--yes]` | reads the schema and describes it. Shows the estimated model calls first and asks before making them, unless `--yes`. Exits with 1 if ingestion didn't finish. |
| `dbsay ask "QUESTION" [--as-of 2022-08-01]` | answers one question: prints the SQL, the explanation, assumptions, warnings and the rows. `--as-of` sets the date that "last month" counts from. |
| `dbsay ask` | a conversation: one question per line, follow-ups keep their context, an empty line ends it. |
| `dbsay trace TRACE_ID` | prints each step of an answered question. The trace id is printed under every answer. |
| `dbsay eval run --dataset pagila [--limit 10] [--cache]` | runs an eval from a checkout of the repository. See [evals](evals.md). |

When `ask` proposes a write, the command shows the preview (rows affected, sample rows, cascades, triggers) and asks for a yes. Anything else rejects the proposal.

Errors print their code and message, then what to do next, and exit with 1:

```text
insecure_credentials: the read credential dbsay_read can do more than read: ...
REVOKE ...
```
