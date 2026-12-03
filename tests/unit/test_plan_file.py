# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""A plan file is loaded strictly: ``bonfire.workflow.plan_file.load_plan``.

It proves that unknown keys are refused with their place in the file,
the models' aliases are accepted, and a stage may not ask for more iterations
than its role's card allows.
"""

from __future__ import annotations

import importlib
import textwrap
from pathlib import Path
from types import ModuleType

import pytest
from pydantic import ValidationError

from bonfire.agent.cards import CardError, load_card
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
    # The models refuse the typo themselves now; the loader still names its place.
    with pytest.raises(ValidationError, match="on_gate_fail"):
        WorkflowPlan.model_validate(raw)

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


def test_max_bounces_above_its_card_is_refused(tmp_path: Path) -> None:
    bounces = getattr(load_card("knight").limits, "bounces", None)
    assert bounces is not None, "the knight card carries no limits.bounces"
    asked = bounces + 1
    path = _write(
        tmp_path,
        f"""\
        name: ceiling
        workflow_type: standard
        stages:
          - name: write_tests
            agent_name: knight
            role: knight
            max_bounces: {asked}
        """,
    )
    mod = _plan_file()
    with pytest.raises(mod.PlanFileError) as caught:
        mod.load_plan(path)
    message = str(caught.value)
    assert "write_tests" in message
    assert "max_bounces" in message
    assert str(asked) in message and str(bounces) in message


# ``tester`` is the generic name dispatch reads from the knight card.
@pytest.mark.parametrize("role", ["Knight", " knight", "tester"])
def test_knight_ceiling_holds_for_every_spelling_dispatch_reads(tmp_path: Path, role: str) -> None:
    tries = load_card("knight").limits.tries
    assert tries is not None and tries < 4
    path = _write(
        tmp_path,
        f"""\
        name: ceiling
        workflow_type: standard
        stages:
          - name: write_tests
            agent_name: knight
            role: "{role}"
            max_iterations: 4
        """,
    )
    mod = _plan_file()
    with pytest.raises(mod.PlanFileError) as caught:
        mod.load_plan(path)
    message = str(caught.value)
    assert "write_tests" in message
    assert str(tries) in message


_KNIGHT_STAGE = """\
    name: broken
    workflow_type: standard
    stages:
      - name: write_tests
        agent_name: knight
        role: knight
    """


def test_broken_knight_card_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _plan_file()
    real = load_card

    def broken(role: str, *args: object, **kwargs: object) -> object:
        if role == "knight":
            raise CardError("knight.md: key 'limits' is broken on purpose")
        return real(role, *args, **kwargs)

    # The package attribute, the one seam the loader and the engine share.
    monkeypatch.setattr("bonfire.agent.cards.load_card", broken)
    path = _write(tmp_path, _KNIGHT_STAGE)
    with pytest.raises(mod.PlanFileError) as caught:
        mod.load_plan(path)
    assert "key 'limits' is broken on purpose" in str(caught.value)


def test_unexpected_fault_reading_a_card_escapes_load_plan_with_no_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mod = _plan_file()

    def faulty(role: str, *args: object, **kwargs: object) -> object:
        raise RuntimeError("card store unreadable")

    monkeypatch.setattr("bonfire.agent.cards.load_card", faulty)
    path = _write(tmp_path, _KNIGHT_STAGE)
    with pytest.raises(Exception) as caught:
        returned = mod.load_plan(path)
        # pytest.fail raises past pytest.raises(Exception): it is not an Exception.
        pytest.fail(f"load_plan returned {returned!r} while the card read raised RuntimeError")
    assert type(caught.value) is RuntimeError, (
        f"{type(caught.value).__name__} escaped load_plan, not the card read's RuntimeError"
    )
    assert str(caught.value) == "card store unreadable"


def test_missing_stage_name_is_refused_naming_the_field(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        """\
        name: nameless
        workflow_type: standard
        stages:
          - agent_name: s1
        """,
    )
    mod = _plan_file()
    with pytest.raises(mod.PlanFileError) as caught:
        mod.load_plan(path)
    # pydantic's own location line for the field; today only its count line is kept.
    assert "stages.0.name" in str(caught.value)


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
    # Not ``reviewer``: dispatch maps that generic name to the wizard card.
    path = _write(
        tmp_path,
        """\
        name: cardless
        workflow_type: standard
        stages:
          - name: lint
            agent_name: linter
            role: linter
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
