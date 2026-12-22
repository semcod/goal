"""Regression coverage for ticket-024 delivery integrity boundaries."""

import importlib
import json
import shutil
import subprocess
import os
from contextlib import ExitStack, nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

import click
import pytest

from goal.governance import delivery
from goal.push import core


def test_legacy_push_import_does_not_replace_canonical_cli_command() -> None:
    """Importing the compatibility module must not replace the governed CLI."""
    from goal.cli import main

    canonical = main.commands["push"]
    legacy = importlib.import_module("goal.push.commands")
    importlib.reload(legacy)

    assert main.commands["push"] is canonical


def test_self_update_ignores_non_string_version_provider_result() -> None:
    """Only a concrete version string may authorize a self-update attempt."""
    from goal.cli import _maybe_self_update

    with patch("goal.cli._auto_update_goal") as auto_update:
        _maybe_self_update(object(), yes=True)  # type: ignore[arg-type]

    auto_update.assert_not_called()


def test_cost_badge_skip_applies_to_commit_phase(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The documented skip switch must cover both bootstrap and commit refresh."""
    from goal.push.core import _handle_commit_phase

    monkeypatch.setenv("GOAL_SKIP_COSTS_BADGE", "1")
    ctx_obj = {
        "yes": True,
        "markdown": False,
        "config": None,
        "user_config": {},
    }
    with (
        patch("goal.push.core.handle_version_sync"),
        patch("goal.push.core.handle_changelog"),
        patch("goal.push.core._update_cost_badges") as update_badges,
        patch("goal.push.core.run_git_local") as run_git_local,
        patch("goal.push.core.handle_single_commit") as single_commit,
    ):
        _handle_commit_phase(
            ctx_obj=ctx_obj,
            split=False,
            message=None,
            commit_title="fix: preserve metadata boundary",
            commit_body=None,
            commit_msg="fix: preserve metadata boundary",
            files=["goal/push/core.py"],
            ticket=None,
            new_version="1.2.4",
            current_version="1.2.3",
            no_version_sync=False,
            no_changelog=False,
        )

    update_badges.assert_not_called()
    run_git_local.assert_not_called()
    single_commit.assert_called_once()


def test_pull_request_context_suppresses_cost_badge_at_commit() -> None:
    """Governed PR delivery must not append an unrelated README badge change."""
    from goal.push.core import _handle_commit_phase

    ctx_obj = {
        "yes": True,
        "markdown": False,
        "config": None,
        "user_config": {},
        "_suppress_goal_owned_cost_badge": True,
    }
    with (
        patch("goal.push.core.handle_version_sync"),
        patch("goal.push.core.handle_changelog"),
        patch("goal.push.core._update_cost_badges") as update_badges,
        patch("goal.push.core.run_git_local") as run_git_local,
        patch("goal.push.core.handle_single_commit") as single_commit,
    ):
        _handle_commit_phase(
            ctx_obj=ctx_obj,
            split=False,
            message=None,
            commit_title="fix: preserve PR scope",
            commit_body=None,
            commit_msg="fix: preserve PR scope",
            files=["goal/push/core.py"],
            ticket="ticket-055",
            new_version="2.1.298",
            current_version="2.1.298",
            no_version_sync=False,
            no_changelog=False,
        )

    update_badges.assert_not_called()
    run_git_local.assert_not_called()
    single_commit.assert_called_once()


def test_failed_release_commit_is_reported_to_caller() -> None:
    """A failed commit must be observable before publish/tag stages run."""
    from goal.push.core import _handle_commit_phase

    ctx_obj = {
        "yes": True,
        "markdown": False,
        "config": None,
        "user_config": {},
    }
    with (
        patch("goal.push.core.handle_version_sync"),
        patch("goal.push.core.handle_changelog"),
        patch("goal.push.core._update_cost_badges", return_value=False),
        patch("goal.push.core.handle_single_commit", return_value=False),
    ):
        succeeded = _handle_commit_phase(
            ctx_obj=ctx_obj,
            split=False,
            message=None,
            commit_title="fix: abort failed release commit",
            commit_body=None,
            commit_msg="fix: abort failed release commit",
            files=["goal/push/core.py"],
            ticket=None,
            new_version="1.2.4",
            current_version="1.2.3",
            no_version_sync=False,
            no_changelog=False,
        )

    assert succeeded is False


def test_pull_request_bootstrap_uses_private_badge_control(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """PR bootstrap suppresses Goal's badge while restoring the environment."""
    from goal.push.core import _bootstrap_projects_for_delivery

    observed: list[str | None] = []
    monkeypatch.delenv("GOAL_SKIP_COSTS_BADGE", raising=False)

    def observe_bootstrap(*_args: object, **_kwargs: object) -> None:
        observed.append(os.getenv("GOAL_SKIP_COSTS_BADGE"))

    with patch("goal.push.core._bootstrap_projects", side_effect=observe_bootstrap):
        _bootstrap_projects_for_delivery(["python"], False, True, "pull-request")

    assert observed == ["1"]
    assert os.getenv("GOAL_SKIP_COSTS_BADGE") is None


def test_goal_cost_badge_control_does_not_leak_into_project_tests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Goal-only control variables must not alter the project's own test suite."""
    from goal.push.core import _run_test_stage_or_exit

    monkeypatch.setenv("GOAL_SKIP_COSTS_BADGE", "1")
    observed: list[str | None] = []

    def run_test_stage(*_args: object, **_kwargs: object) -> tuple[str, int]:
        observed.append(os.getenv("GOAL_SKIP_COSTS_BADGE"))
        return "Tests passed", 0

    with patch("goal.push.core.run_test_stage", side_effect=run_test_stage):
        result = _run_test_stage_or_exit(
            project_types=["python"],
            ctx_obj={"yes": True},
            markdown=False,
            files=["goal/push/core.py"],
            stats={},
            current_version="1.2.3",
            new_version="1.2.3",
            commit_msg="fix: isolate Goal controls",
            commit_body=None,
        )

    assert result == ("Tests passed", 0)
    assert observed == [None]
    assert os.environ["GOAL_SKIP_COSTS_BADGE"] == "1"


@pytest.mark.parametrize("existing_config", [False, True])
def test_dry_run_context_does_not_create_or_rewrite_goal_yaml(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, existing_config: bool
) -> None:
    """Global dry-run configuration loading must be observably read-only."""
    from goal.cli import _configure_main_context

    monkeypatch.chdir(tmp_path)
    (tmp_path / "VERSION").write_text("1.2.3\n", encoding="utf-8")
    config_path = tmp_path / "goal.yaml"
    if existing_config:
        config_path.write_text(
            """
version: '1.0'
project:
  name: stale-name
  type: []
versioning:
  strategy: semver
  files: []
git:
  commit:
    strategy: conventional
advanced:
  auto_update_config: true
""".lstrip(),
            encoding="utf-8",
        )
    before = config_path.read_bytes() if config_path.exists() else None
    ctx = click.Context(click.Command("goal"), obj={})

    with patch("goal.cli.get_user_config", return_value={}):
        _configure_main_context(
            ctx,
            "patch",
            None,
            False,
            True,
            False,
            False,
            False,
            False,
            False,
            False,
            False,
            True,
            None,
            None,
            "direct-main",
        )

    after = config_path.read_bytes() if config_path.exists() else None
    assert after == before


@pytest.mark.parametrize("existing_config", [False, True])
def test_subcommand_help_does_not_create_or_rewrite_goal_yaml(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, existing_config: bool
) -> None:
    """Rendering push help must not initialize mutable project state."""
    from click.testing import CliRunner

    from goal.cli import main

    monkeypatch.chdir(tmp_path)
    config_path = tmp_path / "goal.yaml"
    if existing_config:
        config_path.write_text(
            "advanced:\n  auto_update_config: true\nproject:\n  name: retained\n",
            encoding="utf-8",
        )
    before = config_path.read_bytes() if config_path.exists() else None

    result = CliRunner().invoke(main, ["push", "--help"])

    assert result.exit_code == 0, result.output
    after = config_path.read_bytes() if config_path.exists() else None
    assert after == before


def test_non_governed_push_failure_aborts_before_success_summary() -> None:
    """The legacy delivery path must propagate an unsuccessful remote push."""
    from goal.push.core import execute_push_workflow

    ctx_obj = {
        "yes": True,
        "markdown": False,
        "config": {},
        "user_config": {},
    }
    with (
        patch("goal.governance.delivery.validate_legacy_governance"),
        patch("goal.push.core.check_pyproject_toml", return_value=None),
        patch("goal.push.core._initialize_context"),
        patch("goal.push.core._detect_project_types", return_value=["python"]),
        patch("goal.push.core._bootstrap_projects"),
        patch("goal.push.core.run_git"),
        patch("goal.push.core.get_staged_files", return_value=["goal/feature.py"]),
        patch("goal.push.core._validate_staged_files"),
        patch("goal.push.core.get_diff_content", return_value="diff"),
        patch(
            "goal.push.core.get_diff_stats",
            return_value={"goal/feature.py": (1, 0)},
        ),
        patch(
            "goal.push.core.get_commit_message",
            return_value=("fix: preserve delivery result", None, {}),
        ),
        patch("goal.push.core.get_version_info", return_value=("1.0.0", "1.0.1")),
        patch("goal.push.core.run_test_stage", return_value=("Tests passed", 0)),
        patch("goal.push.core._handle_commit_phase"),
        patch("goal.push.core.handle_publish", return_value=(True, None)),
        patch("goal.push.core.create_tag", return_value="v1.0.1"),
        patch("goal.git_ops.get_remote_branch", return_value="main"),
        patch("goal.push.core.push_to_remote", return_value=False),
        patch("goal.push.core.handle_todo_stage", return_value=True),
        patch("goal.push.core.output_final_summary") as summary,
        pytest.raises(click.ClickException, match="Git remote push failed"),
    ):
        execute_push_workflow(
            ctx_obj=ctx_obj,
            bump="patch",
            no_tag=False,
            no_changelog=False,
            no_version_sync=False,
            no_publish=False,
            message=None,
            dry_run=False,
            yes=True,
            markdown=False,
            split=False,
            ticket=None,
            abstraction=None,
            todo=False,
        )

    summary.assert_not_called()


def test_clean_force_publish_uses_premerged_version_without_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A clean publish-only release must not stop at the no-files shortcut."""
    from goal.push.core import execute_push_workflow

    ctx_obj = {
        "yes": True,
        "markdown": False,
        "config": {},
        "user_config": {},
        "delivery_mode": "publish-only",
    }
    delivery = type("Delivery", (), {"mode": "publish-only"})()
    decision = type(
        "Decision",
        (),
        {
            "reason": "already-bumped",
            "managed_specs": (
                "VERSION",
                "pyproject.toml:version",
                "goal/__init__.py:__version__",
            ),
            "local_drift": False,
        },
    )()
    bootstrap_controls: list[str | None] = []

    def observe_bootstrap(*_args: object, **_kwargs: object) -> None:
        bootstrap_controls.append(os.getenv("GOAL_SKIP_COSTS_BADGE"))

    monkeypatch.delenv("GOAL_SKIP_COSTS_BADGE", raising=False)

    with (
        patch(
            "goal.governance.delivery.resolve_delivery_policy",
            return_value=delivery,
        ),
        patch("goal.governance.delivery.validate_delivery_ready"),
        patch("goal.governance.delivery.record_delivery_event") as delivery_event,
        patch("goal.push.core.check_pyproject_toml", return_value=None),
        patch("goal.push.core._initialize_context"),
        patch("goal.push.core._detect_project_types", return_value=["python"]),
        patch("goal.push.core._bootstrap_projects", side_effect=observe_bootstrap),
        patch("goal.push.core.run_git"),
        patch("goal.push.core.get_staged_files", return_value=[]),
        patch("goal.push.core.get_working_tree_files", return_value=[]),
        patch("goal.push.core.get_commit_message") as commit_message,
        patch(
            "goal.push.core.get_version_info",
            return_value=("2.1.292", "2.1.293", decision),
        ),
        patch("goal.cli.version_state.format_version_decision", return_value=[]),
        patch("goal.cli.version_state.validate_version_sources") as validate_versions,
        patch("goal.push.core.run_test_stage", return_value=("Tests passed", 0)),
        patch("goal.push.core._handle_commit_phase") as commit_phase,
        patch("goal.push.core.handle_publish", return_value=(True, None)) as publish,
        patch("goal.push.core.create_tag", return_value=None) as create_tag,
        patch("goal.push.core.handle_todo_stage", return_value=True),
    ):
        execute_push_workflow(
            ctx_obj=ctx_obj,
            bump="patch",
            no_tag=False,
            no_changelog=False,
            no_version_sync=False,
            no_publish=False,
            force_publish=True,
            message=None,
            dry_run=False,
            yes=True,
            markdown=False,
            split=False,
            ticket=None,
            abstraction=None,
            todo=False,
        )

    commit_message.assert_not_called()
    commit_phase.assert_not_called()
    validate_versions.assert_called_once_with(decision.managed_specs, "2.1.293")
    publish.assert_called_once()
    assert publish.call_args.kwargs["staged_files"] == []
    assert publish.call_args.kwargs["force_publish"] is True
    create_tag.assert_called_once_with("2.1.293", True)
    assert bootstrap_controls == ["1"]
    assert os.getenv("GOAL_SKIP_COSTS_BADGE") is None
    assert [call.args[1] for call in delivery_event.call_args_list] == [
        "started",
        "published",
    ]


def test_existing_release_tag_must_be_annotated_and_match_head() -> None:
    """A release repair may reuse only the reviewed immutable tag at HEAD."""
    from goal.push.stages.tag import reuse_exact_annotated_tag

    def result(returncode: int = 0, stdout: str = ""):
        return type("Result", (), {"returncode": returncode, "stdout": stdout})()

    with patch(
        "goal.push.stages.tag.run_git",
        side_effect=[
            result(stdout="tag\n"),
            result(stdout="abc\n"),
            result(stdout="abc\n"),
        ],
    ):
        assert reuse_exact_annotated_tag("0.16.0") == "v0.16.0"

    with (
        patch(
            "goal.push.stages.tag.run_git",
            return_value=result(stdout="commit\n"),
        ),
        pytest.raises(click.ClickException, match="is not annotated"),
    ):
        reuse_exact_annotated_tag("0.16.0")

    with (
        patch(
            "goal.push.stages.tag.run_git",
            side_effect=[
                result(stdout="tag\n"),
                result(stdout="old\n"),
                result(stdout="head\n"),
            ],
        ),
        pytest.raises(click.ClickException, match="does not point to current HEAD"),
    ):
        reuse_exact_annotated_tag("0.16.0")


def test_direct_main_retry_recovers_exact_existing_tag() -> None:
    """A clean direct-main retry routes an exact existing tag to Release repair."""
    from goal.push.core import _resolve_release_tag

    delivery = type("Delivery", (), {"mode": "direct-main"})()
    with patch(
        "goal.push.core.reuse_exact_annotated_tag",
        return_value="v0.16.0",
    ) as reuse:
        resolved = _resolve_release_tag(
            "0.16.0",
            None,
            effective_no_tag=False,
            delivery=delivery,
            clean_force_publish=True,
        )

    assert resolved == "v0.16.0"
    reuse.assert_called_once_with("0.16.0")


def test_clean_generic_direct_main_retry_keeps_existing_release_version() -> None:
    """The full retry must repair v0.16.0 instead of proposing v0.16.1."""
    from goal.cli.version_state import VersionDecision, VersionSource
    from goal.push.core import execute_push_workflow

    config = {
        "publishing": {
            "fallback": {
                "github_release": {
                    "enabled": True,
                    "owner": "wellmanifest",
                    "repo": "new-project",
                    "create_on_tag": True,
                }
            }
        }
    }
    delivery = type(
        "Delivery",
        (),
        {"mode": "direct-main", "base_branch": "main", "remote": "origin"},
    )()
    source = VersionSource(
        spec="VERSION",
        path="VERSION",
        selector="",
        value="0.16.0",
        origin="configured",
    )
    decision = VersionDecision(
        current_version="0.16.0",
        target_version="0.16.1",
        reason="normal-bump",
        sources=(source,),
        baseline_version="0.16.0",
        baseline_evidence=("git-tag:v0.16.0",),
        registry_versions=(),
        unavailable_registries=(),
        derived_paths=(),
    )
    ctx_obj = {
        "yes": True,
        "markdown": False,
        "config": config,
        "user_config": {},
        "delivery_mode": "direct-main",
    }

    with ExitStack() as stack:
        stack.enter_context(
            patch(
                "goal.governance.delivery.resolve_delivery_policy",
                return_value=delivery,
            )
        )
        stack.enter_context(patch("goal.governance.delivery.validate_delivery_ready"))
        stack.enter_context(patch("goal.governance.delivery.record_delivery_event"))
        stack.enter_context(
            patch(
                "goal.governance.delivery.authorized_push",
                return_value=nullcontext(),
            )
        )
        stack.enter_context(
            patch("goal.push.core.check_pyproject_toml", return_value=None)
        )
        stack.enter_context(patch("goal.push.core._initialize_context"))
        stack.enter_context(
            patch("goal.push.core._detect_project_types", return_value=[])
        )
        stack.enter_context(patch("goal.push.core._bootstrap_projects"))
        stack.enter_context(
            patch("goal.push.core._require_publish_bootstrap_read_only")
        )
        stack.enter_context(patch("goal.push.core.run_git"))
        stack.enter_context(patch("goal.push.core.get_staged_files", return_value=[]))
        stack.enter_context(patch("goal.push.core.get_diff_content", return_value=""))
        stack.enter_context(patch("goal.push.core.get_diff_stats", return_value={}))
        stack.enter_context(
            patch(
                "goal.push.core.get_version_info",
                return_value=("0.16.0", "0.16.1", decision),
            )
        )
        validate_versions = stack.enter_context(
            patch("goal.cli.version_state.validate_version_sources")
        )
        stack.enter_context(
            patch("goal.push.core.run_test_stage", return_value=("Tests passed", 0))
        )
        stack.enter_context(
            patch("goal.push.core.handle_todo_stage", return_value=True)
        )
        publish = stack.enter_context(
            patch("goal.push.core.handle_publish", return_value=(True, None))
        )
        create_tag = stack.enter_context(
            patch("goal.push.core.create_tag", return_value=None)
        )
        push = stack.enter_context(
            patch("goal.push.core.push_to_remote", return_value=True)
        )
        reuse = stack.enter_context(
            patch(
                "goal.push.core.reuse_exact_annotated_tag",
                return_value="v0.16.0",
            )
        )
        mirror = stack.enter_context(
            patch(
                "goal.publish.github_fallback.try_github_release_on_tag",
                return_value=True,
            )
        )
        stack.enter_context(patch("goal.push.core.output_final_summary"))
        execute_push_workflow(
            ctx_obj=ctx_obj,
            bump="patch",
            no_tag=False,
            no_changelog=False,
            no_version_sync=False,
            no_publish=False,
            force_publish=True,
            message=None,
            dry_run=False,
            yes=True,
            markdown=False,
            split=False,
            ticket=None,
            abstraction=None,
            todo=False,
        )

    assert reuse.call_count == 2
    validate_versions.assert_called_once_with(("VERSION",), "0.16.0")
    publish.assert_called_once()
    assert publish.call_args.args[1] == "0.16.0"
    create_tag.assert_called_once_with("0.16.0", False)
    assert push.call_args.args[1] == "v0.16.0"
    assert mirror.call_args.kwargs["version"] == "0.16.0"
    assert mirror.call_args.kwargs["allow_empty_assets"] is True


@pytest.mark.parametrize(
    ("reason", "project_types", "create_on_tag"),
    [
        ("normal-bump", [], False),
        ("normal-bump", ["python"], True),
        ("already-bumped", [], True),
    ],
)
def test_existing_release_version_recovery_is_narrow(
    reason: str, project_types: list[str], create_on_tag: bool
) -> None:
    """Normal publication and package paths must not enter Release repair."""
    from goal.cli.version_state import VersionDecision
    from goal.push.core import _recover_existing_generic_release_decision

    decision = VersionDecision(
        current_version="0.16.0",
        target_version="0.16.1",
        reason=reason,
        sources=(),
        baseline_version="0.16.0",
        baseline_evidence=("git-tag:v0.16.0",),
        registry_versions=(),
        unavailable_registries=(),
        derived_paths=(),
    )
    delivery = type("Delivery", (), {"mode": "direct-main"})()
    config = {
        "publishing": {
            "fallback": {
                "github_release": {
                    "enabled": True,
                    "owner": "wellmanifest",
                    "repo": "new-project",
                    "create_on_tag": create_on_tag,
                }
            }
        }
    }

    with patch("goal.push.core.reuse_exact_annotated_tag") as reuse:
        resolved, repaired = _recover_existing_generic_release_decision(
            "0.16.0",
            decision,
            clean_force_publish=True,
            delivery=delivery,
            project_types=project_types,
            publish_config=config,
        )

    assert resolved is decision
    assert repaired is False
    reuse.assert_not_called()


def test_governed_generic_release_failure_is_terminal() -> None:
    """Configured direct-main GitHub Release failure must not report success."""
    from goal.push.core import _mirror_github_release

    delivery = type("Delivery", (), {"mode": "direct-main"})()
    release_config = type("ReleaseConfig", (), {"create_on_tag": True})()
    with (
        patch(
            "goal.publish.github_fallback.get_github_release_config",
            return_value=release_config,
        ),
        patch(
            "goal.publish.github_fallback.try_github_release_on_tag",
            return_value=False,
        ) as mirror,
        pytest.raises(click.ClickException, match="GitHub Release creation failed"),
    ):
        _mirror_github_release(
            tag_name="v0.16.0",
            effective_no_tag=False,
            delivery=delivery,
            project_types=[],
            new_version="0.16.0",
            publish_config={},
        )

    assert mirror.call_args.kwargs["allow_empty_assets"] is True
    assert mirror.call_args.kwargs["artifacts"] == []


def test_package_release_does_not_allow_empty_assets() -> None:
    """Package create-on-tag calls retain the artifact requirement."""
    from goal.push.core import _mirror_github_release

    delivery = type("Delivery", (), {"mode": "direct-main"})()
    release_config = type("ReleaseConfig", (), {"create_on_tag": True})()
    with (
        patch(
            "goal.publish.github_fallback.get_github_release_config",
            return_value=release_config,
        ),
        patch(
            "goal.publish.github_fallback.try_github_release_on_tag",
            return_value=True,
        ) as mirror,
    ):
        _mirror_github_release(
            tag_name="v2.1.298",
            effective_no_tag=False,
            delivery=delivery,
            project_types=["python"],
            new_version="2.1.298",
            publish_config={},
        )

    assert mirror.call_args.kwargs["allow_empty_assets"] is False
    assert mirror.call_args.kwargs["artifacts"] is None


def test_generic_release_uses_configured_project_name() -> None:
    """Release metadata must not expose an arbitrary checkout directory name."""
    from goal.push.core import _mirror_github_release

    config = {
        "project": {"name": "new-project"},
        "publishing": {
            "fallback": {
                "github_release": {
                    "enabled": True,
                    "owner": "wellmanifest",
                    "repo": "new-project",
                    "create_on_tag": True,
                }
            }
        },
    }
    delivery = type("Delivery", (), {"mode": "direct-main"})()

    with patch(
        "goal.publish.github_fallback.try_github_release_on_tag",
        return_value=True,
    ) as mirror:
        _mirror_github_release(
            tag_name="v0.16.0",
            effective_no_tag=False,
            delivery=delivery,
            project_types=[],
            new_version="0.16.0",
            publish_config=config,
        )

    assert mirror.call_args.kwargs["package_name"] == "new-project"


def test_publish_only_aborts_when_bootstrap_mutates_source() -> None:
    """Bootstrap mutations must fail before staging, tests, commit or publish."""
    from goal.push.core import execute_push_workflow

    ctx_obj = {
        "yes": True,
        "markdown": False,
        "config": {},
        "user_config": {},
        "delivery_mode": "publish-only",
    }
    delivery = type("Delivery", (), {"mode": "publish-only"})()

    with (
        patch(
            "goal.governance.delivery.resolve_delivery_policy", return_value=delivery
        ),
        patch("goal.governance.delivery.validate_delivery_ready"),
        patch("goal.push.core.check_pyproject_toml", return_value=None),
        patch("goal.push.core._initialize_context"),
        patch("goal.push.core._detect_project_types", return_value=["python"]),
        patch("goal.push.core._bootstrap_projects"),
        patch("goal.push.core.get_staged_files", return_value=[]),
        patch("goal.push.core.get_working_tree_files", return_value=["README.md"]),
        patch("goal.push.core.run_git") as run_git,
        patch("goal.push.core.run_test_stage") as tests,
        patch("goal.push.core._handle_commit_phase") as commit_phase,
        patch("goal.push.core.handle_publish") as publish,
        pytest.raises(click.ClickException, match="bootstrap modified.*README.md"),
    ):
        execute_push_workflow(
            ctx_obj=ctx_obj,
            bump="patch",
            no_tag=False,
            no_changelog=True,
            no_version_sync=False,
            no_publish=False,
            force_publish=True,
            message=None,
            dry_run=False,
            yes=True,
            markdown=False,
            split=False,
            ticket=None,
            abstraction=None,
            todo=False,
        )

    run_git.assert_not_called()
    tests.assert_not_called()
    commit_phase.assert_not_called()
    publish.assert_not_called()


def test_pull_request_revalidates_governance_before_staging() -> None:
    """Bootstrap or TODO drift must be rejected before Goal stages any file."""
    from goal.push.core import execute_push_workflow

    ctx_obj = {
        "yes": True,
        "markdown": False,
        "config": {},
        "user_config": {},
        "delivery_mode": "pull-request",
    }
    policy = type("Delivery", (), {"mode": "pull-request"})()

    with (
        patch(
            "goal.governance.delivery.resolve_delivery_policy",
            return_value=policy,
        ),
        patch(
            "goal.governance.delivery.validate_delivery_ready",
            side_effect=[None, click.ClickException("post-bootstrap governance drift")],
        ) as validate,
        patch(
            "goal.governance.delivery.pending_pull_request_delivery",
            return_value=None,
        ) as classify,
        patch("goal.push.core.check_pyproject_toml", return_value=None),
        patch("goal.push.core._initialize_context"),
        patch("goal.push.core._detect_project_types", return_value=["python"]),
        patch("goal.push.core._bootstrap_projects"),
        patch("goal.push.core.handle_todo_stage", return_value=True),
        patch("goal.push.core.run_git") as run_git,
        pytest.raises(click.ClickException, match="post-bootstrap governance drift"),
    ):
        execute_push_workflow(
            ctx_obj=ctx_obj,
            bump="patch",
            no_tag=False,
            no_changelog=False,
            no_version_sync=False,
            no_publish=False,
            force_publish=False,
            message=None,
            dry_run=False,
            yes=True,
            markdown=False,
            split=False,
            ticket="ticket-055",
            abstraction=None,
            todo=False,
        )

    assert validate.call_count == 2
    classify.assert_called_once_with(policy, ticket="ticket-055")
    run_git.assert_not_called()


def test_pull_request_retry_retests_and_delivers_already_committed_candidate() -> None:
    """Bare goal -a must infer one ticket and resume without bootstrap mutation."""
    from goal.governance.delivery import PendingPullRequestDelivery
    from goal.push.core import execute_push_workflow

    ctx_obj = {
        "yes": True,
        "markdown": False,
        "config": {},
        "user_config": {},
        "delivery_mode": "pull-request",
    }
    policy = type("Delivery", (), {"mode": "pull-request"})()
    candidate = PendingPullRequestDelivery(
        base_sha="a" * 40,
        head_sha="b" * 40,
        title="[ticket-049] fix(delivery): resume committed candidate",
        files=("goal/push/core.py", "tests/test_delivery_integrity.py"),
    )

    with (
        patch(
            "goal.governance.delivery.resolve_delivery_policy",
            return_value=policy,
        ),
        patch(
            "goal.governance.delivery.resolve_pull_request_ticket",
            return_value="ticket-049",
        ) as resolve_ticket,
        patch("goal.governance.delivery.validate_delivery_ready") as validate,
        patch(
            "goal.governance.delivery.pending_pull_request_delivery",
            side_effect=[candidate, candidate],
        ) as classify,
        patch(
            "goal.governance.delivery.deliver_pull_request",
            return_value=("goal/ticket-049", "https://example.test/pr/49"),
        ) as deliver,
        patch("goal.governance.delivery.record_delivery_event") as event,
        patch("goal.push.core.check_pyproject_toml", return_value=None),
        patch("goal.push.core._detect_project_types", return_value=["python"]),
        patch("goal.push.core._bootstrap_projects") as bootstrap,
        patch("goal.push.core.handle_todo_stage", return_value=True) as todo_stage,
        patch("goal.push.core.run_git") as run_git,
        patch("goal.push.core.get_staged_files", return_value=[]) as staged_files,
        patch("goal.cli.version.get_current_version", return_value="2.1.297"),
        patch(
            "goal.push.core.run_test_stage",
            return_value=("Tests passed", 0),
        ) as tests,
        patch("goal.push.core.get_version_info") as versions,
        patch("goal.push.core._handle_commit_phase") as commit_phase,
        patch("goal.push.core.handle_publish") as publish,
        patch("goal.push.core.create_tag") as tag,
    ):
        execute_push_workflow(
            ctx_obj=ctx_obj,
            bump="patch",
            no_tag=False,
            no_changelog=False,
            no_version_sync=False,
            no_publish=False,
            force_publish=False,
            message=None,
            dry_run=False,
            yes=True,
            markdown=False,
            split=False,
            ticket=None,
            abstraction=None,
            todo=False,
        )

    resolve_ticket.assert_called_once_with(policy, None)
    assert classify.call_count == 2
    validate.assert_called_once_with(policy)
    bootstrap.assert_not_called()
    todo_stage.assert_not_called()
    run_git.assert_not_called()
    staged_files.assert_not_called()
    tests.assert_called_once()
    assert tests.call_args.args[4] == list(candidate.files)
    deliver.assert_called_once_with(
        policy,
        ticket="ticket-049",
        title=candidate.title,
    )
    assert [call.args[1] for call in event.call_args_list] == [
        "started",
        "pull-request",
    ]
    versions.assert_not_called()
    commit_phase.assert_not_called()
    publish.assert_not_called()
    tag.assert_not_called()


def test_pull_request_retry_fails_if_candidate_changes_during_tests() -> None:
    """The exact candidate and remote base must survive the test interval."""
    from goal.governance.delivery import PendingPullRequestDelivery
    from goal.push.core import _resume_pending_pull_request

    policy = type("Delivery", (), {"mode": "pull-request"})()
    candidate = PendingPullRequestDelivery(
        base_sha="a" * 40,
        head_sha="b" * 40,
        title="[ticket-049] fix(delivery): resume committed candidate",
        files=("goal/push/core.py",),
    )

    with (
        patch("goal.cli.version.get_current_version", return_value="2.1.297"),
        patch("goal.governance.delivery.record_delivery_event"),
        patch("goal.push.core.run_test_stage", return_value=("Tests passed", 0)),
        patch(
            "goal.governance.delivery.pending_pull_request_delivery",
            return_value=None,
        ),
        patch("goal.governance.delivery.deliver_pull_request") as deliver,
        pytest.raises(click.ClickException, match="changed during test execution"),
    ):
        _resume_pending_pull_request(
            {"yes": True, "markdown": False, "config": {}},
            ["python"],
            False,
            policy,
            "ticket-049",
            candidate,
        )

    deliver.assert_not_called()


def test_uv_sync_preserves_test_extra_when_dev_is_not_declared(tmp_path: Path) -> None:
    """A test-only project must never fall back to a destructive plain sync."""
    from goal.package_managers import get_uv_sync_command

    (tmp_path / "pyproject.toml").write_text(
        """
[project]
name = "demo"
[project.optional-dependencies]
test = ["pytest", "ruff", "mypy"]
""".lstrip(),
        encoding="utf-8",
    )

    assert get_uv_sync_command(tmp_path) == "uv sync --extra test"


def test_python_bootstrap_requests_dev_and_test_dependency_sets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first lockfile sync must preserve both conventional tool-set names."""
    from goal import project_bootstrap

    (tmp_path / ".venv").mkdir()
    requested: list[str] = []
    monkeypatch.setattr(
        project_bootstrap.subprocess,
        "run",
        lambda *args, **kwargs: type("Result", (), {"returncode": 0})(),
    )
    monkeypatch.setattr(project_bootstrap, "_find_python_bin", lambda _path: "python")
    monkeypatch.setattr(project_bootstrap, "_ensure_costs_installed", lambda *_: None)
    monkeypatch.setattr(
        project_bootstrap,
        "_install_python_deps_broker",
        lambda _path, extras: requested.extend(extras) or True,
    )
    monkeypatch.setattr(
        project_bootstrap,
        "_ensure_python_test_dependency",
        lambda *_args, **_kwargs: True,
    )

    assert project_bootstrap._ensure_python_env(
        tmp_path, project_bootstrap.PROJECT_BOOTSTRAP["python"], yes=True
    )
    assert requested == ["dev", "test"]


def repository(tmp_path, *, adopted=True, failure=True):
    root = tmp_path / "repository"
    root.mkdir()
    subprocess.run(["git", "init", "--quiet", str(root)], check=True)
    if adopted:
        for relative in delivery.GOVERNANCE_PACKAGE_FILES.values():
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("{}\n")
        gate = root / "project/governance-check.sh"
        gate.parent.mkdir()
        gate.write_text(
            "#!/bin/sh\n"
            "echo checked > gate-ran\n"
            + (
                'echo "GOV-SCOPE-001: outside ticket scope"\nexit 1\n'
                if failure
                else "exit 0\n"
            )
        )
        gate.chmod(0o755)
        (root / delivery.GOVERNANCE_DIAGNOSTICS).write_text(
            json.dumps(
                {
                    "schema": "new-project.diagnostics/v2",
                    "codes": {
                        "GOV-SCOPE-001": {"remediation": "Create a bounded ticket."}
                    },
                }
            )
        )
    return root


def test_invalid_adoption_stops_push_before_initialization(tmp_path, monkeypatch):
    root = repository(tmp_path)
    monkeypatch.chdir(root)
    (root / "VERSION").write_text("1.0.0\n")

    def unexpected(*args, **kwargs):
        pytest.fail("workflow side effects started before governance passed")

    monkeypatch.setattr(core, "_initialize_context", unexpected)
    monkeypatch.setattr(core, "_bootstrap_projects_for_delivery", unexpected)
    with pytest.raises(click.ClickException, match="GOV-SCOPE-001") as error:
        core.execute_push_workflow(
            ctx_obj={"config": {}, "all_flags": True},
            bump="patch",
            no_tag=False,
            no_changelog=False,
            no_version_sync=False,
            message=None,
            dry_run=False,
            yes=True,
            markdown=False,
            split=False,
            ticket=None,
            abstraction=None,
            todo=False,
        )
    assert "Create a bounded ticket." in str(error.value)
    assert (root / "gate-ran").exists()
    assert (root / "VERSION").read_text() == "1.0.0\n"


def test_valid_adoption_checked_from_subdirectory(tmp_path):
    root = repository(tmp_path, failure=False)
    nested = root / "src"
    nested.mkdir()
    delivery.validate_legacy_governance(cwd=nested)
    assert (root / "gate-ran").exists()


def test_incomplete_adoption_fails_closed(tmp_path):
    root = repository(tmp_path)
    (root / delivery.GOVERNANCE_PACKAGE_FILES["lock"]).unlink()
    with pytest.raises(click.ClickException, match="GOV-MANIFEST-001"):
        delivery.validate_legacy_governance(cwd=root)
    assert not (root / "gate-ran").exists()


@pytest.mark.parametrize("git_repository", [True, False])
def test_unadopted_project_preserves_legacy_flow(tmp_path, monkeypatch, git_repository):
    root = repository(tmp_path, adopted=False) if git_repository else tmp_path

    def unexpected(*args, **kwargs):
        pytest.fail("unadopted project must not run a governance gate")

    monkeypatch.setattr(delivery, "_governance_gate", unexpected)
    delivery.validate_legacy_governance(cwd=root)


def git(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args], text=True).strip()


