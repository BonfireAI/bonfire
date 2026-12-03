# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""RED: on the engine, a card role's report is checked against its card's sections.

The card is the switch: only a card saying ``hands_on.checked: true`` is checked, so
these tests serve the shipped cards with ``checked`` set true unless a test says
otherwise. A report missing a section is sent back once, outside ``max_iterations``,
with its cost added to the stage. The second answer is accepted whatever it says. Every
check emits ``card.hands_on``, and a card saying ``checked: false`` emits one with verdict
``unchecked``; a handler stage, a role with no card and a card with no sections emit
nothing. The check fails closed: a ``CardError`` during it says ``fault`` and fails the
stage, on the first report or the second, and any other exception is not caught by the
check but reaches ``PipelineEngine.run``'s own boundary.

Seam this file assumes, as the ceiling tests do: the engine reads a card through
``bonfire.agent.cards.load_card`` and checks a report through
``bonfire.agent.cards.missing_sections``, so patching that name, or the same name in
any ``bonfire.engine`` module holding it, reaches it.
"""

from __future__ import annotations

import dataclasses
import sys
from typing import Any

import pytest

from bonfire.agent.cards import CardError
from bonfire.agent.cards import load_card as _shipped_load_card
from bonfire.agent.cards import missing_sections as _shipped_missing_sections
from bonfire.events.bus import EventBus
from bonfire.models.config import PipelineConfig
from bonfire.models.envelope import Artifact, Envelope, ErrorDetail, TaskStatus
from bonfire.models.events import BonfireEvent
from bonfire.models.plan import StageSpec, WorkflowPlan, WorkflowType
from bonfire.protocols import DispatchOptions

_HANDS_ON = "card.hands_on"

_FULL = "## contract\nthe terms\n\n## tests_added\n- one case\n\n## next\nthe step\n"
_SHORT = "## contract\nFIRST-REPORT-MARK\n\n## next\nthe step\n"
_SHORT_AGAIN = "## contract\nSECOND-REPORT-MARK\n\n## next\nthe step\n"
_FAILED = object()


class _Backend:
    """Answers each dispatch with the next scripted reply, or ``_FAILED``.

    A reply is ``(text, cost)`` or ``(text, cost, artifacts)``. Like the real backend, a
    reply's artifacts replace the envelope's rather than adding to them.
    """

    def __init__(self, replies: list[Any]) -> None:
        self._replies = list(replies)
        self.calls: list[tuple[Envelope, DispatchOptions]] = []

    async def execute(self, envelope: Envelope, *, options: DispatchOptions) -> Envelope:
        self.calls.append((envelope, options))
        assert self._replies, f"dispatch {len(self.calls)} was not expected"
        reply = self._replies.pop(0)
        if reply is _FAILED:
            return envelope.with_error(ErrorDetail(error_type="agent", message="agent failed"))
        text, cost, *rest = reply
        if rest:
            envelope = envelope.model_copy(update={"artifacts": list(rest[0])})
        return envelope.with_result(text, cost_usd=cost)

    async def health_check(self) -> bool:
        return True


class _Policy:
    def tools_for(self, role: str) -> list[str]:
        return ["Read"]


class _Handler:
    async def handle(self, spec: StageSpec, envelope: Envelope, prior: dict[str, str]) -> Envelope:
        return envelope.with_result("a handler's answer with no sections", cost_usd=0.0)


async def _run(
    role: str,
    replies: list[Any],
    *,
    handler: bool = False,
    use_policy: bool = True,
) -> tuple[Any, _Backend, list[BonfireEvent]]:
    from bonfire.engine.pipeline import PipelineEngine

    bus = EventBus()
    seen: list[BonfireEvent] = []

    async def _keep(event: BonfireEvent) -> None:
        seen.append(event)

    bus.subscribe_all(_keep)
    backend = _Backend(replies)
    stage = StageSpec(name="s1", agent_name="a1", role=role, handler_name="h" if handler else None)
    plan = WorkflowPlan(
        name="hands-on",
        workflow_type=WorkflowType.STANDARD,
        task_description="write the failing tests",
        stages=[stage],
    )
    engine = PipelineEngine(
        backend=backend,
        bus=bus,
        config=PipelineConfig(),
        tool_policy=_Policy() if use_policy else None,
        handlers={"h": _Handler()} if handler else None,
    )
    result = await engine.run(plan)
    return result, backend, [e for e in seen if e.event_type == _HANDS_ON]


def _verdicts(events: list[BonfireEvent]) -> list[str]:
    return [e.verdict for e in events]


def _assert_event(event: Any, verdict: str, missing: list[str]) -> None:
    assert event.stage_name == "s1"
    assert event.role == "knight"
    assert event.verdict == verdict
    assert list(event.missing) == missing, f"{verdict!r} event lists {event.missing!r}"
    assert event.fault == ""


def _patch_name(monkeypatch: pytest.MonkeyPatch, name: str, fake: Any) -> None:
    """Patch ``name`` in the cards package and in every loaded engine module holding it.

    The check may sit in ``pipeline`` or in a module of its own, so the engine's copies
    are found rather than listed. The card ceiling's copy, outside the engine, is left alone.
    """
    import bonfire.engine.pipeline  # noqa: F401 - loads every engine module the check imports

    monkeypatch.setattr(f"bonfire.agent.cards.{name}", fake)
    for module_name, module in list(sys.modules.items()):
        if module_name.startswith("bonfire.engine.") and hasattr(module, name):
            monkeypatch.setattr(module, name, fake)


def _patch_load_card(monkeypatch: pytest.MonkeyPatch, fake: Any) -> None:
    _patch_name(monkeypatch, "load_card", fake)


def _checked(card: Any, checked: bool = True) -> Any:
    return dataclasses.replace(card, hands_on=dataclasses.replace(card.hands_on, checked=checked))


@pytest.fixture(autouse=True)
def _cards_say_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every shipped card says ``checked: false`` today, and the card is the switch."""

    def _load(role: str, folder: Any = None) -> Any:
        return _checked(_shipped_load_card(role, folder))

    _patch_load_card(monkeypatch, _load)


