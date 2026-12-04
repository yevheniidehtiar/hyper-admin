---
type: story
id: st-bench-05
title: "perf(search): keep substring search fast on very large tables"
status: todo
priority: high
assignee: null
labels:
  - planned
  - area:performance
  - size:M
estimate: null
epic_ref:
  id: ep-bench-01
created_at: 2026-12-04T12:00:00Z
updated_at: 2026-12-04T12:00:00Z
---

## Summary

Finding of the comparison benchmark (2026-12-04). On a 50-million-row table a substring search takes about 15 s
(median) and 20 s (p95) with 20 users. At 10 million rows the same search takes 56 ms (p95). Every other tool
measured has the same problem, so a fix would be a real difference.

## Cause (measured on PostgreSQL 17)

The count query uses the `pg_trgm` index (52 ms). The page query does not:
`SELECT ... WHERE name ILIKE '%345678%' ORDER BY id LIMIT 25` is planned as a walk of the primary key with a filter
(6 s for one request alone). The planner estimates 4,999 matching rows (the default selectivity of `ILIKE`); the real
number is 200. With that estimate, reading the table in `id` order until 25 rows match looks cheaper than the index.

Selecting the matching ids first and sorting them after takes 11 ms on the same data:
`WITH m AS MATERIALIZED (SELECT id FROM product WHERE name ILIKE '%345678%') SELECT id FROM m ORDER BY id LIMIT 25`.

## Scenarios

**Scenario: a selective search on a very large table uses the search index**
  Given a PostgreSQL table with 50 million rows and a trigram index on the searched column
  When  the list is searched for a term that matches a few hundred rows
  Then  the page query is served by the trigram index
  And   the response takes less than 500 ms

**Scenario: a search that matches most rows still answers from the sort order**
  Given the same table
  When  the list is searched for a term that matches more than half of the rows
  Then  the first page is not slower than it is in 1.0.0

**Scenario: the search returns the same rows as before**
  Given a list with search, filters and a sort
  When  the list is searched
  Then  the rows and their order are the same as in 1.0.0

## Notes

- The second scenario matters: a rewrite that always materialises the matches is slow for a broad term. Decide by
  the count that is already known (the count query runs first), or by a row limit inside the inner query.
- PostgreSQL only at first; check what MySQL and SQLite do before changing their path.
- Verify with `benchmarks/admin-comparison/run.py --rows 50000000 --keep-seed --functions search`.

## Acceptance criteria

- [ ] The three scenarios pass (the first as a load-test check, not a unit test).
- [ ] `docs/comparison.md` and the performance guide are updated with the new figure.