@pytest.fixture
def activity_repo(tmp_path):
    root = tmp_path / 'repo'
    root.mkdir()
    git(root, 'init', '-q', '-b', 'main')
    git(root, 'config', 'user.email', 'test@example.test')
    git(root, 'config', 'user.name', 'Test')
    managed = root / '.governance'
    managed.mkdir()
    source = Path(__file__).resolve().parents[1] / '.governance'
    for name in ('ticket_activity.py', 'ticket-activity.json'):
        shutil.copyfile(source / name, managed / name)
    for ticket in ('ticket-001', 'ticket-002'):
        directory = root / 'project' / ticket
        directory.mkdir(parents=True)
        (directory / 'README.md').write_text('- **Status**: IN_PROGRESS\n')
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'fixture')
    remote = tmp_path / 'remote.git'
    git(root, 'clone', '-q', '--bare', str(root), str(remote))
    git(root, 'remote', 'add', 'origin', str(remote))
    sha = git(root, 'rev-parse', 'HEAD')
    registry = root / '.git/new-project/terminal-receipts.json'
    registry.parent.mkdir()
    value = {
        'schema': 'new-project.terminal-receipt-registry/v1',
        'repositoryRef': str(remote).removesuffix('.git').lower(),
        'receipts': [
            {'receiptRef': f'receipt:test:{number}', 'ticket': f'ticket-{number:03}',
             'outcome': 'merged', 'headSha': sha, 'terminalSha': sha,
             'targetBranch': 'main', 'occurredAt': '2026-09-05T00:00:00Z'}
            for number in (1, 2)
        ],
    }
    registry.write_text(json.dumps(value))
    return root, registry, value


