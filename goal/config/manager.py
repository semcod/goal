"""Goal configuration manager - GoalConfig class and related functions."""

import os
import re
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional
from datetime import datetime

import yaml

from goal.config.constants import DEFAULT_CONFIG

logger = logging.getLogger(__name__)


class GoalConfig:
    """Manages goal.yaml configuration file."""

    CONFIG_FILENAME = "goal.yaml"

    def __init__(self, config_path: Optional[str] = None):
        """Initialize config manager.

        Args:
            config_path: Optional path to config file. If None, looks for goal.yaml
                        in current directory or parent directories.
        """
        self.config_path = self._find_config(config_path)
        self._config: Dict[str, Any] = {}
        self._loaded = False

    def _find_config(self, config_path: Optional[str] = None) -> Path:
        """Find the configuration file."""
        if config_path:
            return Path(config_path)

        # Look in current directory first
        current = Path.cwd()
        config_file = current / self.CONFIG_FILENAME
        if config_file.exists():
            return config_file

        # Look in parent directories up to git root
        git_root = self._find_git_root()
        if git_root:
            config_file = git_root / self.CONFIG_FILENAME
            if config_file.exists():
                return config_file

        # Default to current directory
        return current / self.CONFIG_FILENAME

    def _find_git_root(self) -> Optional[Path]:
        """Find the git repository root."""
        current = Path.cwd()
        while current != current.parent:
            if (current / ".git").exists():
                return current
            current = current.parent
        return None

    def exists(self) -> bool:
        """Check if config file exists."""
        return self.config_path.exists()

    def load(self) -> Dict[str, Any]:
        """Load configuration from file."""
        if self._loaded:
            return self._config

        if not self.exists():
            self._config = self._get_default_config()
        else:
            try:
                with open(self.config_path, "r", encoding="utf-8") as f:
                    loaded = yaml.safe_load(f) or {}
                # Merge with defaults to ensure all keys exist
                self._config = self._merge_configs(self._get_default_config(), loaded)
            except (OSError, yaml.YAMLError, TypeError, ValueError) as exc:
                logger.warning(
                    "Failed to load config from %s: %s", self.config_path, exc
                )
                self._config = self._get_default_config()

        self._loaded = True
        return self._config

    def reload(self) -> Dict[str, Any]:
        """Reload configuration from disk, discarding any in-memory cache."""
        self._loaded = False
        return self.load()

    def _get_default_config(self) -> Dict[str, Any]:
        """Get default configuration with auto-detected values."""
        config = DEFAULT_CONFIG.copy()
        config = self._deep_copy(config)

        # Auto-detect project info
        config["project"]["name"] = self._detect_project_name()
        config["project"]["type"] = self._detect_project_types()
        config["project"]["description"] = self._detect_description()

        # Set default scope based on project name
        if config["project"]["name"]:
            config["git"]["commit"]["scope"] = config["project"]["name"]

        # Auto-detect version files
        config["versioning"]["files"] = self._detect_version_files()

        # Update publish pattern with detected project name
        project_name = config["project"]["name"]
        if project_name:
            python_strategy = config.get("strategies", {}).get("python", {})
            if "publish" in python_strategy:
                # Wheels (always) and current sdists name the file after the
                # normalized distribution name: `fla-iot` builds `fla_iot-*`.
                python_strategy["publish"] = python_strategy["publish"].replace(
                    "{project_name}", re.sub(r"[-_.]+", "_", project_name)
                )

        return config

    def _deep_copy(self, obj: Any) -> Any:
        """Deep copy a nested dict/list structure."""
        if isinstance(obj, dict):
            return {k: self._deep_copy(v) for k, v in obj.items()}
        elif isinstance(obj, list):
            return [self._deep_copy(item) for item in obj]
        return obj

    def _merge_configs(self, base: Dict, override: Dict) -> Dict:
        """Deep merge two configurations, with override taking precedence."""
        result = self._deep_copy(base)

        for key, value in override.items():
            if (
                key in result
                and isinstance(result[key], dict)
                and isinstance(value, dict)
            ):
                result[key] = self._merge_configs(result[key], value)
            else:
                result[key] = self._deep_copy(value)

        return result

    def _detect_project_name(self) -> str:
        """Detect project name from various sources."""
        # Try pyproject.toml
        if Path("pyproject.toml").exists():
            try:
                content = Path("pyproject.toml").read_text()
                match = re.search(
                    r'^name\s*=\s*["\']([^"\']+)["\']', content, re.MULTILINE
                )
                if match:
                    return match.group(1)
            except (OSError, UnicodeDecodeError, re.error) as exc:
                logger.debug(
                    "Unable to parse project name from pyproject.toml: %s", exc
                )

        # Try package.json
        if Path("package.json").exists():
            try:
                import json

                data = json.loads(Path("package.json").read_text())
                if "name" in data:
                    return data["name"]
            except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
                logger.debug("Unable to parse project name from package.json: %s", exc)

        # Try Cargo.toml
        if Path("Cargo.toml").exists():
            try:
                content = Path("Cargo.toml").read_text()
                match = re.search(r'^name\s*=\s*"([^"]+)"', content, re.MULTILINE)
                if match:
                    return match.group(1)
            except (OSError, UnicodeDecodeError, re.error) as exc:
                logger.debug("Unable to parse project name from Cargo.toml: %s", exc)

        # Fallback to directory name
        return Path.cwd().name

    def _detect_project_types(self) -> List[str]:
        """Detect project types from files."""
        types = []

        type_files = {
            "python": ["pyproject.toml", "setup.py", "setup.cfg", "requirements.txt"],
            "nodejs": ["package.json"],
            "rust": ["Cargo.toml"],
            "go": ["go.mod"],
            "ruby": ["Gemfile"],
            "php": ["composer.json"],
            "dotnet": ["*.csproj", "*.fsproj"],
            "java": ["pom.xml", "build.gradle", "build.gradle.kts"],
        }

        for ptype, files in type_files.items():
            for file_pattern in files:
                if "*" in file_pattern:
                    if list(Path(".").glob(file_pattern)):
                        types.append(ptype)
                        break
                elif Path(file_pattern).exists():
                    types.append(ptype)
                    break

        return types

    def _detect_description(self) -> str:
        """Detect project description from various sources."""
        # Try pyproject.toml
        if Path("pyproject.toml").exists():
            try:
                content = Path("pyproject.toml").read_text()
                match = re.search(
                    r'^description\s*=\s*["\']([^"\']+)["\']', content, re.MULTILINE
                )
                if match:
                    return match.group(1)
            except (OSError, UnicodeDecodeError, re.error) as exc:
                logger.debug(
                    "Unable to parse project description from pyproject.toml: %s", exc
                )

        # Try package.json
        if Path("package.json").exists():
            try:
                import json

                data = json.loads(Path("package.json").read_text())
                if "description" in data:
                    return data["description"]
            except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
                logger.debug(
                    "Unable to parse project description from package.json: %s", exc
                )

        return ""

    def _detect_version_files(self) -> List[str]:
        """Detect version files in the project.

        Walks the tree once, pruning vendored/build directories, and records the
        *shallowest* manifest of each kind. This finds a monorepo's nested
        package (e.g. ``adapters/python/pyproject.toml``) while never targeting a
        dependency's version file under ``venv``/``site-packages`` — which would
        otherwise bump the dependency and leave the project version stalled.
        """
        skip_dirs = {
            "venv",
            ".venv",
            ".venv_test",
            "env",
            ".env",
            "site-packages",
            "node_modules",
            "build",
            "dist",
            ".git",
            ".tox",
            ".nox",
            "__pycache__",
            # tooling caches and governed runtime state: manifests and version
            # literals found here are stale snapshots or fixtures, never the
            # project's own sources (a frozen goal.yaml must never learn them)
            ".pytest_cache",
            ".mypy_cache",
            ".ruff_cache",
            ".hypothesis",
            ".subactor",
            ".worktrees",
            ".cache",
            ".idea",
            ".vscode",
            # non-project trees: their manifests are fixtures, not the project's
            "examples",
            "example",
            "samples",
            "sample",
            "templates",
            "fixtures",
            "testdata",
            "__fixtures__",
            "vendor",
            "third_party",
        }
        manifests = ("pyproject.toml", "package.json", "Cargo.toml", "setup.py")
        shallowest: Dict[str, str] = {}
        python_version_candidates: List[str] = []

        for dirpath, dirnames, filenames in os.walk("."):
            dirnames[:] = [
                d
                for d in dirnames
                if d not in skip_dirs and not d.endswith(".egg-info")
            ]
            for filename in filenames:
                rel = os.path.normpath(os.path.join(dirpath, filename))
                if filename in manifests:
                    prev = shallowest.get(filename)
                    if prev is None or rel.count(os.sep) < prev.count(os.sep):
                        shallowest[filename] = rel
                elif filename in {
                    "__init__.py",
                    "version.py",
                    "_version.py",
                    "__about__.py",
                }:
                    python_version_candidates.append(rel)

        version_files: List[str] = []
        version_path = Path("VERSION")
        if version_path.exists():
            value = version_path.read_text(encoding="utf-8").strip()
            if re.fullmatch(
                r"v?\d+\.\d+\.\d+(?:[-+.]?[0-9A-Za-z][0-9A-Za-z.-]*)?",
                value,
            ):
                version_files.append("VERSION")
        for filename in manifests:
            if filename in shallowest:
                version_files.append(f"{shallowest[filename]}:version")

        # First conventional Python carrier (shallowest, then alphabetical)
        # with a writable literal assignment. Imports and re-exports are not
        # declarations and must never replace an explicit configured source.
        for rel in sorted(
            python_version_candidates, key=lambda p: (p.count(os.sep), p)
        ):
            try:
                content = Path(rel).read_text(encoding="utf-8")
                if re.search(
                    r'^__version__\s*=\s*["\'][^"\']+["\']',
                    content,
                    re.MULTILINE,
                ):
                    version_files.append(f"{rel}:__version__")
                    break
            except (OSError, UnicodeDecodeError) as exc:
                logger.debug("Unable to scan %s for __version__: %s", rel, exc)

        if not version_files:
            version_files.append("VERSION")

        return version_files

    def save(self, config: Optional[Dict[str, Any]] = None) -> None:
        """Save configuration to file."""
        if config is not None:
            self._config = config
        elif not self._loaded:
            self.load()

        # Add header comment
        header = f"""# goal.yaml - Goal configuration file
# Generated: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
# Documentation: https://github.com/wronai/goal#configuration
#
# This file configures Goal's behavior for:
# - Version management (semver/calver)
# - Commit message generation
# - Changelog updates
# - Build/test/publish strategies
# - Registry authentication
#
# Edit this file to customize Goal's behavior for your project.

"""

        with open(self.config_path, "w", encoding="utf-8") as f:
            f.write(header)
            yaml.dump(
                self._config,
                f,
                default_flow_style=False,
                sort_keys=False,
                allow_unicode=True,
            )

    def get(self, key: str, default: Any = None) -> Any:
        """Get a configuration value by dot-notation key.

        Example: config.get('git.commit.strategy')
        """
        if not self._loaded:
            self.load()

        keys = key.split(".")
        value = self._config

        for k in keys:
            if isinstance(value, dict) and k in value:
                value = value[k]
            else:
                return default

        return value

    def set(self, key: str, value: Any) -> None:
        """Set a configuration value by dot-notation key.

        Example: config.set('git.commit.strategy', 'semantic')
        """
        if not self._loaded:
            self.load()

        keys = key.split(".")
        target = self._config

        for k in keys[:-1]:
            if k not in target:
                target[k] = {}
            target = target[k]

        target[keys[-1]] = value

    def update_from_detection(self) -> bool:
        """Update config based on current project state.

        Returns True if changes were made.
        """
        if not self._loaded:
            self.load()

        changed = False

        # Update project types
        detected_types = self._detect_project_types()
        if set(detected_types) != set(self._config.get("project", {}).get("type", [])):
            self._config["project"]["type"] = detected_types
            changed = True

        # Update version files. An explicit, non-empty ``versioning.files``
        # list is authoritative: auto-detection is a bootstrap convenience and
        # must never replace a configured projection (doing so rewrote frozen
        # goal.yaml files with cache-path garbage when the real source went
        # dynamic and a stale snapshot still carried a static literal).
        detected_files = self._detect_version_files()
        current_files = self._config.get("versioning", {}).get("files", [])
        if not current_files and detected_files:
            self._config["versioning"]["files"] = detected_files
            changed = True

        # Migrate legacy token-detection patterns that caused false positives
        from goal.validators.tokens import migrate_token_patterns

        validation_config = self._config.get("advanced", {}).get("file_validation", {})
        current_patterns = validation_config.get("token_patterns", [])
        if current_patterns:
            migrated_patterns, migrated = migrate_token_patterns(current_patterns)
            if migrated:
                self._config.setdefault("advanced", {}).setdefault(
                    "file_validation", {}
                )["token_patterns"] = migrated_patterns
                changed = True

        return changed

    def validate(self) -> List[str]:
        """Validate the configuration.

        Returns a list of validation errors (empty if valid).
        """
        if not self._loaded:
            self.load()

        errors = []

        # Check required fields
        if not self.get("project.name"):
            errors.append("project.name is required")

        # Check versioning strategy
        strategy = self.get("versioning.strategy")
        if strategy not in ["semver", "calver", "date"]:
            errors.append(f"Invalid versioning.strategy: {strategy}")

        # Check commit strategy
        commit_strategy = self.get("git.commit.strategy")
        if commit_strategy not in ["conventional", "semantic", "custom"]:
            errors.append(f"Invalid git.commit.strategy: {commit_strategy}")

        # Check version files exist
        for vfile in self.get("versioning.files", []):
            file_path = vfile.split(":")[0]
            if not Path(file_path).exists() and file_path != "VERSION":
                errors.append(f"Version file not found: {file_path}")

        return errors

    def get_commit_template(self, commit_type: str) -> str:
        """Get commit message template for a given type."""
        templates = self.get("git.commit.templates", {})
        return templates.get(commit_type, "{type}({scope}): {description}")

    def get_strategy(self, project_type: str) -> Dict[str, Any]:
        """Get build/test/publish strategy for a project type."""
        strategies = self.get("strategies", {})
        return strategies.get(project_type, {})

    def get_registry(self, registry_name: str) -> Dict[str, Any]:
        """Get registry configuration."""
        registries = self.get("registries", {})
        return registries.get(registry_name, {})

    def get_publish_fallback(self) -> Dict[str, Any]:
        """Get publishing fallback configuration (e.g. GitHub Releases)."""
        return self.get("publishing", {}).get("fallback", {}) or {}

    def should_auto_update(self) -> bool:
        """Check if config should be auto-updated."""
        return self.get("advanced.auto_update_config", True)

    def to_dict(self) -> Dict[str, Any]:
        """Return the full configuration as a dictionary."""
        if not self._loaded:
            self.load()
        return self._deep_copy(self._config)


def init_config(force: bool = False) -> GoalConfig:
    """Initialize a new goal.yaml configuration file.

    Args:
        force: If True, overwrite existing config.

    Returns:
        GoalConfig instance with the new configuration.
    """
    config = GoalConfig()

    if config.exists() and not force:
        return config

    config.load()
    config.save()

    return config


def load_config(config_path: Optional[str] = None) -> GoalConfig:
    """Load configuration from file or create default.

    Args:
        config_path: Optional path to config file.

    Returns:
        GoalConfig instance with loaded configuration.
    """
    config = GoalConfig(config_path)
    config.load()
    return config


def ensure_config(auto_update: bool = True) -> GoalConfig:
    """Ensure configuration exists and is up-to-date.

    This is the main entry point for getting configuration in Goal commands.
    It will:
    1. Create goal.yaml if it doesn't exist
    2. Load existing configuration
    3. Optionally update it based on project detection

    Args:
        auto_update: If True, update config based on detection.

    Returns:
        GoalConfig instance.
    """
    config = GoalConfig()

    if not config.exists():
        config.load()
        config.save()
    else:
        config.load()
        if auto_update and config.should_auto_update():
            if config.update_from_detection():
                config.save()

    return config
