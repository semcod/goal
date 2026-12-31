"""Governed delivery policy, local push authorization, and PR delivery."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Iterator
from urllib.parse import urlencode, urlsplit

import click

from goal.governance.source_hub_process import run_check as _run_source_hub_check
from goal.preview import preview_active


DELIVERY_MODES = ("direct-main", "publish-only", "pull-request")
HOOK_START = "# GOAL-GOVERNANCE-DELIVERY:START"
HOOK_END = "# GOAL-GOVERNANCE-DELIVERY:END"
TRANSACTION_ENV = "GOAL_DELIVERY_TRANSACTION"
CAPABILITY_ENV = "GOAL_DELIVERY_CAPABILITY"
TRANSACTION_TTL_SECONDS = 300
PULL_REQUEST_HEAD_ATTEMPTS = 4
PULL_REQUEST_HEAD_RETRY_SECONDS = 1.0
GOVERNANCE_PACKAGE_FILES = {
    "validator": ".governance/governance_check.py",
    "manifest": ".governance/manifest.json",
    "lock": ".governance/manifest.lock.json",
    "stack profiles": ".governance/stack-profiles.json",
}
GOVERNANCE_DIAGNOSTICS = ".governance/diagnostics.json"
GOVERNED_CLONE_DIAGNOSTIC = "GOV-DELIVERY-CLONE-001"
SOURCE_HUB_FILES = (
    "governance/package-manifest.json",
    "governance/manifest.default.json",
    "scripts/governance_check.py",
)
SOURCE_HUB_MANIFEST = "governance/manifest.hub.json"
SOURCE_HUB_STACK_PROFILES = "governance/stack-profiles.json"
SOURCE_HUB_WORK_CLASSIFICATION = "governance/work-classification.dsl.json"
SOURCE_HUB_WORKSPACE_CHECKER = "scripts/workspace_lifecycle_check.py"
SOURCE_HUB_DIAGNOSTICS = "governance/diagnostics.json"
SOURCE_HUB_WORKFLOW = ".github/workflows/ci.yml"
SOURCE_HUB_REQUIRED_CHECKS = "scripts/check_required_checks.py"
SOURCE_HUB_JSON_DIRECTORY = "governance"
SOURCE_HUB_TEST_DIRECTORY = "tests"
SOURCE_HUB_DIAGNOSTIC = "GOV-HUB-001"
SOURCE_HUB_CACHE_FILE = ".subactor/cache/source-hub-health.json"
SOURCE_HUB_CACHE_SCHEMA = "new-project.source-hub-cache/v1"
DIAGNOSTIC_CODE_PATTERN = re.compile(r"\bGOV-[A-Z0-9]+(?:-[A-Z0-9]+)*\b")
CONVENTIONAL_SUBJECT_RE = re.compile(r"^[a-z]+\((?P<scope>[^()]+)\)!?: \S")


@dataclass(frozen=True)
class DeliveryPolicy:
    """Resolved, validated delivery policy for one Goal invocation."""

    mode: str
    require_goal_a: bool
    allowed_modes: tuple[str, ...]
    remote: str
    base_branch: str
    require_clean_governance: bool


@dataclass(frozen=True)
class SourceHubHealthResult:
    """Bounded output from one source-hub health execution."""

    returncode: int
    stdout: str
    stderr: str
    completed_checks: int
    cached: bool = False


@dataclass(frozen=True)
class PendingPullRequestDelivery:
    """Immutable evidence for resuming an already committed PR candidate."""

    base_sha: str
    head_sha: str
    title: str
    files: tuple[str, ...]


@dataclass(frozen=True)
class CanonicalReleaseAdmission:
    """Verified admission record for a canonical Worktrees v5 release checkout."""

    ticket: str
    slug: str
    worktree_id: str
    branch: str
    primary_checkout: str
    worktree_path: str
    lease_path: str
    head_sha: str
    remote_base_sha: str
    lease_id: str
    lease_revision: int
    fencing_token: int
    merge_receipt_ref: str



Runner = Callable[..., subprocess.CompletedProcess[str]]


def _delivery_section(config: Any) -> Any:
    if config is None:
        return None
    if isinstance(config, dict):
        governance = config.get("governance")
        if governance is None:
            return None
        if not isinstance(governance, dict):
            raise click.ClickException("governance must be a mapping")
        return governance.get("delivery")
    if hasattr(config, "get"):
        return config.get("governance.delivery", None)
    return None


def _clean_name(value: Any, field: str) -> str:
    result = str(value or "").strip()
    if not result or re.fullmatch(r"[A-Za-z0-9._/-]+", result) is None:
        raise click.ClickException(f"governance.delivery.{field} is invalid")
    return result


def resolve_delivery_policy(
    config: Any,
    requested_mode: str | None,
    *,
    all_flags: bool,
) -> DeliveryPolicy | None:
    """Resolve config plus CLI selection, preserving legacy behavior when absent."""
    section = _delivery_section(config)
    if section is None and requested_mode is None:
        return None
    if section is None:
        section = {}
    if not isinstance(section, dict):
        raise click.ClickException("governance.delivery must be a mapping")

    allowed_raw = section.get("allowed_modes", list(DELIVERY_MODES))
    if not isinstance(allowed_raw, list) or not allowed_raw:
        raise click.ClickException(
            "governance.delivery.allowed_modes must be a non-empty list"
        )
    allowed = tuple(str(item).strip() for item in allowed_raw)
    invalid = sorted(set(allowed) - set(DELIVERY_MODES))
    if invalid:
        raise click.ClickException(
            "unsupported governance delivery mode(s): " + ", ".join(invalid)
        )

    default_mode = str(section.get("default_mode", "pull-request") or "").strip()
    mode = str(requested_mode or default_mode).strip()
    if mode not in DELIVERY_MODES:
        raise click.ClickException(f"unsupported governance delivery mode: {mode}")
    if mode not in allowed:
        raise click.ClickException(
            f"delivery mode '{mode}' is forbidden by governance.delivery.allowed_modes"
        )

    require_goal_a = section.get("require_goal_a", True)
    require_clean = section.get("require_clean_governance", True)
    if not isinstance(require_goal_a, bool) or not isinstance(require_clean, bool):
        raise click.ClickException(
            "require_goal_a and require_clean_governance must be booleans"
        )
    if require_goal_a and not all_flags:
        raise click.ClickException(
            "governance requires the full workflow; use `goal -a`"
        )

    return DeliveryPolicy(
        mode=mode,
        require_goal_a=require_goal_a,
        allowed_modes=allowed,
        remote=_clean_name(section.get("remote", "origin"), "remote"),
        base_branch=_clean_name(section.get("base_branch", "main"), "base_branch"),
        require_clean_governance=require_clean,
    )


def _run(
    arguments: list[str], *, cwd: Path | None = None
) -> subprocess.CompletedProcess:
    return subprocess.run(
        arguments,
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


def _git_value(*arguments: str, cwd: Path | None = None) -> str:
    result = _run(["git", *arguments], cwd=cwd)
    if result.returncode != 0:
        raise click.ClickException((result.stderr or "git command failed").strip())
    return result.stdout.strip()


def _safe_git_value(*arguments: str, cwd: Path | None = None) -> str:
    result = _run(["git", *arguments], cwd=cwd)
    return result.stdout.strip() if result.returncode == 0 else ""


def _repository_root(cwd: Path | None = None) -> Path:
    return Path(_git_value("rev-parse", "--show-toplevel", cwd=cwd)).resolve()


def _git_dir(root: Path) -> Path:
    raw = Path(_git_value("rev-parse", "--git-dir", cwd=root))
    return (raw if raw.is_absolute() else root / raw).resolve()


def _git_common_dir(root: Path) -> Path:
    raw = Path(_git_value("rev-parse", "--git-common-dir", cwd=root))
    return (raw if raw.is_absolute() else root / raw).resolve()


def missing_governance_package_files(root: Path) -> list[str]:
    """Return missing files from the adopted target package contract."""
    return [
        relative
        for relative in GOVERNANCE_PACKAGE_FILES.values()
        if not (root / relative).is_file()
    ]


def is_new_project_manifest(path: Path) -> bool:
    """Return True if the manifest declares a new-project governance schema, not baseline."""
    if not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        schema = str(data.get("schema") or "")
        standard_id = str((data.get("standard") or {}).get("id") or "")
        if schema == "wellmanifest.manifest/v1" or standard_id.startswith("profile:"):
            return False
        return True
    except Exception:
        return True


def is_new_project_source_hub(root: Path) -> bool:
    return all((root / relative).is_file() for relative in SOURCE_HUB_FILES)


def _source_hub_failure(
    message: str, *, stdout: str = "", completed: int = 0
) -> SourceHubHealthResult:
    return SourceHubHealthResult(
        returncode=1,
        stdout=stdout,
        stderr=f"{SOURCE_HUB_DIAGNOSTIC}: {message}\n",
        completed_checks=completed,
    )


def _source_hub_contract(
    root: Path,
) -> tuple[list[Path], list[list[str]]] | SourceHubHealthResult:
    workflow = root / SOURCE_HUB_WORKFLOW
    required_checks = root / SOURCE_HUB_REQUIRED_CHECKS
    if not workflow.is_file():
        return _source_hub_failure(
            f"missing authoritative workflow {SOURCE_HUB_WORKFLOW}"
        )
    if not required_checks.is_file():
        return _source_hub_failure(
            f"missing required-check comparison {SOURCE_HUB_REQUIRED_CHECKS}"
        )

    json_files = sorted((root / SOURCE_HUB_JSON_DIRECTORY).glob("*.json"))
    suites = sorted((root / SOURCE_HUB_TEST_DIRECTORY).glob("*.test.sh"))
    if not json_files:
        return _source_hub_failure("no canonical governance JSON documents were found")
    if not suites:
        return _source_hub_failure("no source-hub shell test suites were found")

    try:
        workflow_text = workflow.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        return _source_hub_failure(f"cannot read {SOURCE_HUB_WORKFLOW}: {error}")

    unwired = [
        suite.relative_to(root).as_posix()
        for suite in suites
        if f"bash {suite.relative_to(root).as_posix()}" not in workflow_text
    ]
    if unwired:
        return _source_hub_failure(
            "CI does not execute source-hub suite(s): " + ", ".join(unwired)
        )

    bash = shutil.which("bash")
    if bash is None:
        return _source_hub_failure(
            "bash is required to execute source-hub Linux suites"
        )
    commands = [[sys.executable, str(required_checks)]]
    commands.extend([bash, str(suite)] for suite in suites)
    return json_files, commands


def _source_hub_git_status(root: Path) -> str | None:
    result = subprocess.run(
        ["git", "status", "--porcelain=v1", "-z", "--untracked-files=all"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout if result.returncode == 0 else None


def _command_label(command: list[str], root: Path) -> str:
    try:
        return Path(command[-1]).relative_to(root).as_posix()
    except (ValueError, IndexError):
        return Path(command[-1]).name if command else "check"


def _emit_progress(on_progress: Callable[[str], None] | None, message: str) -> None:
    if on_progress is not None:
        try:
            on_progress(message)
        except Exception:
            pass
    else:
        try:
            if click.get_current_context(silent=True) is not None:
                click.echo(message, err=True)
        except Exception:
            pass


def _file_sha256(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except (OSError, UnicodeDecodeError):
        return ""


def _is_cache_path_ignored(root: Path, cache_path: Path) -> bool:
    try:
        proc = subprocess.run(
            ["git", "check-ignore", "-q", str(cache_path)],
            cwd=root,
            capture_output=True,
            check=False,
        )
        return proc.returncode == 0
    except OSError:
        return False


def _compute_source_hub_cache_key(
    root: Path,
    json_files: list[Path],
    commands: list[list[str]],
    git_status: str | None,
) -> str:
    hasher = hashlib.sha256()
    hasher.update(SOURCE_HUB_CACHE_SCHEMA.encode("utf-8"))

    # 1. Tree / Git state
    head_sha = _safe_git_value("rev-parse", "HEAD", cwd=root)
    hasher.update(b"head:" + head_sha.encode("utf-8"))
    hasher.update(b"status:" + (git_status or "").encode("utf-8"))

    # 2. Config / Governance documents
    for doc in json_files:
        try:
            rel = doc.relative_to(root).as_posix()
        except ValueError:
            rel = doc.name
        hasher.update(f"doc:{rel}:{_file_sha256(doc)}".encode("utf-8"))

    workflow = root / SOURCE_HUB_WORKFLOW
    if workflow.is_file():
        hasher.update(b"workflow:" + _file_sha256(workflow).encode("utf-8"))

    required_checks = root / SOURCE_HUB_REQUIRED_CHECKS
    if required_checks.is_file():
        hasher.update(b"req_checks:" + _file_sha256(required_checks).encode("utf-8"))

    for command in commands:
        if command:
            target_path = Path(command[-1])
            if target_path.is_file():
                try:
                    rel = target_path.relative_to(root).as_posix()
                except ValueError:
                    rel = target_path.name
                hasher.update(f"cmd:{rel}:{_file_sha256(target_path)}".encode("utf-8"))

    gov_check = root / "scripts" / "governance_check.py"
    if gov_check.is_file():
        hasher.update(b"gov_check:" + _file_sha256(gov_check).encode("utf-8"))

    # 3. Tool / Dependency / Environment
    hasher.update(f"python:{sys.version}".encode("utf-8"))
    bash = shutil.which("bash") or "bash"
    hasher.update(f"bash:{bash}".encode("utf-8"))
    hasher.update(f"platform:{sys.platform}".encode("utf-8"))

    return hasher.hexdigest()


def _read_source_hub_cache(root: Path, expected_key: str) -> SourceHubHealthResult | None:
    cache_file = root / SOURCE_HUB_CACHE_FILE
    if not cache_file.is_file():
        return None
    try:
        content = json.loads(cache_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None

    if not isinstance(content, dict):
        return None
    if content.get("schema") != SOURCE_HUB_CACHE_SCHEMA:
        return None
    if content.get("cache_key") != expected_key:
        return None
    if content.get("returncode") != 0:
        return None

    return SourceHubHealthResult(
        returncode=0,
        stdout=content.get("stdout", ""),
        stderr=content.get("stderr", ""),
        completed_checks=int(content.get("completed_checks", 0)),
        cached=True,
    )


def _write_source_hub_cache(
    root: Path,
    cache_key: str,
    result: SourceHubHealthResult,
) -> None:
    if result.returncode != 0:
        return
    cache_file = root / SOURCE_HUB_CACHE_FILE
    if not _is_cache_path_ignored(root, cache_file):
        return
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "schema": SOURCE_HUB_CACHE_SCHEMA,
            "cache_key": cache_key,
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "returncode": 0,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "completed_checks": result.completed_checks,
        }
        temp_fd, temp_path = tempfile.mkstemp(
            dir=cache_file.parent, prefix="source-hub-cache-", suffix=".tmp"
        )
        try:
            with os.fdopen(temp_fd, "w", encoding="utf-8") as stream:
                json.dump(data, stream, indent=2)
            os.replace(temp_path, cache_file)
        finally:
            if os.path.exists(temp_path):
                os.unlink(temp_path)
    except OSError:
        pass


def run_source_hub_health(
    root: Path,
    *,
    runner: Runner = subprocess.run,
    on_progress: Callable[[str], None] | None = None,
    timeout: float = 300.0,
    use_cache: bool | None = None,
) -> SourceHubHealthResult:
    """Execute the canonical source-hub Linux contract without repository writes."""
    target = root.resolve()
    contract = _source_hub_contract(target)
    if isinstance(contract, SourceHubHealthResult):
        return contract
    json_files, commands = contract
    initial_status = _source_hub_git_status(target)

    can_cache = (
        (runner is subprocess.run if use_cache is None else use_cache)
        and os.environ.get("GOAL_NO_PREFLIGHT_CACHE") != "1"
    )
    cache_key: str | None = None
    if can_cache:
        cache_key = _compute_source_hub_cache_key(
            target, json_files, commands, initial_status
        )
        cached_result = _read_source_hub_cache(target, cache_key)
        if cached_result is not None:
            _emit_progress(
                on_progress,
                f"source-hub preflight: cached result valid ({cache_key[:12]}), skipping {len(commands)} checks",
            )
            return cached_result

    _emit_progress(
        on_progress,
        f"source-hub preflight: validating {len(json_files)} canonical JSON documents",
    )
    for document in json_files:
        try:
            with document.open(encoding="utf-8") as stream:
                json.load(stream)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            relative = document.relative_to(target).as_posix()
            return _source_hub_failure(f"invalid canonical JSON {relative}: {error}")

    stdout_parts: list[str] = []
    stderr_parts: list[str] = []
    completed = 0
    total_commands = len(commands)
    for index, command in enumerate(commands):
        label = _command_label(command, target)
        _emit_progress(
            on_progress,
            f"source-hub preflight [{index + 1}/{total_commands}]: {label}",
        )
        try:
            if runner is subprocess.run:
                result = _run_source_hub_check(command, cwd=target, timeout=timeout)
            else:
                try:
                    result = runner(
                        command,
                        cwd=target,
                        capture_output=True,
                        text=True,
                        check=False,
                        timeout=timeout,
                    )
                except TypeError:
                    result = runner(
                        command,
                        cwd=target,
                        capture_output=True,
                        text=True,
                        check=False,
                    )
        except subprocess.TimeoutExpired as error:
            stderr_parts.append(
                f"{SOURCE_HUB_DIAGNOSTIC}: source-hub check timed out after {timeout}s: {label}\n"
            )
            return SourceHubHealthResult(
                returncode=124,
                stdout="".join(stdout_parts)
                + (error.stdout if isinstance(error.stdout, str) else ""),
                stderr="".join(stderr_parts)
                + (error.stderr if isinstance(error.stderr, str) else ""),
                completed_checks=completed,
            )
        except OSError as error:
            return _source_hub_failure(
                f"cannot execute source-hub check {Path(command[-1]).name}: {error}",
                stdout="".join(stdout_parts),
                completed=completed,
            )
        stdout_parts.append(result.stdout or "")
        if result.returncode != 0:
            stderr_parts.append(result.stderr or "")
            stderr_parts.append(
                f"{SOURCE_HUB_DIAGNOSTIC}: source-hub check failed: {label}\n"
            )
            return SourceHubHealthResult(
                returncode=result.returncode,
                stdout="".join(stdout_parts),
                stderr="".join(stderr_parts),
                completed_checks=completed,
            )
        completed += 1

    final_status = _source_hub_git_status(target)
    if initial_status is not None and final_status != initial_status:
        return _source_hub_failure(
            "source-hub health changed the repository working tree",
            stdout="".join(stdout_parts),
            completed=completed,
        )

    stdout_parts.append(
        "GOV-HUB-PASS: source-hub health passed "
        f"({len(json_files)} JSON documents, {len(commands) - 1} shell suites)\n"
    )
    final_result = SourceHubHealthResult(
        returncode=0,
        stdout="".join(stdout_parts),
        stderr="".join(stderr_parts),
        completed_checks=completed,
        cached=False,
    )
    if can_cache and cache_key is not None:
        _write_source_hub_cache(target, cache_key, final_result)

    _emit_progress(
        on_progress,
        f"source-hub preflight: passed ({len(json_files)} JSON documents, {len(commands) - 1} shell suites)",
    )
    return final_result


def _safe_runbook(root: Path, raw_path: Any) -> str | None:
    if not isinstance(raw_path, str) or not raw_path.strip() or "\\" in raw_path:
        return None
    relative = PurePosixPath(raw_path)
    if relative.is_absolute() or ".." in relative.parts:
        return None
    try:
        package = (root / ".governance").resolve()
        candidate = (package / Path(*relative.parts)).resolve()
        valid = candidate.is_relative_to(package) and candidate.is_file()
    except (OSError, RuntimeError, ValueError):
        return None
    if not valid:
        return None
    return (Path(".governance") / Path(*relative.parts)).as_posix()


def governance_diagnostic_guidance(root: Path, output: str) -> list[str]:
    """Resolve safe canonical v2 guidance for codes emitted by a validator."""
    catalog_path = root / GOVERNANCE_DIAGNOSTICS
    if not catalog_path.is_file() and is_new_project_source_hub(root):
        catalog_path = root / SOURCE_HUB_DIAGNOSTICS
    try:
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return []
    if (
        not isinstance(catalog, dict)
        or catalog.get("schema")
        not in {
            "new-project.diagnostics/v1",
            "new-project.diagnostics/v2",
        }
        or not isinstance(catalog.get("codes"), dict)
    ):
        return []

    codes = list(dict.fromkeys(DIAGNOSTIC_CODE_PATTERN.findall(output)))
    guidance: list[str] = []
    for code in codes:
        entry = catalog["codes"].get(code)
        # v1 intentionally contains messages only. Preserve compatibility but
        # do not invent a remediation that the pinned standard did not publish.
        if catalog["schema"] == "new-project.diagnostics/v1":
            continue
        if not isinstance(entry, dict):
            continue
        remediation = entry.get("remediation")
        if isinstance(remediation, str) and remediation.strip():
            guidance.append(f"canonical remediation for {code}: {remediation.strip()}")
        runbook = _safe_runbook(root, entry.get("documentation"))
        if runbook is not None:
            guidance.append(f"runbook for {code}: {runbook}")
    return guidance


def _source_hub_candidate_gate(
    root: Path, *, base: str, head: str | None = None, runner: Runner | None = None
) -> None:
    missing = [
        relative
        for relative in (
            SOURCE_HUB_MANIFEST,
            SOURCE_HUB_STACK_PROFILES,
            "scripts/governance_check.py",
        )
        if not (root / relative).is_file()
    ]
    if missing:
        raise click.ClickException(
            f"{SOURCE_HUB_DIAGNOSTIC}: missing source-hub candidate contract: "
            + ", ".join(missing)
        )
    resolved_head = head or _git_value("rev-parse", "HEAD", cwd=root)
    arguments = [
        sys.executable,
        str(root / "scripts" / "governance_check.py"),
        "--root",
        str(root),
        "--manifest",
        SOURCE_HUB_MANIFEST,
        "--stack-profiles",
        SOURCE_HUB_STACK_PROFILES,
    ]
    if (root / SOURCE_HUB_WORK_CLASSIFICATION).is_file():
        arguments.extend(["--work-classification", SOURCE_HUB_WORK_CLASSIFICATION])
    arguments.extend(
        [
            "--base",
            base,
            "--head",
            resolved_head,
            "--actor",
            "ci",
            "--format",
            "text",
        ]
    )
    result = (runner or _run)(arguments, cwd=root)
    if result.returncode != 0:
        detail = (
            "\n".join(
                part.strip()
                for part in (result.stdout, result.stderr)
                if part.strip()
            )
            or "source-hub candidate governance failed"
        )
        from goal.governance.remediation import publish_governance_remediation

        remediation = publish_governance_remediation(root, detail)
        if remediation.detail and remediation.proposal_path is not None:
            detail += f"\nGoal remediation: {remediation.detail}"
        guidance = governance_diagnostic_guidance(root, detail)
        if guidance:
            detail += "\n" + "\n".join(guidance)
        raise click.ClickException(detail)


def _governance_gate(
    root: Path, *, base: str | None = None, head: str | None = None
) -> None:
    if is_new_project_source_hub(root):
        if base is not None:
            _source_hub_candidate_gate(root, base=base, head=head)
        result = run_source_hub_health(root)
        if result.returncode == 0:
            return
        detail = (
            "\n".join(
                part.strip()
                for part in (result.stdout, result.stderr)
                if part.strip()
            )
            or "source-hub health failed"
        )
        raise click.ClickException(detail)
    missing = missing_governance_package_files(root)
    if missing:
        raise click.ClickException(
            "GOV-MANIFEST-001: governance delivery requires a complete adopted "
            "package; missing: "
            + ", ".join(missing)
            + "; run `goal governance adopt` with a published source revision"
        )

    gate = root / "project" / "governance-check.sh"
    if not gate.is_file():
        raise click.ClickException(
            "governance delivery requires project/governance-check.sh"
        )
    arguments = [str(gate)]
    if base is not None:
        arguments.extend(["--base", base])
    result = _run(arguments, cwd=root)
    if result.returncode != 0:
        detail = (
            "\n".join(
                part.strip() for part in (result.stdout, result.stderr) if part.strip()
            )
            or "governance gate failed"
        )
        from goal.governance.remediation import publish_governance_remediation

        remediation = publish_governance_remediation(root, detail)
        if remediation.detail and remediation.proposal_path is not None:
            detail += f"\nGoal remediation: {remediation.detail}"
        guidance = governance_diagnostic_guidance(root, detail)
        if guidance:
            detail += "\n" + "\n".join(guidance)
        raise click.ClickException(detail)


def governed_clone_evidence(cwd: Path | None = None) -> list[Path]:
    """Governance adopted elsewhere in this clone than the current checkout.

    An adoption lives only on its ticket branch until it merges, so the default
    checkout of an already governed clone has no manifest of its own. Registered
    linked worktrees and the primary checkout's worktree leases share the clone.
    """
    listed = _run(["git", "worktree", "list", "--porcelain"], cwd=cwd)
    if listed.returncode != 0:
        return []
    checkouts = [
        Path(line.removeprefix("worktree ")).resolve()
        for line in listed.stdout.splitlines()
        if line.startswith("worktree ")
    ]
    evidence = [
        path / GOVERNANCE_PACKAGE_FILES["manifest"]
        for path in checkouts
        if is_new_project_manifest(path / GOVERNANCE_PACKAGE_FILES["manifest"])
    ]
    if checkouts:
        lease_root = checkouts[0] / ".subactor" / "leases"
        if lease_root.is_dir():
            for lease_file in sorted(lease_root.glob("*.json")):
                try:
                    payload = json.loads(lease_file.read_text(encoding="utf-8"))
                    if isinstance(payload, dict):
                        if any(
                            payload.get(k) == "released"
                            for k in ("status", "phase", "state")
                        ) or payload.get("released_at"):
                            continue
                        wt_raw = payload.get("worktreePath") or payload.get("worktree")
                        if not wt_raw and payload.get("worktreeId"):
                            wt_raw = str(checkouts[0] / ".worktrees" / str(payload["worktreeId"]))
                        if wt_raw and not Path(str(wt_raw)).exists():
                            continue
                except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                    pass
                evidence.append(lease_file)
    return evidence


def validate_legacy_governance(
    *, cwd: Path | None = None, check_no_change: bool = False
) -> bool:
    """Check adopted repositories even without a configured delivery policy."""
    result = _run(["git", "rev-parse", "--show-toplevel"], cwd=cwd)
    if result.returncode != 0:
        return False
    root = Path(result.stdout.strip()).resolve()
    manifest = root / GOVERNANCE_PACKAGE_FILES["manifest"]
    if not is_new_project_manifest(manifest):
        evidence = governed_clone_evidence(root)
        if evidence:
            shown = ", ".join(str(path) for path in evidence[:3])
            raise click.ClickException(
                f"{GOVERNED_CLONE_DIAGNOSTIC}: this checkout has no adopted governance, "
                f"but its clone does ({shown}). Legacy delivery would commit and push "
                "to the default branch without the gate. Deliver from the ticket "
                "checkout with --delivery-mode pull-request."
            )
        return False
    try:
        _governance_gate(root)
    except click.ClickException:
        # GOV-MATERIAL-001 explicitly prescribes an external no-change receipt.
        # This never authorizes delivery: require the exact structured finding
        # plus the same strict local/remote no-change checks as a passing gate.
        if (check_no_change and _ticket_index_only_material_finding(root)
                and _legacy_clean_default_base(root)):
            return True
        raise
    if check_no_change and _legacy_clean_default_base(root):
        return True
    _validate_legacy_ticket_branch(root)
    return False


def _validate_legacy_ticket_branch(root: Path) -> None:
    """Apply the adopted commit branch contract before legacy bootstrap edits."""
    if not (root / ".governance/agent-hosts.json").is_file():
        return
    branch = _git_value("branch", "--show-current", cwd=root)
    if re.search(r"ticket[-/]([0-9]{3,})", branch) is None:
        detail = (
            f"GOV-AGENT-HOST-001: branch '{branch or 'detached HEAD'}' is not "
            "bound to ticket-NNN. No bootstrap or release files were changed. "
            "Allocate with ./project/new-ticket.sh and use its ticket checkout."
        )
        from goal.governance.remediation import publish_governance_remediation

        remediation = publish_governance_remediation(root, detail)
        if remediation.detail and remediation.proposal_path is not None:
            detail += f"\nGoal remediation: {remediation.detail}"
        guidance = governance_diagnostic_guidance(root, detail)
        if guidance:
            detail += "\n" + "\n".join(guidance)
        raise click.ClickException(detail)


def _ticket_index_only_material_finding(root: Path) -> bool:
    if missing_governance_package_files(root):
        return False
    result = _run([str(root / "project/governance-check.sh"), "--format", "json"], cwd=root)
    if result.returncode != 1:
        return False
    try:
        report = json.loads(result.stdout)
    except (ValueError, TypeError):
        return False
    if not isinstance(report, dict):
        return False
    findings = report.get("findings")
    if (report.get("schema") != "new-project.governance-report/v1"
            or report.get("status") != "failed"
            or report.get("summary") != {"errors": 1, "findings": 1, "warnings": 0}
            or not isinstance(findings, list) or len(findings) != 1):
        return False
    finding = findings[0]
    return (isinstance(finding, dict)
            and finding.get("code") == "GOV-MATERIAL-001"
            and finding.get("severity") == "error"
            and finding.get("paths") == ["project/TICKETS.md"])


def _legacy_clean_default_base(root: Path) -> bool:
    """Recognize an empty legacy delivery without granting publication authority."""
    status = _run(
        ["git", "status", "--porcelain=v1", "-z", "--untracked-files=all"], cwd=root
    )
    if status.returncode:
        raise click.ClickException("Could not inspect legacy delivery working tree")
    # The existing ticket index is a tracking carrier, never a release outcome.
    # Preserve both its working bytes and staging; all other changes remain pending.
    allowed = {" M project/TICKETS.md", "M  project/TICKETS.md", "MM project/TICKETS.md"}
    if any(row not in allowed for row in status.stdout.split("\0") if row):
        return False
    branch = _git_value("branch", "--show-current", cwd=root)
    if not branch or "origin" not in _git_value("remote", cwd=root).splitlines():
        return False
    remote = _run(["git", "ls-remote", "--symref", "origin", "HEAD"], cwd=root)
    if remote.returncode:
        raise click.ClickException("Could not verify remote HEAD for legacy no-change delivery")
    head = _git_value("rev-parse", "HEAD", cwd=root)
    rows = [line.split() for line in remote.stdout.splitlines() if line.strip()]
    if rows != [["ref:", f"refs/heads/{branch}", "HEAD"], [head, "HEAD"]]:
        return False
    if preview_active():
        return True
    # This is local operational evidence, never a merge approval or ticket receipt.
    event = {
        "mode": "legacy", "result": "no-change", "remote": "origin",
        "base": branch, "branch": branch, "commit": head,
        "detail": "synchronized remote default branch with no implementation changes",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    with _audit_path(root).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, sort_keys=True) + "\n")
    return True


def _pull_request_validation_base(policy: DeliveryPolicy, root: Path) -> str:
    """Observe the actual target; stale local refs and ticket prose are not bases."""
    remote_ref = f"refs/heads/{policy.base_branch}"
    observed = _run(
        ["git", "ls-remote", "--heads", policy.remote, remote_ref], cwd=root
    )
    rows = [line.split() for line in observed.stdout.splitlines() if line.strip()]
    if (
        observed.returncode != 0
        or len(rows) != 1
        or len(rows[0]) != 2
        or rows[0][1] != remote_ref
        or re.fullmatch(r"[0-9a-f]{40}", rows[0][0]) is None
    ):
        raise click.ClickException(
            "pull-request preflight could not resolve exactly one authoritative "
            f"{policy.remote}/{policy.base_branch} base"
        )
    base = rows[0][0]
    known = _run(["git", "cat-file", "-e", f"{base}^{{commit}}"], cwd=root)
    if known.returncode != 0:
        raise click.ClickException(
            "pull-request preflight cannot verify the authoritative base locally; "
            f"fetch {policy.remote}/{policy.base_branch} and retry"
        )
    return base


_DELIVERY_GATE_CACHE: set[tuple[str, str, str, str, str | None]] = set()
_CANONICAL_TICKET_RE = re.compile(r"^ticket-([0-9]{3,})$")
_CANONICAL_WORKTREE_STEM_RE = re.compile(
    r"^(ticket-[0-9]{3,})--([a-z0-9]+(?:-[a-z0-9]+)*)$"
)
_CANONICAL_TICKET_BRANCH_RE = re.compile(
    r"^(?:refs/heads/)?ticket/([0-9]{3,})-([a-z0-9]+(?:-[a-z0-9]+)*)$"
)
_CHANGE_LEASE_SCHEMA = "wellmanifest.change-lease/v1"
_CHANGE_LEASE_FIELDS = {
    "schema",
    "leaseId",
    "repositoryRef",
    "targetBranch",
    "ticketId",
    "workstream",
    "scopeHash",
    "branchRef",
    "worktreeId",
    "ownerActor",
    "ownerSession",
    "phase",
    "leaseRevision",
    "fencingToken",
    "issuedAt",
    "expiresAt",
    "heartbeatAt",
    "headSha",
    "pullRequest",
    "validatorRunId",
    "publicationFrozen",
    "planHash",
    "previousReceiptRef",
    "eventSequence",
}
_CHANGE_LEASE_ACTIVE_PHASES = {
    "claimed",
    "editing",
    "validating",
    "publication_frozen",
    "dispatching",
    "approved",
}
_CHANGE_LEASE_FROZEN_PHASES = {"publication_frozen", "dispatching", "approved"}
_TERMINAL_RECEIPT_REGISTRY_SCHEMA = "new-project.terminal-receipt-registry/v1"
_TERMINAL_RECEIPT_FIELDS = {
    "receiptRef",
    "ticket",
    "outcome",
    "headSha",
    "terminalSha",
    "targetBranch",
    "occurredAt",
}
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_GIT_HEX_SHA_RE = re.compile(r"^[0-9a-f]{40,64}$")


def clear_delivery_gate_cache() -> None:
    """Clear the in-process delivery gate cache."""
    _DELIVERY_GATE_CACHE.clear()


def _parse_worktree_porcelain_text(raw: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    if "\0" in raw:
        blocks = [block.split("\0") for block in raw.split("\0\0") if block]
    else:
        blocks = [block.splitlines() for block in raw.strip().split("\n\n") if block.strip()]
    for fields in blocks:
        record: dict[str, Any] = {
            "path": None,
            "head": None,
            "branch": None,
            "bare": False,
            "detached": False,
            "locked": False,
            "prunable": False,
        }
        for field in fields:
            if not field:
                continue
            key, _, value = field.partition(" ")
            if key == "worktree":
                record["path"] = value
            elif key == "HEAD":
                record["head"] = value
            elif key == "branch":
                record["branch"] = value
            elif key in {"bare", "detached", "locked", "prunable"}:
                record[key] = True
        if isinstance(record["path"], str) and record["path"]:
            records.append(record)
    return records


def _registered_worktrees(root: Path) -> list[dict[str, Any]]:
    result = _run(["git", "worktree", "list", "--porcelain", "-z"], cwd=root)
    if result.returncode != 0:
        result = _run(["git", "worktree", "list", "--porcelain"], cwd=root)
    if result.returncode != 0:
        detail = (result.stderr or "git worktree list failed").strip()
        raise click.ClickException(
            f"canonical direct-main release cannot inspect git worktrees: {detail}"
        )
    records = _parse_worktree_porcelain_text(result.stdout)
    if not records:
        raise click.ClickException(
            "canonical direct-main release found no registered git worktrees"
        )
    return records


def _is_linked_worktree(root: Path) -> bool:
    try:
        records = _registered_worktrees(root)
    except click.ClickException:
        return False
    primary = Path(records[0]["path"]).resolve()
    return root.resolve() != primary


def _direct_child_name(candidate: Path, parent: Path) -> str | None:
    try:
        rel = candidate.relative_to(parent)
    except ValueError:
        return None
    return rel.name if len(rel.parts) == 1 else None


def _classify_worktree_path(
    candidate: Path, primary: Path
) -> tuple[str, str | None, str | None]:
    workspace = primary.parent
    repo_name = primary.name
    if candidate == primary:
        return "primary", None, None
    stem = _direct_child_name(candidate, primary / ".worktrees")
    if stem and (match := _CANONICAL_WORKTREE_STEM_RE.fullmatch(stem)):
        return "canonical-v5", match.group(1), match.group(2)
    stem = _direct_child_name(candidate, primary / "worktrees")
    if stem and (match := _CANONICAL_WORKTREE_STEM_RE.fullmatch(stem)):
        return "legacy-v4", match.group(1), match.group(2)
    stem = _direct_child_name(candidate, workspace / ".worktrees" / ".branches" / repo_name)
    if stem and (match := _CANONICAL_WORKTREE_STEM_RE.fullmatch(stem)):
        return "legacy-v3", match.group(1), match.group(2)
    stem = _direct_child_name(candidate, workspace / ".worktrees" / repo_name)
    if stem and (match := _CANONICAL_WORKTREE_STEM_RE.fullmatch(stem)):
        return "legacy-v2", match.group(1), match.group(2)
    stem = _direct_child_name(candidate, workspace / ".worktrees")
    if stem and stem.startswith(f"{repo_name}--"):
        rest = stem[len(repo_name) + 2 :]
        if match := _CANONICAL_WORKTREE_STEM_RE.fullmatch(rest):
            return "legacy-v1", match.group(1), match.group(2)

    posix_candidate = PurePosixPath(candidate.as_posix())
    posix_primary = PurePosixPath(primary.as_posix())
    in_temp_root = any(
        temp_root == posix_candidate or temp_root in posix_candidate.parents
        for temp_root in (PurePosixPath("/tmp"), PurePosixPath("/var/tmp"))
    )
    primary_in_temp = any(
        temp_root == posix_primary or temp_root in posix_primary.parents
        for temp_root in (PurePosixPath("/tmp"), PurePosixPath("/var/tmp"))
    )
    if in_temp_root:
        if not primary_in_temp:
            return "system-temp", None, None
        try:
            rel_parts = candidate.relative_to(workspace).parts
        except ValueError:
            return "system-temp", None, None
        if any(part == "tmp" or part.startswith(("tmp-", "temp-", "tmp_")) for part in rel_parts):
            return "system-temp", None, None
    return "unknown", None, None


def _reject_worktree_symlinks(
    primary: Path,
    caller_path: Path,
    worktree_path: Path,
    lease_path: Path,
) -> None:
    if caller_path.is_symlink():
        raise click.ClickException(
            f"canonical direct-main release refuses symlink component: {caller_path}"
        )
    workspace = primary.parent
    for target in (caller_path, primary, worktree_path, lease_path):
        try:
            rel = target.relative_to(workspace)
        except ValueError:
            continue
        current = workspace
        for part in rel.parts:
            current = current / part
            if current.is_symlink():
                raise click.ClickException(
                    f"canonical direct-main release refuses symlink component: {current}"
                )


def _extract_repo_slug(value: str) -> str | None:
    cleaned = value.strip().removesuffix(".git").rstrip("/").lower()
    if not cleaned:
        return None
    if cleaned.startswith("github:"):
        slug = cleaned.removeprefix("github:").strip("/")
        return slug if re.fullmatch(r"[a-z0-9_.-]+/[a-z0-9_.-]+", slug) else None
    if cleaned.startswith("git@") and ":" in cleaned:
        slug = cleaned.partition(":")[2].strip("/")
        return slug if re.fullmatch(r"[a-z0-9_.-]+/[a-z0-9_.-]+", slug) else None
    if "://" in cleaned:
        parsed = urlsplit(cleaned)
        parts = [part for part in parsed.path.split("/") if part]
        if len(parts) >= 2:
            slug = f"{parts[-2]}/{parts[-1]}"
            return slug if re.fullmatch(r"[a-z0-9_.-]+/[a-z0-9_.-]+", slug) else None
    if re.fullmatch(r"[a-z0-9_.-]+/[a-z0-9_.-]+", cleaned):
        return cleaned
    return None


def _repository_refs_compatible(
    root: Path, remote_name: str, candidate_ref: Any
) -> bool:
    if not isinstance(candidate_ref, str) or not candidate_ref.strip():
        return False
    raw_candidate = candidate_ref.strip().removesuffix(".git").rstrip("/").lower()
    remote_url = _safe_git_value("remote", "get-url", remote_name, cwd=root)
    raw_expected = (
        remote_url.strip().removesuffix(".git").rstrip("/").lower()
        if remote_url
        else f"local:{_git_common_dir(root)}".lower()
    )
    if raw_candidate == raw_expected:
        return True
    candidate_slug = _extract_repo_slug(raw_candidate)
    expected_slug = _extract_repo_slug(raw_expected)
    if candidate_slug and expected_slug and candidate_slug == expected_slug:
        return True
    if candidate_slug and remote_url and "://" not in raw_expected and not raw_expected.startswith("git@"):
        local_parts = [part for part in PurePosixPath(raw_expected).parts if part not in {"/", "."}]
        if len(local_parts) >= 2 and f"{local_parts[-2]}/{local_parts[-1]}" == candidate_slug:
            return True
    return False


def _parse_iso_timestamp(value: Any, label: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise click.ClickException(
            f"canonical direct-main release requires valid RFC 3339 {label}"
        )
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as error:
        raise click.ClickException(
            f"canonical direct-main release requires valid RFC 3339 {label}"
        ) from error
    if parsed.tzinfo is None:
        raise click.ClickException(
            f"canonical direct-main release requires timezone-aware {label}"
        )
    return parsed.astimezone(timezone.utc)


def _validate_release_lease(
    *,
    lease_path: Path,
    worktree_path: Path,
    remote_name: str,
    expected_ticket: str,
    expected_worktree_id: str,
    expected_branch: str,
    expected_target_branch: str,
    head_sha: str,
) -> tuple[str, int, int]:
    if not lease_path.is_file():
        raise click.ClickException(
            f"canonical direct-main release requires active change lease at {lease_path}"
        )
    try:
        lease = json.loads(lease_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise click.ClickException(
            f"canonical direct-main release cannot read change lease {lease_path}: {error}"
        ) from error
    if not isinstance(lease, dict) or set(lease) != _CHANGE_LEASE_FIELDS:
        raise click.ClickException(
            "canonical direct-main release change lease is not a valid closed wellmanifest.change-lease/v1 object"
        )
    if lease.get("schema") != _CHANGE_LEASE_SCHEMA:
        raise click.ClickException(
            "canonical direct-main release change lease schema must be wellmanifest.change-lease/v1"
        )
    for key in (
        "leaseId",
        "repositoryRef",
        "targetBranch",
        "ticketId",
        "workstream",
        "branchRef",
        "worktreeId",
        "ownerActor",
        "ownerSession",
    ):
        if not isinstance(lease.get(key), str) or not lease[key].strip():
            raise click.ClickException(
                f"canonical direct-main release change lease field '{key}' is invalid"
            )
    if not _repository_refs_compatible(worktree_path, remote_name, lease.get("repositoryRef")):
        raise click.ClickException(
            "canonical direct-main release change lease belongs to another repository"
        )
    if lease["ticketId"] != expected_ticket:
        raise click.ClickException(
            f"canonical direct-main release change lease ticketId '{lease['ticketId']}' does not match {expected_ticket}"
        )
    if lease["worktreeId"] != expected_worktree_id:
        raise click.ClickException(
            f"canonical direct-main release change lease worktreeId '{lease['worktreeId']}' does not match {expected_worktree_id}"
        )
    if lease["branchRef"] not in {expected_branch, f"refs/heads/{expected_branch}"}:
        raise click.ClickException(
            f"canonical direct-main release change lease branchRef '{lease['branchRef']}' does not match {expected_branch}"
        )
    if lease["targetBranch"] != expected_target_branch:
        raise click.ClickException(
            f"canonical direct-main release change lease targetBranch '{lease['targetBranch']}' does not match {expected_target_branch}"
        )
    if not _SHA256_RE.fullmatch(str(lease.get("scopeHash", ""))) or not _SHA256_RE.fullmatch(
        str(lease.get("planHash", ""))
    ):
        raise click.ClickException(
            "canonical direct-main release change lease hashes must be lowercase SHA-256 values"
        )
    for key in ("leaseRevision", "fencingToken", "eventSequence"):
        val = lease.get(key)
        if type(val) is not int or val < 1:
            raise click.ClickException(
                f"canonical direct-main release change lease {key} must be a positive integer"
            )
    phase = lease.get("phase")
    if phase not in _CHANGE_LEASE_ACTIVE_PHASES:
        raise click.ClickException(
            f"canonical direct-main release change lease is not active (phase: {phase})"
        )
    frozen = lease.get("publicationFrozen")
    if type(frozen) is not bool or frozen != (phase in _CHANGE_LEASE_FROZEN_PHASES):
        raise click.ClickException(
            "canonical direct-main release change lease publicationFrozen does not match phase"
        )
    lease_head = lease.get("headSha")
    if phase in _CHANGE_LEASE_FROZEN_PHASES and lease_head is None:
        raise click.ClickException(
            "canonical direct-main release frozen change lease requires headSha"
        )
    if lease_head is not None:
        if not isinstance(lease_head, str) or not _GIT_HEX_SHA_RE.fullmatch(lease_head):
            raise click.ClickException(
                "canonical direct-main release change lease headSha is invalid"
            )
        if lease_head != head_sha:
            raise click.ClickException(
                f"canonical direct-main release change lease headSha ({lease_head[:12]}) does not match HEAD ({head_sha[:12]})"
            )
    _parse_iso_timestamp(lease.get("issuedAt"), "issuedAt")
    _parse_iso_timestamp(lease.get("heartbeatAt"), "heartbeatAt")
    expires_at = _parse_iso_timestamp(lease.get("expiresAt"), "expiresAt")
    if expires_at <= datetime.now(timezone.utc):
        raise click.ClickException(
            "canonical direct-main release change lease has expired"
        )
    return str(lease["leaseId"]), int(lease["leaseRevision"]), int(lease["fencingToken"])


def _validate_release_merge_receipt(
    *,
    worktree_path: Path,
    remote_name: str,
    target_branch: str,
    head_sha: str,
) -> str:
    common_dir = _git_common_dir(worktree_path)
    rel_registry = "new-project/terminal-receipts.json"
    activity_policy_path = worktree_path / ".governance" / "ticket-activity.json"
    if activity_policy_path.is_file():
        try:
            activity_policy = json.loads(activity_policy_path.read_text(encoding="utf-8"))
            configured_rel = activity_policy.get("registry", {}).get("path")
            if isinstance(configured_rel, str) and configured_rel.strip():
                rel_registry = configured_rel.strip()
        except (OSError, json.JSONDecodeError):
            pass
    receipts_path = common_dir / rel_registry
    if not receipts_path.is_file():
        raise click.ClickException(
            f"canonical direct-main release requires terminal merge receipt registry at {receipts_path}"
        )
    try:
        registry = json.loads(receipts_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise click.ClickException(
            f"canonical direct-main release cannot read terminal receipt registry: {error}"
        ) from error
    if (
        not isinstance(registry, dict)
        or set(registry) != {"schema", "repositoryRef", "receipts"}
        or registry.get("schema") != _TERMINAL_RECEIPT_REGISTRY_SCHEMA
    ):
        raise click.ClickException(
            "canonical direct-main release terminal receipt registry is invalid"
        )
    if not _repository_refs_compatible(
        worktree_path, remote_name, registry.get("repositoryRef")
    ):
        raise click.ClickException(
            "canonical direct-main release terminal receipt registry belongs to another repository"
        )
    receipts = registry.get("receipts")
    if not isinstance(receipts, list) or not receipts:
        raise click.ClickException(
            "canonical direct-main release terminal receipt registry contains no receipts"
        )
    seen_refs: set[str] = set()
    matching_ref: str | None = None
    for entry in receipts:
        if not isinstance(entry, dict) or set(entry) != _TERMINAL_RECEIPT_FIELDS:
            raise click.ClickException(
                "canonical direct-main release terminal receipt entry has invalid fields"
            )
        ref = entry.get("receiptRef")
        if not isinstance(ref, str) or not ref.strip() or ref in seen_refs:
            raise click.ClickException(
                "canonical direct-main release terminal receipt reference is invalid or duplicate"
            )
        seen_refs.add(ref)
        if _CANONICAL_TICKET_RE.fullmatch(str(entry.get("ticket", ""))) is None:
            raise click.ClickException(
                "canonical direct-main release terminal receipt ticket is invalid"
            )
        if not _GIT_HEX_SHA_RE.fullmatch(str(entry.get("headSha", ""))) or not _GIT_HEX_SHA_RE.fullmatch(
            str(entry.get("terminalSha", ""))
        ):
            raise click.ClickException(
                "canonical direct-main release terminal receipt SHA binding is invalid"
            )
        _parse_iso_timestamp(entry.get("occurredAt"), "receipt occurredAt")
        if (
            entry.get("outcome") == "merged"
            and entry.get("targetBranch") == target_branch
            and entry.get("terminalSha") == head_sha
        ):
            matching_ref = ref
    if matching_ref is None:
        raise click.ClickException(
            f"canonical direct-main release requires a verified merged terminal receipt for {target_branch} HEAD {head_sha[:12]}"
        )
    return matching_ref


def validate_canonical_release_checkout(
    policy: DeliveryPolicy,
    *,
    ticket: str | None = None,
    cwd: Path | None = None,
) -> CanonicalReleaseAdmission:
    """Validate Worktrees v5 canonical release checkout, lease, remote base, and merge receipt."""
    caller_path = (
        Path(cwd)
        if cwd is not None
        else Path(os.environ.get("PWD") or os.getcwd())
    )
    if caller_path.is_symlink():
        raise click.ClickException(
            f"canonical direct-main release refuses symlink component: {caller_path}"
        )
    root = _repository_root(cwd)
    records = _registered_worktrees(root)
    if records[0].get("bare"):
        raise click.ClickException(
            "canonical direct-main release cannot run in a bare repository"
        )
    primary_raw = Path(records[0]["path"])
    if primary_raw.is_symlink():
        raise click.ClickException(
            f"canonical direct-main release refuses symlink component: {primary_raw}"
        )
    primary_checkout = primary_raw.resolve()
    resolved_root = root.resolve()

    if ticket is None or not str(ticket).strip():
        raise click.ClickException(
            "canonical direct-main release requires explicit --ticket ticket-NNN; "
            "branch label alone grants no publication authority"
        )
    cleaned_ticket = str(ticket).strip()
    ticket_match = _CANONICAL_TICKET_RE.fullmatch(cleaned_ticket)
    if ticket_match is None:
        raise click.ClickException(
            f"canonical direct-main release requires canonical --ticket ticket-NNN, got '{cleaned_ticket}'"
        )
    ticket_num = ticket_match.group(1)

    for candidate_check in (caller_path, primary_raw):
        try:
            rel_check = candidate_check.relative_to(primary_checkout.parent)
        except ValueError:
            continue
        cur = primary_checkout.parent
        for part in rel_check.parts:
            cur = cur / part
            if cur.is_symlink():
                raise click.ClickException(
                    f"canonical direct-main release refuses symlink component: {cur}"
                )

    classification, stem_ticket, slug = _classify_worktree_path(
        resolved_root, primary_checkout
    )
    if classification == "primary":
        raise click.ClickException(
            "canonical direct-main release requires linked worktree .worktrees/ticket-NNN--slug, "
            "not the primary checkout (classification: primary)"
        )
    if classification != "canonical-v5" or stem_ticket is None or slug is None:
        raise click.ClickException(
            f"canonical direct-main release refuses non-canonical worktree '{resolved_root}' "
            f"(classification: {classification}); expected {primary_checkout / '.worktrees' / f'{cleaned_ticket}--<slug>'}"
        )
    if stem_ticket != cleaned_ticket:
        raise click.ClickException(
            f"canonical direct-main release worktree '{resolved_root.name}' does not match --ticket {cleaned_ticket}"
        )

    worktree_id = f"{cleaned_ticket}--{slug}"
    expected_branch = f"ticket/{ticket_num}-{slug}"
    lease_path = primary_checkout / ".subactor" / "leases" / f"{worktree_id}.json"
    _reject_worktree_symlinks(
        primary_checkout, caller_path, resolved_root, lease_path
    )

    branch = _git_value("branch", "--show-current", cwd=resolved_root)
    if branch != expected_branch:
        raise click.ClickException(
            f"canonical direct-main release requires branch '{expected_branch}' for {worktree_id}, "
            f"current branch is '{branch or 'HEAD (detached)'}'"
        )

    duplicate_count = 0
    for entry in records[1:]:
        entry_path = Path(str(entry["path"])).resolve()
        _, entry_ticket, _ = _classify_worktree_path(entry_path, primary_checkout)
        raw_branch = str(entry.get("branch") or "")
        branch_match = _CANONICAL_TICKET_BRANCH_RE.fullmatch(raw_branch)
        if entry_ticket is None and branch_match is not None:
            entry_ticket = f"ticket-{branch_match.group(1)}"
        norm_branch = raw_branch.removeprefix("refs/heads/")
        if entry_ticket == cleaned_ticket or norm_branch == expected_branch:
            duplicate_count += 1
    if duplicate_count > 1:
        raise click.ClickException(
            f"canonical direct-main release refuses duplicate-delivery worktree registration for {cleaned_ticket} ({expected_branch})"
        )

    dot_git = resolved_root / ".git"
    if dot_git.is_symlink() or not dot_git.is_file():
        raise click.ClickException(
            "canonical direct-main release requires linked worktree .git file"
        )
    dot_git_text = dot_git.read_text(encoding="utf-8").strip()
    if not dot_git_text.startswith("gitdir:"):
        raise click.ClickException(
            "canonical direct-main release worktree .git file is malformed"
        )
    gitdir_target = dot_git_text.partition(":")[2].strip()
    if (
        not gitdir_target
        or Path(gitdir_target).is_absolute()
        or PurePosixPath(gitdir_target).is_absolute()
    ):
        raise click.ClickException(
            "canonical direct-main release requires relative worktree .git link (linkMode=relative); "
            "run git worktree repair --relative-paths"
        )
    admin_gitdir = (resolved_root / gitdir_target).resolve()
    backlink = admin_gitdir / "gitdir"
    if backlink.is_file():
        backlink_target = backlink.read_text(encoding="utf-8").strip()
        if (
            not backlink_target
            or Path(backlink_target).is_absolute()
            or PurePosixPath(backlink_target).is_absolute()
        ):
            raise click.ClickException(
                "canonical direct-main release requires relative admin gitdir backlink (linkMode=relative); "
                "run git worktree repair --relative-paths"
            )

    status = _git_value(
        "status", "--porcelain=v1", "-z", "--untracked-files=all", cwd=resolved_root
    )
    if status:
        raise click.ClickException(
            "canonical direct-main release requires a clean release worktree"
        )

    head_sha = _git_value("rev-parse", "HEAD", cwd=resolved_root)
    remote_base_sha = _pull_request_validation_base(policy, resolved_root)
    if head_sha != remote_base_sha:
        raise click.ClickException(
            f"canonical direct-main release requires HEAD to equal authoritative {policy.remote}/{policy.base_branch} "
            f"({head_sha[:12]} != {remote_base_sha[:12]})"
        )

    lease_id, lease_revision, fencing_seq = _validate_release_lease(
        lease_path=lease_path,
        worktree_path=resolved_root,
        remote_name=policy.remote,
        expected_ticket=cleaned_ticket,
        expected_worktree_id=worktree_id,
        expected_branch=expected_branch,
        expected_target_branch=policy.base_branch,
        head_sha=head_sha,
    )
    merge_receipt_ref = _validate_release_merge_receipt(
        worktree_path=resolved_root,
        remote_name=policy.remote,
        target_branch=policy.base_branch,
        head_sha=head_sha,
    )
    return CanonicalReleaseAdmission(
        ticket=cleaned_ticket,
        slug=slug,
        worktree_id=worktree_id,
        branch=expected_branch,
        primary_checkout=str(primary_checkout),
        worktree_path=str(resolved_root),
        lease_path=str(lease_path),
        head_sha=head_sha,
        remote_base_sha=remote_base_sha,
        lease_id=lease_id,
        lease_revision=lease_revision,
        fencing_token=fencing_seq,
        merge_receipt_ref=merge_receipt_ref,
    )


def validate_delivery_ready(
    policy: DeliveryPolicy,
    *,
    cwd: Path | None = None,
    ticket: str | None = None,
    source_hub_verification: str = "local",
) -> CanonicalReleaseAdmission | None:
    """Fail before workflow side effects when delivery prerequisites are unmet."""
    caller_path = Path(cwd) if cwd is not None else None
    if caller_path is not None and caller_path.is_symlink() and policy.mode == "direct-main":
        raise click.ClickException(
            f"canonical direct-main release refuses symlink component: {caller_path}"
        )
    root = _repository_root(cwd)
    if source_hub_verification not in {"local", "protected-ci"}:
        raise click.ClickException("unknown source-hub verification strategy")
    if source_hub_verification == "protected-ci":
        from goal.governance.review_preparation import validate_strategy

        validate_strategy(policy)
    canonical_admission: CanonicalReleaseAdmission | None = None

    if policy.mode == "publish-only":
        status = _git_value("status", "--porcelain", cwd=root)
        if status:
            raise click.ClickException(
                "publish-only requires a clean working tree before bootstrap"
            )

        remote_ref = f"refs/heads/{policy.base_branch}"
        remote = _run(
            ["git", "ls-remote", "--heads", policy.remote, remote_ref],
            cwd=root,
        )
        if remote.returncode != 0:
            detail = (remote.stderr or "remote base lookup failed").strip()
            raise click.ClickException(
                f"publish-only could not resolve authoritative {policy.remote}/{policy.base_branch}: {detail}"
            )
        remote_rows = [
            line.split() for line in remote.stdout.splitlines() if line.strip()
        ]
        if len(remote_rows) != 1 or len(remote_rows[0]) != 2:
            raise click.ClickException(
                f"publish-only requires exactly one authoritative {policy.remote}/{policy.base_branch} head"
            )
        local_head = _git_value("rev-parse", "HEAD", cwd=root)
        remote_head = remote_rows[0][0]
        if local_head != remote_head:
            raise click.ClickException(
                "publish-only requires HEAD to equal the authoritative remote base "
                f"({local_head[:12]} != {remote_head[:12]})"
            )

    if policy.mode == "direct-main":
        branch = _git_value("branch", "--show-current", cwd=root)
        is_linked = _is_linked_worktree(root)
        is_ticket_branch = _CANONICAL_TICKET_BRANCH_RE.fullmatch(branch) is not None
        if ticket is not None or is_linked or is_ticket_branch:
            canonical_admission = validate_canonical_release_checkout(
                policy,
                ticket=ticket,
                cwd=cwd if cwd is not None else root,
            )
        elif branch != policy.base_branch:
            raise click.ClickException(
                f"direct-main requires branch '{policy.base_branch}', current branch is '{branch}'"
            )

    if policy.mode == "pull-request":
        if shutil.which("gh") is None:
            raise click.ClickException(
                "pull-request delivery requires the authenticated `gh` CLI"
            )
        auth = _run(["gh", "auth", "status"], cwd=root)
        if auth.returncode != 0:
            raise click.ClickException("pull-request delivery requires `gh auth login`")

    validation_base: str | None = None
    if policy.mode == "pull-request":
        validation_base = _pull_request_validation_base(policy, root)
    elif canonical_admission is not None:
        validation_base = canonical_admission.remote_base_sha

    if source_hub_verification == "protected-ci":
        from goal.governance.review_preparation import validate_preparation

        # Never enter the complete-local gate cache with a pending CI result.
        validate_preparation(policy, ticket, root, base=validation_base)
        return None

    if policy.require_clean_governance:
        use_dedup = os.environ.get("GOAL_NO_PREFLIGHT_CACHE") != "1"
        gate_key: tuple[str, str, str, str, str | None] | None = None
        if use_dedup:
            try:
                head = _safe_git_value("rev-parse", "HEAD", cwd=root)
                status = _safe_git_value(
                    "status", "--porcelain=v1", "-z", "--untracked-files=all", cwd=root
                )
                gate_key = (
                    str(root.resolve()),
                    policy.mode,
                    head,
                    status,
                    validation_base,
                )
            except Exception:
                gate_key = None

        if gate_key is not None and gate_key in _DELIVERY_GATE_CACHE:
            return canonical_admission

        if validation_base is not None:
            _governance_gate(root, base=validation_base)
        else:
            _governance_gate(root)

        if gate_key is not None:
            _DELIVERY_GATE_CACHE.add(gate_key)

    return canonical_admission


def _audit_path(root: Path) -> Path:
    directory = _git_common_dir(root) / "goal-delivery"
    directory.mkdir(parents=True, exist_ok=True)
    return directory / "delivery-events.jsonl"


def record_delivery_event(
    policy: DeliveryPolicy,
    result: str,
    *,
    detail: str = "",
    head: str = "",
    cwd: Path | None = None,
) -> None:
    """Append a credential-free delivery event, unless this is only a dry run."""
    if preview_active():
        return
    root = _repository_root(cwd)
    commit = _git_value("rev-parse", "HEAD", cwd=root)
    branch = _git_value("branch", "--show-current", cwd=root)
    event = {
        "base": policy.base_branch,
        "branch": branch,
        "commit": commit,
        "detail": detail,
        "head": head,
        "mode": policy.mode,
        "remote": policy.remote,
        "result": result,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    with _audit_path(root).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, sort_keys=True) + "\n")


def _ticket_is_active(root: Path, directory: Path) -> bool:
    """Use adopted activity authority, retaining legacy status-only support."""
    try:
        content = (directory / "README.md").read_text(encoding="utf-8")
    except FileNotFoundError:
        return False
    except (OSError, UnicodeDecodeError) as error:
        raise click.ClickException(
            f"cannot inspect governed ticket {directory.name}: {error}"
        ) from error
    projected_active = re.search(
        r"^-\s+\*\*Status\*\*:\s*IN_PROGRESS(?:\s|$)", content,
        flags=re.IGNORECASE | re.MULTILINE,
    ) is not None
    if not projected_active:
        return False

    policy = root / ".governance/ticket-activity.json"
    runtime = root / ".governance/ticket_activity.py"
    if policy.exists():
        if not runtime.is_file():
            raise click.ClickException("GOV-TICKET-ACTIVITY-001: managed resolver is missing")
        result = _run(
            [sys.executable, str(runtime), "--root", str(root), "resolve",
             "--ticket-dir", str(directory), "--active-status", "IN_PROGRESS"],
            cwd=root,
        )
        try:
            value = json.loads(result.stdout)
            active = value["active"]
            if (type(active) is not bool or value.get("ticket") != directory.name
                    or result.returncode != (0 if active else 1)):
                raise ValueError("inconsistent activity response")
        except (ValueError, KeyError, TypeError) as error:
            detail = result.stderr.strip() or "invalid managed activity response"
            raise click.ClickException(f"GOV-TICKET-ACTIVITY-001: {detail}") from error
        return active

    return True



def _clean_synchronized_base(policy: DeliveryPolicy, root: Path) -> bool:
    if _git_value("status", "--porcelain", "--untracked-files=all", cwd=root):
        return False
    if _git_value("branch", "--show-current", cwd=root) != policy.base_branch:
        return False
    remote = _run(
        ["git", "ls-remote", "--heads", policy.remote, f"refs/heads/{policy.base_branch}"],
        cwd=root,
    )
    if remote.returncode:
        raise click.ClickException(
            "pull-request delivery requires a ticket; none was found and "
            "the remote base could not be verified for no-change delivery"
        )
    rows = [line.split() for line in remote.stdout.splitlines() if line.strip()]
    return rows == [[_git_value("rev-parse", "HEAD", cwd=root), f"refs/heads/{policy.base_branch}"]]


def resolve_pull_request_ticket(
    policy: DeliveryPolicy,
    ticket: str | None,
    *,
    cwd: Path | None = None,
) -> str | None:
    """Resolve one governed ticket before pull-request workflow mutations."""
    if policy.mode != "pull-request":
        return ticket
    if ticket is not None:
        cleaned = str(ticket).strip()
        if re.fullmatch(r"ticket-[0-9]{3,}", cleaned) is None:
            raise click.ClickException(
                "pull-request delivery requires canonical `--ticket ticket-NNN`"
            )
        return cleaned

    root = _repository_root(cwd)
    active: list[str] = []
    for directory in sorted((root / "project").glob("ticket-*")):
        if not directory.is_dir() or re.fullmatch(r"ticket-[0-9]+", directory.name) is None:
            continue
        if _ticket_is_active(root, directory):
            active.append(directory.name)

    # Pending work in another checkout does not create a delta on this base.
    # Inspect activity first so malformed registry evidence still fails closed.
    if _clean_synchronized_base(policy, root):
        return None
    if len(active) == 1:
        return active[0]
    if not active:
        raise click.ClickException(
            "pull-request delivery requires `--ticket` or exactly one "
            "IN_PROGRESS governance ticket; none was found"
        )
    raise click.ClickException(
        "pull-request delivery requires explicit `--ticket` when multiple "
        "IN_PROGRESS governance tickets exist: " + ", ".join(active)
    )


@contextmanager
def authorized_push(
    policy: DeliveryPolicy,
    *,
    cwd: Path | None = None,
) -> Iterator[None]:
    """Create a short-lived file-backed capability inherited by Git hooks."""
    root = _repository_root(cwd)
    directory = _git_dir(root) / "goal-delivery"
    directory.mkdir(parents=True, exist_ok=True)
    capability = secrets.token_urlsafe(32)
    transaction = directory / f"{secrets.token_hex(16)}.json"
    payload = {
        "expires": int(time.time()) + TRANSACTION_TTL_SECONDS,
        "mode": policy.mode,
        "remote": policy.remote,
        "tokenHash": hashlib.sha256(capability.encode("utf-8")).hexdigest(),
    }
    transaction.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
    transaction.chmod(0o600)
    previous_path = os.environ.get(TRANSACTION_ENV)
    previous_capability = os.environ.get(CAPABILITY_ENV)
    os.environ[TRANSACTION_ENV] = str(transaction)
    os.environ[CAPABILITY_ENV] = capability
    try:
        yield
    finally:
        if previous_path is None:
            os.environ.pop(TRANSACTION_ENV, None)
        else:
            os.environ[TRANSACTION_ENV] = previous_path
        if previous_capability is None:
            os.environ.pop(CAPABILITY_ENV, None)
        else:
            os.environ[CAPABILITY_ENV] = previous_capability
        transaction.unlink(missing_ok=True)


def authorize_hook_push(
    policy: DeliveryPolicy | None,
    remote_name: str,
    *,
    cwd: Path | None = None,
) -> bool:
    """Validate a Goal-created capability for a managed pre-push hook."""
    if policy is None or not policy.require_goal_a:
        return True
    root = _repository_root(cwd)
    raw_path = os.environ.get(TRANSACTION_ENV, "")
    capability = os.environ.get(CAPABILITY_ENV, "")
    if not raw_path or not capability:
        raise click.ClickException("governance blocks raw git push; run `goal -a`")
    transaction = Path(raw_path).resolve()
    allowed_directory = (_git_dir(root) / "goal-delivery").resolve()
    if not transaction.is_relative_to(allowed_directory) or not transaction.is_file():
        raise click.ClickException("invalid Goal delivery transaction")
    try:
        payload = json.loads(transaction.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise click.ClickException("invalid Goal delivery transaction") from error
    expected = hashlib.sha256(capability.encode("utf-8")).hexdigest()
    valid = (
        secrets.compare_digest(str(payload.get("tokenHash", "")), expected)
        and int(payload.get("expires", 0)) >= int(time.time())
        and payload.get("remote") == remote_name
        and payload.get("remote") == policy.remote
        and payload.get("mode") in policy.allowed_modes
    )
    if not valid:
        raise click.ClickException("expired or mismatched Goal delivery transaction")
    return True


def _hook_path(root: Path) -> Path:
    return _git_dir(root) / "hooks" / "pre-push"


def _managed_hook_block() -> str:
    return (
        f"{HOOK_START}\n"
        "if ! command -v goal >/dev/null 2>&1; then\n"
        "  echo 'governance requires Goal, but goal is not on PATH' >&2\n"
        "  exit 1\n"
        "fi\n"
        'goal governance authorize-push "$@" || exit $?\n'
        f"{HOOK_END}\n"
    )


def install_delivery_hook(*, cwd: Path | None = None) -> Path:
    """Append the managed block while preserving an existing pre-push hook."""
    root = _repository_root(cwd)
    path = _hook_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text(encoding="utf-8") if path.exists() else "#!/bin/sh\n"
    if HOOK_START not in existing:
        separator = "" if existing.endswith("\n") else "\n"
        path.write_text(existing + separator + _managed_hook_block(), encoding="utf-8")
    path.chmod(path.stat().st_mode | 0o111)
    return path


def check_delivery_hook(*, cwd: Path | None = None) -> bool:
    path = _hook_path(_repository_root(cwd))
    if not path.is_file():
        return False
    text = path.read_text(encoding="utf-8")
    return HOOK_START in text and HOOK_END in text and os.access(path, os.X_OK)


def remove_delivery_hook(*, cwd: Path | None = None) -> Path:
    """Remove only Goal's bounded block and preserve project-owned hook logic."""
    root = _repository_root(cwd)
    path = _hook_path(root)
    if not path.exists():
        return path
    text = path.read_text(encoding="utf-8")
    pattern = re.compile(
        rf"\n?{re.escape(HOOK_START)}.*?{re.escape(HOOK_END)}\n?",
        re.DOTALL,
    )
    cleaned = pattern.sub("\n", text).rstrip() + "\n"
    path.write_text(cleaned, encoding="utf-8")
    return path


