---
type: story
id: st-bench-02
title: "feat(bench): the shared application and a 1-million-row seed"
status: todo
priority: high
assignee: null
labels:
  - planned
  - area:loadtest
  - size:M
estimate: null
epic_ref:
  id: ep-bench-01
created_at: 2026-12-01T12:00:00Z
updated_at: 2026-12-01T12:00:00Z
---

## Summary

One set of SQLAlchemy 2.0 models and one deterministic seed that every contender uses, on PostgreSQL 17, with about
1 million rows in the main table and realistic relations, so the numbers differ because of the admin and not the data.

## Starting point

`tests/e2e/apps/scalability_models.py` already defines Warehouse, Supplier, Product and Movement and seeds
1,200,605 rows through `hyperadmin.loadtest.BulkSeeder`; `scripts/loadtest_scale.py` already starts PostgreSQL 17 in
Docker, waits for an idle machine and writes JSON and `summary.md`. The benchmark reuses the schema and the
harness ideas, but must not depend on HyperAdmin for the seed (the other tools run the same database).

## Scenarios

**Scenario: the seed is identical for every contender**
  Given the benchmark database is created from the seed script with a fixed random seed
  When  the script is run twice on empty databases
  Then  both databases hold the same row counts and the same values for the same primary keys

**Scenario: the indexes are the same for every contender**
  Given the seed script has run
  When  the indexes of the main table are listed
  Then  they are exactly the ones named in the method document, including a `pg_trgm` index if the document says so

## Files to Change

- **New:** `benchmarks/admin-comparison/models.py` (plain SQLAlchemy 2.0 `DeclarativeBase` models, no admin imports)
- **New:** `benchmarks/admin-comparison/seed.py` (deterministic, batch inserts or `COPY`; independent of HyperAdmin)
- **New:** `benchmarks/admin-comparison/database.py` (Docker PostgreSQL 17 on a free port, removed afterwards)
- **New:** `benchmarks/admin-comparison/README.md` (how to run it)
- **Dependencies:** none of the contenders go into the main project's dependencies; the benchmark has its own
  `pyproject.toml` or an isolated `uv` environment per contender, because their pins can conflict.

## Acceptance criteria

- [ ] `seed.py` creates about 1 million main-table rows plus the related tables in a few minutes on the dev machine.
- [ ] The models import without HyperAdmin or any contender installed.
- [ ] The two scenarios above pass.
