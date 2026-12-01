---
type: story
id: st-demo-04
title: "feat(examples): let the demo accounts edit group grids (needs the owner's decision)"
status: todo
priority: medium
assignee: null
labels:
  - planned
  - needs-owner-decision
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

Seeding groups (st-demo-01) lets a visitor look at the permissions matrix. To replay its own conflict (a save from a
stale grid answers 409 and shows the conflict banner) a visitor must be able to save, which needs the
`change_groups_permissions` codename. `seed_demo_user` withholds every permission on the built-in auth models on
purpose: "visitors cannot change users, groups, permissions or passwords".

**Do not start this before the owner decides.** The public demo is open to anyone with the credentials on the login page.

## Options

1. **Look only (default).** The matrix is browsable, saves are refused. Nothing to build; update `docs/demo.md` to say
   the matrix is read-only on the hosted demo.
2. **Grant `change_groups_permissions` to `demo` and `demo2` only.** A visitor can edit the seeded groups' grids and
   replay the 409 conflict with two browsers. The demo accounts' own access comes from direct `UserPermission` rows,
   not from groups, so editing a group cannot lock a visitor out or escalate them. The database resets nightly.
   Check before choosing this that the matrix save cannot change group membership or user permissions, only grants on
   the seeded groups.

## Files to Change (option 2)

- **Modified:** `examples/erp/seed.py` (`seed_demo_user` grants the one codename to the two writable accounts)
- **New or modified:** a unit test that `demo_ro` still cannot save and that user permissions are unchanged

## Scenarios (option 2)

**Scenario: a stale grid save shows the conflict banner**
  Given the Bookkeepers grid is open for `demo` and for `demo2`
  When  `demo` saves a change and then `demo2` saves from the stale grid
  Then  `demo2` sees the conflict banner and nothing is written

**Scenario: the read-only account cannot save**
  Given `demo_ro` has the matrix open
  When  `demo_ro` tries to save a change
  Then  the save is refused with a 403

## Acceptance criteria

- [ ] The owner has chosen option 1 or 2 on this story
- [ ] Both scenarios pass if option 2 is chosen
