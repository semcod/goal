"""Release output must say what the registry really shows (ticket-254)."""

from types import SimpleNamespace

import pytest

from goal.cli import version_state
from goal.publish import state, visibility
from goal.push.core import _build_publish_summary


@pytest.mark.parametrize("observed, expected", [
    (("missing", "not_found"), ((), ("pypi:demo-pkg",))),
    (("unknown", "network_error"), (("pypi:demo-pkg (network_error)",), ())),
])
def test_new_package_is_not_reported_as_unavailable(monkeypatch, observed, expected):
    monkeypatch.setattr(state, "observe_package", lambda target: SimpleNamespace(state=observed[0], reason=observed[1]))
    assert version_state._explain_missing_versions(["pypi:demo-pkg"]) == expected


def test_other_registries_keep_their_label():
    assert version_state._explain_missing_versions(["npm:demo", "python"]) == (("npm:demo", "python"), ())


def _observations(*states):
    queue = list(states)
    return lambda target: SimpleNamespace(state=queue.pop(0), reason="network_error", retry_not_before=None)


@pytest.mark.parametrize("states, expected, waits", [
    (["present"], "confirmed", 0),
    (["missing", "missing", "present"], "confirmed", 2),
    (["missing"] * 4, "not_visible", 3),
    (["unknown"] * 4, "unknown", 3),
])
def test_registry_is_read_back_for_a_bounded_time(monkeypatch, states, expected, waits):
    monkeypatch.setattr("goal.version_validation._detect_python_package", lambda: "demo-pkg")
    slept = []
    result = visibility.confirm_publication(["python"], "0.1.1", observe=_observations(*states), sleep=slept.append)
    assert result.state == expected and len(slept) == waits
    assert _build_publish_summary(True, True, None, result)["registry"] == expected


def test_custom_registry_is_never_checked_on_pypi():
    config = {"strategies": {"python": {"publish": "twine upload --repository-url https://example.invalid dist/*"}}}
    result = visibility.confirm_publication(["python"], "0.1.1", config, observe=lambda target: pytest.fail("queried PyPI"))
    assert result.state == "not_checked"


def test_a_rate_limit_stops_the_registry_check(monkeypatch):
    monkeypatch.setattr("goal.version_validation._detect_python_package", lambda: "demo-pkg")
    slept = []
    limited = SimpleNamespace(state="unknown", reason="rate_limited", retry_not_before="2026-12-22T12:00:00Z")
    result = visibility.confirm_publication(["python"], "0.1.1", observe=lambda target: limited, sleep=slept.append)
    assert result.state == "unknown" and slept == []
