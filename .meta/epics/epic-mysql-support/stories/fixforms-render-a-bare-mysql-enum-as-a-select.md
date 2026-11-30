---
type: story
id: st-mysql-01
title: "fix(forms): render a bare MySQL `ENUM` as a select"
status: todo
priority: medium
assignee: null
labels:
  - planned
  - bug
  - area:views
  - area:adapters
  - database
  - size:S
estimate: null
epic_ref:
  id: ep-mysql-01
created_at: 2026-11-29T22:00:00Z
updated_at: 2026-11-29T22:00:00Z
---

## Summary

A column declared `mysql.ENUM("a", "b", "c")` (or `sqlalchemy.Enum("a", "b", "c")`) with no Python `Enum` class renders as a free text input. Any value outside the members is rejected by the database on save, after the form has accepted it. A column with a Python `Enum` class already renders as a select; this one has the same fixed list of members in `column.type.enums` and should get a select too.

Found by `examples/mysql/probe.py` on `develop` @ `fbf5a311` (2026-11-29): `Gadget.raw_enum` is a text input in the edit form of `/admin/gadget/2/edit`.

## Evidence

- `examples/mysql/models.py`: `raw_enum: Mapped[str] = mapped_column(mysql.ENUM("a", "b", "c"))`.
- The schema builder (`hyperadmin/adapters/schema.py`) gives the field annotation `str`, so `_pick_widget` falls through to `TextInput`.
- The form does not check the value against the members; a strict-mode MySQL server refuses it on save (not run here).

## Files to Change

- **Modified:** `src/hyperadmin/core/fields.py` (`classify_field`: a string `Enum` column with `enums` and no class gives static choices)
- **Modified:** `src/hyperadmin/views/forms.py` (use the static choices for a `SelectWidget`)
- **New:** `tests/unit/test_forms_bare_enum.py`

## Scenarios

```
Scenario: a bare ENUM column is a select
  Given a model with a column mysql.ENUM("a", "b", "c") and no Python Enum class
  When  the edit form is built
  Then  the field is a select with the options a, b and c, and the stored value is selected

Scenario: a value outside the members is rejected by the form
  Given the same model
  When  the form is posted with the value "d"
  Then  the field reports an error and nothing is saved
```

## Acceptance Criteria

- [ ] A bare `ENUM` column renders as a select on the create and edit forms
- [ ] A nullable bare `ENUM` offers a blank option
- [ ] A value that is not a member is a field error, not a database error
- [ ] A `SET` column keeps its comma-separated text input (a multi-select for `SET` is a separate story if wanted)
- [ ] `examples/mysql/probe.py --strict` still reports no changed columns
- [ ] 100% patch coverage
