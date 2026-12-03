# Ticket 244: Add OIDC PyPI publish and GitHub Release workflow

- **ID**: ticket-244
- **Owner**: agent:antigravity
- **Status**: IN_PROGRESS
- **Workflow state**: PUBLICATION
- **Created**: 2026-12-03

## Goal and scope

Add `.github/workflows/publish-pypi.yml` for automated PyPI OIDC Trusted
Publishing and GitHub Release creation on `v*` tags (with `workflow_dispatch`
dry-run / opt-in `publish` input), without modifying `pyproject.toml`, `VERSION`,
`ci.yml`, or main protection rulesets, and without touching foreign worktree
`ticket-241`.

SESSION_EXECUTION_AUTHORIZATION: The user explicitly confirmed (`tak`) adding
`.github/workflows/publish-pypi.yml` with OIDC Trusted Publishing and automatic
GitHub Release creation. This ticket authorizes workflow implementation,
verification, and requesting protected CI / independent Validator publication;
it is not trusted review or merge approval.

## Acceptance criteria

- [x] AC-01: `.github/workflows/publish-pypi.yml` passes YAML validation,
  triggers on `v*` tags and `workflow_dispatch` (gated by `inputs.publish`),
  uses `python -m pytest` (preserving `addopts = "-p wellmanifest_governance"`),
  and keeps `.github/tests` (`check_main_protection.py`) passing.
- [x] AC-02: Unit tests (`python -m pytest -q tests/`) and packaging metadata
  checks (`python -m build && twine check dist/*`) pass without leaving build
  artifacts in git.
- [x] AC-03: Repository governance (`./project/governance-check.sh --base origin/main`)
  and `wellman check` pass cleanly.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
