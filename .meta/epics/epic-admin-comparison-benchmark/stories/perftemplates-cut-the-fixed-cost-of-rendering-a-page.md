---
type: story
id: st-bench-10
title: "perf(templates): cut the fixed cost of rendering a page"
status: todo
priority: medium
assignee: null
labels:
  - planned
  - area:performance
  - size:M
estimate: null
epic_ref:
  id: ep-bench-01
created_at: 2026-12-05T12:00:00Z
updated_at: 2026-12-05T12:00:00Z
---

## Summary

Follow-up of st-bench-07. Apart from the sidebar (st-bench-09), a page pays a fixed rendering cost that the
profile points at but that is not yet split up:

- 11 of the 88 macro imports in the templates use `with context`. Jinja does not cache such an import, so
  the macro file is run again on every render.
- Macros and `include` are called inside loops (table cells, form fields); each call builds a new context.
- A form page asks the database for a row estimate of every related table (about 5 % of the request).
- Saving fetches the record one more time, and every adapter call opens its own database session.

## Scenarios

**Scenario: the profile splits the rendering cost**
  Given the benchmark app under full load on the detail page
  When  the app is profiled
  Then  a report lists the templates, macros and includes that take most of the render time

## Notes

- Profile first, then change only what the profile shows. Template output must stay the same, byte for
  byte where possible, because hosts override these templates.
- The session-per-call item changes the adapter contract; file it as its own story with a design if the
  profile says it matters.

## Acceptance criteria

- [ ] A profile of the render time of list, detail and form pages is attached.
- [ ] Imports that do not need the context no longer use `with context`.
- [ ] Each change is measured with the comparison benchmark at full load.
