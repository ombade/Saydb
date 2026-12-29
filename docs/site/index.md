# dbsay

dbsay answers questions about your own database in plain English. You ask "How many films are in each category?" and get back the query it ran, the rows, and a short explanation of how it read the question.

It is built so that a wrong answer is easy to spot and a harmful query can't run:

- It connects with a select-only role, and checks that the role really is select-only before it starts.
- Every query is parsed and checked by a guard before it reaches the database. What runs is the guard's rewrite, not the model's text.
- Result rows never go to the model. The model sees the schema, short descriptions and scrubbed error messages.
- Columns that look like personal data are never sampled.
- Writes are off unless you give a second, write-capable connection string, and then each one is previewed and needs an explicit approval.

dbsay supports PostgreSQL, MySQL and, from the release after 0.1.0, [MongoDB](mongodb.md). It works with any model with an OpenAI-compatible chat API.

```python
from dbsay import DbSay

with DbSay.connect() as db:
    db.ingest()
    answer = db.ask("How many films are in each category?")
    print(answer.sql)
```

Start with the [quickstart](quickstart.md). The [security model](security.md) says what dbsay protects against and what it doesn't.

Status: 0.1.0 is an alpha. The accuracy of the full pipeline has not been measured yet, so check the SQL before you rely on an answer. Licence: Apache-2.0.
