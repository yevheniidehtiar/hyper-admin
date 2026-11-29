---
type: story
id: st-mysql-05
title: "ci: run the MySQL and MariaDB probe in CI"
status: todo
priority: medium
assignee: null
labels:
  - planned
  - area:ci
  - database
  - needs-human
  - size:M
estimate: null
epic_ref:
  id: ep-mysql-01
created_at: 2026-11-29T22:00:00Z
updated_at: 2026-11-29T22:00:00Z
---

## Summary

CI runs on SQLite only, so a MySQL regression is caught only when someone reruns the probe by hand. Add a job with MySQL 8.4 and MariaDB 11.4 service containers that runs `python -m examples.mysql.probe --strict` (and the ERP probe with `PROBE_APP=examples.erp.main PROBE_LOGIN=admin:admin`).

This changes `.github/workflows`, so it ships as its own PR, pushed and opened with the owner's default `gh` login (the bot token has no `workflow` scope).

Found while writing PR #1153 on `develop` @ `fbf5a311` (2026-11-29): `docs/compatibility.md` says "CI does not run a MySQL service yet".

## Files to Change

- **Modified:** `.github/workflows/ci.yml` (or a new `mysql.yml`; keep existing required check names unchanged)
- **Modified:** `docs/compatibility.md`, `docs/how-it-works.md` (drop "CI has no MySQL service")

## Scenarios

```
Scenario: a MySQL regression fails the pull request
  Given a change that makes an edit form write back a different value for a MySQL column
  When  CI runs
  Then  the MySQL probe job fails and names the model and column

Scenario: the probe runs on both servers
  Given the CI job
  When  it runs
  Then  it starts MySQL 8.4 and MariaDB 11.4, runs the probe on each and reports 0 failures and 0 changed columns
```

## Acceptance Criteria

- [ ] The job runs on pull requests that touch `src/`, `examples/mysql/` or `examples/erp/`, using the existing change-detection step
- [ ] It does not become a required check until it has been green on a few runs (owner decides)
- [ ] Each database starts from an empty schema, since the probe edits rows
- [ ] The docs no longer say MySQL is checked only by hand