# ---------------------------------------------------------------------------
# A full report passes on the first dispatch
# ---------------------------------------------------------------------------


async def test_full_report_is_one_dispatch_and_passes() -> None:
    result, backend, events = await _run("knight", [(_FULL, 0.25)])
    assert result.success is True
    assert len(backend.calls) == 1, "a full report was sent back"
    assert _verdicts(events) == ["pass"], f"expected one 'pass' {_HANDS_ON!r} event"
    event = events[0]
    assert event.stage_name == "s1"
    assert event.role == "knight"
    assert list(event.missing) == []
    assert event.fault == ""
    assert result.stages["s1"].result == _FULL


async def test_generic_role_is_checked_against_the_knight_card() -> None:
    _, backend, events = await _run("tester", [(_FULL, 0.0)])
    assert len(backend.calls) == 1
    assert _verdicts(events) == ["pass"], "'tester' normalizes to knight and must be checked"
    assert events[0].role == "knight"


# ---------------------------------------------------------------------------
# A short report is sent back once
# ---------------------------------------------------------------------------


async def test_short_report_is_sent_back_once_and_the_second_passes() -> None:
    result, backend, events = await _run("knight", [(_SHORT, 0.25), (_FULL, 0.5)])
    assert result.success is True
    assert len(backend.calls) == 2, "a report missing 'tests_added' was not sent back"
    assert _verdicts(events) == ["block", "pass"]
    _assert_event(events[0], "block", ["tests_added"])
    _assert_event(events[1], "pass", [])
    assert result.stages["s1"].result == _FULL, "the stage kept the short report"


async def test_send_back_task_holds_task_then_report_then_the_ask() -> None:
    _, backend, _ = await _run("knight", [(_SHORT, 0.0), (_FULL, 0.0)])
    assert len(backend.calls) == 2, "a report missing 'tests_added' was not sent back"
    first_task = backend.calls[0][0].task
    second_task = backend.calls[1][0].task
    assert first_task, "the first dispatch carried no task to compare against"
    ask = second_task.rstrip().splitlines()[-1]
    at_task = second_task.find(first_task)
    at_report = second_task.find("FIRST-REPORT-MARK")
    at_ask = second_task.rfind(ask)
    assert at_task != -1, "the send back does not hold the original task"
    assert at_report != -1, "the send back does not hold the agent's previous report"
    assert at_task < at_report < at_ask, "order must be task, then report, then the ask"
    assert "tests_added" in ask, f"the last line does not name the missing section: {ask!r}"
    assert "heading" in ask.lower(), f"the last line does not ask for headings: {ask!r}"


async def test_send_back_uses_the_same_options() -> None:
    _, backend, _ = await _run("knight", [(_SHORT, 0.0), (_FULL, 0.0)])
    assert len(backend.calls) == 2, "a report missing 'tests_added' was not sent back"
    assert backend.calls[1][1] == backend.calls[0][1]


async def test_send_back_cost_adds_to_the_stage() -> None:
    result, _, _ = await _run("knight", [(_SHORT, 0.25), (_FULL, 0.5)])
    assert result.stages["s1"].cost_usd == 0.75, "the send back's cost was not added"
    assert result.total_cost_usd == 0.75


async def test_send_back_is_outside_max_iterations() -> None:
    # The default plan stage has max_iterations=1; the send back still happens.
    result, backend, _ = await _run("knight", [(_SHORT, 0.0), (_FULL, 0.0)])
    assert result.success is True
    assert len(backend.calls) == 2


