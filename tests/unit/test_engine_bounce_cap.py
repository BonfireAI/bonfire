# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""The bounce cap is a dial: ``StageSpec.max_bounces`` and ``WorkflowPlan.max_bounces_total``.

It proves that a failed gate may send work back as many
times as the stage's dial allows (default 1, the single bounce the engine always
allowed), never more than the
run wide cap, and a halt at either cap says ``bounce cap reached`` and which cap.

The dials are set through ``model_validate``, the path a plan read from data
takes; the models refuse an unknown key, so a misspelled dial cannot pass unseen.
"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from bonfire.events.bus import EventBus
from bonfire.models.config import PipelineConfig
from bonfire.models.envelope import Envelope
from bonfire.models.events import BonfireEvent, PipelineFailed
from bonfire.models.plan import GateContext, GateResult, StageSpec, WorkflowPlan
from bonfire.protocols import DispatchOptions

_CAP = "bounce cap reached"
_GATE_MESSAGE = "fix it"


class _CountingBackend:
    """Completes every envelope at a fixed cost and records each call."""

    def __init__(self, cost: float = 0.01) -> None:
        self.cost = cost
        self.calls: list[Envelope] = []

    async def execute(self, envelope: Envelope, *, options: DispatchOptions) -> Envelope:
        self.calls.append(envelope)
        return envelope.with_result(f"{envelope.agent_name} done", cost_usd=self.cost)

    async def health_check(self) -> bool:
        return True

    def ran(self, agent_name: str) -> int:
        return sum(1 for c in self.calls if c.agent_name == agent_name)


class _FailThenPassGate:
    """Fails its first ``fails`` evaluations, then passes."""

    def __init__(self, fails: int) -> None:
        self.fails = fails
        self.calls = 0

    async def evaluate(self, envelope: Envelope, context: GateContext) -> GateResult:
        self.calls += 1
        if self.calls <= self.fails:
            return GateResult(
                gate_name="check", passed=False, severity="error", message=_GATE_MESSAGE
            )
        return GateResult(gate_name="check", passed=True, severity="info", message="ok")


class _OddCallsFailGate:
    """Fails every odd numbered evaluation: one failure, then a pass, per run."""

    def __init__(self) -> None:
        self.calls = 0

    async def evaluate(self, envelope: Envelope, context: GateContext) -> GateResult:
        self.calls += 1
        passed = self.calls % 2 == 0
        return GateResult(gate_name="check", passed=passed, severity="error", message="odd")


class _RoundMessageGate:
    """Always fails, naming the evaluation it is: ``round 1``, ``round 2``, ..."""

    def __init__(self) -> None:
        self.calls = 0

    async def evaluate(self, envelope: Envelope, context: GateContext) -> GateResult:
        self.calls += 1
        return GateResult(
            gate_name="check", passed=False, severity="error", message=f"round {self.calls}"
        )


class _EventCollector:
    def __init__(self) -> None:
        self.events: list[BonfireEvent] = []

    async def __call__(self, event: BonfireEvent) -> None:
        self.events.append(event)

    def of_type(self, event_cls: type) -> list[BonfireEvent]:
        return [e for e in self.events if type(e) is event_cls]


def _make_engine(
    backend: _CountingBackend,
    gate_registry: dict[str, Any],
    bus: EventBus | None = None,
):
    from bonfire.engine.pipeline import PipelineEngine

    return PipelineEngine(
        backend=backend,
        bus=bus or EventBus(),
        config=PipelineConfig(),
        gate_registry=gate_registry,
    )


def _gated(name: str, gate: str, depends_on: str, **dials: Any) -> StageSpec:
    return StageSpec.model_validate(
        {
            "name": name,
            "agent_name": name,
            "gates": [gate],
            "on_gate_failure": "fixer",
            "depends_on": [depends_on],
            **dials,
        }
    )


def _one_gate_plan(**stage_dials: Any) -> WorkflowPlan:
    fixer = StageSpec(name="fixer", agent_name="fixer")
    return WorkflowPlan.model_validate(
        {
            "name": "cap",
            "workflow_type": "standard",
            "stages": [fixer, _gated("s1", "check", "fixer", **stage_dials)],
        }
    )


def _two_gate_plan(**plan_dials: Any) -> WorkflowPlan:
    fixer = StageSpec(name="fixer", agent_name="fixer")
    return WorkflowPlan.model_validate(
        {
            "name": "cap2",
            "workflow_type": "standard",
            "stages": [
                fixer,
                _gated("s1", "g1", "fixer", max_bounces=2),
                _gated("s2", "g2", "s1", max_bounces=2),
            ],
            **plan_dials,
        }
    )


async def test_three_bounces_allowed_recovers_after_two_failures() -> None:
    backend = _CountingBackend()
    engine = _make_engine(backend, {"check": _FailThenPassGate(fails=2)})
    result = await engine.run(_one_gate_plan(max_bounces=3))
    assert result.success is True, f"max_bounces=3 outlasts two failures: {result.error}"
    assert backend.ran("fixer") == 3
    assert backend.ran("s1") == 3
    assert result.total_cost_usd == pytest.approx(len(backend.calls) * backend.cost)


