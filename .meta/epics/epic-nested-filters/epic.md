---
type: epic
id: ep-filter-01
title: "epic(filters): a nested AND/OR filter builder that cannot take the database down"
status: todo
priority: medium
owner: null
labels:
  - planned
  - area:filters
  - area:adapters
  - area:perf
milestone_ref: null
created_at: 2026-12-01T12:00:00Z
updated_at: 2026-12-01T12:00:00Z
---

## Overview

Starlette-Admin has a nested AND/OR filter builder. HyperAdmin has a filter sidebar (date range, choice, boolean,
relation, "mine only"), saved views and shareable URLs, all combined with AND. Users who need "status is paid AND
(customer is Acme OR total over 10,000)" have no way to say it.

The risk is the point of this epic: a free-form filter tree on a table of 1 million rows lets an admin user build a
query that scans the table, or a tree deep enough to hurt the parser. The builder ships only with limits and a
performance budget, measured on the 1.2-million-row app, or it does not ship.

Found on 2026-12-01; the owner asked that performance be considered up front.

## Principles

- **Whitelist, not free text.** Only fields the admin shows, only operators valid for the field type, values bound as
  parameters. Nothing a user types reaches SQL as text.
- **Hard limits** (configurable, with defaults decided in the SDD): maximum depth, maximum number of conditions,
  maximum length of the encoded tree in the URL.
- **Cost guard.** A statement timeout on filtered list queries where the dialect supports one, no unanchored
  `LIKE '%x%'` on a large table unless a trigram index is declared, and the existing estimated count instead of
  `COUNT(*)` when a tree is active on a big table.
- **Budget from measurement.** The p95 for a tree of N conditions on indexed columns is set from the benchmark
  baseline (ep-bench-01), and a load test fails when it regresses.

## Stories

| P | ID | Story |
|---|---|---|
| P1 | st-filter-01 | docs(filters): SDD for the filter tree, its limits and its cost guard |
| P1 | st-filter-02 | feat(filters): parse and compile a filter tree with limits |
| P2 | st-filter-03 | feat(ui): the filter builder (HTMX), with saved views |
| P2 | st-filter-04 | perf(filters): load-test trees on 1 million rows and set the budget |
