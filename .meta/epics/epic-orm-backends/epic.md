---
type: epic
id: ep-orm-01
title: "epic(adapters): Tortoise ORM, ODMantic and MongoDB backends"
status: todo
priority: medium
owner: null
labels:
  - planned
  - area:adapters
  - area:core
milestone_ref: null
created_at: 2026-12-01T12:00:00Z
updated_at: 2026-12-01T12:00:00Z
---

## Overview

HyperAdmin generates an admin from SQLModel and SQLAlchemy models only. Starlette-Admin also supports MongoDB,
ODMantic and Tortoise; FastAPI Admin is Tortoise only; FastAdmin supports Tortoise, Pony and the Django ORM.
"More ORM backends (Tortoise, Piccolo, MongoDB)" is on the roadmap as not done.

The owner wants Tortoise, ODMantic and MongoDB. These are not three copies of the SQLAlchemy adapter:
`BaseAdapter` takes an SQLAlchemy-style async session (`AsyncSessionLike`), and the helpers around it
(`adapters/_estimate.py`, `_search.py`, `_occ.py`, `_relation_loading.py`, `filtering.py`) build SQLAlchemy
statements. A document database has no joins, no `COUNT` estimate from the planner, no foreign-key introspection.
So the first story is a design spike that finds the seam, and the adapters follow it.

## Principles

- **Optional extras.** `hyper-admin[tortoise]`, `hyper-admin[odmantic]`; the core package gains no required
  dependency, and nothing outside `adapters/` imports a backend.
- **Same behaviour or an honest "not supported".** Every admin feature that a backend cannot do (keyset
  pagination, estimated totals, relation filters, OCC) is listed in a support matrix in the docs, and the UI hides or
  disables it rather than erroring.
- **Tested against the real database** in CI (a PostgreSQL service for Tortoise, a MongoDB service for ODMantic), not
  only against mocks.
- **Public API.** New names are added to `tests/unit/public_api_snapshot.txt` deliberately.

## Stories

| P | ID | Story |
|---|---|---|
| P1 | st-orm-01 | docs(adapters): SDD for a backend-neutral adapter seam |
| P2 | st-orm-02 | feat(adapters): Tortoise ORM adapter |
| P2 | st-orm-03 | feat(adapters): ODMantic adapter for MongoDB |
| P3 | st-orm-04 | docs(adapters): backend support matrix, guide and compatibility page |

## Open decisions for the owner

- **"MongoDB" scope.** ODMantic covers MongoDB through Motor with Pydantic models. Plain documents without a model
  class (PyMongo) or Beanie would be a fourth adapter. Plan assumes ODMantic only; say if raw MongoDB or Beanie is
  wanted.
- **Order.** The seam spike first; then Tortoise (closest to SQL, a relational model) before ODMantic (documents).
