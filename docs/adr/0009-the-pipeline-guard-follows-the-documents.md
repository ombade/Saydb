# 0009: The pipeline guard follows the documents from stage to stage

Date: 29 December 2026. Status: accepted for phase 5, to confirm at GATE-5.

## Problem

In MongoDB a misspelled field is not an error. `{"$match": {"state": "paid"}}` on `orders`, whose field is `status`, returns nothing, and `{"$sum": "$items.quantity"}` over an array returns 0. Text compared with a date never matches. The model gets no feedback, and the user gets a wrong answer that looks right.

A list of the collection's fields isn't enough to notice this. After `$group`, `$project` or `$lookup` the documents have other fields.

## Decision

- The guard works out the shape of the documents after every stage: fields, types and arrays (`guard/mongo_shape.py`). Every path is checked against the shape at that point.
- It also refuses comparisons that can never match (text with a date or an ObjectId) and sums over arrays that weren't opened. The error says how to write it.
- Where the shape can't be known, such as inside an empty object or after `$mergeObjects`, any path is accepted. The guard doesn't refuse on a guess.
- The PRD lists the field check as a step before the guard. It is part of the guard, as the column check is in SQL, so nothing can skip it.
- The query is JSON text, `{"collection": ..., "pipeline": [...]}`, in the same `sql` field as SQL. Hashes, approvals, saved queries and the hosted executor then work without changes.
- Dates and ObjectIds use four forms of Extended JSON (`$date`, `$oid`, `$numberDecimal`, `$numberLong`). The guard and the adapter share one decoder. pymongo's own reads more forms, among them one for JavaScript.

## Consequences

- A field too rare to be in the sample of 1,000 documents is refused as unknown. A validator on the collection fixes that.
- Every new stage or operator needs a rule for the shape it gives.
- The PRD also mentions a simple find with a filter and a projection. There is one form only, the pipeline, which can do the same.
