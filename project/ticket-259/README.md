# Ticket 259: Keep governance remediation out of dry runs

- **ID**: ticket-259
- **Owner**: agent:claude
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-31

## Goal and scope

`goal -a --dry-run` on a governed `main` was refused with GOV-AGENT-HOST-001,
as it should be. But it also wrote a remediation proposal and called Koru, which
opened a Planfile ticket. A dry run that was not refused appended a
`publish-completion` event to the delivery log, although nothing was published.
A dry run must only report.

## Acceptance criteria

- [x] AC-01: A refused dry run shows the diagnostic, writes no proposal and does not call Koru.
- [x] AC-02: A dry run appends no delivery event.
- [x] AC-03: A real run still writes the proposal, calls Koru and records its events.

## Authorization

`SESSION_EXECUTION_AUTHORIZATION`: the owner accepted the proposed `goal` fix on
2026-12-31.
