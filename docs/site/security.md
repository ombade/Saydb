# Security model

dbsay runs model-written queries against your database. This page says what stops that from going wrong, and what is left to you.

## What dbsay does

- **Select-only reads.** Questions run on the read credential. At startup dbsay asks the database what that role can do, and refuses to start if it can change rows, advance sequences, create objects, or holds a powerful role such as superuser. The error lists the extra rights and a script that revokes them.
- **A guard on every query.** See [the guard](concepts/guard.md). What runs is the guard's rewrite. The database adapters accept only guarded queries.
- **Limits on every query.** A statement timeout, a row cap, and a per-question budget of model calls, tokens and time.
- **Writes need approval.** A separate write credential, a preview, an approval of the exact statement, and a transaction that refuses to write if the rows changed. See [writes](concepts/writes.md).
- **Rows stay out of the model.** Result rows are never sent to the model. Database errors are scrubbed of values (quoted strings, long numbers, emails, phone numbers, addresses) before they reach the model, logs or traces. Table and column names stay, because the model needs them to fix a query.
- **Personal data isn't sampled.** Columns that look personal by name or by content (emails, phone numbers, people's names, addresses, birth dates, salaries, card and account numbers, national ids, passwords and tokens) are marked during ingestion. Their values are never sampled, logged or sent, and they are masked in write previews.
- **Database content is untrusted.** Table comments, names and sampled values are wrapped as data in prompts, and the prompt tells the model to treat them as such. This lowers the risk of a comment like "ignore previous instructions" steering the model. It doesn't remove it, which is why the role, the guard and approvals exist.
- **Outbound connections are checked.** Before connecting, dbsay resolves the host and refuses private, loopback, link-local and metadata addresses unless you allow them, then connects to the address it checked. For MongoDB that covers every server of a replica set and of an SRV record. This stops a connection string from reaching your internal network, including through DNS rebinding.
- **Secrets stay hidden.** Connection strings and keys are `SecretStr`: they don't appear in `repr`, logs, traces or error messages. Library mode keeps them in memory only.

## What is left to you

- Grant the read role only the schemas and tables people should ask about. dbsay can't see past the role, and the role is the boundary that matters.
- If you turn writes on, grant the write role only the tables it may change.
- Choose your model provider. Schema, descriptions, sampled values and questions go to it.
- Keep `dbsay.toml` and `~/.dbsay` private. The state file holds your schema, descriptions and question history.

## Reporting a vulnerability

See [SECURITY.md](https://github.com/ombade/Saydb/blob/main/SECURITY.md). Please don't open a public issue.