def policy():
    return delivery.resolve_delivery_policy({}, 'pull-request', all_flags=True)


def test_verified_terminal_receipts_allow_clean_base_noop(activity_repo):
    root, _, _ = activity_repo
    assert delivery.resolve_pull_request_ticket(policy(), None, cwd=root) is None
    assert git(root, 'status', '--porcelain') == ''


def test_one_unfinished_ticket_is_inferred_when_checkout_has_work(activity_repo):
    root, registry, value = activity_repo
    value['receipts'].pop()
    registry.write_text(json.dumps(value))
    (root / 'pending.py').write_text('pending = True\n')
    assert delivery.resolve_pull_request_ticket(policy(), None, cwd=root) == 'ticket-002'


@pytest.mark.parametrize('pending_tickets', [1, 2])
def test_clean_base_preserves_unfinished_foreign_branches(activity_repo, pending_tickets):
    root, registry, value = activity_repo
    value['receipts'] = value['receipts'][:-pending_tickets]
    registry.write_text(json.dumps(value))
    git(root, 'checkout', '-qb', 'ticket/002-pending')
    (root / 'pending.py').write_text('pending = True\n')
    git(root, 'add', 'pending.py')
    git(root, 'commit', '-qm', 'unfinished foreign work')
    foreign_head = git(root, 'rev-parse', 'HEAD')
    git(root, 'checkout', '-q', 'main')
    before = registry.read_bytes()
    head = git(root, 'rev-parse', 'HEAD')
    assert delivery.resolve_pull_request_ticket(policy(), None, cwd=root) is None
    assert registry.read_bytes() == before
    assert git(root, 'rev-parse', 'ticket/002-pending') == foreign_head
    assert git(root, 'rev-parse', 'HEAD') == head
    assert git(root, 'status', '--porcelain') == ''


