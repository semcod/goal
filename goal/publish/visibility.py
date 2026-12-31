"""Read the registry back after an upload instead of assuming it is visible."""

from __future__ import annotations

from dataclasses import dataclass
import re
import time
from typing import Any, Callable, Sequence

from goal.publish.github_fallback import fallback_release
from goal.publish.state import ReleaseTarget, observe_release

# About ten seconds in total: enough for a normal upload, short enough for a release run.
DELAYS = (0.0, 2.0, 3.0, 5.0)


@dataclass(frozen=True)
class Visibility:
    state: str  # confirmed, not_visible, unknown, not_checked or github_only
    message: str


def fallback_visibility() -> Visibility | None:
    """Describe a release that a registry refused and GitHub Releases took over."""
    release = fallback_release()
    if release is None:
        return None
    return Visibility(
        "github_only",
        f"{release.registry} refused {release.package} {release.version}; "
        f"the files are only on GitHub: {release.url}",
    )


def _uses_other_registry(config: Any) -> bool:
    from goal.cli.publish import _get_project_strategy

    command = str(_get_project_strategy(config, "python").get("publish") or "")
    return bool(re.search(r"--(repository|index|publish-url)", command))


def confirm_publication(
    project_types: Sequence[str],
    version: str,
    config: Any = None,
    *,
    observe: Callable | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> Visibility:
    """Ask PyPI for the exact version. A delay is reported and never fails the release."""
    from goal.version_validation import _detect_python_package

    if "python" not in project_types:
        return Visibility("not_checked", "registry was not read back for this project type")
    if _uses_other_registry(config):
        return Visibility("not_checked", "a custom registry is configured and was not read back")
    package = _detect_python_package()
    if not package:
        return Visibility("not_checked", "package name is unknown, registry was not read back")
    try:
        target = ReleaseTarget("pypi", package, version)
    except ValueError as error:
        return Visibility("not_checked", f"registry was not read back: {error}")
    observe = observe or observe_release
    label = f"{target.package} {version}"
    for delay in DELAYS:
        if delay:
            sleep(delay)
        observation = observe(target)
        if observation.state == "present":
            return Visibility("confirmed", f"PyPI serves {label}")
        if observation.retry_not_before:
            break
    if observation.state == "missing":
        return Visibility("not_visible", f"the publish step passed, but PyPI does not show {label} yet: {target.url}")
    return Visibility("unknown", f"the publish step passed, but PyPI could not be read ({observation.reason}): {target.url}")


__all__ = ["Visibility", "confirm_publication", "fallback_visibility"]
