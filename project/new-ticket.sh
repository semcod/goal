#!/usr/bin/env bash
# Universal ticket scaffolder for target System X repositories.

set -euo pipefail

TITLE="New Task Ticket"
TITLE_EXPLICIT=false
USERS=""
AGENT="antigravity"
WRITER_ACTOR=""
WRITER_SESSION=""
WRITER_IDENTITY_EXPLICIT=false
SEED_BASELINE_REQUEST=""
SEED_MODE=false
FROM_PLANFILE=""
PLANFILE_SEED_JSON=""

if [[ "${NEW_PROJECT_WRITER_ACTOR+set}" == "set" || "${NEW_PROJECT_WRITER_SESSION+set}" == "set" ]]; then
  WRITER_ACTOR="${NEW_PROJECT_WRITER_ACTOR:-}"
  WRITER_SESSION="${NEW_PROJECT_WRITER_SESSION:-}"
  WRITER_IDENTITY_EXPLICIT=true
fi
WORKSTREAM=""
SCOPE_ARGUMENTS=()
FORCE_NEW=false
ALLOCATION_KEY=""
ALLOCATION_RECEIPT=""
REFRESH_REMOTE=false
TICKET_STORAGE=""
STORE_ROOT=""
STORE_SHA256=""
SNAPSHOT_PROPOSAL=""
SNAPSHOT_MATERIALIZE=""
MIGRATION_AUTHORIZATION=""
MIGRATION_AUTHORIZATION_SHA256=""
RECOVER_REQUEST=""
RECOVERY_HELPER=ticket_recovery
LOCAL_RESTORATION=false
RECOVERY_LEASE_STORE=""
WORKTREE_SLUG=""
WORKTREE_SLUG_EXPLICIT=false
BOOTSTRAP_ADOPTION_DIGEST=""
STANDARD_ADOPTION_PLAN=""
ADOPTION_PROJECTION=""
CALLER_CHECKOUT="$(pwd -P)"
ALLOCATOR_PACKAGE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"

# Work classification for intent/v3. The defaults are the contract's own answer
# for an unclassified new ticket: rule W-CLASS-006 (work-request / maintenance)
# assigns SERVICE and health, and priorityDerivation.serviceDefault is P2.
# Declare --kind/--priority/--origin when the ticket is a defect or new behavior.
KIND="SERVICE"
KIND_EXPLICIT=false
PRIORITY="P2"
PRIORITY_EXPLICIT=false
ORIGIN="health"
ORIGIN_EXPLICIT=false

usage() {
  cat <<'EOF'
Usage: ./project/new-ticket.sh [options]

  -t, --title TITLE       Ticket title
  -a, --agent ID         Agent provider/id used for ai-{ID}.md
      --writer-actor ID Explicit allocating actor (or NEW_PROJECT_WRITER_ACTOR)
      --writer-session ID Explicit session (or NEW_PROJECT_WRITER_SESSION)
      --seed-baseline-request FILE
                          Exact external authority/state for one governance-only unborn seed
  -w, --workstream ID    Required workstream from the governance registry
      --path PATTERN     Repeatable owned implementation scope; persisted in intent
      --from-planfile ID_OR_FILE
                          Seed title, classification, scope, and acceptance criteria read-only from planfile.ticket/v1 (implies --refresh-remote)
  -u, --users IDS        Compatibility input only; human files are not created
  -k, --kind KIND        Work kind; default SERVICE
  -p, --priority P       Work priority; default P2
  -o, --origin ORIGIN    Work origin; default health
      --allocation-key K Stable Supervisor/task correlation for registered mode
      --allocation-receipt FILE
                          Receipt returned by the registered allocator process
      --force-new        Create a new ticket despite an unfinished ticket
      --refresh-remote   Fetch/prune origin before allocating; local refs are used by default
      --storage MODE     files (default) or sqlite; may come from local Git configuration
      --ticket-store-root DIR
                          Installed Registry ticket writer package
      --ticket-store-sha256 SHA
                          Independent digest of the complete writer package
  -h, --help             Show this help
      --snapshot-proposal FILE
                          Reserve a snapshot identity; no writer or approval
      --snapshot-materialize FILE
                          External exact proposal and controller CAS request
      --migration-authorization FILE
                          Protected import grant (materialization only)
      --migration-authorization-sha256 SHA
                          Independently pinned grant digest
      --recover-request FILE
                          Explicit exact-state pre-adoption recovery request
      --restore-request FILE
                          Exact request restoring an already reserved ticket checkout
      --restore-local-request FILE
                          Restore under the explicit live local writer and exact reservation digest
      --recovery-lease-store DIR
                          Existing external local controller store (recovery/restoration)
      --bootstrap-adoption-digest SHA
                          Confirm ownership of exact first scaffold adoption delta
      --standard-adoption-plan FILE
                          Recompute an exact published upgrade plan before local allocation
      --worktree-slug SLUG
                          Canonical linked-worktree slug; defaults to a stable title slug

Accepted classification values come from the work classification contract,
not hardcoded here. The defaults for an unclassified new ticket follow that
contract (rule W-CLASS-006 plus the service priority default); declare the
three explicitly for a defect or new behavior.

Only a human may authorize --force-new. Human-owned user-*.md files must be
created and written by that human or by a trusted intake boundary.
--force-new never bypasses repository work-start admission.
EOF
}

require_value() {
  if [[ $# -lt 2 || -z "${2:-}" ]]; then
    echo "Missing value for $1" >&2
    usage >&2
    exit 2
  fi
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    -t|--title)
      require_value "$@"
      TITLE="$2"
      TITLE_EXPLICIT=true
      shift 2
      ;;
    --from-planfile)
      require_value "$@"
      FROM_PLANFILE="$2"
      shift 2
      ;;
    -u|--users)
      require_value "$@"
      USERS="$2"
      shift 2
      ;;
    -a|--agent)
      require_value "$@"
      AGENT="$2"
      shift 2
      ;;
    --writer-actor)
      require_value "$@"; WRITER_ACTOR="$2"; WRITER_IDENTITY_EXPLICIT=true; shift 2 ;;
    --writer-session)
      require_value "$@"; WRITER_SESSION="$2"; WRITER_IDENTITY_EXPLICIT=true; shift 2 ;;
    --seed-baseline-request)
      require_value "$@"; SEED_BASELINE_REQUEST="$2"; shift 2 ;;
    -w|--workstream)
      require_value "$@"
      WORKSTREAM="$2"
      shift 2
      ;;
    --path)
      require_value "$@"
      SCOPE_ARGUMENTS+=("--path=$2")
      shift 2
      ;;
    -k|--kind)
      require_value "$@"
      KIND="$2"
      KIND_EXPLICIT=true
      shift 2
      ;;
    -p|--priority)
      require_value "$@"
      PRIORITY="$2"
      PRIORITY_EXPLICIT=true
      shift 2
      ;;
    -o|--origin)
      require_value "$@"
      ORIGIN="$2"
      ORIGIN_EXPLICIT=true
      shift 2
      ;;
    --storage)
      require_value "$@"; TICKET_STORAGE="$2"; shift 2 ;;
    --snapshot-proposal)
      require_value "$@"; SNAPSHOT_PROPOSAL="$2"; shift 2 ;;
    --snapshot-materialize)
      require_value "$@"; SNAPSHOT_MATERIALIZE="$2"; shift 2 ;;
    --migration-authorization)
      require_value "$@"; MIGRATION_AUTHORIZATION="$2"; shift 2 ;;
    --migration-authorization-sha256)
      require_value "$@"; MIGRATION_AUTHORIZATION_SHA256="$2"; shift 2 ;;
    --recover-request|--restore-request|--restore-local-request)
      require_value "$@"
      if [[ -n "$RECOVER_REQUEST" ]]; then
        echo "GOV-TICKET-ALLOCATION-003: pass exactly one recovery or restoration request." >&2
        exit 5
      fi
      [[ "$1" != --recover-request ]] && RECOVERY_HELPER=ticket_restoration
      [[ "$1" == --restore-local-request ]] && LOCAL_RESTORATION=true
      RECOVER_REQUEST="$2"; shift 2 ;;
    --recovery-lease-store)
      require_value "$@"; RECOVERY_LEASE_STORE="$2"; shift 2 ;;
    --bootstrap-adoption-digest)
      require_value "$@"; BOOTSTRAP_ADOPTION_DIGEST="$2"; shift 2 ;;
    --standard-adoption-plan)
      require_value "$@"; STANDARD_ADOPTION_PLAN="$2"; shift 2 ;;
    --worktree-slug)
      require_value "$@"; WORKTREE_SLUG="$2"; WORKTREE_SLUG_EXPLICIT=true; shift 2 ;;
    --ticket-store-root)
      require_value "$@"; STORE_ROOT="$2"; shift 2 ;;
    --ticket-store-sha256)
      require_value "$@"; STORE_SHA256="$2"; shift 2 ;;
    --allocation-key)
      require_value "$@"
      ALLOCATION_KEY="$2"
      shift 2
      ;;
    --allocation-receipt)
      require_value "$@"
      ALLOCATION_RECEIPT="$2"
      shift 2
      ;;
    --force-new)
      FORCE_NEW=true
      shift
      ;;
    --refresh-remote)
      REFRESH_REMOTE=true
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ "$TITLE" == *$'\n'* || "$TITLE" == *$'\r'* ]]; then
  echo "Ticket title must fit on one line" >&2
  exit 2
fi
if ! python3 - "$TITLE" <<'PY'
import sys
raise SystemExit(any(ord(character) < 32 or ord(character) == 127 for character in sys.argv[1]))
PY
then
  echo "Ticket title must not contain ASCII control characters" >&2
  exit 2
fi

AGENT="$(printf '%s' "$AGENT" | tr '[:upper:]' '[:lower:]')"
if [[ ! "$AGENT" =~ ^[a-z0-9][a-z0-9._-]*$ ]]; then
  echo "Agent id must match [a-z0-9][a-z0-9._-]*" >&2
  exit 2
fi

if [[ -n "$STANDARD_ADOPTION_PLAN" ]]; then
  STANDARD_ADOPTION_PLAN="$(python3 -B -c 'import os,sys; print(os.path.abspath(sys.argv[1]))' "$STANDARD_ADOPTION_PLAN")"
fi

# Allocation may be requested from a linked checkout, but the clone's primary
# checkout is the only valid authority for admission and canonical layout. Do
# not infer it from $PWD: Git's registered-worktree order is the durable
# observation, and all later relative reads intentionally happen from primary.
PRIMARY_CHECKOUT=""
if git rev-parse --git-dir >/dev/null 2>&1; then
  PRIMARY_CHECKOUT="$(git worktree list --porcelain | sed -n 's/^worktree //p' | sed -n '1p')"
  if [[ -z "$PRIMARY_CHECKOUT" || ! -d "$PRIMARY_CHECKOUT" || -L "$PRIMARY_CHECKOUT" ]]; then
    echo "GOV-TICKET-ALLOCATION-003: registered primary checkout is unavailable or symlinked." >&2
    exit 5
  fi
  PRIMARY_CHECKOUT="$(cd "$PRIMARY_CHECKOUT" && pwd -P)"
  cd "$PRIMARY_CHECKOUT"
fi

TICKET_STORAGE="${TICKET_STORAGE:-$(git config --local --get new-project.ticketStorage 2>/dev/null || true)}"
TICKET_STORAGE="${TICKET_STORAGE:-files}"
if [[ -n "$STANDARD_ADOPTION_PLAN" && ( "$TICKET_STORAGE" != files || "$REFRESH_REMOTE" == true || "$FORCE_NEW" == true || -n "$BOOTSTRAP_ADOPTION_DIGEST" || -n "$SNAPSHOT_PROPOSAL" || -n "$SNAPSHOT_MATERIALIZE" || -n "$MIGRATION_AUTHORIZATION" || -n "$MIGRATION_AUTHORIZATION_SHA256" || -n "$RECOVER_REQUEST" || -n "$RECOVERY_LEASE_STORE" ) ]]; then
  echo "GOV-TICKET-ALLOCATION-003: adoption plans require exclusive local file allocation without bootstrap or recovery overrides." >&2
  exit 5
fi
if [[ "$TICKET_STORAGE" != files && "$TICKET_STORAGE" != sqlite ]]; then
  echo "GOV-TICKET-ALLOCATION-003: unknown ticket storage mode." >&2
  exit 1
