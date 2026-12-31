#!/usr/bin/env bash
# new-project-installer: v1
# Git invokes this after the message is available and before creating a commit.
# Staged scope and active-ticket checks remain in the pre-commit hook.
set -euo pipefail

root="$(git rev-parse --show-toplevel)"
if [[ -n "${NEW_PROJECT_SEED_REQUEST:-}" ]]; then
  [[ $# == 1 ]] || exit 1
  python3 -B "$root/.governance/seed_baseline.py" hook-check --root "$root" \
    --request "$NEW_PROJECT_SEED_REQUEST" --message-file "$1"
  exit $?
fi
policy_runner="$root/.governance/repository_policy.py"
[[ -f "$policy_runner" ]] || policy_runner="$root/scripts/repository_policy.py"
if [[ -f "$policy_runner" ]]; then
  profile="$(PYTHONDONTWRITEBYTECODE=1 python3 "$policy_runner" --root "$root" --profile 2>/dev/null || true)"
  case "$profile" in
    local-audit|main-only-planfile|main-only-files) exit 0 ;;
  esac
fi

branch="$(git symbolic-ref --short HEAD 2>/dev/null || true)"
if [[ ! "$branch" =~ ticket[-/]([0-9]{3,}) ]]; then
  echo "GOV-AGENT-HOST-001: commit subject cannot bind branch '$branch' to ticket-NNN." >&2
  exit 1
fi
ticket="ticket-${BASH_REMATCH[1]}"
if [[ $# != 1 || ! -f "$1" ]]; then
  echo "GOV-AGENT-HOST-001: commit message file is unavailable." >&2
  exit 1
fi
subject=""
IFS= read -r subject < "$1" || true
if ! printf '%s\n' "$subject" | grep -Eq -- "(^|[^[:alnum:]_-])${ticket}([^[:alnum:]_-]|$)"; then
  # A merge commit composes its own "Merge ..." subject, so demanding a
  # hand-edited ticket there only forces the operator to rewrite a generated
  # message. Detect the merge from the repository state (an in-progress merge
  # has MERGE_HEAD) rather than from the message source argument, which older
  # Git versions do not pass. The branch already binds the ticket and CI
  # re-checks the whole range.
  if [[ -f "$(git rev-parse --git-path MERGE_HEAD)" ]]; then
    exit 0
  fi
  echo "GOV-AGENT-HOST-001: commit subject must include the branch ticket '$ticket'." >&2
  echo "  Example: fix(component): repair behavior ($ticket)" >&2
  exit 1
fi
