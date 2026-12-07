---
type: story
id: st-io-01
title: "feat(views): export the current list as CSV, XLSX or JSON"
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

An Export button on the list page downloads exactly what the list shows: the current search, filters and sort, the
columns of `list_display` (or an `export_fields` list), in the chosen format, streamed.

## Scenarios

**Scenario: export follows the current filters**
  Given a list filtered to status "paid" and searched for "acme"
  When  the user chooses Export as CSV
  Then  the file holds only the rows the list would show on every page, with the list's columns and sort

**Scenario: a user without the export permission cannot export**
  Given a user who may view invoices but has no `export` permission
  When  the user requests the export URL directly
  Then  the response is 403
  And   the list page shows no Export button

**Scenario: row-level security applies to the export**
  Given `get_queryset` limits a user to their own rows
  When  that user exports the list
  Then  the file holds only their rows

**Scenario: spreadsheet formulas are neutralised**
  Given a record whose name is `=HYPERLINK("http://example.test","x")`
  When  the list is exported as CSV or XLSX
  Then  the cell is written as text and does not start with a formula character

**Scenario: a huge table is capped and streamed**
  Given a table with more rows than `export_max_rows`
  When  the user exports it
  Then  the file stops at the cap with a visible note in the UI, and the server never holds the table in memory

## Files to Change

- **New:** `src/hyperadmin/views/dynamic/export_view.py` (route, permission check, streaming response)
- **New:** `src/hyperadmin/exports/` (writers for CSV, XLSX with `openpyxl` as an optional extra, JSON lines)
- **Modified:** `src/hyperadmin/adapters/` (an `iter_rows` keyset iterator on `BaseAdapter`; the list's own
  filtering is reused, not copied)
- **Modified:** `src/hyperadmin/permissions/` (new `export` action), `AdminOptions` (`export_fields`,
  `export_formats`, `export_max_rows`)
- **Modified:** `src/hyperadmin/templates/` list toolbar (button, `data-testid="export-menu"` and
  `export-{format}`; update the table in CLAUDE.md), docs `docs/guides/import-export.md`, `docs/security.md`,
  `tests/unit/public_api_snapshot.txt`
- **Tests:** unit for each scenario; E2E for the button and the download

## Acceptance criteria

- [ ] All scenarios above pass, in unit tests and one E2E.
- [ ] Export of 1 million rows streams with flat memory (measured and recorded in the PR).
- [ ] The threat model lists export under what the admin guarantees and what the host sets.
