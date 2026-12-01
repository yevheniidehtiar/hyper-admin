---
type: story
id: st-filter-03
title: "feat(ui): the filter builder (HTMX), with saved views"
status: todo
priority: medium
assignee: null
labels:
  - planned
  - area:filters
  - area:ui
  - size:L
estimate: null
epic_ref:
  id: ep-filter-01
created_at: 2026-12-01T12:00:00Z
updated_at: 2026-12-01T12:00:00Z
---

## Summary

The interface for building a tree: add a condition, add a group, switch AND/OR, remove, apply, with the result in
the URL so it can be shared, and savable as a per-user saved view like the existing sidebar filters.

## Scenarios

**Scenario: build a nested filter**
  Given the invoice list
  When  the user adds a condition, adds a group, switches it to OR and applies
  Then  the list shows the matching rows and the URL carries the tree

**Scenario: the builder is usable with the keyboard**
  Given the builder is open
  When  the user tabs through it and uses Enter and Escape
  Then  every control is reachable, labelled and announced, and focus returns to the trigger on close

**Scenario: a saved view keeps the tree**
  Given a built tree
  When  the user saves it as a view and opens it later
  Then  the same tree is applied

## Files to Change

- **New:** templates and a small script for the builder (`data-testid` rows in CLAUDE.md), no new JS dependency
- **Modified:** `filters/saved_views.py` (store the tree), docs `docs/guides/filters.md`, screenshots
- **Tests:** E2E for build, share and save; visual baselines for the builder in both themes
- **Depends on:** st-filter-02.

## Acceptance criteria

- [ ] The scenarios pass as E2E tests; WCAG 2.1 AA checks pass on the builder.
