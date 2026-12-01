---
type: story
id: st-orm-04
title: "docs(adapters): backend support matrix, guide and compatibility page"
status: todo
priority: low
assignee: null
labels:
  - planned
  - area:docs
  - area:adapters
  - size:S
estimate: null
epic_ref:
  id: ep-orm-01
created_at: 2026-12-01T12:00:00Z
updated_at: 2026-12-01T12:00:00Z
---

## Summary

A page that says, per backend (SQLAlchemy, SQLModel, Tortoise, ODMantic), which admin features work: list, search,
sort, filters, nested filters, keyset pagination, estimated totals, inline forms, relations, OCC, import, export,
uploads. Plus a short guide per backend, and an update to `docs/compatibility.md` and `docs/roadmap.md`
(remove "More ORM backends" from "not in 1.0" as each ships).

## Files to Change

- **New:** `docs/guides/orm-backends.md`; **Modified:** `docs/compatibility.md`, `docs/roadmap.md`, `README.md`,
  `zensical.toml`, the migration pages that say "SQLModel and SQLAlchemy only"
  (`docs/migration/from-flask-admin.md`, `docs/migration/from-django-admin.md`)
- **Depends on:** st-orm-02 and st-orm-03.

## Acceptance criteria

- [ ] Every cell in the matrix is backed by a test or marked "not supported".
- [ ] The migration pages no longer say "SQLModel and SQLAlchemy only".
