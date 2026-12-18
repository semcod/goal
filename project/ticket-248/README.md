# Ticket 248: Keep the goal virtual environment out of Git and ignore dot folders as one pattern

- **ID**: ticket-248
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-18

## Goal and scope

`goal -a` created `.venv` with Python 3.12, staged it, and wrote more than 1000 of its
files into the project's `.gitignore`. In a governed repository this stopped the
release of uribus 0.2.0 at the governance gate. Keep the environment invisible
to Git, and ignore a whole dot folder with one pattern when that hides no
versioned file.

SESSION_EXECUTION_AUTHORIZATION: the user asked to fix this defect and publish a
new goal version through `goal -a` (2026-12-18).

## Acceptance criteria

- [x] AC-01: Both bootstrap implementations leave the working tree clean.
- [x] AC-02: A dot folder adds one pattern; versioned and whitelisted files stay visible.
- [x] AC-03: The complete suite passes.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
