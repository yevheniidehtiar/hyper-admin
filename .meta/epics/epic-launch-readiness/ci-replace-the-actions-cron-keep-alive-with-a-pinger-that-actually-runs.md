---
type: story
id: st-launch-01
title: "ci: replace the Actions-cron keep-alive with a pinger that actually runs"
status: todo
priority: high
assignee: null
labels:
  - planned
  - area:ci
  - area:examples
  - launch
  - size:S
estimate: null
epic_ref:
  id: ep-launch-01
created_at: 2026-12-06T09:00:00Z
updated_at: 2026-12-06T09:00:00Z
---

## Summary

`demo-keepalive.yml` was meant to keep the hosted demo (Render free plan) from sleeping. GitHub does not run a
`*/5` schedule every five minutes, so the demo sleeps anyway and a launch visitor waits about two minutes for the
first page.

## Evidence

- Scheduled runs of `demo-keepalive.yml`: 2026-12-01 11:34, 2026-12-04 23:16, 2026-12-05 04:26, 13:36, 21:28,
  2026-12-06 02:35 UTC. Gaps of four to nine hours; five minutes were asked for.
- The ping that did run took 129 s and 133 s (`HTTP 200 in 129.4 s`): the service was asleep each time, so the
  workflow is not holding it up between runs.
- Header comment of the workflow says schedules run "only from the default branch (master)". The default branch is
  `develop`. The README and `docs/demo.md` still warn "about a minute", which is accurate and stays until this is fixed.

## Files to Change

- **Decision for the owner:** (a) an external uptime monitor on `/admin/login` every five minutes (free, nothing to
  maintain in the repo), (b) a Cloudflare Worker with a cron trigger, or (c) Render's paid plan (never sleeps).
- **Deleted or rewritten:** `.github/workflows/demo-keepalive.yml`: delete it with (a) to (c), or keep it only as a
  manual `workflow_dispatch` warm-up and correct the header comment. The bot token has no `workflow` scope, so the owner
  pushes or approves this change.
- **Modified:** `README.md` and `docs/demo.md`: drop "about a minute" once a cold start is measured under five seconds.

## Scenarios

**Scenario: a visitor after a quiet hour gets the login page quickly**
  Given nobody has used the demo for an hour
  When  a visitor opens `/admin/login`
  Then  the page answers in under five seconds

## Acceptance criteria

- [ ] A cold request after an idle hour answers in under five seconds
- [ ] The workflow no longer claims schedules run from `master`
- [ ] The README and demo page warning is removed once the measurement above holds
