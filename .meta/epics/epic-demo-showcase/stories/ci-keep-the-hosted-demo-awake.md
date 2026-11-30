---
type: story
id: st-demo-03
title: "ci: keep the hosted demo awake"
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
  id: ep-demo-01
created_at: 2026-11-30T22:00:00Z
updated_at: 2026-11-30T22:00:00Z
---

## Summary

The hosted demo runs on Render's free plan and spins down when idle. The first request after a quiet spell took
**91 seconds** (cold `curl` to `/admin/login`, 2026-11-30). The README says "about a minute"; a visitor who follows a
link from a post waits that long and usually leaves. The demo is the first thing a launch visitor clicks, so it
should answer in seconds.

## Evidence

- `render.yaml`: `plan: free`, `healthCheckPath: /admin/login`, no keep-alive.
- `.github/workflows/demo.yml` only redeploys nightly (03:00 UTC) through the deploy hook; nothing pings the service
  between resets.
- Cold request: HTTP 200 after 91.2 s.

## Files to Change

- **Modified:** `.github/workflows/demo.yml` (a ping every ten minutes, or a separate small workflow) — the bot token
  has no `workflow` scope, so the owner pushes or approves this change
- **Or:** an external uptime ping (no repository change), or Render's paid starter plan (no sleep)
- **Modified:** `README.md` and `docs/demo.md` (drop the "takes about a minute" note if the demo no longer sleeps)

Decision for the owner: a free-tier ping keeps the demo awake but does not remove the nightly redeploy (a cold start
at 03:00 UTC, harmless); the paid plan removes both. The ping must never run on `pull_request`, like the reset job.

## Scenarios

**Scenario: a visitor after a quiet hour gets the login page quickly**
  Given nobody has used the demo for an hour
  When  a visitor opens `/admin/login`
  Then  the page answers in under five seconds

## Acceptance criteria

- [ ] A cold-start measurement after an idle hour is under five seconds
- [ ] The README and demo page no longer warn about a one-minute wait, or still do if the choice is to keep sleeping
- [ ] The chosen keep-alive is documented next to the reset job
