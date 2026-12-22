"""Test bootstrap helpers."""

from pathlib import Path
import sys
from types import SimpleNamespace

import pytest


# Ensure local package imports resolve in bare pytest runs.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
project_root_str = str(PROJECT_ROOT)
if project_root_str not in sys.path:
    sys.path.insert(0, project_root_str)


@pytest.fixture(autouse=True)
def registry_shows_every_upload(monkeypatch):
    """Workflow tests replace the upload, so they must not ask the real registry about it."""
    monkeypatch.setattr(
        "goal.publish.visibility.observe_release",
        lambda target: SimpleNamespace(state="present", reason="", retry_not_before=None),
    )
