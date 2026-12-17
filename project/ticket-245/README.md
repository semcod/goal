# Ticket 245: Release tag must point at the release commit when the PyPI fallback creates a GitHub release

- **ID**: ticket-245
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-11

## Goal and scope

Owner request (2026-12-11): fix goal so releases stop producing wrong remote tags, plus related errors seen while releasing semcod/flas and semcod/usbc.

Observed: PyPI answered 429; the GitHub fallback ran `gh release create v0.1.2` before goal pushed the release commit, so GitHub tagged the old default-branch commit; goal's `git push origin v0.1.2` was then rejected and only warned. Also, goal.yaml publish globs were spelled with the distribution name (`dist/fla-iot-*`) while wheels use `fla_iot-*`.

## Acceptance criteria

- [ ] AC-01: A blocked-PyPI release never creates a remote tag on a non-release commit; the draft is published after the tag push; a mismatched remote tag fails the push with a repair hint.
- [ ] AC-02: New and doctor-repaired publish globs use the normalized wheel name.
- [ ] AC-03: Governance gate and the full test suite pass.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
