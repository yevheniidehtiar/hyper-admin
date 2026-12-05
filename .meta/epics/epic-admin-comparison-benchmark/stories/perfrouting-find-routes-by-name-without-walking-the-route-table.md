---
type: story
id: st-bench-08
title: "perf(routing): find routes by name without walking the route table"
status: todo
priority: high
assignee: null
labels:
  - planned
  - area:performance
  - size:M
estimate: null
epic_ref:
  id: ep-bench-01
created_at: 2026-12-05T12:00:00Z
updated_at: 2026-12-05T12:00:00Z
---

## Summary

Follow-up of st-bench-07. Every `url_for` goes through Starlette, which walks all routes in order until one
matches the name. A page makes 19 to 32 such calls, and the cost grows with the number of models. Measured
on 2026-12-05 with 15 routes per model, microseconds per `url_for`:

| Models | Routes | Route in the middle | Last route |
|---:|---:|---:|---:|
| 5 | 76 | 21 | 38 |
| 50 | 751 | 200 | 379 |
| 300 | 4,501 | 1,174 | 2,202 |

With 300 models a page spends 30 to 60 ms only on finding routes. Both mount modes behave the same.

## Scenarios

**Scenario: a route is found in constant time**
  Given an admin with 300 registered models
  When  a template calls `url_for` for the last registered route
  Then  the URL equals the one Starlette returns
  And   the lookup does not walk the route table

**Scenario: an unknown name still fails the same way**
  Given a mounted admin
  When  `url_for` is called with a name no route has
  Then  `NoMatchFound` is raised

**Scenario: a route added later is found**
  Given a mounted admin whose route index is already built
  When  a route is added and `url_for` is called with its name
  Then  the URL of the new route is returned

## Notes

- Keep a name to routes index per router on HyperAdmin's side, and fall back to Starlette on any miss.
- Host routes and overridden templates must keep working.

## Acceptance criteria

- [ ] `url_for` takes the same time with 5 and with 300 models.
- [ ] Every registered route name resolves to the same URL as before, in both mount modes.
- [ ] A route added after startup is found, and an unknown name raises `NoMatchFound`.
