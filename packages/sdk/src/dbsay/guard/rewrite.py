"""Changes the guard makes to a query before it runs."""

from sqlglot import exp


def cap_rows(query: exp.Query, limit: int) -> exp.Query:
    """Return the query with at most `limit` rows. A smaller limit in the query is kept."""
    current = query.args.get("limit")
    if current is None:
        return query.limit(limit)
    count = current.expression if isinstance(current, exp.Limit) else None
    if isinstance(count, exp.Literal) and not count.is_string and count.name.isdigit():
        return query if int(count.name) <= limit else query.limit(limit)
    # FETCH FIRST ... WITH TIES, LIMIT ALL or an expression: keep its meaning and cap outside it.
    return exp.select("*").from_(query.subquery("q")).limit(limit)
