# Ticket 264: Isolate nested Git fixtures from temporary object storage during a Goal publication preview (PLF-44553)

- **ID**: ticket-264
- **Owner**: agent:codex
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2027-01-01

## Goal and scope

SESSION_EXECUTION_AUTHORIZATION under the 2026-12-31 owner request for PLF-44553 (issue #285). Keep Goal's temporary dry-run Git index and object store out of repository fixtures started by the source-hub checks.

Pass a private environment to the check subprocess. Preserve the parent preview, pending changes, existing timeout and process cleanup and normal execution outside a preview.

Keep the Linux check set, cache contract and protected delivery policy unchanged. No installation, release, branch refresh or change to a project store.

## Acceptance criteria

- [x] AC-01: Exercise real Git repositories, a temporary preview index and a clean child Git lookup. Check the original index, object store, refs, environment, timeout and process cleanup.
- [x] AC-02: Compare the affected bootstrap check in normal and preview execution. Require both to pass on identical source and preserve all local changes.

## Tracking boundary

The protected Validator must independently verify and approve the submitted commit before integration. Preserve the two primary Planfile files. The registered primary integration lookup is tracked separately under PLF-44554.

## Verification

Three regression cases failed on the previous implementation. All 102 focused tests and 20 CI policy tests now pass. The public protection check passed.
The original bootstrap case passed in both preview and normal execution. All 42 tests in the fresh bootstrap suite passed with a temporary preview index. The parent state and existing changes were unchanged.
Repository governance passed with one existing ownership warning. A separate Wellman diagnostic in linked checkouts reports GOV-PLANFILE-SYNC-001 despite the shared primary binding that Planfile verified. PLF-44554 tracks it. The store configuration and deployed CLI are unchanged.
