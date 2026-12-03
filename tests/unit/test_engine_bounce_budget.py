# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""The budget holds inside the bounce loop.

Before each bounce dispatch, the bounce target's and the retried stage's, the engine
compares the run's spend so far with ``WorkflowPlan.budget_usd`` and refuses the
dispatch at or past it, so a bounce overruns the budget by at most one stage execution,
which is one dispatch when the stage makes one try, as here.

Every plan here lists the gated stage before its bounce target with no dependency
between them: the validator refuses a target that depends on the stage it serves
(a cycle through ``on_gate_failure``), and listing the target first would dispatch it
before the stage. The target therefore also runs once as its own stage, but only
when the gated stage's bounce ends green.
"""

from __future__ import annotations

from bonfire.events.bus import EventBus
from bonfire.models.config import PipelineConfig
from bonfire.models.envelope import Envelope
from bonfire.models.events import BonfireEvent, PipelineFailed
from bonfire.models.plan import GateContext, GateResult, WorkflowPlan
from bonfire.protocols import DispatchOptions

_GATE_MESSAGE = "fix it"


class _CountingBackend:
    """Completes every envelope at a fixed cost and records each call."""

    def __init__(self, cost: float = 1.0) -> None:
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


def _always_failing_gate() -> _FailThenPassGate:
    return _FailThenPassGate(fails=10_000)


class _EventCollector:
    def __init__(self) -> None:
        self.events: list[BonfireEvent] = []

    async def __call__(self, event: BonfireEvent) -> None:
        self.events.append(event)

    def of_type(self, event_cls: type) -> list[BonfireEvent]:
        return [e for e in self.events if type(e) is event_cls]


def _make_engine(backend: _CountingBackend, gate: _FailThenPassGate, bus: EventBus | None = None):
    from bonfire.engine.pipeline import PipelineEngine

    return PipelineEngine(
        backend=backend,
        bus=bus or EventBus(),
        config=PipelineConfig(),
        gate_registry={"check": gate},
    )


def _plan(budget: float, max_bounces: int, role: str = "") -> WorkflowPlan:
    return WorkflowPlan.model_validate(
        {
            "name": "budget",
            "workflow_type": "standard",
            "budget_usd": budget,
            "stages": [
                {
                    "name": "s1",
                    "agent_name": "s1",
                    "role": role,
                    "gates": ["check"],
                    "on_gate_failure": "fixer",
                    "max_bounces": max_bounces,
                },
                {"name": "fixer", "agent_name": "fixer"},
            ],
        }
    )


async def test_a_stage_with_no_card_stops_bouncing_at_the_budget() -> None:
    backend = _CountingBackend()
    engine = _make_engine(backend, _always_failing_gate())
    result = await engine.run(_plan(budget=2.0, max_bounces=40))
    assert len(backend.calls) == 2, (
        f"the bounce loop dispatched {len(backend.calls)} times on a 2 dollar budget; "
        "the stage and the bounce target spend it, so the retry must not start"
    )
    assert result.success is False, "a run that hit its budget inside a bounce reported success"
    assert result.total_cost_usd == 2.0, (
        f"the run reported {result.total_cost_usd} dollars spent, not the 2.0 its two "
        "dispatches cost"
    )


async def test_a_prover_stage_stops_bouncing_at_the_budget() -> None:
    backend = _CountingBackend()
    engine = _make_engine(backend, _always_failing_gate())
    result = await engine.run(_plan(budget=2.0, max_bounces=3, role="prover"))
    assert "card ceiling" not in (result.error or ""), (
        f"the prover card refused max_bounces=3, so the bounce loop never ran: {result.error}"
    )
    assert len(backend.calls) == 2, (
        f"the prover's bounce loop dispatched {len(backend.calls)} times on a 2 dollar "
        "budget; the retry after the bounce target must not start"
    )
    assert result.success is False, "a prover run that hit its budget reported success"
    assert result.total_cost_usd == 2.0, (
        f"the prover run reported {result.total_cost_usd} dollars spent, not 2.0"
    )


async def test_the_budget_halt_names_the_budget_and_the_failing_stage() -> None:
    bus = EventBus()
    collector = _EventCollector()
    bus.subscribe_all(collector)
    engine = _make_engine(_CountingBackend(), _always_failing_gate(), bus=bus)
    result = await engine.run(_plan(budget=2.0, max_bounces=40))
    failed = collector.of_type(PipelineFailed)
    assert len(failed) == 1, f"expected one PipelineFailed event, saw {len(failed)}"
    assert "budget" in (result.error or "").lower(), (
        f"the run's error does not say the budget stopped it: {result.error!r}"
    )
    assert "budget" in failed[0].error_message.lower(), (
        f"the PipelineFailed event does not say the budget stopped it: {failed[0].error_message!r}"
    )
    assert result.failed_stage == "s1", (
        f"the run blamed stage {result.failed_stage!r}, not the gated stage 's1'"
    )
    assert failed[0].failed_stage == "s1", (
        f"the PipelineFailed event blamed stage {failed[0].failed_stage!r}, not 's1'"
    )


async def test_a_funded_run_still_halts_at_the_bounce_cap() -> None:
    backend = _CountingBackend()
    engine = _make_engine(backend, _always_failing_gate())
    result = await engine.run(_plan(budget=100.0, max_bounces=2))
    assert result.success is False, "an always failing gate let the run succeed"
    assert "bounce cap reached" in (result.error or ""), (
        f"a run with 95 dollars to spare halted for another reason than the cap: {result.error!r}"
    )
    assert "budget" not in (result.error or "").lower(), (
        f"a run far inside its budget was halted by the budget check: {result.error!r}"
    )
    assert len(backend.calls) == 5, (
        f"the stage and two bounce rounds make 5 dispatches, the run made {len(backend.calls)}"
    )


async def test_the_budget_is_checked_before_the_retry_as_well_as_the_target() -> None:
    backend = _CountingBackend()
    engine = _make_engine(backend, _always_failing_gate())
    result = await engine.run(_plan(budget=1.5, max_bounces=5))
    assert len(backend.calls) == 2, (
        f"the run made {len(backend.calls)} dispatches on a 1.50 dollar budget; the target "
        "starts at 1.00 spent and the retry at 2.00 must be refused"
    )
    assert backend.ran("fixer") == 1, (
        f"the bounce target ran {backend.ran('fixer')} times; at 1.00 of 1.50 spent it "
        "must run exactly once"
    )
    assert result.success is False, "a run past its budget reported success"
    assert result.total_cost_usd == 2.0, (
        f"the run reported {result.total_cost_usd} dollars, not the 2.0 its one allowed "
        "overrun costs"
    )
    assert "budget" in (result.error or "").lower(), (
        f"the halt before the retry does not name the budget: {result.error!r}"
    )


# Not in the contract; added by the test writer. Without it, a check placed only
# before the retry would pass every case above.
async def test_a_spent_budget_refuses_the_bounce_target_itself() -> None:
    backend = _CountingBackend()
    engine = _make_engine(backend, _always_failing_gate())
    result = await engine.run(_plan(budget=1.0, max_bounces=5))
    assert backend.ran("fixer") == 0, (
        f"the bounce target ran {backend.ran('fixer')} times with the whole 1 dollar "
        "budget already spent"
    )
    assert len(backend.calls) == 1, f"expected only the stage's dispatch, saw {len(backend.calls)}"
    assert result.success is False, "a run at its budget reported success"
    assert result.total_cost_usd == 1.0, f"the run reported {result.total_cost_usd}, not 1.0"
    assert "budget" in (result.error or "").lower(), (
        f"the halt before the target does not name the budget: {result.error!r}"
    )


async def test_a_bounce_that_ends_green_within_budget_passes() -> None:
    backend = _CountingBackend()
    engine = _make_engine(backend, _FailThenPassGate(fails=1))
    result = await engine.run(_plan(budget=10.0, max_bounces=3))
    assert result.success is True, f"a bounce that recovered within budget failed: {result.error}"
    assert backend.ran("s1") == 2, (
        f"the gated stage ran {backend.ran('s1')} times; once, then one retry, is 2"
    )
    # The bounce path is 3 dispatches; the target then runs once more as its own stage.
    assert len(backend.calls) == 4, (
        f"expected the 3 dispatch bounce path plus the target's own stage, 4 in all, "
        f"saw {len(backend.calls)}"
    )
