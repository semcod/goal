# Ticket 257: Report the GitHub fallback instead of a PyPI publication

- **ID**: ticket-257
- **Issue**: https://github.com/semcod/goal/issues/277 (`PLF-44445`)
- **Owner**: agent:claude
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: 2026-12-31

## Goal and scope

`goal -a` 2.2.14 printed `Published version` and `Status: passed` for `fixgpu`
0.2.1 and 0.2.2, although PyPI had refused both uploads with HTTP 429 and only
the GitHub Releases fallback had succeeded. Report the real outcome. Tagging,
pushing and exit codes stay as they are.

## Acceptance criteria

- [x] AC-01: A twine 429 with a successful GitHub fallback is never reported as published.
- [x] AC-02: The console, markdown and YAML reports name the registry that refused the upload and the GitHub release.
- [x] AC-03: A fallback does not leak into the report of the next release in the same process.

## Authorization

`SESSION_EXECUTION_AUTHORIZATION`: the owner accepted the proposed `goal` fix on
2026-12-31 and asked to continue.
