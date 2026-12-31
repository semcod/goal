#!/usr/bin/env python3
"""Retire one leftover ticket branch after the owner's reviewed discard decision.

The decision is a record in ``.governance/branch-retirements.json`` on a protected target
branch, so it was merged through independent review. This tool cannot create it. It checks the
archive, the reconciliation report and the live state, and deletes the exact ref only with
``--execute``. The push still passes the managed pre-push hook.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path


def sibling(name):
    spec = importlib.util.spec_from_file_location("_retire_" + name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


lease_check = sibling("change_lease_check")
reconciliation = sibling("branch_intent_reconciliation")
ENV = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}


class Refused(RuntimeError):
    """The ref stays: a required fact is missing, different or unknown."""


def require(condition, message):
    if not condition:
        raise Refused(message)


def run(*command, env=None, text=True):
    result = subprocess.run([str(part) for part in command], env=env or ENV, capture_output=True, text=text)
    if result.returncode:
        error = result.stderr if text else result.stderr.decode(errors="replace")
        raise Refused(f"{command[0]} failed: {error.strip()[-400:]}")
    return result.stdout.strip() if text else result.stdout


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def open_pull_requests(repository, ref):
    branch = ref.removeprefix("refs/heads/")
    rows = json.loads(run("gh", "api", "--method", "GET", f"repos/{repository}/pulls", "-f", "state=open",
                          "-f", f"head={repository.split('/')[0]}:{branch}", env=dict(os.environ)))
    require(isinstance(rows, list), "open pull requests are unknown")
    return [row["number"] for row in rows]


def check_archive(root, archive, ref, sha, target):
    """Restore the ref from the archive next to the target branch only, then check every object."""
    with tempfile.TemporaryDirectory() as folder:
        run("git", "init", "-q", "--bare", folder)
        run("git", "-C", folder, "fetch", "-q", "--no-tags", root.as_uri(), f"refs/remotes/origin/{target}:refs/heads/target")
        run("git", "-C", folder, "fetch", "-q", "--no-tags", archive, f"{ref}:refs/heads/restored")
        require(run("git", "-C", folder, "rev-parse", "refs/heads/restored") == sha, "the archive restores another commit")
        run("git", "-C", folder, "fsck", "--connectivity-only", "refs/heads/restored")


def check_report(root, args, row, repository, targets):
    require(sha256(args.report) == row["reportSha256"], "the report is not the one that the owner decided on")
    report, observation = reconciliation.read_json(args.report), reconciliation.read_json(args.observation)
    result = reconciliation.reconcile(report, observation, args.evidence_root)
    require(result["status"] == "ready-for-owner-review", "the report has unresolved criteria")
    bound = report["bindings"]
    require((bound["repository"], bound["sourceRef"], bound["sourceHeadSha"]) == (repository, args.ref, args.sha),
            "the report describes another repository, ref or commit")
    target = bound["targetRef"].removeprefix("refs/heads/")
    require(target in targets, "the report uses an undeclared target branch")
    run("git", "-C", root, "merge-base", "--is-ancestor", bound["targetHeadSha"], f"refs/remotes/origin/{target}")
    evidence = Path(args.evidence_root)
    saved = reconciliation.read_json(evidence / (report["preservation"]["sha256"] + ".json"))
    require(saved["facts"]["archiveSha256"] == row["archiveSha256"], "the report names another archive")
    for reference in (item for criterion in report["criteria"] for item in criterion["evidence"]):
        item = reconciliation.read_json(evidence / (reference["sha256"] + ".json"))
        if item["kind"] == "content-equivalence":
            for side, commit in (("source", args.sha), ("target", bound["targetHeadSha"])):
                content = run("git", "-C", root, "show", f"{commit}:{item['facts'][side + 'Path']}", text=False)
                require(hashlib.sha256(content).hexdigest() == item["facts"][side + "Sha256"],
                        f"content evidence differs from the {side} commit")
    return target


def check_live_state(root, args, repository, targets, primary, worktree_id):
    """The facts that can change; repeated immediately before the deletion."""
    for target in targets:
        run("git", "-C", root, "fetch", "-q", "--no-tags", "origin", f"+refs/heads/{target}:refs/remotes/origin/{target}")
    tip = run("git", "-C", root, "ls-remote", "origin", args.ref)
    require(tip.split() == [args.sha, args.ref], "the remote ref moved or does not exist")
    require(f"branch {args.ref}" not in run("git", "-C", root, "worktree", "list", "--porcelain").splitlines(), "a worktree still uses the branch")
    require(not (primary / lease_check.WORKTREES_ROOT / worktree_id).exists(), "the ticket worktree folder still exists")
    numbers = open_pull_requests(repository, args.ref)
    require(not numbers, f"open pull requests use the branch: {numbers}")
    errors = lease_check.check_writer(root, args.ref, lease_check.DELETE_OPERATION, *writer(), sha=args.sha)
    require(not errors, "; ".join(f"{item['code']}: {item['message']}" for item in errors))


def writer():
    names = ("ACTOR", "SESSION"), ("LEASE_REVISION", "FENCING_TOKEN")
    keys = ["NEW_PROJECT_WRITER_" + name for name in names[0]] + ["NEW_PROJECT_" + name for name in names[1]]
    require(all(os.environ.get(key) for key in keys), "set " + ", ".join(keys) + " for the pre-push check")
    return [os.environ[key] for key in keys]


def retire(args):
    root = Path(args.root).resolve(strict=True)
    match = lease_check.TICKET_REF.fullmatch(args.ref)
    require(match and lease_check.GIT_SHA_RE.fullmatch(args.sha), "an exact ticket ref and commit are required")
    primary = Path(run("git", "-C", root, "worktree", "list", "--porcelain").splitlines()[0].removeprefix("worktree "))
    worktree_id = f"ticket-{match[1]}--{args.ref.split(match[1] + '-', 1)[1]}"
    targets = lease_check.declared_target_branches(root)
    repository = lease_check.canonical_owner_repository(run("git", "-C", root, "config", "--get", "remote.origin.url"))
    require(repository, "the origin repository is unknown")
    check_live_state(root, args, repository, targets, primary, worktree_id)
    row = lease_check.reviewed_retirement(lambda *a: subprocess.run(["git", "-C", str(root), *a], env=ENV, check=True,
                                          capture_output=True, text=True).stdout.strip(), args.ref, args.sha, targets)
    require(row, "no merged owner decision covers this exact ref and commit")
    archive = Path(args.archive).resolve(strict=True)
    require(sha256(archive) == row["archiveSha256"], "the archive is not the one in the decision")
    check_archive(root, archive, args.ref, args.sha, check_report(root, args, row, repository, targets))
    receipt = {"schema": "new-project.branch-retirement-receipt/v1", "status": "ready", "repository": repository,
               "ref": args.ref, "sha": args.sha, "decision": row["decision"], "archiveSha256": row["archiveSha256"],
               "reportSha256": row["reportSha256"], "checkedAt": datetime.now(timezone.utc).isoformat()}
    if not args.execute:
        return receipt
    require(args.receipt, "--execute needs --receipt")
    with open(args.receipt, "x", encoding="utf-8") as stream:  # exists before the effect, so a crash leaves a trace
        def save(status):
            receipt["status"] = status
            stream.seek(0)
            stream.truncate()
            stream.write(json.dumps(receipt, indent=2) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        save("started")
        try:
            check_live_state(root, args, repository, targets, primary, worktree_id)
            run("git", "-C", root, "push", f"--force-with-lease={args.ref}:{args.sha}", "origin", f":{args.ref}")
        except Refused:
            save("refused")
            raise
        gone = run("git", "-C", root, "ls-remote", "origin", args.ref) == ""
        save("retired" if gone else "unknown")
        require(gone, "the ref is still visible after the deletion")
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("root", "ref", "sha", "archive", "report", "observation", "evidence-root"):
        parser.add_argument("--" + name, required=True)
    parser.add_argument("--receipt", help="new file for the result; required with --execute")
    parser.add_argument("--execute", action="store_true", help="delete the ref; the default only checks")
    try:
        print(json.dumps(retire(parser.parse_args(argv)), sort_keys=True))
        return 0
    except (Refused, reconciliation.Invalid, OSError, ValueError, KeyError, TypeError) as exc:
        print(json.dumps({"status": "refused", "code": "GOV-CHANGE-LEASE-004", "message": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
