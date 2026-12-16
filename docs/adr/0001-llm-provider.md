# 0001: Use Groq with gpt-oss-120b for development

Date: 16 December 2026. Status: accepted for development. Approved by the owner on 16 December 2026.

## Problem

Phase 1 needs a model that writes SQL, returns JSON and calls tools. It should cost nothing during development. The client speaks the OpenAI API, so the provider can be changed in configuration.

## What was measured

`python scripts/llm_smoke.py` on Groq, 16 December 2026. Each check ran three times at temperature 0. Times and tokens are medians; tokens include the prompt and any reasoning.

| Model | Plain SQL | JSON | Tool call |
| --- | --- | --- | --- |
| `openai/gpt-oss-120b` | 3/3, 0.57 s, 216 tokens | 3/3, 0.65 s, 276 tokens | 3/3, 0.46 s, 176 tokens |
| `openai/gpt-oss-20b` | 3/3, 0.42 s, 173 tokens | 3/3, 0.64 s, 440 tokens | 3/3, 0.40 s, 174 tokens |
| `qwen/qwen3.8-27b` | 3/3, 0.11 s, 60 tokens | 3/3, 0.64 s, 92 tokens | 3/3, 0.40 s, 313 tokens |

These checks show that the features work. They say nothing about SQL accuracy, which P1-08 and P1-16 measure. The other models on the account are for speech, moderation or 4,096-token contexts.

## Decision

- Main model: `openai/gpt-oss-120b`, the largest of the three.
- Small model for rewrite and completeness: `openai/gpt-oss-20b`. It is also the smaller model for the tools on/off comparison in P1-16.
- `qwen/qwen3.8-27b` is the fallback.

## Consequences

The response headers give 100 requests a day and 8,000 tokens a minute for each model. Groq's rate limit page also lists 10 requests a minute and 200,000 tokens a day.

- The P1-08 baseline makes one call for each of 60 questions, so it fits in a day if few calls are retried.
- The full pipeline may make up to 8 calls per question. In the worst case 60 questions need 480 calls, about five days on one model. P1-16 runs four such evals.
- P1-11 describes each table with one call. The 886 tables of the scale database would take about nine days on one model, unless several tables share a call or a paid plan is used.
- A question may use 60,000 tokens within 45 seconds (LLD section 5). At 8,000 tokens a minute the rate limit is reached long before that budget.
- The client in P1-02 has to honour `Retry-After` and cache every response.
