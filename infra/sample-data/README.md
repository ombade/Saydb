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

## Shop (MongoDB)

`shop/generate_shop.py` writes an online shop to `shop/generated/` (gitignored): `customers`, `products`, `suppliers`, `stores`, `orders`, `reviews`, `tickets` and the time-series collection `page_views`, about 13,600 documents. The generator is seeded. The `shop` database also has a view, `open_tickets`, and a JSON Schema validator on `suppliers`. The `sandbox` database holds copies of `customers` and `orders`.

`ground_truth.json` lists every field path of each collection with its types and the number of documents that have it, the indexes, and every real reference. `items[].product_id` means the field `product_id` of each element of `items`. `not_references` lists fields that look like references but hold outside ids. Some of the data is untidy on purpose: `orders.placed_at` is text in about 8% of orders, and `reviews` uses `userId` where `orders` uses `customer_id`.

`30-roles.js` creates the same two users as the SQL samples: `dbsay_read` reads both databases, and `dbsay_write` finds, inserts, updates and removes in `sandbox` only. From the host, connect with `directConnection=true`, because the replica-set member calls itself `mongo:27017`.

The init scripts run only when a volume is empty. After editing one, run `make reset-db`.
