---
type: epic
id: ep-launch-01
title: "epic(launch): a first-time visitor gets from the link to a running admin"
status: todo
priority: high
owner: null
labels:
  - planned
  - area:ci
  - area:docs
  - area:build
  - launch
milestone_ref: null
created_at: 2026-12-06T09:00:00Z
updated_at: 2026-12-06T09:00:00Z
---

## Overview

`hyper-admin` 1.0.0 is on PyPI and the hosted demo shows what the docs promise (`epic-demo-showcase`). Three gaps
remain between a visitor who finds the project and one who has it running. Found on 2026-12-06 by installing
`hyper-admin==1.0.0` from PyPI into an empty virtual environment, following `docs/getting-started.md` word for word,
and by reading the Actions history of the demo keep-alive.

- **The keep-alive does not keep the demo awake.** `.github/workflows/demo-keepalive.yml` (`*/5 * * * *`) produced one
  scheduled run between 11:34 and 16:18 UTC on 2026-12-01 and about one every five hours since (2026-12-04 23:16,
  2026-12-05 04:26, 13:36, 21:28, 2026-12-06 02:35). GitHub throttles schedules that fire this often. Every ping it
  did make landed on a sleeping service and took 130 s. The workflow's header comment also says schedules run only from
  `master`; the default branch is `develop`.
- **The quickstart does not say how to run the app.** The code runs and the admin answers 200, but
  `pip install hyper-admin` does not bring `uvicorn`, and neither `docs/getting-started.md` nor the README names a
  server command. A reader who copies the snippet into `app.py` has nothing to start it with.
- **The sdist is 14.7 MB** (24 MB unpacked) against a 1.1 MB wheel. `pyproject.toml` has no sdist configuration, so
  `docs/assets` (10.7 MB of demo media), `tests/`, `.meta/`, `uv.lock` and the plugin sources all ship. Every
  `pip install` that falls back to the sdist, and every mirror, pays for it.

## Stories

| P | ID | Story |
|---|---|---|
| P1 | st-launch-01 | ci: replace the Actions-cron keep-alive with a pinger that actually runs |
| P2 | st-launch-02 | docs(getting-started): say how to run the quickstart app |
| P3 | st-launch-03 | build: keep the sdist small |

## Order

The three stories touch different files and can run in parallel. st-launch-01 needs the owner's decision (external
pinger or Render's paid plan) and, if it removes the workflow, the owner pushes or approves the change because the bot
token has no `workflow` scope. st-launch-03 is a build-config change and ships as its own PR.
