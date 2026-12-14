"""Registry configuration applies before package effects in managed releases."""

import json

import pytest

from goal.config import GoalConfig
from goal.publish.github_fallback import get_github_release_config
from goal.push.stages import publish as stage


@pytest.mark.parametrize("force_publish", [False, True])
@pytest.mark.parametrize("loaded_config", [False, True])
def test_disabled_registry_has_no_package_effects(
    monkeypatch, tmp_path, force_publish, loaded_config
):
    config = {
        "publishing": {
            "enabled": False,
            "registries": [],
            "fallback": {
                "github_release": {
                    "enabled": True,
                    "owner": "example",
                    "repo": "standard",
                    "create_on_tag": True,
                }
            },
        }
    }
    if loaded_config:
        path = tmp_path / "goal.yaml"
        path.write_text(json.dumps(config))
        config = GoalConfig(str(path))

    def forbidden(*args, **kwargs):
        pytest.fail("Disabled registry must not analyze, build or publish packages")

    monkeypatch.setattr(stage, "analyze_publishable_changes", forbidden)
    monkeypatch.setattr(stage, "publish_project", forbidden)
    assert stage.handle_publish(
        ["python"], "0.20.55", True, config=config,
        staged_files=[], force_publish=force_publish,
    ) == (True, None)
    github = get_github_release_config(config)
    assert github.enabled and github.create_on_tag
    assert (github.owner, github.repo) == ("example", "standard")


@pytest.mark.parametrize("config", [None, {}, {"publishing": {"enabled": True}}])
def test_enabled_or_default_registry_still_publishes(monkeypatch, config):
    calls = []
    monkeypatch.setattr(
        stage, "publish_project",
        lambda *args, **kwargs: calls.append((args, kwargs)) or True,
    )
    assert stage.handle_publish(
        ["python"], "1.0.0", True, config=config, force_publish=True,
    ) == (True, None)
    assert calls == [((["python"], "1.0.0", True), {"config": config})]


def test_no_publish_flag_retains_precedence(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("--no-publish must not invoke registry effects")

    monkeypatch.setattr(stage, "publish_project", forbidden)
    monkeypatch.setattr(stage, "build_project", forbidden)
    assert stage.handle_publish(
        ["python"], "1.0.0", True, no_publish=True,
        config={"publishing": {"enabled": False}}, force_publish=True,
    ) == (False, None)


def test_no_publish_builds_artifacts_when_release_has_changes(monkeypatch):
    from goal.publish.changes import PublishChangeReport

    build_calls = []
    monkeypatch.setattr(
        stage, "publish_project",
        lambda *args, **kwargs: pytest.fail("--no-publish must never upload"),
    )
    monkeypatch.setattr(
        stage, "build_project",
        lambda project_types, version, config=None: (
            build_calls.append((list(project_types), version, config)) or True
        ),
    )

    result = stage.handle_publish(
        ["python"], "0.1.2", True, no_publish=True,
        config={"publishing": {"enabled": True}}, force_publish=True,
    )
    assert result == (False, None)
    assert build_calls == [(["python"], "0.1.2", {"publishing": {"enabled": True}})]

    # Staged docs-only without pending source still skips build.
    build_calls.clear()
    monkeypatch.setattr(
        stage, "analyze_publishable_changes",
        lambda files, types: PublishChangeReport(
            has_changes=False, project_types=list(types), non_publishable_files=list(files)
        ),
    )
    import goal.publish.changes as changes_mod
    monkeypatch.setattr(changes_mod, "committed_unreleased_source_files", lambda types: [])
    skipped = stage.handle_publish(
        ["python"], "0.1.2", True, no_publish=True,
        config={"publishing": {"enabled": True}}, staged_files=["docs/README.md"],
    )
    assert skipped[0] is False
    assert skipped[1] is not None and skipped[1].skip_reason == "no_package_changes"
    assert build_calls == []


def test_build_project_builds_python_without_uploading(monkeypatch):
    from goal.cli import publish as publish_cli

    prepared = []
    monkeypatch.setattr(publish_cli, "validate_project_toml_files", lambda: (True, []))
    monkeypatch.setattr(publish_cli, "_python_project_root", lambda: publish_cli.Path("."))
    monkeypatch.setattr(
        publish_cli, "_prepare_python_publish",
        lambda strategy, version: (prepared.append((strategy["build"], version)) or ("/py", True)),
    )
    monkeypatch.setattr(
        publish_cli, "_run_publish_command",
        lambda *args, **kwargs: pytest.fail("build_project must never upload"),
    )

    assert publish_cli.build_project(["python"], "0.1.2", config={}) is True
    assert prepared == [("python -m build", "0.1.2")]