# ---------------------------------------------------------------------------
# The second answer is accepted whatever it says
# ---------------------------------------------------------------------------


async def test_second_short_report_is_released_never_a_third_dispatch() -> None:
    result, backend, events = await _run("knight", [(_SHORT, 0.0), (_SHORT_AGAIN, 0.0)])
    assert len(backend.calls) == 2, "a third dispatch was made"
    assert result.success is True
    assert _verdicts(events) == ["block", "released"]
    _assert_event(events[0], "block", ["tests_added"])
    _assert_event(events[1], "released", ["tests_added"])
    assert result.stages["s1"].result == _SHORT_AGAIN


async def test_failed_second_dispatch_fails_the_stage() -> None:
    result, backend, events = await _run("knight", [(_SHORT, 0.0), _FAILED])
    assert len(backend.calls) == 2
    assert result.success is False
    assert result.failed_stage == "s1", f"the stage did not fail: {result.error!r}"
    assert _verdicts(events) == ["block", "failed"], "a failed send back must close its record"


def _file(name: str) -> Artifact:
    return Artifact(name=name, content="", artifact_type="file_created")


@pytest.mark.parametrize(
    ("second", "kept"),
    [
        pytest.param([], ["tests/a.py"], id="second-writes-nothing"),
        pytest.param([_file("tests/b.py")], ["tests/a.py", "tests/b.py"], id="second-writes-b"),
    ],
)
async def test_send_back_keeps_the_first_dispatchs_artifacts(
    second: list[Artifact], kept: list[str]
) -> None:
    result, backend, _ = await _run(
        "knight", [(_SHORT, 0.0, [_file("tests/a.py")]), (_FULL, 0.0, second)]
    )
    assert len(backend.calls) == 2, "a report missing 'tests_added' was not sent back"
    names = [a.name for a in result.stages["s1"].artifacts]
    assert names == kept, f"the send back lost the first dispatch's work: {names!r}"


async def test_send_back_pastes_only_the_tail_of_a_long_report() -> None:
    long_report = "## contract\nHEAD-MARK" + "x" * 50_000 + "TAIL-MARK\n## next\nstep\n"
    _, backend, _ = await _run("knight", [(long_report, 0.0), (_FULL, 0.0)])
    assert len(backend.calls) == 2, "a report missing 'tests_added' was not sent back"
    first_task = backend.calls[0][0].task
    second_task = backend.calls[1][0].task
    assert len(second_task) < 25_000 + len(first_task), (
        f"the send back is {len(second_task)} characters; the report was not cut"
    )
    assert "TAIL-MARK" in second_task, "the cut did not keep the report's end"
    assert "HEAD-MARK" not in second_task, "the cut kept the report's start"
    added = set(second_task.splitlines()) - set(first_task.splitlines())
    said = [line for line in added if "cut" in line.lower() or "truncat" in line.lower()]
    assert said, "no line says the report was cut"


# ---------------------------------------------------------------------------
# What is not checked
# ---------------------------------------------------------------------------


async def test_failed_first_dispatch_is_not_checked() -> None:
    result, backend, events = await _run("knight", [_FAILED])
    assert len(backend.calls) == 1, "a failed dispatch was sent back"
    assert result.success is False
    assert events == [], f"a failed dispatch emitted {_HANDS_ON!r}"


async def test_handler_stage_is_not_checked() -> None:
    result, backend, events = await _run("knight", [], handler=True)
    assert result.success is True
    assert backend.calls == []
    assert events == [], f"a handler stage emitted {_HANDS_ON!r}"


@pytest.mark.parametrize("role", ["steward", ""])
async def test_role_without_a_card_is_not_checked(role: str) -> None:
    result, backend, events = await _run(role, [(_SHORT, 0.0)])
    assert result.success is True
    assert len(backend.calls) == 1
    assert events == [], f"role {role!r} has no card yet emitted {_HANDS_ON!r}"


async def test_card_with_checked_false_is_not_checked_but_logged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _unchecked(role: str, folder: Any = None) -> Any:
        return _checked(_shipped_load_card(role, folder), checked=False)

    _patch_load_card(monkeypatch, _unchecked)
    result, backend, events = await _run("knight", [(_SHORT, 0.0)])
    assert result.success is True
    assert len(backend.calls) == 1, "a card saying checked: false had its report sent back"
    assert result.stages["s1"].result == _SHORT
    assert _verdicts(events) == ["unchecked"], "checked: false must log one 'unchecked' event"
    _assert_event(events[0], "unchecked", [])


