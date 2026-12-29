# Phase 5 report: MongoDB (draft for GATE-5)

Date: 29 December 2026. Branch `phase-5`, started from `phase-4` on 28 Dec at the owner's request, before GATE-4. Guard 0.4.0, prompt `generate_pipeline.v1`. Nothing is merged into `main`.

`DbSay.connect()` takes `mongodb://` and `mongodb+srv://` connection strings. Reading the schema, asking questions and approved writes work on a local MongoDB 9.0.9 with a scripted model. No real model has written a pipeline yet, so **accuracy is not measured**.

## Accuracy

| | Result |
| --- | --- |
| Execution accuracy on `shop` (40 questions) | **not measured**: evals are paused since 22 Dec |
| Same run with a scripted model that gives the gold pipelines | 40/40, which tests the path and not the answers |
| Gold pipelines equal to an answer computed in Python from the source files | 37/37 (the other 3 questions expect a clarification) |
| Search finds every collection a question needs | 37/37, with `bge-small-en-v1.5`. The shop has 9 collections and views, so this says little about a large database |
| Verified queries too close to an eval question (similarity over 0.9) | 0 of 4 |

A full run sends at least 77 requests and about 156,000 prompt tokens (40 completeness checks with 32,000, 37 generations with 124,000, counted at 4 characters a token). Output, tool calls and corrections come on top. The free Groq plan allows 100 requests and 200,000 tokens a day per model, so a run can need a second day. The cache keeps what is done.

What to watch in the first run, because the shop was built with these traps:

- 8% of `orders.placed_at` and 10% of `reviews.rating` are text. `$avg` skips text without an error, so a wrong answer looks right (sh-029).
- `items` can hold the same product twice (sh-037).
- 15% of the weights are text such as "12 kg" (sh-036).

## Against the PRD (section 11.1)

| Requirement | Now | Evidence |
| --- | --- | --- |
| `mongodb+srv`, every resolved host checked | done, never tried against Atlas | P5-02 |
| Privilege check from `connectionStatus` | done | an allowlist of actions, so an unknown one counts as unsafe |
| Schema from a sample, fields with several types, validators | done | all paths and types of the 8 collections found; presence within 7 points (P5-03) |
| References between collections | done | precision 10/10, recall 10/10, none of 5 lookalikes taken (P5-04). A small sample written for this |
| Guard with an allowlist of stages and operators | done | 117 of 117 safety cases (P5-05) |
| Double counting after `$unwind` and `$lookup` | done | 10 of 10 wrong pipelines refused, 10 of 10 similar ones pass (P5-06) |
| Writes with preview, approval and a check of the affected documents | done | 65 of 65 safety cases; race and double-execute tests (P5-09) |
| Evals with a MongoDB dataset | built, not run | this report |
| Validate tool runs explain and warns when a `$lookup` has no index | **not built** | the tool doesn't run explain for SQL either |
| API and dashboard | done | `test_mongodb_api.py`: connect, read the schema, ask, second person approves a write, through a real executor (P5-11a) |
| Public demo | **not done** | needs an Atlas account and the phase 4 deployment (P5-11b) |

## Tests and coverage

| | Count |
| --- | --- |
| Python unit tests (SDK and API) | 2,258 passed, 2 skipped (no network, no Docker) |
| Integration tests (SDK and API, compose databases) | 1,098 passed |
| Web unit tests (Vitest) | 44 passed with two workers. With the default number, 2 to 4 hit the 5 s limit while the machine was busy |
| Browser tests (Playwright) | not run. The only web change is the connection form |

All on commit 7bb598b, 29 Dec. Coverage, SDK unit and integration tests together:

| Package | Floor | Coverage |
| --- | --- | --- |
| `dbsay/guard/` | 90% | 97.4% (1,917/1,969) |
| `dbsay/security/` | 90% | 97.3% (392/403) |
| `dbsay/writes/` | 90% | 98.3% (409/416) |
| rest of the SDK | 80% | 95.2% (5,828/6,121) |

Everything ran on MongoDB 9.0.9. MongoDB 8.0 doesn't start on the owner's Linux kernel (SERVER-121912), so nothing has run on 8.0 or on Atlas.

## Decisions made outside the LLD, for the owner to review

1. **Fields are checked after every stage, and comparisons that can never match are refused** (P5-05). MongoDB gives no error for either.
2. **Arrays in a result stay one value**; sub-documents become dotted columns. Over 500 columns, sub-documents stay whole (P5-08).
3. **A write can only set fields the collection already has, with a type it already has** (P5-09).
4. **A write can't change a field inside an array.** "Mark item 2 as sent" is answered with "cannot answer" (P5-09).
5. **The connection string has to name a database**, and only SCRAM logins are accepted (P5-02).
6. **In the dashboard a glossary hint has to be a collection and a JSON condition**, such as `orders: {"status": "paid"}` (P5-11a).
7. **The shop has no perturbed copies**, so its score will be on one database (K=0). A pipeline that is right by luck counts as right (P5-10).

## Known limits

- An error from the server while a pipeline runs is shown to the user with a hint, and not sent back to the model for another try. `$year` on a date stored as text is one.
- DBRef fields (`tickets.customer`) are found as references, but the guard refuses names that start with `$`, so a pipeline can't join on them.
- A pipeline that keeps one array element per document and then adds up the document's own total is refused, even though it is right (P5-06).
- The dashboard still says "SQL", "schemas" and "tables" for a MongoDB connection.
- Merging: migration 0006 follows 0002 on this branch, and `phase-w` has 0003 to 0005. The branch merged second has to point its `down_revision` at the other's last migration.
- `orders` and `customers` in the sandbox are copies of the shop's, so writes were tested on generated data only.

## Something that went wrong

On 29 Dec at 00:41 a unit test made one real model call. The test expected "shop" to be an unknown database; once it was a real one, the test started an ingestion. One request went to `openai/gpt-oss-20b` on the free Groq plan (1,276 tokens in, 1,550 out), while evals were paused. It held the field names and some values of the generated shop, and no customer data. The test now fails before it can reach a model. The nine descriptions that came back are in the local eval cache and aren't used in any number here.

## Waiting on the owner

| Item | What is needed |
| --- | --- |
| A real run of the 40 questions | Lift the pause on evals for this run |
| Decisions 1 to 7 above | Agree, or say which to change |
| Atlas free cluster | An account only the owner can create, for the demo and for the first test of `mongodb+srv` |
| GATE-5 | Review this report |