def test_explicit_ticket_is_preserved_on_clean_base(activity_repo):
    root, _, _ = activity_repo
    assert delivery.resolve_pull_request_ticket(policy(), 'ticket-002', cwd=root) == 'ticket-002'


def test_unverified_remote_cannot_hide_an_unfinished_ticket(activity_repo, tmp_path):
    root, registry, value = activity_repo
    value['receipts'].pop()
    registry.write_text(json.dumps(value))
    # Keep the repository identity bound to its valid receipt registry while
    # making only the remote transport unavailable.
    Path(git(root, 'remote', 'get-url', 'origin')).rename(tmp_path / 'offline.git')
    with pytest.raises(click.ClickException, match='remote base could not be verified'):
        delivery.resolve_pull_request_ticket(policy(), None, cwd=root)


def test_invalid_registry_fails_closed(activity_repo):
    root, registry, _ = activity_repo
    registry.write_text('{}')
    with pytest.raises(click.ClickException, match='GOV-TICKET-ACTIVITY-001'):
        delivery.resolve_pull_request_ticket(policy(), None, cwd=root)


@pytest.mark.parametrize('state', ['dirty', 'ahead', 'branch'])
def test_terminal_receipts_do_not_hide_undelivered_work(activity_repo, state):
    root, _, _ = activity_repo
    if state == 'dirty':
        (root / 'new.py').write_text('pending = True\n')
    elif state == 'ahead':
        git(root, 'commit', '--allow-empty', '-qm', 'unpublished')
    else:
        git(root, 'checkout', '-qb', 'pending')
    with pytest.raises(click.ClickException, match='none was found'):
        delivery.resolve_pull_request_ticket(policy(), None, cwd=root)


