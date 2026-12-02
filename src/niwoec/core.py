"""Small typed contracts and analysis functions for niwoec."""

import ast
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class NiwoecError(Exception):
    """Base class for expected user-facing errors."""


class InputError(NiwoecError):
    """Invalid or unreadable input."""


def enforce_coverage(
    minimum: float, report_path: Path = Path("coverage.xml")
) -> None:
    """Require a Cobertura XML report to meet the requested line coverage."""
    if not report_path.is_file():
        raise InputError(f"coverage report not found: {report_path}")
    try:
        root = ET.parse(report_path).getroot()
        covered = float(root.attrib["line-rate"]) * 100
    except (ET.ParseError, KeyError, TypeError, ValueError) as exc:
        raise InputError(f"invalid coverage report: {report_path}") from exc
    if covered < minimum:
        raise InputError(
            f"coverage {covered:.2f}% is below required {minimum:.2f}%"
        )


@dataclass(frozen=True)
class Config:
    """Runtime thresholds."""

    max_function_lines: int = 40
    untested_severity: str = "warning"


_NETWORK_CALLS = {
    "get",
    "post",
    "put",
    "patch",
    "delete",
    "request",
    "urlopen",
    "fetch",
}


@dataclass(frozen=True)
class Finding:
    """A deterministic source-code finding."""

    finding_id: str
    rule_id: str
    severity: str
    message: str
    file: str
    line: int


@dataclass(frozen=True)
class ScanReport:
    """Placeholder-function findings."""

    findings: tuple[Finding, ...]


@dataclass(frozen=True)
class MapReport:
    """Requirement-to-file links."""

    links: tuple[tuple[str, str], ...]
    requirements: tuple[str, ...] = ()


@dataclass(frozen=True)
class VerifyReport:
    """Requirements referenced by tests."""

    pinned: tuple[str, ...]


@dataclass(frozen=True)
class ReviewReport:
    """Maintainability findings."""

    findings: tuple[Finding, ...]


@dataclass(frozen=True)
class Verdict:
    """One requirement's result."""

    requirement_id: str
    mapped: bool
    tested: bool
    satisfied: bool
    status: str
    severity: str
    guidance: str
    findings: tuple[str, ...]


@dataclass(frozen=True)
class VerdictReport:
    """Combined verification result."""

    verdicts: tuple[Verdict, ...]


@dataclass(frozen=True)
class DynamicReport:
    """Results from an explicitly requested bounded local test run."""

    status: str
    passed: int
    failed: int
    duration_seconds: float
    output: str


@dataclass(frozen=True)
class DeepReport:
    """Bounded dynamic and mutation evidence for trusted local projects."""

    baseline: DynamicReport
    mutants: int
    killed: int
    survived: int
    timed_out: int


@dataclass(frozen=True)
class UpgradeReport:
    """Result of installing a validated local distribution artifact."""

    artifact: str
    version: str
    status: str
    output: str


def _artifact_version(artifact: Path) -> str:
    """Read the package version from a local wheel or source archive."""
    if not artifact.is_file():
        raise InputError(f"upgrade artifact not found: {artifact}")
    try:
        if artifact.suffix == ".whl":
            with zipfile.ZipFile(artifact) as archive:
                metadata_name = next(
                    name
                    for name in archive.namelist()
                    if name.endswith("METADATA")
                )
                metadata = archive.read(metadata_name).decode()
        elif artifact.name.endswith(".tar.gz"):
            with tarfile.open(artifact, "r:gz") as archive:
                pyproject_name = next(
                    name
                    for name in archive.getnames()
                    if name.endswith("/pyproject.toml")
                )
                member = archive.extractfile(pyproject_name)
                if member is None:
                    raise InputError(f"missing pyproject metadata: {artifact}")
                metadata = member.read().decode()
        else:
            raise InputError("upgrade requires a .whl or .tar.gz artifact")
    except (
        OSError,
        StopIteration,
        UnicodeError,
        zipfile.BadZipFile,
        tarfile.TarError,
    ) as exc:
        raise InputError(f"invalid upgrade artifact: {artifact}") from exc
    match = re.search(
        r"^Version:\s*(\S+)$", metadata, re.MULTILINE
    ) or re.search(
        r'^version\s*=\s*["\']([^"\']+)["\']$', metadata, re.MULTILINE
    )
    if match is None:
        raise InputError(f"version metadata not found: {artifact}")
    return match.group(1)


