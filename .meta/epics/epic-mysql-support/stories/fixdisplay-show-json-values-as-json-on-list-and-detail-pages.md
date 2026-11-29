---
type: story
id: st-mysql-02
title: "fix(display): show JSON values as JSON on list and detail pages"
status: todo
priority: medium
assignee: null
labels:
  - planned
  - bug
  - area:templates
  - area:core
  - database
  - size:S
estimate: null
epic_ref:
  id: ep-mysql-01
created_at: 2026-11-29T22:00:00Z
updated_at: 2026-11-29T22:00:00Z
---

## Summary

The edit form now shows JSON columns as indented JSON (PR #1153), but the detail page and the list preview still print the Python repr: `{'a': 1, 'items': [None, True]}`, with single quotes, `None` and `True`. That is not JSON, cannot be copied into a tool, and reads as a bug next to the edit form.

Found by `examples/mysql/probe.py` on `develop` @ `fbf5a311` (2026-11-29): `/admin/document/2` shows `Meta {'a': 1, 'nested': {'list': [1, 2, 3]}, 'unicode': '☃'}`.

## Evidence

- `examples/mysql/seed.py`: the `Full ☃` document has `meta`, `meta_generic` and `items`.
- Detail page text of `/admin/document/2`: `Items [1, 'two', None, {'three': 3}]`.
- The same happens on SQLite; it is not specific to MySQL.

## Files to Change

- **Modified:** `src/hyperadmin/core/display.py` (format `dict` and `list` values with `json.dumps(..., ensure_ascii=False)`)
- **Modified:** the detail and list templates that print a field value (use `<pre>` on the detail page, a one-line preview in lists)
- **Modified:** `tests/unit/` display tests

## Scenarios

```
Scenario: the detail page shows JSON
  Given a row whose JSON column holds {"a": [1, null, true]}
  When  the detail page is rendered
  Then  the value is shown as indented JSON with double quotes, null and true

Scenario: the list shows a one-line JSON preview
  Given the same row
  When  the list page is rendered
  Then  the cell shows a single line of JSON, shortened with an ellipsis when long
```

## Acceptance Criteria

- [ ] `dict` and `list` values render as JSON on the detail page, in `<pre>`, and the text is HTML-escaped
- [ ] The list cell is one line and keeps the existing length limit (#767)
- [ ] Non-ASCII text is shown as is, not as `\u` escapes
- [ ] A value that is not JSON-serialisable falls back to `str()` instead of raising
- [ ] 100% patch coverage