fi
# Reject incompatible snapshot inputs before any candidate executable bridge.
if [[ -n "$SNAPSHOT_PROPOSAL" || -n "$SNAPSHOT_MATERIALIZE" || -n "$MIGRATION_AUTHORIZATION" || -n "$MIGRATION_AUTHORIZATION_SHA256" ]]; then
  if [[ "$TICKET_STORAGE" != files || "$REFRESH_REMOTE" == true || "$FORCE_NEW" == true || ${#SCOPE_ARGUMENTS[@]} -ne 0 || -n "$RECOVER_REQUEST" ]]; then
    echo "GOV-TICKET-ALLOCATION-003: snapshot inputs require local file allocation and an exclusive bounded request." >&2
    exit 5
  fi
fi
if [[ -n "$FROM_PLANFILE" && -n "${STANDARD_ADOPTION_PLAN}${RECOVER_REQUEST}${SNAPSHOT_PROPOSAL}${SNAPSHOT_MATERIALIZE}${MIGRATION_AUTHORIZATION}${MIGRATION_AUTHORIZATION_SHA256}${SEED_BASELINE_REQUEST}" ]]; then
  echo "GOV-TICKET-ALLOCATION-003: --from-planfile cannot be combined with adoption, recovery, snapshot, or seed baseline requests." >&2
  exit 5
fi

TICKET_STORAGE_HELPER=""
for candidate in .governance/ticket_storage.py scripts/ticket_storage.py; do
  if [[ -f "$candidate" ]]; then TICKET_STORAGE_HELPER="$candidate"; break; fi
done
if [[ "$TICKET_STORAGE" == sqlite ]]; then
  STORE_ROOT="${STORE_ROOT:-$(git config --local --get new-project.ticketStoreRoot 2>/dev/null || true)}"
  STORE_SHA256="${STORE_SHA256:-$(git config --local --get new-project.ticketStoreSha256 2>/dev/null || true)}"
  if [[ -z "$TICKET_STORAGE_HELPER" || -z "$STORE_ROOT" || -z "$STORE_SHA256" ]]; then
    echo "GOV-TICKET-ALLOCATION-003: SQLite allocation requires the managed bridge and an independently pinned Registry writer." >&2
    exit 1
  fi
  python3 "$TICKET_STORAGE_HELPER" verify --runtime-root "$STORE_ROOT" --runtime-sha256 "$STORE_SHA256"
fi

governance_manifest() {
  local candidate
  if [[ ( -e .governance/manifest.json || -L .governance/manifest.json ) \
     && ( -e governance/manifest.hub.json || -L governance/manifest.hub.json ) ]]; then
    python3 scripts/work_start_check.py --root . --resolve-manifest
    return $?
  fi
  for candidate in .governance/manifest.json .governance/manifest.base.json governance/manifest.hub.json; do
    if [[ -f "$candidate" ]]; then
      printf '%s' "$candidate"
      return 0
    fi
  done
  return 1
}

if ! GOVERNANCE_MANIFEST="$(governance_manifest)"; then
  echo "GOV-MANIFEST-001: governance registry not found; cannot allocate a ticket." >&2
  echo "  remediation: restore .governance/manifest.json in an adopter or governance/manifest.hub.json in the hub." >&2
  exit 1
fi

if ! REGISTRY_VALUES="$(python3 - "$GOVERNANCE_MANIFEST" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    manifest = json.load(stream)
ticket = manifest.get("ticket")
coordination = manifest.get("coordination")
delivery = manifest.get("delivery")
statuses = ticket.get("activeStatuses") if isinstance(ticket, dict) else None
workstreams = coordination.get("workstreams") if isinstance(coordination, dict) else None
targets = delivery.get("targetBranches") if isinstance(delivery, dict) else None
if (
    manifest.get("schema") != "new-project.governance/v2"
    or not isinstance(statuses, list)
    or not statuses
    or any(not isinstance(item, str) or not item for item in statuses)
    or len(statuses) != len(set(statuses))
    or not isinstance(workstreams, dict)
    or not workstreams
    or any(not isinstance(item, str) or not item for item in workstreams)
    or not isinstance(targets, list)
    or len(targets) != 1
    or not isinstance(targets[0], str)
    or not targets[0]
):
    raise SystemExit(1)
for status in statuses:
    print(f"status\t{status}")
for workstream in sorted(workstreams):
    print(f"workstream\t{workstream}")
print(f"target\t{targets[0]}")
PY
)"; then
  echo "GOV-MANIFEST-001: governance registry is invalid: $GOVERNANCE_MANIFEST" >&2
  echo "  remediation: restore a valid governance/v2 ticket and coordination registry." >&2
  exit 1
fi

ACTIVE_STATUSES="$(printf '%s\n' "$REGISTRY_VALUES" | sed -n 's/^status[[:space:]]//p')"
WORKSTREAM_REGISTRY="$(printf '%s\n' "$REGISTRY_VALUES" | sed -n 's/^workstream[[:space:]]//p')"
TARGET_BRANCH="$(printf '%s\n' "$REGISTRY_VALUES" | sed -n 's/^target[[:space:]]//p')"

if [[ -z "$WORKSTREAM" ]]; then
  echo "Workstream is required; choose an id declared in $GOVERNANCE_MANIFEST" >&2
  exit 2
fi

WORKSTREAM="$(printf '%s' "$WORKSTREAM" | tr '[:upper:]' '[:lower:]')"
if [[ ! "$WORKSTREAM" =~ ^[a-z0-9][a-z0-9-]*$ ]]; then
  echo "Workstream id must match [a-z0-9][a-z0-9-]*" >&2
  exit 2
fi
if ! grep -Fxq -- "$WORKSTREAM" <<< "$WORKSTREAM_REGISTRY"; then
  echo "GOV-WORKSTREAM-001: workstream '$WORKSTREAM' is not declared in $GOVERNANCE_MANIFEST." >&2
  echo "  accepted: $(printf '%s' "$WORKSTREAM_REGISTRY" | tr '\n' ' ')" >&2
  exit 1
fi

# Validate caller identity before any reservation, refresh or scaffold effect.
# Provider names and timestamps are not session identity.
if [[ -z "$SNAPSHOT_PROPOSAL$SNAPSHOT_MATERIALIZE$RECOVER_REQUEST" ]]; then
  if [[ "$WRITER_IDENTITY_EXPLICIT" == true ]]; then
    if [[ ! "$WRITER_ACTOR" =~ ^[A-Za-z0-9][A-Za-z0-9._:@/-]{0,159}$ ||
          ! "$WRITER_SESSION" =~ ^[A-Za-z0-9][A-Za-z0-9._:@/-]{0,254}$ ]]; then
      echo "GOV-CHANGE-LEASE-001: allocation requires explicit valid writer actor and session." >&2
      exit 2
    fi
  else
    WRITER_ACTOR="agent:${AGENT}"
    WRITER_SESSION="allocation-$(date -u +"%Y-%m-%dT%H:%M:%SZ")-$$-$(python3 -c 'import secrets; print(secrets.token_hex(4))')"
  fi
fi

if [[ -n "$FROM_PLANFILE" ]]; then
  REFRESH_REMOTE=true
  PLANFILE_ROOT="${PRIMARY_CHECKOUT:-$PWD}"
  if ! PLANFILE_SEED_JSON="$(python3 -B - "$PLANFILE_ROOT" "$CALLER_CHECKOUT" "$FROM_PLANFILE" <<'PYPLANFILESEED'
import json
from pathlib import Path
import re
import sys

root = Path(sys.argv[1]).resolve()
caller = Path(sys.argv[2]).resolve()
selector = sys.argv[3]

MAX_TICKET_BYTES = 2 * 1024 * 1024
MAX_SPRINT_BYTES = 4 * 1024 * 1024
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
HOST_PATH_RE = re.compile(r"(?:^|[\s`'\"(])(?:/home/|/Users/|[A-Za-z]:\\\\)")
TERMINAL_STATUSES = {"done", "closed", "cancelled", "archived"}
PRIORITY_MAP = {
    "critical": "P0",
    "p0": "P0",
    "high": "P1",
    "p1": "P1",
    "normal": "P2",
    "medium": "P2",
    "p2": "P2",
    "low": "P3",
    "p3": "P3",
}


def fail(message: str) -> None:
    print(f"GOV-TICKET-ALLOCATION-003: --from-planfile failed: {message}", file=sys.stderr)
    raise SystemExit(5)


def no_dupes(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key '{key}'")
        result[key] = value
    return result


def read_bounded_regular(path: Path, max_bytes: int, label: str) -> str:
    if path.is_symlink() or not path.is_file():
        fail(f"{label} must be a regular non-symlink file")
    size = path.stat().st_size
    if size <= 0 or size > max_bytes:
        fail(f"{label} size {size} is out of bounds")
    return path.read_text(encoding="utf-8")


def parse_document(path: Path, max_bytes: int, label: str):
    raw = read_bounded_regular(path, max_bytes, label)
    suffix = path.suffix.lower()
    if suffix in (".yaml", ".yml"):
        try:
            import yaml
        except ImportError:
            fail(f"PyYAML is unavailable to read YAML {label}")
        return yaml.safe_load(raw)
    try:
        return json.loads(raw, object_pairs_hook=no_dupes)
    except Exception as exc:
        fail(f"invalid JSON in {label}: {exc}")


def extract_sprint_tickets(doc):
    if not isinstance(doc, dict):
        return None
    if isinstance(doc.get("data"), dict):
        sprint = doc["data"].get("sprint")
    else:
        sprint = doc.get("sprint")
    if isinstance(sprint, dict) and isinstance(sprint.get("tickets"), dict):
        return sprint["tickets"]
    return None


def resolve_explicit_file(sel: str) -> Path | None:
    raw = Path(sel)
    candidates = [raw] if raw.is_absolute() else [caller / raw, root / raw]
    looks_like_file = (
        "/" in sel
        or "\\" in sel
        or sel.lower().endswith((".json", ".yaml", ".yml"))
    )
    for candidate in candidates:
        if candidate.is_symlink():
            fail("explicit planfile path must not be a symlink")
        if candidate.exists():
            if not candidate.is_file():
                fail("explicit planfile path must be a regular file")
            return candidate
    if looks_like_file:
        fail(f"planfile document not found: {sel}")
    return None


explicit_path = resolve_explicit_file(selector)
expected_id = None
ticket_obj = None

if explicit_path is not None:
    doc = parse_document(explicit_path, MAX_TICKET_BYTES, explicit_path.name)
    tickets_map = extract_sprint_tickets(doc)
    if tickets_map is not None:
        if len(tickets_map) != 1:
            fail("explicit sprint file must contain exactly one ticket or specify ticket id")
        only_id, ticket_obj = next(iter(tickets_map.items()))
        expected_id = only_id
    else:
        ticket_obj = doc
else:
    if not ID_RE.fullmatch(selector):
        fail("ticket identifier format is invalid")
    expected_id = selector
    planfile_dir = root / ".planfile"
    if planfile_dir.is_symlink() or not planfile_dir.is_dir():
        fail(".planfile directory is missing or invalid")
    sprints_dir = planfile_dir / "sprints"
    fast_candidates = []
    if sprints_dir.is_dir() and not sprints_dir.is_symlink():
        for name in ("current.yaml.fast.json", "backlog.yaml.fast.json"):
            p = sprints_dir / name
            if p.exists() or p.is_symlink():
                fast_candidates.append(p)
        seen = {p.name for p in fast_candidates}
        for p in sorted(sprints_dir.glob("*.yaml.fast.json")):
            if p.name not in seen:
                fast_candidates.append(p)
    found = []
    for p in fast_candidates:
        doc = parse_document(p, MAX_SPRINT_BYTES, p.name)
        tmap = extract_sprint_tickets(doc)
        if tmap is not None and selector in tmap:
            found.append((p.name, tmap[selector]))
    ticket_json = planfile_dir / "tickets" / f"{selector}.json"
    if ticket_json.exists() or ticket_json.is_symlink():
        found.append((ticket_json.name, parse_document(ticket_json, MAX_TICKET_BYTES, ticket_json.name)))
    if not found and sprints_dir.is_dir() and not sprints_dir.is_symlink():
        yaml_candidates = [
            sprints_dir / n for n in ("current.yaml", "backlog.yaml") if (sprints_dir / n).exists()
        ]
        seen_y = {p.name for p in yaml_candidates}
        for p in sorted(sprints_dir.glob("*.yaml")):
            if p.name not in seen_y:
                yaml_candidates.append(p)
        for p in yaml_candidates:
            doc = parse_document(p, MAX_SPRINT_BYTES, p.name)
            tmap = extract_sprint_tickets(doc)
            if tmap is not None and selector in tmap:
                found.append((p.name, tmap[selector]))
    if not found:
        fail(f"ticket '{selector}' was not found in .planfile")
    canonicals = {json.dumps(item, sort_keys=True, ensure_ascii=True) for _, item in found}
    if len(canonicals) > 1:
        fail(f"conflicting definitions for ticket '{selector}' across .planfile files")
    ticket_obj = found[0][1]

if not isinstance(ticket_obj, dict):
    fail("ticket payload must be a mapping")

version = ticket_obj.get("contract_version") or ticket_obj.get("schema")
if version != "planfile.ticket/v1":
    fail(f"unsupported contract_version '{version}'; expected 'planfile.ticket/v1'")

ticket_id = ticket_obj.get("id")
if not isinstance(ticket_id, str) or not ID_RE.fullmatch(ticket_id):
    fail("ticket id is missing or invalid")
if expected_id is not None and ticket_id != expected_id:
    fail(f"ticket id mismatch: expected '{expected_id}', got '{ticket_id}'")

status_val = ticket_obj.get("status")
if isinstance(status_val, str) and status_val.strip().lower() in TERMINAL_STATUSES:
    fail(f"ticket '{ticket_id}' has terminal status '{status_val}'")

title = ticket_obj.get("name") or ticket_obj.get("title")
if not isinstance(title, str):
    fail("ticket name/title is required")
title = title.strip()
if not title or "\n" in title or "\r" in title or any(ord(c) < 32 or ord(c) == 127 for c in title):
    fail("ticket title must be a non-empty single-line string without control characters")

labels_raw = ticket_obj.get("labels", [])
if not isinstance(labels_raw, list) or any(not isinstance(x, str) for x in labels_raw):
    fail("labels must be a list of strings")
labels = [x.strip().lower() for x in labels_raw if x.strip()]

classification = ticket_obj.get("classification")
if classification is not None:
    if not isinstance(classification, dict):
        fail("classification must be a mapping")
    kind = classification.get("kind")
    priority = classification.get("priority")
    origin = classification.get("origin")
    if kind not in {"BUG", "FEATURE", "SERVICE"} or priority not in {"P0", "P1", "P2", "P3"} or origin not in {"regression", "requested", "health"}:
        fail("invalid classification values in planfile ticket")
else:
    raw_prio = ticket_obj.get("priority")
    if raw_prio is None:
        prio_label = next((lb.removeprefix("priority-") for lb in labels if lb.startswith("priority-")), None)
        raw_prio = prio_label if prio_label is not None else "normal"
    if not isinstance(raw_prio, str) or raw_prio.strip().lower() not in PRIORITY_MAP:
        fail(f"unrecognized ticket priority '{raw_prio}'")
    priority = PRIORITY_MAP[raw_prio.strip().lower()]

    type_hint = ticket_obj.get("kind") or ticket_obj.get("type")
    if isinstance(type_hint, str) and type_hint.strip():
        hint_l = type_hint.strip().lower()
    else:
        hint_l = ""
    tokens = set(labels) | ({hint_l} if hint_l else set())
    if tokens & {"bug", "defect", "regression", "fix"} or title.lower().startswith("fix"):
        kind, origin = "BUG", "regression"
    elif tokens & {"feature", "enhancement", "ux"} or title.lower().startswith(("add ", "feat")):
        kind, origin = "FEATURE", "requested"
    else:
        kind, origin = "SERVICE", "health"

raw_files = []
for key in ("files", "allowedPaths"):
    val = ticket_obj.get(key)
    if val is not None:
        if not isinstance(val, list) or any(not isinstance(item, str) for item in val):
            fail(f"'{key}' must be a list of strings")
        raw_files.extend(val)

validated_files = []
for raw_path in raw_files:
    if (
        not raw_path
        or "\\" in raw_path
        or raw_path.startswith(("/", "!"))
        or ":" in raw_path
        or any(part in {"", ".", ".."} for part in raw_path.split("/"))
    ):
        fail(f"unsafe or non-canonical file path '{raw_path}'")
    if raw_path not in validated_files:
        validated_files.append(raw_path)

raw_acs = ticket_obj.get("acceptance_criteria")
if raw_acs is not None and (not isinstance(raw_acs, list) or any(not isinstance(x, str) for x in raw_acs)):
    fail("acceptance_criteria must be a list of strings")
acs = []
for item in (raw_acs or []):
    cleaned = " ".join(item.split())
    if not cleaned:
        continue
    if any(ord(c) < 32 or ord(c) == 127 for c in cleaned):
        fail("acceptance criteria contain control characters")
    if HOST_PATH_RE.search(cleaned):
        continue
    if cleaned not in acs:
        acs.append(cleaned)

if not acs and isinstance(ticket_obj.get("description"), str):
    in_section = False
    for line in ticket_obj["description"].splitlines():
        stripped = line.strip()
        low = stripped.lower()
        if re.match(r"^(?:#{1,4}\s*)?acceptance(?:\s+criteria)?\s*:?$", low):
            in_section = True
            continue
        if in_section:
            if stripped.startswith("#") or stripped.startswith("---"):
                break
            m = re.match(r"^-\s*(?:\[[ xX]\]\s*)?(.+)$", stripped)
            if m:
                cleaned = " ".join(m.group(1).split())
                if cleaned and not any(ord(c) < 32 or ord(c) == 127 for c in cleaned) and not HOST_PATH_RE.search(cleaned):
                    if cleaned not in acs:
                        acs.append(cleaned)

issue_url = None
sync_obj = ticket_obj.get("sync")
if isinstance(sync_obj, dict) and isinstance(sync_obj.get("github"), dict):
    cand_url = sync_obj["github"].get("url")
    if isinstance(cand_url, str) and re.fullmatch(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/issues/[0-9]+", cand_url):
        issue_url = cand_url

print(json.dumps({
    "id": ticket_id,
    "title": title,
    "kind": kind,
    "priority": priority,
    "origin": origin,
    "files": validated_files,
    "acceptanceCriteria": acs,
    "issueUrl": issue_url,
}, ensure_ascii=True))
PYPLANFILESEED
  )"; then
    exit 5
  fi
  IFS=$'\t' read -r seeded_kind seeded_priority seeded_origin <<< "$(python3 -B -c 'import json,sys; d=json.load(sys.stdin); print(d["kind"]+"\t"+d["priority"]+"\t"+d["origin"])' <<< "$PLANFILE_SEED_JSON")"
  if [[ "$TITLE_EXPLICIT" != true ]]; then
    TITLE="$(python3 -B -c 'import json,sys; sys.stdout.write(json.load(sys.stdin)["title"])' <<< "$PLANFILE_SEED_JSON")"
  fi
  [[ "$KIND_EXPLICIT" != true ]] && KIND="$seeded_kind"
  [[ "$PRIORITY_EXPLICIT" != true ]] && PRIORITY="$seeded_priority"
  [[ "$ORIGIN_EXPLICIT" != true ]] && ORIGIN="$seeded_origin"
  mapfile -t seeded_files < <(python3 -B -c 'import json,sys; print("\n".join(json.load(sys.stdin)["files"]))' <<< "$PLANFILE_SEED_JSON")
  for seeded_file in "${seeded_files[@]}"; do
    [[ -n "$seeded_file" ]] || continue
    already_present=false
    for existing_arg in "${SCOPE_ARGUMENTS[@]}"; do
      if [[ "$existing_arg" == "--path=$seeded_file" ]]; then
        already_present=true
        break
      fi
    done
    [[ "$already_present" == true ]] || SCOPE_ARGUMENTS+=("--path=$seeded_file")
  done
fi

is_active_ticket() {
  local directory="$1" resolver status arguments=() runner=() candidates=()
  if [[ "$TICKET_STORAGE" != sqlite ]]; then
    [[ -f "$directory/README.md" ]] || return 1
  fi
  candidates=(.governance/ticket_activity.py scripts/ticket_activity.py)
  if [[ -n "$STANDARD_ADOPTION_PLAN" ]]; then
    candidates+=("$ALLOCATOR_PACKAGE_ROOT/scripts/ticket_activity.py")
  fi
  for resolver in "${candidates[@]}"; do
    [[ -f "$resolver" && ! -L "$resolver" ]] && break
  done
  if [[ ! -f "$resolver" || -L "$resolver" ]]; then
    echo "GOV-TICKET-ACTIVITY-001: managed ticket activity resolver is missing." >&2
    echo "  remediation: restore the complete pinned governance package before allocating." >&2
    exit 1
  fi
  while IFS= read -r status; do
    arguments+=(--active-status "$status")
  done <<< "$ACTIVE_STATUSES"
  if [[ "$TICKET_STORAGE" == sqlite ]]; then
    runner=(python3 "$TICKET_STORAGE_HELPER" active --root "$PWD" --ticket "${directory##*/}")
  else
    runner=(python3 "$resolver" --root . resolve --ticket-dir "$directory")
  fi
  if "${runner[@]}" "${arguments[@]}" >/dev/null; then
    status=0
  else
    status=$?
  fi
  case "$status" in
    0) return 0 ;;
    1) return 1 ;;
    *) exit 1 ;;
  esac
}

