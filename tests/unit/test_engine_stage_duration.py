# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""A stage's duration is measured: ``StageCompleted.duration_seconds``.

Locks commit 3 of the runner dials: the duration runs from the stage's
``StageStarted`` to its ``StageCompleted`` across every iteration, instead of
the ``0.0`` the engine emits today.
"""

from __future__ import annotations

import asyncio

from bonfire.events.bus import EventBus
from bonfire.models.config import PipelineConfig
from bonfire.models.envelope import Envelope, ErrorDetail
from bonfire.models.events import BonfireEvent, StageCompleted
from bonfire.models.plan import StageSpec, WorkflowPlan, WorkflowType
from bonfire.protocols import DispatchOptions


class _HoldingBackend:
    """Holds each call for ``hold`` seconds; fails the first ``fail_first`` calls."""

    def __init__(self, hold: float, fail_first: int = 0) -> None:
        self.hold = hold
        self.fail_first = fail_first
        self.calls = 0

    async def execute(self, envelope: Envelope, *, options: DispatchOptions) -> Envelope:
        self.calls += 1
        if self.hold:
            await asyncio.sleep(self.hold)
        if self.calls <= self.fail_first:
            return envelope.with_error(ErrorDetail(error_type="agent", message="not yet"))
        return envelope.with_result("done", cost_usd=0.01)

    async def health_check(self) -> bool:
        return True


class _EventCollector:
    def __init__(self) -> None:
        self.events: list[BonfireEvent] = []

    async def __call__(self, event: BonfireEvent) -> None:
        self.events.append(event)


async def _completed_duration(backend: _HoldingBackend, max_iterations: int = 1) -> float:
    from bonfire.engine.pipeline import PipelineEngine

    bus = EventBus()
    collector = _EventCollector()
    bus.subscribe_all(collector)
    engine = PipelineEngine(backend=backend, bus=bus, config=PipelineConfig())
    plan = WorkflowPlan(
        name="timed",
        workflow_type=WorkflowType.STANDARD,
        stages=[StageSpec(name="s1", agent_name="s1", max_iterations=max_iterations)],
    )
    result = await engine.run(plan)
    assert result.success is True, result.error
    completed = [e for e in collector.events if isinstance(e, StageCompleted)]
    assert len(completed) == 1
    return completed[0].duration_seconds


async def test_duration_covers_the_backend_hold() -> None:
    duration = await _completed_duration(_HoldingBackend(hold=0.2))
    assert duration >= 0.2, f"StageCompleted.duration_seconds is {duration}, not measured"


async def test_duration_spans_every_iteration() -> None:
    backend = _HoldingBackend(hold=0.1, fail_first=1)
    duration = await _completed_duration(backend, max_iterations=2)
    assert backend.calls == 2
    assert duration >= 0.2, f"duration {duration} does not span both iterations"


async def test_instant_backend_has_a_small_duration() -> None:
    duration = await _completed_duration(_HoldingBackend(hold=0))
    assert 0 <= duration < 1
