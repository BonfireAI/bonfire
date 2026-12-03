# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""The suite probe must be aimable at the app, not at the repository root.

Measured against a monorepo whose apps each carry their own ``.venv``: the three
suite-backed gates (``test_pass``, ``red_phase``, ``verification``) share one
``PytestSuiteProbe`` built with the repository root and ``sys.executable`` --
Bonfire's own interpreter. Against such a repository the probe does not merely
fail, it cannot OBSERVE: pytest exits 2 on a collection crash, and
``RedPhaseGate`` and ``VerificationGate`` both correctly refuse to read exit 2 as
either red or green. A gate that cannot pass reports a verdict; a gate that
cannot observe halts the run.

    <repo root>/.venv/bin/python -m pytest -q          10 errors in 0.09s
    <app root>/.venv/bin/python  -m pytest -q           9 errors in 0.11s

The tenth is the file Bonfire's interpreter cannot import and the app's can, so
there are two independent defects: the wrong rootdir and the wrong interpreter.
Both parameters already exist on ``PytestSuiteProbe``; neither was reachable from
the composition root, which is what these tests fix.
"""

from __future__ import annotations

import sys
from pathlib import Path

from bonfire.engine.composition import build_default_engine, build_default_gates
from tests.integration.test_composition_root import _plan_naming


def test_build_default_gates_aims_the_suite_probe_at_a_given_root_and_command(
    tmp_path: Path,
) -> None:
    """The three suite-backed gates share a probe, and it must be aimable."""
    app_root = tmp_path / "apps" / "an-app"
    app_root.mkdir(parents=True)
    app_python = app_root / ".venv" / "bin" / "python"

    gates = build_default_gates(
        project_root=tmp_path,
        suite_root=app_root,
        suite_command=(str(app_python), "-m", "pytest"),
    )

    for name in ("test_pass", "red_phase", "verification"):
        probe = gates[name]._probe
        assert probe is not None, f"{name} was built without a probe"
        assert probe.command == (str(app_python), "-m", "pytest"), (
            f"{name}'s probe runs {probe.command}, not the app's interpreter"
        )
        assert probe._project_root == app_root, (
            f"{name}'s probe observes {probe._project_root}, not the app root"
        )


def test_the_suite_probe_still_defaults_to_the_project_root(tmp_path: Path) -> None:
    """Omitting both parameters must not change what shipped before."""
    gates = build_default_gates(project_root=tmp_path)

    probe = gates["test_pass"]._probe
    assert probe is not None
    assert probe._project_root == tmp_path
    assert probe.command == (sys.executable, "-m", "pytest")


def test_build_default_engine_passes_the_suite_aim_through_to_its_gates(
    tmp_path: Path, git_repo: object
) -> None:
    """A parameter that stops at the composition root is not a parameter.

    ``build_default_gates`` gaining ``suite_root`` buys nothing unless the
    function that actually builds the shipped engine can reach it. This is the
    seam that hid ``_default_engine``'s missing arguments, per test_composition_root.py's
    own docstring, so it gets its own test rather than being assumed.
    """
    app_root = tmp_path / "apps" / "an-app"
    app_root.mkdir(parents=True)
    app_python = app_root / ".venv" / "bin" / "python"

    engine = build_default_engine(
        _plan_naming(),
        project_root=tmp_path,
        suite_root=app_root,
        suite_command=(str(app_python), "-m", "pytest"),
    )

    probe = engine._gates["red_phase"]._probe
    assert probe is not None
    assert probe._project_root == app_root
    assert probe.command == (str(app_python), "-m", "pytest")
