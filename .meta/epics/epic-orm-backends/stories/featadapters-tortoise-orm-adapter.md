---
type: story
id: st-orm-02
title: "feat(adapters): Tortoise ORM adapter"
status: todo
priority: medium
assignee: null
labels:
  - planned
  - area:adapters
  - size:XL
estimate: null
epic_ref:
  id: ep-orm-01
created_at: 2026-12-01T12:00:00Z
updated_at: 2026-12-01T12:00:00Z
---

## Summary

Register Tortoise models with `Admin` and get the same list, detail, create, update, delete, search, sort, filters,
inline forms and uploads that SQLAlchemy models get, on PostgreSQL (and SQLite for tests).

## Scenarios

**Scenario: a Tortoise model gets a working admin**
  Given a Tortoise model with text, integer, boolean, date, a foreign key and a many-to-many field
  When  it is registered with the admin
  Then  list, detail, create, edit and delete work and the foreign key renders as a select

**Scenario: search and sort work and are bound parameters**
  Given a Tortoise model with 10,000 rows
  When  the user searches and sorts by a column
  Then  the rows match and no value is concatenated into a query string

**Scenario: unsupported features are hidden, not broken**
  Given the capability matrix says Tortoise has no estimated count
  When  the list page loads on a large table
  Then  it shows exact totals or the "many" label from the SDD, never an error

**Scenario: optimistic concurrency works**
  Given a Tortoise model with a `version` column and `enforce_occ=True`
  When  two users save the same record
  Then  the second gets the conflict dialog

## Files to Change

- **New:** `src/hyperadmin/adapters/tortoise.py`, introspection for Tortoise fields
- **Modified:** `adapters/registry.py`, `pyproject.toml` (extra `tortoise`), docs
- **CI:** a PostgreSQL service job for the Tortoise tests (the bot token cannot edit workflows; the owner applies
  the workflow change)
- **Depends on:** st-orm-01.

## Acceptance criteria

- [ ] The scenarios pass against PostgreSQL in CI.
- [ ] The scalability app runs on Tortoise with a recorded load-test result, so FastAPI Admin can join the benchmark.
