"""Push workflow stages - remote push."""

import sys
import os
import re
import subprocess
from typing import Optional

import click

from goal.git_ops import (
    run_git,
    ensure_remote,
    run_git_with_status,
    _echo_cmd,
    HAS_CLICKMD,
)
from goal.cli import confirm
from goal.recovery import RecoveryManager

# Import clickmd if available
if HAS_CLICKMD:
    from clickmd import echo_md


def _print_push_header(branch: str, yes: bool, remote: str = "origin") -> None:
    from goal.io.stdio import echo_auto, echo_via_markdown, use_markdown_stdio

    if not yes:
        if use_markdown_stdio():
            echo_via_markdown("\n### 📤 Pushing to Remote Repository")
            echo_via_markdown(f"**Branch:** `{branch}`")
            echo_via_markdown(f"**Remote:** `{remote}`")
        elif HAS_CLICKMD:
            echo_md("\n### 📤 Pushing to Remote Repository")
            echo_md(f"**Branch:** `{branch}`")
            echo_md(f"**Remote:** `{remote}`")
        else:
            click.echo(
                click.style("\n📤 Pushing to Remote Repository", fg="blue", bold=True)
            )
            click.echo(f"Branch: {branch}")
            click.echo(f"Remote: {remote}")
    else:
        echo_auto("Pushing to remote (--all mode)")


def _remote_tag_commit(remote: str, tag_name: str) -> str | None:
    """Commit the tag names on *remote* (peeled), or None when absent/unknown."""
    result = run_git(
        "ls-remote", remote, f"refs/tags/{tag_name}", f"refs/tags/{tag_name}^{{}}"
    )
    if result.returncode != 0 or not isinstance(result.stdout, str):
        return None
    refs = dict(
        reversed(line.split("\t", 1)) for line in result.stdout.splitlines() if "\t" in line
    )
    return refs.get(f"refs/tags/{tag_name}^{{}}") or refs.get(f"refs/tags/{tag_name}")


def _push_tag_if_needed(
    tag_name: Optional[str], no_tag: bool, remote: str = "origin"
) -> bool:
    """Push the release tag; False when the remote tag names another commit."""
    if not tag_name or no_tag:
        return True
    _echo_cmd(["git", "push", remote, tag_name])
    result = run_git("push", remote, tag_name, capture=False)
    if result.returncode != 0:
        local = run_git("rev-parse", f"refs/tags/{tag_name}^{{commit}}")
        local_sha = local.stdout.strip() if local.returncode == 0 else ""
        remote_sha = _remote_tag_commit(remote, tag_name)
        if local_sha and remote_sha and remote_sha != local_sha:
            click.echo(
                click.style(
                    f"✗ Tag {tag_name} on {remote} points at {remote_sha[:12]}, "
                    f"but the release commit is {local_sha[:12]}. "
                    "Something created the remote tag before the release commit was "
                    "pushed (for example a GitHub release). Check that nothing "
                    "depends on the remote tag, then move it: "
                    f"`git push {remote} :refs/tags/{tag_name} && git push {remote} {tag_name}`",
                    fg="red",
                )
            )
            return False
        click.echo(click.style(f"⚠  Could not push tag {tag_name}.", fg="yellow"))
        return True
    try:
        from goal.publish.github_fallback import publish_draft_release

        publish_draft_release(tag_name, remote)
    except (ImportError, OSError, subprocess.SubprocessError) as exc:
        # The tag is pushed; a draft can still be published later.
        click.echo(click.style(f"⚠  Draft release check skipped: {exc}", fg="yellow"))
    return True


def _handle_push_failure(result, branch: str, yes: bool, remote: str) -> bool:
    click.echo(click.style(f"✗ Push failed (exit {result.returncode}).", fg="red"))

    if not yes and result.stderr:
        if _offer_recovery(result.stderr):
            click.echo(click.style("\nRetrying push after recovery...", fg="cyan"))
            retry = run_git("push", remote, branch, capture=False)
            if retry.returncode == 0:
                click.echo(click.style("✓ Push successful after recovery!", fg="green"))
                return True
            click.echo(click.style("✗ Push still failed after recovery.", fg="red"))
            sys.exit(1)

        click.echo(
            click.style(
                "Push failed. Run 'goal recover' to attempt automatic recovery.",
                fg="yellow",
            )
        )
        sys.exit(1)

    click.echo(
        click.style(
            "Push failed. Run 'goal recover' to attempt automatic recovery.",
            fg="yellow",
        )
    )
    return False


def _is_rejected_push(stderr: str) -> bool:
    """True when a push was rejected because the remote moved (non-fast-forward)."""
    text = (stderr or "").lower()
    return any(
        marker in text
        for marker in (
            "rejected",
            "non-fast-forward",
            "fetch first",
            "updates were rejected",
            "tip of your current branch is behind",
        )
    )


