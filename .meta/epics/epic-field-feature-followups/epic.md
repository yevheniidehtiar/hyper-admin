---
type: epic
id: ep-fields-01
title: "epic(core): close the gaps found while building read-only fields and computed columns"
status: todo
priority: medium
owner: null
labels:
  - planned
  - area:core
milestone_ref: null
created_at: 2026-12-26T09:00:00Z
updated_at: 2026-12-26T09:00:00Z
---

## Overview

Gaps noticed while building the read-only fields and computed columns requested in
`epic-document-workflows`. None blocks those features.

## Stories

| P | ID | Story |
|---|---|---|
| P2 | st-fields-01 | fix(views): a locked row offers no list cell editor |
| P2 | st-fields-02 | feat(core): per-record read-only rules for inline rows |
| P3 | st-fields-03 | fix(core): `register()` overwrites a declared `adapter_class` |

## Order

01 and 02 both read `get_readonly_fields`; do 01 first. 03 is independent.
