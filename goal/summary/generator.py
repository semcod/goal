"""Enhanced summary generator - extracted from enhanced_summary.py."""

import re
from typing import Dict, List, Any, Optional
from collections import defaultdict
from pathlib import Path

from goal.deep_analyzer import CodeChangeAnalyzer
from goal.summary.quality_filter import SummaryQualityFilter
from goal.summary.body_formatter import CommitBodyFormatter

_SEMVER_RE = re.compile(r"^v?(\d+\.\d+\.\d+(?:[-+.][A-Za-z0-9.-]+)?)$")
_VERSION_LINE_RE = re.compile(
    r"""^(?:(?:__version__|version)\s*[:=]\s*|["']version["']\s*:\s*)["']v?(\d+\.\d+\.\d+(?:[-+.][A-Za-z0-9.-]+)?)["']\s*,?$""",
    re.IGNORECASE,
)
_COMPANION_RELEASE_FILES = {
    "changelog.md",
    "uv.lock",
    "poetry.lock",
    "cargo.lock",
    "package-lock.json",
}
_VERSION_DECL_FILES = {
    "version",
    "pyproject.toml",
    "cargo.toml",
    "package.json",
    "setup.py",
    "setup.cfg",
}


def _split_diff_by_file(diff_content: str) -> Dict[str, List[str]]:
    """Return mapping of normalized file path -> changed lines (+/- without headers)."""
    changed: Dict[str, List[str]] = {}
    current_file: Optional[str] = None
    for line in (diff_content or "").splitlines():
        if line.startswith("diff --git "):
            parts = line.split()
            if len(parts) >= 4 and parts[3].startswith("b/"):
                current_file = parts[3][2:]
                changed.setdefault(current_file, [])
            else:
                current_file = None
            continue
        if line.startswith("+++ "):
            target = line[4:].strip()
            if target.startswith("b/"):
                current_file = target[2:]
                changed.setdefault(current_file, [])
            continue
        if line.startswith("--- ") or line.startswith("@@"):
            continue
        if current_file is not None and line.startswith(("+", "-")):
            changed[current_file].append(line)
    return changed


def detect_version_only_release(
    files: List[str], diff_content: str
) -> Optional[str]:
    """Return target version (or ``""``) if changes are strictly a version bump.

    Returns ``None`` when any changed file or changed hunk line is not a
    version declaration (or companion release metadata like ``CHANGELOG.md`` /
    lockfiles paired with at least one real version file change).
    """
    clean_files = [f.strip().lstrip("./") for f in (files or []) if f and f.strip()]
    if not clean_files:
        return None
    diff_map = _split_diff_by_file(diff_content)
    version_files_seen = 0
    added_versions: set[str] = set()

    for relpath in clean_files:
        name = Path(relpath).name.lower()
        if name in _COMPANION_RELEASE_FILES:
            continue
        is_decl = name in _VERSION_DECL_FILES or name in {"__init__.py", "_version.py", "version.py"}
        if not is_decl:
            return None
        file_changes = diff_map.get(relpath)
        if file_changes is None:
            # Fall back to matching by basename only if unique in diff_map
            matches = [v for k, v in diff_map.items() if Path(k).name == Path(relpath).name]
            file_changes = matches[0] if len(matches) == 1 else []
        if not file_changes:
            return None
        for line in file_changes:
            sign, body = line[0], line[1:].strip()
            if not body:
                continue
            if name == "version":
                m = _SEMVER_RE.match(body)
            else:
                m = _VERSION_LINE_RE.match(body)
            if not m:
                return None
            if sign == "+":
                added_versions.add(m.group(1))
        version_files_seen += 1

    if version_files_seen == 0:
        return None
    if len(added_versions) == 1:
        return next(iter(added_versions))
    return ""


