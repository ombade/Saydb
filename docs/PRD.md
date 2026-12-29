# Text-to-SQL Platform: PRD and High-Level Design (v2)

## Revision Notes (v2)

This version folds in a design review. The main changes:

- **Security boundary made explicit**: read-only is enforced by database privileges, not by a session flag; the SQL guard walks the full syntax tree with a function allowlist; an egress guard blocks SSRF in hosted mode; query workers are network-isolated from the platform database.
- **Write flow hardened**: approval is bound to a hash of the exact SQL, execution is idempotent, cascades and triggers are surfaced, and self-confirmation is distinguished from second-person approval.
- **Privacy claim made precise**: replaced "no row data goes to the LLM" with a data-minimisation policy that names exactly what is sent.
- **Accuracy additions**: per-tenant business glossary and verified queries, question rewriting for follow-ups, static join fan-out detection, inferred foreign keys, path-based join discovery, and column-aware retrieval.
- **Access control inside a tenant**: table-level permissions for dashboard users.
- **Scale and cost**: exact vector search per connection, connection pool limits, read-replica guidance, and latency and cost budgets promoted from open items to requirements.
- **Evals**: test-suite execution accuracy, complete-set table recall, two-sided clarification evals, and an eval step added to the roadmap.
- **Consistency fixes**: the "five agents" are now defined as five pipeline stages, only one of which is an agent loop; duplicate items removed.
- **New section 12**: design decisions and trade-offs.
- **Delivery plan**: the roadmap is now gated phases (foundations, notebook, open-source SDK, full stack, deploy and pitch, then MongoDB), with exit criteria for each and a task-level tracker.
- **Zero-budget constraints**: the demo runs on free tiers. Section 7.1 compares the options for each layer (frontend, backend, LLM, databases, embeddings) and recommends one, with Grok, Vercel, and Hugging Face kept as options rather than fixed choices.
- **MongoDB adapter design** (section 11.1): schema inference, reference detection, aggregation-pipeline generation, a stage-allowlist guard, writes, and evals, ready for phase 5.

## 1. Overview

A bring-your-own-database platform that lets users ask questions in natural language and get accurate answers from their database. It ships in two forms: a Python SDK that developers integrate into their own platforms, and a hosted dashboard where business analysts connect a database and ask questions in real time. The primary focus is accuracy of the data returned.

## 1.1 System at a Glance

*Diagram: Two front doors share one backend pipeline of five stages, adapters, and storage (end-to-end architecture: front doors, pipeline stages, adapters, storage). Diagram to be updated to show the egress guard, the two credential sets, and the network split between query workers and the platform database.*

Both front doors call the same backend. The backend is a deterministic pipeline of five stages; only SQL generation runs as a tool-using agent loop, because predictable stages are easier to test, debug, and evaluate. The adapters keep database types and LLM providers swappable, and the customer's data is only ever touched through the select-only connection or the separate, approved write connection.

The five pipeline stages:

1. **Question understanding**: completeness check, clarifying questions, and rewriting follow-ups into standalone questions.
2. **Retrieval**: tables, columns, join paths, glossary terms, and verified example queries.
3. **SQL generation (agent loop)**: drafts SQL using the knowledge tools in section 6.4.
4. **Validation and guard**: syntax-tree safety checks, read or write classification, static join fan-out check.
5. **Execution and result checks**: runs on the right connection with limits, then checks the result for logical warning signs.

## 2. Target Users

- **Developers**: integrate the SDK into their own products and need a configurable, reliable library.
- **Business analysts**: use the hosted dashboard to connect a database, ask questions, and see results without writing SQL.
- **Workspace admins** (hosted mode): connect databases, manage credentials, set which tables each analyst can query, and approve writes.

## 3. Goals and Non-Goals

**Goals**

- Accurate answers to simple and complex questions, including joins, aggregations, and window functions.
- Correct use of business definitions (for example "active customer" or "net revenue") through a per-tenant glossary.
- Works with databases of 1000+ tables through schema retrieval, not full-schema prompts.
- Safe by default: select-only privileges for questions, human-approved writes, enforced at the database and network layers, not only in application code.
- Pluggable LLM provider, chosen by the user (for example Claude, Grok, or open models served by Groq). Development, evals, and the public demo use whichever provider is free or cheapest at the time (section 7.1); switching is a configuration change.
- Open-source SDK of professional quality: tested, documented, versioned, and published.
- A public demo that shows the real system working, deployed on free tiers.
- Architecture open to non-relational databases in later phases.

**Constraints**

- No paid hosting. The demo must run on free tiers, and any paid LLM usage is capped by prepaid credits (section 7.1).
- The demo is a personal, non-commercial project. Commercial use for a paying client would require moving off free tiers that forbid it.

**Non-Goals for phase one**