# The dimension vocabularies live in the work classification contract, which is
# shipped to targets as .governance/ and kept at governance/ in the hub. Reading
# them keeps this script from drifting away from the contract it must satisfy.
classification_dsl() {
  local candidate
  for candidate in .governance/work-classification.dsl.json governance/work-classification.dsl.json; do
    if [[ -f "$candidate" ]]; then
      printf '%s' "$candidate"
      return 0
    fi
  done
  return 1
}

require_classification_value() {
  local dimension="$1" value="$2" dsl
  if ! dsl="$(classification_dsl)"; then
    echo "GOV-CLASS-000: work classification contract not found; cannot validate --$dimension." >&2
    echo "  remediation: restore .governance/work-classification.dsl.json from the pinned package." >&2
    exit 1
  fi
  local allowed
  if ! allowed="$(python3 -c 'import json,sys
data = json.load(open(sys.argv[1]))
values = data["dimensions"][sys.argv[2]]
print("\n".join(values))
raise SystemExit(0 if sys.argv[3] in values else 1)' "$dsl" "$dimension" "$value")"; then
    echo "GOV-CLASS-001: '$value' is not a declared $dimension in $dsl." >&2
    echo "  accepted: $(printf '%s' "$allowed" | tr '\n' ' ')" >&2
    exit 1
  fi
}

normalize_kind_alias() {
  case "$KIND" in
    [Rr][Ee][Pp][Aa][Ii][Rr])
      echo "GOV-CLASS-001: '$KIND' is a lifecycle action, not a work kind; using BUG. Pass --kind BUG to make the classification explicit." >&2
      KIND=BUG
      ;;
  esac
}

normalize_kind_alias
require_classification_value kind "$KIND"
require_classification_value priority "$PRIORITY"
require_classification_value origin "$ORIGIN"

# The incoming immutable package owns its verifier; the plan never names code.
# Old adopters invoke this published source package's native allocator from
# their primary checkout. A partial installed package is not a fallback.
verify_standard_adoption() {
  local runtime="$ALLOCATOR_PACKAGE_ROOT/scripts/create_adoption_lock.py"
  if [[ ! -f "$runtime" || -L "$runtime" ]]; then
    echo "GOV-TICKET-ALLOCATION-003: adoption allocation requires the complete immutable source package." >&2
    return 5
  fi
  python3 -B - "$runtime" "$STANDARD_ADOPTION_PLAN" "$PWD" "$WORKSTREAM" "${SCOPE_ARGUMENTS[@]}" <<'PYADOPTION'
import importlib.util, json, sys
from pathlib import Path
runtime, plan_path, root, workstream, *scope = sys.argv[1:]
spec = importlib.util.spec_from_file_location("native_adoption_plan", runtime)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
plan = module.verify_allocation_plan(Path(plan_path), Path(root), workstream,
    [argument.removeprefix("--path=") for argument in scope] or None)
print(json.dumps({key: plan[key] for key in ("allowedPaths", "delivery", "digest")}))
PYADOPTION
}

# Validate the explicit scope before any identity reservation or registered
# allocation request. The same argv is used for admission and both stores.
if [[ -n "$STANDARD_ADOPTION_PLAN" ]]; then
  if ! ADOPTION_PROJECTION="$(verify_standard_adoption)"; then
    echo "GOV-TICKET-ALLOCATION-003: adoption allocation proof is invalid; preserve the target and recompute the exact published plan." >&2
    exit 5
  fi
  if [[ -z "$TICKET_STORAGE_HELPER" && -f "$ALLOCATOR_PACKAGE_ROOT/scripts/ticket_storage.py" && ! -L "$ALLOCATOR_PACKAGE_ROOT/scripts/ticket_storage.py" ]]; then
    TICKET_STORAGE_HELPER="$ALLOCATOR_PACKAGE_ROOT/scripts/ticket_storage.py"
  fi
  mapfile -t adoption_paths < <(python3 -B -c 'import json,sys; print("\n".join(json.load(sys.stdin)["allowedPaths"]))' <<< "$ADOPTION_PROJECTION")
  SCOPE_ARGUMENTS=()
  for adoption_path in "${adoption_paths[@]}"; do SCOPE_ARGUMENTS+=("--path=$adoption_path"); done
