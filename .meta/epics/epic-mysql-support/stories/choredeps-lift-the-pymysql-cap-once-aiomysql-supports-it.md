---
type: story
id: st-mysql-06
title: "chore(deps): lift the `pymysql<1.2` cap once `aiomysql` supports it"
status: backlog
priority: low
assignee: null
labels:
  - planned
  - deferred
  - area:packaging
  - database
  - size:S
estimate: null
epic_ref:
  id: ep-mysql-01
created_at: 2026-11-29T22:00:00Z
updated_at: 2026-11-29T22:00:00Z
---

## Summary

`pymysql` 1.2 replaces `escape_bytes_prefixed` with a string that says not to import it, and `aiomysql` 0.3.2 still imports it. Every `bytes` parameter then raises `TypeError: 'str' object is not callable`, so the `mysql` extra caps `pymysql` below 1.2. Deferred: it waits on an `aiomysql` release that works with `pymysql` 1.2, or on a decision to move the example to `asyncmy`.

Found while building `examples/mysql` on `develop` @ `fbf5a311` (2026-11-29), with `aiomysql` 0.3.2 and `pymysql` 1.2.4.

## Files to Change

- **Modified:** `pyproject.toml` (`mysql` extra: remove the `<1.2` bound), `uv.lock`
- **Modified:** `docs/compatibility.md`, `examples/mysql/README.md` (drop the note)

## Scenarios

```
Scenario: bytes parameters work with the newest pymysql
  Given the mysql extra resolved with the newest pymysql
  When  the probe writes a BLOB column
  Then  the write succeeds
```

## Acceptance Criteria

- [ ] An `aiomysql` release that works with `pymysql` 1.2 or newer exists, or the owner chooses another driver
- [ ] The probe passes on MySQL and MariaDB with the newest `pymysql`
- [ ] The cap and its notes are removed
