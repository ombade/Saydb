# 0011: A clicked value follows links only when there is one way

Date: 29 December 2026. Status: decided while building W-13. Open for the owner's review.

## Problem

ADR 0010 narrows only the charts that read the clicked table. Click "Action" in films per category and a chart that counts copies in stock doesn't move, although every copy is of a film and every film has a category. Following foreign keys fixes that, but the way isn't always unique: a payment has a store through its staff member and through its customer, and the two differ.

## Decision

- A chart that doesn't read the table is followed along the declared foreign keys, from the table it reads to the clicked one. If there is exactly one route, the filter is added as nested `IN (SELECT ...)`. If there is none, or more than one, the chart keeps its figures and says so.
- A foreign key straight to the table beats every longer route. It is what the row says about itself.
- A route may end by crossing a pairing table, one whose key is exactly its two foreign keys, such as `film_category`. Any other step from parent to child is left out, because "customers who ever rented an Action film" is a different question.
- `IN` and not `JOIN`: a join could repeat rows and change the sums.
- Tables the viewer may not read count when looking for a second route, and a route through one is never used. Otherwise hiding a table would turn two routes into one, and two people would see different figures for the same click.
- Date ranges don't follow links. A chart without a date of its own would get one from another table, and "in March" would mean something nobody chose.

Not chosen:

- Asking the person which route they mean. A click should answer at once, and a wrong pick is hard to notice later.
- Guessing links from column names. Only what the database declares is used.

## Consequences

- A film in two categories counts for both, as it does in a chart that joins the pairing table.
- Databases without declared foreign keys gain nothing. Pagila's `payment` declares its keys on six of its seven partitions and not on the parent; introspection reports them on the parent, so payments do follow a click on a category.