def _legacy_pr_head(ticket: str | None, root: Path) -> str:
    identity = ticket or _git_value("rev-parse", "--short=12", "HEAD", cwd=root)
    slug = re.sub(r"[^a-z0-9-]+", "-", identity.lower()).strip("-")
    return f"goal/{slug or 'change'}"


def _pr_head(ticket: str | None, root: Path) -> str:
    current = _git_value("branch", "--show-current", cwd=root)
    if current.startswith("ticket/"):
        match = re.fullmatch(r"ticket/([0-9]{3,})-[a-z0-9]+(?:-[a-z0-9]+)*", current)
        if match is None or ticket != f"ticket-{match[1]}":
            raise click.ClickException(
                "canonical ticket/NNN-slug branch must match the delivery ticket"
            )
        return current
    return _legacy_pr_head(ticket, root)


def subject_binds_ticket(subject: str, ticket: str) -> bool:
    """Whether a commit subject names ``ticket`` in a supported binding form.

    Goal writes ``[ticket-NNN] title``. Repositories whose commit-msg hooks
    enforce Conventional Commits bind the ticket in the scope instead, e.g.
    ``build(ticket-004): title`` or ``fix(delivery, ticket-004)!: title``.
    Both name exactly one distinct ticket; a scope containing another ticket
    or only a longer id such as ``ticket-0041`` does not bind ``ticket-004``.
    """
    if subject.startswith(f"[{ticket}] "):
        return True
    match = CONVENTIONAL_SUBJECT_RE.match(subject)
    if match is None:
        return False
    scope_parts = {part.strip() for part in match.group("scope").split(",")}
    scope_tickets = {
        part for part in scope_parts if re.fullmatch(r"ticket-[0-9]+", part)
    }
    return scope_tickets == {ticket}


