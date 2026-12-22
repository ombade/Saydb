# 0004: The model may write a change only on a connection with a write credential

Date: 22 December 2026. Status: accepted by the owner.

## Problem

LLD 9.1 has `ask()` return a write proposal when the guarded SQL is a write, but the generation prompt asked for one SELECT and told the model to refuse a request to change data. Nothing produced a write for the write flow (P1-18 notes).

## Decision

The guard mode decides. A pipeline built with a `WriteFlow` checks in `read_write` mode; otherwise `read_only`. In `read_write` mode, `generate_system.v1` renders an extra "Changing data" section and `submit_sql` describes its `sql` field as a SELECT or one INSERT, UPDATE or DELETE. A write draft is never run: the pipeline builds the preview on the read credential and returns a `WriteProposal`. It runs only after `approve_write` with the hash of the SQL the approver saw, then `execute_write`, which checks the statement against the schema and permissions of that moment.

The read-only prompt is byte-for-byte what it was, so eval numbers stay comparable without a new prompt version. A test checks that the read prompt has no write section.

## Consequences

- One prompt version renders two ways, as it already did for tools on and off. A trace shows the guard mode through the `propose` span, not through the prompt label.
- The model can mistake a question for a change on a writable connection. The preview and the approval catch that; nothing changes without a person.
- MySQL connections refuse writes until the MySQL write executor exists.
