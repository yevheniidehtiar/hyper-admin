---
type: story
id: st-bench-01
title: "docs(bench): write the method and the page list"
status: todo
priority: high
assignee: null
labels:
  - planned
  - area:docs
  - area:loadtest
  - size:S
estimate: null
epic_ref:
  id: ep-bench-01
created_at: 2026-12-01T12:00:00Z
updated_at: 2026-12-01T12:00:00Z
---

## Summary

Fix the rules before any code: which contenders, which pages and functions, which numbers, which machine, and what
counts as a fair configuration. Everything after this story follows from it, and the published table links to it.

## Decisions to record

- **Contenders.** SQLAlchemy lane: SQLAdmin, Starlette-Admin, FastAdmin, HyperAdmin (FastAPI Amis Admin is excluded by the owner's decision of 2026-12-01). Open: add
  **Django admin** and **Flask-Admin** as baselines (the tools most users migrate from). Second lane: FastAPI Admin
  and Piccolo Admin on the same table definitions in their own ORM.
- **Functions measured**, the same list for every tool that can do it: sign in; list first page; list deep page
  (offset 500,000 or the tool's equivalent); sort by an indexed column; sort by an unindexed column; search a
  substring of a text column; filter by a foreign key; filter by a date range; detail page; edit and save; create;
  delete. A tool that cannot do one (no filter UI, no search) gets "not supported", not a blank.
- **Numbers per function:** requests per second, median, p95 and p99, error rate, and for the whole run peak CPU and
  resident memory of the app process and of the database.
- **Load shape:** 20 concurrent users, ramp-up 10 s, 60 s per function, two repeats and the second counts (the
  convention in `scripts/loadtest_scale.py`), one uvicorn worker, SQLAlchemy default pool.
- **Page size** 25 everywhere (the tool's default if it has no 25, written down).
- **Authentication:** every tool runs with its login on, because an admin without login is not a comparable
  deployment; the cost of the session check is part of the number.
- **Honesty rules:** pinned versions, published configuration, raw JSON next to the table, errors shown, a review
  window for each maintainer, and a "last run" date so a stale table is visible.

## Files to Change

- **New:** `docs/specs/admin-comparison-benchmark.md` (the method, from `docs/specs/TEMPLATE.md`)

## Acceptance criteria

- [ ] The contender list, the function list and the load shape are written down and the owner has approved the
      baseline question (Django admin, Flask-Admin).
- [ ] Every number in the final table can be traced to a function and a rule in this document.
