# 0002: Run the SQL the guard wrote, not the SQL it was given

Date: 16 December 2026. Status: accepted for the prototype, to confirm at GATE-1.

## Problem

The guard checks sqlglot's reading of a statement. The database does its own reading. Where they differ, a statement can pass the guard and do something else. MySQL runs the contents of `/*! ... */`, for example, while a parser may treat it as a comment.

## Decision

`GuardedQuery.sql` is generated from the checked syntax tree, without comments. The original text never reaches the database.

## Consequences

- Anything the parser skipped is also missing from what runs.
- A bug in sqlglot's generator could change what a query means. An integration test runs the allowed safety cases and the gold queries both ways on Pagila and compares the rows: 100 queries, no differences on this date.
- The exact sqlglot version is pinned, and an upgrade has to pass that test.
- Users see the generated SQL, which can differ in case and layout from what the model wrote.
- The guard resolves unqualified names to one default schema. The executor has to set the same `search_path` (P1-04).