elif (( ${#SCOPE_ARGUMENTS[@]} )); then
  if [[ -z "$TICKET_STORAGE_HELPER" ]]; then
    echo "GOV-WORK-START-001: explicit scope requires the managed ticket storage bridge." >&2
    exit 3
  fi
  scope_bootstrap_arguments=()
  if [[ -n "$BOOTSTRAP_ADOPTION_DIGEST" ]]; then
    scope_bootstrap_arguments+=(--bootstrap-adoption-digest "$BOOTSTRAP_ADOPTION_DIGEST")
  fi
  if ! python3 "$TICKET_STORAGE_HELPER" scope --root "$PWD" --workstream "$WORKSTREAM" \
    "${scope_bootstrap_arguments[@]}" "${SCOPE_ARGUMENTS[@]}" >/dev/null; then
    if [[ -n "$FROM_PLANFILE" ]]; then
      echo "GOV-TICKET-ALLOCATION-003: --from-planfile scope rejected by workstream '$WORKSTREAM'." >&2
      exit 5
    fi
    exit 3
  fi
fi

allocation_config() {
  local candidate
  for candidate in .governance/ticket-allocation.json governance/ticket-allocation.json; do
    if [[ -f "$candidate" ]]; then
      printf '%s' "$candidate"
      return 0
    fi
  done
  return 1
}

allocation_runtime() {
  local candidate candidates=()
  if [[ -n "$SNAPSHOT_PROPOSAL" || -n "$SNAPSHOT_MATERIALIZE" || -n "$MIGRATION_AUTHORIZATION" || -n "$MIGRATION_AUTHORIZATION_SHA256" ]]; then
    for candidate in "$ALLOCATOR_PACKAGE_ROOT/scripts/ticket_allocation.py" "$ALLOCATOR_PACKAGE_ROOT/.governance/ticket_allocation.py"; do
      if [[ -f "$candidate" ]]; then printf '%s' "$candidate"; return 0; fi
    done
    return 1
  fi
  candidates=(.governance/ticket_allocation.py scripts/ticket_allocation.py)
  if [[ -n "$STANDARD_ADOPTION_PLAN" ]]; then
    candidates+=("$ALLOCATOR_PACKAGE_ROOT/scripts/ticket_allocation.py")
  fi
  for candidate in "${candidates[@]}"; do
    if [[ -f "$candidate" && ! -L "$candidate" ]]; then
      printf '%s' "$(cd "$(dirname "$candidate")" && pwd -P)/$(basename "$candidate")"
      return 0
    fi
  done
  return 1
}

ALLOCATION_MODE="local-single-clone"
ALLOCATION_CONFIG=""
ALLOCATION_RUNTIME=""
if ALLOCATION_CONFIG="$(allocation_config)"; then
  if ! ALLOCATION_RUNTIME="$(allocation_runtime)"; then
    echo "GOV-TICKET-ALLOCATION-003: ticket allocation policy exists but its managed validator is missing." >&2
    echo "  remediation: restore the complete pinned governance package before allocating." >&2
    exit 5
  fi
  if ! ALLOCATION_MODE="$(python3 "$ALLOCATION_RUNTIME" mode --config "$ALLOCATION_CONFIG")"; then
    echo "  remediation: restore a valid managed ticket-allocation/v1 policy." >&2
    exit 5
  fi
fi
if [[ -n "$PRIMARY_CHECKOUT" && -z "$ALLOCATION_RUNTIME" ]]; then
  ALLOCATION_RUNTIME="$(allocation_runtime || true)"
fi
if [[ "$ALLOCATION_MODE" == "local-single-clone" && ( -n "$ALLOCATION_KEY" || -n "$ALLOCATION_RECEIPT" ) ]]; then
  echo "GOV-TICKET-ALLOCATION-003: registered allocation inputs are forbidden in local-single-clone mode." >&2
  echo "  remediation: remove the inputs or adopt a registered allocator policy." >&2
  exit 5
fi

if [[ -n "$SEED_BASELINE_REQUEST" ]]; then
  if [[ "$ALLOCATION_MODE" != local-single-clone || "$TICKET_STORAGE" != files \
      || -z "$PRIMARY_CHECKOUT" || "$WRITER_IDENTITY_EXPLICIT" != true \
      || -n "$RECOVER_REQUEST" || -n "$STANDARD_ADOPTION_PLAN" \
      || "$REFRESH_REMOTE" == true || "$FORCE_NEW" == true ]]; then
    echo "GOV-TICKET-ALLOCATION-003: seed requires explicit local file allocation and writer identity only." >&2
    exit 5
  fi
  SEED_RUNNER="$PRIMARY_CHECKOUT/.governance/seed_baseline.py"
  python3 -B "$SEED_RUNNER" preflight --root "$PRIMARY_CHECKOUT" \
    --request "$SEED_BASELINE_REQUEST" --actor "$WRITER_ACTOR" --session "$WRITER_SESSION"
  SEED_MODE=true
fi
if [[ -n "$STANDARD_ADOPTION_PLAN" && "$ALLOCATION_MODE" != local-single-clone ]]; then
  echo "GOV-TICKET-ALLOCATION-003: adoption plans do not support registered allocation." >&2
  exit 5
fi

if [[ -n "$BOOTSTRAP_ADOPTION_DIGEST" ]]; then
  if [[ ! "$BOOTSTRAP_ADOPTION_DIGEST" =~ ^[0-9a-f]{64}$ || "$TICKET_STORAGE" != files || "$ALLOCATION_MODE" != local-single-clone || "$REFRESH_REMOTE" == true || "$FORCE_NEW" == true || ${#SCOPE_ARGUMENTS[@]} -eq 0 || -n "$RECOVER_REQUEST$SNAPSHOT_PROPOSAL$SNAPSHOT_MATERIALIZE$MIGRATION_AUTHORIZATION$MIGRATION_AUTHORIZATION_SHA256" ]]; then
    echo "GOV-WORK-START-001: bootstrap acknowledgement requires exclusive first bounded file allocation." >&2
    exit 3
  fi
fi
if [[ -n "$TICKET_STORAGE_HELPER" && -f "$TICKET_STORAGE_HELPER" ]]; then
  # Keep the validated bridge for metadata rendering after entering the new
  # checkout; its base may not yet contain native governance.
  TICKET_STORAGE_HELPER="$(cd "$(dirname "$TICKET_STORAGE_HELPER")" && pwd -P)/$(basename "$TICKET_STORAGE_HELPER")"
fi

# Serialize allocation across every worktree sharing this clone. The high-water
# mark reserves a number even before its ticket is committed and therefore
# remains visible when another worktree cannot see the new directory.
if [[ -n "$SNAPSHOT_PROPOSAL" || -n "$SNAPSHOT_MATERIALIZE" || -n "$MIGRATION_AUTHORIZATION" || -n "$MIGRATION_AUTHORIZATION_SHA256" ]]; then
  if [[ "$TICKET_STORAGE" != files || "$ALLOCATION_MODE" != local-single-clone || "$REFRESH_REMOTE" == true || "$FORCE_NEW" == true || ${#SCOPE_ARGUMENTS[@]} -ne 0 || -n "$RECOVER_REQUEST" || ( -n "$SNAPSHOT_PROPOSAL" && -n "$SNAPSHOT_MATERIALIZE" ) ]]; then
    echo "GOV-TICKET-ALLOCATION-003: snapshot inputs require local file allocation and an exclusive bounded request." >&2
    exit 5
  fi
  snapshot_arguments=(--root "$CALLER_CHECKOUT" --workstream "$WORKSTREAM")
  if [[ -n "$SNAPSHOT_PROPOSAL" ]]; then
    if [[ -n "$RECOVERY_LEASE_STORE" || -n "$MIGRATION_AUTHORIZATION" || -n "$MIGRATION_AUTHORIZATION_SHA256" ]]; then
      echo "GOV-TICKET-ALLOCATION-003: proposal reservation has no authority inputs." >&2
      exit 5
    fi
    snapshot_arguments+=(--prepare "$SNAPSHOT_PROPOSAL")
  elif [[ -n "$SNAPSHOT_MATERIALIZE" && -n "$RECOVERY_LEASE_STORE" && -n "$MIGRATION_AUTHORIZATION" && -n "$MIGRATION_AUTHORIZATION_SHA256" ]]; then
    snapshot_arguments+=(--materialize "$SNAPSHOT_MATERIALIZE" --lease-store "$RECOVERY_LEASE_STORE" --authorization "$MIGRATION_AUTHORIZATION" --authorization-sha256 "$MIGRATION_AUTHORIZATION_SHA256")
  else
    echo "GOV-TICKET-ALLOCATION-003: incomplete protected materialization inputs." >&2
    exit 5
  fi
  cd "$CALLER_CHECKOUT"
  for candidate in "$ALLOCATOR_PACKAGE_ROOT/scripts/snapshot_allocation.py" "$ALLOCATOR_PACKAGE_ROOT/.governance/snapshot_allocation.py"; do
    if [[ -f "$candidate" ]]; then
      exec python3 "$candidate" "${snapshot_arguments[@]}"
    fi
  done
  echo "GOV-TICKET-ALLOCATION-003: restore the managed snapshot allocator." >&2
  exit 5
fi

if [[ -n "$RECOVER_REQUEST" || -n "$RECOVERY_LEASE_STORE" ]]; then
  if [[ -z "$RECOVER_REQUEST" || "$TICKET_STORAGE" != files || "$ALLOCATION_MODE" != local-single-clone || "$REFRESH_REMOTE" == true || "$FORCE_NEW" == true || ${#SCOPE_ARGUMENTS[@]} -ne 0 ]] \
      || { [[ "$LOCAL_RESTORATION" == false ]] && [[ -z "$RECOVERY_LEASE_STORE" ]]; } \
      || { [[ "$LOCAL_RESTORATION" == true ]] && [[ -n "$RECOVERY_LEASE_STORE" || "$WRITER_IDENTITY_EXPLICIT" != true || -z "$WRITER_ACTOR" || -z "$WRITER_SESSION" ]]; }; then
    echo "GOV-TICKET-ALLOCATION-003: recovery requires both inputs, file storage and local allocation; scope comes only from the bound request." >&2
    exit 5
  fi
  # Recovery is deliberately different from normal allocation: its request
  # binds an already-existing canonical linked checkout. Resolve normal
  # allocation from primary, but execute this bounded recovery at the caller
  # checkout so its exact ticket branch and managed helper remain available.
  # Restoration re-registers an already reserved identity whose checkout is
  # lost; it shares these inputs and exclusions but never reserves a number.
  cd "$CALLER_CHECKOUT"
  restoration_authority=(--lease-store "$RECOVERY_LEASE_STORE")
  if [[ "$LOCAL_RESTORATION" == true ]]; then
    restoration_authority=(--local-reservation --actor "$WRITER_ACTOR" --session "$WRITER_SESSION")
  fi
  for candidate in ".governance/$RECOVERY_HELPER.py" "scripts/$RECOVERY_HELPER.py"; do
    if [[ -f "$candidate" ]]; then
      exec python3 "$candidate" --root . --request "$RECOVER_REQUEST" "${restoration_authority[@]}" --workstream "$WORKSTREAM"
    fi
  done
  echo "GOV-TICKET-ALLOCATION-003: restore the managed recovery helper." >&2
  exit 5
fi

# Fail before clone locking, identity reservation or worktree creation when
# the host cannot provide race-resistant directory-relative lease writes.
if [[ "$TICKET_STORAGE" != sqlite ]]; then
  python3 - <<'PY_LEASE_CAPABILITIES'
import os
if (not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY")
        or os.open not in os.supports_dir_fd or os.mkdir not in os.supports_dir_fd):
    raise SystemExit("GOV-TICKET-ALLOCATION-003: race-resistant lease creation is unsupported on this host")
PY_LEASE_CAPABILITIES
fi

allocation_lock=""
allocation_state=""
release_allocation_lock() {
  if [[ -n "$allocation_lock" ]]; then
    rmdir "$allocation_lock" 2>/dev/null || true
  fi
}
if git_common_dir="$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null)"; then
  allocation_lock="$git_common_dir/new-project-ticket-allocation.lock"
  allocation_state="$git_common_dir/new-project-ticket-high-water"
  if ! mkdir "$allocation_lock" 2>/dev/null; then
    echo "GOV-TICKET-LOCK-001: another ticket allocation is active in this clone." >&2
    echo "  remediation: wait for it to finish; remove a stale lock only after confirming no allocator is running." >&2
    exit 4
  fi
  trap release_allocation_lock EXIT
  trap 'exit 130' INT
  trap 'exit 143' TERM
fi

# Remote refresh is explicit. The start check below uses only observed refs.
if [[ "$REFRESH_REMOTE" == true ]] \
  && git rev-parse --git-dir >/dev/null 2>&1 \
  && git remote get-url origin >/dev/null 2>&1; then
  if ! git fetch --prune origin '+refs/heads/*:refs/remotes/origin/*' >/dev/null 2>&1; then
    echo "GOV-TICKET-LOCK-004: remote ticket refs could not be refreshed safely." >&2
    echo "  remediation: restore origin connectivity and retry, or omit --refresh-remote and rely on local refs plus protected merge collision detection." >&2
    exit 4
  fi
fi

# Before reserving an ID or contacting the registered allocator, inspect all
# registered worktrees and local branches, not just this checkout's ticket.
# The clone allocation lock covers this observation and the identity effect;
# it is NOT a writer lease. Recheck admission and fencing before development.
# Unborn/non-Git bootstrap has no branch history yet and retains seed behavior.
if [[ -n "$STANDARD_ADOPTION_PLAN" ]]; then
  if ! rechecked_projection="$(verify_standard_adoption)"; then
    echo "GOV-TICKET-ALLOCATION-003: adoption allocation proof changed under the clone lock." >&2
    exit 5
  fi
  if [[ "$rechecked_projection" != "$ADOPTION_PROJECTION" ]]; then
    echo "GOV-TICKET-ALLOCATION-003: adoption plan changed before reservation." >&2
    exit 5
  fi
fi
if git rev-parse --verify HEAD >/dev/null 2>&1; then
  start_runtime=""
  start_candidates=(.governance/work_start_check.py scripts/work_start_check.py)
  if [[ -n "$STANDARD_ADOPTION_PLAN" ]]; then
    start_candidates+=("$ALLOCATOR_PACKAGE_ROOT/scripts/work_start_check.py")
  fi
  for candidate in "${start_candidates[@]}"; do
    if [[ -f "$candidate" && ! -L "$candidate" ]]; then
      start_runtime="$candidate"
      break
    fi
  done
  if [[ -z "$start_runtime" ]]; then
    echo "GOV-WORK-START-001: managed work-start checker is missing; restore the complete pinned package." >&2
    exit 3
  fi
  bootstrap_arguments=()
  if [[ -n "$BOOTSTRAP_ADOPTION_DIGEST" ]]; then
    bootstrap_arguments+=(--bootstrap-adoption-digest "$BOOTSTRAP_ADOPTION_DIGEST")
  fi
  if ! start_report="$(python3 "$start_runtime" --root . --workstream "$WORKSTREAM" --storage "$TICKET_STORAGE" "${SCOPE_ARGUMENTS[@]}" "${bootstrap_arguments[@]}" --allocation-check)"; then
    printf '%s\n' "$start_report" >&2
    echo "GOV-WORK-START-001: reuse, assist, hand off or serialize existing work before new allocation; preserve all checkouts." >&2
    exit 3
  fi
fi

# A ticket number taken on a branch is invisible on disk in another worktree.
# Consult every local and fetched remote branch known to this clone.
# During exact first native adoption (--bootstrap-adoption-digest), preserved
# historical ticket branches may predate committed project/ticket-* trees, so
# also include canonical ticket numbers from preserved historical ticket refs.
refs_highest() {
  local highest_ref=0 ref number decimal
  while read -r ref; do
    [[ -n "$ref" ]] || continue
    if [[ -n "$BOOTSTRAP_ADOPTION_DIGEST" ]] \
      && [[ "$ref" =~ ^refs/(heads|remotes/[^/]+)/ticket/([0-9]{3,})-[a-z0-9]+(-[a-z0-9]+)*$ ]]; then
      decimal=$((10#${BASH_REMATCH[2]}))
      (( decimal > highest_ref )) && highest_ref=$decimal
    fi
    while read -r number; do
      decimal=$((10#$number))
      (( decimal > highest_ref )) && highest_ref=$decimal
    done < <(
      git ls-tree -d -r --name-only "$ref" -- project 2>/dev/null \
        | sed -nE 's|^project/ticket-([0-9]+)$|\1|p'
    )
  done < <(git for-each-ref --format='%(refname)' refs/heads refs/remotes 2>/dev/null)
  printf '%s' "$highest_ref"
}

# Terminal receipt registries in git-common-dir record merged/closed tickets
# that may predate committed project/ticket-* directories on the target branch
# (for example after standard adoption). Keep the high-water floor above every
# validated ticket-NNN identity recorded there so allocation never reuses a
# terminal ticket number that governance_check.py resolves as inactive.
terminal_receipts_highest() {
  local resolver candidates=()
  if [[ -n "$STANDARD_ADOPTION_PLAN" && -n "${ALLOCATOR_PACKAGE_ROOT:-}" ]]; then
    candidates=("$ALLOCATOR_PACKAGE_ROOT/scripts/ticket_activity.py")
  fi
  candidates+=(.governance/ticket_activity.py scripts/ticket_activity.py)
  for resolver in "${candidates[@]}"; do
    [[ -f "$resolver" && ! -L "$resolver" ]] && break
  done
  if [[ ! -f "$resolver" || -L "$resolver" ]]; then
    printf '0'
    return 0
  fi
  PYTHONDONTWRITEBYTECODE=1 python3 - "$resolver" <<'PYRECEIPTS'
import importlib.util
import re
import sys
from pathlib import Path

root = Path.cwd()
resolver = Path(sys.argv[1])
spec = importlib.util.spec_from_file_location("new_project_ticket_activity", resolver)
if spec is None or spec.loader is None:
    print("GOV-TICKET-LOCK-002: managed ticket activity resolver could not be loaded.", file=sys.stderr)
    sys.exit(4)
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
try:
    policy = module.load_policy(root)
except module.ActivityPolicyMissing:
    print("0")
    sys.exit(0)
except module.ActivityError as error:
    print(f"GOV-TICKET-LOCK-002: ticket activity policy is invalid: {error}", file=sys.stderr)
    sys.exit(4)
try:
    path = module.registry_path(root, policy)
    if not path.exists():
        print("0")
        sys.exit(0)
    grouped = module._registry_receipts_by_ticket(root, path)
except module.ActivityError as error:
    print(f"GOV-TICKET-LOCK-002: terminal receipt registry is invalid: {error}", file=sys.stderr)
    sys.exit(4)
highest = 0
for ticket in grouped:
    match = re.fullmatch(r"ticket-([0-9]+)", ticket)
    if match:
        number = int(match.group(1))
        if number > highest:
            highest = number
print(highest)
PYRECEIPTS
}

highest=0
conflicting_ticket=""
current_branch="$(git symbolic-ref --quiet --short HEAD 2>/dev/null || true)"
if [[ "$current_branch" =~ ticket[-/]([0-9]{3,}) ]]; then
  current_ticket="project/ticket-${BASH_REMATCH[1]}"
  if is_active_ticket "$current_ticket"; then
    conflicting_ticket="$current_ticket"
  fi
fi
if git rev-parse --git-dir >/dev/null 2>&1; then
  highest="$(refs_highest)"
  if [[ -n "$TICKET_STORAGE_HELPER" ]]; then
    database_highest="$(python3 "$TICKET_STORAGE_HELPER" highest --root "$PWD")"
    (( database_highest > highest )) && highest=$database_highest
  fi
  if [[ -n "$allocation_state" && -f "$allocation_state" ]]; then
    read -r reserved_highest < "$allocation_state"
    if [[ ! "$reserved_highest" =~ ^[0-9]+$ ]]; then
      echo "GOV-TICKET-LOCK-002: ticket allocation state is invalid." >&2
      exit 4
    fi
    reserved_decimal=$((10#$reserved_highest))
    (( reserved_decimal > highest )) && highest=$reserved_decimal
  fi
  receipts_highest="$(terminal_receipts_highest)"
  if [[ ! "$receipts_highest" =~ ^[0-9]+$ ]]; then
    echo "GOV-TICKET-LOCK-002: terminal receipt high-water calculation failed." >&2
    exit 4
  fi
  receipts_decimal=$((10#$receipts_highest))
  (( receipts_decimal > highest )) && highest=$receipts_decimal
fi
if [[ -d project ]]; then
  for dir in project/ticket-*; do
    [[ -d "$dir" ]] || continue
    number="${dir##*-}"
    [[ "$number" =~ ^[0-9]+$ ]] || continue
    decimal=$((10#$number))
    (( decimal > highest )) && highest=$decimal
    if [[ -z "$current_branch" ]] && is_active_ticket "$dir"; then
      active_workstream="$(sed -nE 's/^[[:space:]]*"workstream"[[:space:]]*:[[:space:]]*"([a-z0-9-]+)".*/\1/p' "$dir/intent.json" 2>/dev/null | head -n 1)"
      if [[ -z "$active_workstream" || "$active_workstream" == "unresolved" || "$WORKSTREAM" == "unresolved" || "$active_workstream" == "$WORKSTREAM" ]]; then
        conflicting_ticket="$dir"
      fi
    fi
  done
fi

if [[ -n "$conflicting_ticket" && "$FORCE_NEW" != true ]]; then
  echo "Active ticket conflicts with workstream '$WORKSTREAM': $conflicting_ticket" >&2
  echo "Continue it, or return to the default branch before allocating a distinct workstream." >&2
  exit 3
fi

if [[ "$ALLOCATION_MODE" == "registered" ]]; then
  if [[ -z "$ALLOCATION_KEY" ]]; then
    echo "GOV-TICKET-ALLOCATION-003: registered mode requires --allocation-key from the Supervisor correlation." >&2
    echo "  remediation: retry with the stable task correlation; never invent a local sequence." >&2
    exit 5
  fi
  if ! origin_url="$(git config --get remote.origin.url 2>/dev/null)"; then
    echo "GOV-TICKET-ALLOCATION-003: registered mode requires a canonical origin repository." >&2
    exit 5
  fi
  if ! repository_ref="$(python3 "$ALLOCATION_RUNTIME" repository-ref --url "$origin_url")"; then
    exit 5
  fi
  allocation_arguments=(
    --config "$ALLOCATION_CONFIG"
    --repository-ref "$repository_ref"
    --allocation-key "$ALLOCATION_KEY"
    --title "$TITLE"
    --agent "$AGENT"
    --workstream "$WORKSTREAM"
    --kind "$KIND"
    --priority "$PRIORITY"
    --origin "$ORIGIN"
  )
  if [[ -z "$ALLOCATION_RECEIPT" ]]; then
    echo "GOV-TICKET-ALLOCATION-003: registered allocation receipt is required; submit this request to the configured process URI." >&2
    python3 "$ALLOCATION_RUNTIME" request "${allocation_arguments[@]}"
    exit 5
  fi
  if ! ticket_num="$(python3 "$ALLOCATION_RUNTIME" validate "${allocation_arguments[@]}" --receipt "$ALLOCATION_RECEIPT")"; then
    echo "  remediation: obtain a fresh receipt from the configured process URI for this exact request." >&2
    exit 5
  fi
  next_num=$((10#$ticket_num))
  if (( next_num <= highest )); then
    echo "GOV-TICKET-ALLOCATION-004: registered ticket $ticket_num is already visible in repository state." >&2
    echo "  remediation: continue the existing claim or request a fresh fenced allocation; do not recreate or rename it." >&2
    exit 5
  fi
else
  next_num=$((highest + 1))
  ticket_num="$(printf '%03d' "$next_num")"
fi
ticket_num="$(printf '%03d' "$next_num")"
ticket_id="ticket-$ticket_num"
ticket_dir="project/$ticket_id"
timestamp="$(date -u +"%Y-%m-%dT%H:%M:%SZ")"
date_only="${timestamp%%T*}"

reserve_ticket_number() {
  [[ -n "$allocation_state" ]] || return 0
  allocation_state_tmp="$allocation_state.$$"
  printf '%s\n' "$next_num" > "$allocation_state_tmp"
  mv "$allocation_state_tmp" "$allocation_state"
}

if [[ "$TICKET_STORAGE" == sqlite ]]; then
  # Retain the existing private clone counter for older allocators. Ticket
  # contents and revisions are stored only in SQLite, never in this cache.
  reserve_ticket_number
  python3 "$TICKET_STORAGE_HELPER" create --root "$PWD" --ticket "$ticket_id" \
    --title "$TITLE" --workstream "$WORKSTREAM" --kind "$KIND" --priority "$PRIORITY" --origin "$ORIGIN" \
    --allocation-key "${ALLOCATION_KEY:-local:$ticket_id}" \
    --runtime-root "$STORE_ROOT" --runtime-sha256 "$STORE_SHA256" "${SCOPE_ARGUMENTS[@]}"
  exit 0
fi

resolve_worktree_slug() {
  local max_slug_len
  # change-lease.schema.json bounds leaseId ("allocation-${ticket_id}-${WORKTREE_SLUG}") to 160 chars.
  max_slug_len=$((160 - ${#ticket_id} - 12))
  if (( max_slug_len < 1 )); then
    echo "GOV-TICKET-ALLOCATION-003: ticket identifier '$ticket_id' leaves no budget for a 160-character leaseId." >&2
    exit 5
  fi
  if [[ "$WORKTREE_SLUG_EXPLICIT" != true && -z "$WORKTREE_SLUG" ]]; then
    WORKTREE_SLUG="$(printf '%s' "$TITLE" | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9]+/-/g; s/^-+//; s/-+$//')"
    if (( ${#WORKTREE_SLUG} > max_slug_len )); then
      WORKTREE_SLUG="$(python3 - "$WORKTREE_SLUG" "$max_slug_len" <<'PYSLUG'
import hashlib, sys
slug = sys.argv[1]
budget = int(sys.argv[2])
suffix = hashlib.sha256(slug.encode("utf-8")).hexdigest()[:8]
prefix_budget = budget - len(suffix) - 1
if prefix_budget >= 1:
    prefix = slug[:prefix_budget].rstrip("-")
    print(f"{prefix}-{suffix}" if prefix else suffix[:budget])
else:
    print(suffix[:budget])
PYSLUG
)"
    fi
  fi
  if [[ ! "$WORKTREE_SLUG" =~ ^[a-z0-9]+(-[a-z0-9]+)*$ ]]; then
    echo "GOV-TICKET-ALLOCATION-003: --worktree-slug must contain lowercase ASCII words separated by hyphens." >&2
    exit 5
  fi
  if (( ${#ticket_id} + 12 + ${#WORKTREE_SLUG} > 160 )); then
    echo "GOV-TICKET-ALLOCATION-003: derived leaseId 'allocation-${ticket_id}-${WORKTREE_SLUG}' exceeds schema maxLength 160; pass a shorter --worktree-slug (at most ${max_slug_len} chars)." >&2
    exit 5
  fi
}

WORKTREE_PATH=""
LEASE_PATH=""
if [[ -n "$PRIMARY_CHECKOUT" && "$SEED_MODE" != true ]]; then
  # Filesystem-backed ticket content must never be materialized in the primary
  # checkout. Plan and verify the exact v5 path before reserving identity;
  # after reservation every later failure remains observable for recovery.
  resolve_worktree_slug

  WORKTREE_CONTRACT=""
  worktree_candidates=(.governance/worktree_path_check.py subprojects/worktrees/conformance.py)
  if [[ -n "$STANDARD_ADOPTION_PLAN" ]]; then
    worktree_candidates+=("$ALLOCATOR_PACKAGE_ROOT/subprojects/worktrees/conformance.py")
  fi
  for candidate in "${worktree_candidates[@]}"; do
    if [[ -f "$candidate" && ! -L "$candidate" ]]; then
      WORKTREE_CONTRACT="$(cd "$(dirname "$candidate")" && pwd -P)/$(basename "$candidate")"
      break
    fi
  done
  if [[ -z "$WORKTREE_CONTRACT" ]]; then
    echo "GOV-TICKET-ALLOCATION-003: Worktrees v5 conformance checker is missing." >&2
    exit 5
  fi
  if ! probe="$(python3 "$WORKTREE_CONTRACT" feature-probe --from-worktree "$PRIMARY_CHECKOUT")"; then
    echo "GOV-TICKET-ALLOCATION-003: unable to probe Git Worktrees v5 support." >&2
    exit 5
  fi
  if ! python3 -c 'import json,sys; raise SystemExit(0 if json.load(sys.stdin).get("supported") is True else 1)' <<< "$probe"; then
    echo "GOV-TICKET-ALLOCATION-003: Git 2.51+ with relative worktree add and repair support is required." >&2
    exit 5
  fi
  # The mandatory work-start check above rejects overlapping dirty changes
  # and reservations. With an explicit admitted scope, unrelated primary
  # changes are preserved: the new worktree starts from the committed base.
  # Without a bounded scope, retain the conservative dirty-primary refusal.
  if (( ${#SCOPE_ARGUMENTS[@]} == 0 )) \
      && [[ -n "$(git -C "$PRIMARY_CHECKOUT" status --porcelain=v1 --untracked-files=all)" ]]; then
    echo "GOV-TICKET-ALLOCATION-003: dirty primary requires an explicit disjoint --path scope admitted by work-start; preserve existing changes." >&2
    exit 5
  fi
  observe_primary_base() {
    local branch head target remote
    branch="$(git -C "$PRIMARY_CHECKOUT" symbolic-ref --quiet HEAD 2>/dev/null)" || return 1
    head="$(git -C "$PRIMARY_CHECKOUT" rev-parse --verify 'HEAD^{commit}')" || return 1
    target="$(git -C "$PRIMARY_CHECKOUT" rev-parse --verify "refs/heads/$TARGET_BRANCH^{commit}")" || return 1
    remote="$(git -C "$PRIMARY_CHECKOUT" rev-parse --verify "refs/remotes/origin/$TARGET_BRANCH^{commit}" 2>/dev/null || true)"
    [[ "$head" == "$target" ]] || return 1
    if [[ "$branch" != "refs/heads/$TARGET_BRANCH" ]]; then
      # A named alias is safe only with a complete, identical observed target.
      # This does not refresh refs, switch primary or release active scope.
      [[ "$branch" == refs/heads/* && "$remote" == "$head" ]] || return 1
    fi
    printf '%s\t%s\t%s\t%s\n' "$branch" "$head" "$target" "$remote"
  }
  if ! primary_base_observation="$(observe_primary_base)"; then
    echo "GOV-TICKET-ALLOCATION-003: primary must be on $TARGET_BRANCH or a named alias exactly matching local and origin target commits." >&2
    exit 5
  fi
  local_base="$(cut -f2 <<< "$primary_base_observation")"
  refreshed_remote="$(cut -f4 <<< "$primary_base_observation")"
  base_sha="$local_base"
  if [[ "$REFRESH_REMOTE" == true && -n "$refreshed_remote" \
        && "$refreshed_remote" != "$local_base" ]] \
      && git -C "$PRIMARY_CHECKOUT" merge-base --is-ancestor \
           "$local_base" "$refreshed_remote"; then
    # Explicit refresh means a strictly newer fetched origin target is
    # authoritative for a brand-new delivery. Local-only commits are preserved:
    # an ahead or diverged local main keeps its commit as the base (GOV-TICKET-
    # ALLOCATION-003 / #751).
    base_sha="$refreshed_remote"
  fi
  # Leases bind the canonical owner/repository identity; path planning binds a
  # separate local label that never becomes repositoryRef.
  origin_url="$(git -C "$PRIMARY_CHECKOUT" config --get remote.origin.url 2>/dev/null || true)"
  if [[ -n "$origin_url" && -n "$ALLOCATION_RUNTIME" ]]; then
    canonical_origin="$(python3 "$ALLOCATION_RUNTIME" repository-ref --url "$origin_url" 2>/dev/null || true)"
  else
    canonical_origin=""
  fi
  if [[ -n "$canonical_origin" ]]; then
    repository_ref="$(python3 - "$canonical_origin" <<'PY'
from urllib.parse import urlparse
import sys
value = urlparse(sys.argv[1])
parts = value.path.strip('/').split('/')
if len(parts) == 2 and value.netloc and all(part not in ('', '.', '..') for part in parts):
    print('/'.join(parts))
PY
)"
  else
    repository_ref=""
  fi
  if [[ -z "${repository_ref:-}" ]]; then
    repository_ref="local/$(python3 - "$PRIMARY_CHECKOUT" <<'PY'
import hashlib
from pathlib import Path
import sys
print(hashlib.sha256(str(Path(sys.argv[1]).resolve(strict=True)).encode('utf-8')).hexdigest())
PY
)" || exit 5
  fi
  layout_repository_name="$(basename "$PRIMARY_CHECKOUT")"
  if ! layout="$(python3 "$WORKTREE_CONTRACT" plan --repository "$layout_repository_name" \
      --repository-name "$layout_repository_name" --ticket "$ticket_id" \
      --slug "$WORKTREE_SLUG" --from-worktree "$PRIMARY_CHECKOUT" \
      --path-style "$(python3 -c 'import os; print("windows" if os.name == "nt" else "posix")')")"; then
    echo "GOV-TICKET-ALLOCATION-003: canonical Worktrees v5 layout could not be planned." >&2
    exit 5
  fi
  if ! python3 "$WORKTREE_CONTRACT" validate - --check-filesystem <<< "$layout" >/dev/null; then
    echo "GOV-TICKET-ALLOCATION-003: canonical worktree or lease path is unsafe." >&2
    exit 5
  fi
  mapfile -t layout_values < <(python3 -c '
import json, sys
value = json.load(sys.stdin)
for key in ("branch", "worktreePath", "leasePath"):
    # Bash mapfile requires LF delimiters even with native Windows Python.
    sys.stdout.buffer.write((value[key] + "\n").encode("utf-8"))
' <<< "$layout")
  WORKTREE_BRANCH="${layout_values[0]:-}"
  WORKTREE_PATH="${layout_values[1]:-}"
  LEASE_PATH="${layout_values[2]:-}"
  branch_exists=false
  if git -C "$PRIMARY_CHECKOUT" show-ref --verify --quiet "refs/heads/$WORKTREE_BRANCH"; then
    branch_exists=true
  fi
  if [[ -z "$WORKTREE_BRANCH" || -z "$WORKTREE_PATH" || -z "$LEASE_PATH" \
      || -e "$WORKTREE_PATH" || -e "$LEASE_PATH" \
      || "$branch_exists" == true ]]; then
    echo "GOV-TICKET-ALLOCATION-004: canonical ticket identity is already present or invalid." >&2
    exit 5
  fi

  if [[ -n "$STANDARD_ADOPTION_PLAN" && "$(verify_standard_adoption)" != "$ADOPTION_PROJECTION" ]]; then
    echo "GOV-TICKET-ALLOCATION-003: adoption plan changed at the identity boundary." >&2
    exit 5
  fi
  if ! rechecked_primary_base="$(observe_primary_base)" \
      || [[ "$rechecked_primary_base" != "$primary_base_observation" ]]; then
    echo "GOV-TICKET-ALLOCATION-003: primary branch or target changed before ticket reservation." >&2
    exit 5
  fi
  if [[ ( "$base_sha" != "$local_base" || -n "$FROM_PLANFILE" ) && "$TICKET_STORAGE" == files && "$SEED_MODE" != true \
      && -z "$STANDARD_ADOPTION_PLAN" && -z "$BOOTSTRAP_ADOPTION_DIGEST" \
      && ${#SCOPE_ARGUMENTS[@]} -gt 0 ]]; then
    if ! python3 -B - "$PRIMARY_CHECKOUT" "$base_sha" "$local_base" "$WORKSTREAM" "$TICKET_STORAGE_HELPER" "${SCOPE_ARGUMENTS[@]}" <<'PYREFRESHEDSCOPE'
import json
from pathlib import Path
import re
import subprocess
import sys

primary = Path(sys.argv[1]).resolve()
base_sha, local_base, workstream, helper_path = sys.argv[2:6]
raw_paths = [arg.removeprefix("--path=") for arg in sys.argv[6:]]

helper_dir = (
    Path(helper_path).resolve().parent
    if helper_path and Path(helper_path).is_file()
    else (primary / ".governance" if (primary / ".governance/work_start_check.py").is_file() else primary / "scripts")
)
sys.path.insert(0, str(helper_dir))

from governance_check import pattern_covered_by
from ticket_storage import integration_required_violations, ownership_hint
from work_start_check import WELLMAN_SCAFFOLD_VERSION_RE, material, patterns


def fail(message):
    qualifier = "refreshed target" if base_sha != local_base else "target"
    print(f"GOV-TICKET-ALLOCATION-003: {qualifier} {base_sha} rejects requested scope: {message}", file=sys.stderr)
    raise SystemExit(5)


def no_dupes(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def read_blob(rel):
    entry = subprocess.check_output(
        ["git", "-C", str(primary), "ls-tree", "-z", base_sha, "--", rel],
        stderr=subprocess.DEVNULL,
    )
    rows = [row for row in entry.split(b"\0") if row]
    if not rows:
        return None
    if len(rows) != 1 or b"\t" not in rows[0]:
        fail(f"invalid manifest entry at {rel}")
    meta, path_bytes = rows[0].split(b"\t", 1)
    parts = meta.decode("ascii").split(" ")
    if len(parts) != 3 or parts[0] not in ("100644", "100755") or parts[1] != "blob" or path_bytes.decode("utf-8") != rel:
        fail(f"non-regular manifest entry at {rel}")
    raw = subprocess.check_output(["git", "-C", str(primary), "cat-file", "blob", parts[2]], stderr=subprocess.DEVNULL)
    return json.loads(raw.decode("utf-8"), object_pairs_hook=no_dupes)


try:
    if any(
        not isinstance(raw, str)
        or not raw
        or "\\" in raw
        or raw.startswith(("/", "!"))
        or ":" in raw
        or any(part in {"", ".", ".."} for part in raw.split("/"))
        for raw in raw_paths
    ):
        fail("canonical repository-relative scope required")
    scope = patterns(raw_paths)
    if not scope or any(any(part in {"", ".", ".."} for part in path.split("/")) for path in scope):
        fail("canonical repository-relative scope required")
    if not material(scope):
        fail("scope has no implementation path; ticket tracking files alone are not material work")

    projection = read_blob(".governance/manifest.json")
    adopter_base = read_blob(".governance/manifest.base.json")
    hub = read_blob("governance/manifest.hub.json")

    if projection is not None and hub is not None:
        standard = projection.get("standard") if isinstance(projection, dict) else None
        origin_res = subprocess.run(
            ["git", "-C", str(primary), "config", "--local", "--get-all", "remote.origin.url"],
            capture_output=True, text=True, check=False,
        )
        origins = [line.strip() for line in origin_res.stdout.splitlines() if line.strip()]
        allowed_origins = {
            f"{prefix}wellmanifest/new-project{suffix}"
            for prefix in ("https://github.com/", "git@github.com:", "ssh://git@github.com/")
            for suffix in ("", ".git")
        }
        if (
            not isinstance(projection, dict)
            or set(projection) != {"schema", "standard"}
            or projection.get("schema") != "wellmanifest.manifest/v1"
            or not isinstance(standard, dict)
            or set(standard) != {"id", "version"}
            or standard.get("id") != "profile:baseline"
            or not isinstance(standard.get("version"), str)
            or not WELLMAN_SCAFFOLD_VERSION_RE.fullmatch(standard["version"])
            or adopter_base is not None
            or len(origins) != 1
            or origins[0] not in allowed_origins
        ):
            fail("ambiguous hub and adopter manifests")
        hub_std = hub.get("standard") if isinstance(hub, dict) else None
        if (
            not isinstance(hub, dict)
            or hub.get("schema") != "new-project.governance/v2"
            or not isinstance(hub_std, dict)
            or hub_std.get("id") != "wellmanifest/new-project"
        ):
            fail("unexpected governance hub identity")
        manifest = hub
    else:
        manifest = projection if projection is not None else (adopter_base if adopter_base is not None else hub)

    workstreams = manifest.get("coordination", {}).get("workstreams") if isinstance(manifest, dict) else None
    if not isinstance(manifest, dict) or manifest.get("schema") != "new-project.governance/v2" or not isinstance(workstreams, dict):
        fail("invalid governance manifest at refreshed target")
    if workstream not in workstreams or not isinstance(workstreams[workstream], dict):
        fail(f"unknown workstream '{workstream}'")
    owned = patterns(workstreams[workstream].get("ownedPaths", []))
    unowned = [path for path in scope if not any(pattern_covered_by(path, owner) for owner in owned)]
    integration_blocked = integration_required_violations(manifest, workstream, scope)
    rejected = list(dict.fromkeys([*unowned, *integration_blocked]))
    if rejected:
        fail(ownership_hint(manifest, workstream, rejected))
except SystemExit:
    raise
except Exception as error:
    fail(str(error))
PYREFRESHEDSCOPE
    then
      exit 5
    fi
  fi
  reserve_ticket_number
  if ! git -C "$PRIMARY_CHECKOUT" worktree add --relative-paths -b "$WORKTREE_BRANCH" "$WORKTREE_PATH" "$base_sha"; then
    echo "GOV-TICKET-ALLOCATION-004: ticket number remains reserved; preserve and reconcile the failed worktree allocation." >&2
    exit 5
  fi
  cd "$WORKTREE_PATH"
  ticket_dir="project/$ticket_id"
fi

ticket_parent="$(dirname "$ticket_dir")"
if [[ "$ticket_parent" != "." ]]; then
  if [[ -L "$ticket_parent" || ( -e "$ticket_parent" && ! -d "$ticket_parent" ) ]]; then
    echo "GOV-TICKET-LOCK-003: ticket directory already exists or cannot be created: $ticket_dir" >&2
    exit 4
  fi
  mkdir -p "$ticket_parent"
fi

if ! mkdir "$ticket_dir" 2>/dev/null; then
  echo "GOV-TICKET-LOCK-003: ticket directory already exists or cannot be created: $ticket_dir" >&2
  exit 4
fi
reserve_ticket_number

escape_sed() {
  local value="$1"
  value="${value//\\/\\\\}"
  value="${value//&/\\&}"
  value="${value//|/\\|}"
  printf '%s' "$value"
}

render_template() {
  local source="$1"
  local target="$2"
  sed \
    -e "s|{TICKET_ID}|$(escape_sed "$ticket_id")|g" \
    -e "s|{NNN}|$(escape_sed "$ticket_num")|g" \
    -e "s|{SHORT_TITLE}|$(escape_sed "$TITLE")|g" \
    -e "s|{TIMESTAMP}|$(escape_sed "$timestamp")|g" \
    -e "s|{YYYY-MM-DD}|$(escape_sed "$date_only")|g" \
    -e "s|{OWNER_NAME}|unresolved:human|g" \
    -e "s|{PROVIDER}|$(escape_sed "$AGENT")|g" \
    -e "s|{WORKSTREAM}|$(escape_sed "$WORKSTREAM")|g" \
    "$source" > "$target"
}

json_escape() {
  # JSON escaping is syntax, not title interpretation. ASCII output preserves
  # Unicode scalars without depending on the host's stdout encoding.
  python3 -c 'import json, sys; print(json.dumps(sys.argv[1])[1:-1], end="")' "$1"
}

render_json_template() {
  local source="$1"
  local target="$2"
  sed \
    -e "s|{TICKET_ID}|$(escape_sed "$(json_escape "$ticket_id")")|g" \
    -e "s|{NNN}|$(escape_sed "$(json_escape "$ticket_num")")|g" \
    -e "s|{SHORT_TITLE}|$(escape_sed "$(json_escape "$TITLE")")|g" \
    -e "s|{TIMESTAMP}|$(escape_sed "$(json_escape "$timestamp")")|g" \
    -e "s|{YYYY-MM-DD}|$(escape_sed "$(json_escape "$date_only")")|g" \
    -e "s|{PROVIDER}|$(escape_sed "$(json_escape "$AGENT")")|g" \
    -e "s|{WORKSTREAM}|$(escape_sed "$(json_escape "$WORKSTREAM")")|g" \
    -e "s|{KIND}|$(escape_sed "$(json_escape "$KIND")")|g" \
    -e "s|{PRIORITY}|$(escape_sed "$(json_escape "$PRIORITY")")|g" \
    -e "s|{ORIGIN}|$(escape_sed "$(json_escape "$ORIGIN")")|g" \
    "$source" > "$target"
}

if [[ -f template/files/ticket.template.md ]]; then
  render_template template/files/ticket.template.md "$ticket_dir/README.md"
else
  cat > "$ticket_dir/README.md" <<EOF
# Ticket $ticket_num: $TITLE

- **ID**: $ticket_id
- **Owner**: unresolved:human
- **Status**: IN_PROGRESS
- **Workflow state**: EDIT
- **Created**: $date_only

## Goal and scope

To be completed from human-owned input.

## Acceptance criteria

- [ ] AC-01: Scope is approved by a human owner.

## Tracking boundary

This directory contains the minimal reviewed intent. Optional participant prose
and raw command logs are not required delivery output.
EOF
fi

if [[ -n "$PLANFILE_SEED_JSON" ]]; then
  python3 -B - "$ticket_dir/README.md" "$PLANFILE_SEED_JSON" <<'PYSEEDREADME'
import json
from pathlib import Path
import re
import sys

readme_path = Path(sys.argv[1])
seed = json.loads(sys.argv[2])
text = readme_path.read_text(encoding="utf-8")

goal_note = f"Seeded read-only from Planfile ticket `{seed['id']}`"
if seed.get("issueUrl"):
    goal_note += f" ({seed['issueUrl']})"
goal_note += "."
text = text.replace("To be completed from human-owned input.", goal_note)
text = text.replace("{Jasny opis celu biznesowego i zakresu prac}", goal_note)

acs = seed.get("acceptanceCriteria") or [
    f"Satisfy Planfile ticket {seed['id']} and pass ./project/governance-check.sh."
]
ac_lines = "\n".join(f"- [ ] AC-{idx:02d}: {ac}" for idx, ac in enumerate(acs, start=1))
text = text.replace("- [ ] AC-01: Scope is approved by a human owner.", ac_lines)
text = re.sub(
    r"- \[ \] AC-01: \{Kryterium 1\}\n- \[ \] AC-02: \{Kryterium 2\}",
    ac_lines,
    text,
)
readme_path.write_text(text, encoding="utf-8")
PYSEEDREADME
fi
if [[ -f template/files/intent.template.json ]]; then
  render_json_template template/files/intent.template.json "$ticket_dir/intent.json"
else
  cat > "$ticket_dir/intent.json" <<EOF
{
  "schema": "new-project.intent/v3",
  "ticket": "$(json_escape "$ticket_id")",
  "summary": "$(json_escape "$TITLE")",
  "workstream": "$(json_escape "$WORKSTREAM")",
  "classification": {
    "kind": "$(json_escape "$KIND")",
    "priority": "$(json_escape "$PRIORITY")",
    "origin": "$(json_escape "$ORIGIN")"
  },
  "allowedPaths": ["project/$(json_escape "$ticket_id")/**", "TODO.md", "project/TICKETS.md"],
  "forbiddenPaths": ["project/ticket-*/user-*.md"],
  "stacks": [],
  "dependsOn": [],
  "conflictsWith": [],
  "integrationTicket": null
}
EOF
fi

if (( ${#SCOPE_ARGUMENTS[@]} )); then
  if [[ -n "$STANDARD_ADOPTION_PLAN" ]]; then
    # Full accepted delivery is written BEFORE native reservation hashes.
    python3 -B - "$ticket_dir/intent.json" "$ticket_id" "$WORKSTREAM" "$ADOPTION_PROJECTION" <<'PYADOPTIONINTENT'
import json, sys
from pathlib import Path
path, ticket, workstream, raw = sys.argv[1:]
projection = json.loads(raw)
intent = json.loads(Path(path).read_text())
if intent["ticket"] != ticket or intent["workstream"] != workstream:
    raise SystemExit("allocated adoption identity mismatch")
intent["allowedPaths"] = [f"project/{ticket}/**", "TODO.md", "project/TICKETS.md", *projection["allowedPaths"]]
intent["delivery"] = projection["delivery"]
Path(path).write_text(json.dumps(intent, indent=2) + "\n")
PYADOPTIONINTENT
  elif [[ -n "$BOOTSTRAP_ADOPTION_DIGEST" || ! -f .governance/manifest.base.json ]]; then
    # The identical scope was validated against primary before reservation.
    # Only generated ticket metadata is written here, never adoption/source.
    python3 - "$ticket_dir/intent.json" "$ticket_id" "$WORKSTREAM" "${SCOPE_ARGUMENTS[@]}" <<'PYBOOT'
import json, sys
from pathlib import Path
path = Path(sys.argv[1])
intent = json.loads(path.read_text())
if intent["ticket"] != sys.argv[2] or intent["workstream"] != sys.argv[3]:
    raise SystemExit("allocated intent identity mismatch")
intent["allowedPaths"] = list(dict.fromkeys([
    f'project/{sys.argv[2]}/**', 'TODO.md', 'project/TICKETS.md',
    *[arg.removeprefix("--path=") for arg in sys.argv[4:]]
]))
path.write_text(json.dumps(intent, indent=2) + "\n")
PYBOOT
  else
    python3 "$TICKET_STORAGE_HELPER" scope --root "$PWD" --workstream "$WORKSTREAM" \
      --ticket "$ticket_id" "${SCOPE_ARGUMENTS[@]}" >/dev/null
  fi
fi

if [[ -z "$STANDARD_ADOPTION_PLAN" && -n "${base_sha:-}" ]]; then
  # When manifest.delivery.requiredForImplementation is enabled, omitting the
  # delivery key forces every newly allocated ticket into GOV-DELIVERY-001 before
  # any implementation diff can be validated. Seed a bounded, schema-valid
  # delivery scaffold from allocation inputs before lease planHash computation.
  python3 -B - "$ticket_dir/intent.json" "$GOVERNANCE_MANIFEST" "$ticket_id" "$WORKSTREAM" "$TARGET_BRANCH" "$TITLE" "$base_sha" "$PLANFILE_SEED_JSON" <<'PYDELIVERYSKELETON'
import json
from pathlib import Path
import re
import sys

intent_path, manifest_path, ticket_id, workstream, target_branch, title, base_sha = sys.argv[1:8]
seed_raw = sys.argv[8] if len(sys.argv) > 8 else ""
if re.fullmatch(r"[0-9a-f]{40}", base_sha) is None:
    raise SystemExit(0)
manifest_file = Path(manifest_path)
if not manifest_file.is_file():
    raise SystemExit(0)
manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
policy = manifest.get("delivery")
required_fields = {
    "allowedComplexityClasses",
    "maxActiveMinutes",
    "maxImplementationFiles",
    "maxAffectedComponents",
    "maxPublicInterfaceChanges",
    "maxRuntimeDependencies",
}
if not (
    isinstance(policy, dict)
    and policy.get("requiredForImplementation") is True
    and required_fields <= set(policy)
    and isinstance(policy["allowedComplexityClasses"], list)
    and policy["allowedComplexityClasses"]
):
    raise SystemExit(0)
intent_file = Path(intent_path)
intent = json.loads(intent_file.read_text(encoding="utf-8"))
if "delivery" in intent:
    raise SystemExit(0)

classes = policy["allowedComplexityClasses"]
complexity = "XS" if "XS" in classes else classes[0]
profile = policy.get("profiles", {}).get(complexity, {})
if not isinstance(profile, dict):
    profile = {}
budget_fields = (
    "maxImplementationFiles",
    "maxAffectedComponents",
    "maxPublicInterfaceChanges",
    "maxRuntimeDependencies",
)
budgets = {}
for field in budget_fields:
    base_val = int(policy[field])
    prof_val = profile.get(field)
    budgets[field] = min(base_val, prof_val) if isinstance(prof_val, int) and not isinstance(prof_val, bool) else base_val

estimated_minutes = max(1, min(10, int(policy["maxActiveMinutes"])))
governance_only = {
    f"project/{ticket_id}/**",
    "TODO.md",
    "project/TICKETS.md",
    ".governance/standard-adoption.json",
    "config/artifact-registry.json",
}
for entry in manifest.get("governancePaths", []):
    if isinstance(entry, str) and entry:
        governance_only.add(entry)

material_paths = [
    path for path in intent.get("allowedPaths", [])
    if isinstance(path, str) and path and path not in governance_only
]
if material_paths:
    components = [{"name": workstream, "paths": material_paths}]
else:
    components = [{"name": "unscoped", "paths": [f"project/{ticket_id}/unscoped-pending-plan/**"]}]

intent["delivery"] = {
    "acceptedBaseSha": base_sha,
    "targetBranch": target_branch,
    "outcome": title,
    "nonGoals": ["Out-of-scope changes outside the declared ticket paths."],
    "complexity": complexity,
    "estimatedMinutes": estimated_minutes,
    "budgets": budgets,
    "architecture": {
        "status": "accepted",
        "decision": f"Bounded delivery scaffold for {ticket_id} ({workstream}); refine before implementation if scope expands.",
        "components": components,
        "responsibilityChanges": False,
        "interfaceChanges": [],
        "dataChanges": [],
        "ui": {"impact": "none", "states": [], "evidence": []},
        "rollback": f"Restore accepted base {base_sha}; revert pull request if verification fails.",
    },
    "runtimeDependencies": [],
    "validation": (
        [
            {
                "criterion": f"AC-{idx:02d}",
                "commands": ["./project/governance-check.sh"],
                "evidence": f"{ac} (verified with governance gate).",
            }
            for idx, ac in enumerate(json.loads(seed_raw).get("acceptanceCriteria") or [], start=1)
        ]
        if seed_raw and (json.loads(seed_raw).get("acceptanceCriteria") or [])
        else [
            {
                "criterion": "AC-01",
                "commands": ["./project/governance-check.sh"],
                "evidence": "Governance gate and targeted ticket verification pass.",
            }
        ]
    ),
}
intent_file.write_text(json.dumps(intent, indent=2) + "\n", encoding="utf-8")
PYDELIVERYSKELETON
fi

if [[ "$TICKET_STORAGE" != "sqlite" ]]; then
  # Assess the actual declared scope before writer-reservation hashes are made.
  # The external product is advisory; its absence is recorded in the README.
  # Helpers older than the radar subcommand must degrade to the same advisory
  # marker instead of failing the allocation (forward compatibility).
  if [[ -n "$TICKET_STORAGE_HELPER" ]]; then
    if ! python3 -B "$TICKET_STORAGE_HELPER" radar --root "$PWD" --ticket "$ticket_id" 2>/dev/null; then
      echo "ticket-radar advisory: storage helper declined the assessment; README records it." >&2
      cat >> "$ticket_dir/README.md" <<'RADAR'

<!-- ticket-radar:start -->
## Ticket Radar

Assessment unavailable: managed ticket storage bridge declined the radar assessment.
Advisory only; no execution or merge approval.
<!-- ticket-radar:end -->
RADAR
    fi
  else
    cat >> "$ticket_dir/README.md" <<'RADAR'

<!-- ticket-radar:start -->
## Ticket Radar

Assessment unavailable: managed ticket storage bridge is not installed.
Advisory only; no execution or merge approval.
<!-- ticket-radar:end -->
RADAR
  fi
fi

if [[ "$SEED_MODE" == true ]]; then
  # Only the seed's own ticket carriers may precede a real baseline. Ordinary
  # implementation still receives a canonical linked checkout and lease.
  python3 -B "$SEED_RUNNER" prepare --root "$PRIMARY_CHECKOUT" \
    --request "$SEED_BASELINE_REQUEST" --actor "$WRITER_ACTOR" \
    --session "$WRITER_SESSION" --ticket "$ticket_id"
  python3 -B "$SEED_RUNNER" commit --root "$PRIMARY_CHECKOUT" \
    --request "$SEED_BASELINE_REQUEST" --actor "$WRITER_ACTOR" --session "$WRITER_SESSION"
  base_sha="$(git rev-parse HEAD)"
  resolve_worktree_slug
  origin_url="$(git -C "$PRIMARY_CHECKOUT" config --get remote.origin.url 2>/dev/null || true)"
  if [[ -n "$origin_url" && -n "$ALLOCATION_RUNTIME" ]]; then
    canonical_origin="$(python3 "$ALLOCATION_RUNTIME" repository-ref --url "$origin_url" 2>/dev/null || true)"
  else
    canonical_origin=""
  fi
  if [[ -n "$canonical_origin" ]]; then
    repository_ref="$(python3 - "$canonical_origin" <<'PY'
from urllib.parse import urlparse
import sys
value = urlparse(sys.argv[1])
parts = value.path.strip('/').split('/')
if len(parts) == 2 and value.netloc and all(part not in ('', '.', '..') for part in parts):
    print('/'.join(parts))
PY
)"
  else
    repository_ref=""
  fi
  if [[ -z "${repository_ref:-}" ]]; then
    repository_ref="local/$(python3 - "$PRIMARY_CHECKOUT" <<'PY'
import hashlib
from pathlib import Path
import sys
print(hashlib.sha256(str(Path(sys.argv[1]).resolve(strict=True)).encode('utf-8')).hexdigest())
PY
)" || exit 5
  fi
  layout_repository_name="$(basename "$PRIMARY_CHECKOUT")"
  layout="$(python3 .governance/worktree_path_check.py plan --repository "$layout_repository_name" \
    --repository-name "$layout_repository_name" --ticket "$ticket_id" --slug "$WORKTREE_SLUG" \
    --from-worktree "$PRIMARY_CHECKOUT" --path-style posix)"
  python3 .governance/worktree_path_check.py validate - --check-filesystem <<< "$layout" >/dev/null
  mapfile -t layout_values < <(python3 -c 'import json,sys; v=json.load(sys.stdin); print(v["branch"]); print(v["worktreePath"]); print(v["leasePath"])' <<< "$layout")
  WORKTREE_BRANCH="${layout_values[0]}"
  WORKTREE_PATH="${layout_values[1]}"
  LEASE_PATH="${layout_values[2]}"
  git worktree add --relative-paths -b "$WORKTREE_BRANCH" "$WORKTREE_PATH" "$base_sha"
  cd "$WORKTREE_PATH"
fi

if [[ -n "$LEASE_PATH" ]]; then
  # A lease is local operational state, deliberately ignored by Git. Its
  # identity and scope bind the new branch/worktree before any implementation
  # begins; O_EXCL means a stale or competing lease is never overwritten.
  python3 - "$ticket_dir/intent.json" "$LEASE_PATH" "$ticket_id" "$WORKSTREAM" \
    "$WORKTREE_BRANCH" "$WORKTREE_SLUG" "$repository_ref" "$TARGET_BRANCH" \
    "$base_sha" "$WRITER_ACTOR" "$WRITER_SESSION" "$timestamp" <<'PY'
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import sys

(intent_path, lease_path, ticket, workstream, branch, slug, repository,
 target_branch, head, actor, session, issued_at) = sys.argv[1:]
intent_file = Path(intent_path)
lease_file = Path(lease_path)
if intent_file.is_symlink() or lease_file.exists() or lease_file.is_symlink():
    raise SystemExit("ticket intent or lease identity is unsafe")
intent = json.loads(intent_file.read_text(encoding="utf-8"))
allowed = intent.get("allowedPaths")
if not isinstance(allowed, list) or not all(isinstance(path, str) and path for path in allowed):
    raise SystemExit("allocated intent scope is invalid")
canonical = lambda value: json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
issued = datetime.fromisoformat(issued_at.replace("Z", "+00:00"))
lease = {
    "schema": "wellmanifest.change-lease/v1",
    "leaseId": f"allocation-{ticket}-{slug}",
    # This ignored allocator projection is advisory local state, not a
    # controller grant or a claim about a remote organization. The layout
    # label may be a basename; scope that case explicitly to this primary.
    "repositoryRef": repository if "/" in repository else "local/" + hashlib.sha256(
        str(lease_file.parent.parent.parent.resolve()).encode("utf-8")).hexdigest(),
    "targetBranch": target_branch,
    "ticketId": ticket,
    "workstream": workstream,
    "scopeHash": hashlib.sha256(canonical(allowed)).hexdigest(),
    "branchRef": "refs/heads/" + branch,
    "worktreeId": f"{ticket}--{slug}",
    "ownerActor": actor,
    "ownerSession": session,
    "phase": "claimed",
    "leaseRevision": 1,
    "fencingToken": 1,
    "issuedAt": issued_at,
    "expiresAt": (issued + timedelta(hours=2)).isoformat().replace("+00:00", "Z"),
    "heartbeatAt": issued_at,
    "headSha": head,
    "pullRequest": None,
    "validatorRunId": None,
    "publicationFrozen": False,
    "planHash": hashlib.sha256(canonical(intent)).hexdigest(),
    "previousReceiptRef": None,
    "eventSequence": 1,
}
if len(lease["leaseId"]) > 160 or len(lease["worktreeId"]) > 255 or len(lease["branchRef"]) > 255:
    raise SystemExit("GOV-CHANGE-LEASE-001: derived lease exceeds canonical field length limits")
import importlib.util
repo_root_hint = lease_file.parent.parent.parent
worktree_root_hint = intent_file.parent.parent.parent
for checker_candidate in (
    worktree_root_hint / ".governance" / "change_lease_check.py",
    worktree_root_hint / "scripts" / "change_lease_check.py",
    repo_root_hint / ".governance" / "change_lease_check.py",
    repo_root_hint / "scripts" / "change_lease_check.py",
):
    if checker_candidate.is_file() and not checker_candidate.is_symlink():
        spec = importlib.util.spec_from_file_location("new_project_change_lease_check", checker_candidate)
        if spec is not None and spec.loader is not None:
            checker_mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(checker_mod)
            lease_errors = checker_mod.validate_lease(lease)
            if lease_errors:
                for err in lease_errors:
                    sys.stderr.write(f"{err.get('code', 'GOV-CHANGE-LEASE-001')} ERROR: {err.get('message', 'invalid lease')}\n")
                raise SystemExit(5)
        break
# Bind every directory lookup to an already-open directory descriptor. A
# pathname check followed by pathname creation can follow a replaced ancestor.
if (not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY")
        or os.open not in os.supports_dir_fd or os.mkdir not in os.supports_dir_fd):
    raise SystemExit("race-resistant lease creation is unsupported on this host")
if not lease_file.is_absolute() or ".." in lease_file.parts:
    raise SystemExit("lease path must be an absolute canonical path")
directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
parent_descriptor = os.open(lease_file.anchor, directory_flags)
try:
    for component in lease_file.parts[1:-1]:
        try:
            os.mkdir(component, mode=0o700, dir_fd=parent_descriptor)
        except FileExistsError:
            pass
        child_descriptor = os.open(component, directory_flags, dir_fd=parent_descriptor)
        os.close(parent_descriptor)
        parent_descriptor = child_descriptor
    payload = json.dumps(lease, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    descriptor = os.open(lease_file.name,
                         os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=parent_descriptor)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(payload)
finally:
    os.close(parent_descriptor)
PY
fi

if [[ -n "$USERS" ]]; then
  echo "warning: --users=$USERS did not create user-* files; human-owned input must come from a human or trusted intake boundary" >&2
fi

# Linked worktrees leave the shared index at its base version. Regenerate
# it after integrating ticket metadata. Flat allocation refreshes its local
# index, and adoption plans leave indexing to the pinned updater.
if [[ -z "$STANDARD_ADOPTION_PLAN" && -z "$WORKTREE_PATH" && -f project/readme.sh ]]; then
  T2C_TICKET_INDEX_OWN="project/$ticket_id" bash ./project/readme.sh
fi

if [[ -n "$WORKTREE_PATH" ]]; then
  echo "Successfully allocated $ticket_id for '$TITLE' in $WORKTREE_PATH."
else
  echo "Successfully scaffolded $ticket_dir for '$TITLE'."
fi
# Additive result: consumers select the returned identity, never a directory
# glob or the last ticket number. Emit only after every allocation step passes.
# The allocator's ignored lease projection does not grant controller authority.
python3 - "$ticket_id" "${WORKTREE_BRANCH:-}" "$WORKTREE_PATH" "$LEASE_PATH" "${WRITER_ACTOR:-}" "${WRITER_SESSION:-}" <<'PY'
import json
import sys

ticket, branch, worktree, lease, actor, session = sys.argv[1:]
writer_environment = (
    {
        "NEW_PROJECT_WRITER_ACTOR": actor,
        "NEW_PROJECT_WRITER_SESSION": session,
        "NEW_PROJECT_LEASE_REVISION": "1",
        "NEW_PROJECT_FENCING_TOKEN": "1",
    }
    if lease and actor and session
    else None
)
print(json.dumps({
    "schema": "new-project.ticket-allocation-result/v1",
    "ticket": ticket,
    "branch": branch or None,
    "worktreePath": worktree or None,
    "leasePath": lease or None,
    "writerEnvironment": writer_environment,
    "storage": "files",
    "kind": "delivery" if worktree else "scaffold-only",
    "executionAuthorized": False,
}, ensure_ascii=True, sort_keys=True))
PY
