---
type: story
id: st-launch-03
title: "build: keep the sdist small"
status: todo
priority: low
assignee: null
labels:
  - planned
  - area:build
  - launch
  - size:S
estimate: null
epic_ref:
  id: ep-launch-01
created_at: 2026-12-06T09:00:00Z
updated_at: 2026-12-06T09:00:00Z
---

## Summary

The 1.0.0 sdist on PyPI is **14.7 MB** (24.3 MB unpacked) while the wheel is 1.1 MB. `pyproject.toml` has only
`[tool.hatch.build.targets.wheel]`; with no sdist section, hatchling packs everything git tracks.

## Evidence

Unpacked sizes inside `hyper_admin-1.0.0.tar.gz`:

| Size | Path |
|---|---|
| 10.7 MB | `docs/assets` (demo media) |
| 3.3 MB | `src` (the part users need) |
| 2.6 MB | `tests/unit` |
| 2.1 MB | `tests/e2e` |
| 1.3 MB | `.meta` |
| 1.1 MB | `uv.lock` |
| 0.8 MB | `plugins/hyperadmin-reports`, `plugins/hyperadmin-tasks` |

## Files to Change

- **Modified:** `pyproject.toml`: add `[tool.hatch.build.targets.sdist]` with an `include` list (`src/`, `README.md`,
  `LICENSE`, `pyproject.toml`, `CHANGELOG.md`, and `tests/unit` only if packagers need them) or an `exclude` for
  `docs/assets`, `.meta`, `uv.lock`, `tests/e2e`, `plugins/` and `examples/`.
- Build config ships as its own small PR. The 1.0.1 release (`chore(release): bump version to 1.0.1`) is the first
  chance to measure the effect.

## Scenarios

**Scenario: the sdist carries the source and not the media**
  Given the sdist built from `develop`
  When  its file list is read
  Then  it is under 3 MB
  And   `src/hyperadmin` and the licence are present
  And   no file under `docs/assets` is present

## Acceptance criteria

- [ ] `uv build` produces an sdist under 3 MB
- [ ] The wheel is byte-for-byte the same file list as before
- [ ] `pip install` from the sdist in a clean venv imports `hyperadmin`