@pytest.mark.parametrize('pending_ticket', [False, True])
def test_noop_exits_before_bootstrap_and_publication(activity_repo, monkeypatch, capsys, pending_ticket):
    root, registry, value = activity_repo
    if pending_ticket:
        value['receipts'].pop()
        registry.write_text(json.dumps(value))
    monkeypatch.chdir(root)
    monkeypatch.setattr(delivery, 'validate_delivery_ready', Mock())
    monkeypatch.setattr(core, '_validate_toml_or_exit', Mock())
    def unexpected(*args, **kwargs):
        pytest.fail('no-change delivery started workflow mutations')
    for name in ('_detect_project_types', '_bootstrap_projects_for_delivery',
                 '_handle_commit_phase', 'handle_publish', 'create_tag'):
        monkeypatch.setattr(core, name, unexpected)
    core.execute_push_workflow(
        ctx_obj={'config': {}, 'delivery_mode': 'pull-request', 'all_flags': True},
        bump='patch', no_tag=False, no_changelog=False, no_version_sync=False,
        message=None, dry_run=False, yes=True, markdown=False, split=False,
        ticket=None, abstraction=None, todo=False,
    )
    assert 'No changes to deliver' in capsys.readouterr().out
    assert git(root, 'status', '--porcelain') == ''


