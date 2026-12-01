---
type: story
id: st-orm-03
title: "feat(adapters): ODMantic adapter for MongoDB"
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

Register ODMantic models (Pydantic models stored in MongoDB through Motor) with `Admin`. This is the document-store
adapter: no joins, `ObjectId` primary keys, references instead of foreign keys, embedded documents.

## Scenarios

**Scenario: an ODMantic model gets a working admin**
  Given an ODMantic model with text, number, boolean, datetime and an embedded model
  When  it is registered with the admin
  Then  list, detail, create, edit and delete work, with `ObjectId` values in URLs

**Scenario: references render as selects**
  Given a model with a `Reference` to another model
  When  its form is shown
  Then  the field is a select or an autocomplete over the referenced collection

**Scenario: pagination is stable on a large collection**
  Given a collection with 1 million documents
  When  the user pages through the list
  Then  paging uses `_id` ordering and the response time does not grow with the page number

**Scenario: filters and search compile to MongoDB queries**
  Given the list is filtered and searched
  When  the query runs
  Then  it is a MongoDB query document with values as data, never built from strings

**Scenario: optimistic concurrency works**
  Given a model with a `version` field and `enforce_occ=True`
  When  two users save the same document
  Then  the second save is refused with the conflict dialog

## Files to Change

- **New:** `src/hyperadmin/adapters/odmantic.py`, document introspection, `ObjectId` path converter
- **Modified:** `adapters/registry.py`, `pyproject.toml` (extra `odmantic`), docs
- **CI:** a MongoDB service job (owner applies the workflow change)
- **Depends on:** st-orm-01; the capability matrix in st-orm-04 records what MongoDB cannot do (relation filters,
  planner-based estimated totals, joins).

## Acceptance criteria

- [ ] The scenarios pass against a real MongoDB in CI.
- [ ] The matrix lists every unsupported feature, and the UI hides each one.
