"""A dry run must describe what the real run does (ticket-253)."""

import os
import subprocess

import pytest
from click.testing import CliRunner

from goal.cli import main, version_state
from goal.formatter import format_push_result
from goal.push.preview_index import preview_index


def _git(*args):
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name, value in (("AUTHOR_NAME", "t"), ("AUTHOR_EMAIL", "t@example.invalid"),
                        ("COMMITTER_NAME", "t"), ("COMMITTER_EMAIL", "t@example.invalid")):
        monkeypatch.setenv(f"GIT_{name}", value)
    (tmp_path / "src/demo").mkdir(parents=True)
    (tmp_path / "src/demo/__init__.py").write_text('__version__ = "0.1.0"\n')
    (tmp_path / "pyproject.toml").write_text(
        '[build-system]\nrequires = ["setuptools"]\nbuild-backend = "setuptools.build_meta"\n'
        '[project]\nname = "demo-pkg"\nversion = "0.1.0"\n'
    )
    (tmp_path / "VERSION").write_text("0.1.0\n")
    _git("init", "-q", "-b", "main")
    _git("add", "-A")
    _git("commit", "-qm", "init")
    monkeypatch.setattr(version_state, "_registry_evidence", lambda *a: ({}, ()))
    return tmp_path


def _objects(root):
    return sorted(p for p in (root / ".git/objects").rglob("*") if p.is_file())


def test_dry_run_plans_unstaged_and_untracked_changes_without_staging(project):
    (project / "src/demo/__init__.py").write_text('__version__ = "0.1.0"\nX = 1\n')
    (project / "src/demo/new.py").write_text("Y = 2\n")
    before = _git("status", "--porcelain"), (project / ".git/index").read_bytes(), _objects(project)

    result = CliRunner().invoke(main, ["--dry-run", "-a", "-y"])

    assert result.exit_code == 0, result.output
    assert "0.1.0 -> 0.1.1" in result.output or "0.1.0` → `0.1.1" in result.output
    assert "clean --force-publish" not in result.output
    assert "Changes committed successfully" not in result.output
    assert before == (_git("status", "--porcelain"), (project / ".git/index").read_bytes(), _objects(project))


def test_clean_tree_keeps_the_force_publish_check(project):
    result = CliRunner().invoke(main, ["--dry-run", "--force-publish", "-y", "-a"])
    assert result.exit_code != 0
    assert "clean --force-publish requires" in result.output


def test_preview_index_restores_the_environment_after_an_error(project, monkeypatch):
    monkeypatch.setenv("GIT_INDEX_FILE", str(project / ".git/index"))
    monkeypatch.delenv("GIT_OBJECT_DIRECTORY", raising=False)
    (project / "extra.txt").write_text("x")
    with pytest.raises(RuntimeError):
        with preview_index() as active:
            assert active and "extra.txt" in _git("diff", "--cached", "--name-only")
            raise RuntimeError
    assert os.environ["GIT_INDEX_FILE"] == str(project / ".git/index")
    assert "GIT_OBJECT_DIRECTORY" not in os.environ


def test_dry_run_report_does_not_claim_a_commit():
    args = dict(project_types=["python"], files=["a.py"], stats={}, current_version="1", new_version="2", commit_msg="m")
    assert "Changes committed successfully" not in format_push_result(**args, dry_run=True)
    assert "Changes committed successfully" in format_push_result(**args)
