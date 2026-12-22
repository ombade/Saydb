# Examples

Each one reads `dbsay.toml` in the current folder or `DBSAY_*` variables; see the [quickstart](../docs/site/quickstart.md). They are written against the Pagila sample database (`make up` starts one locally).

| File | What it shows |
| --- | --- |
| `walkthrough.ipynb` | connect, ingest, ask, follow up, read a trace, add a glossary term |
| `ask.py` | a script that answers one question and prints a table: `python examples/ask.py "How many films are in each category?"` |
| `fastapi_app.py` | an HTTP endpoint, `POST /ask`: `uvicorn examples.fastapi_app:app` (needs `pip install fastapi uvicorn`) |

`packages/sdk/tests/integration/test_examples_on_pagila.py` runs all three against the local Pagila with a scripted model, so they stay in step with the API.
