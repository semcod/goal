"""Push workflow stages - publishing."""

import click

from goal.cli.publish import build_project, publish_project
from goal.cli import confirm
from goal.publish.changes import PublishChangeReport, analyze_publishable_changes
from goal.publish.github_fallback import _publishing_section, reset_fallback_release
from goal.publish.visibility import fallback_visibility
from goal.io.stdio import (
    echo_auto,
    echo_heading,
    echo_info,
    echo_status_error,
    echo_status_ok,
    echo_status_warn,
    use_markdown_stdio,
)


def _format_skip_message(report: PublishChangeReport) -> str:
    """Build a transparent skip explanation for the user."""
    if use_markdown_stdio():
        lines = [
            "No package source changes detected — publish skipped.",
            f"**Registry types checked:** {', '.join(report.project_types) or '(none)'}",
        ]
        if report.non_publishable_files:
            preview = report.non_publishable_files[:8]
            suffix = (
                f" (+{len(report.non_publishable_files) - len(preview)} more)"
                if len(report.non_publishable_files) > len(preview)
                else ""
            )
            lines.append(
                "**Staged files (metadata/docs/tests only):** "
                + ", ".join(f"`{path}`" for path in preview)
                + suffix
            )
        lines.append("**Tip:** use `--force-publish` to publish anyway.")
        return "\n\n".join(lines)

    lines = [
        "  No package source changes detected — publish skipped.",
        f"  Registry types checked: {', '.join(report.project_types) or '(none)'}",
    ]
    if report.non_publishable_files:
        preview = report.non_publishable_files[:8]
        suffix = (
            f" (+{len(report.non_publishable_files) - len(preview)} more)"
            if len(report.non_publishable_files) > len(preview)
            else ""
        )
        lines.append(
            "  Staged files (metadata/docs/tests only): "
            + ", ".join(preview)
            + suffix
        )
    lines.append("  Tip: use --force-publish to publish anyway.")
    return "\n".join(lines)


def _resolve_publish_change_report(
    project_types: list,
    staged_files: list[str] | None,
    force_publish: bool,
) -> tuple[PublishChangeReport | None, bool]:
    """Return (change_report, should_continue_publish) for staged/committed files."""
    if staged_files is None or force_publish:
        return None, True
    change_report = analyze_publishable_changes(staged_files, project_types)
    if change_report.has_changes:
        return change_report, True
    # Staged files miss already-committed source (agent commits, then
    # goal -a runs on a clean tree) — same check as push/core.
    from goal.publish.changes import committed_unreleased_source_files

    pending = committed_unreleased_source_files(project_types)
    if not pending:
        echo_heading("Skipping publish — no package source changes", level=2)
        echo_info(_format_skip_message(change_report))
        return change_report, False
    echo_info(
        f"Publishing committed-but-unreleased source ({len(pending)} file(s) "
        f"since the last release tag)"
    )
    # Rebuild the report as a real release: downstream stages key off
    # skip_reason (the tag stage skipped v0.1.39/v0.1.106/... while the
    # registry got published, leaving release tags behind HEAD).
    return PublishChangeReport(
        has_changes=True,
        project_types=change_report.project_types,
        publishable_files=list(pending),
        non_publishable_files=list(change_report.non_publishable_files),
    ), True


def handle_publish(
    project_types: list,
    new_version: str,
    yes: bool,
    no_publish: bool = False,
    config=None,
    staged_files: list[str] | None = None,
    force_publish: bool = False,
) -> tuple[bool, PublishChangeReport | None]:
    """Run the configured registry stage, independently of Git/GitHub delivery.

    Returns (publish_success, change_report). When publish is skipped because there
    are no package source changes, publish_success is False and the report explains why.
    Explicit registry disabling completes this stage without a registry effect;
    the enclosing workflow still validates its configured Git/GitHub delivery.
    When ``no_publish`` is set (and registry publishing is not disabled), build
    artifacts are still produced locally so manual upload can follow later.
    """
    reset_fallback_release()
    publishing_disabled = _publishing_section(config).get("enabled") is False
    if no_publish and publishing_disabled:
        echo_status_warn("Skipping publish (--no-publish)")
        return False, None

    if publishing_disabled:
        echo_info(
            "Registry publishing disabled in configuration; "
            "configured Git/tag and GitHub Release delivery remains active."
        )
        # Intentional registry disabling completes this stage without a package
        # publication. Git/tag delivery and the GitHub mirror are still gated
        # independently by the enclosing managed workflow.
        return True, None

    change_report, should_continue = _resolve_publish_change_report(
        project_types, staged_files, force_publish,
    )
    if not should_continue:
        return False, change_report

    if no_publish:
        echo_status_warn("Skipping publish (--no-publish); building distribution artifacts only")
        try:
            built = build_project(project_types, new_version, config=config)
            if built:
                echo_status_ok(f"Built distribution artifacts for version {new_version}")
            else:
                echo_status_warn("Artifact build failed (--no-publish)")
        except Exception as e:
            echo_status_warn(f"Artifact build error (--no-publish): {str(e)}. Continuing...")
        return False, change_report

    if not yes:
        if not confirm(f"Publish version {new_version}?"):
            echo_status_warn("Skipping publish (user chose N)")
            return False, change_report
    else:
        if force_publish:
            echo_auto(f"Publishing version `{new_version}` (--force-publish)")
        else:
            echo_auto(f"Publishing version `{new_version}` (--all mode)")
        if change_report and change_report.publishable_files:
            preview = change_report.publishable_files[:8]
            suffix = (
                f" (+{len(change_report.publishable_files) - len(preview)} more)"
                if len(change_report.publishable_files) > len(preview)
                else ""
            )
            files_text = ", ".join(f"`{path}`" for path in preview) + suffix
            if use_markdown_stdio():
                echo_info(f"**Package source changes:** {files_text}")
            else:
                click.echo(
                    click.style(
                        "  Package source changes: " + ", ".join(preview) + suffix,
                        fg="green",
                    )
                )

    try:
        publish_success = publish_project(
            project_types, new_version, yes, config=config
        )
        fallback = fallback_visibility()
        if publish_success and fallback:
            echo_status_warn(f"Not published to the registry: {fallback.message}")
        elif publish_success:
            echo_status_ok(f"Published version {new_version}")
        else:
            echo_status_warn(
                "Publish failed. Release tag and remote push will be skipped in auto mode."
            )
        return publish_success, change_report
    except Exception as e:
        echo_status_warn(f"Publish error: {str(e)}. Continuing...")
        return False, change_report
