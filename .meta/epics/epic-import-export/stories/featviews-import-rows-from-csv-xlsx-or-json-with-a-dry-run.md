---
type: story
id: st-io-02
title: "feat(views): import rows from CSV, XLSX or JSON with a dry run"
status: todo
priority: high
assignee: null
labels:
  - planned
  - area:views
  - area:security
  - size:L
estimate: null
epic_ref:
  id: ep-io-01
created_at: 2026-12-01T12:00:00Z
updated_at: 2026-12-01T12:00:00Z
---

## Summary

An Import page per model: upload a file, map its columns to fields, run a dry run that validates every row with the
same rules as the create form and reports each error with its row number, then confirm to write.

## Scenarios

**Scenario: a dry run writes nothing**
  Given a CSV with 100 rows, 3 of them invalid
  When  the user uploads it and chooses "Check only"
  Then  the page lists the 3 errors with row numbers and the database is unchanged

**Scenario: all-or-nothing import**
  Given the same file and the all-or-nothing option
  When  the user confirms the import
  Then  nothing is written and the errors are shown

**Scenario: valid rows are imported when partial import is chosen**
  Given the same file and the "skip invalid rows" option
  When  the user confirms
  Then  97 rows are created, the 3 invalid rows are listed, and an audit entry records who imported what

**Scenario: a user without the import permission cannot import**
  Given a user with no `import` permission
  When  the user opens the import URL
  Then  the response is 403

**Scenario: oversized files are refused**
  Given a file larger than `import_max_size` or with more rows than `import_max_rows`
  When  it is uploaded
  Then  the request is refused before any row is parsed

## Decisions for the owner

- **Foreign keys:** by primary key only (v1 of this feature), or also by a natural key such as `sku`.
- **Update by primary key** (upsert) in the same story or later. OCC `version` makes upsert safe; without it, update
  is last-write-wins and should stay off.

## Files to Change

- **New:** `src/hyperadmin/views/dynamic/import_view.py`, `src/hyperadmin/exports/readers.py`, templates for the
  upload, mapping and result pages (`data-testid` rows in CLAUDE.md)
- **Modified:** permissions (`import` action), `AdminOptions` (`import_fields`, `import_max_size`,
  `import_max_rows`), docs `docs/guides/import-export.md`, `docs/security.md`
- **Tests:** unit for each scenario, E2E for the happy path and the error report

## Acceptance criteria

- [ ] All scenarios above pass.
- [ ] Import uses the model's own form validation; no second validation path.
- [ ] Import of 100,000 rows completes in batches without holding the file in memory twice.
