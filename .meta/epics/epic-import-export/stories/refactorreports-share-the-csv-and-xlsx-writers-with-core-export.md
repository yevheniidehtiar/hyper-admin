---
type: story
id: st-io-03
title: "refactor(reports): share the CSV and XLSX writers with core export"
status: todo
priority: medium
assignee: null
labels:
  - planned
  - area:plugins
  - size:S
estimate: null
epic_ref:
  id: ep-io-01
created_at: 2026-12-01T12:00:00Z
updated_at: 2026-12-01T12:00:00Z
---

## Summary

`plugins/reports` already writes CSV and XLSX for its crosstab export. Once core export exists (st-io-01), both
should use one writer for escaping (formula injection), encoding (UTF-8 with the BOM Excel expects, if the reports
plugin has one) and XLSX sheet creation, so a fix lands once.

Behaviour-preserving: the reports export bytes must stay the same, checked by the existing reports tests plus a
golden-file test for one report.

## Files to Change

- **Modified:** `plugins/reports/**` (call the shared writer), `src/hyperadmin/exports/`
- **Depends on:** st-io-01.

## Acceptance criteria

- [ ] Reports tests pass unchanged and one golden CSV and XLSX comparison is added.
- [ ] No duplicated CSV or XLSX writing code remains in the reports plugin.
