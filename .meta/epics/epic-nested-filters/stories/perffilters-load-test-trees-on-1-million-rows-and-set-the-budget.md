---
type: story
id: st-filter-04
title: "perf(filters): load-test trees on 1 million rows and set the budget"
status: todo
priority: medium
assignee: null
labels:
  - planned
  - area:filters
  - area:loadtest
  - size:M
estimate: null
epic_ref:
  id: ep-filter-01
created_at: 2026-12-01T12:00:00Z
updated_at: 2026-12-01T12:00:00Z
---

## Summary

Measure filter trees on the 1.2-million-row app (PostgreSQL 17, with and without the trigram index) at the shapes
real users build, record p95 per shape, and write the budget into the SDD and into the load-test baselines so a
regression fails a check.

## Shapes to measure

- 1 condition on an indexed column (the baseline, equal to today's sidebar filter)
- 5 conditions, AND only, indexed columns
- 5 conditions with one OR group, indexed columns
- 20 conditions (the limit), indexed columns
- a tree with an unindexed column (expected to hit the timeout; verify the message and that the database stays up)
- a `contains` on a text column with and without `pg_trgm`

## Files to Change

- **Modified:** `examples/erp/loadtest/endpoints.py` and `scripts/loadtest_scale.py` (the tree shapes),
  `examples/erp/loadtest/baselines/` (this story creates the first baseline JSON the p95 gate needs; today it has
  none), `docs/guides/performance.md`
- **Depends on:** st-filter-02; the budget numbers come from the benchmark baseline in st-bench-04.

## Acceptance criteria

- [ ] p95 per shape is recorded in the docs with the machine, date and data size.
- [ ] A load test fails when a shape regresses beyond the budget.
