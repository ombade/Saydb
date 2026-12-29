# Changelog

All notable changes to the `dbsay` package. Versions follow [semantic versioning](https://semver.org/); before 1.0 a minor version can break the API.

## Unreleased

- MongoDB (`pip install "dbsay[mongodb]"`): questions as aggregation pipelines, and writes on a replica set. The schema comes from a sample of documents, and a guard for pipelines checks stages, operators, collections, fields, types and repeated values. Tested on MongoDB 9.0 only.
- Fixed: an ingestion job that had just finished could be reported as failed.

## 0.1.0 (24 December 2026)

First release, an alpha. The accuracy of the full pipeline has not been measured yet.

- `DbSay.connect()`, `ingest()` and `ask()`: questions in plain English against PostgreSQL and MySQL, with answers as `Answer`, `Clarification`, `Refusal` or `WriteProposal`.
- Ingestion with structural hashes, so a second run only redoes changed tables. Inferred links between tables, personal-data column detection, table descriptions by the model.
- Retrieval by embeddings and BM25, with scores spread along foreign keys.
- An SQL guard on every query: allowed statements, functions, tables and columns; hidden writes; join fan-out; row cap.
- Writes on PostgreSQL: preview, approval of the exact SQL, execution once in a transaction that checks the rows.
- Conversations, glossary terms, verified queries, feedback and traces.
- The `dbsay` command: `init`, `ingest`, `ask`, `trace`, `eval run`.
