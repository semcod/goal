# Ticket 261: Update the locked internal dependencies

- **ID**: ticket-261
- **Owner**: agent:claude
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-31

## Goal and scope

The daily `check-updates` job has failed since at least 2026-12-24 because the
lock names outdated versions of clickmd, costs and pfix. Update only `uv.lock`.

SESSION_EXECUTION_AUTHORIZATION: the user approved repairing both red checks
in goal (2026-12-31).

## Acceptance criteria

- [x] AC-01: The dependency check reports every package as current and the suite passes.
