# Ticket 246: Build dist artifacts also when --no-publish skips registry upload

- **ID**: ticket-246
- **Owner**: antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: VALIDATION
- **Created**: 2026-12-14

## Goal and scope

Fixes semcod/goal#254: when `goal -a -y --no-publish` skips registry upload, build local distribution artifacts via `build_project` (`_run_publish_or_build(..., upload=False)`) so follow-up manual `twine upload dist/*` finds built wheels/sdists. Preserve `--no-publish` precedence when `publishing.enabled` is `false` or when only non-publishable files changed.

## Acceptance criteria

- [x] AC-01: Extract `_run_publish_or_build` and export `build_project` in `goal/cli/publish.py`; update `handle_publish` in `goal/push/stages/publish.py` to build artifacts on `--no-publish` when changes warrant release; add regression tests in `tests/test_publish_stage.py`.
- [x] AC-02: Pass unit/e2e pytest suites, `./project/governance-check.sh --base origin/main`, and `wellman check --standard wellmanifest/new-project`.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
