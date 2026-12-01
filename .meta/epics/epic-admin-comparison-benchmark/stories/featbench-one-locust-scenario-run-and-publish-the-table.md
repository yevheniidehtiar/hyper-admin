---
type: story
id: st-bench-04
title: "feat(bench): one Locust scenario for all, run and publish the table"
status: todo
priority: high
assignee: null
labels:
  - planned
  - area:loadtest
  - area:docs
  - launch
  - size:L
estimate: null
epic_ref:
  id: ep-bench-01
created_at: 2026-12-01T12:00:00Z
updated_at: 2026-12-01T12:00:00Z
---

## Summary

A single Locust file that exercises the function list against any contender through a small per-tool map of URLs,
form fields and CSRF handling, run on an idle machine, and the result published as a table and as raw JSON.

## Scenarios

**Scenario: the same scenario runs against every contender**
  Given a contender's app is running on the seeded database
  When  the benchmark runner starts 20 users for 60 seconds on one function
  Then  it records requests per second, median, p95, p99 and the error rate for that function
  And   it records peak CPU and resident memory of the app process

**Scenario: a busy machine refuses to measure**
  Given the one-minute load average is above the gate
  When  the runner is about to start
  Then  it waits for quiet and gives up after the wait limit, printing the busiest processes

## Files to Change

- **New:** `benchmarks/admin-comparison/locustfile.py` and `benchmarks/admin-comparison/tools.py` (URL and form
  map per contender)
- **New:** `benchmarks/admin-comparison/run.py` (idle gate, start database and app, run each function twice and
  keep the second, write JSON and `summary.md`; modelled on `scripts/loadtest_scale.py`)
- **New:** `docs/compare.md` (the table, the method link, the date, the versions, the "not supported" cells) and a
  nav entry in `zensical.toml`
- **Modified:** `README.md` (one line linking the comparison once published)

## Notes

- Run on the owner's Mac with the lid open and nothing else running (see the load-test matrix notes). Do not run
  on a shared CI runner: the numbers would measure the runner.
- The table shows HyperAdmin's weak cells too. If a number is bad, file a story for it; do not drop the row.
- Publish only after each maintainer had a week to correct their config (st-bench-03).

## Acceptance criteria

- [ ] One command produces the JSON and the Markdown table for all contenders.
- [ ] `docs/compare.md` links the method, the configs and the raw results, and shows the run date and versions.
- [ ] Every contender's maintainers were offered a review before publication.
