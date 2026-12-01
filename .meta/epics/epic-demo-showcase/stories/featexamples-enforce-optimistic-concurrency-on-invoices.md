---
type: story
id: st-demo-02
title: "feat(examples): enforce optimistic concurrency on invoices so the conflict dialog can be replayed"
status: todo
priority: high
assignee: null
labels:
  - planned
  - area:examples
  - area:docs
  - launch
  - size:M
estimate: null
epic_ref:
  id: ep-demo-01
created_at: 2026-11-30T22:00:00Z
updated_at: 2026-11-30T22:00:00Z
---

## Summary

`docs/demo.md` and the README show the conflict dialog ("This record was changed by someone else") and say "two people
save the same order". On the hosted demo it never appears: no admin under `examples/` sets `enforce_occ=True` and no
model has a `version` column, so two saves of the same record are last-write-wins. The demo already has two writable
accounts, `demo` and `demo2`, so a visitor with two browsers could replay it once OCC is on.

## Evidence

- `grep -rn "enforce_occ\|version:" examples/` finds nothing; `AdminOptions.enforce_occ` defaults to `False`
  (`src/hyperadmin/core/options.py`), and `resolve_version_field` returns `None` when it is off.
- `examples/erp/sales/models.py` `Invoice` has no version column; `examples/erp/sales/admin.py` `InvoiceAdmin` does not
  set `enforce_occ`.
- The ERP has invoices and bills, no orders: the docs wording "the same order" matches nothing in the demo.
- The screenshot comes from `tests/e2e/apps/occ_conflict.py`.

## Files to Change

- **Modified:** `examples/erp/sales/models.py` (a `version: int` column with a default on `Invoice`)
- **Modified:** `examples/erp/sales/admin.py` (`enforce_occ=True` on the invoice options)
- **Modified:** `docs/demo.md` ("the same order" becomes "the same invoice", and say which two accounts to sign in with)
- **Check:** `examples/erp/loadtest/` and the bulk seeder plan for `erp`, which insert invoices; the new column must not break them or the load-test numbers
- **Check:** e2e and screenshot baselines that render an invoice (refresh them in the same PR if they change)

The demo database is throwaway SQLite created on start, so no migration is needed there. Anyone running the ERP
example against a persistent Postgres database needs the column added; say so in `examples/erp/README.md`.

## Scenarios

**Scenario: the second save of a stale invoice shows the conflict dialog**
  Given invoice 1 is open in an edit form for `demo` and for `demo2`
  When  `demo` saves a change and then `demo2` saves a different change to the same field
  Then  `demo2` sees the conflict dialog with both values side by side
  And   the invoice keeps `demo`'s value until `demo2` resolves the dialog

**Scenario: a save of an up-to-date invoice goes through**
  Given invoice 1 is open for `demo` and nobody else has saved it
  When  `demo` saves a change
  Then  the save succeeds and the version increases by one

## Acceptance criteria

- [ ] Both scenarios pass as unit and e2e tests (`# Given / # When / # Then` comments in the e2e)
- [ ] `docs/demo.md` names the accounts and the invoice, and matches what the demo does
- [ ] Load-test seeding and the loadtest card still work; baselines refreshed if they changed
- [ ] Patch coverage is 100%
