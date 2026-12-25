---
type: story
id: st-fields-02
title: "feat(core): per-record read-only rules for inline rows"
status: todo
priority: medium
assignee: null
labels:
  - planned
  - area:core
  - size:M
estimate: null
epic_ref:
  id: ep-fields-01
created_at: 2026-12-26T09:00:00Z
updated_at: 2026-12-26T09:00:00Z
---

## Summary

`ModelAdmin.get_readonly_fields` locks fields of the parent record only. Inline rows can be locked only statically,
with `InlineModelSpec.readonly_fields`, so a sent invoice can still have its lines changed.

## Files to Change

- **Modified:** `src/hyperadmin/core/model.py` and `src/hyperadmin/views/dynamic/inline.py`: a hook that receives the
  parent record and returns the locked inline fields. Decide in the same change whether it also blocks adding and
  removing rows.

## Scenarios

**Scenario: the lines of a sent invoice cannot be changed**
  Given an inline rule that locks `quantity` when the parent invoice is sent
  When  a changed `quantity` is submitted for a sent invoice
  Then  the stored line keeps its value

## Acceptance criteria

- [ ] A record-dependent rule locks inline fields on render and on save