@pytest.fixture
def legacy_clean_repo(activity_repo):
    root, _, _ = activity_repo
    for relative in delivery.GOVERNANCE_PACKAGE_FILES.values():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{}\n')
    (root / 'project/TICKETS.md').write_text('# Tickets\n')
    gate = root / 'project/governance-check.sh'
    gate.write_text('#!/bin/sh\necho checked > .git/gate-ran\n')
    gate.chmod(0o755)
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'adopted legacy target')
    git(root, 'push', '-q', 'origin', 'main')
    return root


def test_legacy_clean_base_returns_before_all_workflow_mutations(
    legacy_clean_repo, monkeypatch, capsys
):
    root = legacy_clean_repo
    monkeypatch.chdir(root)
    def unexpected(*args, **kwargs):
        pytest.fail('clean legacy delivery started workflow mutations')
    for name in ('_initialize_context', '_validate_toml_or_exit',
                 '_bootstrap_projects_for_delivery', '_handle_commit_phase',
                 'handle_publish', 'create_tag'):
        monkeypatch.setattr(core, name, unexpected)
    core.execute_push_workflow(
        ctx_obj={'config': {}, 'all_flags': True},
        bump='patch', no_tag=False, no_changelog=False, no_version_sync=False,
        message=None, dry_run=False, yes=True, markdown=False, split=False,
        ticket=None, abstraction=None, todo=False,
    )
    assert 'No changes to deliver' in capsys.readouterr().out
    assert (root / '.git/gate-ran').exists()
    assert git(root, 'status', '--porcelain') == ''
    event = json.loads(delivery._audit_path(root).read_text().splitlines()[-1])
    assert event['result'] == 'no-change'
    assert event['commit'] == git(root, 'rev-parse', 'HEAD')
    assert event['mode'] == 'legacy'


