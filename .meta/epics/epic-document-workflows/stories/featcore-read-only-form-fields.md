---
type: story
id: st-doc-02
title: "feat(core): read-only form fields"
status: todo
priority: high
assignee: null
labels:
  - planned
  - area:core
  - area:views
  - area:templates
  - size:M
estimate: null
epic_ref:
  id: ep-doc-01
created_at: 2026-12-25T12:00:00Z
updated_at: 2026-12-25T12:00:00Z
---

## Summary

Show a field on the create or edit form without letting the user change it: an external order number, an imported
payload, a computed total. Today a field is either editable or missing from the form (`form_fields`).

Issue #40 is closed as done, but `AdminOptions` has no such option and the migration guide lists `readonly_fields`
as missing.

## Proposed solution

- `AdminOptions(readonly_fields=[...])`, also accepted by `InlineModelSpec`.
- A `ModelAdmin.get_readonly_fields(request, instance)` override for rules that depend on the record, such as
  "locked once sent".
- The server ignores submitted values for these fields. Hiding the input is not enough.

## Scenarios

**Scenario: the value is shown, not editable**
  Given `readonly_fields=["order_number"]`
  When  the user opens the edit form
  Then  the order number is shown as text with its label and there is no input for it

**Scenario: a crafted request cannot change it**
  Given the same admin
  When  a PUT request submits a new `order_number`
  Then  the stored value does not change

**Scenario: fields lock with the record's state**
  Given `get_readonly_fields` returns every field when the status is "sent"
  When  the user opens a sent record
  Then  no field is editable

## Acceptance criteria

- [ ] All scenarios pass, for parent forms and inline rows.
- [ ] A read-only field named in `list_editable` is refused at startup.
- [ ] Sensitive fields stay hidden even when listed as read-only.
- [ ] The migration guide maps Django's `readonly_fields` to the option.
