# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""Every third-party module Bonfire needs at import time is a declared dependency.

A module that arrives only because another library happens to depend on it can
disappear with that library's next release, and then ``bonfire`` cannot start.
Imports under ``if TYPE_CHECKING:`` and inside functions are not needed at
import time, so they are not checked here.

The last tests keep out ``asyncio.iscoroutinefunction``, which Python 3.14
deprecates and 3.16 removes; ``inspect.iscoroutinefunction`` replaces it.
"""

from __future__ import annotations

import ast
import sys
import tomllib
from collections.abc import Iterator
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC_DIR = REPO_ROOT / "src" / "bonfire"

# Import names whose distribution has a different name. Names that differ only
# in "_" and "-" (claude_agent_sdk, pydantic_settings) are handled by
# canonicalize_name.
DISTRIBUTION_OF = {"yaml": "pyyaml"}


def _is_type_checking(test: ast.expr) -> bool:
    """True for ``TYPE_CHECKING`` and ``typing.TYPE_CHECKING``."""
    if isinstance(test, ast.Attribute):
        return test.attr == "TYPE_CHECKING"
    return isinstance(test, ast.Name) and test.id == "TYPE_CHECKING"


def _import_time_nodes(node: ast.AST) -> Iterator[ast.AST]:
    """Every node below ``node`` that runs when the module is imported."""
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
        return
    if isinstance(node, ast.If) and _is_type_checking(node.test):
        children: list[ast.AST] = list(node.orelse)
    else:
        children = list(ast.iter_child_nodes(node))
    for child in children:
        yield child
        yield from _import_time_nodes(child)


def _third_party_imports(source: str) -> set[str]:
    """Top-level names of the third-party modules ``source`` imports at import time."""
    names: set[str] = set()
    for node in _import_time_nodes(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.update(alias.name.partition(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.partition(".")[0])
    return names - sys.stdlib_module_names - {"bonfire"}


def _declared_distributions() -> set[str]:
    with (REPO_ROOT / "pyproject.toml").open("rb") as fh:
        declared = tomllib.load(fh)["project"]["dependencies"]
    return {canonicalize_name(Requirement(line).name) for line in declared}


def _undeclared(imports: set[str], declared: set[str]) -> set[str]:
    return {
        name
        for name in imports
        if canonicalize_name(DISTRIBUTION_OF.get(name, name)) not in declared
    }


def test_import_time_modules_are_declared_dependencies() -> None:
    imports_by_file = {
        path.relative_to(REPO_ROOT).as_posix(): _third_party_imports(
            path.read_text(encoding="utf-8")
        )
        for path in sorted(SRC_DIR.rglob("*.py"))
    }
    assert any(imports_by_file.values()), f"found no third-party import under {SRC_DIR}"

    declared = _declared_distributions()
    offenders = {
        path: sorted(missing)
        for path, imports in imports_by_file.items()
        if (missing := _undeclared(imports, declared))
    }
    assert not offenders, (
        f"imported at run time but not in [project].dependencies: {offenders}. "
        "Declare the dependency, or import it under TYPE_CHECKING if only annotations use it."
    )


def test_walk_catches_an_undeclared_import() -> None:
    source = (
        "import os\n"
        "import yaml\n"
        "try:\n"
        "    from surprise.sub import thing\n"
        "except ImportError:\n"
        "    pass\n"
    )
    imports = _third_party_imports(source)
    assert imports == {"yaml", "surprise"}
    assert _undeclared(imports, {"pyyaml"}) == {"surprise"}


def test_walk_ignores_imports_not_needed_at_run_time() -> None:
    source = (
        "import typing\n"
        "from typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n"
        "    import only_for_types\n"
        "else:\n"
        "    import needed\n"
        "if typing.TYPE_CHECKING:\n"
        "    from also_only_for_types import Thing\n"
        "def later():\n"
        "    import lazy\n"
    )
    assert _third_party_imports(source) == {"needed"}


def _asyncio_iscoroutinefunction_lines(source: str) -> list[int]:
    """Lines that take ``iscoroutinefunction`` from ``asyncio``."""
    lines: list[int] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Attribute):
            found = (
                node.attr == "iscoroutinefunction"
                and isinstance(node.value, ast.Name)
                and node.value.id == "asyncio"
            )
        elif isinstance(node, ast.ImportFrom):
            found = node.module == "asyncio" and any(
                alias.name == "iscoroutinefunction" for alias in node.names
            )
        else:
            continue
        if found:
            lines.append(node.lineno)
    return sorted(lines)


def test_nothing_uses_the_asyncio_iscoroutinefunction() -> None:
    paths = [*sorted(SRC_DIR.rglob("*.py")), *sorted((REPO_ROOT / "tests").rglob("*.py"))]
    assert SRC_DIR / "__init__.py" in paths and Path(__file__).resolve() in paths
    offenders = [
        f"{path.relative_to(REPO_ROOT).as_posix()}:{line}"
        for path in paths
        for line in _asyncio_iscoroutinefunction_lines(path.read_text(encoding="utf-8"))
    ]
    assert not offenders, f"use inspect.iscoroutinefunction instead: {offenders}"


def test_search_finds_the_asyncio_iscoroutinefunction() -> None:
    source = (
        "import asyncio, inspect\n"
        "asyncio.iscoroutinefunction(print)\n"
        "inspect.iscoroutinefunction(print)\n"
        "from asyncio import iscoroutinefunction\n"
    )
    assert _asyncio_iscoroutinefunction_lines(source) == [2, 4]
