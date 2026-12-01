---
type: story
id: st-demo-01
title: "fix(examples): seed groups so the demo's permissions matrix has content"
status: todo
priority: high
assignee: null
labels:
  - planned
  - bug
  - area:examples
  - launch
  - size:S
estimate: null
epic_ref:
  id: ep-demo-01
created_at: 2026-11-30T22:00:00Z
updated_at: 2026-11-30T22:00:00Z
---

## Summary

On the hosted demo, `/admin/permissions-matrix/` shows "No groups yet. Create a group first". The page is in the sidebar
and in `docs/demo.md` as a feature, but a visitor sees an empty page and cannot fix it: the demo accounts hold no
permission on the built-in auth models (`seed_demo_user` skips them on purpose), so they cannot create a group.

## Evidence

- Live demo, signed in as `demo`, 2026-11-30: the matrix page answers 200 and renders "No groups yet".
- `examples/erp/seed.py` imports `Group`, `GroupPermission` and `UserGroup` (for `AUTH_MODELS`) but creates none.
- `docs/assets/screenshots/permission-matrix.png` shows a "Bookkeepers" grid; it comes from
  `tests/e2e/apps/permissions_matrix.py`, not from the ERP example.

## Files to Change

- **Modified:** `examples/erp/seed.py` (an idempotent `seed_groups()` that runs after the permissions sync: a few ERP groups, each holding a believable subset of the synced permissions)
- **Modified:** `examples/erp/main.py` (call it next to `seed_demo_user`)
- **New:** `tests/unit/test_erp_seed_groups.py`

Open choice for the implementer: seed the groups in every mode or only with `HYPERADMIN_DEMO=1`. The matrix is
empty for anyone who runs the ERP example locally too, so every mode is the proposal.

## Scenarios

**Scenario: the matrix lists the seeded groups**
  Given the ERP example has started with a fresh database
  When  a signed-in user opens `/admin/permissions-matrix/`
  Then  the group picker lists the seeded groups
  And   the grid for the first group has at least one granted cell

**Scenario: seeding twice does not duplicate groups**
  Given the groups have been seeded
  When  the app restarts against the same database
  Then  each group exists exactly once

## Acceptance criteria

- [ ] The matrix shows at least three groups with different grants on a fresh database
- [ ] `seed_groups()` is idempotent
- [ ] The demo accounts' own permissions are unchanged
- [ ] Unit tests cover both scenarios; patch coverage is 100%
