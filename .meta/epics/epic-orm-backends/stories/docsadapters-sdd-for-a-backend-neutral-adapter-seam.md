---
type: story
id: st-orm-01
title: "docs(adapters): SDD for a backend-neutral adapter seam"
status: todo
priority: high
assignee: null
labels:
  - planned
  - area:adapters
  - area:docs
  - size:M
estimate: null
epic_ref:
  id: ep-orm-01
created_at: 2026-12-01T12:00:00Z
updated_at: 2026-12-01T12:00:00Z
---

## Summary

Read `BaseAdapter` and the modules around it, list exactly what is SQL-specific, and design the smallest seam that
lets a Tortoise or ODMantic adapter implement the admin's list, detail, create, update, delete, search, filter,
count, relation and concurrency behaviour without pretending to be SQLAlchemy.

## Questions the SDD must answer

- What the adapter contract is today, method by method, and which parts leak SQLAlchemy (`AsyncSessionLike`,
  `select`, `QuerysetScope`, cursors built from column values, `estimate_row_count`).
- How a backend declares its **capabilities** (keyset pagination, estimated count, relation filters, OCC, bulk
  insert) so views and docs can adapt.
- How **schema introspection** works for a non-SQLAlchemy model (field types, required, choices, relations), and
  whether it can reuse `core/schema` and `adapters/introspection.py`.
- How **filters and search** compile per backend (`build_clauses` is SQLAlchemy today).
- How **OCC** works on each backend (`version` compare-and-set in SQL; `find_one_and_update` in MongoDB).
- How the registry (`adapters/registry.py`) chooses an adapter and how a third party adds one.
- The cost: how many existing tests move, and whether this is a breaking change for anyone who subclasses
  `BaseAdapter` (semver applies since 1.0.0: it must not be).

## Files to Change

- **New:** `docs/specs/adapter-seam.md`

## Acceptance criteria

- [ ] The SDD lists every SQL-specific line of the adapter layer and the proposed capability flags.
- [ ] A change plan that keeps the public API and existing adapters behaving exactly the same.
- [ ] The owner has chosen the MongoDB scope.
