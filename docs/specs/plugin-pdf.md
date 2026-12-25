# SDD: hyperadmin-pdf plugin

| Field | Value |
|---|---|
| Author | Claude Code |
| Status | Draft |
| Issue | st-doc-04 (#1188) |
| Milestone | — |
| Created | 2026-12-25 |
| Last updated | 2026-12-25 |

---

## Problem

`pdf_stream_panel` shows a PDF that already exists on disk. Business apps build one from a record
(invoice, credit note, packing slip) and print several at once.

## Goals

- A host registers a document for a model: slug, label, filename function, renderer.
- Download and inline view on the detail page, under a per-document permission.
- One merged PDF for the selected list rows.

## Non-Goals

- Layout or templating of documents. The host's renderer produces the bytes.
- Background generation and storage of documents.

## BDD Scenarios

```
Scenario: download a document
  Given an "Invoice" document registered for a model
  When  a permitted user presses Download on a record
  Then  the browser receives a PDF with the filename the host chose

Scenario: bulk print
  Given three selected records
  When  the user runs the bulk action
  Then  one PDF holds the three documents in list order

Scenario: no permission
  Given a user without the document's permission
  When  they request its URL directly
  Then  the response is 403 and no button is shown
```

## Design

### Architecture

A detail panel whose handler returns a `StreamingResponse` already gives the inline viewer, the
Download button (`?download=1`), `get_queryset` scoping, object permissions and a 403 without the
panel's codename. Download and "no permission" therefore need no new routes.

Bulk print does not fit what exists:

- A bulk action's handler is called once per row and its return value is ignored.
- The plugin registry adds pages, nav entries, templates, static files and permissions. It cannot
  add a panel or an action to a host's model.

So the work splits into two pull requests, the core seam first:

1. **Core:** a collective bulk action (below).
2. **Plugin:** `plugins/hyperadmin-pdf`, built on panels and the collective action.

### Data Model Changes

No data model changes.

### API / Protocol Changes

Core:

```python
@action(label="Print", bulk=True, collective=True)
async def print_all(self, request, item_ids: list, *, params=None) -> Response: ...
```

The handler is called once with the ids that exist under the queryset scope and pass the object
check, in list order. It may return a file response. The toolbar submits such an action as a
normal form post, not over HTMX, so the browser receives the file.

Plugin, wired by the host on its own `ModelAdmin`, so no plugin-to-model seam is needed:

```python
invoice = PdfDocument(slug="invoice", label="Invoice", filename=..., render=...)

class InvoiceAdmin(ModelAdmin):
    options = AdminOptions(panels=[invoice.panel()])
    print_invoices = invoice.bulk_action()
```

`render` is `async (instance, session) -> bytes`, or a plain `(instance) -> bytes` that runs in
a worker thread. Merging uses `pypdf`, which works with any renderer.

### Configuration Changes

`max_bulk` on `PdfDocument` (default 100).

## Edge Cases & Error Handling

| Case | Handling |
|---|---|
| More rows selected than `max_bulk` | 400 naming the cap; nothing is rendered |
| Some rows hidden or forbidden | Left out; if none remain, 404 |
| Renderer raises | Logged; a 500 with no partial file |
| Response headers | `Cache-Control: private, no-store`, `X-Content-Type-Options: nosniff` |

The detail page asks a streaming panel for its headers and then for its bytes, so opening the tab
renders the document twice. This is acceptable until a renderer is slow enough to matter.

## Migration & Backward Compatibility

No migration required. `collective` defaults to `False`.

## Open Questions

- [ ] Optional renderer to ship as an extra: `fpdf2` (pure Python, layout in code),
      `weasyprint` (HTML and CSS, needs system libraries), or none.
- [ ] Is host wiring on the `ModelAdmin` enough, or should registering a document also attach the
      panel and action, which needs a new plugin registry seam?

## Decision Log

| Decision | Rationale | Alternatives considered |
|---|---|---|
| Reuse detail panels for view and download | Scoping and permissions already tested | Plugin routes that repeat those checks |
| Collective bulk action in core | Also useful for exports and batch jobs | A plugin list route with its own button |