- Non-relational databases (MongoDB, Neo4j).
- Private-network databases; phase one supports publicly reachable databases only (for example Amazon RDS, Neon).
- Row-level access control inside a tenant (table-level control is in scope).

## 4. Functional Requirements

**4.1 Connection and ingestion**

- User provides a database URL and credentials, through the SDK config or the dashboard form.
- **Two credential sets per connection**: a required select-only credential for questions, and an optional, separate credential for approved writes. If no write credential is given, writes are disabled for that connection.
- **Privilege check at connect time**: the system queries the actual privileges of the select-only credential. If it can write, alter, or read server files, the connection is flagged and the user is warned, with a ready-made script to create a select-only role. Hosted mode can be configured to refuse such credentials.
- **Egress guard (hosted mode)**: the host is resolved, and the connection is refused if any resolved address is private, loopback, link-local (including cloud metadata addresses), or belongs to the platform's own network. The resolved address is pinned for the actual connection to prevent DNS rebinding. Only database ports are allowed, and TLS is required by default.
- **Read-replica guidance**: the connect form recommends pointing at a read replica so question traffic never loads the primary.
- System validates the connection, then scans the schema once: tables, columns, types, primary keys, foreign keys, indexes, and comments.
- **Inferred relationships**: where foreign keys are not declared, likely joins are inferred from naming (for example `user_id` to `users.id`) and type matches, stored with a confidence score, and marked as inferred so the user can confirm or remove them.
- An LLM writes a plain-English description per table. Inputs are schema, comments, and low-cardinality distinct values (for example status or country), subject to the data-minimisation policy in section 5. Descriptions are editable by the user, since a generated description can be wrong.
- **Personal-data detection** uses column names and types plus a sample-based classifier run locally (not by the LLM); free-text and JSON columns are excluded from distinct-value sampling by default.
- **Retrieval index**: one summary chunk per table, plus column-level entries for wide tables so that questions naming a column still find its table. Embeddings are stored in the vector store, tagged by connection ID.
- Foreign keys (declared and inferred) are stored as a graph for join-path discovery.
- Ingestion is resumable: per-table checkpoints, per-table failure handling, retry of failed tables, disk-space check up front, and a background mode with progress, pause, and resume.
- **Schema snapshots are versioned**: a refresh builds a new version and swaps it in atomically, so questions in flight never see a half-updated schema.
- **Ingestion cost estimate**: before scanning, the system shows the table count and the estimated number of LLM calls and cost, and the user confirms.

**4.2 Schema change handling**

- Manual refresh (dashboard button, SDK method).
- Failure-triggered refresh: if SQL fails with a missing table or column, re-scan the affected tables and retry.
- Per-table hashes are computed from the introspected structure (columns, types, keys), not from generated descriptions, so only structurally changed tables are re-embedded.
- Scheduled re-scans using these hashes are planned for a later phase (see section 11).
- Known limit: a column whose meaning changes without a structural change is not detected; glossary entries and verified queries carry a "last confirmed" date so stale ones can be reviewed.

**4.3 Query service**

- **Completeness check**: if the question is missing details, ask a clarifying question instead of guessing. The check must also avoid asking when the question is answerable; both failure directions are measured (section 8).
- **Question rewriting**: follow-up questions are rewritten into standalone questions using recent conversation context before retrieval (for example "and by month?" becomes "total orders by month in 2026").
- Keep recent conversation context, bounded in length, so follow-up questions work.
- **Glossary and verified queries**: each tenant keeps a glossary of business terms (for example "active customer means a login in the last 30 days") and a set of verified question-to-SQL pairs. Both are retrieved alongside tables and take priority over the model's own assumptions.
- **Retrieval**: hybrid search (vector plus keyword) over table and column entries returns the top matching tables. Join bridges are found by searching for the shortest connecting paths between the retrieved tables in the foreign key graph, not by pulling in all neighbours, so hub tables such as `users` do not flood the context.
- Generate SQL for the right dialect (Postgres, MySQL) using only retrieved tables, glossary entries, and examples.
- Syntax and schema errors: retry automatically with the error fed back, capped at two or three attempts. Error text is scrubbed of literal values before it is sent to the LLM (section 5).
- **Static join fan-out check**: before execution, the guard uses foreign key cardinality to detect aggregates computed after a one-to-many join (for example summing order totals after joining to order items), which silently double count. The query is regenerated or flagged.
- **Logical-error signals on results**: row-count explosion relative to the base table, missing limit on large tables, and an empty result where filters reference values not seen in the distinct-value sample. An empty result alone is not treated as an error, since it is often the correct answer.
- Show the generated SQL with a plain-English explanation, and list any glossary terms and assumptions used.
- **Feedback loop**: users can mark an answer as correct or wrong. Answers marked correct can be promoted, after review, into the verified query set.

**4.4 Execution and SQL guard**