def upgrade_local(artifact: Path) -> UpgradeReport:
    """Install a local artifact without contacting package indexes."""
    version = _artifact_version(artifact)
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-index",
            "--upgrade",
            str(artifact),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    return UpgradeReport(
        str(artifact),
        version,
        "installed" if result.returncode == 0 else "failed",
        (result.stdout + result.stderr).strip(),
    )


def dynamic_test(
    tests: Path,
    project: Path,
    timeout_seconds: int = 30,
    max_tests: int = 1000,
) -> DynamicReport:
    """Run up to the configured number of local pytest tests with a timeout."""
    if not tests.exists():
        raise InputError(f"test path not found: {tests}")
    try:
        collected = subprocess.run(
            [
                sys.executable,
                "-m",
                "pytest",
                "--collect-only",
                "-q",
                str(tests),
            ],
            cwd=project,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise InputError(
            f"test collection timed out after {timeout_seconds} seconds"
        ) from exc
    if collected.returncode != 0:
        raise InputError(f"test collection failed: {collected.stderr.strip()}")
    test_lines = [
        line for line in collected.stdout.splitlines() if "::" in line
    ]
    if len(test_lines) > max_tests:
        raise InputError(
            f"test count {len(test_lines)} exceeds limit {max_tests}"
        )
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", str(tests)],
            cwd=project,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        return DynamicReport("timeout", 0, 0, float(timeout_seconds), str(exc))
    summary = (
        result.stdout.splitlines()[-1] if result.stdout.splitlines() else ""
    )
    passed_match = re.search(r"(\d+) passed", summary)
    failed_match = re.search(r"(\d+) failed", summary)
    passed = int(passed_match.group(1)) if passed_match else 0
    failed = int(failed_match.group(1)) if failed_match else 0
    return DynamicReport(
        "passed" if result.returncode == 0 else "failed",
        passed,
        failed,
        0.0,
        (result.stdout + result.stderr).strip(),
    )


class _Mutation(ast.NodeTransformer):
    """Apply one deterministic mutation to an eligible AST node."""

    def __init__(self, target: int) -> None:
        self.target = target
        self.index = 0
        self.changed = False
        self.docstring_nodes: set[int] = set()

    def _eligible(self, node: ast.AST) -> bool:
        if self.changed:
            return False
        eligible = isinstance(node, (ast.BinOp, ast.Compare))
        if isinstance(node, ast.Constant):
            eligible = id(node) not in self.docstring_nodes and (
                isinstance(node.value, (bool, int, float))
                or isinstance(node.value, str)
                and bool(node.value)
            )
        if eligible and self.index == self.target:
            self.changed = True
            return True
        if eligible:
            self.index += 1
        return False

    def _visit_scope(
        self,
        node: ast.Module
        | ast.ClassDef
        | ast.FunctionDef
        | ast.AsyncFunctionDef,
    ) -> ast.AST:
        if node.body:
            first = node.body[0]
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                self.docstring_nodes.add(id(first.value))
        return self.generic_visit(node)

    def visit_Module(self, node: ast.Module) -> ast.AST:
        return self._visit_scope(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.AST:
        return self._visit_scope(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        return self._visit_scope(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        return self._visit_scope(node)

    def visit_BinOp(self, node: ast.BinOp) -> ast.AST:
        if self._eligible(node):
            replacements: dict[type[ast.operator], ast.operator] = {
                ast.Add: ast.Sub(),
                ast.Sub: ast.Add(),
                ast.Mult: ast.Add(),
                ast.Div: ast.Mult(),
            }
            node.op = replacements.get(type(node.op), ast.Sub())
            return node
        return self.generic_visit(node)

    def visit_Compare(self, node: ast.Compare) -> ast.AST:
        if self._eligible(node) and node.ops:
            replacements: dict[type[ast.cmpop], ast.cmpop] = {
                ast.Eq: ast.NotEq(),
                ast.NotEq: ast.Eq(),
                ast.Lt: ast.GtE(),
                ast.Gt: ast.LtE(),
                ast.LtE: ast.Gt(),
                ast.GtE: ast.Lt(),
            }
            node.ops[0] = replacements.get(type(node.ops[0]), ast.NotEq())
            return node
        return self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant) -> ast.AST:
        if self._eligible(node):
            if isinstance(node.value, bool):
                node.value = not node.value
            elif isinstance(node.value, (int, float)):
                node.value = 0 if node.value else 1
            elif isinstance(node.value, str) and node.value:
                node.value = node.value + "_mutated"
            return node
        return node


def deep_test(
    source: Path,
    tests: Path,
    project: Path,
    timeout_seconds: int = 30,
    max_mutants: int = 50,
) -> DeepReport:
    """Run baseline tests and a bounded deterministic mutation sample."""
    baseline = dynamic_test(tests, project, timeout_seconds)
    if baseline.status != "passed":
        return DeepReport(baseline, 0, 0, 0, int(baseline.status == "timeout"))
    files = _files(source)
    mutants = 0
    killed = 0
    survived = 0
    timed_out = 0
    with tempfile.TemporaryDirectory(prefix="niwoec-deep-") as directory:
        temporary_project = Path(directory) / "project"
        shutil.copytree(
            project,
            temporary_project,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        try:
            relative_tests = tests.resolve().relative_to(project.resolve())
        except ValueError as exc:
            raise InputError(
                "tests must be inside the dynamic project"
            ) from exc
        for file in files:
            try:
                relative_source = file.resolve().relative_to(project.resolve())
            except ValueError as exc:
                raise InputError(
                    "source must be inside the dynamic project"
                ) from exc
            try:
                original_content = file.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as exc:
                raise InputError(
                    f"cannot read mutation source {file}: {exc}"
                ) from exc
            tree = parse(file)
            for target in range(max_mutants - mutants):
                mutation = _Mutation(target)
                mutated = mutation.visit(ast.parse(ast.unparse(tree)))
                if not isinstance(mutated, ast.Module) or not mutation.changed:
                    break
                destination = temporary_project / relative_source
                destination.write_text(
                    ast.unparse(mutated) + "\n", encoding="utf-8"
                )
                # Avoid bytecode from a same-size mutated source file.
                for cache_dir in temporary_project.rglob("__pycache__"):
                    shutil.rmtree(cache_dir)
                try:
                    result = subprocess.run(
                        [
                            sys.executable,
                            "-m",
                            "pytest",
                            "-q",
                            str(relative_tests),
                        ],
                        cwd=temporary_project,
                        capture_output=True,
                        text=True,
                        timeout=timeout_seconds,
                        check=False,
                    )
                except subprocess.TimeoutExpired:
                    timed_out += 1
                else:
                    mutants += 1
                    if result.returncode == 0:
                        survived += 1
                    else:
                        killed += 1
                finally:
                    destination.write_text(original_content, encoding="utf-8")
                if mutants >= max_mutants:
                    break
            if mutants >= max_mutants:
                break
    return DeepReport(baseline, mutants, killed, survived, timed_out)


def stable_id(rule_id: str, language: str, node: ast.AST) -> str:
    """Create the stable twelve-character finding ID."""
    normalized = ast.dump(node, annotate_fields=True, include_attributes=False)
    return hashlib.sha1(
        f"{rule_id}{language}{normalized}".encode()
    ).hexdigest()[:12]


def parse(path: Path) -> ast.Module:
    """Parse one Python file."""
    try:
        return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, UnicodeError, SyntaxError) as exc:
        raise InputError(f"cannot parse {path}: {exc}") from exc


def _files(path: Path) -> list[Path]:
    return sorted(path.rglob("*.py")) if path.is_dir() else [path]


def _is_group_decorator(decorator: ast.expr) -> bool:
    """Return whether a decorator is a qualified group registration."""
    expression = (
        decorator.func if isinstance(decorator, ast.Call) else decorator
    )
    return isinstance(expression, ast.Attribute) and expression.attr == "group"


def _has_child_command(tree: ast.Module, group_name: str) -> bool:
    """Check whether a group callback has statically registered
    child commands.
    """
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name == group_name:
            continue
        for decorator in node.decorator_list:
            expression = (
                decorator.func
                if isinstance(decorator, ast.Call)
                else decorator
            )
            if (
                isinstance(expression, ast.Attribute)
                and isinstance(expression.value, ast.Name)
                and expression.value.id == group_name
                and expression.attr in {"command", "group"}
            ):
                return True
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == group_name
            and node.func.attr == "add_command"
        ):
            return True
    return False


def _stub(
    node: ast.FunctionDef | ast.AsyncFunctionDef, tree: ast.Module
) -> bool:
    """Return whether a function is an unfinished non-registration callback."""
    if any(
        _is_group_decorator(decorator) for decorator in node.decorator_list
    ) and _has_child_command(tree, node.name):
        return False
    body = [
        item
        for item in node.body
        if not (
            isinstance(item, ast.Expr)
            and isinstance(item.value, ast.Constant)
            and isinstance(item.value.value, str)
        )
    ]
    if not body or isinstance(body[0], ast.Pass):
        return True
    if (
        len(body) == 1
        and isinstance(body[0], ast.Raise)
        and isinstance(body[0].exc, ast.Call)
    ):
        return (
            isinstance(body[0].exc.func, ast.Name)
            and body[0].exc.func.id == "NotImplementedError"
        )
    return (
        len(body) == 1
        and isinstance(body[0], ast.Return)
        and (
            body[0].value is None
            or isinstance(body[0].value, ast.Constant)
            and body[0].value.value is None
        )
    )


def scan(path: Path) -> ScanReport:
    """Find empty and placeholder functions."""
    findings: list[Finding] = []
    for file in _files(path):
        tree = parse(file)
        for node in ast.walk(tree):
            if isinstance(
                node, (ast.FunctionDef, ast.AsyncFunctionDef)
            ) and _stub(node, tree):
                findings.append(
                    Finding(
                        stable_id("stub-function", "python", node),
                        "stub-function",
                        "high",
                        f"Function {node.name} is a placeholder",
                        str(file),
                        node.lineno,
                    )
                )
    return ScanReport(
        tuple(
            sorted(
                findings,
                key=lambda item: (item.file, item.line, item.finding_id),
            )
        )
    )


def map_requirements(spec: Path, source: Path) -> MapReport:
    """Link `id: description` requirements to source files."""
    try:
        lines = spec.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as exc:
        raise InputError(f"cannot read specification {spec}: {exc}") from exc
    links: list[tuple[str, str]] = []
    for line in lines:
        match = re.match(r"^\s*([A-Za-z0-9_.-]+)\s*:\s*(.+)$", line)
        if match:
            tokens = set(
                re.findall(
                    r"[A-Za-z_][A-Za-z0-9_]*", f"{match[1]} {match[2]}".lower()
                )
            )
            files = [
                (file, file.read_text(encoding="utf-8").lower())
                for file in _files(source)
            ]
            identifier_matches = [
                (file, content)
                for file, content in files
                if match[1].lower() in content
            ]
            candidates = identifier_matches or files
            for file, content in candidates:
                if identifier_matches or any(
                    token in content for token in tokens
                ):
                    links.append((match[1], str(file)))
    requirement_ids = tuple(
        match.group(1)
        for line in lines
        if (match := re.match(r"^\s*([A-Za-z0-9_.-]+)\s*:\s*(.+)$", line))
    )
    return MapReport(tuple(sorted(set(links))), requirement_ids)


def verify(spec: Path, tests: Path) -> VerifyReport:
    """Find requirement references in test names, docs, decorators, and
    markers.
    """
    try:
        requirements = [
            line.split(":", 1)[0].strip()
            for line in spec.read_text(encoding="utf-8").splitlines()
            if ":" in line
        ]
        pinned: set[str] = set()
        for file in _files(tests):
            content = file.read_text(encoding="utf-8")
            tree = ast.parse(content, filename=str(file))
            for requirement in requirements:
                if re.search(rf"\btest_{re.escape(requirement)}\b", content):
                    pinned.add(requirement)
                if re.search(rf"#\s*{re.escape(requirement)}\b", content):
                    pinned.add(requirement)
                if re.search(
                    rf"(?:requirement|frs)\s*[:=(]\s*[\"']{re.escape(requirement)}",
                    content,
                    re.I,
                ):
                    pinned.add(requirement)
                for node in ast.walk(tree):
                    if isinstance(
                        node, (ast.FunctionDef, ast.AsyncFunctionDef)
                    ):
                        docstring = ast.get_docstring(node) or ""
                        if (
                            requirement in node.name
                            or requirement in docstring
                        ):
                            pinned.add(requirement)
                        if any(
                            requirement in ast.dump(decorator)
                            for decorator in node.decorator_list
                        ):
                            pinned.add(requirement)
    except (OSError, UnicodeError) as exc:
        raise InputError(f"cannot read verification input: {exc}") from exc
    return VerifyReport(tuple(item for item in requirements if item in pinned))


def review(path: Path, config: Config) -> ReviewReport:
    """Find long functions and declared online dependencies."""
    findings: list[Finding] = []
    for file in _files(path):
        tree = parse(file)
        for node in ast.walk(tree):
            if (
                isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.end_lineno
                and node.end_lineno - node.lineno + 1
                > config.max_function_lines
            ):
                findings.append(
                    Finding(
                        stable_id("long-function", "python", node),
                        "long-function",
                        "medium",
                        f"Function {node.name} exceeds the line threshold",
                        str(file),
                        node.lineno,
                    )
                )
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if re.search(r"https?://[^\s\"']+", node.value):
                    findings.append(
                        Finding(
                            stable_id("external-url", "python", node),
                            "external-url",
                            "low",
                            "External URL requires an offline contract or "
                            "integration test",
                            str(file),
                            node.lineno,
                        )
                    )
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in _NETWORK_CALLS
            ):
                findings.append(
                    Finding(
                        stable_id("network-call", "python", node),
                        "network-call",
                        "low",
                        "Network/API call detected; validate it with an "
                        "offline contract or integration test",
                        str(file),
                        node.lineno,
                    )
                )
    return ReviewReport(
        tuple(
            sorted(
                findings,
                key=lambda item: (item.file, item.line, item.finding_id),
            )
        )
    )


def online(path: Path) -> ReviewReport:
    """Report URLs and network/API calls without contacting the network."""
    return review(path, Config(max_function_lines=2**31 - 1))


def fuse(
    mapped: MapReport,
    scanned: ScanReport,
    verified: VerifyReport,
    config: Config | None = None,
) -> VerdictReport:
    """Combine reports into independent mapping, testing, and satisfaction
    states.
    """
    settings = config or Config()
    requirements = sorted(
        set(mapped.requirements)
        | {item for item, _ in mapped.links}
        | set(verified.pinned)
    )
    verdicts = []
    for requirement in requirements:
        files = {file for item, file in mapped.links if item == requirement}
        findings = tuple(
            item.finding_id for item in scanned.findings if item.file in files
        )
        mapped_state = bool(files)
        tested_state = requirement in verified.pinned
        guidance = (
            ""
            if tested_state
            else f"Missing behavioral test reference: {requirement}; "
            f"Suggested test name: test_{requirement}_..."
        )
        status = (
            "failed"
            if findings
            else "unverified"
            if not mapped_state or not tested_state
            else "satisfied"
        )
        verdicts.append(
            Verdict(
                requirement,
                mapped_state,
                tested_state,
                status == "satisfied",
                status,
                "" if tested_state else settings.untested_severity,
                guidance,
                findings,
            )
        )
    return VerdictReport(tuple(verdicts))


def report_data(report: Any) -> dict[str, Any]:
    """Convert a report to JSON-compatible data."""
    if isinstance(report, (ScanReport, ReviewReport)):
        return {"findings": [item.__dict__ for item in report.findings]}
    if isinstance(report, MapReport):
        return {
            "links": [
                {"requirement_id": a, "file": b} for a, b in report.links
            ]
        }
    if isinstance(report, VerifyReport):
        return {"pinned": list(report.pinned)}
    if isinstance(report, VerdictReport):
        mapped = sum(item.mapped for item in report.verdicts)
        tested = sum(item.tested for item in report.verdicts)
        satisfied = sum(item.satisfied for item in report.verdicts)
        unverified = sum(
            item.status == "unverified" for item in report.verdicts
        )
        failed = sum(item.status == "failed" for item in report.verdicts)
        return {
            "summary": {
                "mapped": mapped,
                "tested": tested,
                "satisfied": satisfied,
                "unverified": unverified,
                "failed": failed,
                "findings": sum(
                    bool(item.findings) for item in report.verdicts
                ),
            },
            "verdicts": [item.__dict__ for item in report.verdicts],
        }
    if isinstance(report, DynamicReport):
        return {"dynamic": report.__dict__}
    if isinstance(report, DeepReport):
        return {
            "deep": {
                "baseline": report.baseline.__dict__,
                "mutants": report.mutants,
                "killed": report.killed,
                "survived": report.survived,
                "timed_out": report.timed_out,
            }
        }
    if isinstance(report, UpgradeReport):
        return {"upgrade": report.__dict__}
    raise TypeError(f"unsupported report {type(report).__name__}")


def render(report: Any, output_format: str) -> str:
    """Render a report in one of the supported formats."""
    data = report_data(report)
    if output_format == "json":
        return json.dumps(data, indent=2, sort_keys=True) + "\n"
    if output_format == "markdown":
        if isinstance(report, VerdictReport):
            data = report_data(report)
            lines = [
                "| Requirement | Mapped | Tested | Status | Findings |",
                "| --- | --- | --- | --- | --- |",
            ]
            lines.extend(
                f"| {item.requirement_id} | "
                f"{'Yes' if item.mapped else 'No'} | "
                f"{'Yes' if item.tested else 'No'} | {item.status.upper()} | "
                f"{item.status.upper()} | {len(item.findings)} |"
                for item in report.verdicts
            )
            guidance = [
                item.guidance for item in report.verdicts if item.guidance
            ]
            if guidance:
                lines.extend(["", *guidance])
            return "\n".join(lines) + "\n"
        return (
            "\n".join(f"- **{key}**: {value}" for key, value in data.items())
            + "\n"
        )
    if output_format == "sarif":
        return (
            json.dumps(
                {
                    "version": "2.1.0",
                    "runs": [
                        {
                            "tool": {"driver": {"name": "niwoec"}},
                            "results": data.get("findings", []),
                        }
                    ],
                },
                indent=2,
                sort_keys=True,
            )
            + "\n"
        )
    if isinstance(report, VerdictReport):
        summary = data["summary"]
        lines = [
            f"📊 {summary['mapped']} mapped | {summary['tested']} tested | "
            f"✅ {summary['satisfied']} satisfied | "
            f"🟡 {summary['unverified']} unverified | "
            f"❌ {summary['failed']} failed",
            "",
            "Requirement | Mapped | Tested | Status | Findings",
            "------------|--------|---------|--------|---------",
        ]
        symbols = {"satisfied": "✅", "unverified": "🟡", "failed": "❌"}
        lines.extend(
            f"{item.requirement_id} | {'Yes' if item.mapped else 'No'} | "
            f"{'Yes' if item.tested else 'No'} | "
            f"{symbols[item.status]} {item.status.upper()} | "
            f"{len(item.findings)}"
            for item in report.verdicts
        )
        guidance = [item.guidance for item in report.verdicts if item.guidance]
        if guidance:
            lines.extend(["", "Next actions:"])
            lines.extend(f"💡 {item}" for item in guidance)
        return "\n".join(lines) + "\n"
    return "\n".join(f"{key}: {value}" for key, value in data.items()) + "\n"
