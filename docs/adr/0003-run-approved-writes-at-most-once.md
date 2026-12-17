# 0003: Run an approved write at most once, in REPEATABLE READ

Date: 16 December 2026. Status: accepted for the prototype, to confirm at GATE-1.

## Problem

Somebody approves a write after seeing a preview. Two things can go wrong between that and the saved change. The rows can be different by then, and the process or the connection can fail at a moment when nobody knows whether COMMIT went through.

## Decision

The write runs in one REPEATABLE READ transaction: lock the rows, compare their primary keys with the preview, write, compare the row count, commit. In READ COMMITTED each statement sees new data. If the WHERE clause reads another table, a change to that table can swap one row for another after the comparison and leave the count the same. Two race tests fail with READ COMMITTED.

A request goes from `approved` to `executing` by compare-and-set and nothing leads back. Its transaction id is stored before COMMIT. If the outcome is unknown, the request stays in `executing` for a person to check.

## Consequences

- A write can be lost (it has to be proposed again) but never runs twice.
- Another session changing the same rows at the same time causes a `WriteConflict`, more often than it would in READ COMMITTED.
- Stuck requests need a place in the dashboard, with the transaction id and the `txid_status()` query.
- MySQL's REPEATABLE READ behaves differently: locking reads see the latest data there. Its executor needs its own race tests.
