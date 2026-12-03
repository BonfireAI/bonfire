"""Flipping a shipped card's ``hands_on.checked`` to true breaks no existing engine test.

The six node ids below have fake backends whose reports predate the hand-on check.
Each is run in a child pytest with ``BONFIRE_TEST_CARDS_CHECKED=1``, under which
``tests/unit/conftest.py`` makes every card the engine loads say ``checked: true``.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

from bonfire.agent.cards import ROLES, load_card
from bonfire.engine import hands_on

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


WHOLE_SUITE = (
    "tests/unit/test_cards_checked_flip.py"
    "::test_the_whole_unit_suite_has_no_failure_with_every_card_checked"
)


INHERITED_ERRORS = frozenset(
    f"tests/unit/test_publish_path_gate_contract.py::{test}"
    for test in (
        "TestTheBranchThatLandsOnDisk::test_the_created_ref_matches_the_release_gate_pattern",
        "TestTheBranchThatLandsOnDisk::test_the_publisher_reports_the_ref_that_exists",
        "TestTheBranchThatLandsOnDisk::test_the_branch_it_pushes_is_the_branch_it_created",
        "TestTheBranchThatLandsOnDisk::test_the_pr_is_opened_against_the_real_ref",
        "TestTheBranchThatLandsOnDisk::test_the_id_suffix_is_eight_hex_characters",
        "TestTheBranchThatLandsOnDisk::test_a_slugless_task_still_produces_a_matching_branch",
        "TestTheBranchThatLandsOnDisk::test_the_publisher_still_succeeds",
        "TestCreateBranchReturnsWhatItMade::test_create_branch_returns_the_prefixed_name",
        "TestCreateBranchReturnsWhatItMade::test_an_already_prefixed_name_is_returned_unchanged",
    )
)


def _run_switched(*args: str, timeout: int = 600) -> subprocess.CompletedProcess[str]:
    # An inherited PYTEST_ADDOPTS (-x, -k, --deselect, -p) would change which tests
    # the child runs and how it summarises them, so the counts would not be ours.
    env = {k: v for k, v in os.environ.items() if k != "PYTEST_ADDOPTS"}
    env[SWITCH] = "1"
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", *args],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _count(summary: str, word: str) -> int:
    found = re.search(rf"(\d+) {word}\b", summary)
    return int(found.group(1)) if found else 0


def _unexpected_errors(stdout: str, inherited: frozenset[str]) -> list[str]:
    """ERROR node ids in the short test summary of ``stdout`` that are not ``inherited``."""
    # Captured log output in the ERRORS section can also start with "ERROR".
    lines = stdout.splitlines()
    starts = [i for i, line in enumerate(lines) if "short test summary info" in line]
    summary = lines[starts[-1] + 1 :] if starts else []
    found = [
        line[len("ERROR ") :].split(" - ", 1)[0].strip()
        for line in summary
        if line.startswith("ERROR ")
    ]
    return [node for node in found if node not in inherited]


def _tail(run: subprocess.CompletedProcess[str], lines: int = 80) -> str:
    return "\n".join((run.stdout + run.stderr).splitlines()[-lines:])


def test_the_switch_reaches_the_pipeline() -> None:
    """Off, the hand on check loads the shipped cards; on, every card it loads is checked."""
    if os.environ.get(SWITCH) == "1":
        unchecked = [r for r in ROLES if hands_on.load_card(r).hands_on.checked is not True]
        assert unchecked == [], f"{SWITCH}=1 left these cards unchecked: {unchecked}"
    else:
        assert hands_on.load_card is load_card, (
            f"with {SWITCH} unset the hand on check must load the shipped cards, "
            f"got {hands_on.load_card!r}"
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


def test_the_whole_unit_suite_has_no_failure_with_every_card_checked() -> None:
    """With every card checked, ``tests/unit`` has zero failures, no new error, and some passes.

    The publish path contract fixture runs ``git push`` into a temporary
    repository, which a machine with a global pre-push hook refuses, so nine of
    its tests error at setup with or without the switch. Those are
    ``INHERITED_ERRORS``; any other ERROR
    node id under the switch is red. Where that push works the nine do not error,
    so the errors seen must be a subset of them, not equal to them. Errors make
    pytest exit 1, so exit 1 is accepted; any other nonzero exit (interrupted,
    internal error, usage error, nothing collected) is red. This test deselects
    itself in the child so the run does not recurse.
    """
    run = _run_switched("-rfE", "--deselect", WHOLE_SUITE, "tests/unit", timeout=3600)
    summaries = [
        line
        for line in run.stdout.splitlines()
        if re.search(r"\d+ (passed|failed|errors?)\b", line) and " in " in line
    ]
    summary = summaries[-1] if summaries else ""
    failed_ids = [line for line in run.stdout.splitlines() if line.startswith("FAILED")]
    failed = _count(summary, "failed")
    passed = _count(summary, "passed")
    listing = "\n".join(failed_ids) or _tail(run)
    assert run.returncode in (0, 1) and summary, (
        f"the child unit suite did not finish with a summary (exit {run.returncode}):\n{_tail(run)}"
    )
    assert failed == 0 and not failed_ids, (
        f"with every card's hands_on.checked true, tests/unit must have zero failures; "
        f"got {failed} failed ({summary!r}):\n{listing}"
    )
    new_errors = _unexpected_errors(run.stdout, INHERITED_ERRORS)
    assert new_errors == [], (
        f"with every card's hands_on.checked true, tests/unit must raise no error "
        f"beyond the {len(INHERITED_ERRORS)} inherited publish path ones; "
        f"these are new:\n" + "\n".join(new_errors)
    )
    assert passed > 0, f"the child unit suite passed nothing, so it proved nothing: {summary!r}"


SAMPLE_CHILD_OUTPUT = """\
..........E.......
==================================== ERRORS ====================================
____________ ERROR at setup of TestX.test_y ____________
------------------------------ Captured log setup ------------------------------
ERROR    bonfire.git:git.py:12 push refused
=========================== short test summary info ============================
ERROR tests/unit/test_publish_path_gate_contract.py::TestTheBranchThatLandsOnDisk::\
test_the_publisher_still_succeeds - RuntimeError: push refused
ERROR tests/unit/test_engine_new.py::TestNew::test_errors_only_under_the_switch - \
KeyError: 'checked'
ERROR tests/unit/test_broken_module.py
2 errors, 120 passed in 9.10s
"""


def test_an_unknown_error_line_is_reported_and_an_inherited_one_is_not() -> None:
    """Guards the whole suite check above from passing because no ERROR line was read."""
    assert _unexpected_errors(SAMPLE_CHILD_OUTPUT, INHERITED_ERRORS) == [
        "tests/unit/test_engine_new.py::TestNew::test_errors_only_under_the_switch",
        "tests/unit/test_broken_module.py",
    ]
    assert _unexpected_errors(SAMPLE_CHILD_OUTPUT, frozenset()) == [
        "tests/unit/test_publish_path_gate_contract.py::TestTheBranchThatLandsOnDisk"
        "::test_the_publisher_still_succeeds",
        "tests/unit/test_engine_new.py::TestNew::test_errors_only_under_the_switch",
        "tests/unit/test_broken_module.py",
    ]
    assert _unexpected_errors("5 passed in 1.00s\n", frozenset()) == []
