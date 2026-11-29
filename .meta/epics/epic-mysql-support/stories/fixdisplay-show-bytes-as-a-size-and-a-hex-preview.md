---
type: story
id: st-mysql-03
title: "fix(display): show bytes as a size and a hex preview, not a Python repr"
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

`bytes` columns (`BINARY`, `VARBINARY`, the `BLOB` family) print as a Python repr on the detail page: `b'\x00\xff\x00\xff...'`. A 5 KB `LONGBLOB` prints about 20,000 characters, and a 1 MB one would make the detail page unusable. The edit form already shows hex (PR #1153); the detail page and the list should show the size and a short hex preview.

Found by `examples/mysql/probe.py` on `develop` @ `fbf5a311` (2026-11-29): `/admin/document/2` prints `Blob Medium b'\x00\x00\x00...` for a 1,000-byte value.

## Evidence

- `examples/mysql/seed.py`: `blob_medium` is 1,000 bytes, `blob_long` is 5,000 bytes.
- The same happens on SQLite and PostgreSQL; it is not specific to MySQL.

## Files to Change

- **Modified:** `src/hyperadmin/core/display.py` (format `bytes` as `N bytes` plus the first 16 bytes as hex)
- **Modified:** the detail and list templates that print a field value
- **Modified:** `tests/unit/` display tests

## Scenarios

```
Scenario: the detail page shows a size and a preview
  Given a row whose BLOB column holds 5,000 bytes starting 0xDEADBEEF
  When  the detail page is rendered
  Then  the value reads "5,000 bytes" followed by "de ad be ef ..." and nothing more

Scenario: a short value is shown in full
  Given a BINARY(16) column holding 16 bytes
  When  the detail page is rendered
  Then  all 16 bytes are shown as hex
```

## Acceptance Criteria

- [ ] `bytes` values never print as `b'...'`
- [ ] The preview is capped at 16 bytes on the detail page and 8 in lists
- [ ] The edit form keeps the full hex textarea
- [ ] 100% patch coverage

## Out of Scope

Downloading the value as a file; that is a feature of its own.
