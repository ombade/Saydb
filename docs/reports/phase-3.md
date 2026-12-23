# Phase 3 report: draft for GATE-3

Date: 23 December 2026. Branch `phase-3`, started from `phase-2` on 22 Dec at the owner's request, so the owner can review phases 2 and 3 together. Guard 0.3.0. Nothing is merged into `main`.

The full stack runs locally. `make up-full` starts the platform database, Redis, the API, a pipeline worker, an executor and the dashboard. An admin can then connect Pagila, read its schema, ask questions with answers streamed in, edit descriptions and the glossary, invite an analyst, grant tables, and approve and run a write as a second person. Each of those steps is covered by a browser test in CI. Two things were not done: GitHub sign-in hasn't been tried by hand, because it waits on the owner's OAuth app, and no question has gone through the dashboard to a real model, because evals are on hold.

## Against the PRD (4.7 Dashboard and 5 Non-functional)

| Requirement | Now | Evidence |
| --- | --- | --- |
| Connect form with the privilege check and a select-only script | done | `e2e/connect.spec.ts`; P3-07, P3-18 |
| Question screen, answers in real time | done, streamed as server-sent events | `e2e/ask.spec.ts` (five Pagila questions); `test_ask_api.py`, `test_ask_stream.py` |
| Write approval screen, second person | done | `e2e/approvals.spec.ts`: Ana asks, Ben approves, Ana runs it, the audit log shows both |
| Schema refresh, description and relationship editor | done | `e2e/knowledge.spec.ts`; `test_schema_api.py` |
| Glossary and verified-query editor | done | `e2e/knowledge.spec.ts`: a new term reaches the next question; `test_knowledge_api.py` |
| Admin and analyst roles, table-level permissions | done | `test_permissions_api.py`: an analyst's retrieval, tools, glossary and guard keep to granted tables |
| Credentials encrypted per tenant, rotation | done with a local key | `test_credentials.py`. The master key comes from `DBSAY_MASTER_KEY`, not a KMS (see Known limits) |
| Tenant isolation backed by row-level security | done | `test_platform_rls.py`, including a check that every tenant table has a forced policy |
| Query workers isolated from the platform database | done | `make check-isolation`: 11 of 11 probes as expected (P3-16) |
| Egress guard in hosted mode | done | executor tests: 169.254.169.254 refused (P3-06b) |
| Daily budgets and rate limits per tenant | done for `/ask` | `test_limits_api.py` |
| Cost estimate before ingestion | done | `POST /ingest` without `confirm` returns the estimate; `test_ingestion_api.py` |
| Per-tenant limits on open customer connections | **not built** | see Known limits |
| Accuracy (85% execution accuracy) | **not measured** | evals on hold since 18 Dec |

## What runs where

| Service | Reaches | Does |
| --- | --- | --- |
| `web` (nginx) | `api` | serves the React build, proxies `/api/`, sends the CSP |
| `api` (FastAPI) | platform database, Redis | auth, tenancy, every endpoint, streams answers |
| `pipeline-worker` (Celery) | platform database, Redis | ingestion jobs |
| `executor` (Celery) | Redis, customer databases | the only service that opens a customer database; checks the SQL with the guard again before running it |
| `platform` (Postgres 17, pgvector) | | tenants, members, sealed credentials, the state store, audit |

The executor and the API share no network with each other's databases (LLD 15.1). The SDK runs unchanged inside the API through `RemoteAdapter`, which sends each guarded query to the executor.

## Tests and coverage

| | Count |
| --- | --- |
| Python unit tests (SDK and API) | 1,744 passed, 2 skipped (48 s, no network, no Docker) |
| Integration tests (SDK and API, compose databases) | 866 passed (6 min 16 s) |
| Web unit tests (Vitest) | 37 passed |
| Browser tests (Playwright, Chromium) | 8 specs passed (1 min 18 s), including axe on ten pages and the CSP check |

Coverage, unit and integration tests together (2,609 tests, 23 Dec):

