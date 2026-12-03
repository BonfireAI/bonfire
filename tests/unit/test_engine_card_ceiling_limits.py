# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""The engine holds every stage to its card before the first dispatch.

Locks amendment 4 item 3: a plan built in code with ``max_iterations`` above
the card's ``tries`` or ``max_bounces`` above its ``bounces`` fails the run with
no dispatch at all, and the halt names the card ceiling, the stage, the field,
the number asked and the card's number. A role with no card passes.
"""

from __future__ import annotations

import pytest

from bonfire.agent.cards import CardError, load_card
from bonfire.events.bus import EventBus
from bonfire.models.config import PipelineConfig
from bonfire.models.envelope import Envelope
from bonfire.models.events import BonfireEvent, PipelineFailed
from bonfire.models.plan import StageSpec, WorkflowPlan, WorkflowType
from bonfire.protocols import DispatchOptions


class _CountingBackend:
    """Answers with a heading for each section the knight card asks for, checked or not."""

    def __init__(self) -> None:
        self.calls = 0
        sections = load_card("knight").hands_on.sections
        self.report = "\n\n".join(f"## {section}\n\nwritten." for section in sections)

    async def execute(self, envelope: Envelope, *, options: DispatchOptions) -> Envelope:
        self.calls += 1
        return envelope.with_result(self.report, cost_usd=0.01)

    async def health_check(self) -> bool:
        return True


class _EventCollector:
    def __init__(self) -> None:
        self.events: list[BonfireEvent] = []

    async def __call__(self, event: BonfireEvent) -> None:
        self.events.append(event)


async def _run(*stages: StageSpec) -> tuple[_CountingBackend, object, list[PipelineFailed]]:
    from bonfire.engine.pipeline import PipelineEngine

    backend = _CountingBackend()
    bus = EventBus()
    collector = _EventCollector()
    bus.subscribe_all(collector)
    engine = PipelineEngine(backend=backend, bus=bus, config=PipelineConfig())
    plan = WorkflowPlan(name="ceiling", workflow_type=WorkflowType.STANDARD, stages=list(stages))
    result = await engine.run(plan)
    failed = [e for e in collector.events if isinstance(e, PipelineFailed)]
    return backend, result, failed


def _assert_ceiling_halt(result, failed, backend, field: str, asked: int, card: int) -> None:
    assert result.success is False, "a stage above its card ran"
    assert backend.calls == 0, f"the backend was called {backend.calls} times before the halt"
    assert len(failed) == 1
    for text in (result.error, failed[0].error_message):
        assert "card ceiling" in text
        assert "write_tests" in text
        assert field in text
        assert str(asked) in text and str(card) in text


def _knight_bounces() -> int:
    bounces = getattr(load_card("knight").limits, "bounces", None)
    assert bounces is not None, "the knight card carries no limits.bounces"
    return bounces


async def test_iterations_above_the_card_fail_before_any_dispatch() -> None:
    tries = load_card("knight").limits.tries
    assert tries is not None and tries < 4
    stage = StageSpec(name="write_tests", agent_name="knight", role="knight", max_iterations=4)
    backend, result, failed = await _run(stage)
    _assert_ceiling_halt(result, failed, backend, "max_iterations", 4, tries)


async def test_bounces_above_the_card_fail_before_any_dispatch() -> None:
    bounces = _knight_bounces()
    asked = bounces + 1
    stage = StageSpec(name="write_tests", agent_name="knight", role="knight", max_bounces=asked)
    backend, result, failed = await _run(stage)
    _assert_ceiling_halt(result, failed, backend, "max_bounces", asked, bounces)


async def test_plan_within_both_ceilings_runs() -> None:
    card = load_card("knight").limits
    assert card.tries is not None
    knight = StageSpec(
        name="write_tests",
        agent_name="knight",
        role="knight",
        max_iterations=card.tries,
        max_bounces=_knight_bounces(),
    )
    cardless = StageSpec(name="lint", agent_name="linter", role="linter", max_iterations=9)
    backend, result, failed = await _run(knight, cardless)
    assert result.success is True, result.error
    assert backend.calls == 2
    assert failed == []


async def test_knight_card_that_cannot_load_fails_before_any_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = load_card

    def broken(role: str, *args: object, **kwargs: object) -> object:
        if role == "knight":
            raise CardError("knight.md: no YAML header between '---' lines")
        return real(role, *args, **kwargs)

    monkeypatch.setattr("bonfire.agent.cards.load_card", broken)
    monkeypatch.setattr("bonfire.engine.pipeline.load_card", broken)
    stage = StageSpec(name="write_tests", agent_name="knight", role="knight")
    backend, result, failed = await _run(stage)
    assert result.success is False, "a stage whose card cannot load ran"
    assert backend.calls == 0, f"the backend was called {backend.calls} times before the halt"
    assert len(failed) == 1
    assert "card ceiling" in result.error
    assert "card ceiling" in failed[0].error_message
