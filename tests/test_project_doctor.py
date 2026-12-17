"""Tests for project doctor — auto-diagnosis and auto-fix of project config issues."""

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from goal.cli import main
from goal.project_doctor import (
    DoctorReport,
    Issue,
    _diagnose_dotnet,
    _diagnose_go,
    _diagnose_java,
    _diagnose_nodejs,
    _diagnose_php,
    _diagnose_python,
    _diagnose_ruby,
    _diagnose_rust,
    diagnose_and_report,
    diagnose_project,
)

# ---------------------------------------------------------------------------
# DoctorReport model
# ---------------------------------------------------------------------------


class TestDoctorReport:
    def test_properties(self):
        report = DoctorReport(
            project_dir=Path("."),
            project_type="python",
            issues=[
                Issue(severity="error", code="E1", title="err", detail=""),
                Issue(severity="warning", code="W1", title="warn", detail=""),
                Issue(severity="info", code="I1", title="info", detail=""),
                Issue(
                    severity="error",
                    code="E2",
                    title="fixed err",
                    detail="",
                    fixed=True,
                ),
            ],
        )
        assert len(report.errors) == 2
        assert len(report.warnings) == 1
        assert len(report.fixed) == 1
        assert report.has_problems is True

    def test_no_problems(self):
        report = DoctorReport(
            project_dir=Path("."),
            project_type="python",
            issues=[
                Issue(severity="info", code="I1", title="info", detail=""),
            ],
        )
        assert report.has_problems is False


# ---------------------------------------------------------------------------
# Python diagnostics
# ---------------------------------------------------------------------------