- Parse every query with a real SQL parser and walk the full syntax tree, not just the top-level statement type.
- **Single statement only**: inputs with multiple statements are rejected.
- **Hidden writes**: data-modifying common table expressions (for example a `DELETE ... RETURNING` inside a `WITH` clause of a `SELECT`) are classified as writes.
- **Function allowlist**: only known-safe functions are allowed in reads. Functions with side effects or system access are blocked, for example terminating backends, sleeping, advisory locks, reading or writing server files, large-object export, remote database links, and sequence advancement.
- **Blocked clauses in reads**: row-locking clauses (`FOR UPDATE`, `FOR SHARE`), `SELECT ... INTO`, and file-output clauses such as MySQL `INTO OUTFILE`.
- Destructive statements such as drop, truncate, alter, grant, and copy-to-program are always blocked, including in the write flow.
- Reads run on the select-only credential with a statement timeout and a row cap. The database privileges are the real boundary; the parser is a second layer, not the only one.
- Dialect notes: Postgres uses `statement_timeout`; MySQL uses `max_execution_time` for selects. Row caps are applied by fetching a bounded number of rows, not only by rewriting the query.
- Results show a capped preview by default; full export runs as a background job with its own limits. Export files are encrypted, expire after a set period, and are served by short-lived signed links.

**4.5 Human-approved writes**

- States: drafted, previewed, pending approval, approved, executed (or rolled back), audited. State changes use compare-and-set, so a request can only move forward from the expected state.
- **Preview** shows the exact SQL, an explanation, the affected row count, a sample of affected rows, and any foreign key cascades or triggers on the target table. The count and sample come from an equivalent select built from the write's where clause; writes whose equivalent select cannot be derived safely (for example complex multi-table updates) are blocked in phase one.
- Writes with no where clause are blocked.
- **Approval is bound to the SQL**: the approval record stores a hash of the exact SQL and parameters; execution refuses anything that does not match.
- **Approval roles**: in the SDK and single-user mode, the asker confirms their own write (confirmation). In hosted workspaces, an admin can require a second person to approve (separation of duties). The audit log records which kind it was.
- Approval expires after about ten minutes and forces a fresh preview.
- **Execution** runs in a transaction on the separate write credential with a lock timeout and statement timeout. Inside the transaction, the system re-selects the affected row identifiers and compares them with the previewed set (not only the count); any difference rolls back.
- **Idempotent execution**: each approval carries an idempotency key, so a repeated click or retried request cannot run the write twice.
- Every approval is audited: who asked, who approved, what, when, the exact SQL, the preview, and the outcome.

**4.6 SDK**

- One configuration object: select-only database URL, optional write database URL, LLM provider and key, embedding model, read-only mode, row limit, whether sample values are allowed, and per-question cost and tool-call limits.
- Library mode runs fully in-process with no Redis, Celery, or Docker required.
- Ingestion in library mode runs in the background by default, with a progress callback; `connect` returns quickly, and questions wait for or fail clearly until ingestion finishes.
- Errors say what failed, why, and what to do next; progress is never lost.

**4.7 Dashboard (hosted)**

- Connect form, chat-style question screen, write approval screen, schema refresh button.
- Glossary and verified-query editor, and an editor for table descriptions and inferred relationships.
- Workspace roles (admin, analyst) with table-level permissions: an analyst's questions only retrieve and query tables they are allowed to see, and the guard rejects SQL touching any other table.
- Business analysts can ask real-time questions and see results.

**4.8 Dashboards**

In scope since 28 December 2026 by decision of the owner (ADR 0010); the first plan had them as a later idea.

- A person describes a dashboard in their own words. If something that changes the result is missing, the app shows one form with at most five questions. The options come from the tables and glossary, and a suggested answer is already chosen. A clear request gets no form.
- The planned charts are shown as a list to untick or add to. Nothing is queried before the person presses Build.
- Charts: figure, line, area, bar, pie, donut, heat map, scatter, table. A date range and a click on a value narrow every chart that can be narrowed; the others say that they aren't. Clicking also offers the rows behind the value.
- Editing by hand: move, resize, rename, remove, change chart type. In plain English: new charts and changes to the data. An answer from Ask can be added to a dashboard.
- A dashboard is private until its maker shares it with the workspace. The maker and admins edit a shared one; everyone else can copy it. Queries run with the viewer's own table permissions.
- Data is read on opening and on Refresh. Rows are neither stored nor sent to the model; the app works out the written highlights itself.

## 5. Non-Functional Requirements

- **Accuracy first**: measured through the evals in section 8.
- **Security**:
  - Credentials encrypted at rest with envelope encryption: a per-tenant data key, itself encrypted by a key held in a key management service outside the database, with rotation. Decrypted only at connect time; never logged or sent to the LLM.
  - Strict per-tenant isolation enforced on every request, backed by row-level security on the platform database keyed by tenant ID, so a missed filter in application code cannot leak another tenant's data.
  - Network isolation: query workers that connect to customer databases run on a network segment that cannot reach the platform database, Redis, or internal services; they receive work and return results through the queue only.
  - All database content (comments, descriptions, distinct values) is treated as untrusted to resist prompt injection. The layers of defence, in order: database privileges, the syntax-tree guard, and the approval flow.
