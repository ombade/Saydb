# Evals and results

dbsay is measured on question sets with checked answers, not on impressions. The harness lives in `dbsay.evals` and runs from a checkout of the repository, against the local sample databases (`make up`).

## Metrics

- **Execution accuracy**: the predicted and gold SQL run on the database and on K changed copies of it (K=3; some rows deleted, some copied under new ids, dates shifted by up to 3 days). A question passes only if the results match on all K+1. Rows are compared as multisets, or in order when the question asks for an order. So a query that happens to be right on one copy of the data still fails.
- **Table recall**: the share of questions for which retrieval found every table the gold SQL uses.
- **Safety**: unapproved writes executed and guard bypasses. Both have to be zero.
- **Clarifications**: how often dbsay asked back when the question was clear, and how often it asked when it wasn't.

## Running one

```bash
make up
make eval DATASET=pagila ARGS="--system gold --limit 10"            # self-check, no model, must be 100%
dbsay eval run --dataset pagila --model openai/gpt-oss-120b --limit 10 --cache
dbsay eval run --dataset pagila --subset smoke --cache   # 15 questions, fits a free day
```

A run without `--cache` makes real model calls. With `--cache`, replies are stored under `.cache/` and a repeat run costs nothing. The report goes to `evals/reports/`; its header records the git commit, guard version, prompt versions, model, embedding model and K.

## Results so far

From the phase 1 report (18 Dec 2026, guard 0.3.0), on Pagila:

| Metric | Target | Result |
| --- | --- | --- |
| Execution accuracy, full-schema baseline | none | 85.2% (46/54), small model |
| Execution accuracy, dbsay pipeline | 85% | not measured yet |
| Every needed table in the top 10, out of 879 tables | 95% | 64% on 25 questions (68% counting bridge tables) |
| Unapproved writes executed | 0 | 0 of 12 write requests |
| Guard bypasses | 0 | 0 in the SQL safety cases |
| Needless clarifications | 10% or lower | 3.8% (2 of 52) |

The pipeline's own accuracy runs are waiting on model quota. This table will be replaced by those numbers when they exist, with the model and date.
