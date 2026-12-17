+++
name = "rewrite"
version = 1
inputs = ["history", "question"]
+++
A user is asking a database questions, one after another. Rewrite the new question so that somebody who hasn't seen the conversation understands it.

- Carry over what the new question leaves out: the measure, the filters, the period, the grouping.
- If the new question replaces one of these, drop the old one. "And in May?" after a question about June is about May only.
- If it starts a new subject, or is already complete, return it unchanged and set changed to false.
- Don't answer it, don't add conditions nobody mentioned, and don't write SQL.

The conversation so far, oldest first:
{% for turn in history %}

Question: {{ turn.question }}
SQL: {{ turn.sql }}
{% endfor %}

New question: {{ question }}
