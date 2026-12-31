"""Let a dry run stage the working tree without touching the repository."""

from __future__ import annotations

from contextlib import contextmanager
from functools import wraps
import inspect
import os
from pathlib import Path
import shutil
import tempfile
from typing import Iterator

import click

from goal.git_ops import run_git
from goal.preview import preview_mode

_VARIABLES = ("GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES")


def _git_path(name: str) -> Path | None:
    result = run_git("rev-parse", "--git-path", name)
    return Path(result.stdout.strip()).resolve() if result.returncode == 0 else None


@contextmanager
def preview_index() -> Iterator[bool]:
    """Point Git at a temporary index and object store holding every pending change.

    Yields False outside a Git repository, where there is nothing to stage.
    """
    index, objects = _git_path("index"), _git_path("objects")
    if index is None or objects is None:
        yield False
        return
    saved = {name: os.environ.get(name) for name in _VARIABLES}
    with tempfile.TemporaryDirectory(prefix="goal-dry-run-") as directory:
        temporary = Path(directory)
        if index.exists():
            shutil.copy2(index, temporary / "index")
        (temporary / "objects").mkdir()
        alternates = [str(objects), saved["GIT_ALTERNATE_OBJECT_DIRECTORIES"]]
        os.environ["GIT_INDEX_FILE"] = str(temporary / "index")
        os.environ["GIT_OBJECT_DIRECTORY"] = str(temporary / "objects")
        os.environ["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = os.pathsep.join(filter(None, alternates))
        try:
            staged = run_git("add", "-A")
            if staged.returncode != 0:
                raise click.ClickException(
                    f"dry run could not read the pending changes: {(staged.stderr or '').strip()}"
                )
            yield True
        finally:
            for name, value in saved.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value


def dry_run_sees_pending_changes(workflow):
    """Give the dry run of ``workflow`` the staged files of the real run, but no side effects."""
    signature = inspect.signature(workflow)

    @wraps(workflow)
    def wrapper(*args, **kwargs):
        if not signature.bind(*args, **kwargs).arguments.get("dry_run"):
            return workflow(*args, **kwargs)
        with preview_mode(), preview_index():
            return workflow(*args, **kwargs)

    return wrapper


__all__ = ["dry_run_sees_pending_changes", "preview_index"]