def _pull_rebase_and_retry(branch: str, remote: str = "origin"):
    """Rebase onto the moved remote and retry the push once.

    Returns the retry CompletedProcess, or None if the rebase pull itself failed
    (e.g. conflicts) so the caller can fall through to normal failure handling.
    """
    click.echo(
        click.style(
            "  ↻ Remote moved — pulling with --rebase and retrying push...",
            fg="cyan",
        )
    )
    pull = run_git("pull", "--rebase", remote, branch, capture=True)
    if pull.returncode != 0:
        # Abort a half-applied rebase so the tree isn't left mid-rebase.
        run_git("rebase", "--abort", capture=True)
        click.echo(
            click.style(
                "  ✗ Rebase pull failed (conflicts?) — leaving push to recovery.",
                fg="yellow",
            )
        )
        return None
    return run_git_with_status(
        "push", remote, branch, capture=True, show_output=False
    )


def push_to_remote(
    branch: str,
    tag_name: Optional[str],
    no_tag: bool,
    yes: bool,
    remote: str = "origin",
) -> bool:
    """Push commits and tags to remote."""
    has_remote = ensure_remote(auto=yes)
    if not has_remote:
        click.echo(
            click.style(
                "  ℹ  No remote configured — commit saved locally.", fg="yellow"
            )
        )
        return False

    if not yes:
        if not confirm("Push to remote?"):
            click.echo(click.style("  Skipping push (user chose N).", fg="yellow"))
            return False

    try:
        _print_push_header(branch, yes, remote)
        result = run_git_with_status(
            "push", remote, branch, capture=True, show_output=False
        )

        # Non-interactive (sweep/--all): if the remote moved under us, rebase and
        # retry once instead of failing the whole project.
        if result.returncode != 0 and yes and _is_rejected_push(result.stderr or ""):
            retry = _pull_rebase_and_retry(branch, remote)
            if retry is not None:
                result = retry

        if result.returncode != 0:
            return _handle_push_failure(result, branch, yes, remote)

        if not _push_tag_if_needed(tag_name, no_tag, remote):
            click.echo(
                click.style(
                    f"✗ Branch {branch} was pushed, but release tag {tag_name} is wrong on {remote}.",
                    fg="red",
                )
            )
            return False
        click.echo(
            click.style(f"\n✓ Successfully pushed to {branch}", fg="green", bold=True)
        )
        return True
    except Exception as e:
        click.echo(click.style(f"✗ Push error: {e}", fg="red"))
        if not yes:
            sys.exit(1)
        return False


def _offer_recovery(error_output: str) -> bool:
    """Offer to run recovery if push fails."""
    click.echo(click.style("\n🚨 Push failed with error:", fg="red"))
    click.echo(error_output)

    # Check for large file error first
    if _is_large_file_error(error_output):
        return _handle_large_file_error(error_output)

    # For other errors, show diff and offer options
    _show_diff_info()
    return _show_recovery_menu(error_output)


def _is_large_file_error(error_output: str) -> bool:
    """Check if error is related to large files."""
    large_file_patterns = [
        r"GH001: Large files detected",
        r"pre-receive hook declined",
        r"exceeds GitHub\'s file size limit",
        r"file larger than 100 MB",
    ]

    return any(
        re.search(pattern, error_output, re.IGNORECASE)
        for pattern in large_file_patterns
    )


def _handle_large_file_error(error_output: str) -> bool:
    """Handle large file recovery scenarios."""
    click.echo(click.style("\n📦 Large file error detected!", fg="yellow", bold=True))
    click.echo(click.style("\nThe following files are too large for GitHub:", fg="red"))

    try:
        from goal.recovery.strategies import LargeFileStrategy

        strategy = LargeFileStrategy(os.getcwd())
        file_paths = strategy._extract_file_paths(error_output)

        if file_paths:
            for path in file_paths[:10]:  # Show max 10 files
                click.echo(f"  • {path}")
            if len(file_paths) > 10:
                click.echo(f"  ... and {len(file_paths) - 10} more files")

        # Check if files are in history
        if strategy._files_in_history(file_paths):
            return _handle_large_files_in_history(error_output)
        else:
            return _handle_large_files_staged(error_output)

    except Exception as e:
        click.echo(click.style(f"\n⚠️ Could not analyze error: {e}", fg="yellow"))
        return False


