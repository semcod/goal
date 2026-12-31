"""Tell nested code that the current workflow is only a dry run."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator

_PREVIEW: ContextVar[bool] = ContextVar("goal_preview", default=False)


def preview_active() -> bool:
    """Return whether code that records or delegates work must stay passive."""
    return _PREVIEW.get()


@contextmanager
def preview_mode() -> Iterator[None]:
    """Mark everything called inside the block as part of a dry run."""
    previous = _PREVIEW.set(True)
    try:
        yield
    finally:
        _PREVIEW.reset(previous)


__all__ = ["preview_active", "preview_mode"]
