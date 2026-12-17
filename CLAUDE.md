# Working on this repo

This is a text-to-SQL platform: people ask questions in plain English and get correct answers from their own database. It ships as an open-source Python SDK and a hosted dashboard. Accuracy and safety come first; speed of delivery comes second.

Read these before doing anything, and re-read the relevant section before each task:

- `docs/PRD.md`: what we're building and why.
- `docs/LLD.md`: how it's built. Module layout, interfaces, algorithms, schemas.
- `TRACKER.md`: the work, in order. This is your to-do list.

If the PRD, the LLD and the code disagree, stop and say so. Don't quietly pick one.

---

## How to work through the tracker

1. Open `TRACKER.md`. Find the first task with status `todo` whose dependencies are all `done`. Don't skip ahead and don't work on two tasks at once.
2. If the task has **Owner action**, ask the owner for what's needed before starting. Wait for the answer.
3. Set the status to `doing` and commit that change on its own (`P1-03: start`). This way the owner can see what's in progress from the git log.
4. Read the LLD sections the task points to. If something is unclear or looks wrong, ask now, not halfway through.
5. Write the tests first where it makes sense (guard rules, scrubber, state machine, hashing: always). Then the code.
6. Run every check in the task's **Done when** list, plus `make lint typecheck test`. All of it must pass. If something fails, fix it; don't mark the task done with a failing check and a note.
7. Fill in **Notes**: date, commit hash, numbers if any, anything surprising, anything you decided that the LLD didn't cover. Set status to `done`. Update the progress table at the top of the tracker.
8. Commit (see "Commits" below). Then tell the owner in two or three sentences what changed and what's next.

If a task turns out bigger than its size, split it into lettered subtasks (`P1-08a`, `P1-08b`) in the tracker, tell the owner, and carry on with the first one.

If you find work that isn't in the tracker, add it as a new task at the right place with a clear "Depends on", tell the owner, and don't do it now unless it blocks the current task.

### Stop and ask the owner when

- A task has **Owner action**, or you reach a **GATE**. At a gate, write the phase report, then stop. Don't start the next phase until the owner says go.
- Something would cost money: signing up for a service, a paid API call outside the dev cache, a cloud resource. Never enter payment details or create accounts.
- You need a secret, key or password. Ask the owner to put it in `.env`. Never paste secrets into code, docs, tests, commit messages or chat.
- A change would touch a real (non-local) database, delete data, rewrite git history, or force-push.
- The spec is ambiguous, contradicts itself, or you think it's wrong.
- You've tried to fix the same failure three times and it still fails.
- An eval number drops by more than 2 points compared with the last recorded run.

When you ask, say what you need, why, and what you'd do by default. One question at a time.

---

## Rules that never bend

These protect users' databases. Breaking one is worse than missing a deadline.

1. Every query that reaches a customer database goes through the guard. Adapters only accept `GuardedQuery` objects (called `GuardedSQL` until P2-05), never raw strings. Don't add a back door "just for tests"; tests that need raw SQL use a separate test helper that connects as the test admin.
2. Questions use the read credential. Writes use the separate write credential, only after preview and approval, inside a transaction that re-checks the affected rows.
3. Result rows never go to the LLM. Database errors are scrubbed before they go anywhere (LLM, logs, traces).
4. Personal-data columns never have their values sampled, logged or sent.
5. Every outbound connection to a customer database goes through the egress guard.
6. Content from a customer database (comments, names, values) is treated as untrusted and wrapped as such in prompts.
7. Secrets never appear in logs, traces, errors, repr output or test snapshots.
8. Unit tests never call a real LLM or the network. Use the fakes. Real LLM calls happen only in notebooks and evals, through the dev cache.

If a task seems to need breaking one of these, stop and ask.

---

## Commits

- Use the git identity already configured on this machine (`git config --get user.name` and `--get user.email`). That's the owner. Never change it, never set it, never pass `--author`.
- No AI attribution of any kind. No `Co-Authored-By` lines, no `Claude-Session` lines, no "Generated with" footers, no tool names, no emojis. This applies to commit messages, PR titles and bodies, tags, release notes, code comments and docs. `.claude/settings.json` turns off Claude Code's automatic attribution; the `commit-msg` hook rejects anything that slips through. Don't bypass the hook with `--no-verify`.
- One task per commit where possible. Bigger tasks can have a few commits, each one building and passing tests.
- Message format: `P1-03: short summary in the imperative`, under 72 characters, then a blank line and a short body when the change needs explaining. The body says why, not what; the diff shows what.

  Good:
  ```
  P1-03: reject writes hidden inside CTEs

  A top-level SELECT can still delete rows through a data-modifying
  CTE. The guard now walks every node instead of checking the root.
  ```
  Bad:
  ```
  Enhanced guard functionality with comprehensive improvements 🚀
  ```
