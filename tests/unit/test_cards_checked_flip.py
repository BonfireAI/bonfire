"""Flipping a shipped card's ``hands_on.checked`` to true breaks no existing engine test.

The six node ids below have fake backends whose reports predate the hand-on check.
Each is run in a child pytest with ``BONFIRE_TEST_CARDS_CHECKED=1``, under which
``tests/unit/conftest.py`` makes every card the engine loads say ``checked: true``.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from bonfire.agent.cards import ROLES, load_card
from bonfire.engine import pipeline

REPO_ROOT = Path(__file__).resolve().parents[2]
SWITCH = "BONFIRE_TEST_CARDS_CHECKED"

SIX = (
    "tests/unit/test_engine_artifact_carry.py::TestArtifactsReachTheHandler"
    "::test_artifacts_from_every_upstream_stage_accumulate",
    "tests/unit/test_engine_pipeline.py::TestModelResolution"
    "::test_pipeline_model_override_wins_over_resolver",
    "tests/unit/test_engine_pipeline.py::TestPipelineEnvelopeInternalSentinel"
    "::test_pipeline_envelope_model_is_empty_string_sentinel",
    "tests/unit/test_engine_pipeline.py::TestPipelineUsesResolveDispatchModel"
    "::test_pipeline_uses_resolve_dispatch_model_helper",
    "tests/unit/test_engine_pipeline_tool_policy.py::TestMultiStageRatchet"
    "::test_each_stage_independently_policied",
    "tests/unit/test_engine_pipeline_tool_policy.py::TestParallelGroupRatchet"
    "::test_parallel_stages_each_get_own_floor",
)

PROBE = "tests/unit/test_cards_checked_flip.py::test_the_switch_reaches_the_pipeline"


def _run_switched(*node_ids: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, SWITCH: "1"}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", *node_ids],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
        check=False,
    )


def _tail(run: subprocess.CompletedProcess[str], lines: int = 80) -> str:
    return "\n".join((run.stdout + run.stderr).splitlines()[-lines:])


def test_the_switch_reaches_the_pipeline() -> None:
    """Off, the engine loads the shipped cards; on, every card it loads is checked."""
    if os.environ.get(SWITCH) == "1":
        unchecked = [r for r in ROLES if pipeline.load_card(r).hands_on.checked is not True]
        assert unchecked == [], f"{SWITCH}=1 left these cards unchecked: {unchecked}"
    else:
        assert pipeline.load_card is load_card, (
            f"with {SWITCH} unset the engine must load the shipped cards, "
            f"got {pipeline.load_card!r}"
        )


def test_the_switch_is_live_in_a_child_run() -> None:
    """Guards the flip test below from passing because the switch did nothing."""
    run = _run_switched(PROBE)
    assert run.returncode == 0 and "1 passed" in run.stdout, (
        f"{SWITCH}=1 did not make every card checked in a child run "
        f"(exit {run.returncode}):\n{_tail(run)}"
    )


def test_the_six_engine_tests_pass_with_every_card_checked() -> None:
    run = _run_switched(*SIX)
    assert run.returncode == 0 and "6 passed" in run.stdout, (
        f"with every card's hands_on.checked true, the six engine tests must pass; "
        f"a fake report lacking its card's sections is sent back once "
        f"(exit {run.returncode}):\n{_tail(run)}"
    )
