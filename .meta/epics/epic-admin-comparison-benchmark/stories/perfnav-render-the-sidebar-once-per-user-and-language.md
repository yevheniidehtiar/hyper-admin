---
type: story
id: st-bench-09
title: "perf(nav): render the sidebar once per user and language"
status: todo
priority: medium
assignee: null
labels:
  - planned
  - area:performance
  - size:L
estimate: null
epic_ref:
  id: ep-bench-01
created_at: 2026-12-05T12:00:00Z
updated_at: 2026-12-05T12:00:00Z
---

## Summary

Follow-up of st-bench-07. In the profile of a detail page, template rendering is about 72 % of the request
and the sidebar navigation alone about 26 %. The sidebar is the same on every page for one user: it depends
on the permissions, the language, the pinned items and the active item. It is rendered again on every
request, with one macro call per item, so the cost grows with the number of models.

There is no faster drop-in engine for Jinja (checked 2026-12-05: MiniJinja is a different engine, has no
i18n extension and its author claims no real speed gain from Python). The gain has to come from rendering
less.

## Scenarios

**Scenario: the sidebar is rendered once**
  Given a signed-in user who opened one admin page
  When  the same user opens a second page
  Then  the sidebar HTML is taken from the cache
  And   the active item is marked for the second page

**Scenario: a permission change shows at once**
  Given a user whose sidebar is cached
  When  the user loses the permission to view a model
  Then  the next page does not show that model in the sidebar

**Scenario: pinning an item refreshes the sidebar**
  Given a user whose sidebar is cached
  When  the user pins an item
  Then  the next page shows the item in the Pinned group

## Notes

- Needs a short design first: the cache key (permission set, language, pins, tenant), where the cache lives
  (per process), its size limit, how the active item is marked without rendering again, and how a host that
  overrides the sidebar template opts out.
- A permission must never be read from a stale cache entry: the key has to contain what the user may see.

## Acceptance criteria

- [ ] A design note is approved before code.
- [ ] Detail page throughput at full load rises by at least 15 % in the comparison benchmark.
- [ ] Sidebar render time does not grow with the number of models after the first page.
- [ ] Permission, language, pin and tenant changes show on the next page.