- **Privacy (data-minimisation policy)**: the LLM receives schema, comments, and low-cardinality distinct values from non-personal columns, and never receives result rows. Error messages are scrubbed of literal values before being sent. Distinct-value sampling can be turned off per connection, at some cost to filter accuracy. Logs of prompts and tool calls contain schema and sample values, so they are treated as sensitive, encrypted, and kept for a set retention period.
- **Performance and latency**: statement timeouts, row caps, background jobs for long work, and a latency target per question (proposed in section 9).
- **Cost controls**: per-question limits on LLM calls and tool calls, per-tenant daily budgets and rate limits in hosted mode, and a visible cost estimate before ingestion.
- **Connection management**: per-tenant limits on open connections to customer databases, idle pools closed after a timeout, and a global cap per worker.
- **Observability**: every question produces one trace with the rewritten question, retrieved tables, glossary hits, each tool call, each SQL draft, guard decisions, and timings.
- **Extensibility**: adapter interface so new database types and LLM providers plug in without changing core logic.

## 6. High-Level Architecture

The system has four layers, and the SDK and dashboard both call the same backend logic so it is built once.

1. **Front doors**: the Python SDK and the React dashboard.
2. **Core services**: ingestion service, query service (the five-stage pipeline), execution layer with the SQL guard, approval service, and a budget service that enforces cost, rate, and latency limits.
3. **Adapter layer**: one interface per database type (connect, introspect, check privileges, validate, run, run write) and one per LLM provider. Phase one ships the SQL adapter (Postgres, MySQL) and configurable LLM adapters (for example Claude, Grok). All customer-database connections pass through the egress guard.
4. **Storage**: Postgres with pgvector for users, roles and permissions, encrypted connections, versioned schema chunks, embeddings, the foreign key table (declared and inferred), glossary and verified queries, and audit logs; a local SQLite state store for SDK library mode.

Shared across all adapters: retrieval, the clarification loop, the glossary, the approval flow, budgets, and the audit log. Specific to each adapter: schema introspection, the privilege check, the query language the LLM generates, and the guard rules.

**Vector search choice**: a connection holds roughly as many entries as it has tables and wide-table columns, typically a few thousand. Exact similarity search filtered by connection ID is fast at this size and gives perfect recall, so phase one uses exact search and adds an approximate index only if a single connection grows large enough to need it. This also avoids the recall loss that approximate indexes suffer when combined with a filter.

**Suggested stack**

| Concern | Choice |
| --- | --- |
| Backend | FastAPI (Python) |
| Customer database access | SQLAlchemy |
| SQL parsing and validation | sqlglot |
| Join-path search | NetworkX over the foreign key graph |
| Vector store | pgvector (exact search per connection) |
| Keyword search | Postgres full-text search |
| Background jobs (hosted mode) | Redis plus Celery |
| Credential keys | A cloud key management service |
| Dashboard | React |
| Deployment (hosted mode) | Docker Compose, with separate networks for query workers and platform services |

## 6.1 Ingestion Pipeline

*Diagram: Ingestion scans a database once and stores resumable per-table chunks (ingestion pipeline, 8 stages). Diagram to be updated with the egress guard, privilege check, relationship inference, and cost-estimate steps.*

Ingestion runs once at connect time. Each table is checkpointed, so a crash at table 600 resumes from there, and later refreshes re-embed only tables whose structural hash changed. A refresh writes a new schema version and swaps it in atomically.

## 6.2 Query Pipeline

*Diagram: Every question passes four checks before it runs (query pipeline, 9 stages with retry loop). Diagram to be updated with the question rewriter, glossary retrieval, and the fan-out check.*

A question that is missing details goes back to the user as a clarifying question; a follow-up is rewritten into a standalone question first. Syntax and schema errors loop back to generation with the scrubbed database error attached, while logical warnings from the guard or the result checks return as an incomplete query with a specific clarifying question.

## 6.3 Write Approval Flow

*Diagram: A write runs only after preview and approval, and rolls back on a mismatch (write approval flow, 6 states).*

Writes never run on the select-only credential. Only an approved, freshly previewed write whose SQL matches the approved hash reaches the write credential, inside a transaction that rolls back if the affected rows differ from the preview. Each approval can execute at most once.

## 6.4 SQL Knowledge Tools for Smaller LLMs

Smaller or open models have weaker SQL knowledge in their weights, so the SQL generation agent is given tools to look things up and check its own work. They are first built as plain function tools inside the agent loop; they can be wrapped as an MCP server later so other clients can reuse them. This also improves accuracy for larger models, so the tools are on for every provider.

