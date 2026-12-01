---
type: story
id: st-demo-05
title: "test(e2e): replay what `docs/demo.md` promises against the ERP example"
status: todo
priority: medium
assignee: null
labels:
  - planned
  - area:examples
  - area:e2e
  - launch
  - size:M
estimate: null
epic_ref:
  id: ep-demo-01
created_at: 2026-11-30T22:00:00Z
updated_at: 2026-11-30T22:00:00Z
---

## Summary

The demo drifted from its docs without any check failing: the e2e apps that make the screenshots seed data the ERP
example does not. Add e2e tests that run the real ERP example with `HYPERADMIN_DEMO=1` and replay each scene
`docs/demo.md` lists, so the demo and the page cannot drift apart again.

## Evidence

- `docs/demo.md` lists scenes (presence, live lists, conflict dialog, permissions matrix, read-only user); the
  conflict dialog and the matrix could not be shown on the hosted demo (see the epic).
- `tests/e2e/apps/occ_conflict.py` and `tests/e2e/apps/permissions_matrix.py` test the features on purpose-built apps,
  not on `examples.erp.main`.

## Files to Change

- **New:** `tests/e2e/test_demo_scenes.py` (starts `examples.erp.main:app` in demo mode, signs in as `demo` and `demo2`)
- **Modified:** `tests/e2e/conftest.py` only if a fixture for the ERP app is missing

Runs after st-demo-01 and st-demo-02 so the scenes it checks exist. Follow the e2e selector convention in
`CLAUDE.md` (role, label, text, then `data-testid`).

## Scenarios

**Scenario: the demo matrix lists groups**
  Given the ERP example runs in demo mode
  When  `demo` opens the permissions matrix
  Then  the group picker is not empty

**Scenario: two demo accounts get a conflict on one invoice**
  Given `demo` and `demo2` have the same invoice open for editing
  When  both save a different change to the same field, one after the other
  Then  the second account sees the conflict dialog

**Scenario: the read-only demo account has no Create or Delete buttons**
  Given the ERP example runs in demo mode
  When  `demo_ro` opens the invoice list
  Then  there is no Create link and no row delete button

## Acceptance criteria

- [ ] One Playwright test per scenario, with `# Given / # When / # Then` comments
- [ ] The tests fail on `develop` @ `73aa6fec` for the first two scenarios and pass after st-demo-01 and st-demo-02
- [ ] The tests run in the normal e2e job without extra ports or services