def _handle_large_files_in_history(error_output: str) -> bool:
    """Handle large files that are already in git history."""
    click.echo(
        click.style(
            "\n⚠️  These files are already committed in git history!",
            fg="red",
            bold=True,
        )
    )
    click.echo(click.style("\nTo fix this, we need to:", fg="yellow"))
    click.echo("1. Create a backup branch")
    click.echo("2. Remove large files from git history using filter-repo")
    click.echo("3. Force push to update remote")
    click.echo(click.style("\n⚠️  This will REWRITE GIT HISTORY:", fg="red"))
    click.echo("  • Commits will be rewritten")
    click.echo("  • Team members must re-clone or rebase")
    click.echo(click.style("\nYour local files will NOT be deleted.", fg="green"))

    if click.confirm(
        click.style("\nProceed with automatic recovery?", fg="yellow", bold=True)
    ):
        return _execute_recovery(error_output)
    else:
        click.echo(
            click.style(
                "\nRecovery cancelled. Large files remain in history.", fg="yellow"
            )
        )
        return False


def _handle_large_files_staged(error_output: str) -> bool:
    """Handle large files that are staged but not committed."""
    click.echo(
        click.style(
            "\n✓ Files are not committed yet - just need to be unstaged.", fg="green"
        )
    )
    if click.confirm(click.style("\nProceed with automatic recovery?", fg="yellow")):
        return _execute_recovery(error_output)
    else:
        return False


def _execute_recovery(error_output: str) -> bool:
    """Execute the recovery process."""
    try:
        repo_path = os.getcwd()
        manager = RecoveryManager(repo_path)

        click.echo(
            click.style("\n🔧 Starting automatic recovery...", fg="blue", bold=True)
        )
        success = manager.recover_from_push_failure(error_output)

        if success:
            click.echo(click.style("\n✅ Recovery completed!", fg="green"))
            return True
        else:
            click.echo(click.style("\n❌ Recovery failed.", fg="red"))
            return False
    except Exception as e:
        click.echo(click.style(f"\n❌ Recovery failed: {e}", fg="red"))
        return False


def _show_diff_info() -> None:
    """Show differences between local and remote."""
    click.echo(click.style("\n📋 Conflict Resolution Options:", fg="blue", bold=True))

    try:
        click.echo(
            click.style(
                "\n🔍 Checking differences between local and remote...", fg="cyan"
            )
        )

        # Get local commit count ahead/behind
        result = subprocess.run(
            ["git", "rev-list", "--left-right", "--count", "HEAD...origin/main"],
            capture_output=True,
            text=True,
            cwd=os.getcwd(),
        )
        if result.returncode == 0:
            ahead_behind = result.stdout.strip().split()
            if len(ahead_behind) == 2:
                ahead, behind = int(ahead_behind[0]), int(ahead_behind[1])
                click.echo("\n  Local branch is:")
                if ahead > 0:
                    click.echo(
                        f"    • {ahead} commit(s) ahead of remote (local changes to push)"
                    )
                if behind > 0:
                    click.echo(
                        f"    • {behind} commit(s) behind remote (remote changes not in local)"
                    )
                if ahead == 0 and behind == 0:
                    click.echo("    • Same commit count, but histories diverged")

        # Show recent local commits
        click.echo(click.style("\n📤 Your local commits (not on remote):", fg="yellow"))
        result = subprocess.run(
            ["git", "log", "--oneline", "--decorate", "origin/main..HEAD", "-5"],
            capture_output=True,
            text=True,
            cwd=os.getcwd(),
        )
        if result.returncode == 0 and result.stdout.strip():
            for line in result.stdout.strip().split("\n")[:5]:
                click.echo(f"  • {line}")
        else:
            click.echo("  (none visible)")

    except Exception as e:
        click.echo(click.style(f"  Could not get diff info: {e}", fg="yellow"))


def _show_recovery_menu(error_output: str) -> bool:
    """Show interactive recovery menu and handle choice."""
    click.echo(click.style("\n💡 What would you like to do?", fg="blue", bold=True))
    click.echo("\n  [1] 🚀 Force push (overwrite remote with local changes)")
    click.echo("       ⚠️  Warning: This will replace remote history!")
    click.echo("       Use when: You've rewritten history (e.g., removed large files)")

    click.echo("\n  [2] 📥 Pull and merge (integrate remote changes)")
    click.echo("       This will fetch remote and merge changes into your branch")
    click.echo("       Use when: Remote has changes you want to keep")

    click.echo("\n  [3] 👀 View detailed diff (see exactly what's different)")
    click.echo("       Show full commit log comparison")

    click.echo("\n  [4] 🔄 Automatic recovery (let Goal try to fix it)")
    click.echo("       Attempt smart conflict resolution")

    click.echo("\n  [5] ❌ Cancel (exit and handle manually)")
    click.echo("       You can fix the issue manually and retry later")

    choice = click.prompt(
        click.style("\nEnter your choice", fg="yellow", bold=True),
        type=click.Choice(["1", "2", "3", "4", "5"]),
        default="5",
    )

    return _handle_recovery_choice(choice, error_output)


