---
type: story
id: st-bench-07
title: "perf(forms): find the cost per request of detail, edit and create"
status: todo
priority: medium
assignee: null
labels:
  - planned
  - area:performance
  - size:M
estimate: null
epic_ref:
  id: ep-bench-01
created_at: 2026-12-04T12:00:00Z
updated_at: 2026-12-04T12:00:00Z
---

## Summary

Finding of the comparison benchmark (2026-12-03), full load, 1 million rows, one worker. HyperAdmin completes fewer
form actions per second than the other FastAPI tools:

| Function | HyperAdmin | SQLAdmin | Starlette-Admin | FastAdmin |
|---|---:|---:|---:|---:|
| Create | 162 | 413 | 237 | 460 |
| Edit and save | 140 | 177 | 208 | 246 |
| Detail page | 393 | 482 | 448 | 549 |

The app process is at its CPU limit (about 112 %) and the database is nearly idle, so the time is spent in
HyperAdmin's own Python work per request. Nothing is known yet about where.

## Scenarios

**Scenario: the profile names the cost**
  Given the benchmark app under full load on the create function
  When  the app is profiled
  Then  a report lists the functions that take most of the CPU time per request

## Notes

- First step is the profile only (for example `py-spy record` on the benchmark app). File the fixes as their own
  stories once the cause is known; candidates to check are form building, template rendering, permission checks,
  CSRF and session work, and hooks.
- Verify with `benchmarks/admin-comparison/run.py --wait 0,0 --tools hyperadmin --functions detail,edit_save,create`.

## Acceptance criteria

- [ ] A profile of create, edit and detail is attached to the story.
- [ ] Follow-up stories exist for each cause that costs more than 10 % of a request.
