---
type: epic
id: ep-mysql-01
title: "epic(mysql): MySQL and MariaDB support: close the gaps the probe found"
status: todo
priority: medium
owner: null
labels:
  - planned
  - area:adapters
  - area:examples
  - database
milestone_ref: null
created_at: 2026-11-29T22:00:00Z
updated_at: 2026-11-29T22:00:00Z
---

## Overview

MySQL 8.4 and MariaDB 11.4 now work: `examples/mysql` (one column of almost every MySQL type) and
`examples/erp` pass the round-trip probe (`python -m examples.mysql.probe --strict`) with no failures and no
changed columns (PR #1153). The probe fixed four data-loss bugs on the way (bytes, JSON, `SET`, nullable booleans).

This epic holds what the run found and did not fix, plus the work that keeps MySQL verified.

Found by running the probe on `develop` @ `fbf5a311` (2026-11-29), MySQL 8.4.13, MariaDB 11.4.14, `aiomysql` 0.3.2,
`pymysql` 1.1.3, SQLAlchemy 2.0.54.

## Stories

| P | ID | Story |
|---|---|---|
| P1 | st-mysql-01 | fix(forms): render a bare MySQL `ENUM` as a select |
| P1 | st-mysql-02 | fix(display): show JSON values as JSON on list and detail pages |
| P1 | st-mysql-03 | fix(display): show bytes as a size and a hex preview, not a Python repr |
| P1 | st-mysql-04 | fix(adapters): stop a save from rounding MySQL `DOUBLE`, `REAL` and `FLOAT(m, d)` columns |
| P2 | st-mysql-05 | ci: run the MySQL and MariaDB probe in CI |
| P3 | st-mysql-06 | chore(deps): lift the `pymysql<1.2` cap once `aiomysql` supports it |

## Order

st-mysql-05 first if the owner wants the fixes below proven in CI; the four fixes are independent of each other and
touch different files. st-mysql-06 waits on upstream.