def _legacy_sync_merge_binds_ticket(parents: str, subject: str, ticket: str) -> bool:
    """Accept the old sync subject only for an actual, unambiguous Git merge."""
    return (
        len(parents.split()) > 1
        and re.fullmatch(
            r"chore\(merge\): sync current [A-Za-z0-9][A-Za-z0-9._/-]* \("
            + re.escape(ticket) + r"\)",
            subject,
        ) is not None
        and re.findall(r"\bticket-[0-9]+\b", subject) == [ticket]
    )


def pending_pull_request_delivery(
    policy: DeliveryPolicy,
    *,
    ticket: str | None,
    cwd: Path | None = None,
) -> PendingPullRequestDelivery | None:
    """Classify one clean, ticket-bound commit range ahead of remote base."""
    if policy.mode != "pull-request" or not ticket:
        return None

    root = _repository_root(cwd)
    if _git_value("status", "--porcelain=v1", "--untracked-files=all", cwd=root):
        return None

    remote_ref = f"refs/heads/{policy.base_branch}"
    remote = _run(
        ["git", "ls-remote", "--heads", policy.remote, remote_ref],
        cwd=root,
    )
    if remote.returncode != 0:
        detail = (remote.stderr or "remote base lookup failed").strip()
        raise click.ClickException(
            "pull-request resume could not resolve authoritative "
            f"{policy.remote}/{policy.base_branch}: {detail}"
        )
    rows = [line.split() for line in remote.stdout.splitlines() if line.strip()]
    if len(rows) != 1 or len(rows[0]) != 2:
        raise click.ClickException(
            "pull-request resume requires exactly one authoritative "
            f"{policy.remote}/{policy.base_branch} head"
        )

    base_sha = rows[0][0]
    head_sha = _git_value("rev-parse", "HEAD", cwd=root)
    if head_sha == base_sha:
        return None

    known_base = _run(
        ["git", "cat-file", "-e", f"{base_sha}^{{commit}}"],
        cwd=root,
    )
    if known_base.returncode != 0:
        raise click.ClickException(
            "pull-request resume cannot verify the authoritative base locally; "
            f"fetch {policy.remote}/{policy.base_branch} and retry"
        )

    head_is_merged = _run(
        ["git", "merge-base", "--is-ancestor", head_sha, base_sha],
        cwd=root,
    )
    if head_is_merged.returncode == 0:
        return None
    if head_is_merged.returncode not in {0, 1}:
        raise click.ClickException("pull-request resume could not compare Git history")

    base_is_ancestor = _run(
        ["git", "merge-base", "--is-ancestor", base_sha, head_sha],
        cwd=root,
    )
    if base_is_ancestor.returncode != 0:
        if base_is_ancestor.returncode == 1:
            raise click.ClickException(
                "pull-request resume refuses a history divergent from the "
                f"authoritative {policy.remote}/{policy.base_branch}"
            )
        raise click.ClickException("pull-request resume could not compare Git history")

    subjects_result = _run(
        ["git", "log", "--format=%P%x00%s", f"{base_sha}..{head_sha}"],
        cwd=root,
    )
    records = [line.split("\0", 1) for line in subjects_result.stdout.splitlines() if line]
    if subjects_result.returncode != 0 or not records or any(len(row) != 2 for row in records):
        raise click.ClickException("pull-request resume found no committed candidate")
    subjects = [subject for _, subject in records]
    unbound = [
        subject for parents, subject in records
        if not subject_binds_ticket(subject, ticket)
        and not _legacy_sync_merge_binds_ticket(parents, subject, ticket)
    ]
    if unbound:
        raise click.ClickException(
            f"pull-request resume refuses commits not bound to {ticket}: {unbound[0]}"
        )

    files_result = _run(
        [
            "git",
            "diff",
            "--name-only",
            "--diff-filter=ACDMRTUXB",
            f"{base_sha}..{head_sha}",
        ],
        cwd=root,
    )
    files = tuple(line for line in files_result.stdout.splitlines() if line)
    if files_result.returncode != 0 or not files:
        raise click.ClickException(
            "pull-request resume found no file changes in the committed candidate"
        )

    return PendingPullRequestDelivery(
        base_sha=base_sha,
        head_sha=head_sha,
        title=subjects[0],
        files=files,
    )


