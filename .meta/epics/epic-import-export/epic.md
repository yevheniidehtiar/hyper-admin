---
type: epic
id: ep-io-01
title: "epic(io): export a list and import rows from files"
status: todo
priority: high
owner: null
labels:
  - planned
  - area:views
  - area:adapters
milestone_ref: null
created_at: 2026-12-01T12:00:00Z
updated_at: 2026-12-01T12:00:00Z
---

## Overview

Starlette-Admin exports CSV, Excel, JSON and PDF and imports CSV, JSON and Excel with a dry run; FastAdmin exports
CSV and JSON. HyperAdmin has CSV and XLSX export only inside the `hyperadmin-reports` plugin (reports, not a model
list) and no import. Admin users ask for both on day one: "give me this list in Excel", "load this spreadsheet".

Found on 2026-12-01 in the README-level comparison with the awesome-fastapi admin list.

## Principles

- **Security first.** Export and import are new permissions (default off for everyone but superusers), they respect
  `get_queryset` row-level security and object permissions, they never include secret or hidden fields, and CSV and
  XLSX cells that start with `=`, `+`, `-` or `@` are neutralised against spreadsheet formula injection. The threat
  model page (`docs/security.md`) gets a row for each.
- **Big tables.** Export streams in keyset batches and never loads the table into memory; there is a row cap that
  the host can change. Import reads in batches, validates before writing, and has a size and row cap.
- **One writer.** CSV and XLSX writing is shared with the reports plugin so the two do not drift.

## Stories

| P | ID | Story |
|---|---|---|
| P1 | st-io-01 | feat(views): export the current list as CSV, XLSX or JSON |
| P1 | st-io-02 | feat(views): import rows from CSV, XLSX or JSON with a dry run |
| P2 | st-io-03 | refactor(reports): share the CSV and XLSX writers with core export |
