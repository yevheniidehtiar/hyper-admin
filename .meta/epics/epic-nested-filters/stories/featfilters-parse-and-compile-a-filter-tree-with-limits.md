---
type: story
id: st-filter-02
title: "feat(filters): parse and compile a filter tree with limits"
status: todo
priority: high
assignee: null
labels:
  - planned
  - area:filters
  - area:adapters
  - size:L
estimate: null
epic_ref:
  id: ep-filter-01
created_at: 2026-12-01T12:00:00Z
updated_at: 2026-12-01T12:00:00Z
---

## Summary

The server side of the builder: a parser that turns the encoded tree into a validated structure, a compiler that
produces a SQLAlchemy clause through `build_clauses`, and the limits and cost guard from the SDD. No UI yet.

## Scenarios

**Scenario: a nested tree filters correctly**
  Given invoices with various statuses and totals
  When  the list is requested with the tree `status = paid AND (customer = Acme OR total > 10000)`
  Then  only matching rows are returned, with the right total

**Scenario: a tree over the depth limit is refused**
  Given the maximum depth is 3
  When  a request carries a tree nested 4 deep
  Then  the response is 400 with a message naming the limit, and no query runs

**Scenario: an unknown field or operator is refused**
  Given a tree that references a field not in the list's visible fields
  When  the list is requested
  Then  the response is 400 and no query runs

**Scenario: a slow query is cancelled**
  Given a PostgreSQL table of 1 million rows and a tree with no usable index
  When  the query exceeds the statement timeout
  Then  it is cancelled and the list shows a message suggesting narrower filters, not a 500

**Scenario: row-level security cannot be widened**
  Given `get_queryset` limits a user to their own rows
  When  that user sends a tree with an OR that matches other users' rows
  Then  only the user's own rows are returned

## Files to Change

- **New:** `src/hyperadmin/filters/tree.py` (parse, validate, limits), tests under `tests/unit/filters/`
- **Modified:** `src/hyperadmin/adapters/filtering.py` (compile a tree), the list view (read the parameter), docs
- **Depends on:** st-filter-01.

## Acceptance criteria

- [ ] All scenarios pass on SQLite and PostgreSQL.
- [ ] Fuzz-style tests with random trees never produce a 500 or a query outside the whitelist.