def _graphql_rate_exhausted(result: subprocess.CompletedProcess) -> bool:
    detail = (str(result.stderr or '') + str(result.stdout or '')).lower()
    return result.returncode != 0 and 'graphql' in detail and (
        'graphql_rate_limit' in detail or ('rate limit' in detail and 'exceeded' in detail)
    )


def _rest_repository(policy: DeliveryPolicy, root: Path) -> str:
    remote = _git_value('remote', 'get-url', policy.remote, cwd=root)
    match = re.fullmatch(r'(?:[^@/]+@)?github\.com:([^?#]+)', remote)
    if match:
        repository = match[1]
    else:
        parsed = urlsplit(remote)
        if (parsed.scheme not in ('https', 'ssh') or parsed.hostname != 'github.com'
                or parsed.query or parsed.fragment):
            raise click.ClickException('REST recovery requires an exact github.com repository on the configured remote')
        repository = parsed.path.removeprefix('/')
    repository = repository.removesuffix('.git')
    if (not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repository)
            or any(part in ('.', '..') for part in repository.split('/'))):
        raise click.ClickException('REST recovery could not resolve the configured repository')
    return repository


def _rest_open_pull_requests(policy: DeliveryPolicy, head: str, root: Path) -> list[dict[str, str]]:
    repository = _rest_repository(policy, root)
    query = urlencode({'state': 'open', 'head': repository.split('/')[0] + ':' + head,
                       'base': policy.base_branch, 'per_page': 2})
    result = _run(['gh', 'api', f'repos/{repository}/pulls?{query}'], cwd=root)
    if result.returncode:
        raise click.ClickException('could not query open pull requests through REST')
    try:
        rows = json.loads(result.stdout)
    except (TypeError, json.JSONDecodeError) as error:
        raise click.ClickException('REST pull request query returned invalid JSON') from error
    if not isinstance(rows, list):
        raise click.ClickException('REST pull request query returned an invalid result')
    matches = []
    for row in rows:
        if not isinstance(row, dict):
            raise click.ClickException('REST pull request query returned an invalid entry')
        base, branch = row.get('base'), row.get('head')
        if (row.get('state') != 'open' or not isinstance(base, dict)
                or not isinstance(branch, dict) or base.get('ref') != policy.base_branch
                or branch.get('ref') != head
                or not isinstance(base.get('repo'), dict) or not isinstance(branch.get('repo'), dict)
                or base['repo'].get('full_name') != repository
                or branch['repo'].get('full_name') != repository):
            raise click.ClickException('REST pull request binding does not match repository, base and branch')
        url, sha = row.get('html_url'), branch.get('sha')
        if (not isinstance(url, str)
                or not re.fullmatch(r'https://github\.com/' + re.escape(repository) + r'/pull/[1-9][0-9]*', url)
                or not isinstance(sha, str) or not re.fullmatch(r'[0-9a-f]{40}', sha)):
            raise click.ClickException('REST pull request is missing a valid URL or head commit')
        matches.append({'url': url, 'headRefOid': sha})
    if len(matches) > 1:
        raise click.ClickException(f"multiple open pull requests use governed branch '{head}'")
    return matches


