**What and why**

Task id from TRACKER.md if there is one, and the reason for the change.

**Checks**

- [ ] `make lint typecheck test` passes
- [ ] `make test-int` passes, if this touches anything that talks to a database
- [ ] New code has tests; a bug fix starts with a test that failed without it
- [ ] Docs, LLD or an ADR updated if behaviour or design changed
