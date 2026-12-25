---
type: epic
id: ep-doc-01
title: "epic(core): documents with lines: atomic saves, read-only fields, computed columns, PDFs"
status: todo
priority: high
owner: null
labels:
  - planned
  - area:core
  - area:views
  - area:adapters
milestone_ref: null
created_at: 2026-12-25T12:00:00Z
updated_at: 2026-12-25T12:00:00Z
---

## Overview

Back-office apps are full of documents with lines: invoices, orders, stock receipts. Moving such an app from Django
admin to HyperAdmin hits four gaps. `docs/migration/from-django-admin.md` already lists the first three under
"No equivalent yet"; the fourth is a common need with only a viewer today.

## Stories

| P | ID | Story |
|---|---|---|
| P1 | st-doc-01 | feat(core): save a record and its inline rows in one transaction, with a hook before the commit |
| P1 | st-doc-02 | feat(core): read-only form fields |
| P2 | st-doc-03 | feat(core): computed columns in `list_display` |
| P2 | st-doc-04 | feat(plugin-pdf): build, download and bulk-print PDFs from records |

## Order

st-doc-01 reuses the transaction helper that comes with row import (st-io-02), so it lands after it. The others are
independent. st-doc-01 and st-doc-02 come first: documents with lines cannot be edited safely without them.

## Out of scope

- Row import: planned as st-io-02 in `epic-import-export`.
- Record history: see `epic-record-history`.
