# 0010: Dashboards, and filters that go into each chart's query

Date: 28 December 2026. Status: decided. The owner chose the scope and the behaviour by interview; the filter design came while building W-07.

## Problem

The PRD left generated dashboards for later. The owner wants them before the launch, with a date range and with clicks that narrow the other charts. A chart's SQL is an aggregate, such as revenue per month. Once the rows are summed, a filter placed around the query has nothing left to filter: `revenue` has no store in it.

## Decision

- Dashboards move into scope (PRD section 4). A dashboard stores each chart's SQL and settings, never rows.
- A filter names a base column. The API adds the condition inside the chart's statement, next to the table that has the column, on the parsed syntax tree. Then the guard checks the whole statement again.
- The API works out from the SQL which charts can be narrowed and what a click means. The model isn't asked, because a wrong answer would show wrong figures without an error.
- A chart that can't be narrowed keeps its figures and says so.
- Queries run with the viewer's table permissions, so a shared dashboard can show one person a chart and another a refusal.

Not chosen:

- Placeholders such as `{{date_from}}` written by the model. It forgets them, and text substitution is what the guard exists to avoid.
- Wrapping each table in a filtered subquery. It is simpler to write, but hides the keys the double-counting check needs.
- Reaching a table the chart doesn't read by following foreign keys. A payment has a store through its staff member and through its customer, and the two differ. Choosing one silently would be a guess; this can come later as a question to the person. (ADR 0011 allows it where there is only one way.)
- One table per chart. Charts are always read and saved together, and one document makes autosave and undo a single write.

## Consequences

- Two charts of the same dashboard can cover different data after a click. The label on the ones that weren't narrowed has to stay easy to see.
- Removing a member deletes the dashboards they shared. Others keep one by copying it.
