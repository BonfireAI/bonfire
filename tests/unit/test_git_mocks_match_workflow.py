"""A git double may only stand in for a method ``GitWorkflow`` really has.

Case C9 of the correction lands contract. A ``MagicMock`` answers to every
attribute, so a test that sets ``cherry_pick`` on a git workflow double proves
code against a method that does not exist. This scan reads every test file and
names each attribute set directly on a git named object that ``GitWorkflow``
does not define.
"""

from __future__ import annotations

import ast
from pathlib import Path

from bonfire.git.workflow import GitWorkflow

_TESTS_ROOT = Path(__file__).resolve().parents[1]

# Setting these configures the mock itself; they are not methods it stands in for.
_MOCK_CONFIGURATION = frozenset({"return_value", "side_effect"})


def _is_git_double(name: str) -> bool:
    lowered = name.lower()
    return "git" in lowered and "github" not in lowered


def _attribute_sets(source: str) -> list[tuple[int, str, str]]:
    """Every ``<name>.<attr> = ...`` in *source* whose name is a git double."""
    found: list[tuple[int, str, str]] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        else:
            continue
        for target in targets:
            if (
                isinstance(target, ast.Attribute)
                and isinstance(target.value, ast.Name)
                and _is_git_double(target.value.id)
            ):
                found.append((target.lineno, target.value.id, target.attr))
    return found


def _unknown(attr: str) -> bool:
    if attr.startswith("__") or attr in _MOCK_CONFIGURATION:
        return False
    return not hasattr(GitWorkflow, attr)


def test_the_scan_catches_a_method_git_workflow_lacks() -> None:
    source = "git_workflow.cherry_pick = MagicMock()\ngit_workflow.commit = AsyncMock()\n"
    flagged = [attr for _, _, attr in _attribute_sets(source) if _unknown(attr)]
    assert flagged == ["cherry_pick"]


def test_the_scan_has_a_population() -> None:
    total = sum(
        len(_attribute_sets(path.read_text(encoding="utf-8")))
        for path in sorted(_TESTS_ROOT.rglob("*.py"))
    )
    assert total > 0, f"no attribute set on a git double under {_TESTS_ROOT}; the scan is blind"


def test_git_doubles_set_only_methods_git_workflow_defines() -> None:
    offenders = [
        f"{path.relative_to(_TESTS_ROOT.parent)}:{line}: {name}.{attr}"
        for path in sorted(_TESTS_ROOT.rglob("*.py"))
        for line, name, attr in _attribute_sets(path.read_text(encoding="utf-8"))
        if _unknown(attr)
    ]
    assert offenders == [], (
        "these git doubles stand in for methods bonfire.git.workflow.GitWorkflow does not "
        "define:\n" + "\n".join(offenders)
    )
