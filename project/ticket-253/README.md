# Ticket 253: Plan a dry run from the same pending changes as the real run

- **ID**: ticket-253
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-22

## Goal and scope

Fix the false error of `goal --dry-run -a` when changes are not staged (issue #263).

## Acceptance criteria

- [x] AC-01: A dry run with unstaged or untracked changes plans the same release as the real run and leaves index, files and object store unchanged.
- [x] AC-02: A clean tree with explicit `--force-publish` keeps its current check.
- [x] AC-03: Dry-run output does not claim that changes were committed.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
