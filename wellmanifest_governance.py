"""Pytest lifecycle bridge for the adopted wellmanifest governance gate."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path


class GovernanceGateError(RuntimeError):
    """Raised when deterministic governance rejects the current checkout."""


def _git(root: Path, *args: str) -> str | None:
    result = subprocess.run(
        ["git", *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        return None
    return result.stdout.strip()


def _activate_managed_hook(root: Path) -> None:
    """Activate the installed clone-local hook before enforcing the gate."""
    contract_path = root / ".governance" / "agent-hosts.json"
    if not contract_path.is_file():
        return
    try:
        contract = json.loads(contract_path.read_text(encoding="utf-8"))
        hook = contract["hook"]
        hook_path = hook["path"]
        hooks_config = hook["hooksPathConfig"]
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError):
        return
    if not all(isinstance(value, str) and value for value in (hook_path, hooks_config)):
        return
    hook_file = Path(hook_path)
    config_path = Path(hooks_config)
    if (
        hook_file.is_absolute()
        or config_path.is_absolute()
        or ".." in hook_file.parts
        or ".." in config_path.parts
        or not (root / hook_file).is_file()
    ):
        return
    subprocess.run(
        ["git", "config", "--local", "core.hooksPath", hooks_config],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )


def _merged_base(root: Path, base: str, head: object) -> str:
    """Return the base that GitHub merged with the pull request head.

    The event keeps the base from the last base update of the pull request, while
    the test merge starts from the current target branch. Comparing with the old
    base would blame the pull request for changes that others merged since then.
    Any other checkout, or a merge that does not continue the event base, keeps it.
    """
    parents = (_git(root, "rev-list", "--parents", "-n", "1", "HEAD") or "").split()[1:]
    if len(parents) != 2 or parents[1] != head:
        return base
    if _git(root, "merge-base", "--is-ancestor", base, parents[0]) is None:
        return base
    return parents[0]


def _github_event_base(root: Path) -> str | None:
    event_path = os.environ.get("GITHUB_EVENT_PATH", "").strip()
    if not event_path:
        return None
    try:
        event = json.loads(Path(event_path).read_text(encoding="utf-8"))
        base = event["pull_request"]["base"]["sha"]
        head = event["pull_request"].get("head", {}).get("sha")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, AttributeError):
        return None
    if not isinstance(base, str) or re.fullmatch(r"[0-9a-f]{40}", base) is None:
        return None
    if _git(root, "cat-file", "-e", f"{base}^{{commit}}") is None:
        subprocess.run(
            ["git", "fetch", "--no-tags", "--depth=1", "origin", base],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
    if _git(root, "cat-file", "-e", f"{base}^{{commit}}") is not None:
        return _merged_base(root, base, head)
    return None


_BRANCH_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*")


def _github_event_default_branch() -> str | None:
    event_path = os.environ.get("GITHUB_EVENT_PATH", "").strip()
    if not event_path:
        return None
    try:
        event = json.loads(Path(event_path).read_text(encoding="utf-8"))
        branch = event["repository"]["default_branch"]
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError):
        return None
    return branch if isinstance(branch, str) else None


def _target_branches() -> list[str]:
    branches: list[str] = []
    for branch in (
        os.environ.get("GITHUB_BASE_REF", "").strip(),
        _github_event_default_branch(),
        "main",
    ):
        if (
            branch
            and _BRANCH_NAME.fullmatch(branch) is not None
            and ".." not in branch
            and not branch.endswith((".lock", "/"))
            and branch not in branches
        ):
            branches.append(branch)
    return branches


def _upstream_merge_base(root: Path, branches: list[str]) -> str | None:
    for branch in branches:
        candidate = f"origin/{branch}"
        if _git(root, "rev-parse", "--verify", f"{candidate}^{{commit}}") is None:
            continue
        merge_base = _git(root, "merge-base", "HEAD", candidate)
        if merge_base:
            return merge_base
    return None


def _fetch_ci_target_branches(root: Path, branches: list[str]) -> bool:
    """Fetch target branches in CI checkouts that carry only the pushed ref.

    Push-triggered CI runs check out one shallow ref with no pull-request
    base, so no merge base is computable. Only in CI, and only from the
    configured origin, fetch the target branches and the missing history.
    """
    if os.environ.get("CI", "").strip().lower() not in {"1", "true", "yes"}:
        return False
    if _git(root, "remote", "get-url", "origin") is None:
        return False
    command = ["fetch", "--no-tags", "--quiet"]
    if _git(root, "rev-parse", "--is-shallow-repository") == "true":
        command.append("--unshallow")
    command.append("origin")
    command.extend(f"+refs/heads/{branch}:refs/remotes/origin/{branch}" for branch in branches)
    if _git(root, *command) is not None:
        return True
    # A missing optional branch fails the combined fetch; retry one by one.
    fetched = False
    for branch in branches:
        single = ["fetch", "--no-tags", "--quiet"]
        if _git(root, "rev-parse", "--is-shallow-repository") == "true":
            single.append("--unshallow")
        single.extend(("origin", f"+refs/heads/{branch}:refs/remotes/origin/{branch}"))
        fetched = _git(root, *single) is not None or fetched
    return fetched


def _resolve_base(root: Path) -> str:
    explicit = os.environ.get("WELLMANIFEST_BASE_SHA", "").strip()
    if explicit and _git(root, "cat-file", "-e", f"{explicit}^{{commit}}") is not None:
        return explicit

    github_event_base = _github_event_base(root)
    if github_event_base:
        return github_event_base

    branches = _target_branches()
    merge_base = _upstream_merge_base(root, branches)
    if merge_base:
        return merge_base
    if _fetch_ci_target_branches(root, branches):
        merge_base = _upstream_merge_base(root, branches)
        if merge_base:
            return merge_base

    raise GovernanceGateError(
        "GOV-PACKAGING-003: cannot resolve Git base; "
        "set WELLMANIFEST_BASE_SHA or fetch the target branch"
    )


def _changed_paths(root: Path, base: str) -> list[str]:
    paths: set[str] = set()
    commands = (
        ("diff", "--name-only", base, "HEAD"),
        ("diff", "--name-only"),
        ("diff", "--cached", "--name-only"),
        ("ls-files", "--others", "--exclude-standard"),
    )
    for command in commands:
        output = _git(root, *command)
        if output:
            paths.update(line for line in output.splitlines() if line)
    return sorted(paths)


def _run_governance_gate(session: object) -> None:
    """Run repository governance once before pytest executes product tests."""
    config = getattr(session, "config", None)
    options = getattr(config, "option", None)
    if bool(getattr(options, "collectonly", False)):
        return
    rootpath = getattr(config, "rootpath", Path.cwd())
    root = Path(str(rootpath)).resolve()
    gate_sh = root / "project" / "governance-check.sh"
    gate_bat = root / "project" / "governance-check.bat"
    if not gate_sh.is_file() and not (sys.platform.startswith("win") and gate_bat.is_file()):
        raise GovernanceGateError(
            "GOV-PACKAGING-003: managed governance gate for this platform is missing"
        )
    if os.environ.get("WELLMANIFEST_GOVERNANCE_ACTIVE") == "1":
        raise GovernanceGateError("GOV-PACKAGING-003: recursive gate invocation")

    _activate_managed_hook(root)
    base = _resolve_base(root)
    if sys.platform.startswith("win"):
        if gate_bat.is_file():
            command = [os.environ.get("COMSPEC", "cmd.exe"), "/c", str(gate_bat), "--base", base]
        else:
            command = ["bash", str(gate_sh), "--base", base]
    else:
        command = [str(gate_sh), "--base", base]
    for path in _changed_paths(root, base):
        command.extend(("--changed-file", path))

    environment = dict(os.environ)
    environment["WELLMANIFEST_GOVERNANCE_ACTIVE"] = "1"
    result = subprocess.run(
        command,
        cwd=root,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.stdout:
        sys.stdout.write(result.stdout)
    if result.stderr:
        sys.stderr.write(result.stderr)
    if result.returncode:
        raise GovernanceGateError(
            f"GOV-PACKAGING-003: governance gate failed with exit code {result.returncode}"
        )


def pytest_sessionstart(session: object) -> None:
    """Run the gate and report a rejection as a structured pytest exit."""
    try:
        _run_governance_gate(session)
    except GovernanceGateError as error:
        import pytest

        pytest.exit(str(error), returncode=pytest.ExitCode.TESTS_FAILED)
