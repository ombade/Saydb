# 0008: Support MongoDB behind the same interfaces

Date: 28 December 2026. Status: accepted for phase 5, to confirm at GATE-5.

## Problem

The PRD plans MongoDB after launch (GATE-4). The owner put phase 4 on hold on this date and started phase 5 early. MongoDB has no declared schema and no SQL, so the guard and introspection built for Postgres and MySQL don't carry over.

## Decision

- MongoDB is another `DatabaseAdapter` (LLD 22, PRD 11.1). Retrieval, glossary, clarification, approvals, budgets and traces stay as they are.
- The model writes aggregation pipelines as JSON. dbsay doesn't write SQL and translate it: that would lose nested documents and arrays, and add a second place to go wrong.
- The guard for pipelines is our own, an allowlist of stages. A parser like sqlglot doesn't exist for them.
- The driver is `pymongo`, MongoDB's own, as the optional extra `dbsay[mongodb]`. It brings `dnspython`, which `mongodb+srv` addresses need. People who only use SQL don't install either.
- Writes need a replica set, because the check on the affected documents and the change have to be one transaction. On a standalone server writes are off.
- The local server is MongoDB 9.0 with one replica-set member. 8.0 refuses to start on Linux 6.19 and newer (SERVER-121912), which includes the owner's machine. 7.0 starts, but its support ends in August 2027.
- The sample is a generated shop (`infra/sample-data/shop/`), not a public dataset. Schema inference is scored against a ground-truth file, and that needs data whose exact shape is known.

## Consequences

- MongoDB's Atlas documentation lists 8.0 for free clusters, which the demo would use (P5-11). The guard should allow only stages and operators that 8.0 has, and nothing local tests against 8.0 yet.
- Server-side JavaScript is on in the local server, so the tests show the guard refusing it and not the server.
- P5-11 needs the public demo from phase 4, so GATE-5 can't pass while phase 4 is on hold. P5-01 to P5-10 don't depend on it.
