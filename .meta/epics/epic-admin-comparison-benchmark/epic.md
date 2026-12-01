---
type: epic
id: ep-bench-01
title: "epic(bench): compare HyperAdmin with the other FastAPI admins on one identical app"
status: todo
priority: high
owner: null
labels:
  - planned
  - area:loadtest
  - area:docs
  - launch
milestone_ref: null
created_at: 2026-12-01T12:00:00Z
updated_at: 2026-12-01T12:00:00Z
---

## Overview

The other admin projects listed in awesome-fastapi (SQLAdmin, Starlette-Admin, FastAdmin, FastAPI Amis Admin,
FastAPI Admin, Piccolo Admin) say what they do in a README. None of them publishes how they behave on a large table
under load. HyperAdmin does, and the claim "built for big tables" is only worth something next to the same numbers
for the others.

Run the same application (same models, same PostgreSQL database, 1 million rows, 20 concurrent users) behind each
admin, drive the same pages and functions with the same load script, and publish one comparison table with the
method and the raw results.

Found on 2026-12-01 while comparing the awesome-fastapi admin list with HyperAdmin (README-only comparison; no
measurement yet).

## Principles

- **Same everything except the admin.** One schema, one set of indexes, one seed, one PostgreSQL 17 container, one
  machine, one uvicorn worker each, the same page size, the same Locust scenario.
- **Each tool configured the way its own docs recommend**, with the indexes its docs recommend, and the exact
  configuration published. No tool is run with a setting that is known to be slow when a documented fast one exists.
- **Pinned versions** (SQLAdmin 0.32.0, Starlette-Admin 1.0.4, FastAdmin 0.10.0 at the
  time of writing) and the date of the run in the table.
- **Idle host only.** Reuse the idle gate in `scripts/loadtest_scale.py` (load average, CPU idle, held for a while).
- **Report everything, including where HyperAdmin loses**, and every error or timeout a tool produced.
- **Maintainers see their numbers before they are published** (an issue or a PR on their repo with the config and
  results, a week to correct a misconfiguration).

## Stories

| P | ID | Story |
|---|---|---|
| P1 | st-bench-01 | docs(bench): write the method and the page list |
| P1 | st-bench-02 | feat(bench): the shared application and a 1-million-row seed |
| P1 | st-bench-03 | feat(bench): one admin app per contender |
| P1 | st-bench-04 | feat(bench): one Locust scenario for all, run and publish the table |

## Not in this epic

- **FastAPI Amis Admin** is excluded from the comparison by the owner's decision (2026-12-01).
- Django admin and Flask-Admin as baselines: the question is open (see st-bench-01). They are the tools most readers
  come from, so they are probably worth including.
- FastAPI Admin (Tortoise only) and Piccolo Admin (Piccolo only) cannot use SQLAlchemy models. They join through the
  same table definitions in their own ORM in a second lane, after the Tortoise adapter exists (ep-orm-01) or as plain
  DDL-compatible apps.