def _recover_pull_request_creation(
    policy: DeliveryPolicy, head: str, title: str, root: Path,
    *, body: str = "Created by governed goal -a pull-request delivery.",
) -> None:
    # A failed CLI request may already have created the PR. Observe first;
    # preserve the final current-HEAD verification instead of posting twice.
    if _rest_open_pull_requests(policy, head, root):
        return
    repository = _rest_repository(policy, root)
    payload = {'base': policy.base_branch, 'head': head, 'title': title,
               'body': body}
    with tempfile.TemporaryDirectory(prefix='goal-pr-rest-') as directory:
        request = Path(directory) / 'request.json'
        request.write_text(json.dumps(payload), encoding='utf-8')
        request.chmod(0o600)
        result = _run(['gh', 'api', f'repos/{repository}/pulls', '--method', 'POST',
                       '--input', str(request)], cwd=root)
    if result.returncode:
        raise click.ClickException('could not create pull request through REST; reconcile before another attempt')


def _query_open_pull_request(
    policy: DeliveryPolicy, head: str, root: Path,
) -> dict[str, str] | None:
    """Observe one open PR without requiring its pre-push head to be current."""
    result = _run(
        ["gh", "pr", "list", "--state", "open", "--head", head,
         "--base", policy.base_branch, "--limit", "2", "--json", "url,headRefOid"],
        cwd=root,
    )
    if _graphql_rate_exhausted(result):
        matches = _rest_open_pull_requests(policy, head, root)
    elif result.returncode != 0:
        raise click.ClickException(
            "could not query open pull requests: "
            + (result.stderr or "unknown gh error").strip()
        )
    else:
        try:
            matches = json.loads(result.stdout)
        except json.JSONDecodeError as error:
            raise click.ClickException(
                "could not query open pull requests: gh returned invalid JSON"
            ) from error
    if not isinstance(matches, list):
        raise click.ClickException("could not query open pull requests: gh returned an invalid result")
    if len(matches) > 1:
        raise click.ClickException(f"multiple open pull requests use governed branch '{head}'")
    if not matches:
        return None
    match = matches[0]
    if not isinstance(match, dict):
        raise click.ClickException("could not query open pull requests: gh returned an invalid entry")
    if any(not isinstance(match.get(key), str) or not match[key].strip()
           for key in ("url", "headRefOid")):
        raise click.ClickException("open pull request is missing its URL or head commit")
    return {key: match[key].strip() for key in ("url", "headRefOid")}


