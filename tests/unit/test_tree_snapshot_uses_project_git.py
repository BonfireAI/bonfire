"""The tree snapshot runs git through the project's own runner (G4).

The snapshot, matcher and wall helpers live in ``bonfire.git.tree_snapshot``. That
module imports no ``subprocess``; its git calls go through
``bonfire.git.workflow._run_git``. Both facts are read from the module's source.
"""

from __future__ import annotations

import ast
from pathlib import Path


def _module_tree() -> ast.Module:
    import bonfire.git.tree_snapshot as module

    return ast.parse(Path(module.__file__).read_text(encoding="utf-8"))


def _imported_modules(tree: ast.Module) -> list[str]:
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
    return names


def test_g4_the_snapshot_module_imports_no_subprocess() -> None:
    imported = _imported_modules(_module_tree())
    direct = [n for n in imported if n == "subprocess" or n.startswith("subprocess.")]
    assert direct == [], "bonfire.git.tree_snapshot imports subprocess; git goes through _run_git"


def test_g4_the_snapshot_calls_run_git_from_the_workflow() -> None:
    tree = _module_tree()
    imports_it = any(
        isinstance(node, ast.ImportFrom)
        and (
            node.module == "bonfire.git.workflow" or (node.level == 1 and node.module == "workflow")
        )
        and any(alias.name == "_run_git" for alias in node.names)
        for node in ast.walk(tree)
    )
    assert imports_it, (
        "bonfire.git.tree_snapshot does not import _run_git from bonfire.git.workflow"
    )
    calls_it = any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "_run_git"
        for node in ast.walk(tree)
    )
    assert calls_it, "bonfire.git.tree_snapshot imports _run_git but never calls it"


def test_g4_the_snapshot_never_spawns_a_process_itself() -> None:
    spawns = [
        node.lineno
        for node in ast.walk(_module_tree())
        if isinstance(node, ast.Call)
        and (
            (isinstance(node.func, ast.Attribute) and node.func.attr == "create_subprocess_exec")
            or (isinstance(node.func, ast.Name) and node.func.id == "create_subprocess_exec")
        )
    ]
    assert spawns == [], f"bonfire.git.tree_snapshot calls create_subprocess_exec at lines {spawns}"
