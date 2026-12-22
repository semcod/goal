# Ticket 254: Read the registry before and after publishing

- **ID**: ticket-254
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-22

## Goal and scope

Say what the registry shows before and after publishing (issue #262).

## Acceptance criteria

- [x] AC-01: A package missing from PyPI is reported as a first release; an unreadable registry is reported with the reason.
- [x] AC-02: After an upload Goal reads the exact version back for about ten seconds at most and reports the result without failing the release.
- [x] AC-03: A configured custom registry is never checked on PyPI.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