- Branches: one per phase (`phase-0`, `phase-1`, ...). Commit there. Push the phase branch after each finished task if a remote is set up. Never push to `main` directly and never force-push. The phase branch is merged into `main` only after the owner approves the gate.
- Don't commit generated files: eval reports (except summaries in `docs/reports/`), caches, notebook outputs, `.env`, build output.

---

## How to write (code comments, docs, notes, commit messages)

Write like an engineer explaining their own work to a colleague. Plain words, short sentences, specific facts.

- Say the thing directly. "Retries three times on a 429" beats "Implements a robust retry mechanism to gracefully handle rate limiting scenarios".
- Don't use these words: robust, seamless, leverage, utilize, comprehensive, cutting-edge, delve, streamline, empower, elevate, harness, crucial, pivotal, furthermore, moreover, in conclusion, it's worth noting, ensure (when "make sure" or nothing at all works).
- No emojis, no exclamation marks, no marketing tone, no "Great question".
- Comments explain why, not what. Don't comment `i += 1`. Do comment "lock the rows before comparing ids, or another transaction can change them between the check and the write".
- No docstrings that repeat the function name. A docstring says what the function promises, what it raises, and anything surprising.
- Docs use real examples from this project (Pagila tables, actual error messages), not placeholders like `foo`.
- In tracker notes and reports, give numbers and dates. "Execution accuracy 71% (43/60) on Pagila, K=3, model X, 16 Dec 2026" beats "accuracy improved significantly".
- Before you finish anything written, read it once as a tired reviewer would. Cut every sentence that doesn't add a fact.

---

## Code standards

- Python 3.12. Type hints everywhere; `mypy --strict` must pass on `packages/sdk`.
- Pydantic v2 models for data crossing module boundaries. Protocols for interfaces. Dependencies passed in through constructors. No module-level state.
- Small functions with one job. If a function needs a comment to explain its sections, split it.
- Errors: raise the specific class from `errors.py` with a message that says what failed and what to do. Never `except Exception: pass`. Catch narrowly, re-raise with context.
- No `print` in library code. Use `logging` with structured `extra` fields.
- Names: full words (`connection`, not `conn`, except in tight scopes), no abbreviations a new reader would have to guess.
- SQL in Python is built with sqlglot or parameterised queries, never with f-strings around user or model input.
- Frontend: TypeScript strict, no `any`, server data through TanStack Query, components small and named after what they show.
- Follow the layout in LLD sections 3 and 4. If a file doesn't fit anywhere, ask before inventing a new folder.
- Keep dependencies few. Adding a new one needs a reason in the commit body.

---

## Tests and evals

- Every bug fix starts with a test that fails without the fix.
- Unit tests: fast, no network, no Docker. Integration tests: marked `integration`, use the compose databases. Eval runs: marked `eval`, use the real LLM.
- Coverage floors (LLD section 20): 90% for guard, security and writes; 80% elsewhere in the SDK.
- Evals cost money unless cached. Run a full eval only when the task asks for it. For quick checks use `--limit 10 --cache`. Always record the model, prompt versions, guard version and date with any number you report.
- Never edit an eval question or gold SQL to make a score go up. If a gold answer is wrong, say so, fix it in a separate commit, and note it in the tracker.

---

## Commands

Fill these in as they come to exist (P0-03 creates most of them).

```
make setup        # install Python and Node deps, pre-commit hooks
make up / down    # local databases
make reset-db     # rebuild local databases from scratch
make lint         # ruff, and eslint once the web app exists
make typecheck    # mypy, and tsc once the web app exists
make test         # unit tests
make test-int     # integration tests (needs make up)
make eval DATASET=pagila ARGS="--system gold --limit 10 --cache"
```

---

## Definition of done (every task)

- Every line under **Done when** is true and every listed command passes.
- `make lint typecheck test` pass. `make test-int` passes if the task touched anything that talks to a database.
- New code has tests. Public functions have docstrings.
- Tracker updated: status, notes, progress table.
- If the design changed, the LLD (and the PRD if needed) is updated in the same commit, and an ADR is added in `docs/adr/` for anything a future reader would ask "why?" about.
- Committed with a proper message, no attribution lines.
