# MongoDB

dbsay answers questions on MongoDB with aggregation pipelines. `DbSay.connect()`, `ingest()`, `ask()` and the write flow are the same as on a SQL database. This page lists what differs.

MongoDB support comes with the release after 0.1.0. It is tested on MongoDB 9.0 only, and not yet on 8.0 or Atlas.

## Connect

```bash
pip install "dbsay[cli,mongodb]"
```

Make a user with the built-in `read` role on the databases people ask about. In `mongosh`:

```javascript
db.getSiblingDB("admin").createUser({
  user: "dbsay_read",
  pwd: passwordPrompt(),
  roles: [{ role: "read", db: "shop" }],
});
```

```toml
read_dsn = "mongodb+srv://dbsay_read:...@cluster.example.net/shop?authSource=admin"
```

- The string has to name a database (`/shop`). Other databases are read only if you list them in `ingestion.include_schemas`.
- Logins are by user name and password (SCRAM). Certificates, AWS and Kerberos logins are refused.
- Every server that the string or its SRV record names goes through the [egress check](configuration.md#egress). Reads go to a secondary if there is one.
- For a server on your own machine, add `[egress]` with `allow_cidrs = ["127.0.0.1/32"]` and `require_tls = false`.

## How the schema is found

MongoDB has no table definitions, so `ingest()` reads a sample of each collection (up to 1,000 documents) and notes every field, its types and how often it is there.

- A collection takes the place of a table, and a path such as `address.city` or `items[].product_id` takes the place of a column.
- A field can have two types, such as `date | string`. The model is told, and converts it.
- If the server enforces a JSON Schema validator, its types are used.
- A field such as `customer_id` becomes a link if its sampled values are found as `_id` in another collection.
- A field so rare that the sample misses it can't be used in a question.

## Queries

`answer.sql` holds JSON instead of SQL:

```json
{"collection": "orders", "pipeline": [
  {"$group": {"_id": "$status", "orders": {"$sum": 1}}},
  {"$project": {"_id": 0, "status": "$_id", "orders": 1}},
  {"$limit": 1001}
]}
```

In the rows, `{"customer": {"city": "Pune"}}` becomes a column `customer.city`. An array stays one value.

The [guard](concepts/guard.md) checks each stage and each operator, also inside `$lookup`, `$unionWith` and `$facet`. Beyond what it does for SQL, it refuses three things that MongoDB accepts without an error and that give a wrong answer:

- a field that no sampled document has at that stage;
- a comparison between types that never match, such as text with an ObjectId;
- `$sum` or `$avg` over an array that wasn't unwound, or over a value that `$unwind` or `$lookup` repeated.

`$out`, `$merge`, `$where`, `$function`, `$accumulator` and administrative stages are always refused.

## Glossary hints

Start the hint with its collection:

```python
db.save_term(GlossaryTerm(
    term="net sales",
    definition="The sum of orders.total over orders that are paid, shipped or delivered.",
    sql_hint='orders: {"status": {"$in": ["paid", "shipped", "delivered"]}}',
))
```

## Writes

Writes need a replica set or a sharded cluster, because they run in a transaction, and a second user in `write_dsn`. Don't give it the built-in `readWrite` role, which can also drop collections. In `mongosh`:

```javascript
const admin = db.getSiblingDB("admin");
admin.createRole({
  role: "shop_writer",
  privileges: [{
    resource: { db: "shop", collection: "customers" },
    actions: ["find", "insert", "update", "remove"],
  }],
  roles: [],
});
admin.createUser({ user: "dbsay_write", pwd: passwordPrompt(), roles: ["shop_writer"] });
```

The [flow](concepts/writes.md) is the same: preview, approval, one run. What a write can do:

- `update_many` with `$set`, `$unset`, `$inc` and `$mul`, `delete_many` and `insert_many`, on one collection, with a filter that isn't empty;
- only fields that the collection already has, with a type they already have;
- no change to a field inside an array, to `_id` or to a whole sub-document;
- no change to a view or a time-series collection.

Atlas triggers can't be seen from the database, so the preview doesn't list them.

## Known limits

- If the server refuses a pipeline while it runs, for example because a date is text in some documents, you get the error with a hint. The model doesn't get another try.
- DBRef fields are found as links, but a pipeline can't join on them.
- A `$lookup` on a field without an index is slow, and dbsay doesn't warn about it.
