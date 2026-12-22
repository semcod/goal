# Ticket 255: Release already merged source from a clean tree

- **ID**: ticket-255
- **Issue**: https://github.com/semcod/goal/issues/266 (`STARTER-041`)
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-22

## Goal and scope

Fix two defects reported in `semcod/goal#266` (reproduced with `goal 2.2.13` releasing `benefit 0.2.0`):
1. When a legacy repository (`delivery is None`) has merged unreleased package source on a clean tree, `goal -a -y --bump minor` should bump and release it instead of stopping with `clean --force-publish requires an already synchronized, pre-bumped release version (decision: normal-bump)`. Explicit `--force-publish` and governed delivery modes keep their fail-closed contract.
2. When a commit changes only version declarations (plus optional companion release metadata), name it as `chore(release): bump version to <version>` instead of matching diff context words like `dependencies` into `refactor(<scope>): code relationship mapping with 2 supporting modules`.

## Acceptance criteria

- [x] AC-01: Legacy `goal -a` on a clean tree with `normal-bump` / `normal-bump-with-repair` bumps, commits release metadata, publishes, and tags instead of aborting.
- [x] AC-02: Explicit `--force-publish` and governed delivery modes still fail closed when a clean release tree is not pre-bumped.
- [x] AC-03: Version-only changes (including `pyproject.toml` with `dependencies` hunk context) produce `chore(release): bump version to <version>`.
- [x] AC-04: Full pytest suite and `./project/governance-check.sh --base origin/main` pass.

## Authorization

`SESSION_EXECUTION_AUTHORIZATION` granted by the user's explicit sequential request to execute `goal #266`.
