# Contributing

## Setup

You need `uv`, Docker and `make`. Run `make setup` once after cloning.

## Branches

One branch per phase: `phase-0`, `phase-1` and so on. Work is committed there and merged into `main` after the owner approves the phase gate. Don't push to `main` and don't force-push.

## Commits

One task per commit where possible. The subject is the task id and a short imperative summary, under 72 characters. Add a body when the reason isn't obvious from the diff.

```
P1-03: reject writes hidden inside CTEs

A top-level SELECT can still delete rows through a data-modifying
CTE. The guard now walks every node instead of checking the root.
```

The `commit-msg` hook rejects attribution lines and emojis. Don't bypass it with `--no-verify`.

## Checks

`make lint typecheck test` must pass before a task is done. `uv run pre-commit run --all-files` runs the linters, the notebook output stripper and the secret scan. They also run on every commit.
