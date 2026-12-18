"""Tests for project-venv environment isolation (installers.env)."""

import os
import subprocess
import sys
from unittest import mock

import pytest

from goal import project_bootstrap
from goal.bootstrap import installer
from goal.installers.env import isolated_env, keep_venv_out_of_git


def test_points_virtualenv_at_project_venv(tmp_path, monkeypatch):
    """When <project>/.venv exists, VIRTUAL_ENV is scoped to it, not the ambient one."""
    project = tmp_path / "proj"
    venv = project / ".venv" / "bin"
    venv.mkdir(parents=True)
    monkeypatch.setenv("VIRTUAL_ENV", "/some/outer/venv")

    env = isolated_env(str(project))

    assert env["VIRTUAL_ENV"] == str(project / ".venv")
    assert env["PATH"].startswith(str(project / ".venv" / "bin") + os.pathsep)


def test_forces_poetry_into_project_venv(tmp_path):
    """Poetry is told not to create its own env so installs land in .venv."""
    (tmp_path / ".venv").mkdir()

    env = isolated_env(str(tmp_path))

    assert env["POETRY_VIRTUALENVS_CREATE"] == "false"


def test_drops_conda_prefix(tmp_path, monkeypatch):
    """CONDA_PREFIX is always removed so conda base envs don't interfere."""
    (tmp_path / ".venv").mkdir()
    monkeypatch.setenv("CONDA_PREFIX", "/opt/conda")

    env = isolated_env(str(tmp_path))

    assert "CONDA_PREFIX" not in env


def test_removes_ambient_virtualenv_when_no_project_venv(tmp_path, monkeypatch):
    """With no project .venv, an ambient VIRTUAL_ENV is removed (not inherited)."""
    monkeypatch.setenv("VIRTUAL_ENV", "/some/outer/venv")

    env = isolated_env(str(tmp_path))  # tmp_path has no .venv

    assert "VIRTUAL_ENV" not in env


def test_defaults_to_cwd(tmp_path, monkeypatch):
    """Without an explicit project_dir, the current working directory is used."""
    (tmp_path / ".venv").mkdir()
    monkeypatch.chdir(tmp_path)

    env = isolated_env()

    assert env["VIRTUAL_ENV"] == str(tmp_path / ".venv")


def _git_status(project):
    return subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=project,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def test_environment_ignores_itself(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    venv = tmp_path / ".venv"
    (venv / "lib").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text("home = /usr/bin\n")
    (venv / "lib64").symlink_to("lib")
    assert ".venv" in _git_status(tmp_path)

    keep_venv_out_of_git(venv)

    assert _git_status(tmp_path) == ""


def test_marker_is_not_written_over_or_outside_an_environment(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    keep_venv_out_of_git(plain)
    assert list(plain.iterdir()) == []

    venv = tmp_path / ".venv"
    venv.mkdir()
    (venv / "pyvenv.cfg").write_text("")
    (venv / ".gitignore").write_text("custom\n")
    keep_venv_out_of_git(venv)
    assert (venv / ".gitignore").read_text() == "custom\n"


@pytest.mark.parametrize("module", [project_bootstrap, installer])
def test_bootstrap_leaves_the_working_tree_clean(tmp_path, monkeypatch, module):
    """Both bootstrap implementations mark the environment they create."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    real_run = subprocess.run

    def run(command, **options):
        if command[1:3] == ["-m", "venv"]:
            return real_run([*command, "--without-pip"], **options)
        return mock.Mock(returncode=0, stdout="", stderr="")

    with monkeypatch.context() as patch:
        patch.setattr(module.subprocess, "run", run)
        patch.setattr(module, "_find_python_bin", lambda _project: sys.executable)
        patch.setattr(module, "_ensure_costs_installed", lambda *_args: True)
        patch.setattr(module, "_install_python_deps_broker", lambda *_a, **_k: True)
        patch.setattr(module, "_ensure_python_test_dependency", lambda *_args: True)
        config = mock.MagicMock()
        config.get.return_value = "pytest"
        assert module._ensure_python_env(tmp_path, config, yes=True)

    assert (tmp_path / ".venv" / "pyvenv.cfg").is_file()
    assert _git_status(tmp_path) == ""


@pytest.mark.parametrize("module", [project_bootstrap, installer])
def test_slow_pytest_collection_is_not_a_missing_plugin(module, tmp_path):
    """A busy host must not abort the bootstrap with a raw TimeoutExpired."""
    timeout = subprocess.TimeoutExpired(cmd="pytest", timeout=60)
    with mock.patch.object(module.subprocess, "run", side_effect=timeout):
        assert module._pytest_addopts_satisfied(tmp_path, sys.executable) is True


@pytest.mark.parametrize("module", [project_bootstrap, installer])
def test_unknown_addopts_still_report_a_missing_plugin(module, tmp_path):
    """The probe keeps its purpose: addopts that pytest rejects are reported."""
    (tmp_path / "pytest.ini").write_text("[pytest]\naddopts = --no-such-option\n")

    assert module._pytest_addopts_satisfied(tmp_path, sys.executable) is False
