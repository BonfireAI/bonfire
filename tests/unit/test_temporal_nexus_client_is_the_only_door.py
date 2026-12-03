# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""The endpoint guard cannot be bypassed by creating a Nexus client directly.

``temporalio.workflow.create_nexus_client`` returns a client for any endpoint, so the guard in
``bonfire.temporal.nexus_client`` would be opt in. The repository's ruff config bans the direct
call with TID251 and lets exactly one file use it, ``src/bonfire/temporal/nexus.py``, where the
helper lives. These tests run the repository's own ruff config, not a copy of it.
"""

from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
PYPROJECT = REPO_ROOT / "pyproject.toml"


def _ruff_is_runnable() -> bool:
    try:
        probe = subprocess.run(
            [sys.executable, "-m", "ruff", "--version"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return False
    return probe.returncode == 0


if not _ruff_is_runnable():
    pytest.skip("ruff is not runnable as `python -m ruff` here", allow_module_level=True)


def _ruff_tid251(target: Path) -> subprocess.CompletedProcess[str]:
    # cwd is the repository root so the config's per-file-ignores paths match src/ as written.
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--no-cache",
            "--config",
            str(PYPROJECT),
            "--select",
            "TID251",
            "--output-format",
            "concise",
            str(target),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


SPELLINGS = {
    "module_attribute": (
        "import temporalio.workflow\n"
        "\n"
        "\n"
        "def build(service: type) -> object:\n"
        '    return temporalio.workflow.create_nexus_client(service=service, endpoint="anything")\n'
    ),
    "imported_module": (
        "from temporalio import workflow\n"
        "\n"
        "\n"
        "def build(service: type) -> object:\n"
        '    return workflow.create_nexus_client(service=service, endpoint="anything")\n'
    ),
    "imported_name": (
        "from temporalio.workflow import create_nexus_client\n"
        "\n"
        "\n"
        "def build(service: type) -> object:\n"
        '    return create_nexus_client(service=service, endpoint="anything")\n'
    ),
}


@pytest.mark.parametrize("spelling", sorted(SPELLINGS))
def test_ruff_reports_a_direct_nexus_client_creation_as_tid251(
    tmp_path: Path, spelling: str
) -> None:
    # A file under tmp_path lies outside the project root, so no per-file-ignore can match it.
    planted = tmp_path / f"bypass_by_{spelling}.py"
    planted.write_text(SPELLINGS[spelling])

    result = _ruff_tid251(planted)
    output = f"exit {result.returncode}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"

    findings = [
        line
        for line in result.stdout.splitlines()
        if planted.name in line and "TID251" in line and "create_nexus_client" in line
    ]
    assert findings, (
        f"ruff did not report the {spelling!r} spelling of a direct "
        "temporalio.workflow.create_nexus_client call as TID251; pyproject.toml must select "
        "TID251 and ban temporalio.workflow.create_nexus_client in "
        f"[tool.ruff.lint.flake8-tidy-imports.banned-api].\n{output}"
    )


def test_the_ban_has_exactly_one_exception() -> None:
    # Without this, the src test below passes when no ban is configured at all.
    lint = tomllib.loads(PYPROJECT.read_text())["tool"]["ruff"]["lint"]

    assert "TID251" in lint.get("select", []), (
        f"[tool.ruff.lint] select must include TID251; it is {lint.get('select')!r}"
    )

    banned = lint.get("flake8-tidy-imports", {}).get("banned-api", {})
    entry = banned.get("temporalio.workflow.create_nexus_client")
    assert entry is not None, (
        "[tool.ruff.lint.flake8-tidy-imports.banned-api] must hold "
        f"temporalio.workflow.create_nexus_client; it holds {sorted(banned)!r}"
    )
    assert "bonfire.temporal.nexus_client" in entry.get("msg", ""), (
        "the ban's message must point authors at bonfire.temporal.nexus_client; "
        f"it is {entry.get('msg')!r}"
    )

    exempt = sorted(
        path for path, rules in lint.get("per-file-ignores", {}).items() if "TID251" in rules
    )
    assert exempt == ["src/bonfire/temporal/nexus.py"], (
        "exactly one per-file-ignore may exempt TID251, src/bonfire/temporal/nexus.py; "
        f"the keys exempting it are {exempt!r}"
    )


def test_the_helpers_own_file_is_the_only_exception_in_src() -> None:
    result = _ruff_tid251(REPO_ROOT / "src")
    output = f"exit {result.returncode}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"

    assert result.returncode == 0 and "TID251" not in result.stdout, (
        "ruff reported a TID251 finding in src/; only src/bonfire/temporal/nexus.py may call "
        "temporalio.workflow.create_nexus_client, and its per-file-ignore must name that file "
        f"exactly.\n{output}"
    )
