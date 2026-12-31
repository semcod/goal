#!/usr/bin/env bash
# new-project-installer: v1
# Git invokes this before a push. Delivery reaches the declared target branch only
# through a reviewed pull request merged by the validator; a direct push skips
# review, required checks and CI (GOV-PUSH-001). Repositories whose delivery
# profile is main-only or local-audit commit on the target branch by design.
set -euo pipefail

root="$(git rev-parse --show-toplevel)"
allow_target=false
policy_runner="$root/.governance/repository_policy.py"
[[ -f "$policy_runner" ]] || policy_runner="$root/scripts/repository_policy.py"
if [[ -f "$policy_runner" ]]; then
  profile="$(PYTHONDONTWRITEBYTECODE=1 python3 "$policy_runner" --root "$root" --profile 2>/dev/null || true)"
  case "$profile" in
    local-audit|main-only-planfile|main-only-files) allow_target=true ;;
  esac
fi

if ! targets="$(PYTHONDONTWRITEBYTECODE=1 python3 - "$root" <<'PY'
import json, sys
from pathlib import Path
root = Path(sys.argv[1])
try:
    for rel in (".governance/manifest.json", ".governance/manifest.base.json", "governance/manifest.hub.json"):
        path = root / rel
        if not path.exists():
            continue
        manifest = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError("manifest must be an object")
        delivery = manifest.get("delivery", {})
        if not isinstance(delivery, dict):
            raise ValueError("delivery must be an object")
        if "targetBranches" not in delivery:
            continue
        branches = delivery["targetBranches"]
        if not isinstance(branches, list) or not branches or not all(isinstance(b, str) and b and not any(c.isspace() for c in b) for b in branches):
            raise ValueError("target branches must be a nonempty list of branch names")
        print("\n".join(branches))
        break
    else:
        print("main")
except (OSError, UnicodeError, ValueError):
    print("GOV-PUSH-001: invalid or unreadable target-branch policy; restore the declared manifest before pushing.", file=sys.stderr)
    sys.exit(1)
PY
)"; then
  exit 1
fi

