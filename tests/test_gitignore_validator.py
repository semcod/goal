import subprocess

import pytest

from goal.validators.dot_folders import check_dot_folders, manage_dot_folders
from goal.validators.gitignore import save_gitignore


def test_env_example_is_a_versioned_safe_template(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env.example").write_text("OPENROUTER_API_KEY=\n")

    assert check_dot_folders([".env.example"], config=None) == []


def test_save_gitignore_compares_complete_patterns(tmp_path):
    gitignore = tmp_path / ".gitignore"
    gitignore.write_text("!**/secret.env.example\n")

    save_gitignore({".env.example"}, str(gitignore))

    assert gitignore.read_text().splitlines() == [
        ".env.example",
        "!**/secret.env.example",
    ]


@pytest.fixture
def repository(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _git("init", "-q")
    _git("config", "user.email", "test@example.invalid")
    _git("config", "user.name", "Test")
    return tmp_path


def _git(*arguments):
    result = subprocess.run(
        ["git", *arguments], capture_output=True, text=True, check=True
    )
    return result.stdout.splitlines()


def _write(root, *names):
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x\n")


def _staged():
    return _git("diff", "--cached", "--name-only")


@pytest.mark.parametrize("has_commit", [True, False])
def test_dot_folder_is_ignored_as_one_pattern(repository, has_commit):
    _write(repository, ".gitignore", "app.py")
    if has_commit:
        _git("add", "-A")
        _git("commit", "-qm", "base")
    _write(repository, ".venv/pyvenv.cfg", ".venv/lib/a.py", ".venv/lib/b.py")
    (repository / ".venv/lib64").symlink_to("lib")
    _git("add", "-A")

    manage_dot_folders(_staged(), config=None)

    assert (repository / ".gitignore").read_text().splitlines() == [".venv/", "x"]
    assert not any(name.startswith(".venv") for name in _staged())
    assert not any(".venv" in line for line in _git("status", "--porcelain"))


def test_folder_with_a_versioned_file_keeps_per_file_patterns(repository):
    _write(repository, ".vscode/extensions.json")
    _git("add", "-A")
    _git("commit", "-qm", "base")
    _write(repository, ".vscode/settings.json")
    _git("add", "-A")

    assert check_dot_folders(_staged(), config=None) == [".vscode/settings.json"]


@pytest.mark.parametrize("pattern", ["!.vscode/extensions.json", "!extensions.json"])
def test_folder_with_a_whitelisted_file_keeps_per_file_patterns(repository, pattern):
    (repository / ".gitignore").write_text(pattern + "\n")
    _write(repository, ".vscode/extensions.json", ".vscode/settings.json")
    _git("add", "-A")

    assert check_dot_folders(_staged(), config=None) == [".vscode/settings.json"]


def test_symlinked_environment_is_ignored_without_a_trailing_slash(repository):
    _write(repository, ".gitignore", "shared/pyvenv.cfg")
    (repository / ".venv").symlink_to("shared")
    _git("add", "-A")

    manage_dot_folders(_staged(), config=None)

    assert ".venv" in (repository / ".gitignore").read_text().splitlines()
    assert ".venv" not in _staged()
    assert not any(".venv" in line for line in _git("status", "--porcelain"))
