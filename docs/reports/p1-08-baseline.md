# P1-08: the full-schema baseline

Date: 17 December 2026. Dataset: Pagila, 60 questions, K=3, variant seed 20221216. Guard 0.3.0, prompt `baseline.v1`.

The baseline puts all 26 tables and views of Pagila, with keys and comments, into one prompt and takes the first answer. It has no retrieval, glossary, second try or way to ask back.

| Metric | `openai/gpt-oss-20b` |
| --- | --- |
| Execution accuracy, base and 3 variants | 85.2% (46/54) |
| Accuracy on the base data only | 85.2% (46/54) |
| Clarification recall | 0% (0/6) |
| False-ask rate | 0% (0/54) |
| Model calls per question | 1 |
| Tokens per question, median | 1,276 in, 264 out |
| Latency per question, median and p90 | 0.79 s, 1.47 s |

`openai/gpt-oss-120b`, the main model, has no full score yet. Its free limit of 100 requests a day ran out after 18 questions, of which 16 were right.

## What went wrong

| Question | Cause |
| --- | --- |
| pg-045, pg-046, pg-048, pg-049 | Needs a definition the schema doesn't hold: "active", "top film", "churned". The glossary is meant for this. |
| pg-019 | Right films, but with `film_id` as an extra column. The comparison is strict about that. |
| pg-023 | Looked for 'Aladdin Calendar'. Titles are stored in capitals. |
| pg-040 | Started the seven-day average on 1 July, so the first six days miss their earlier rentals. |
| pg-042 | Put a window function inside an aggregate, which Postgres refuses. A second try with the error would probably fix it. |
| pg-051 to pg-056 | Answered a question that can't be answered without asking back. |

## What it means

- Pagila is small enough to fit in a prompt, so this number is high. On Pagila the pipeline can gain from the glossary, from asking back and from a second try, but hardly from retrieval. Retrieval has to prove itself on the 886 tables of the scale database.
- No question passed on the base data and failed on a variant. The variants did catch the four wrong queries written to test them.

Run it again with `make eval ARGS="--system proto.baseline:full_schema --model openai/gpt-oss-20b --cache"`.
