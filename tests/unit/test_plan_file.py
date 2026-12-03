# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""A plan file is loaded strictly: ``bonfire.workflow.plan_file.load_plan``.

Locks commit 1 of the runner dials: unknown keys are refused with their place,
the models' aliases are accepted, and a stage may not ask for more iterations
than its role's card allows.
"""

from __future__ import annotations

import importlib
import textwrap
from pathlib import Path
from types import ModuleType

import pytest

from bonfire.agent.cards import load_card
from bonfire.models.plan import StageSpec, WorkflowPlan, WorkflowType

_MODULE = "bonfire.workflow.plan_file"


def _plan_file() -> ModuleType:
    """The module under test, or a failure naming it while it does not exist."""
    try:
        return importlib.import_module(_MODULE)
    except ModuleNotFoundError as exc:
        if exc.name != _MODULE:
            raise
        pytest.fail(f"{_MODULE} is missing: it must define load_plan and PlanFileError")


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "plan.yaml"
    path.write_text(textwrap.dedent(text), encoding="utf-8")
    return path


def test_misspelled_stage_key_is_refused_with_its_place(tmp_path: Path) -> None:
    raw = {
        "name": "typo",
        "workflow_type": "standard",
        "stages": [
            {"name": "fixer", "agent_name": "fixer"},
            {"name": "s1", "agent_name": "s1", "on_gate_fail": "fixer"},
        ],
    }
    # The gap this loader closes: the models drop the misspelled key in silence.
    assert WorkflowPlan.model_validate(raw).stages[1].on_gate_failure is None

    path = _write(
        tmp_path,
        """\
        name: typo
        workflow_type: standard
        stages:
          - name: fixer
            agent_name: fixer
          - name: s1
            agent_name: s1
            on_gate_fail: fixer
        """,
    )
    mod = _plan_file()
    with pytest.raises(mod.PlanFileError) as caught:
        mod.load_plan(path)
    assert "stages[1].on_gate_fail" in str(caught.value)


def test_unknown_top_level_key_is_refused_and_named(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """\
        name: typo
        workflow_type: standard
        budjet_usd: 5
        stages:
          - name: s1
            agent_name: s1
        """,
    )
    mod = _plan_file()
    with pytest.raises(mod.PlanFileError) as caught:
        mod.load_plan(path)
    assert "budjet_usd" in str(caught.value)


def test_validation_aliases_are_accepted(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """\
        task: aliased
        workflow_type: standard
        stages:
          - name: s1
            agent: writer
            model: haiku
        """,
    )
    plan = _plan_file().load_plan(path)
    assert plan.name == "aliased"
    assert plan.stages[0].agent_name == "writer"
    assert plan.stages[0].model_override == "haiku"


def test_knight_above_its_card_tries_is_refused(tmp_path: Path) -> None:
    tries = load_card("knight").limits.tries
    assert tries is not None and tries < 4, "the knight card's tries must sit below 4"
    path = _write(
        tmp_path,
        """\
        name: ceiling
        workflow_type: standard
        stages:
          - name: write_tests
            agent_name: knight
            role: knight
            max_iterations: 4
        """,
    )
    mod = _plan_file()
    with pytest.raises(mod.PlanFileError) as caught:
        mod.load_plan(path)
    message = str(caught.value)
    assert "write_tests" in message
    assert "4" in message
    assert str(tries) in message


def test_warrior_at_its_card_tries_is_accepted(tmp_path: Path) -> None:
    tries = load_card("warrior").limits.tries
    assert tries is not None
    path = _write(
        tmp_path,
        f"""\
        name: ceiling
        workflow_type: standard
        stages:
          - name: make_green
            agent_name: warrior
            role: warrior
            max_iterations: {tries}
        """,
    )
    plan = _plan_file().load_plan(path)
    assert plan.stages[0].max_iterations == tries


def test_role_without_a_card_loads(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """\
        name: cardless
        workflow_type: standard
        stages:
          - name: review
            agent_name: reviewer
            role: reviewer
            max_iterations: 9
        """,
    )
    plan = _plan_file().load_plan(path)
    assert plan.stages[0].max_iterations == 9


def test_valid_file_equals_the_plan_built_in_python(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """\
        name: three
        workflow_type: standard
        budget_usd: 2.5
        task_description: build the thing
        stages:
          - name: scout
            agent_name: scout
            role: scout
          - name: knight
            agent_name: knight
            role: knight
            depends_on: [scout]
          - name: warrior
            agent_name: warrior
            role: warrior
            gates: [tests]
            on_gate_failure: knight
            depends_on: [knight]
            max_iterations: 2
        """,
    )
    expected = WorkflowPlan(
        name="three",
        workflow_type=WorkflowType.STANDARD,
        budget_usd=2.5,
        task_description="build the thing",
        stages=[
            StageSpec(name="scout", agent_name="scout", role="scout"),
            StageSpec(name="knight", agent_name="knight", role="knight", depends_on=["scout"]),
            StageSpec(
                name="warrior",
                agent_name="warrior",
                role="warrior",
                gates=["tests"],
                on_gate_failure="knight",
                depends_on=["knight"],
                max_iterations=2,
            ),
        ],
    )
    assert _plan_file().load_plan(path) == expected


def test_file_holding_a_list_is_refused(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """\
        - name: s1
          agent_name: s1
        """,
    )
    mod = _plan_file()
    with pytest.raises(mod.PlanFileError) as caught:
        mod.load_plan(path)
    assert path.name in str(caught.value)
