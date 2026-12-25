---
type: story
id: st-fields-03
title: "fix(core): register() overwrites a declared adapter_class"
status: todo
priority: low
assignee: null
labels:
  - planned
  - area:core
  - size:S
estimate: null
epic_ref:
  id: ep-fields-01
created_at: 2026-12-26T09:00:00Z
updated_at: 2026-12-26T09:00:00Z
---

## Summary

`site.register()` in `src/hyperadmin/core/registry.py` always assigns
`admin_class.adapter_class = adapter_registry.find_adapter_for_model(model)`. A `ModelAdmin` that declares its own
`adapter_class` has it replaced without any message.

## Files to Change

- **Modified:** `src/hyperadmin/core/registry.py`: keep a class the admin declares itself. Because `register()` writes
  the attribute on the class, check that one admin class registered for two models still gets the right adapter.

## Scenarios

**Scenario: a declared adapter is used**
  Given a `ModelAdmin` that declares its own `adapter_class`
  When  it is registered
  Then  its views use that adapter

## Acceptance criteria

- [ ] A declared `adapter_class` survives registration