is_initial_seed_baseline_push() {
  PYTHONDONTWRITEBYTECODE=1 python3 - "$root" "$1" "$2" "$3" "$4" "$5" <<'PY'
import hashlib, json, re, subprocess, sys
from pathlib import Path

root_str, target, local_ref, local_sha, remote_ref, remote_sha = sys.argv[1:7]
ZERO = "0" * 40
METADATA = {
    "README.md", "VERSION", "CHANGELOG.md", "TODO.md", "project/TICKETS.md",
    ".gitignore", ".governance/manifest.json", ".governance/manifest.lock.json",
    ".governance/required-checks.json",
}

def load_strict_json(raw: bytes) -> dict:
    def _no_dupes(pairs):
        obj = {}
        for k, v in pairs:
            if k in obj:
                raise ValueError("duplicate key")
            obj[k] = v
        return obj
    val = json.loads(raw.decode("utf-8"), object_pairs_hook=_no_dupes)
    if not isinstance(val, dict):
        raise ValueError("expected json object")
    return val

try:
    if remote_sha != ZERO or local_sha == ZERO:
        sys.exit(1)
    if re.fullmatch(r"[0-9a-f]{40}", local_sha) is None:
        sys.exit(1)
    if local_ref != f"refs/heads/{target}" or remote_ref != f"refs/heads/{target}":
        sys.exit(1)

    common = Path(subprocess.check_output(
        ["git", "-C", root_str, "rev-parse", "--path-format=absolute", "--git-common-dir"],
        text=True, stderr=subprocess.DEVNULL,
    ).strip())
    primary = common.parent
    receipt_path = primary / ".subactor/receipts/seed-baseline.json"
    for p in (primary, primary / ".subactor", primary / ".subactor/receipts", receipt_path):
        if p.is_symlink():
            sys.exit(1)
    if not receipt_path.is_file() or receipt_path.stat().st_size > 65536:
        sys.exit(1)

    receipt = load_strict_json(receipt_path.read_bytes())
    ticket = str(receipt.get("ticket") or "")
    if (
        receipt.get("schema") != "new-project.seed-baseline-receipt/v1"
        or receipt.get("baselineSha") != local_sha
        or receipt.get("seedProfileRef") != "seed-profile:new-project-native"
        or receipt.get("sourceAuthority") != "session-new-repository-only"
        or receipt.get("productSourcePresent") is not False
        or not re.fullmatch(r"ticket-[0-9]{3,}", ticket)
        or not re.fullmatch(r"[0-9a-f]{64}", str(receipt.get("requestSha256") or ""))
    ):
        sys.exit(1)

    if subprocess.check_output(["git", "-C", root_str, "rev-list", "--count", local_sha], text=True, stderr=subprocess.DEVNULL).strip() != "1":
        sys.exit(1)
    if subprocess.check_output(["git", "-C", root_str, "rev-list", "--parents", "-n", "1", local_sha], text=True, stderr=subprocess.DEVNULL).strip() != local_sha:
        sys.exit(1)
    if subprocess.check_output(["git", "-C", root_str, "log", "-1", "--format=%s", local_sha], text=True, stderr=subprocess.DEVNULL).strip() != f"chore: establish governed baseline ({ticket})":
        sys.exit(1)

    lock_raw = subprocess.check_output(["git", "-C", root_str, "cat-file", "-p", f"{local_sha}:.governance/manifest.lock.json"], stderr=subprocess.DEVNULL)
    pkg_raw = subprocess.check_output(["git", "-C", root_str, "cat-file", "-p", f"{local_sha}:.governance/package-manifest.json"], stderr=subprocess.DEVNULL)
    lock = load_strict_json(lock_raw)
    pkg = load_strict_json(pkg_raw)
    pin = lock.get("standard")
    managed = lock.get("managedFiles")
    if (
        not isinstance(pin, dict)
        or pin.get("id") != "wellmanifest/new-project"
        or pin.get("publicationStatus") != "published"
        or not isinstance(managed, dict)
        or managed.get(".governance/package-manifest.json") != hashlib.sha256(pkg_raw).hexdigest()
    ):
        sys.exit(1)

    pkg_files = pkg.get("files")
    if not isinstance(pkg_files, list) or not all(isinstance(row, dict) and isinstance(row.get("target"), str) for row in pkg_files):
        sys.exit(1)
    carriers = {f"project/{ticket}/README.md", f"project/{ticket}/intent.json"}
    allowed = METADATA | {row["target"] for row in pkg_files} | carriers
    tree_raw = subprocess.check_output(["git", "-C", root_str, "ls-tree", "-r", "--name-only", "-z", local_sha], stderr=subprocess.DEVNULL)
    tree_paths = {p for p in tree_raw.decode("utf-8").split("\0") if p}
    if not (carriers <= tree_paths) or not (tree_paths <= allowed):
        sys.exit(1)
except Exception:
    sys.exit(1)
sys.exit(0)
PY
}

refused=0
zero=0000000000000000000000000000000000000000
while read -r local_ref local_sha remote_ref remote_sha; do
  [[ -n "${remote_ref:-}" ]] || continue
  # A deletion removes no delivery content: the writer fence applies only while
  # a live writer holds the delivery, so it is checked as its own operation
  # instead of being refused after the ticket worktree and lease are retired.
  deleting=false
  [[ "${local_sha:-}" == "$zero" ]] && deleting=true
  for ref in "$local_ref" "$remote_ref"; do
    if [[ "$ref" =~ ^refs/heads/(.*/)?ticket[-/][0-9]{3,} ]]; then
      writer_runner="$root/.governance/change_lease_check.py"
      [[ -f "$writer_runner" ]] || writer_runner="$root/scripts/change_lease_check.py"
      if [[ ! -f "$writer_runner" ]]; then
        echo "GOV-CHANGE-LEASE-001: writer-lease checker is missing; restore the managed installation." >&2
        refused=1
      elif [[ "$deleting" == true ]]; then
        if ! python3 -B "$writer_runner" writer-check --root "$root" --operation delete \
          --ref "$ref" --sha "${remote_sha:-}"; then
          refused=1
        fi
      elif ! python3 -B "$writer_runner" writer-check --root "$root" --operation push --ref "$ref"; then
        refused=1
      fi
    fi
  done
  [[ "$allow_target" == true ]] && continue
  while IFS= read -r target; do
    if [[ "$remote_ref" == "refs/heads/$target" ]]; then
      if is_initial_seed_baseline_push "$target" "${local_ref:-}" "${local_sha:-}" "$remote_ref" "${remote_sha:-}"; then
        continue
      fi
      echo "GOV-PUSH-001: direct push to '$target' refused ($local_ref -> $remote_ref)." >&2
      echo "  Push the ticket branch and open a pull request; the validator merges it." >&2
      refused=1
    fi
  done <<< "$targets"
done

exit "$refused"