def _publication_head(policy: DeliveryPolicy, ticket: str | None, root: Path) -> str:
    head = _pr_head(ticket, root)
    legacy = _legacy_pr_head(ticket, root)
    if head == legacy:
        return head
    canonical_pr = _query_open_pull_request(policy, head, root)
    legacy_pr = _query_open_pull_request(policy, legacy, root)
    if canonical_pr is not None and legacy_pr is not None:
        raise click.ClickException(
            "canonical and legacy ticket branches both have open pull requests; reconcile before push"
        )
    # Updating a pre-existing alias is a compatibility path, never a new alias.
    # The subsequent non-forced push and exact-head observation still apply.
    return legacy if legacy_pr is not None else head


def _find_open_pull_request(
    policy: DeliveryPolicy,
    head: str,
    root: Path,
    *,
    expected_head: str | None = None,
) -> str | None:
    """Resolve one open PR and bind it to the expected published commit."""
    if expected_head is None:
        expected_head = _git_value("rev-parse", "HEAD", cwd=root)
    for attempt in range(PULL_REQUEST_HEAD_ATTEMPTS):
        match = _query_open_pull_request(policy, head, root)
        if match is None:
            return None
        actual_head = match["headRefOid"]
        if actual_head == expected_head:
            return match["url"]
        if attempt + 1 < PULL_REQUEST_HEAD_ATTEMPTS:
            time.sleep(PULL_REQUEST_HEAD_RETRY_SECONDS)
            continue
        raise click.ClickException(
            f"open pull request for '{head}' targets {actual_head}, "
            f"not current pushed HEAD {expected_head}"
        )
    raise AssertionError("pull-request head retry loop exhausted unexpectedly")


