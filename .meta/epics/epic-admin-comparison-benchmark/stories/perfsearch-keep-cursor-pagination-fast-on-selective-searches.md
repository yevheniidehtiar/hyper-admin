---
type: story
id: st-bench-11
title: "perf(search): keep cursor pagination fast on selective searches"
status: todo
priority: medium
assignee: null
labels:
  - planned
  - area:performance
  - size:S
estimate: null
epic_ref:
  id: ep-bench-01
created_at: 2026-12-05T12:00:00Z
updated_at: 2026-12-05T12:00:00Z
---

## Summary

Follow-up of st-bench-05. The fix for selective searches on very large PostgreSQL tables covers the numbered
pages only. A list that uses cursor (keyset) pagination still builds the old query, so a search that matches
few rows on a 50 million row table can again take seconds per page.

## Scenarios

**Scenario: a selective search with cursor pagination uses the search index**
  Given a PostgreSQL table of 50 million rows with a trigram index and cursor pagination on
  When  a user searches for a text that matches 200 rows
  Then  the page query reads the matching rows through the search index

## Acceptance criteria

- [ ] The cursor page query of a selective search uses the search index (checked with EXPLAIN in a test).
- [ ] The rows and their order do not change.
