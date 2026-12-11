"""A PyPI-blocked release must never leave a remote tag on the wrong commit.

Regression: on HTTP 429 the GitHub fallback ran `gh release create vX` before
goal pushed the release commit. GitHub then created vX on the old default-branch
commit, and goal's own `git push origin vX` was rejected with only a warning.
"""

import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent))

from goal.publish import github_fallback
from goal.publish.github_fallback import GitHubReleaseConfig, publish_github_release
from goal.push.stages import push_remote

CONFIG = GitHubReleaseConfig(
    enabled=True,
    owner="semcod",
    repo="flas",
    token_env="GITHUB_TOKEN",
    skip_pypi_retries_on_block=True,
    asset_glob="dist/*",
    repo_map={},
)


def _release(tmp_path, monkeypatch, remote_tag_sha):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GITHUB_TOKEN", "token")
    (tmp_path / "dist").mkdir()
    wheel = tmp_path / "dist" / "flas-0.1.2-py3-none-any.whl"
    wheel.write_bytes(b"wheel")
    calls = []
    with (
        patch.object(github_fallback, "_gh_available", return_value=True),
        patch.object(
            github_fallback.subprocess,
            "run",
            return_value=MagicMock(returncode=1, stdout="", stderr=""),
        ),
        patch.object(github_fallback, "_remote_tag_commit", return_value=remote_tag_sha),
        patch.object(
            github_fallback,
            "run_command_tee",
            side_effect=lambda cmd: calls.append(cmd) or MagicMock(returncode=0),
        ),
    ):
        assert publish_github_release("0.1.2", package_name="flas", gh_config=CONFIG)
    return next(c for c in calls if c.startswith("gh release create"))


def test_fallback_before_tag_push_creates_a_draft_not_a_tag(tmp_path, monkeypatch):
    create = _release(tmp_path, monkeypatch, remote_tag_sha=None)
    assert "--draft" in create
    assert "--verify-tag" not in create
    assert "--target" not in create


def test_release_after_tag_push_attaches_to_existing_tag(tmp_path, monkeypatch):
    create = _release(tmp_path, monkeypatch, remote_tag_sha="a" * 40)
    assert "--verify-tag" in create
    assert "--draft" not in create


def _git(*args, cwd):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


def _repo_with_remote(tmp_path):
    remote = tmp_path / "remote.git"
    work = tmp_path / "work"
    _git("init", "--bare", "-b", "main", str(remote), cwd=tmp_path)
    _git("init", "-b", "main", str(work), cwd=tmp_path)
    for key, value in (("user.name", "t"), ("user.email", "t@example.invalid")):
        _git("config", key, value, cwd=work)
    _git("remote", "add", "origin", str(remote), cwd=work)
    (work / "f").write_text("1")
    _git("add", "f", cwd=work)
    _git("commit", "-m", "before bump", cwd=work)
    _git("push", "origin", "main", cwd=work)
    return remote, work


def test_tag_on_wrong_remote_commit_fails_the_push(tmp_path, monkeypatch, capsys):
    remote, work = _repo_with_remote(tmp_path)
    # What the old fallback caused: v0.1.2 on the remote at the pre-bump commit.
    _git("tag", "v0.1.2", cwd=work)
    _git("push", "origin", "v0.1.2", cwd=work)
    _git("tag", "-d", "v0.1.2", cwd=work)
    (work / "f").write_text("2")
    _git("commit", "-am", "bump 0.1.2", cwd=work)
    _git("tag", "-a", "v0.1.2", "-m", "Release 0.1.2", cwd=work)
    _git("push", "origin", "main", cwd=work)
    monkeypatch.chdir(work)

    assert push_remote._push_tag_if_needed("v0.1.2", False, "origin") is False
    out = capsys.readouterr().out
    assert "points at" in out and "git push origin :refs/tags/v0.1.2" in out


def test_correct_tag_push_succeeds_and_checks_for_a_draft(tmp_path, monkeypatch):
    remote, work = _repo_with_remote(tmp_path)
    _git("tag", "-a", "v0.1.2", "-m", "Release 0.1.2", cwd=work)
    monkeypatch.chdir(work)
    with patch.object(github_fallback, "publish_draft_release") as publish_draft:
        assert push_remote._push_tag_if_needed("v0.1.2", False, "origin") is True
    publish_draft.assert_called_once_with("v0.1.2", "origin")
    head = _git("rev-parse", "HEAD", cwd=work).stdout.strip()
    assert push_remote._remote_tag_commit("origin", "v0.1.2") == head


def test_publish_draft_release_undrafts_with_verify_tag():
    seen = []

    def gh(args):
        seen.append(args)
        return "true" if args[:2] == ["release", "view"] else ""

    with (
        patch.object(github_fallback, "_gh_available", return_value=True),
        patch.object(github_fallback, "github_repo_of_remote", return_value="semcod/flas"),
        patch.object(github_fallback, "_gh_stdout", side_effect=gh),
    ):
        assert github_fallback.publish_draft_release("v0.1.2") is True
    assert ["release", "edit", "v0.1.2", "-R", "semcod/flas", "--draft=false", "--verify-tag"] in seen


def test_github_repo_of_remote_parses_ssh_and_https(tmp_path, monkeypatch):
    work = tmp_path / "w"
    _git("init", str(work), cwd=tmp_path)
    monkeypatch.chdir(work)
    _git("remote", "add", "origin", "git@github.com:semcod/flas.git", cwd=work)
    _git("remote", "add", "up", "https://github.com/semcod/usbc", cwd=work)
    assert github_fallback.github_repo_of_remote("origin") == "semcod/flas"
    assert github_fallback.github_repo_of_remote("up") == "semcod/usbc"
