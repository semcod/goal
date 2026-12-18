# Ticket 252: Skip PyPI upload when the release version already exists

- **ID**: ticket-252
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-18

## Goal and scope

When `goal -a` has already uploaded the release to PyPI before pushing the tag,
skip the Trusted Publishing upload step so the publish workflow succeeds and
the `github-release` job still attaches the built distributions.

## Acceptance criteria

- [x] AC-01: The workflow checks PyPI for the built wheel version and skips the
  upload step when that version already exists, while still creating the GitHub
  Release.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
