# Ticket 262: Prepare the new-project 0.20.190 upgrade

- **ID**: ticket-262
- **Owner**: agent:claude
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-31

## Goal and scope

The nightly `governance / enforce` job fails until goal adopts a newer
standard. Fix what blocks that upgrade: an ignore rule, a missing path owner
and a wrong example package version. The upgrade itself has its own ticket.

SESSION_EXECUTION_AUTHORIZATION: the user approved repairing both red checks
in goal (2026-12-31).

## Acceptance criteria

- [x] AC-01: The gate and the suite pass.