async def test_default_cap_halts_after_one_bounce() -> None:
    backend = _CountingBackend()
    engine = _make_engine(backend, {"check": _FailThenPassGate(fails=2)})
    plan = _one_gate_plan()
    assert plan.stages[1].model_dump().get("max_bounces") == 1, "StageSpec.max_bounces default"
    result = await engine.run(plan)
    assert result.success is False
    assert backend.ran("fixer") == 2
    assert _CAP in result.error
    assert "max_bounces" in result.error and "max_bounces_total" not in result.error
    assert _GATE_MESSAGE in result.error


async def test_zero_bounces_halts_at_once_even_with_a_target() -> None:
    backend = _CountingBackend()
    engine = _make_engine(backend, {"check": _FailThenPassGate(fails=1)})
    result = await engine.run(_one_gate_plan(max_bounces=0))
    assert result.success is False
    assert backend.ran("fixer") == 1, "max_bounces=0 must never rerun the target"
    assert _CAP in result.error


async def test_run_wide_cap_halts_at_the_second_stage() -> None:
    backend = _CountingBackend()
    gates = {"g1": _FailThenPassGate(fails=1), "g2": _FailThenPassGate(fails=1)}
    engine = _make_engine(backend, gates)
    result = await engine.run(_two_gate_plan(max_bounces_total=1))
    assert result.success is False, "max_bounces_total=1 must stop the second bounce"
    assert result.failed_stage == "s2"
    assert backend.ran("fixer") == 2
    assert _CAP in result.error
    assert "max_bounces_total" in result.error


async def test_two_stage_plan_without_run_cap_succeeds() -> None:
    backend = _CountingBackend()
    gates = {"g1": _FailThenPassGate(fails=1), "g2": _FailThenPassGate(fails=1)}
    engine = _make_engine(backend, gates)
    plan = _two_gate_plan()
    dumped = plan.model_dump()
    assert "max_bounces_total" in dumped, "WorkflowPlan.max_bounces_total is missing"
    assert dumped["max_bounces_total"] is None
    result = await engine.run(plan)
    assert result.success is True, result.error


async def test_pipeline_failed_carries_the_cap_reason() -> None:
    bus = EventBus()
    collector = _EventCollector()
    bus.subscribe_all(collector)
    engine = _make_engine(_CountingBackend(), {"check": _FailThenPassGate(fails=2)}, bus=bus)
    result = await engine.run(_one_gate_plan())
    failed = collector.of_type(PipelineFailed)
    assert len(failed) == 1
    assert _CAP in failed[0].error_message
    assert failed[0].error_message == result.error


def test_negative_stage_cap_is_refused() -> None:
    with pytest.raises(ValidationError):
        StageSpec.model_validate({"name": "s1", "agent_name": "s1", "max_bounces": -1})


def test_negative_run_cap_is_refused() -> None:
    with pytest.raises(ValidationError):
        WorkflowPlan.model_validate(
            {
                "name": "cap",
                "workflow_type": "standard",
                "stages": [{"name": "s1", "agent_name": "s1"}],
                "max_bounces_total": -1,
            }
        )


async def test_run_cap_counts_per_run_on_one_engine() -> None:
    backend = _CountingBackend()
    engine = _make_engine(backend, {"check": _OddCallsFailGate()})
    plan = WorkflowPlan.model_validate(
        {
            "name": "twice",
            "workflow_type": "standard",
            "stages": [
                StageSpec(name="fixer", agent_name="fixer"),
                _gated("s1", "check", "fixer"),
            ],
            "max_bounces_total": 1,
        }
    )
    first = await engine.run(plan)
    second = await engine.run(plan)
    assert first.success is True, first.error
    assert second.success is True, f"second run kept the first's count: {second.error}"


async def test_cap_halt_carries_the_last_gate_message() -> None:
    gate = _RoundMessageGate()
    engine = _make_engine(_CountingBackend(), {"check": gate})
    result = await engine.run(_one_gate_plan(max_bounces=2))
    assert result.success is False
    last = f"round {gate.calls}"
    assert gate.calls == 3
    assert last in result.error
    assert "round 1" not in result.error


# "A two round bounce" is read as both endings: recovery, and a cap halt after two rounds.
@pytest.mark.parametrize(("fails", "succeeds"), [(2, True), (3, False)])
async def test_stage_costs_sum_to_the_total_after_two_rounds(fails: int, succeeds: bool) -> None:
    backend = _CountingBackend()
    engine = _make_engine(backend, {"check": _FailThenPassGate(fails=fails)})
    result = await engine.run(_one_gate_plan(max_bounces=2))
    assert result.success is succeeds, result.error
    assert backend.ran("s1") == 3
    assert result.total_cost_usd == pytest.approx(len(backend.calls) * backend.cost)
    stage_sum = sum(env.cost_usd for env in result.stages.values())
    assert stage_sum == pytest.approx(result.total_cost_usd), {
        name: env.cost_usd for name, env in result.stages.items()
    }