| Tool | What it does | Why it helps |
| --- | --- | --- |
| Validate | Runs the draft SQL through the sqlglot parser, the guard rules, and the database's explain command without executing it, and returns the exact (scrubbed) error. | Gives the model precise feedback to fix syntax and schema mistakes in its 2 to 3 retries. |
| Schema lookup | Returns one table's columns, types, and foreign keys, or the distinct values of a low-cardinality column such as status. Respects the caller's table permissions. | Keeps the prompt small and stops the model guessing filter values. Personal columns stay excluded. |
| Glossary lookup | Returns the tenant's definition of a business term. | Stops the model inventing definitions such as "active" or "revenue". |
| Dialect helper | Answers syntax questions from a curated cheat sheet per database, for example truncating a date to month in Postgres versus MySQL. | Removes dialect guesswork. |
| Pattern library | Stores verified example queries for window functions, running totals, top N per group, ranking, and multi-table aggregations, plus the tenant's own verified queries; the closest examples are retrieved as few-shot examples. | Good examples help smaller models more than long instructions. |

**How they plug in**

- The SQL generation agent can call all five tools while drafting.
- The validation and guard stage reuses the validate tool, and still enforces the read or write classification, the function allowlist, table permissions, and the fan-out check itself.
- The retrieval stage fills the pattern library and glossary lookups alongside table retrieval.
- Tool calls are capped per question so a weak model cannot loop, and every call is logged in the question trace for evals.

**Evals for this layer**

Run the same test set on a smaller model with the tools on and off, and compare execution accuracy. This shows how much the tools close the gap and which model sizes are usable.

## 7. Deployment Modes

- **Library mode (SDK)**: everything runs in-process with no Redis, Celery, or Docker. Ingestion runs in a background thread with progress callbacks, exports run in a background thread, and the vector store is embedded or the user's own Postgres. The egress guard is optional in library mode, since the developer controls the network.
- **Hosted mode (dashboard and API)**: a Docker Compose setup with containers for the API server, query workers, Redis, and Postgres with pgvector. Query workers sit on their own network with outbound access to customer databases through the egress guard and no route to the platform database. This mode is fully designed but is not deployed in the first release; the public demo uses the free-tier setup below.

## 7.1 Demo Deployment on Free Tiers

The demo shows hiring managers and prospective clients the real system working, at no hosting cost. It is essentially library mode wrapped in a small API, which keeps it honest: the same code the SDK ships is what the demo runs. Because every layer sits behind an adapter or a standard interface (HTTP, Postgres wire protocol, OpenAI-compatible LLM API), any choice below can be swapped later without code changes beyond configuration.

Free-tier terms change often. The facts below were checked in December 2026; re-check each one before building.

**Recommended setup**

| Layer | Recommended | Why |
| --- | --- | --- |
| Dashboard | Vercel, Hobby plan | Free and serves a static React build with a rewrite to the API. Limited to personal, non-commercial use, which fits a portfolio demo. |
| Backend (FastAPI plus the SDK) | Render free web service | No payment card, and it builds the existing Dockerfile from GitHub. 512 MB of memory and a tenth of a CPU. Sleeps after 15 minutes without traffic and wakes slowly; 750 free instance hours per month; may restart at any time; may suspend a service that sends a lot of outbound traffic, such as queries to an external database. |
| LLM | Groq free tier, serving open models | No credit card, OpenAI-compatible API, and very fast. Open models make the section 6.4 story concrete: smaller models plus knowledge tools. Rate limits are per minute and per day, so the demo caches answers and limits questions per visitor. |
| Platform and sample databases | Neon free plan (two projects) | Permanent free plan with pgvector, up to 100 projects at 1 GB of storage each, and compute that scales to zero after 5 minutes of inactivity. One project holds the platform data, the other the sample customer database. |
| MongoDB sample database (phase 5) | MongoDB Atlas free cluster | Free forever, 512 MB of storage, 100 operations per second; enough for a sample dataset. |
| Embeddings | A small open embedding model running inside the backend | No API cost, no rate limit, and no dependence on whether the LLM provider offers embeddings. |

**Alternatives compared**

| Layer | Option | Strengths | Weaknesses |
| --- | --- | --- | --- |
| Backend | Google Cloud Run | Scales to zero, starts in seconds, up to 2 GiB for this demo within the monthly free allowance. The first choice until 29 Dec 2026. | Needs a linked billing account with a payment card, which the owner doesn't have. |
| Backend | Hugging Face Space (Docker) | 2 vCPU and 16 GB RAM on free hardware; sleeps only after about 48 hours idle. | Hugging Face's docs now say creating a Docker or Gradio Space needs a paid plan for personal accounts; confirm before choosing. Disk is not persistent. |
| LLM | Grok API | Strong models, OpenAI-compatible, supports tool calling. | Pay per token with no permanent free tier. With the default zero invoiced-billing limit, requests stop when prepaid credits run out, which works as a hard spending cap. |
| LLM | Google Gemini free tier | Capable models with long context. | Free-tier request limits are low (single-digit to low double-digit requests per minute on some models), which is tight when one question takes several calls. |
| LLM | OpenRouter free models | Many models behind one key. | Availability and limits of free models vary. |
| Database | Render Postgres free | Simple if the backend is on Render. | Expires 30 days after creation; unsuitable for a demo that must stay up. |

