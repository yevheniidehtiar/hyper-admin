---
type: story
id: st-launch-02
title: "docs(getting-started): say how to run the quickstart app"
status: todo
priority: medium
assignee: null
labels:
  - planned
  - area:docs
  - launch
  - size:XS
estimate: null
epic_ref:
  id: ep-launch-01
created_at: 2026-12-06T09:00:00Z
updated_at: 2026-12-06T09:00:00Z
---

## Summary

A reader who copies the quickstart from `docs/getting-started.md` into `app.py` has no way to start it from the
page. `pip install hyper-admin==1.0.0` brings FastAPI, SQLModel, aiosqlite and Jinja2, but not `uvicorn`, and the page
ends with "Navigate to `http://localhost:8000/admin/`" without a command that serves port 8000.

## Evidence

Run on 2026-12-06 in an empty venv:

1. `pip install hyper-admin==1.0.0`: `import fastapi, sqlmodel, aiosqlite, jinja2` succeeds, `import uvicorn` fails.
2. The quickstart code saved as `app.py`, served with `uvicorn app:app --port 8765` after installing `uvicorn` by
   hand: `GET /admin/` answers 200, the Product list answers 200 and the create form answers 200.
3. `grep -n -i uvicorn docs/getting-started.md README.md` finds only a load-test sentence in the README.

## Files to Change

- **Modified:** `docs/getting-started.md`: after the quickstart code, add the install of a server and the command
  (for example `pip install uvicorn` and `uvicorn app:app --reload`, or `fastapi dev app.py` with `fastapi[standard]`),
  and the first-run step the reader needs to sign in if the page needs one.
- **Modified:** `README.md`: the install block gets the same one-line run command.

## Scenarios

**Scenario: a new user reaches the admin from the quickstart alone**
  Given an empty virtual environment with only the commands on the page installed
  When  the reader runs the commands in order and opens `http://localhost:8000/admin/`
  Then  the admin answers with the Products entry in the sidebar

## Acceptance criteria

- [ ] `docs/getting-started.md` names the server install and the run command
- [ ] Following the page in an empty venv reaches `/admin/` with no step missing