| Package | Floor | Coverage |
| --- | --- | --- |
| `dbsay/guard/` | 90% | 98.7% (951/964) |
| `dbsay/security/` | 90% | 98.5% (202/205) |
| `dbsay/writes/` | 90% | 98.3% (409/416) |
| rest of the SDK | 80% | 94.2% (4,852/5,153) |
| `dbsay_api` | none set | 95.1% (2,906/3,055) |

CI enforces the SDK floors only (`scripts/coverage_gate.py`). The API has no floor yet.

CI on `phase-3` runs four jobs, all green on run 51325618475: `checks` on Python 3.12 and 3.13 (lint, typecheck, Python and web unit tests, web build, API types up to date), `integration`, `package` (docs, package build, `pip-audit`, `pnpm audit`), and `e2e` (browser tests against the full compose stack).

## Security review

`docs/security-review.md` (P3-24) checks 12 items with evidence. All pass. Four findings were fixed:

- request fields had no size limit of their own;
- API answers had no `no-store` or `nosniff`, and the dashboard had no Content-Security-Policy;
- CI didn't audit the web dependencies;
- Swagger was served in production.

Tests now walk every route (auth and CSRF) and every request body (size limits), so a new route or field that misses one fails CI.

## Decisions made outside the LLD, for the owner to review

1. **Ingestion asks for confirmation first** (P3-08). The PRD wants the cost confirmed before money is spent, but the SDK only knows the full cost after reading. `POST /ingest` returns an estimate from the table list, and `confirm: true` starts the job. The job stops making model calls at 1.5 times the confirmed number, and keeps the remaining tables without new descriptions.
2. **An analyst sees no table until an admin grants some** (P3-09). This is the safer default.
3. **Unsafe read credentials are stored with a warning** (P3-07), as the PRD says "flagged and warned". Refusing them is a setting, `refuse_insecure_credentials`. The connect form defaults the approval policy to `second_person`, the stricter one; the API defaults to `self_confirmation`.
4. **The executor's own guard check has no fan-out facts and no per-user table list** (P3-06b). Both were already checked in the API. The executor's check stops SQL that never went through the API.
5. **Rate limits and budgets apply to `/ask` only**, with one budget setting for every workspace (P3-14). There is no per-tenant budget column yet.
6. **Writes: reject is for the requester or an admin.** The idempotency key is required but not stored, because the request's state already stops a second run (P3-12).
7. **Glossary terms are addressed by name.** Feedback belongs to the asker, and an admin promotes an answer to a verified query (P3-13).
8. **The stream has a `refusal` event,** and `done` carries the assumptions (P3-10).
9. **Browser tests run on every push**, not nightly as the LLD planned, because they take 3.5 minutes (P3-22).
10. **Two ADRs are numbered 0005** (`answers-must-read-a-table`, `react-with-vite-and-sign-in-in-the-api`). One should be renumbered; I left both until the owner picks.

## Bugs found and fixed

- Store keys didn't start with the tenant, so two tenants with a connection of the same name collided. Found by the store contract tests (P3-03).
- Starlette's catch-all handler logged the traceback after answering, and its text could quote a DSN. A plain ASGI middleware now catches it and logs only the type (P3-01).
- Ingestion threw away a person's decisions on inferred relationships at every refresh (P3-09, fixed in the SDK).
- Session expiry was checked against the wall clock as well as the injected clock, so token tests failed after 13:00 UTC (P3-17).
- The API image had no timezone database, so every browser timezone except UTC failed the question (P3-19).
- `GET /v1/connections` always returned `active_version: null` (P3-21b).
- `Answer.glossary_terms_used` was declared in the SDK but never filled (P3-20).
- With the full stack up, integration tests hung because the compose workers took tasks from the shared Redis database (P3-16).
- Two web unit tests failed on a loaded machine, within testing-library's 1 s wait (P3-24).

## Known limits

