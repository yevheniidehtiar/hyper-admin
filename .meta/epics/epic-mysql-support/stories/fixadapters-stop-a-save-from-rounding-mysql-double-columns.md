---
type: story
id: st-mysql-04
title: "fix(adapters): stop a save from rounding MySQL `DOUBLE`, `REAL` and `FLOAT(m, d)` columns"
status: todo
priority: high
assignee: null
labels:
  - planned
  - bug
  - area:adapters
  - area:views
  - database
  - needs-human
  - size:M
estimate: null
epic_ref:
  id: ep-mysql-01
created_at: 2026-11-29T22:00:00Z
updated_at: 2026-11-29T22:00:00Z
---

## Summary

SQLAlchemy's MySQL `DOUBLE`, `REAL` and `FLOAT(m, d)` types return `Decimal` unless the column is declared with `asdecimal=False`, and round it to 10 places. HyperAdmin shows the rounded number in the form and writes it back, so saving any other field of the row silently truncates the stored value: `3.141592653589793` becomes `3.1415926536`. The row is changed without the user touching that field.

The model is what causes the rounding, so the fix is in how HyperAdmin saves, not in the column. Two parts, both worth doing:

1. **Save only what changed.** An update writes a field only when the submitted text differs from the text the form rendered. That protects every lossy round trip, not just this one (a `DATETIME(6)` shown without its microseconds is the same class of bug; `_is_untouched_datetime` handles only that one case today).
2. **Warn at registration.** When a MySQL `DOUBLE`, `REAL` or `FLOAT(m, d)` column has `asdecimal=True`, log one warning that names the column and says to declare `asdecimal=False`.

Found by `examples/mysql/probe.py` on `develop` @ `fbf5a311` (2026-11-29): before `asdecimal=False` was added to `examples/mysql/models.py`, `gadget/1.ratio_d` changed from `3.141592653589793` to `3.1415926536` on a save with no edits.

## Evidence

- `Ratio D -0E-10` on `/admin/gadget/2` for a stored `-2.5e-300`: the value is shown as zero.
- `examples/mysql/README.md` and `docs/compatibility.md` document the pitfall for now.

## Files to Change

- **Modified:** `src/hyperadmin/views/dynamic/update.py` (drop unchanged fields from the update)
- **Modified:** `src/hyperadmin/views/forms.py` (compare submitted text with the rendered text per field)
- **Modified:** `src/hyperadmin/adapters/sqlalchemy.py` or `adapters/schema.py` (the registration warning)
- **New:** `tests/unit/test_update_unchanged_fields.py`

## Scenarios

```
Scenario: an untouched lossy field is not written
  Given a row whose DOUBLE column holds 3.141592653589793 and is read as Decimal("3.1415926536")
  When  the edit form is posted with only the name changed
  Then  the UPDATE statement sets the name and does not set the DOUBLE column

Scenario: an edited field is written
  Given the same row
  When  the DOUBLE field is changed to 2.5
  Then  the UPDATE statement sets it to 2.5

Scenario: a risky column is reported at registration
  Given a model with mysql.DOUBLE and no asdecimal=False
  When  the model is registered
  Then  one warning names the column and the fix
```

## Acceptance Criteria

- [ ] Owner picks part 1, part 2 or both before implementation (part 1 changes what an update writes for every model)
- [ ] A save that changes one field leaves every other column byte-identical, including `DOUBLE`, `REAL`, `FLOAT(m, d)` and `DATETIME(6)`
- [ ] Optimistic-concurrency versions and `server_onupdate` columns still behave as before
- [ ] Inline rows and multi-selects are not affected
- [ ] `examples/mysql/models.py` can drop `asdecimal=False` from one column to prove the fix, and the probe stays clean
- [ ] 100% patch coverage
