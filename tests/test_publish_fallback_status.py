"""A GitHub fallback must not be reported as a registry publication."""

from types import SimpleNamespace

import pytest

from goal.cli import publish as cli_publish
from goal.publish import github_fallback, visibility
from goal.push import core
from goal.push.stages import publish as stage

CONFIG = {
    "publishing": {
        "fallback": {
            "github_release": {"enabled": True, "owner": "example", "repo": "demo"}
        }
    }
}
URL = "https://github.com/example/demo/releases/tag/v1.0.1"


@pytest.fixture(autouse=True)
def clean_record():
    github_fallback.reset_fallback_release()
    yield
    github_fallback.reset_fallback_release()


@pytest.fixture
def registry(monkeypatch):
    """Replace the upload and the GitHub release; ``ok`` controls each of them."""
    state = SimpleNamespace(upload_ok=False, github_ok=True, ptype="python")

    def upload(command):
        if state.upload_ok:
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        error = "HTTPError: 429 Too Many Requests"
        return SimpleNamespace(returncode=1, stdout="", stderr=error)

    def publish_project(project_types, version, yes, config=None):
        return cli_publish._run_publish_command(
            state.ptype, "upload dist/*", version=version, config=config
        )

    monkeypatch.setattr(cli_publish, "run_command_tee", upload)
    monkeypatch.setattr(cli_publish, "_read_python_package_name", lambda *a: "demo")
    monkeypatch.setattr(cli_publish, "_read_nodejs_package_name", lambda: "demo")
    monkeypatch.setattr(
        github_fallback, "publish_github_release", lambda *a, **k: state.github_ok
    )
    monkeypatch.setattr(stage, "publish_project", publish_project)
    return state


def run_stage():
    return stage.handle_publish(
        ["python"], "1.0.1", True, config=CONFIG, force_publish=True
    )[0]


def summary(markdown, capsys):
    capsys.readouterr()
    core.output_final_summary(
        ctx_obj={
            "yes": True,
            "markdown": markdown,
            "publish_visibility": visibility.fallback_visibility(),
        },
        markdown=markdown,
        project_types=["python"],
        files=[],
        stats={},
        current_version="1.0.0",
        new_version="1.0.1",
        commit_msg="fix: demo",
        commit_body=None,
        test_exit_code=0,
        publish_success=True,
        no_tag=False,
        publish_required=True,
    )
    return capsys.readouterr().out


@pytest.mark.parametrize("ptype, name", [("python", "PyPI"), ("nodejs", "npm")])
def test_stage_names_the_registry_and_the_release(registry, capsys, ptype, name):
    registry.ptype = ptype
    assert run_stage() is True  # tagging and pushing still continue
    out = capsys.readouterr().out
    assert "Published version" not in out
    assert f"{name} refused demo 1.0.1" in out
    assert URL in out


@pytest.mark.parametrize("markdown", [True, False])
def test_summary_does_not_claim_publication(registry, capsys, markdown):
    run_stage()
    out = summary(markdown, capsys)
    assert "Published" not in out
    assert "passed" not in out.split("ublish", 1)[1]
    assert "PyPI refused demo 1.0.1" in " ".join(out.split())
    assert URL in out


def test_real_publication_is_still_reported(registry, capsys):
    registry.upload_ok = True
    assert run_stage() is True
    assert "Published version 1.0.1" in capsys.readouterr().out
    assert visibility.fallback_visibility() is None
    assert "Published `1.0.1`" in summary(True, capsys)


def test_failed_fallback_is_a_failed_publication(registry):
    registry.github_ok = False
    assert run_stage() is False
    assert visibility.fallback_visibility() is None


def test_fallback_does_not_leak_into_the_next_release(registry):
    run_stage()
    assert visibility.fallback_visibility() is not None
    disabled = {"publishing": {"enabled": False}}
    assert stage.handle_publish(["python"], "2.0.0", True, config=disabled) == (
        True,
        None,
    )
    assert visibility.fallback_visibility() is None