def _handle_recovery_choice(choice: str, error_output: str) -> bool:
    """Handle the user's recovery choice."""
    if choice == "1":
        return _handle_force_push()
    elif choice == "2":
        return _handle_pull_merge()
    elif choice == "3":
        return _handle_view_diff()
    elif choice == "4":
        return _handle_automatic_recovery(error_output)
    else:  # choice == '5' or default
        click.echo(click.style("\n❌ Cancelled. No changes made.", fg="yellow"))
        click.echo(click.style("You can run 'goal push' again when ready.", fg="cyan"))
        return False


def _handle_force_push() -> bool:
    """Handle force push option."""
    click.echo(click.style("\n🚀 Attempting force push...", fg="blue", bold=True))
    click.echo(click.style("⚠️  This will overwrite remote history!", fg="red"))
    if click.confirm(click.style("Are you sure?", fg="red", bold=True)):
        try:
            # Get current branch
            branch_result = subprocess.run(
                ["git", "branch", "--show-current"],
                capture_output=True,
                text=True,
                cwd=os.getcwd(),
                check=True,
            )
            current_branch = branch_result.stdout.strip()

            result = subprocess.run(
                ["git", "push", "--force", "origin", current_branch],
                capture_output=True,
                text=True,
                cwd=os.getcwd(),
            )
            if result.returncode == 0:
                click.echo(
                    click.style("✅ Force push successful!", fg="green", bold=True)
                )
                return True
            else:
                click.echo(
                    click.style(f"❌ Force push failed: {result.stderr}", fg="red")
                )
                return False
        except Exception as e:
            click.echo(click.style(f"❌ Force push error: {e}", fg="red"))
            return False
    else:
        click.echo(click.style("Force push cancelled.", fg="yellow"))
        return False


def _handle_pull_merge() -> bool:
    """Handle pull and merge option."""
    click.echo(click.style("\n📥 Pulling remote changes...", fg="blue", bold=True))
    try:
        result = subprocess.run(
            ["git", "pull", "origin", "main"],
            capture_output=True,
            text=True,
            cwd=os.getcwd(),
        )
        if result.returncode == 0:
            click.echo(
                click.style("✅ Pull successful! Remote changes merged.", fg="green")
            )
            click.echo(
                click.style(
                    "\nYou can now retry 'goal push' to push your changes.", fg="cyan"
                )
            )
            return False  # Don't auto-retry, let user decide
        else:
            click.echo(click.style(f"❌ Pull failed: {result.stderr}", fg="red"))
            return False
    except Exception as e:
        click.echo(click.style(f"❌ Pull error: {e}", fg="red"))
        return False


def _handle_view_diff() -> bool:
    """Handle view detailed diff option."""
    click.echo(click.style("\n👀 Detailed diff:", fg="blue", bold=True))
    try:
        # Show full log comparison
        result = subprocess.run(
            ["git", "log", "--oneline", "--left-right", "HEAD...origin/main"],
            capture_output=True,
            text=True,
            cwd=os.getcwd(),
        )
        if result.returncode == 0 and result.stdout.strip():
            click.echo(click.style("\nCommits comparison (local | remote):", fg="cyan"))
            click.echo(result.stdout)

        # Show what files differ
        result = subprocess.run(
            ["git", "diff", "--stat", "HEAD", "origin/main"],
            capture_output=True,
            text=True,
            cwd=os.getcwd(),
        )
        if result.returncode == 0 and result.stdout.strip():
            click.echo(click.style("\nFiles that differ:", fg="cyan"))
            click.echo(result.stdout)

        click.echo(
            click.style("\n💡 Run 'goal push' again to choose an action.", fg="yellow")
        )
    except Exception as e:
        click.echo(click.style(f"Could not show diff: {e}", fg="yellow"))
    return False


def _handle_automatic_recovery(error_output: str) -> bool:
    """Handle automatic recovery option."""
    click.echo(
        click.style("\n🔧 Attempting automatic recovery...", fg="blue", bold=True)
    )
    try:
        repo_path = os.getcwd()
        manager = RecoveryManager(repo_path)

        success = manager.recover_from_push_failure(error_output)

        if success:
            click.echo(
                click.style(
                    "\n✅ Recovery completed! You can now push again.", fg="green"
                )
            )
            return True
        else:
            click.echo(click.style("\n❌ Automatic recovery failed.", fg="red"))
            return False
    except ImportError:
        click.echo(click.style("\n⚠️ Recovery module not available.", fg="yellow"))
        return False
    except Exception as e:
        click.echo(click.style(f"\n❌ Recovery failed: {e}", fg="red"))
        return False