async def test_card_with_no_sections_is_not_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    real = _checked(_shipped_load_card("knight"))
    bare = dataclasses.replace(real, hands_on=dataclasses.replace(real.hands_on, sections=()))

    def _bare(role: str, folder: Any = None) -> Any:
        return bare

    _patch_load_card(monkeypatch, _bare)
    result, backend, events = await _run("knight", [(_SHORT, 0.0)])
    assert result.success is True
    assert len(backend.calls) == 1
    assert events == [], f"a card with no sections emitted {_HANDS_ON!r}"


# ---------------------------------------------------------------------------
# Faults fail closed
# ---------------------------------------------------------------------------


def _assert_stage_failed_naming(result: Any, name: str) -> None:
    assert result.success is False, f"a {name} in the check let the stage pass"
    assert result.failed_stage == "s1", f"the stage did not fail: {result.error!r}"
    stage = result.stages["s1"]
    assert stage.status == TaskStatus.FAILED, f"the stage envelope is {stage.status!r}"
    assert stage.error is not None, "the failed stage carries no ErrorDetail"
    assert name in stage.error.message, f"the error does not name {name}: {stage.error!r}"
    assert name in (result.error or ""), f"the result does not name {name}: {result.error!r}"


async def test_check_that_raises_reaches_the_run_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reads: list[str] = []

    # The run start ceiling check reads the real card; the hand on check's read faults.
    def _bug(role: str, folder: Any = None) -> Any:
        reads.append(role)
        if len(reads) == 1:
            return _checked(_shipped_load_card(role, folder))
        raise RuntimeError("check bug")

    _patch_load_card(monkeypatch, _bug)
    result, backend, events = await _run("knight", [(_SHORT, 0.0)])
    assert result.success is False, "the check caught a RuntimeError and the pipeline passed"
    assert len(backend.calls) == 1, "a faulted check sent the report back"
    assert events == [], "the check caught an exception that is not a CardError"
    # run()'s boundary reports no failed stage; a stage level failure names one.
    assert result.failed_stage == "", f"failed at a stage, not run(): {result.failed_stage!r}"
    assert "RuntimeError" in (result.error or ""), (
        f"the pipeline's error does not name RuntimeError: {result.error!r}"
    )


async def test_card_that_cannot_load_fails_the_stage(monkeypatch: pytest.MonkeyPatch) -> None:
    reads: list[str] = []

    def _broken(role: str, folder: Any = None) -> Any:
        reads.append(role)
        if len(reads) == 1:
            return _checked(_shipped_load_card(role, folder))
        raise CardError("knight.md: no YAML header between '---' lines")

    _patch_load_card(monkeypatch, _broken)
    # The first read is the run start ceiling check, which must see a real card or it
    # fails the run closed; the card breaks after it, at the hand on check. No tool
    # policy, so the dispatch ceiling does not fail the stage before dispatch.
    result, backend, events = await _run("knight", [(_SHORT, 0.0)], use_policy=False)
    assert len(backend.calls) == 1, "a faulted check sent the report back"
    assert _verdicts(events) == ["fault"]
    assert "CardError" in events[0].fault, f"fault does not name it: {events[0].fault!r}"
    _assert_stage_failed_naming(result, "CardError")


async def test_card_error_on_the_second_report_fails_the_stage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def _second_breaks(report: str, sections: Any) -> list[str]:
        calls.append(report)
        if len(calls) == 1:
            return _shipped_missing_sections(report, sections)
        raise CardError("knight.md: hands_on.sections unreadable")

    _patch_name(monkeypatch, "missing_sections", _second_breaks)
    result, backend, events = await _run("knight", [(_SHORT, 0.0), (_SHORT_AGAIN, 0.0)])
    assert len(backend.calls) == 2, "the short first report was not sent back exactly once"
    assert len(calls) == 2, f"the check read {len(calls)} reports, not the first and second"
    assert _verdicts(events) == ["block", "fault"], "the second check was released, not faulted"
    assert "CardError" in events[1].fault, f"fault does not name it: {events[1].fault!r}"
    _assert_stage_failed_naming(result, "CardError")


# ---------------------------------------------------------------------------
# The event is a first-class event
# ---------------------------------------------------------------------------


def test_hands_on_event_is_in_the_union_and_the_registry() -> None:
    from bonfire.models import events

    cls = getattr(events, "HandsOnChecked", None)
    assert cls is not None, "bonfire.models.events has no HandsOnChecked"
    assert events.EVENT_REGISTRY.get(_HANDS_ON) is cls
    assert cls in events.BonfireEventUnion.__args__[0].__args__
    parsed = events.event_adapter.validate_python(
        {
            "event_type": _HANDS_ON,
            "session_id": "s",
            "sequence": 0,
            "stage_name": "s1",
            "role": "knight",
            "verdict": "released",
            "missing": ["tests_added"],
            "fault": "",
        }
    )
    assert isinstance(parsed, cls)
    assert parsed.category == "card"