class TestDiagnosePython:
    @staticmethod
    def _py012_project(tmp_path):
        (tmp_path / "pyproject.toml").write_text(
            '[build-system]\nrequires = ["setuptools"]\n'
            'build-backend = "setuptools.build_meta"\n'
            '[project]\nname = "demo-pkg"\nversion = "1.2.0"\n'
            'requires-python = ">=3.12"\n'
        )
        dist = tmp_path / "dist"
        dist.mkdir()
        return dist

    def test_py012_ignores_non_distributions_and_normalized_project_artifacts(self, tmp_path):
        dist = self._py012_project(tmp_path)
        preserved = [".gitignore", "notes.txt", "not-an-archive.whl",
                     "demo_pkg-1.2.0-py3-none-any.whl", "demo-pkg-1.2.0.tar.gz"]
        for name in preserved:
            (dist / name).write_text("preserve")
        issues = _diagnose_python(tmp_path, auto_fix=True)
        assert not any(issue.code == "PY012" for issue in issues)
        assert all((dist / name).read_text() == "preserve" for name in preserved)

    def test_py012_removes_only_other_well_formed_distributions(self, tmp_path):
        dist = self._py012_project(tmp_path)
        preserved = [".gitignore", "notes.txt", "demo_pkg-1.2.0-py3-none-any.whl"]
        stale = ["other-1.0-py3-none-any.whl", "other-pkg-2.0.tar.gz"]
        for name in [*preserved, *stale]:
            (dist / name).write_text("fixture")
        reported = _diagnose_python(tmp_path, auto_fix=False)
        issue = next(issue for issue in reported if issue.code == "PY012")
        assert all(name in issue.detail for name in stale)
        assert all(name not in issue.detail for name in preserved)
        fixed = _diagnose_python(tmp_path, auto_fix=True)
        assert any(issue.code == "PY012" and issue.fixed for issue in fixed)
        assert all((dist / name).is_file() for name in preserved)
        assert all(not (dist / name).exists() for name in stale)

    def test_py012_never_cleans_a_symlinked_dist(self, tmp_path):
        dist = self._py012_project(tmp_path)
        dist.rmdir()
        external = tmp_path / "external"
        external.mkdir()
        artifact = external / "other-1.0-py3-none-any.whl"
        artifact.write_text("preserve")
        dist.symlink_to(external, target_is_directory=True)
        issues = _diagnose_python(tmp_path, auto_fix=True)
        assert not any(issue.code == "PY012" for issue in issues)
        assert artifact.read_text() == "preserve"

    def test_no_pyproject(self, tmp_path):
        issues = _diagnose_python(tmp_path)
        assert issues == []

    def test_only_requirements_txt(self, tmp_path):
        (tmp_path / "requirements.txt").write_text("click\n")
        issues = _diagnose_python(tmp_path)
        assert any(i.code == "PY001" for i in issues)

    def test_missing_build_system(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\n')
        issues = _diagnose_python(tmp_path, auto_fix=True)
        py002 = [i for i in issues if i.code == "PY002"]
        assert len(py002) == 1
        assert py002[0].fixed is True
        content = (tmp_path / "pyproject.toml").read_text()
        assert "[build-system]" in content
        assert "setuptools" in content

    def test_missing_build_system_no_fix(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\n')
        issues = _diagnose_python(tmp_path, auto_fix=False)
        py002 = [i for i in issues if i.code == "PY002"]
        assert len(py002) == 1
        assert py002[0].fixed is False
        content = (tmp_path / "pyproject.toml").read_text()
        assert "[build-system]" not in content

    def test_deprecated_license_classifier(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text(
            '[build-system]\nrequires = ["setuptools"]\nbuild-backend = "setuptools.build_meta"\n\n'
            '[project]\nname = "x"\nversion = "0.1.0"\n'
            "classifiers = [\n"
            '    "Development Status :: 3 - Alpha",\n'
            '    "License :: OSI Approved :: MIT License",\n'
            "]\n"
        )
        issues = _diagnose_python(tmp_path, auto_fix=True)
        py003 = [i for i in issues if i.code == "PY003"]
        assert len(py003) == 1
        assert py003[0].fixed is True
        content = (tmp_path / "pyproject.toml").read_text()
        assert "License :: OSI Approved" not in content
        assert "Development Status" in content

    def test_broken_backend(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text(
            '[build-system]\nrequires = ["setuptools"]\n'
            'build-backend = "setuptools.backends._legacy"\n\n'
            '[project]\nname = "x"\n'
        )
        issues = _diagnose_python(tmp_path, auto_fix=True)
        py004 = [i for i in issues if i.code == "PY004"]
        assert len(py004) == 1
        assert py004[0].fixed is True
        content = (tmp_path / "pyproject.toml").read_text()
        assert "setuptools.build_meta" in content
        assert "setuptools.backends._legacy" not in content

    def test_license_table_format(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text(
            '[build-system]\nrequires = ["setuptools"]\nbuild-backend = "setuptools.build_meta"\n\n'
            '[project]\nname = "x"\n'
            'license = {text = "MIT"}\n'
        )
        issues = _diagnose_python(tmp_path, auto_fix=True)
        py005 = [i for i in issues if i.code == "PY005"]
        assert len(py005) == 1
        assert py005[0].fixed is True
        content = (tmp_path / "pyproject.toml").read_text()
        assert 'license = "MIT"' in content

    def test_duplicate_authors(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text(
            '[build-system]\nrequires = ["setuptools"]\nbuild-backend = "setuptools.build_meta"\n\n'
            '[project]\nname = "x"\n'
            "authors = [\n"
            '    {name = "Alice", email = "a@b.com"},\n'
            '    {name = "Alice", email = "a@b.com"},\n'
            "]\n"
        )
        issues = _diagnose_python(tmp_path, auto_fix=True)
        py006 = [i for i in issues if i.code == "PY006"]
        assert len(py006) == 1
        assert py006[0].fixed is True
        content = (tmp_path / "pyproject.toml").read_text()
        assert content.count('{name = "Alice"') == 1

    def test_missing_requires_python(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text(
            '[build-system]\nrequires = ["setuptools"]\nbuild-backend = "setuptools.build_meta"\n\n'
            '[project]\nname = "x"\nversion = "0.1.0"\n'
        )
        issues = _diagnose_python(tmp_path, auto_fix=True)
        py007 = [i for i in issues if i.code == "PY007"]
        assert len(py007) == 1
        assert py007[0].fixed is True
        content = (tmp_path / "pyproject.toml").read_text()
        assert "requires-python" in content

    def test_healthy_project(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text(
            '[build-system]\nrequires = ["setuptools"]\nbuild-backend = "setuptools.build_meta"\n\n'
            '[project]\nname = "x"\nversion = "0.1.0"\n'
            'requires-python = ">=3.8"\n'
            'license = "MIT"\n'
            'authors = [\n    {name = "Alice", email = "a@b.com"},\n]\n'
            'classifiers = [\n    "Development Status :: 3 - Alpha",\n]\n'
        )
        issues = _diagnose_python(tmp_path)
        assert all(i.severity != "error" for i in issues)

    def test_string_format_authors(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text(
            '[build-system]\nrequires = ["setuptools"]\nbuild-backend = "setuptools.build_meta"\n\n'
            '[project]\nname = "x"\nversion = "0.1.0"\n'
            "authors = [\n"
            '    "Tom Sapletta <tom@sapletta.com>",\n'
            "]\n"
        )
        issues = _diagnose_python(tmp_path, auto_fix=True)
        py009 = [i for i in issues if i.code == "PY009"]
        assert len(py009) == 1
        assert py009[0].fixed is True
        content = (tmp_path / "pyproject.toml").read_text()
        assert '{name = "Tom Sapletta", email = "tom@sapletta.com"}' in content
        assert '<tom@sapletta.com>"' not in content  # old string format removed

    def _version_project(self, tmp_path, pyproject_version, file_version):
        (tmp_path / "pyproject.toml").write_text(
            '[build-system]\nrequires = ["setuptools"]\nbuild-backend = "setuptools.build_meta"\n\n'
            f'[project]\nname = "x"\nversion = "{pyproject_version}"\nrequires-python = ">=3.9"\n'
        )
        (tmp_path / "VERSION").write_text(f"{file_version}\n")

    def test_py011_syncs_forward_when_version_file_is_ahead(self, tmp_path):
        """Partially applied bump (VERSION ahead of pyproject) must recover forward.

        Syncing down would revert the bump and make the next publish collide
        with an already-released version.
        """
        self._version_project(tmp_path, "0.1.35", "0.1.36")
        issues = _diagnose_python(tmp_path, auto_fix=True)
        py011 = [i for i in issues if i.code == "PY011"]
        assert len(py011) == 1
        assert py011[0].fixed is True
        assert "0.1.36" in py011[0].fix_description
        assert 'version = "0.1.36"' in (tmp_path / "pyproject.toml").read_text()
        assert (tmp_path / "VERSION").read_text().strip() == "0.1.36"

    def test_py011_syncs_others_up_to_pyproject(self, tmp_path):
        self._version_project(tmp_path, "0.2.0", "0.1.9")
        issues = _diagnose_python(tmp_path, auto_fix=True)
        py011 = [i for i in issues if i.code == "PY011"]
        assert len(py011) == 1
        assert py011[0].fixed is True
        assert (tmp_path / "VERSION").read_text().strip() == "0.2.0"
        assert 'version = "0.2.0"' in (tmp_path / "pyproject.toml").read_text()

    def test_py011_no_fix_leaves_files_alone(self, tmp_path):
        self._version_project(tmp_path, "0.1.35", "0.1.36")
        issues = _diagnose_python(tmp_path, auto_fix=False)
        py011 = [i for i in issues if i.code == "PY011"]
        assert len(py011) == 1
        assert py011[0].fixed is False
        assert 'version = "0.1.35"' in (tmp_path / "pyproject.toml").read_text()
        assert (tmp_path / "VERSION").read_text().strip() == "0.1.36"

    @pytest.mark.parametrize("auto_fix", [False, True])
    @pytest.mark.parametrize("file_version", ["2.2.59", "2.2.58"])
    def test_py011_preserves_dynamic_version_fallback(
        self, tmp_path, auto_fix, file_version
    ):
        self._version_project(tmp_path, "2.2.59", file_version)
        package = tmp_path / "x"
        package.mkdir()
        initializer = package / "__init__.py"
        content = (
            "from importlib.metadata import version, PackageNotFoundError\n"
            "try:\n"
            "    __version__ = version('x')\n"
            "except PackageNotFoundError:\n"
            "    __version__ = 'unknown'\n"
            "raise RuntimeError('doctor must never execute this module')\n"
        )
        initializer.write_text(content)

        issues = _diagnose_python(tmp_path, auto_fix=auto_fix)

        py011 = [i for i in issues if i.code == "PY011"]
        assert len(py011) == int(file_version != "2.2.59")
        assert initializer.read_text() == content
        assert (tmp_path / "VERSION").read_text().strip() == (
            "2.2.59" if auto_fix else file_version
        )

    @pytest.mark.parametrize("auto_fix", [False, True])
    def test_py011_syncs_static_literal_without_rewriting_nested_versions(
        self, tmp_path, auto_fix
    ):
        self._version_project(tmp_path, "2.2.59", "2.2.59")
        package = tmp_path / "x"
        package.mkdir()
        initializer = package / "__init__.py"
        content = "__version__ = '2.2.58'\ndef nested():\n    __version__ = 'vendor'\n"
        initializer.write_text(content)

        py011 = [
            i for i in _diagnose_python(tmp_path, auto_fix=auto_fix) if i.code == "PY011"
        ]

        assert len(py011) == 1
        assert py011[0].fixed is auto_fix
        expected = content.replace("'2.2.58'", '"2.2.59"') if auto_fix else content
        assert initializer.read_text() == expected

    @staticmethod
    def _py013_project(tmp_path, publish_command):
        (tmp_path / "pyproject.toml").write_text(
            '[build-system]\nrequires = ["setuptools"]\n'
            'build-backend = "setuptools.build_meta"\n\n'
            '[project]\nname = "demo-pkg"\nversion = "1.2.3"\n'
            'requires-python = ">=3.10"\nlicense = "MIT"\n'
        )
        (tmp_path / "goal.yaml").write_text(
            "strategies:\n  python:\n    publish: " + publish_command + "\n"
        )

    def test_py013_rejects_missing_skip_existing_without_fix(self, tmp_path):
        self._py013_project(
            tmp_path, "twine upload dist/demo-pkg-{version}*"
        )

        issues = _diagnose_python(tmp_path, auto_fix=False)

        py013 = [issue for issue in issues if issue.code == "PY013"]
        assert len(py013) == 1
        assert py013[0].fixed is False
        assert "--skip-existing" in py013[0].detail

    def test_py013_adds_skip_existing_during_auto_fix(self, tmp_path):
        self._py013_project(
            tmp_path, "twine upload dist/demo-pkg-{version}*"
        )

        issues = _diagnose_python(tmp_path, auto_fix=True)

        py013 = [issue for issue in issues if issue.code == "PY013"]
        assert len(py013) == 1
        assert py013[0].fixed is True
        assert (
            "publish: twine upload --skip-existing dist/demo_pkg-{version}*"
            in (tmp_path / "goal.yaml").read_text()
        )

    def test_py013_repairs_wrong_package_and_missing_flag(self, tmp_path):
        self._py013_project(tmp_path, "twine upload dist/goal-{version}*")

        issues = _diagnose_python(tmp_path, auto_fix=True)

        py013 = [issue for issue in issues if issue.code == "PY013"]
        assert len(py013) == 1
        assert py013[0].fixed is True
        assert (
            "publish: twine upload --skip-existing dist/demo_pkg-{version}*"
            in (tmp_path / "goal.yaml").read_text()
        )

    def test_py013_accepts_safe_custom_twine_options(self, tmp_path):
        self._py013_project(
            tmp_path,
            "python -m twine upload --repository testpypi --skip-existing "
            "dist/demo_pkg-{version}*",
        )

        issues = _diagnose_python(tmp_path, auto_fix=False)

        assert not any(issue.code == "PY013" for issue in issues)

    def test_py013_rejects_hyphenated_glob_that_matches_no_wheel(self, tmp_path):
        # demo-pkg builds demo_pkg-1.2.3-py3-none-any.whl: a `demo-pkg-` glob
        # uploads nothing (or only an old-style sdist).
        self._py013_project(
            tmp_path, "twine upload --skip-existing dist/demo-pkg-{version}*"
        )

        issues = _diagnose_python(tmp_path, auto_fix=True)

        assert any(issue.code == "PY013" and issue.fixed for issue in issues)
        assert (
            "publish: twine upload --skip-existing dist/demo_pkg-{version}*"
            in (tmp_path / "goal.yaml").read_text()
        )

    def test_py013_auto_fix_preserves_non_python_publishers(self, tmp_path):
        self._py013_project(
            tmp_path, "twine upload dist/wrong-{version}*"
        )
        goal_yaml = tmp_path / "goal.yaml"
        goal_yaml.write_text(
            goal_yaml.read_text()
            + "  nodejs:\n    publish: npm publish\n"
            + "  rust:\n    publish: cargo publish\n"
        )

        issues = _diagnose_python(tmp_path, auto_fix=True)

        assert any(issue.code == "PY013" and issue.fixed for issue in issues)
        content = goal_yaml.read_text()
        assert "twine upload --skip-existing dist/demo_pkg-{version}*" in content
        assert "publish: npm publish" in content
        assert "publish: cargo publish" in content


# ---------------------------------------------------------------------------
# Node.js diagnostics
# ---------------------------------------------------------------------------


class TestDiagnoseNodejs:
    def test_no_package_json(self, tmp_path):
        assert _diagnose_nodejs(tmp_path) == []

    def test_invalid_json(self, tmp_path):
        (tmp_path / "package.json").write_text("{invalid")
        issues = _diagnose_nodejs(tmp_path)
        assert any(i.code == "JS001" for i in issues)

    def test_missing_version(self, tmp_path):
        (tmp_path / "package.json").write_text('{"name": "x"}')
        issues = _diagnose_nodejs(tmp_path, auto_fix=True)
        js003 = [i for i in issues if i.code == "JS003"]
        assert len(js003) == 1
        assert js003[0].fixed is True
        data = json.loads((tmp_path / "package.json").read_text())
        assert data["version"] == "0.1.0"

    def test_missing_test_script(self, tmp_path):
        (tmp_path / "package.json").write_text('{"name": "x", "version": "1.0.0"}')
        issues = _diagnose_nodejs(tmp_path)
        assert any(i.code == "JS004" for i in issues)

    def test_no_test_specified(self, tmp_path):
        (tmp_path / "package.json").write_text(
            '{"name": "x", "version": "1.0.0", "scripts": {"test": "echo \\"Error: no test specified\\" && exit 1"}}'
        )
        issues = _diagnose_nodejs(tmp_path)
        assert any(i.code == "JS004" for i in issues)

    def test_healthy_nodejs(self, tmp_path):
        (tmp_path / "package.json").write_text(
            '{"name": "x", "version": "1.0.0", "main": "index.js", "scripts": {"test": "jest"}}'
        )
        issues = _diagnose_nodejs(tmp_path)
        assert not any(i.severity == "error" for i in issues)


# ---------------------------------------------------------------------------
# Rust diagnostics
# ---------------------------------------------------------------------------


class TestDiagnoseRust:
    def test_no_cargo(self, tmp_path):
        assert _diagnose_rust(tmp_path) == []

    def test_missing_package(self, tmp_path):
        (tmp_path / "Cargo.toml").write_text("[dependencies]\n")
        issues = _diagnose_rust(tmp_path)
        assert any(i.code == "RS001" for i in issues)

    def test_missing_edition(self, tmp_path):
        (tmp_path / "Cargo.toml").write_text(
            '[package]\nname = "x"\nversion = "0.1.0"\n'
        )
        issues = _diagnose_rust(tmp_path)
        assert any(i.code == "RS002" for i in issues)


# ---------------------------------------------------------------------------
# Go diagnostics
# ---------------------------------------------------------------------------


class TestDiagnoseGo:
    def test_no_gomod(self, tmp_path):
        assert _diagnose_go(tmp_path) == []

    def test_invalid_gomod(self, tmp_path):
        (tmp_path / "go.mod").write_text("invalid content")
        issues = _diagnose_go(tmp_path)
        assert any(i.code == "GO001" for i in issues)

    def test_missing_gosum(self, tmp_path):
        (tmp_path / "go.mod").write_text(
            "module example.com/x\n\nrequire github.com/pkg v1.0.0\n"
        )
        issues = _diagnose_go(tmp_path)
        assert any(i.code == "GO002" for i in issues)


# ---------------------------------------------------------------------------
# Ruby diagnostics
# ---------------------------------------------------------------------------


class TestDiagnoseRuby:
    def test_no_gemfile(self, tmp_path):
        assert _diagnose_ruby(tmp_path) == []

    def test_missing_lock(self, tmp_path):
        (tmp_path / "Gemfile").write_text("source 'https://rubygems.org'\n")
        issues = _diagnose_ruby(tmp_path)
        assert any(i.code == "RB001" for i in issues)


# ---------------------------------------------------------------------------
# PHP diagnostics
# ---------------------------------------------------------------------------


class TestDiagnosePhp:
    def test_no_composer(self, tmp_path):
        assert _diagnose_php(tmp_path) == []

    def test_invalid_json(self, tmp_path):
        (tmp_path / "composer.json").write_text("{bad")
        issues = _diagnose_php(tmp_path)
        assert any(i.code == "PHP001" for i in issues)

    def test_missing_autoload(self, tmp_path):
        (tmp_path / "composer.json").write_text('{"name": "vendor/x"}')
        issues = _diagnose_php(tmp_path)
        assert any(i.code == "PHP002" for i in issues)


# ---------------------------------------------------------------------------
# .NET diagnostics
# ---------------------------------------------------------------------------


class TestDiagnoseDotnet:
    def test_no_csproj(self, tmp_path):
        assert _diagnose_dotnet(tmp_path) == []

    def test_missing_target_framework(self, tmp_path):
        (tmp_path / "App.csproj").write_text(
            '<Project Sdk="Microsoft.NET.Sdk"></Project>'
        )
        issues = _diagnose_dotnet(tmp_path)
        assert any(i.code == "NET001" for i in issues)


# ---------------------------------------------------------------------------
# Java diagnostics
# ---------------------------------------------------------------------------


class TestDiagnoseJava:
    def test_no_build_file(self, tmp_path):
        issues = _diagnose_java(tmp_path)
        assert all(i.severity == "info" for i in issues)

    def test_missing_model_version(self, tmp_path):
        (tmp_path / "pom.xml").write_text("<project></project>")
        issues = _diagnose_java(tmp_path)
        assert any(i.code == "JV001" for i in issues)


# ---------------------------------------------------------------------------
# diagnose_project (dispatcher)
# ---------------------------------------------------------------------------


class TestDiagnoseProject:
    def test_unknown_type(self, tmp_path):
        report = diagnose_project(tmp_path, "unknown_lang")
        assert report.issues == []

    def test_python_dispatch(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\n')
        report = diagnose_project(tmp_path, "python", auto_fix=False)
        assert any(i.code == "PY002" for i in report.issues)


# ---------------------------------------------------------------------------
# diagnose_and_report (with output)
# ---------------------------------------------------------------------------


class TestDiagnoseAndReport:
    def test_prints_report(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\n')
        report = diagnose_and_report(tmp_path, "python", auto_fix=False)
        assert report.has_problems

    def test_healthy_project(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text(
            '[build-system]\nrequires = ["setuptools"]\nbuild-backend = "setuptools.build_meta"\n\n'
            '[project]\nname = "x"\nversion = "0.1.0"\nrequires-python = ">=3.8"\n'
            'license = "MIT"\nauthors = [{name = "A", email = "a@b.com"}]\n'
            'classifiers = ["Development Status :: 3 - Alpha"]\n'
        )
        report = diagnose_and_report(tmp_path, "python")
        assert not report.has_problems


# ---------------------------------------------------------------------------
# CLI: goal doctor
# ---------------------------------------------------------------------------


class TestDoctorCommand:
    def test_doctor_help(self):
        runner = CliRunner()
        result = runner.invoke(main, ["doctor", "--help"])
        assert result.exit_code == 0
        assert "Diagnose and auto-fix" in result.output

    def test_doctor_empty_dir(self, tmp_path):
        runner = CliRunner()
        result = runner.invoke(main, ["doctor", "--path", str(tmp_path)])
        assert result.exit_code == 0
        assert "No known project types" in result.output

    def test_doctor_finds_python_issues(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text(
            '[project]\nname = "x"\n'
            'classifiers = [\n    "License :: OSI Approved :: MIT License",\n]\n'
        )
        runner = CliRunner()
        result = runner.invoke(main, ["doctor", "--path", str(tmp_path)])
        assert result.exit_code == 0
        assert "PY002" in result.output or "PY003" in result.output

    def test_doctor_no_fix(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\n')
        runner = CliRunner()
        result = runner.invoke(main, ["doctor", "--path", str(tmp_path)])
        assert result.exit_code == 0
        content = (tmp_path / "pyproject.toml").read_text()
        assert "[build-system]" not in content  # should NOT have been fixed

    def test_doctor_with_fix(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\n')
        runner = CliRunner()
        result = runner.invoke(main, ["doctor", "--fix", "--path", str(tmp_path)])
        assert result.exit_code == 0
        content = (tmp_path / "pyproject.toml").read_text()
        assert "[build-system]" in content  # should have been fixed
        assert "FIXED" in result.output or "auto-fixed" in result.output


@pytest.mark.parametrize("content", [
    '[workspace]\nmembers = ["crates/*"]\nresolver = "2"\n',
    '[workspace.package]\nversion = "0.2.1"\nedition = "2021"\n',
])
def test_virtual_rust_workspace_needs_no_package_or_edition(tmp_path, content):
    (tmp_path / "Cargo.toml").write_text(content)
    assert _diagnose_rust(tmp_path) == []


def test_invalid_workspace_toml_is_reported(tmp_path):
    (tmp_path / "Cargo.toml").write_text('[workspace]\nmembers = [broken\n')
    issues = _diagnose_rust(tmp_path)
    assert [issue.code for issue in issues] == ["RS003"]


def test_rust_edition_must_belong_to_package(tmp_path):
    (tmp_path / "Cargo.toml").write_text(
        '[package]\nname = "x"\nversion = "0.1.0"\n'
        '[dependencies]\nedition-helper = "1"\n'
    )
    assert any(issue.code == "RS002" for issue in _diagnose_rust(tmp_path))
