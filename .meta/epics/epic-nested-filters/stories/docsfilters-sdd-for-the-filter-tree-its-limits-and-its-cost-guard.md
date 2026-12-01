---
type: story
id: st-filter-01
title: "docs(filters): SDD for the filter tree, its limits and its cost guard"
status: todo
priority: high
assignee: null
labels:
  - planned
  - area:filters
  - area:docs
  - size:M
estimate: null
epic_ref:
  id: ep-filter-01
created_at: 2026-12-01T12:00:00Z
updated_at: 2026-12-01T12:00:00Z
---

## Summary

A design document (`docs/specs/nested-filters.md`) that settles, before code: the tree shape (groups of AND/OR with
optional NOT, leaves of field, operator, value), how it is encoded in the URL and in a saved view, how it is
validated, how it compiles on top of `hyperadmin.adapters.filtering.build_clause(s)`, and the cost guard.

## Questions the SDD must answer

- **Encoding.** A compact JSON in one query parameter, or flattened parameters. Which survives copy-paste and
  proxies, and what is the length cap.
- **Operators per field type**, and which ones are refused on large tables without an index.
- **Limits.** Default maximum depth (suggest 3), conditions (suggest 20), URL length. Where they are configured.
- **Cost guard.** `SET LOCAL statement_timeout` on PostgreSQL, the equivalent where it exists, a clear message when a
  query is cancelled; behaviour on SQLite (no timeout: a lower row cap on trees?).
- **Interaction** with the existing sidebar filters, search, sort, keyset pagination (does a tree force offset?),
  estimated totals and saved views.
- **Permissions.** A tree can only reference fields the user may see; `get_queryset` is ANDed outside the tree, so a
  tree cannot widen what a user may read.

## Acceptance criteria

- [ ] The SDD is approved by the owner and lists the limits' defaults with a reason for each.
- [ ] The performance budget method is written down (measured, not guessed) and points to ep-bench-01.
