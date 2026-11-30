---
type: story
id: st-demo-06
title: "feat(core): hide the optimistic-concurrency version field on detail pages"
status: todo
priority: low
assignee: null
labels:
  - planned
  - area:views
  - area:core
  - size:S
estimate: null
epic_ref:
  id: ep-demo-01
created_at: 2026-11-30T23:30:00Z
updated_at: 2026-11-30T23:30:00Z
---

## Summary

A model that enforces optimistic concurrency (`enforce_occ=True`) has a `version` column. The edit form already keeps it
out of the visible fields (it renders a hidden `__version` input) and the create form has no version input, but the
**detail page shows it** as a bare "Version 1" row. It is a concurrency counter, not business data, and it changes on
every save, so on the hosted demo's invoices it reads as noise.

## Evidence

- Found by the review of the demo-showcase PR (#1166): `GET /admin/invoice/1` on `examples.erp.main` lists "Version" among
  the detail fields, after "Date due".
- `AdminOptions` has no option to leave fields out of the detail view, so the example could not hide it without a core
  change (the fix agent skipped it for that reason).
- The detail page also shows other raw columns (`Id`, `Customer Id`); the version row is the only one that is purely
  internal.

## Files to Change

- **Modified:** `src/hyperadmin/core/options.py` (an option to exclude fields from the detail view, or hide the model's
  resolved version field by default)
- **Modified:** the detail view and its template that lists the fields
- **New:** unit tests for the option and for the default
- **Modified:** `docs/` page that lists `AdminOptions`

Open choice: hide the version field by default whenever `enforce_occ` is on (probably right: nobody wants it on the
page), or add an opt-in exclude option and set it in `examples/erp`. Decide in the implementation PR.

## Scenarios

**Scenario: the detail page of an OCC model does not list the version**
  Given a model with `enforce_occ=True` and a `version` column
  When  a user opens a record's detail page
  Then  the page lists the record's data fields
  And   it has no "Version" row

**Scenario: the conflict dialog still works**
  Given the same model
  When  two users save the same record one after the other
  Then  the second user sees the conflict dialog

## Acceptance criteria

- [ ] The detail page has no version row for an OCC model
- [ ] The edit form, the conflict dialog and the version bump are unchanged
- [ ] Unit tests cover the choice made; patch coverage is 100%
