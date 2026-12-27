# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""Contract for ``.github/workflows/dependencies.yml``: the weekly check warns by itself."""

from __future__ import annotations

import ast
import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import yaml

if TYPE_CHECKING:
    from collections.abc import Iterator

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
WORKFLOW = WORKFLOWS / "dependencies.yml"
SCRIPT = REPO_ROOT / "scripts" / "check_known_holes.py"


@pytest.fixture(scope="module")
def workflow() -> dict[Any, Any]:
    if not WORKFLOW.is_file():
        pytest.fail(".github/workflows/dependencies.yml does not exist")
    return yaml.safe_load(WORKFLOW.read_text())


def _runs(job: dict[str, Any]) -> str:
    """Every ``run:`` script of a job, with continued lines joined."""
    text = "\n".join(step["run"] for step in job["steps"] if "run" in step)
    return re.sub(r"\\\n\s*", " ", text)


def _walk(node: Any) -> Iterator[tuple[Any, Any]]:
    """Every key and value of the parsed file; list items carry the key ``None``."""
    items = node.items() if isinstance(node, dict) else ((None, item) for item in node)
    for key, value in items:
        yield key, value
        if isinstance(value, dict | list):
            yield from _walk(value)


def _value(node: ast.expr, names: dict[str, Any]) -> Any:
    """The value of a parsed condition; as deep as the condition, and no other syntax."""
    match node:
        case ast.Constant(value=value):
            return value
        case ast.Name(id=name):
            return names[name]
        case ast.Call(func=ast.Name(id=name), args=args):
            return names[name](*(_value(arg, names) for arg in args))
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return not _value(operand, names)
        case ast.BoolOp(op=op, values=values):
            combine = all if isinstance(op, ast.And) else any
            return combine([_value(value, names) for value in values])
        case ast.Compare(left=left, ops=[ast.Eq() | ast.NotEq() as op], comparators=[right]):
            equal = _value(left, names) == _value(right, names)
            return equal is isinstance(op, ast.Eq)
    raise AssertionError(f"unsupported syntax in the condition: {ast.dump(node)}")


def _would_run(condition: str, event: str, suite: str, holes: str) -> bool:
    """Evaluate a job ``if`` as GitHub does, for the results of the two needed jobs."""
    results = [suite, holes]
    succeeded = all(result == "success" for result in results)
    text = " ".join(condition.split()).removeprefix("${{").removesuffix("}}")
    # Without a status function GitHub adds an implicit ``success() &&``.
    if not re.search(r"\b(always|failure|cancelled|success)\(\)", text) and not succeeded:
        return False
    for pattern, replacement in (
        (r"needs\.\*\.result", "results"),
        (r"needs\.(suite|holes)\.result", r"\1"),
        (r"github\.event_name", "event"),
        (r"&&", " and "),
        (r"\|\|", " or "),
        (r"!(?!=)", " not "),
    ):
        text = re.sub(pattern, replacement, text)
    names = {
        "results": results,
        "suite": suite,
        "holes": holes,
        "event": event,
        "contains": lambda values, wanted: wanted in values,
        "always": lambda: True,
        "failure": lambda: "failure" in results,
        "success": lambda: succeeded,
        "cancelled": lambda: False,
    }
    return bool(_value(ast.parse(text.strip(), mode="eval").body, names))


def test_runs_weekly_by_hand_and_on_its_own_changes(workflow: dict[Any, Any]) -> None:
    triggers = workflow[True]  # YAML 1.1 reads the key ``on`` as True.
    assert set(triggers) == {"schedule", "workflow_dispatch", "pull_request"}
    (entry,) = triggers["schedule"]
    minute, hour, day, month, weekday = entry["cron"].split()
    assert minute.isdigit() and int(minute) != 0, "the cron must not fire on the hour"
    assert hour.isdigit()
    assert (day, month) == ("*", "*")
    assert re.fullmatch(r"[0-7]|[A-Za-z]{3}", weekday), "exactly one day a week"
    assert triggers["pull_request"]["branches"] == ["main"]
    assert set(triggers["pull_request"]["paths"]) == {
        "pyproject.toml",
        ".github/workflows/**",
        "scripts/check_known_holes.py",
    }


def test_suite_runs_pytest_on_oldest_and_newest(workflow: dict[Any, Any]) -> None:
    suite = workflow["jobs"]["suite"]
    assert set(suite["strategy"]["matrix"]["resolution"]) == {"lowest-direct", "highest"}
    assert suite["strategy"]["fail-fast"] is False
    lines = [line.strip() for line in _runs(suite).splitlines()]
    installs = [line for line in lines if line.startswith("uv pip install")]
    assert any(re.search(r"--resolution[ =]\S*\$\{\{ *matrix\.resolution", i) for i in installs)
    tests = [line for line in lines if re.match(r"(python -m )?pytest tests/", line)]
    assert tests, "the suite job never runs pytest"
    assert not any(re.search(r"[|;]", line) for line in tests), "pytest's exit code is hidden"


