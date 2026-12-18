# Ticket 250: Tolerate a slow pytest collection probe

- **ID**: ticket-250
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-18

## Goal and scope

`goal -a` checks with a 60 second limit that pytest accepts the project's `addopts`.
On a busy host the first publication of Goal 2.2.12 exceeded the limit and ended
with a raw `TimeoutExpired`. Accept a slow collection and keep reporting rejected options.

SESSION_EXECUTION_AUTHORIZATION: the user asked to deliver this follow-up with plain
`goal -a` (2026-12-18).

## Acceptance criteria

- [x] AC-01: A slow probe does not abort the bootstrap; rejected addopts are still reported.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