@pytest.mark.parametrize('state', ['dirty', 'staged', 'ahead', 'behind', 'branch', 'detached'])
def test_legacy_no_change_does_not_hide_pending_work(legacy_clean_repo, state):
    root = legacy_clean_repo
    if state in {'dirty', 'staged'}:
        (root / 'pending.py').write_text('pending = True\n')
        if state == 'staged':
            git(root, 'add', 'pending.py')
    elif state == 'ahead':
        git(root, 'commit', '--allow-empty', '-qm', 'unpublished')
    elif state == 'behind':
        git(root, 'reset', '--hard', 'HEAD~1')
    elif state == 'branch':
        git(root, 'checkout', '-qb', 'pending')
    else:
        git(root, 'checkout', '--detach', '-q')
    assert delivery._legacy_clean_default_base(root) is False


def test_legacy_no_change_requires_authoritative_remote(legacy_clean_repo):
    root = legacy_clean_repo
    git(root, 'remote', 'set-url', 'origin', str(root / 'missing.git'))
    with pytest.raises(click.ClickException, match='Could not verify remote HEAD'):
        delivery.validate_legacy_governance(cwd=root, check_no_change=True)


@pytest.mark.parametrize('operation', ['ticket', 'force', 'force_publish', 'version', 'ordinary'])
def test_explicit_legacy_operations_continue_after_gate(legacy_clean_repo, monkeypatch, operation):
    monkeypatch.chdir(legacy_clean_repo)
    ctx = {'config': {}, 'all_flags': operation != 'ordinary'}
    if operation == 'version':
        ctx['version'] = '1.2.3'
    def initialized(*args, **kwargs):
        raise RuntimeError('workflow continued')
    monkeypatch.setattr(core, '_validate_toml_or_exit', initialized)
    with pytest.raises(RuntimeError, match='workflow continued'):
        core.execute_push_workflow(
            ctx_obj=ctx, bump='patch', no_tag=False, no_changelog=False,
            no_version_sync=False, message=None, dry_run=False, yes=True,
            markdown=False, split=False,
            ticket='ticket-001' if operation == 'ticket' else None,
            abstraction=None, todo=False, force=operation == 'force',
            force_publish=operation == 'force_publish',
        )


@pytest.mark.parametrize("state", ["unstaged", "staged", "both"])
def test_legacy_tracking_index_is_preserved_without_bootstrap(
    legacy_clean_repo, monkeypatch, state
):
    root = legacy_clean_repo
    path = root / "project/TICKETS.md"
    path.write_text("# Tickets\nUpdated index\n")
    if state in {"staged", "both"}:
        git(root, "add", "project/TICKETS.md")
    if state == "both":
        path.write_text(path.read_text() + "Local addition\n")
    before = (path.read_bytes(), git(root, "diff"), git(root, "diff", "--cached"))
    monkeypatch.chdir(root)
    def unexpected(*args, **kwargs):
        pytest.fail("tracking-only delivery started bootstrap")
    monkeypatch.setattr(core, "_initialize_context", unexpected)
    core.execute_push_workflow(
        ctx_obj={"config": {}, "all_flags": True},
        bump="patch", no_tag=False, no_changelog=False, no_version_sync=False,
        message=None, dry_run=False, yes=True, markdown=False, split=False,
        ticket=None, abstraction=None, todo=False,
    )
    assert (root / ".git/gate-ran").exists()
    assert before == (path.read_bytes(), git(root, "diff"), git(root, "diff", "--cached"))


@pytest.mark.parametrize("state", ["deleted", "renamed", "untracked", "mixed"])
def test_legacy_index_exception_rejects_other_changes(legacy_clean_repo, state):
    root = legacy_clean_repo
    path = root / "project/TICKETS.md"
    if state == "deleted":
        path.unlink()
    elif state == "renamed":
        git(root, "mv", "project/TICKETS.md", "project/RENAMED.md")
    elif state == "untracked":
        git(root, "rm", "--cached", "project/TICKETS.md")
    else:
        path.write_text("updated\n")
        (root / "implementation.py").write_text("changed = True\n")
    assert delivery._legacy_clean_default_base(root) is False


@pytest.mark.parametrize("variant", ["material", "extra", "wrong-path", "malformed", "explicit"])
def test_legacy_material_diagnostic_requires_exact_no_change_report(
    legacy_clean_repo, monkeypatch, variant
):
    root = legacy_clean_repo
    index = root / "project/TICKETS.md"
    report = {
        "schema": "new-project.governance-report/v1", "status": "failed",
        "summary": {"errors": 1, "findings": 1, "warnings": 0},
        "findings": [{"code": "GOV-MATERIAL-001", "severity": "error",
                      "paths": ["project/TICKETS.md"]}],
    }
    if variant == "extra":
        report["findings"].append({"code": "GOV-SCOPE-001", "severity": "error"})
    if variant == "wrong-path":
        report["findings"][0]["paths"] = ["README.md"]
    payload = "invalid JSON" if variant == "malformed" else json.dumps(report)
    gate = root / "project/governance-check.sh"
    gate.write_text("#!/bin/sh\ncat <<'REPORT'\n" + payload + "\nREPORT\nexit 1\n")
    git(root, "add", "project/governance-check.sh")
    git(root, "commit", "-qm", "material gate contract")
    git(root, "push", "-q", "origin", "main")
    index.write_text("# Modified ticket index\n")
    before = git(root, "diff")
    monkeypatch.chdir(root)
    if variant == "material":
        assert delivery.validate_legacy_governance(cwd=root, check_no_change=True) is True
        event = json.loads(delivery._audit_path(root).read_text().splitlines()[-1])
        assert event["result"] == "no-change"
    else:
        with pytest.raises(click.ClickException):
            delivery.validate_legacy_governance(cwd=root, check_no_change=variant != "explicit")
    assert git(root, "diff") == before


