# Security policy

dbsay runs model-written queries against people's databases, so security reports get priority over other work.

## Reporting

Report a vulnerability privately through GitHub: on the repository page, open the Security tab and choose "Report a vulnerability". Please don't open a public issue or pull request for it.

Include what you did, what happened, and the dbsay version (`python -c "import dbsay; print(dbsay.__version__)"`). If a query got past the guard, the query and the database type are the most useful parts.

You'll get an answer within 7 days. Once a fix is released, the advisory names you unless you'd rather it didn't.

## In scope

- A query that changes data, reads a table it shouldn't, or runs a blocked function, and gets past the guard.
- A write that runs without approval, runs twice, or changes rows the preview didn't show.
- Result rows, personal-data values or secrets reaching the model, logs, traces or error messages.
- A connection string that makes dbsay connect to a private or metadata address the egress settings don't allow.

## Out of scope

- A read role that was granted more than SELECT, with `allow_insecure_read_credentials` turned on.
- Wrong answers. Those are bugs; open an issue.
- Prompt injection that changes an answer's wording but gets nothing past the guard, the role or the approval.

## Supported versions

Only the latest release gets fixes until 1.0.
