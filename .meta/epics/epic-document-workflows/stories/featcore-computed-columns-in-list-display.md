---
type: story
id: st-doc-03
title: "feat(core): computed columns in `list_display`"
status: todo
priority: medium
assignee: null
labels:
  - planned
  - area:core
  - area:views
  - size:M
estimate: null
epic_ref:
  id: ep-doc-01
created_at: 2026-12-25T12:00:00Z
updated_at: 2026-12-25T12:00:00Z
---

## Summary

`list_display` reads model attributes only. Django admins often list a value the admin computes, such as a line count
or a link to a related document. A model property works for simple cases, but it cannot be sorted, and a property
that queries the database runs once per row.

## Proposed solution

- `list_display` accepts the name of a `ModelAdmin` method marked with a `@column(label=..., order_by=...)` decorator.
- An optional SQL expression on the decorator adds the value to the list query, so a count does not cost a query
  per row.

Related: #731 covers `hybrid_property` and `column_property` attributes on the model. This story is about columns
declared on the admin; both should share one rendering path.

## Scenarios

**Scenario: a computed column is listed**
  Given an admin method `margin` marked with `@column(label="Margin")`
  When  the user opens the list
  Then  a "Margin" column shows the method's result for each row

**Scenario: a computed column with an expression is sortable**
  Given a "Lines" column declared with a count expression
  When  the user sorts by it
  Then  the database sorts the rows, and the page runs no query per row

## Acceptance criteria

- [ ] Both scenarios pass.
- [ ] Returned text is escaped unless it is explicitly marked safe.
- [ ] List export (st-io-01) writes computed columns too.