def test_holes_job_checks_both_resolutions_and_the_actions(workflow: dict[Any, Any]) -> None:
    runs = _runs(workflow["jobs"]["holes"])
    for resolution in ("lowest-direct", "highest"):
        assert re.search(rf"uv pip compile .*--resolution[ =]{resolution}\b", runs), resolution
    (check,) = [line for line in runs.splitlines() if "scripts/check_known_holes.py" in line]
    assert "--workflows .github/workflows" in check
    compiled = re.findall(r"uv pip compile .*(?:--output-file[ =]|-o |> *)(\S+)", runs)
    assert len(set(compiled)) == 2
    assert set(compiled) <= set(check.split()), "a compiled file is never checked"
    assert not re.search(r"[|;]", check), "the script's exit code is hidden"


@pytest.mark.parametrize("job", ["suite", "holes"])
def test_checks_are_never_skipped(workflow: dict[Any, Any], job: str) -> None:
    assert "if" not in workflow["jobs"][job]
    assert not [step for step in workflow["jobs"][job]["steps"] if "if" in step]


def test_only_the_report_job_can_write_and_only_issues(workflow: dict[Any, Any]) -> None:
    assert workflow["permissions"] == {"contents": "read"}
    writes = []
    for name, job in workflow["jobs"].items():
        scopes = job.get("permissions", {})
        # A plain string is one of the shorthands, such as ``write-all``.
        scopes = scopes if isinstance(scopes, dict) else {"all": scopes}
        writes += [(name, scope) for scope, level in scopes.items() if "write" in level]
    assert writes == [("report", "issues")]


@pytest.mark.parametrize(
    ("event", "suite", "holes", "expected"),
    [
        ("schedule", "failure", "success", True),
        ("schedule", "success", "failure", True),
        ("schedule", "cancelled", "success", True),
        ("schedule", "success", "cancelled", True),
        ("workflow_dispatch", "failure", "failure", True),
        ("schedule", "success", "success", False),
        ("pull_request", "failure", "failure", False),
        ("pull_request", "cancelled", "success", False),
    ],
)
def test_report_runs_exactly_when_it_should(
    workflow: dict[Any, Any], event: str, suite: str, holes: str, expected: bool
) -> None:
    report = workflow["jobs"]["report"]
    assert set(report["needs"]) == {"suite", "holes"}
    assert _would_run(report["if"], event, suite, holes) is expected


def test_report_keeps_one_issue_and_checks_nothing_out(workflow: dict[Any, Any]) -> None:
    report = workflow["jobs"]["report"]
    assert "Weekly dependency check failed" in str(report)
    runs = _runs(report)
    for command in ("gh issue list", "gh issue comment", "gh issue create"):
        assert command in runs
    assert not any("uses" in step for step in report["steps"])


@pytest.mark.parametrize(("open_issue", "action"), [("41", "comment"), ("", "create")])
def test_report_updates_the_open_issue_or_opens_one(
    workflow: dict[Any, Any], tmp_path: Path, open_issue: str, action: str
) -> None:
    """Run the step itself, with a fake ``gh`` that records its arguments."""
    (step,) = workflow["jobs"]["report"]["steps"]
    gh = tmp_path / "gh"
    gh.write_text(
        '#!/usr/bin/env bash\n(IFS=$\'\\t\'; echo "$*") >> "$CALLS"\n'
        'if [ "$2" = list ]; then echo "$OPEN_ISSUE"; fi\n'
    )
    gh.chmod(0o755)
    calls = tmp_path / "calls"
    env = os.environ | {
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "CALLS": str(calls),
        "OPEN_ISSUE": open_issue,
        "TITLE": step["env"]["TITLE"],
        "RUN_URL": "https://example.test/run/7",
    }
    subprocess.run(["bash", "-e", "-c", step["run"]], env=env, check=True, timeout=10)
    lookup, answer = [line.split("\t") for line in calls.read_text().splitlines()]
    assert lookup[:2] == ["issue", "list"]
    # ``--app github-actions`` finds nothing, so every failure would open a new issue.
    assert lookup[lookup.index("--author") + 1] == "github-actions[bot]"
    assert "--app" not in lookup
    target = [open_issue] if open_issue else ["--title", "Weekly dependency check failed"]
    assert answer[: 2 + len(target)] == ["issue", action, *target]
    assert "https://example.test/run/7" in answer[-1]


def test_no_failure_is_hidden_and_no_secret_is_used(workflow: dict[Any, Any]) -> None:
    pairs = list(_walk(workflow))
    keys = {key for key, _ in pairs}
    assert not keys & {"continue-on-error", "secrets"}
    expressions = re.findall(r"\$\{\{(.*?)\}\}", str(workflow), re.DOTALL)
    assert not [e for e in expressions if re.search(r"\bsecrets\b", e)]
    scripts = "\n".join(value for key, value in pairs if key == "run")
    assert not re.search(r"\$\{\{[^}]*(github\.event\.|head_ref)", scripts)


def test_actions_with_advisories_carry_a_version() -> None:
    if not SCRIPT.is_file():
        pytest.fail("scripts/check_known_holes.py does not exist")
    spec = importlib.util.spec_from_file_location("check_known_holes", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_known_holes"] = module
    spec.loader.exec_module(module)
    pins = module.read_action_pins(WORKFLOWS)
    assert all(re.fullmatch(r"[\w.-]+/[\w.-]+", name) for name in pins), sorted(pins)
    for name in ("pypa/gh-action-pypi-publish", "anthropics/claude-code-action"):
        assert pins[name], f"{name} has no '# vX.Y.Z' comment, so its advisories cannot be judged"
