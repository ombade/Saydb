# How a question is answered

`ask()` runs these steps. Each one is a span in the trace.

```mermaid
flowchart LR
    Q[question] --> R[rewrite]
    R --> S[retrieve]
    S --> C{complete?}
    C -- no --> CL[Clarification]
    C -- yes --> G[generate]
    G --> GU[guard]
    GU -- write --> WP[WriteProposal]
    GU -- read --> E[execute]
    E --> RC[result checks]
    RC --> A[Answer]
```

1. **Rewrite.** In a conversation, the follow-up "and how much did they pay?" becomes a full question using the last turns. Without history this step is skipped. It uses `llm.small_model` when one is set.
2. **Retrieve.** Finds the tables the question needs out of the whole schema. It searches the table descriptions two ways, by meaning (embeddings) and by words (BM25), and merges the two lists. Then it spreads scores along foreign keys and inferred links, so "customers in Japan" also brings in `address` and `city`, which sit between `customer` and `country`. Glossary terms and verified queries that match the question come along. The top 10 tables (`retrieval.top_k_tables`) are described to the model in full, up to `retrieval.max_context_tokens`; the rest are listed by name so the model can look them up.
3. **Completeness.** A question about the tables themselves, such as "how are customer and payment connected?", is answered here from the stored schema: `ask()` returns a `SchemaAnswer` and no query runs. For any other question, a short model call asks whether the question can be answered with what was found. If a term has two meanings, or the question leaves out something it needs, `ask()` returns a `Clarification` with options. Otherwise the assumptions it made ("2022 means the calendar year") are carried to the answer.
4. **Generate.** The model writes the SQL, or an aggregation pipeline on [MongoDB](../mongodb.md). It can call tools first: search for more tables, look up a table's columns and sampled values, look up a glossary term, find a known query pattern, ask how the dialect writes something, or try a query through the guard. It ends with a query, or with "can't be answered from this database", which becomes a `Refusal`.
5. **Guard.** The [guard](guard.md) checks the query and rewrites it. If it refuses, the reason goes back to the model, which tries again, up to `budget.max_generation_attempts`.
6. **Execute.** The guarded query runs on the read credential with a statement timeout and a row cap. If it fails because a table or column is missing, dbsay re-reads the schema of those tables once and tries again. Database errors are scrubbed before the model sees them.
7. **Result checks.** Look at the result without sending it anywhere:

    | Check | Blocking |
    | --- | --- |
    | far more rows than the largest table holds, after a join or aggregate | yes |
    | empty, and a filter value isn't among that column's known values ("Horor") | yes, with the known values as options |
    | cut at the row cap with no `ORDER BY` | no, a warning |
    | every aggregate is NULL | no, a warning |

    A blocking warning turns the answer into a `Clarification`. An empty result is otherwise an answer.

## Budgets

Each question has limits (`budget` in the settings): 8 model calls, 6 tool calls, 3 generation attempts, 60,000 tokens and 45 seconds by default. Going over raises `BudgetExceeded`. Nothing is half-answered.

## What the model sees

The question, the conversation, table and column names, descriptions, sampled values of columns that are not personal data, glossary terms, verified queries, and scrubbed error messages. Everything that came from the database is wrapped as untrusted data in the prompt.

It never sees result rows.

## Teaching it your terms

```python
from dbsay import GlossaryTerm, VerifiedQuery

db.save_term(GlossaryTerm(
    term="revenue",
    definition="Money customers paid, from payment.amount.",
    sql_hint="sum(payment.amount)",
))
db.save_verified_query(VerifiedQuery(
    id="top-categories",
    question="Which categories bring in the most money?",
    sql="SELECT c.name, sum(p.amount) ...",
))
```

A verified query has to pass the guard as a read before it is saved. `db.feedback(trace_id, correct=True)` records whether an answer was right, and `db.promote(trace_id)` turns a good answer into a verified query.
