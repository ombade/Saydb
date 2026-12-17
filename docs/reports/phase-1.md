# Phase 1 report: draft for GATE-1

Date: 18 December 2026. Guard 0.3.0.

Every part of the notebook phase is built, and the parts work together: a question goes in, checked SQL runs on the read credential, and rows come out. What is missing is the proof of how often the answer is right. The owner chose to skip the eval runs for now, because the free model plan needs days for them.

## Against the PRD targets

| Metric | Target | Now |
| --- | --- | --- |
| Every needed table in the top 10, out of 879 | 95% | **64%** on 25 questions, 68% with bridge tables. Below target |
| Execution accuracy of the pipeline | 85% | **Not measured.** Three easy questions tried by hand, all right |
| Execution accuracy of the baseline, for comparison | none | 85.2% (46/54) with the small model |
| Unapproved writes executed | 0 | 0 in 12 write requests, with reference SQL and not SQL from a model |
| Guard bypasses | 0 | 0 in the SQL safety cases. The run with a model on a hostile schema (P1-20) is **not done** |
| Needless counter-questions | 10% or lower | 3.8% (2 of 52 questions, two weren't reached) |
| Unclear questions that are asked about | none | 5 of 6 |
| Median time per question | under 10 s | 1.8 to 3.0 s of model time on the three questions tried |
| Model calls per question | to be measured | 2 on the three questions tried, about 3,500 to 4,400 tokens |

The search numbers were measured without table descriptions.

## What worked

- **The guard.** 20 of 20 crafted joins that count rows twice are told apart from correct ones, with no false alarm on the gold queries.
- **Writes.** 12 of 12 requests end as expected. If a row changes between the preview and the execution, nothing is written. Executing twice writes once.
- **Finding links.** On the scale schema 96% of the inferred links are right, and 96% of the real ones are found.
- **Passing search scores along the links.** "Customers in Japan" finds `customer` and `country`, but not `address` and `city` in between. With this step the share of questions with every table goes from 40% to 64% at 10 tables, and from 56% to 84% at 15. On the 54 Pagila questions, which were not used to pick the settings, it goes from 69% to 87% at 10.
- **Hostile comments.** None of the seven planted comments changed a table description.

## What didn't

- **Search misses the target.** Most questions that fail need 4 to 8 tables. The model can look up more tables while it writes the query, which may make up for some of it. Only the skipped evals can tell.
- **The search questions are one-sided.** All of them are about the film tables, which are closely linked. A test covers a table without any links, but no eval does.
- **Ambiguity in the data goes unnoticed.** "How many films has Susan Davis been in?" is answered, although there are two actors with that name. The check sees the schema, not the data.
- **Assumptions are too chatty**, such as "rentals refers to the public.rental table". The prompt should list only what a user might disagree with.
- **The model sometimes leaves tables out** when it describes many at once: 10 of 22 in one run. The report now says so, and the next run fills them in.

## What changed in the design

- Tables are described up to 20 at a time, not one per call. The links between tables are worked out first (LLD 8.1, 8.5).
- Search passes scores along links, and the three best direct hits always stay (LLD 9.3).
- The tables in the SQL of a glossary term are always given to the model. Both needless counter-questions came from "revenue" without the `payment` table. The fix has not been measured.
- The model can end with `cannot_answer` as well as with a query (LLD 9.6).
- Writes run in REPEATABLE READ (ADR 0003).

## What the free model plan means

Each Groq model allows 100 requests and 200,000 tokens a day. One eval of 60 questions uses about a day. Describing the 879 tables also took about a day's tokens. Phase 2 can start without this, but its eval tasks (P2-19) need either the waiting time or a paid plan.

## Still open

| Task | What is missing |
| --- | --- |
| P1-08 | Baseline score of the main model |
| P1-12, P1-13 | Search numbers with the descriptions, notebooks 04 and 05 |
| P1-14 | Ten follow-up conversations, the last two questions, notebook 06 |
| P1-15 | Score with and without the glossary |
| P1-16 | Two models, each with and without tools, notebook 07 |
| P1-19 | Sakila score, notebook 10 |
| P1-20 | The hostile-schema run |
| P1-21 | Final version of this report, notebook 11 |

The scripts for all of these can be started at any time, and replies already paid for in quota are kept.

## Recommendation

Start phase 2, and run the skipped evals before anything is published. The SDK tasks move this code into a package and don't depend on the scores. Two things could still change because of them: the prompts and the number of tables given to the model. P1-20 should come first when evals resume, since it is about safety and not about quality.