class EnhancedSummaryGenerator:
    """Generate business-value focused commit summaries."""

    # Entity name patterns -> functional roles
    ROLE_PATTERNS = {
        # Analysis patterns
        r"_analyze_(python|js|generic)_diff": "language-specific code analyzer",
        r"CodeChangeAnalyzer": "AST-based change detector",
        r"analyze_file_diff": "diff analysis engine",
        r"aggregate_changes": "change aggregator",
        r"detect_relations": "dependency graph builder",
        # Summary patterns
        r"generate_functional_summary": "business value summarizer",
        r"generate.*message": "commit message generator",
        r"generate.*summary": "summary generator",
        r"infer_functional_value": "value inference engine",
        r"EnhancedSummaryGenerator": "enterprise changelog generator",
        # Config patterns
        r"GoalConfig": "configuration manager",
        r"load_config": "config loader",
        r"save_config": "config persistence",
        r"validate": "validation engine",
        # CLI patterns
        r"@click\.command": "CLI command",
        r"@click\.option": "CLI option",
        r"main": "entry point",
        r"push": "push workflow",
        r"commit": "commit workflow",
        # Formatter patterns
        r"format_.*result": "output formatter",
        r"MarkdownFormatter": "markdown renderer",
        # Quality patterns
        r"_calculate_complexity": "complexity analyzer",
        r"complexity": "code quality metrics",
        r"coverage": "test coverage analyzer",
    }

    # Value patterns: signature -> (capability name, business impact)
    VALUE_PATTERNS = {
        "ast_analysis": {
            "signatures": ["ast.parse", "ast.walk", "libcst", "tree-sitter", "AST"],
            "capability": "deep code analysis engine",
            "impact": "intelligent change detection",
        },
        "dependency_graph": {
            "signatures": [
                "networkx",
                "relations",
                "dependencies",
                "graph",
                "detect_relations",
            ],
            "capability": "code relationship mapping",
            "impact": "architecture understanding",
        },
        "quality_metrics": {
            "signatures": ["radon", "cyclomatic", "complexity", "coverage", "metrics"],
            "capability": "code quality metrics",
            "impact": "maintainability tracking",
        },
        "multi_language": {
            "signatures": ["_analyze_python", "_analyze_js", "language", "parser"],
            "capability": "multi-language support",
            "impact": "universal code analysis",
        },
        "config_system": {
            "signatures": ["yaml", "config", "GoalConfig", "settings"],
            "capability": "configuration management",
            "impact": "customizable workflows",
        },
        "cli_interface": {
            "signatures": ["click", "command", "option", "argument"],
            "capability": "CLI interface",
            "impact": "improved user experience",
        },
        "output_formatting": {
            "signatures": ["markdown", "format", "render", "template"],
            "capability": "output formatting",
            "impact": "readable reports",
        },
        "changelog": {
            "signatures": ["changelog", "CHANGELOG", "version", "release"],
            "capability": "changelog generation",
            "impact": "release documentation",
        },
    }

    # Generic terms to avoid in summaries
    GENERIC_TERMS = {
        "update",
        "improve",
        "enhance",
        "fix",
        "change",
        "modify",
        "cleaner",
        "better",
        "refactor",
        "cleanup",
        "misc",
    }

    def __init__(self, config: Dict[str, Any] = None):
        self.config = config or {}
        self.analyzer = CodeChangeAnalyzer()
        self.quality_filter = SummaryQualityFilter()
        self.body_formatter = CommitBodyFormatter(self.quality_filter)
        self._cache = {}

    def map_entity_to_role(self, entity_name: str) -> str:
        """Map a code entity name to its functional role."""
        for pattern, role in self.ROLE_PATTERNS.items():
            if re.search(pattern, entity_name, re.IGNORECASE):
                return role

        # Infer role from naming conventions
        if entity_name.startswith("test_"):
            return "test case"
        if entity_name.startswith("_"):
            return "internal helper"
        if entity_name.endswith("Handler"):
            return "request handler"
        if entity_name.endswith("Manager"):
            return "resource manager"
        if entity_name.endswith("Factory"):
            return "object factory"
        if entity_name.endswith("Builder"):
            return "builder pattern"
        if entity_name.endswith("Validator"):
            return "input validator"
        if entity_name.endswith("Parser"):
            return "parser"
        if entity_name.endswith("Generator"):
            return "generator"
        if entity_name.endswith("Analyzer"):
            return "analyzer"

        return entity_name  # Return as-is if no pattern matches

    @staticmethod
    def _file_stems(files: List[str]) -> List[str]:
        return [Path(f).stem.lower() for f in files]

    # Special title patterns: (stem_check, area_check) -> title
    _SPECIAL_TITLE_RULES = [
        # Analysis-related files
        (
            lambda s: "analyzer" in s or "analysis" in s,
            None,
            lambda s: (
                "intelligent code analysis pipeline"
                if any("deep" in x or "smart" in x for x in s)
                else "code analysis engine"
            ),
        ),
        # Commit-related files
        (
            lambda s: "commit" in s,
            None,
            lambda s: (
                "smart commit generation system"
                if any("smart" in x for x in s)
                else "commit message generator"
            ),
        ),
        # CLI area with CLI files
        (lambda s: "cli" in s, "cli", lambda _: "CLI interface improvements"),
    ]

    _AREA_TITLES = {
        "configuration": "configuration management system",
    }

    @staticmethod
    def _special_title_from_files(file_stems: List[str], areas: List[str]) -> str:
        # Check combined stem/area rules
        for (
            stem_check,
            area_key,
            title_fn,
        ) in EnhancedSummaryGenerator._SPECIAL_TITLE_RULES:
            if any(stem_check(s) for s in file_stems):
                if area_key is None or area_key in areas:
                    return title_fn(file_stems)

        # Check area-only rules
        for area, title in EnhancedSummaryGenerator._AREA_TITLES.items():
            if area in areas:
                return title

        return ""

    @staticmethod
    def _title_from_capabilities(capabilities: List[Dict]) -> str:
        if not capabilities:
            return ""
        cap_name = capabilities[0]["capability"]
        if len(capabilities) >= 3:
            return f"{cap_name} with {len(capabilities) - 1} supporting modules"
        return cap_name

    def detect_capabilities(
        self, files: List[str], diff_content: str
    ) -> List[Dict[str, str]]:
        """Detect capabilities from files and diff content."""
        capabilities = []
        seen = set()

        combined_text = f"{diff_content} {' '.join(files)}"

        for cap_id, cap_info in self.VALUE_PATTERNS.items():
            for sig in cap_info["signatures"]:
                if sig.lower() in combined_text.lower() and cap_id not in seen:
                    capabilities.append(
                        {
                            "id": cap_id,
                            "capability": cap_info["capability"],
                            "impact": cap_info["impact"],
                        }
                    )
                    seen.add(cap_id)
                    break

        return capabilities

    def detect_file_relations(
        self, files: List[str], diff_content: str = ""
    ) -> Dict[str, Any]:
        """Detect import/dependency relations between changed files."""
        relations = []
        file_domains = {}

        # Map files to domains
        for f in files:
            domain = self._infer_domain(f)
            file_domains[f] = domain

        # Detect imports between files
        import_pattern = r"from\s+\.?(\w+)\s+import|import\s+\.?(\w+)"

        for f in files:
            if not f.endswith(".py"):
                continue

            try:
                with open(f, "r") as fp:
                    content = fp.read()
            except Exception:
                content = self._extract_file_diff(diff_content or "", f)
                if not content:
                    continue

            imports = re.findall(import_pattern, content)
            for imp in imports:
                imp_name = imp[0] or imp[1]
                # Check if imported module is in changed files
                for other_f in files:
                    other_name = Path(other_f).stem
                    if imp_name == other_name and f != other_f:
                        relations.append(
                            {"from": Path(f).stem, "to": other_name, "type": "imports"}
                        )

        # Build relation chain
        chain = self._build_relation_chain(relations)

        return {
            "relations": relations,
            "chain": chain,
            "domains": file_domains,
            "ascii": self._render_relations_ascii(relations, files),
        }

    @staticmethod
    def _extract_file_diff(diff_content: str, filepath: str) -> str:
        """Extract only the unified diff section corresponding to filepath."""
        if not diff_content:
            return ""
        norm = filepath.lstrip("./")
        collecting = False
        lines = []
        for line in diff_content.splitlines():
            if line.startswith("diff --git "):
                collecting = line.endswith(f" b/{norm}") or f"a/{norm} " in line
            elif line.startswith("+++ ") and not collecting:
                if line == f"+++ b/{norm}" or line == f"+++ {norm}":
                    collecting = True
            elif collecting and (line.startswith("diff --git ") or line.startswith("--- a/")):
                if line.startswith("--- a/") and line != f"--- a/{norm}":
                    collecting = False
            if collecting:
                lines.append(line)
        return "\n".join(lines)

    def _infer_domain(self, filepath: str) -> str:
        """Infer domain/area from filepath."""
        path_lower = filepath.lower()

        if "test" in path_lower:
            return "test"
        if "doc" in path_lower or path_lower.endswith(".md"):
            return "docs"
        if "config" in path_lower or path_lower.endswith((".yaml", ".toml", ".json")):
            return "config"
        if "cli" in path_lower:
            return "cli"
        if "api" in path_lower:
            return "api"
        if "db" in path_lower or "model" in path_lower:
            return "data"
        if "format" in path_lower or "render" in path_lower:
            return "output"
        if "analyzer" in path_lower or "parse" in path_lower:
            return "analysis"

        return "core"

    def _build_relation_chain(self, relations: List[Dict]) -> str:
        """Build a chain representation of relations."""
        if not relations:
            return ""

        # Build adjacency
        adj = defaultdict(set)
        for r in relations:
            adj[r["from"]].add(r["to"])

        # Find roots (not imported by anyone)
        all_targets = {r["to"] for r in relations}
        all_sources = {r["from"] for r in relations}
        roots = all_sources - all_targets

        if not roots:
            roots = all_sources

        # Build chain string
        chains = []
        for root in roots:
            chain = [root]
            current = root
            visited = {root}
            while adj[current] - visited:
                next_node = sorted(adj[current] - visited)[0]
                chain.append(next_node)
                visited.add(next_node)
                current = next_node
            chains.append("→".join(chain))

        return ", ".join(chains)

    def _render_relations_ascii(self, relations: List[Dict], files: List[str]) -> str:
        """Render file relations as ASCII art (deduplicated)."""
        if not relations:
            return ""

        lines = []

        # Group by source with deduplicated targets
        by_source = defaultdict(set)  # Use set to auto-dedupe
        for r in relations:
            by_source[r["from"]].add(r["to"])

        for source, targets in sorted(by_source.items()):
            targets_list = sorted(targets)  # Sort for consistent output
            if len(targets_list) == 1:
                lines.append(f"{source}.py → {targets_list[0]}.py")
            else:
                lines.append(f"{source}.py ──┬──> {targets_list[0]}.py")
                for t in targets_list[1:-1]:
                    lines.append(f"{'':>{len(source) + 4}}├──> {t}.py")
                lines.append(f"{'':>{len(source) + 4}}└──> {targets_list[-1]}.py")

        return "\n".join(lines)

    def calculate_quality_metrics(
        self, analysis: Dict[str, Any], files: List[str]
    ) -> Dict[str, Any]:
        """Calculate quality metrics for the changes."""
        metrics = {
            "functional_coverage": 0,
            "relation_density": 0.0,
            "complexity_delta": 0,
            "test_impact": 0,
            "value_score": 0,
        }

        aggregated = analysis.get("aggregated", {})

        # Functional coverage: detected areas vs total entities
        areas = len(aggregated.get("functional_areas", []))
        total_entities = len(aggregated.get("added_entities", [])) + len(
            aggregated.get("modified_entities", [])
        )
        if total_entities > 0:
            metrics["functional_coverage"] = min(
                100, int((areas / max(total_entities, 1)) * 100 + 50)
            )

        # Relation density
        relations = analysis.get("relations", [])
        if files:
            metrics["relation_density"] = round(len(relations) / len(files), 1)

        # Complexity delta
        metrics["complexity_delta"] = aggregated.get("complexity_change", 0)

        # Test impact
        test_entities = [
            e
            for e in aggregated.get("added_entities", [])
            if e.get("name", "").startswith("test_")
        ]
        metrics["test_impact"] = len(test_entities) * 5  # 5% per test

        # Value score (composite)
        value_score = 50  # Base
        value_score += min(30, areas * 10)  # Areas
        value_score += min(10, len(relations) * 5)  # Relations
        value_score += min(10, metrics["test_impact"])  # Tests
        if metrics["complexity_delta"] < 0:
            value_score += min(
                10, abs(metrics["complexity_delta"])
            )  # Simplification bonus
        metrics["value_score"] = min(100, value_score)

        return metrics

    def generate_value_title(
        self,
        capabilities: List[Dict],
        analysis: Dict[str, Any],
        files: List[str] = None,
    ) -> str:
        """Generate a business-value focused title.

        Priority:
        1. Specific pipeline/system name if detectable
        2. Primary capability with version/qualifier
        3. Inferred functional value
        """
        files = files or []
        aggregated = analysis.get("aggregated", {})
        areas = aggregated.get("functional_areas", [])

        special_title = self._special_title_from_files(self._file_stems(files), areas)
        if special_title:
            return special_title

        capability_title = self._title_from_capabilities(capabilities)
        if capability_title:
            return capability_title

        return analysis.get("functional_value", "code improvements")

    def generate_enhanced_summary(
        self,
        files: List[str],
        diff_content: str = "",
        lines_added: int = 0,
        lines_deleted: int = 0,
    ) -> Dict[str, Any]:
        """Generate complete enhanced summary with business value focus."""
        # Dedupe files first
        files = self.quality_filter.dedupe_files(files)

        # Short-circuit strictly version-only releases so context words like
        # "dependencies" in pyproject.toml never trigger bogus refactor titles.
        version_target = detect_version_only_release(files, diff_content)
        if version_target is not None:
            title = (
                f"bump version to {version_target}" if version_target else "bump version"
            )
            detail = f"Version: {version_target}" if version_target else "Version bump"
            return {
                "title": title,
                "body": f"Release metadata\n\n{detail}\n\nfiles: {len(files)}",
                "intent": "chore",
                "is_release_bump": True,
                "capabilities": [
                    {
                        "id": "changelog",
                        "capability": "release version bump",
                        "impact": "release documentation",
                    }
                ],
                "roles": [],
                "relations": {"relations": [], "chain": "", "domains": {}, "ascii": ""},
                "metrics": {
                    "lines_added": lines_added,
                    "lines_deleted": lines_deleted,
                    "value_score": 100,
                },
                "analysis": {"aggregated": {}, "file_analyses": []},
                "files": files,
            }

        # Extract line stats from diff if not provided
        if not lines_added and not lines_deleted and diff_content:
            lines_added = diff_content.count("\n+") - diff_content.count("\n+++")
            lines_deleted = diff_content.count("\n-") - diff_content.count("\n---")

        # Run deep analysis
        analysis = self.analyzer.generate_functional_summary(files)

        # Detect capabilities and prioritize them
        capabilities = self.detect_capabilities(files, diff_content)
        capabilities = self.quality_filter.prioritize_capabilities(capabilities)

        # Detect relations and dedupe them
        relations = self.detect_file_relations(files, diff_content)
        relations["relations"] = self.quality_filter.dedupe_relations(
            relations.get("relations", [])
        )
        # Remove generic nodes, then rebuild chain and ASCII after cleaning
        relations["relations"] = self.quality_filter.filter_generic_nodes(
            relations["relations"]
        )
        relations["chain"] = self._build_relation_chain(relations["relations"])
        relations["ascii"] = self._render_relations_ascii(relations["relations"], files)

        # Calculate metrics
        metrics = self.calculate_quality_metrics(analysis, files)

        # Map entities to roles (filter noise)
        aggregated = analysis.get("aggregated", {})
        roles = []
        for entity in aggregated.get("added_entities", [])[:10]:
            name = entity.get("name", "")
            role = self.map_entity_to_role(name)

            # Skip noise entities
            if self.quality_filter.is_noise(name, role):
                continue

            if role != name:  # Only if mapped to meaningful role
                roles.append(
                    {"name": name, "role": role, "type": entity.get("type", "function")}
                )

        # Limit to top 5 after filtering
        roles = roles[:5]

        # Calculate old/new complexity for interpretable metrics
        file_analyses = analysis.get("file_analyses", [])
        old_complexity = (
            sum(
                sum(e.get("complexity", 1) for e in fa.get("removed_entities", []))
                + sum(e.get("complexity", 1) for e in fa.get("modified_entities", []))
                for fa in file_analyses
            )
            or 1
        )
        new_complexity = old_complexity + aggregated.get("complexity_change", 0)
        metrics["old_complexity"] = old_complexity
        metrics["new_complexity"] = new_complexity
        metrics["lines_added"] = lines_added
        metrics["lines_deleted"] = lines_deleted

        # Generate title
        title = self.generate_value_title(capabilities, analysis, files)

        # Build formatted output
        body = self.body_formatter.format_body(
            capabilities=capabilities,
            roles=roles,
            relations=relations,
            metrics=metrics,
            files=files,
            aggregated=aggregated,
            file_analyses=analysis.get("file_analyses", []),
        )

        # Classify intent (use line stats so refactors can't become "feat")
        intent = self.quality_filter.classify_intent_smart(
            files,
            aggregated.get("added_entities", []),
            added=lines_added,
            deleted=lines_deleted,
        )

        return {
            "title": title,
            "body": body,
            "intent": intent,
            "capabilities": capabilities,
            "roles": roles,
            "relations": relations,
            "metrics": metrics,
            "analysis": analysis,
            "files": files,  # Include deduped files for validation
        }

    def validate_summary_quality(self, title: str, body: str) -> Dict[str, Any]:
        """Validate summary against quality thresholds."""
        config = self.config.get("quality", {}).get("commit_summary", {})

        min_value_words = config.get("min_value_words", 3)
        max_generic = config.get("max_generic_terms", 0)
        required_metrics = config.get("required_metrics", 2)

        errors = []
        warnings = []

        # Check title quality
        title_words = title.lower().split()
        generic_count = sum(1 for w in title_words if w in self.GENERIC_TERMS)

        if generic_count > max_generic:
            warnings.append(f"Title contains {generic_count} generic terms")

        if len(title_words) < min_value_words:
            warnings.append(f"Title too short ({len(title_words)} words)")

        # Check metrics presence
        metric_keywords = ["complexity", "coverage", "relations", "score", "%"]
        metric_count = sum(1 for kw in metric_keywords if kw in body.lower())

        if metric_count < required_metrics:
            warnings.append(
                f"Only {metric_count} metrics found (need {required_metrics})"
            )

        return {
            "valid": len(errors) == 0,
            "errors": errors,
            "warnings": warnings,
            "score": max(0, 100 - len(errors) * 20 - len(warnings) * 10),
        }


__all__ = ["EnhancedSummaryGenerator", "detect_version_only_release"]