@pytest.mark.parametrize('branch', ['main', 'feature/unbound', 'detached'])
def test_managed_branch_rejection_precedes_bootstrap_mutation(
    legacy_clean_repo, monkeypatch, branch
):
    root = legacy_clean_repo
    (root / '.governance/agent-hosts.json').write_text('{}\n')
    (root / 'VERSION').write_text('0.2.0\n')
    git(root, 'add', 'VERSION')
    if branch == 'detached':
        git(root, 'checkout', '--detach', '-q')
    elif branch != 'main':
        git(root, 'checkout', '-qb', branch)
    before = git(root, 'status', '--porcelain')
    index = (root / '.git/index').read_bytes()
    monkeypatch.chdir(root)
    def unexpected(*args, **kwargs):
        pytest.fail('rejected branch reached a mutation stage')
    for name in ('_initialize_context', '_bootstrap_projects_for_delivery',
                 '_handle_commit_phase', 'handle_publish', 'create_tag'):
        monkeypatch.setattr(core, name, unexpected)
    with pytest.raises(click.ClickException, match='GOV-AGENT-HOST-001'):
        core.execute_push_workflow(
            ctx_obj={'config': {}, 'all_flags': True},
            bump='patch', no_tag=False, no_changelog=False, no_version_sync=False,
            message=None, dry_run=False, yes=True, markdown=False, split=False,
            ticket=None, abstraction=None, todo=False,
        )
    assert git(root, 'status', '--porcelain') == before
    assert (root / '.git/index').read_bytes() == index
    assert (root / 'VERSION').read_text() == '0.2.0\n'


def test_managed_ticket_branch_can_continue_after_gate(legacy_clean_repo):
    root = legacy_clean_repo
    (root / '.governance/agent-hosts.json').write_text('{}\n')
    git(root, 'checkout', '-qb', 'ticket/175-rust-workspace')
    assert delivery.validate_legacy_governance(cwd=root) is False


def test_wellmanifest_baseline_manifest_does_not_trigger_governance_gate(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "--quiet", str(root)], check=True)
    gov = root / ".governance"
    gov.mkdir()
    (gov / "manifest.json").write_text(
        json.dumps(
            {
                "schema": "wellmanifest.manifest/v1",
                "standard": {"id": "profile:baseline", "version": "0.20.37"},
            }
        )
    )
    assert delivery.validate_legacy_governance(cwd=root) is False


def test_legacy_goal_all_bumps_and_releases_clean_unreleased_source():
    """Issue #266: legacy `goal -a -y --bump minor` on clean tree bumps instead of aborting."""
    from goal.cli.version_state import VersionDecision, VersionSource
    from goal.push.core import execute_push_workflow

    source = VersionSource(
        spec="VERSION",
        path="VERSION",
        selector="",
        value="0.1.1",
        origin="configured",
    )
    decision = VersionDecision(
        current_version="0.1.1",
        target_version="0.2.0",
        reason="normal-bump",
        sources=(source,),
        baseline_version="0.1.1",
        baseline_evidence=("git-tag:v0.1.1",),
        registry_versions=(),
        unavailable_registries=(),
        derived_paths=(),
    )
    ctx_obj = {
        "yes": True,
        "markdown": False,
        "config": {},
        "user_config": {},
        "all_flags": True,
        "force_publish": True,
        "force_publish_explicit": False,
    }
    patches = [
        patch("goal.governance.delivery.resolve_delivery_policy", return_value=None),
        patch("goal.governance.delivery.validate_legacy_governance", return_value=True),
        patch("goal.push.core._has_committed_unreleased_sources", return_value=True),
        patch("goal.publish.changes.committed_unreleased_source_files", return_value=["src/benefit/check.py"]),
        patch("goal.push.core.check_pyproject_toml", return_value=None),
        patch("goal.push.core._initialize_context"),
        patch("goal.push.core._detect_project_types", return_value=["python"]),
        patch("goal.push.core._bootstrap_projects"),
        patch("goal.push.core.run_git"),
        patch("goal.push.core.get_staged_files", return_value=[]),
        patch("goal.push.core.get_diff_content", return_value=""),
        patch("goal.push.core.get_diff_stats", return_value={}),
        patch("goal.push.core.get_version_info", return_value=("0.1.1", "0.2.0", decision)),
        patch("goal.cli.version_state.format_version_decision", return_value=[]),
        patch("goal.push.core.run_test_stage", return_value=("Tests passed", 0)),
        patch("goal.push.core.handle_todo_stage", return_value=True),
        patch("goal.push.core.output_final_summary"),
    ]
    with ExitStack() as stack:
        for ctx in patches:
            stack.enter_context(ctx)
        validate_versions = stack.enter_context(patch("goal.cli.version_state.validate_version_sources"))
        commit_phase = stack.enter_context(patch("goal.push.core._handle_commit_phase", return_value=True))
        publish = stack.enter_context(patch("goal.push.core.handle_publish", return_value=(True, None)))
        create_tag = stack.enter_context(patch("goal.push.core.create_tag", return_value="v0.2.0"))
        push = stack.enter_context(patch("goal.push.core.push_to_remote", return_value=True))
        execute_push_workflow(
            ctx_obj=ctx_obj,
            bump="minor",
            no_tag=False,
            no_changelog=False,
            no_version_sync=False,
            no_publish=False,
            force_publish=False,
            message=None,
            dry_run=False,
            yes=True,
            markdown=False,
            split=False,
            ticket=None,
            abstraction=None,
            todo=False,
        )

    validate_versions.assert_not_called()
    commit_phase.assert_called_once()
    assert commit_phase.call_args.args[3] == "chore(release): bump version to 0.2.0"
    assert commit_phase.call_args.args[6] == ["src/benefit/check.py"]
    publish.assert_called_once()
    create_tag.assert_called_once_with("0.2.0", False)
    push.assert_called_once()


def test_explicit_force_publish_on_clean_unbumped_tree_still_fails_closed():
    """Explicit --force-publish must keep requiring a pre-bumped version."""
    from goal.cli.version_state import VersionDecision, VersionSource
    from goal.push.core import execute_push_workflow

    decision = VersionDecision(
        current_version="0.1.1",
        target_version="0.2.0",
        reason="normal-bump",
        sources=(VersionSource("VERSION", "VERSION", "", "0.1.1", "configured"),),
        baseline_version="0.1.1",
        baseline_evidence=("git-tag:v0.1.1",),
        registry_versions=(),
        unavailable_registries=(),
        derived_paths=(),
    )
    ctx_obj = {
        "yes": True,
        "markdown": False,
        "config": {},
        "user_config": {},
        "all_flags": True,
        "force_publish": True,
        "force_publish_explicit": True,
    }
    with (
        patch("goal.governance.delivery.resolve_delivery_policy", return_value=None),
        patch("goal.governance.delivery.validate_legacy_governance", return_value=False),
        patch("goal.push.core.check_pyproject_toml", return_value=None),
        patch("goal.push.core._initialize_context"),
        patch("goal.push.core._detect_project_types", return_value=["python"]),
        patch("goal.push.core._bootstrap_projects"),
        patch("goal.push.core.run_git"),
        patch("goal.push.core.get_staged_files", return_value=[]),
        patch("goal.push.core.get_diff_content", return_value=""),
        patch("goal.push.core.get_diff_stats", return_value={}),
        patch("goal.push.core.get_version_info", return_value=("0.1.1", "0.2.0", decision)),
        patch("goal.cli.version_state.format_version_decision", return_value=[]),
        patch("goal.push.core.handle_todo_stage", return_value=True),
        pytest.raises(
            click.ClickException,
            match="clean --force-publish requires an already synchronized, pre-bumped release version",
        ),
    ):
        execute_push_workflow(
            ctx_obj=ctx_obj,
            bump="minor",
            no_tag=False,
            no_changelog=False,
            no_version_sync=False,
            no_publish=False,
            force_publish=True,
            message=None,
            dry_run=False,
            yes=True,
            markdown=False,
            split=False,
            ticket=None,
            abstraction=None,
            todo=False,
        )
