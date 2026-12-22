"""Tests for CommitMessageGenerator, ChangeAnalyzer, and ContentAnalyzer."""

from goal.generator.analyzer import ChangeAnalyzer, ContentAnalyzer
from goal.generator.generator import CommitMessageGenerator


def test_detect_scope_src_package():
    analyzer = ChangeAnalyzer()
    files = ["src/clonerd/core.py", "src/clonerd/cli.py", "tests/test_core.py"]
    scope = analyzer.detect_scope(files)
    assert scope == "clonerd"


def test_detect_scope_goal_package():
    analyzer = ChangeAnalyzer()
    files = ["goal/cli/push_cmd.py", "goal/generator/analyzer.py"]
    scope = analyzer.detect_scope(files)
    assert scope == "goal"


def test_detect_scope_non_goal_with_goal_yaml():
    analyzer = ChangeAnalyzer()
    # A third-party project having goal.yaml at root should detect its main package
    files = ["goal.yaml", "src/mytool/main.py", "README.md"]
    scope = analyzer.detect_scope(files)
    assert scope == "mytool"


def test_content_analyzer_does_not_falsely_trigger_on_common_markdown_words():
    analyzer = ContentAnalyzer()
    files = ["README.md", "pyproject.toml", "src/clonerd/core.py"]
    diff = """
+## Overview
+This is a python markdown formatted readme.
+We provide commit message helpers.
"""
    summary = analyzer.short_action_summary(files, diff)
    assert summary != "add markdown output and commit messages"


def test_commit_message_generator_omits_heuristic_notes_by_default():
    generator = CommitMessageGenerator()
    notes = generator._build_implementation_notes()
    assert notes == []

    debug_generator = CommitMessageGenerator(config={"debug_heuristics": True})
    debug_notes = debug_generator._build_implementation_notes()
    assert len(debug_notes) > 0


_BENEFIT_VERSION_ONLY_DIFF = """diff --git a/VERSION b/VERSION
--- a/VERSION
+++ b/VERSION
@@ -1 +1 @@
-0.1.1
+0.2.0
diff --git a/pyproject.toml b/pyproject.toml
--- a/pyproject.toml
+++ b/pyproject.toml
@@ -1,6 +1,6 @@
 [project]
 name = "benefit"
-version = "0.1.1"
+version = "0.2.0"
 dependencies = ["click>=8"]
diff --git a/src/benefit/__init__.py b/src/benefit/__init__.py
--- a/src/benefit/__init__.py
+++ b/src/benefit/__init__.py
@@ -1 +1 @@
-__version__ = "0.1.1"
+__version__ = "0.2.0"
"""


def test_version_only_release_is_named_as_release():
    """Issue #266: version-only diff with 'dependencies' context must not become refactor."""
    from goal.push.stages.commit import get_commit_message
    from goal.summary.generator import EnhancedSummaryGenerator, detect_version_only_release

    files = ["VERSION", "pyproject.toml", "src/benefit/__init__.py"]
    assert detect_version_only_release(files, _BENEFIT_VERSION_ONLY_DIFF) == "0.2.0"

    enhanced = EnhancedSummaryGenerator().generate_enhanced_summary(
        files, _BENEFIT_VERSION_ONLY_DIFF, lines_added=3, lines_deleted=3
    )
    assert enhanced["intent"] == "chore"
    assert enhanced["is_release_bump"] is True
    assert enhanced["title"] == "bump version to 0.2.0"

    title, body, detailed = get_commit_message(
        {"config": None}, files, _BENEFIT_VERSION_ONLY_DIFF, None, None, None
    )
    assert title == "chore(release): bump version to 0.2.0"
    assert "0.2.0" in body
    assert detailed == {}


def test_version_only_detection_rejects_code_or_dependency_changes():
    from goal.summary.generator import detect_version_only_release

    mixed_diff = """diff --git a/VERSION b/VERSION
--- a/VERSION
+++ b/VERSION
@@ -1 +1 @@
-0.1.1
+0.2.0
diff --git a/src/benefit/__init__.py b/src/benefit/__init__.py
--- a/src/benefit/__init__.py
+++ b/src/benefit/__init__.py
@@ -1,2 +1,3 @@
-__version__ = "0.1.1"
+__version__ = "0.2.0"
+from .check import run_check
"""
    assert (
        detect_version_only_release(
            ["VERSION", "src/benefit/__init__.py"], mixed_diff
        )
        is None
    )
    assert detect_version_only_release(["CHANGELOG.md"], "") is None
