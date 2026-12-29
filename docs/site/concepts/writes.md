# Writes

Writes are off by default. dbsay only changes data when all of these hold:

- you set `write_dsn`, a second connection string for a role with `SELECT`, `INSERT`, `UPDATE` and `DELETE` on the tables it may change;
- the database is PostgreSQL, or MongoDB on a replica set (from the release after 0.1.0). MySQL writes raise `WritesDisabled`;
- the statement passes the guard's write rules;
- someone approved the exact statement after seeing its preview;
- the rows it touches are the ones the preview showed.

## The flow

```python
proposal = db.ask("Give customer 130 a new email address: mary.smith@example.org")
# WriteProposal: sql, explanation, affected_rows, sample_rows, cascades, triggers, expires_at

db.approve(proposal.write_request_id, proposal.sql_hash)
result = db.execute_write(proposal.write_request_id)
print(result.state, result.outcome)
```

`approve` takes the hash of the SQL the approver was shown. If the statement changed since, it raises `WriteConflict`. A proposal expires 10 minutes after the preview (`execution.approval_ttl_s`), and approving doesn't extend it. `db.reject(write_request_id)` drops it.

## The preview

dbsay turns the write into a select, guards that as a read and runs it on the read credential. The preview shows how many rows would change, up to 20 sample rows with personal columns masked, the foreign keys that would cascade, and the triggers on the table. It stores a hash of the primary keys of every affected row (up to 10,000; more is refused).

## Execution

```text
BEGIN ISOLATION LEVEL REPEATABLE READ
SELECT <primary key> FROM customer WHERE customer_id = 130 ORDER BY 1 FOR UPDATE
-- compare with the preview: different rows -> ROLLBACK, "rows changed since preview"
UPDATE customer SET email = 'mary.smith@example.org' WHERE customer_id = 130
-- check the row count -> different -> ROLLBACK
COMMIT
```

The SQL is checked by the guard again and its hash compared with the approved one before the transaction starts. Every state change of the request is a compare-and-set, so running `execute_write` twice runs the write once and returns the first result.

If the connection drops during `COMMIT`, nobody knows whether the change was saved. The request stays in `executing`, is never retried, and `execute_write` raises `WriteOutcomeUnknown`. The transaction id is stored, so `txid_status()` on the database can tell.

On MongoDB the steps are the same in a snapshot transaction, and the ids of the documents are compared. The stored id is that of the session, because MongoDB has no `txid_status()`. What a change may contain is on the [MongoDB page](../mongodb.md#writes).

## Limits

- Primary keys are compared, not values. `SET amount = amount * 2` uses the amount at the time it runs.
- Cascades and triggers are shown, not checked again, and a cascade can reach a table the caller may not read.
- The write role needs `SELECT` and `UPDATE` on the target even for a `DELETE`, because of `FOR UPDATE`.