- **Accuracy is unmeasured**, through the SDK or the dashboard. The dashboard's browser tests use a replay model that returns gold SQL for seven fixed questions. They test the plumbing, not the answers.
- **No per-tenant limit on open customer connections** (PRD 5). Each executor task opens a connection and closes it, and the executor runs at most 4 tasks, so 4 is a global cap per executor. One tenant can still use all 4. This isn't in the tracker yet; I'd add it to phase 4 next to demo mode, which needs per-IP limits anyway.
- **The master key is an environment variable**, not a KMS (LLD 12.3 allows this for dev and the demo). A KMS provider fits behind `KeyProvider` without changing callers.
- **GitHub sign-in hasn't been tried by hand.** The flow is tested against a fake GitHub.
- No HSTS until the phase 4 host serves HTTPS.
- MySQL still has no writes, from phase 2.

## Waiting on the owner

| Item | What is needed |
| --- | --- |
| GitHub OAuth app (P3-04) | Create it with callback `http://localhost:58080/api/v1/auth/github/callback` and put its id and secret in `.env` as `DBSAY_GITHUB_CLIENT_ID` and `DBSAY_GITHUB_CLIENT_SECRET`. Without it, use test sign-in for the demo |
| Decisions 1 to 10 above | Agree, or say which to change |
| Evals hold | Lift it, or choose a paid model plan, so accuracy can be measured |
| Actions versions | Approve bumping `actions/checkout` and `astral-sh/setup-uv` off Node 20 |
| GATE-2 and GATE-3 | Review both, then merge `phase-2` and `phase-3` into `main` |

## Local demo: a 3-minute recording plan

Before recording (about 5 minutes, not filmed):

1. Run `make setup` once, if it hasn't been run.
2. For answers from the real model, put `DBSAY_LLM_BASE_URL`, `DBSAY_LLM_API_KEY` and `DBSAY_LLM_MODEL` in `.env`. Each question is a model call on the owner's plan. To record without a model, use `make e2e-up` instead of the next step. That stack answers only the seven questions in `apps/web/e2e/replay.json`, and the script below uses only those.
3. Run `DBSAY_API_TEST_LOGIN=true make up-full`. Wait for it to return; every service is healthy by then.
4. Get the read DSN with `uv run python scripts/e2e_env.py read` and the write DSN with `... write`. They print a password, so run them off camera and paste from the clipboard.
5. Open `http://localhost:58080` in two browser profiles, one for Ana (admin) and one for Ben (analyst).

The script:

| Time | Screen | Say |
| --- | --- | --- |
| 0:00 | Sign-in page, Ana signs in with test sign-in | "dbsay answers questions about your own database. This is the dashboard, running locally." |
| 0:10 | Connect a database: name `Pagila`, paste the read and write DSNs, Test connection | "It checks what the credential can actually do. This one can only read; writes use a second credential." |
| 0:30 | Save, Schema tab, Start reading `public, sandbox` | "Before anything costs money it shows the estimate. Reading 22 tables takes about 30 seconds." |
| 1:00 | Ask: "How many films are in each category?" | "Each stage streams in: the tables it picked, the SQL and why, then the rows. Rows never go to the model." |
| 1:20 | Ask: "Show total payments per month with the change from the month before." | "Window functions, and the guard has checked every node of that SQL before it ran." |
| 1:35 | Glossary: add "family friendly" with hint `film.rating in ('G', 'PG')`, then ask "How many family friendly films are there?" | "Business terms live in the glossary. The answer says which terms it used: 372 films." |
| 2:00 | Members: invite Ben as analyst; in Ben's window, open the link; Ana grants him `sandbox.customer` | "Analysts see only the tables they're granted, in retrieval and in the guard." |
| 2:25 | Ana asks "Mark customer 1 in the sandbox as active". Approvals shows the affected row and no Approve button for her | "A write is a proposal. Ana can't approve her own." |
| 2:40 | Ben approves; Ana runs it; Audit shows `approved` by Ben and `executed` | "Ben approves, it runs once inside a transaction that checks the rows again, and the audit log has both." |
| 2:55 | End on the audit page | "Open source SDK, same pipeline under the dashboard." |

After recording, `make down` stops the stack and keeps the data. The write sets a value customer 1 already has, so Pagila is unchanged.