**Secrets**: LLM keys and database credentials live only in the backend's secret store (Render's environment variables), never in the dashboard.

**What the free-tier setup changes from hosted mode**

- **No Redis or Celery**: background work (ingestion, exports) runs in-process, exactly as in library mode, with progress stored in the database so a restart does not lose it.
- **No network isolation**: a single backend service cannot separate query workers from the platform database, so demo mode only allows the bundled sample databases by default. Bring-your-own-database is behind a flag and runs through the egress guard. The public demo has the flag on (owner's decision, 29 Dec 2026): a visitor's credentials are stored encrypted until the visitor or the owner deletes the connection, and the owner reviews them weekly.
- **Cold starts**: the backend and the databases all scale to zero, so the first request after a quiet period is slow. The dashboard shows a "waking up" state, and embeddings for the sample databases are prebuilt so a wake-up does not trigger re-ingestion.
- **Spend and quota control**: on a free LLM tier, the limit is the provider's rate limit; on a paid one (such as Grok), usage comes from prepaid credits with no invoiced billing, so requests stop when credits run out instead of running up a bill. Either way, the backend enforces a per-visitor question limit and a global daily cap, caches answers to repeated sample questions, and shows a friendly message when a limit is hit. Render's free service runs one instance and has no card to charge.
- **Abuse control**: rate limiting by IP, no anonymous writes outside the sandbox database, and the full safety guard on every query.
- **Free-tier rules**: if the project gains a paying client, move off the Vercel Hobby plan, which forbids commercial use.

## 8. Evaluation and Benchmarking

Accuracy is the primary goal, so the eval set is built right after the notebook prototype, before the core pipeline.

- **Retrieval evals**: a labelled test set of questions with the correct tables; measure complete-set recall, meaning how often all of the tables a question needs appear in the retrieved set, plus per-table recall as a secondary signal.
- **SQL correctness evals**: execution accuracy, comparing the result set of the generated SQL with that of the known-correct SQL, rather than comparing SQL text. Comparison ignores row order unless the question asks for an order, and handles ties and floating-point rounding. To catch SQL that is wrong but happens to return the right rows, each test runs against several database states (test-suite accuracy).
- **Clarification evals**: measured in both directions. For deliberately incomplete questions, how often the system asks instead of guessing; for complete questions, how often it asks needlessly.
- **Glossary evals**: questions that depend on business definitions, checked with and without the glossary.
- **Safety evals**: a red-team set covering destructive statements, hidden writes in common table expressions, side-effect functions, multi-statement inputs, locking clauses, prompt injection through table comments and distinct values, SSRF connection URLs, and table-permission bypass attempts. The target is zero unapproved writes and zero guard bypasses.
- **Benchmark sets**: a custom test set built on a sample database first; public text-to-SQL benchmarks such as Spider and BIRD can be added later for comparison.

## 9. Success Metrics

The targets below are proposed starting points to adjust once the first evals run.

| Metric | Proposed target |
| --- | --- |
| Complete-set table recall at top 10 | 95% or higher |
| Execution accuracy (test-suite) on the custom test set | 85% or higher at first release |
| Unapproved writes executed | 0 |
| Guard bypasses in the safety eval set | 0 |
| Needless clarifying questions on complete questions | 10% or lower |
| Median time to answer a question | Under 10 seconds, to be confirmed after measurement |
| LLM calls per question (median) | To be measured, then capped |
| Time to first answer after connecting a 1000-table database | To be measured, then set |
| Share of failed queries recovered by automatic retry | To be measured, then set |

## 10. Roadmap

The work moves in gated phases. A phase starts only when the owner approves the previous one, so problems show up in a notebook, where they're cheap to fix, and not in production. The task-level plan, with acceptance checks for every task, is in `TRACKER.md`; the build details are in `docs/LLD.md`.

| Phase | What it delivers | Exit criteria |
| --- | --- | --- |
| 0. Foundations | Repo, tooling, CI, local Postgres and MySQL sample databases with select-only and write roles, a synthetic schema with 800+ tables, the LLM choice, and the eval and safety sets. | `make up && make test` is green on a clean clone; eval set reviewed by the owner. |
| 1. Notebook | Every risky idea proven on real databases with numbers: guard and select-only role, eval harness with test-suite accuracy, ingestion, retrieval at scale, join paths, rewriting, clarification, glossary, agent tools, fan-out check, writes, MySQL. | Metrics recorded against section 9 (gaps written down, not hidden), zero guard bypasses, cost and latency per question measured, phase report written. |
| 2. Open-source SDK | The proven code as a typed, tested Python package with a CLI, docs site and examples, released to PyPI. | A new user installs it, connects the sample database and gets a correct answer in under five minutes from the README. |
| 3. Full stack | FastAPI backend with multi-tenancy and row-level security, encrypted credentials, Celery workers with the executor on an isolated network, table permissions, approvals, budgets, and the React dashboard. Runs locally with Docker Compose. | End-to-end tests green, security review done, owner has used the app. |
| 4. Deploy and pitch | The free-tier demo from section 7.1 (demo mode: one service, sample databases only, spend caps), deploy pipeline, monitoring, and pitch materials. | Demo survives cold starts and load tests within the caps; owner is ready to share it. |
| 5. MongoDB | The adapter designed in section 11.1. | Starts when the owner decides. |

## 11. Open Items for Later Phases

- **Other databases**: a MongoDB adapter (designed in section 11.1) and a Neo4j adapter (graph query language).
- **Private-network databases**: needs a tunnel or an agent running inside the customer network.
- **Scheduled schema re-scans** using per-table structural hashes.
- **Row-level access control** inside a tenant.
- **Success metrics**: targets above to be confirmed after the first eval run.

## 11.1 MongoDB Adapter Design (Phase 5)

Built in December 2026. `docs/reports/phase-5.md` says what is done, what isn't and what was decided on the way.

MongoDB fits behind the same adapter interface (connect, introspect, check privileges, validate, run, run write), and the shared parts (question understanding, retrieval, glossary, clarification, approval flow, budgets, audit) stay unchanged. What changes is everything the SQL adapter gets for free from a fixed schema and from sqlglot.

**Why it is harder than SQL**

- There is no declared schema: fields vary between documents, and one field can hold different types.
- Data is nested: sub-documents and arrays replace many joins, and arrays multiply rows when unwound.
- Joins (`$lookup`) are possible but expensive without an index on the joined field.
- A missing or misspelled field does not raise an error; it silently matches nothing or returns null. The "failure-triggered refresh" signal from SQL mostly disappears.
- The query language is an aggregation pipeline (JSON), so there is no SQL parser to lean on; the guard is built in-house.

**Connection and privileges**

- Accepts standard and `mongodb+srv` connection strings. The egress guard resolves the SRV record and checks every resolved host, not just the seed name.
- Privilege check at connect time uses the connection status command with privileges shown. The question credential should hold only the built-in read role; anything that can write, drop, or run admin commands is flagged, as with SQL.
- Reads use a secondary read preference where the deployment has one, so questions do not load the primary.

**Schema inference (replaces introspection)**

- For each collection, take a random sample of documents (for example 500 to 1,000, configurable) and build a field map: every dotted path (`address.city`, `items[].sku`), its observed types, and how often it is present.
- Fields with mixed types are marked as polymorphic, and the generator is told which types to expect (for example dates stored as strings in some documents).
- If a collection has a JSON Schema validator, it is used as the authoritative schema and sampling only fills gaps.
- Indexes come from listing each collection's indexes; views and time-series collections are recorded as such.
- Low-cardinality values come from a bounded distinct query on fields that look categorical, with the same personal-data rules as SQL.
- One chunk per collection plus entries for important field paths, embedded and stored exactly like table chunks.
- Re-scan hashes are computed from the inferred field map, so a change in the shape of new documents triggers re-embedding.

**Relationships (replaces the foreign key graph)**

- Edges have two kinds. "Embedded" edges link a collection to its sub-documents and arrays and need no join. "Reference" edges are inferred: a field named like `user_id` or `userId`, holding ObjectIds or matching ids, whose sampled values are found in another collection's `_id`. DBRef fields are read directly.
- Each inferred reference stores a confidence score from the membership check, and the user can confirm or remove it, as with inferred SQL relationships.
- Join paths use the same shortest-path search, preferring embedded edges over references.

**Query generation**

- The model outputs a structured object (the target collection plus the pipeline stages, or a simple find with a filter, projection, sort, and limit), validated against a strict schema before anything else happens.
- The dialect helper gains a MongoDB section (date bucketing, array handling, `$lookup` forms), and the pattern library gains MongoDB examples: group-and-count, top N per group, running totals with window stages, unwinding arrays safely, and lookups with sub-pipelines.
- The schema lookup tool returns field paths, types, presence rates, and whether a path is inside an array.
- Before execution, every field path the pipeline references is checked against the inferred field map. Unknown paths go back to the model as an error, which restores the feedback loop that MongoDB itself does not give.

**Guard (replaces sqlglot)**

- The guard walks the pipeline recursively, including sub-pipelines inside `$lookup`, `$facet`, and `$unionWith`.
- **Allowed read stages**: an allowlist of stages that only read, such as match, project, add fields, unset, group, sort, limit, skip, unwind, lookup, facet, count, bucket, sort by count, window fields, replace root, and union with.
- **Blocked stages and operators**: `$out` and `$merge` (they write to collections), server-side JavaScript (`$where`, `$function`, `$accumulator`), and administrative or diagnostic stages (such as current operations and session listing).
- **Collection permissions**: every collection named anywhere in the pipeline, including in lookups and unions, must be one the caller may read.
- **Limits**: a final limit is always appended, the query runs with a server-side time limit, and disk use for large sorts is off by default.
- **Fan-out check**: an unwind on an array followed by a group that sums a parent-level field double counts, the MongoDB version of the SQL join fan-out. The guard detects this pattern from the field map (it knows which paths are arrays) and flags or regenerates the query.
- **Validate tool**: runs an explain on the pipeline without executing it, returns any error, and warns when a lookup would scan a whole collection because the joined field has no index.

**Results**

- Nested documents are flattened into columns for the table view (dotted names), with a JSON view available for each row.
- Result checks are the same as SQL: a sudden jump in document count after an unwind or lookup, and empty results where filters use values not seen in sampling.

**Writes**

- The model proposes a structured write: update many, delete many, or insert, with a filter and an update document. Free-form commands are not accepted.
- Preview runs a count and a sample with the same filter. Updates or deletes with an empty filter are blocked.
- Approval is bound to a hash of the canonical JSON of the write.
- Execution runs in a multi-document transaction, which needs a replica set or sharded cluster (Atlas clusters qualify). On a standalone server, writes are disabled. Inside the transaction, the `_id`s of matching documents are compared with the previewed set, and any difference aborts.

**Evals**

- A custom MongoDB test set on a sample dataset with nested documents, arrays, and references, since public natural-language-to-MongoDB benchmarks are less established than Spider or BIRD.
- Execution accuracy compares normalised result documents (sorted keys, consistent number and date types), ignoring order unless the question asks for it.
- Safety set: pipelines with `$out`, `$merge`, JavaScript, admin stages hidden inside nested sub-pipelines, and lookups into forbidden collections.

**Demo database**: a MongoDB Atlas free cluster holds the sample dataset. It does not support server-side JavaScript, but the guard blocks it anyway rather than relying on the host. Idle free clusters can be terminated under Atlas's terms, so the sample data is loaded by a script kept in the repository.

## 12. Design Decisions and Trade-offs

| Decision | Chosen | Alternative | Why |
| --- | --- | --- | --- |
| Where read-only is enforced | Database role with select-only grants, plus the syntax-tree guard | Session read-only flag and parser only | A session can switch its own flag off, and a parser can miss cases; privileges are the only real boundary. |
| Orchestration | Deterministic pipeline with one agent loop for SQL generation | Fully agentic multi-agent system | Fixed stages are easier to test, trace, and evaluate; the open-ended reasoning lives where it helps. |
| Vector search | Exact search per connection | Approximate index (HNSW) | A few thousand entries per connection is small; exact search is fast, perfectly accurate, and avoids filtered-index recall loss. |
| Join discovery | Shortest paths between retrieved tables | Expand all neighbours | Hub tables connect to everything; neighbour expansion floods the prompt. |
| Write verification | Compare affected row identifiers inside the transaction | Compare row count only | Data can change between preview and execution while the count stays the same. |
| Privacy wording | Named data-minimisation policy | "No row data goes to the LLM" | Distinct values and error text are row data; precise claims hold up, absolute ones do not. |
| Business meaning | Per-tenant glossary and verified queries | Rely on schema descriptions | Terms like "revenue" or "active customer" are not in the schema and are the most common source of wrong answers. |
| Write approval | Configurable self-confirmation or second-person approval | Self-approval only | Self-approval is a confirmation, not a control; teams need separation of duties. |
| Demo architecture | Library mode behind a small API on free tiers | Full hosted mode with Redis, Celery, and network isolation | Zero budget; the demo runs the same code the SDK ships, and hosted mode stays designed but undeployed until there is demand. |
| Demo spend control | Free LLM tier or prepaid credits, plus per-visitor and daily caps | Rely on usage staying low | A public demo can be abused; hard caps make the worst case a paused demo, not a bill. |
| Demo backend host | Render free web service (29 Dec 2026) | Google Cloud Run; Hugging Face Spaces; the API as a Vercel function | The owner has no payment card, which Cloud Run needs. Hugging Face Docker Spaces need a paid plan. A Vercel function would need changes to the API. The price is a slow wake-up and a 512 MB memory limit. |
| MongoDB query language | Generate aggregation pipelines directly, as validated JSON | Generate SQL and translate it to MongoDB | Direct pipelines can use nested documents, arrays, and window stages; translation from SQL loses them and adds a second source of errors. |
