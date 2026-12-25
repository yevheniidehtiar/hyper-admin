---
type: story
id: st-doc-04
title: "feat(plugin-pdf): build, download and bulk-print PDFs from records"
status: todo
priority: medium
assignee: null
labels:
  - planned
  - area:views
  - plugin
  - size:L
estimate: null
epic_ref:
  id: ep-doc-01
created_at: 2026-12-25T12:00:00Z
updated_at: 2026-12-25T12:00:00Z
---

## Summary

`pdf_stream_panel` shows a PDF that already exists on disk. Business apps need to build one from a record: an
invoice, a credit note, a packing slip. A first-party `hyperadmin-pdf` plugin, next to `hyperadmin-reports`, gives
every host the routes, permissions and buttons, and leaves the layout to the host.

## Proposed solution

- The host registers a document for a model: a slug, a label, a filename function and a renderer
  `(instance, session) -> bytes`. The core plugin does not force a PDF library; it ships one optional renderer.
- The plugin adds a download button on the detail page, a panel that shows the document inline (reusing the existing
  PDF panel), and a bulk action that merges the selected records into one file.
- Each document has its own permission codename and respects `get_queryset` and object permissions.

## Scenarios

**Scenario: download a document**
  Given an "Invoice" document registered for a model
  When  a permitted user presses Download on a record
  Then  the browser receives a PDF with the filename the host chose

**Scenario: bulk print**
  Given three selected records
  When  the user runs the bulk action
  Then  one PDF holds the three documents in list order

**Scenario: no permission**
  Given a user without the document's permission
  When  they request its URL directly
  Then  the response is 403 and no button is shown

## Decision for the owner

- Which optional renderer to ship: `fpdf2` (pure Python, layout in code) or `weasyprint` (HTML and CSS templates,
  system libraries needed).

## Acceptance criteria

- [ ] All scenarios pass.
- [ ] A blocking renderer runs in a worker thread, not on the event loop.
- [ ] Bulk printing has a record cap the host can change.
- [ ] Responses are sent with `no-store` and `nosniff`, like the PDF panel.
