---
type: epic
id: ep-demo-01
title: "epic(demo): the hosted demo shows what the docs promise"
status: todo
priority: high
owner: null
labels:
  - planned
  - area:examples
  - area:docs
  - launch
milestone_ref: null
created_at: 2026-11-30T22:00:00Z
updated_at: 2026-11-30T22:00:00Z
---

## Overview

The README and `docs/demo.md` send visitors to the hosted demo (`https://hyper-admin-demo.onrender.com/admin/`, sign in as
`demo` / `demo`) and promise a permissions matrix and a conflict dialog ("two people save the same order"). On the
hosted demo neither can be tried.

Found on 2026-11-30 by signing in to the live demo as `demo` and reading `examples/erp` on `develop` @ `73aa6fec`:

- **The permissions matrix is empty.** `/admin/permissions-matrix/` loads but says "No groups yet. Create a group
  first". `examples/erp/seed.py` seeds users and ERP rows but never a `Group`, and the demo accounts hold no
  permission on the built-in auth models, so a visitor cannot create one.
- **The conflict dialog cannot be replayed.** No admin in `examples/` sets `enforce_occ=True` and no model has a
  `version` column, so every save is last-write-wins. `docs/demo.md` also says "the same order", but the ERP has no
  orders model (it has invoices and bills).
- **The first visit took 91 seconds** to answer on the free Render plan (measured with `curl` on 2026-11-30, cold).
  A visitor from a launch post will leave before that.

The docs screenshots (the Bookkeepers matrix, the conflict dialog) come from the e2e apps
(`tests/e2e/apps/permissions_matrix.py`, `tests/e2e/apps/occ_conflict.py`), which seed what the hosted demo lacks.

## Stories

| P | ID | Story |
|---|---|---|
| P1 | st-demo-01 | fix(examples): seed groups so the demo's permissions matrix has content |
| P1 | st-demo-02 | feat(examples): enforce optimistic concurrency on invoices so the conflict dialog can be replayed |
| P1 | st-demo-03 | ci: keep the hosted demo awake |
| P2 | st-demo-04 | feat(examples): let the demo accounts edit group grids (needs the owner's decision) |
| P2 | st-demo-05 | test(e2e): replay what `docs/demo.md` promises against the ERP example |
| P3 | st-demo-06 | feat(core): hide the optimistic-concurrency version field on detail pages |

## Order

st-demo-01 and st-demo-02 are independent and touch different files, so they can run in parallel. st-demo-03 is a
config and workflow change and ships as its own PR. st-demo-04 waits for the owner. st-demo-05 lands after 01 and 02
so it asserts the final seed.
