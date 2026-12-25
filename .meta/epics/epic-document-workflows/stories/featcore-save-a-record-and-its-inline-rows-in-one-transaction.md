---
type: story
id: st-doc-01
title: "feat(core): save a record and its inline rows in one transaction, with a hook before the commit"
status: todo
priority: high
assignee: null
labels:
  - planned
  - area:core
  - area:adapters
  - area:views
  - size:L
estimate: null
epic_ref:
  id: ep-doc-01
created_at: 2026-12-25T12:00:00Z
updated_at: 2026-12-25T12:00:00Z
---

## Summary

The create and edit views save the parent through the adapter, which commits, and then save each inline row in a
transaction of its own. Two problems follow:

- A failure part way leaves a parent without some of its lines.
- No hook sees the complete document. `after_save` and the plugin hook `on_after_create` run before the inline rows
  exist, so a total or a stock entry that depends on the lines cannot be written there, and nothing can veto the save.

## Evidence

On `develop` @ `02ddfd57`: `views/dynamic/create.py` awaits `adapter.create()`, fires `on_after_create`, then calls
`_save_inline_rows()`. `save_inline_rows()` in both adapters calls `create` / `update` / `delete` per row, and each
one commits.

## Proposed solution

- Wrap the parent and its inline rows in one transaction, reusing the `single_transaction` helper from st-io-02.
- Add an async `ModelAdmin.before_commit(request, session, instance, *, created)`. It runs after every inline row is
  flushed and before the commit, on the same session. Raising a validation error rolls everything back and shows the
  message on the form.
- Run `after_save`, the `on_after_*` hooks and realtime events only once the commit has succeeded.

## Scenarios

**Scenario: a failing line saves nothing**
  Given a new invoice with two lines, the second of which the database refuses
  When  the user saves the form
  Then  neither the invoice nor any line is stored
  And   the form shows the error with the submitted values

**Scenario: the hook sees the complete document**
  Given an invoice admin whose `before_commit` sums the lines into `total`
  When  the user changes one line, adds another and saves
  Then  the stored total equals the sum of the stored lines

**Scenario: the hook refuses the save**
  Given a `before_commit` that raises a validation error
  When  the user saves the form
  Then  nothing is stored and the message is shown on the form

**Scenario: no event for a rolled-back save**
  Given realtime notifications are on
  When  a save is rolled back
  Then  no event is published

## Alternatives considered

- SQLAlchemy session events in the host app: they fire per flush, cannot see the request, and do not help while each
  row commits separately.
- A custom page per document: works, but loses the generated form.

## Acceptance criteria

- [ ] All scenarios pass for the SQLModel and SQLAlchemy adapters, on create and on edit.
- [ ] Works with `engine` and with `session_factory`.
- [ ] A custom adapter without transaction support keeps today's behaviour.
- [ ] The migration guide and the hooks page describe `before_commit`.