def deliver_pull_request(
    policy: DeliveryPolicy,
    *,
    ticket: str | None,
    title: str,
    cwd: Path | None = None,
    expected_candidate: PendingPullRequestDelivery | None = None,
    body: str = "Created by governed goal -a pull-request delivery.",
) -> tuple[str, str]:
    """Push a controlled head branch and create or reuse its pull request."""
    root = _repository_root(cwd)
    if expected_candidate is not None:
        from goal.governance.review_preparation import validate_preparation

        if validate_preparation(policy, ticket, root) != expected_candidate:
            raise click.ClickException("protected-ci frozen candidate changed before push")
    if expected_candidate is None and policy.require_clean_governance and is_new_project_source_hub(root):
        validation_base = _pull_request_validation_base(policy, root)
        head_sha = _git_value("rev-parse", "HEAD", cwd=root)
        _source_hub_candidate_gate(root, base=validation_base, head=head_sha)
    head = _publication_head(policy, ticket, root)
    current = _git_value("branch", "--show-current", cwd=root)
    if expected_candidate is not None and head != current:
        raise click.ClickException("protected-ci refuses publication through a legacy branch alias")
    push_arguments = ["git", "push"]
    if current:
        push_arguments.append("-u")
    push_source = expected_candidate.head_sha if expected_candidate is not None else "HEAD"
    push_arguments.extend([policy.remote, f"{push_source}:refs/heads/{head}"])
    with authorized_push(policy, cwd=root):
        if expected_candidate is not None:
            from goal.governance.review_preparation import assert_candidate

            assert_candidate(policy, ticket, root, expected_candidate)
        pushed = _run(push_arguments, cwd=root)
    if pushed.returncode != 0:
        raise click.ClickException(
            f"could not push PR branch '{head}': "
            + (pushed.stderr or "unknown git error").strip()
        )

    if expected_candidate is not None:
        assert_candidate(policy, ticket, root, expected_candidate)
    lookup_arguments = (
        {"expected_head": expected_candidate.head_sha}
        if expected_candidate is not None else {}
    )
    existing_url = _find_open_pull_request(policy, head, root, **lookup_arguments)
    if expected_candidate is not None:
        assert_candidate(policy, ticket, root, expected_candidate)
    if existing_url is not None:
        return head, existing_url

    created = _run(
        [
            "gh",
            "pr",
            "create",
            "--base",
            policy.base_branch,
            "--head",
            head,
            "--title",
            title,
            "--body",
            body,
        ],
        cwd=root,
    )
    if _graphql_rate_exhausted(created):
        if expected_candidate is not None:
            assert_candidate(policy, ticket, root, expected_candidate)
        _recover_pull_request_creation(policy, head, title, root, body=body)
    elif created.returncode != 0:
        raise click.ClickException(
            "could not create pull request: "
            + (created.stderr or "unknown gh error").strip()
        )
    if expected_candidate is not None:
        assert_candidate(policy, ticket, root, expected_candidate)
    created_url = _find_open_pull_request(policy, head, root, **lookup_arguments)
    if expected_candidate is not None:
        assert_candidate(policy, ticket, root, expected_candidate)
    if created_url is None:
        raise click.ClickException(
            "gh pr create reported success, but no matching open pull request exists"
        )
    return head, created_url


def policy_payload(policy: DeliveryPolicy | None) -> dict[str, Any]:
    if policy is None:
        return {
            "enabled": False,
            "localHookIsSecurityBoundary": False,
            "serverEnforcementRequired": True,
        }
    payload = asdict(policy)
    payload["allowed_modes"] = list(policy.allowed_modes)
    return {
        "enabled": True,
        "policy": payload,
        "localHookIsSecurityBoundary": False,
        "serverEnforcementRequired": True,
    }
