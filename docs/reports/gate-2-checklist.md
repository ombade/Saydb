# GATE-2 checklist for the owner

What GATE-2 (SDK review) and P2-21b need from you. Tick each box, write what went wrong or what was unclear under "Comments", and send it back. Every comment gets fixed before GATE-2 closes.

Already done: phase 2 code reviewed by you (22 Dec 2026), `dbsay 0.1.0rc1` published to TestPyPI through trusted publishing, and you are the required reviewer on the `pypi` environment.

## 1. Install the release candidate (about 5 minutes)

Use a fresh folder and virtual environment, outside the repo, so nothing from the repo leaks in.

```bash
mkdir ~/dbsay-trial && cd ~/dbsay-trial
python3.12 -m venv .venv && source .venv/bin/activate
pip install --index-url https://test.pypi.org/simple/ \
            --extra-index-url https://pypi.org/simple/ \
            "dbsay[cli]==0.1.0rc2"
python -c "import dbsay; print(dbsay.__version__)"   # prints 0.1.0rc2
dbsay --help
```

- [ ] Installs without errors
- [ ] Prints `0.1.0rc2`
- [ ] `dbsay --help` lists the commands

## 2. Run the quickstart against local Pagila (about 15 minutes)

Follow `docs/site/quickstart.md` as a new user would. Start the databases from the repo first with `make up`.

The local Pagila differs from the quickstart's example in two ways, so `dbsay.toml` needs these extra lines:

```toml
read_dsn = "postgresql://dbsay_read:<DBSAY_READ_PASSWORD from .env>@127.0.0.1:55432/pagila"

[llm]
base_url = "https://api.groq.com/openai/v1"
model = "openai/gpt-oss-120b"

[egress]
allow_cidrs = ["127.0.0.1/32"]
allowed_ports = [55432]   # local Pagila is on 55432, not 5432
require_tls = false
```

Set the key in the shell, not in the file: `export DBSAY_LLM__API_KEY=<GROQ_KEY from .env>`.

`ingest()` and `ask()` call Groq, so this run costs a little: one description call per table, then a few calls per question.

- [ ] `dbsay init` writes `dbsay.toml` (or you write it by hand as above)
- [ ] `dbsay ingest` shows a call and token estimate, then finishes
- [ ] `dbsay ask "How many films are in each category?"` returns 16 rows with SQL
- [ ] Follow-up works: `dbsay ask`, then "Which customers rented the most films in 2022?", then "And how much did they pay?"
- [ ] A vague question gets a clarification, for example "What was revenue last month?"
- [ ] A request to change data is not run, for example "Delete all films rated R" (writes are off by default)
- [ ] The Python example from section 4 of the quickstart runs as written

## 3. Read the README and the quickstart (P2-21b, about 15 minutes)

Read `README.md` and `docs/site/quickstart.md` as someone who has never seen the project.

- [ ] README: clear what dbsay is and who it is for
- [ ] README: clear how to install and where to go next
- [ ] Quickstart: every step worked as written, with no guessing
- [ ] Quickstart: the select-only role and egress parts make sense

## 4. Decide

- [ ] GATE-2: go, or go after the comments below are fixed

When you say go: P2-26 (publish `0.1.0` to PyPI, which waits for your approval in the Actions tab), merge `phase-2` into `main`, tag `phase-2-done`.

Note: by your rule from GATE-1, the open phase 1 items (P1-20 safety run first) must be done before the PyPI release. They need the eval hold lifted, which is a separate decision.

## Comments

<!-- Write anything that failed, confused you or should change. -->
