---
type: story
id: st-fields-01
title: "fix(views): a locked row offers no list cell editor"
status: todo
priority: medium
assignee: null
labels:
  - planned
  - area:views
  - size:S
estimate: null
epic_ref:
  id: ep-fields-01
created_at: 2026-12-26T09:00:00Z
updated_at: 2026-12-26T09:00:00Z
---

## Summary

When `ModelAdmin.get_readonly_fields` locks a `list_editable` field for one record, the list still offers the cell
editor on that row. The server then answers 403, so the user learns about the lock only by trying.

## Files to Change

- **Modified:** `src/hyperadmin/views/dynamic/list_view.py` and the list cell template: render a locked cell as text.

## Scenarios

**Scenario: a locked cell is plain text**
  Given `status` is `list_editable` and `get_readonly_fields` locks it for sent invoices
  When  the list page shows a sent invoice and a draft one
  Then  only the draft row offers an editor for `status`

## Acceptance criteria

- [ ] A locked cell renders as text
