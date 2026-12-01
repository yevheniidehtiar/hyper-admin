---
type: story
id: st-bench-03
title: "feat(bench): one admin app per contender"
status: todo
priority: high
assignee: null
labels:
  - planned
  - area:loadtest
  - size:L
estimate: null
epic_ref:
  id: ep-bench-01
created_at: 2026-12-01T12:00:00Z
updated_at: 2026-12-01T12:00:00Z
---

## Summary

For each contender, a small FastAPI (or Starlette) app that mounts that tool's admin over the shared models with the
documented production configuration: login enabled, the same columns in the list, the same searchable column, the
same filters where the tool has them, and the page size from the method document.

## Scenarios

**Scenario: every contender shows the same list**
  Given the shared database is seeded
  When  the first list page of the main model is requested from each contender
  Then  each shows the same rows in the same order for the same sort column
  And   the same total or an estimate clearly marked as one

**Scenario: a missing feature is recorded, not hidden**
  Given a contender has no substring search or no date filter
  When  its app is built
  Then  the function is listed as "not supported" with a link to the tool's docs in the contender's config file

## Files to Change

- **New:** `benchmarks/admin-comparison/apps/hyperadmin_app.py`, `sqladmin_app.py`, `starlette_admin_app.py`,
  `fastadmin_app.py`, `amis_admin_app.py` (and `django_app/`, `flask_admin_app.py` if st-bench-01 adds them)
- **New:** `benchmarks/admin-comparison/apps/CONFIG.md` (every non-default setting and why, with the doc link)
- **New:** one pinned requirements file per contender

## Notes

- Each app's author-recommended production settings are used. Where a tool documents a slow default and a fast
  option (a count estimate, a disabled total, an index), the fast option is used and listed.
- Open a courtesy issue or PR on each contender's repo with its `apps/*.py` and the results (see the epic).

## Acceptance criteria

- [ ] Each contender starts, signs in, lists, searches, edits and saves on the seeded database.
- [ ] `CONFIG.md` lists every deviation from defaults, per contender.
