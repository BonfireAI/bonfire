# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""Pipeline execution engine -- the heart of Bonfire.

Executes a WorkflowPlan as a DAG of stages using TopologicalSorter.
Features: parallel groups via TaskGroup, gate evaluation, bounce-back,
iteration/retry, budget enforcement, event emission, resume from checkpoint.

``PipelineEngine.run()`` NEVER raises -- always returns a PipelineResult.

Sage decisions enforced:
    D3: No ``compiler`` kwarg -- passing it raises ``TypeError``.
    D5: A raising gate is caught by the pipeline's outer try/except.
    D6: ``budget_remaining_usd`` clamped at zero.
    D7: Bounce cap is a dial -- target runs, original re-runs, gates re-evaluate,
        repeated while they fail and both ``StageSpec.max_bounces`` (default 1,
        today's single bounce) and ``WorkflowPlan.max_bounces_total`` (default
        ``None``, no run wide cap) allow another; a cap halt says which cap.
    D8: PipelineResult has exactly 8 fields (frozen).
    D11: ``PipelineConfig`` has no ``dispatch_timeout_seconds``; pass
         ``timeout_seconds=None`` to ``execute_with_retry``.
"""

from __future__ import annotations

import asyncio
import time
from graphlib import TopologicalSorter
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from bonfire.agent.cards import load_card, missing_sections, verdict_problem
from bonfire.dispatch.card_ceiling import _card_role, wrap_backend
from bonfire.dispatch.runner import execute_with_retry
from bonfire.engine import factory
from bonfire.engine.checkpoint import write_progress
from bonfire.engine.context import ContextBuilder
from bonfire.engine.gates import UnknownGateError
from bonfire.engine.model_resolver import resolve_dispatch_model
from bonfire.models.envelope import Envelope, ErrorDetail, TaskStatus, accumulate_artifacts
from bonfire.models.events import (
    BonfireEvent,
    HandsOnChecked,
    PipelineCompleted,
    PipelineFailed,
    PipelineStarted,
    QualityFailed,
    QualityPassed,
    StageCompleted,
    StageFailed,
    StageSkipped,
    StageStarted,
)
from bonfire.models.plan import GateContext, GateResult, StageSpec, WorkflowPlan
from bonfire.protocols import DispatchOptions

if TYPE_CHECKING:
    from bonfire.dispatch.tool_policy import ToolPolicy
    from bonfire.engine.checkpoint import CheckpointSink
    from bonfire.events.bus import EventBus
    from bonfire.models.config import BonfireSettings, PipelineConfig
    from bonfire.protocols import AgentBackend, QualityGate, StageHandler


# ---------------------------------------------------------------------------
# PipelineResult -- frozen Pydantic model
# ---------------------------------------------------------------------------


_PASTED_REPORT_LIMIT = 20_000  # characters of the first report pasted into a send back
_AMBIGUOUS_ASK = (
    "Your verdict line, or the line after it, names more than one of PASS, FAIL and "
    "BLOCKING. Give one overall verdict line, for example '## Verdict: PASS', and finish again."
)


class PipelineResult(BaseModel):
    """Immutable result of a full pipeline run."""

    model_config = ConfigDict(frozen=True)

    success: bool
    session_id: str
    stages: dict[str, Envelope] = Field(default_factory=dict)
    total_cost_usd: float = 0.0
    duration_seconds: float = 0.0
    error: str = ""
    failed_stage: str = ""
    gate_failure: GateResult | None = None


# ---------------------------------------------------------------------------
# PipelineEngine
# ---------------------------------------------------------------------------


class PipelineEngine:
    """Executes a WorkflowPlan as a DAG with gates, bounces, and budget control.

    Constructor accepts all dependencies via keyword-only arguments.
    ``run()`` is the sole public method -- a never-raise shell around
    ``_run_inner()``.

    Known limitation: budget enforcement is group-boundary, not mid-group.
    A long-running stage inside a parallel group cannot be cancelled when
    the budget is exceeded mid-execution; the watchdog only fires between
    groups. Future enhancement: cancellation-aware budget watchdog.
    """

    def __init__(
        self,
        *,
        backend: AgentBackend,
        bus: EventBus,
        config: PipelineConfig,
        handlers: dict[str, StageHandler] | None = None,
        gate_registry: dict[str, QualityGate] | None = None,
        context_builder: ContextBuilder | None = None,
        project_root: Any | None = None,
        tool_policy: ToolPolicy | None = None,
        settings: BonfireSettings | None = None,
        checkpoint_sink: CheckpointSink | None = None,
    ) -> None:
        self._backend = wrap_backend(backend, bus=bus)
        self._bus = bus
        self._config = config
        self._handlers = handlers or {}
        self._gates = gate_registry or {}
        self._context_builder = context_builder or ContextBuilder()
        self._project_root = project_root
        self._tool_policy = tool_policy
        self._settings = settings if settings is not None else factory.load_settings_or_default()
        self._checkpoint_sink = checkpoint_sink
        # Bounces spent so far, per running session; dropped when the run ends.
        self._run_bounces: dict[str, int] = {}

    # -- Public API ----------------------------------------------------------

    async def run(
        self,
        plan: WorkflowPlan,
        *,
        session_id: str | None = None,
        completed: dict[str, Envelope] | None = None,
        initial_envelope: Envelope | None = None,
    ) -> PipelineResult:
        """Execute a workflow plan. NEVER raises -- returns PipelineResult.

        Outer-exception branch (everything not caught by an inner per-stage
        try/except) emits :class:`PipelineFailed` BEFORE returning the
        failed result. This closes the bus-vs-``PipelineResult``
        parity gap on this halt branch: without the emit, every observer
        subscribed to ``PipelineFailed`` (``CostLedgerConsumer``,
        ``DisplayConsumer``, ``XPConsumer``) silently missed the halt;
        the persisted ledger had no row, the CLI showed nothing, and the
        XP calculator never penalized the run.
        """
        sid = session_id or uuid4().hex[:12]
        start = time.monotonic()
        # Pre-seed the completed dict so the outer-exception branch can
        # report ``stages_completed = len(seen_so_far)``. The dict is
        # passed by reference into ``_run_inner`` which mutates it as
        # stages finish, so by the time the outer ``except`` catches an
        # exception the count reflects every stage that completed before
        # the halt fired.
        stages_seen: dict[str, Envelope] = dict(completed or {})
        try:
            try:
                return await self._run_inner(plan, sid, stages_seen, start, initial_envelope)
            finally:
                self._run_bounces.pop(sid, None)
        except Exception as exc:  # noqa: BLE001
            duration = time.monotonic() - start
            error_msg = str(exc)
            # Best-effort total_cost reconstruction from whatever stages
            # the inner loop managed to populate before the exception
            # fired. ``sum(env.cost_usd for env in stages_seen.values())``
            # matches the engine accumulator on the success path.
            total_cost = sum(env.cost_usd for env in stages_seen.values())
            await self._emit(
                PipelineFailed(
                    session_id=sid,
                    sequence=0,
                    failed_stage="",
                    error_message=error_msg,
                    total_cost_usd=total_cost,
                    # Sentinel: outer-exception halts cannot name a
                    # specific bounce-target handler. ``__outer__`` is
                    # distinct from ``None`` (which the schema uses for
                    # non-bounce halt branches) and from a real handler
                    # name (which the bounce-target branch sets).
                    # Operators reading the bus can grep for ``__outer__``
                    # to distinguish outer-exception halts from every
                    # other halt shape.
                    failed_handler="__outer__",
                    duration_seconds=duration,
                    stages_completed=len(stages_seen),
                )
            )
            return PipelineResult(
                success=False,
                session_id=sid,
                stages=stages_seen,
                total_cost_usd=total_cost,
                error=error_msg,
                duration_seconds=duration,
            )

    # -- Core pipeline loop --------------------------------------------------

    async def _run_inner(
        self,
        plan: WorkflowPlan,
        session_id: str,
        completed: dict[str, Envelope],
        start: float,
        initial_envelope: Envelope | None = None,
    ) -> PipelineResult:
        """The real pipeline execution logic.

        The caller (``run``) passes a mutable ``completed`` dict that
        this method MUTATES in place as stages finish. On the
        outer-exception path (an unexpected raise here), ``run``'s
        ``except`` branch reads the same dict to populate
        ``PipelineFailed.stages_completed`` and reconstruct
        ``total_cost_usd``. Re-binding to a fresh ``dict(completed)``
        would orphan the outer's view; mutate-in-place is load-bearing.
        """
        stages_done: dict[str, Envelope] = completed
        # Resume path: pre-completed stages already incurred cost in their
        # original run. Seed total_cost from them so budget accounting and
        # result.total_cost_usd reflect the full pipeline spend, not just the
        # post-resume tail.
        total_cost = sum(env.cost_usd for env in stages_done.values())
        stage_map = self._build_stage_map(plan)

        # Emit PipelineStarted
        await self._emit(
            PipelineStarted(
                session_id=session_id,
                sequence=0,
                plan_name=plan.name,
                budget_usd=plan.budget_usd,
            )
        )

        # No dispatch happens for a plan that asks more of a card than it allows.
        breach = self._card_ceiling_breach(plan)
        if breach is not None:
            duration = time.monotonic() - start
            await self._emit(
                PipelineFailed(
                    session_id=session_id,
                    sequence=0,
                    failed_stage="",
                    error_message=breach,
                    total_cost_usd=total_cost,
                    duration_seconds=duration,
                    stages_completed=len(stages_done),
                )
            )
            return PipelineResult(
                success=False,
                session_id=session_id,
                stages=stages_done,
                total_cost_usd=total_cost,
                duration_seconds=duration,
                error=breach,
            )

        # Emit StageSkipped for pre-completed stages
        for name in completed:
            await self._emit(
                StageSkipped(
                    session_id=session_id,
                    sequence=0,
                    stage_name=name,
                    reason="pre-completed (resume)",
                )
            )

        # Build DAG -- skip already-completed stages
        skip = set(completed.keys())
        dag = self._build_dag(plan, skip)
        dag.prepare()

        while dag.is_active():
            ready = list(dag.get_ready())
            if not ready:
                break

            # Group by parallel_group for concurrent execution
            groups = self._group_stages(ready, stage_map)

            for group_stages in groups:
                halt, total_cost = await self._run_stage_group(
                    group_stages,
                    stage_map,
                    stages_done,
                    total_cost,
                    start,
                    session_id,
                    plan,
                    initial_envelope,
                )
                if halt is not None:
                    return halt

                # Every stage here passed its gates, so the record can advance.
                # Before the budget check below, not after: this group was paid
                # for whether or not the next line halts, and a halt discarding
                # the record would bill it again on the next attempt.
                write_progress(self._checkpoint_sink, session_id, stages_done, total_cost, plan)

                # Budget check after each group
                if total_cost > plan.budget_usd:
                    duration = time.monotonic() - start
                    error_msg = f"Budget exceeded: ${total_cost:.2f} > ${plan.budget_usd:.2f}"
                    await self._emit(
                        PipelineFailed(
                            session_id=session_id,
                            sequence=0,
                            failed_stage="",
                            error_message=error_msg,
                            total_cost_usd=total_cost,
                            duration_seconds=duration,
                            stages_completed=len(stages_done),
                        )
                    )
                    return PipelineResult(
                        success=False,
                        session_id=session_id,
                        stages=stages_done,
                        total_cost_usd=total_cost,
                        duration_seconds=duration,
                        error=error_msg,
                    )

            # Mark all ready nodes as done in the DAG
            for name in ready:
                dag.done(name)

        # Success
        duration = time.monotonic() - start
        await self._emit(
            PipelineCompleted(
                session_id=session_id,
                sequence=0,
                total_cost_usd=total_cost,
                duration_seconds=duration,
                stages_completed=len(stages_done),
            )
        )
        return PipelineResult(
            success=True,
            session_id=session_id,
            stages=stages_done,
            total_cost_usd=total_cost,
            duration_seconds=duration,
        )

    @staticmethod
    def _card_ceiling_breach(plan: WorkflowPlan) -> str | None:
        """The first stage asking more than its card allows, as a halt message, else ``None``.

        A role with no card passes. Any fault reading a card halts the run, as the plan
        loader does; dispatch refuses only on a ``CardError`` and dispatches anyway on
        other faults.
        """
        for stage in plan.stages:
            role = _card_role(stage.role)
            if role is None:
                continue
            try:
                limits = load_card(role).limits
            except Exception as exc:  # noqa: BLE001 - an unreadable card halts the run
                return (
                    f"card ceiling: stage '{stage.name}' cannot be checked, the {role} "
                    f"card cannot be loaded: {type(exc).__name__}: {exc}"
                )
            for field, asked, allowed in (
                ("max_iterations", stage.max_iterations, limits.tries),
                ("max_bounces", stage.max_bounces, limits.bounces),
            ):
                if allowed is not None and asked > allowed:
                    return (
                        f"card ceiling: stage '{stage.name}' asks for {field} {asked}, "
                        f"above the {role} card's limit of {allowed}"
                    )
        return None

    # -- Parallel / single group dispatch ------------------------------------

    async def _run_stage_group(
        self,
        group_stages: list[str],
        stage_map: dict[str, StageSpec],
        stages_done: dict[str, Envelope],
        total_cost: float,
        start: float,
        session_id: str,
        plan: WorkflowPlan,
        initial_envelope: Envelope | None,
    ) -> tuple[PipelineResult | None, float]:
        """Run one group of ready stages, in parallel when it holds more than one."""
        if len(group_stages) > 1:
            return await self._run_parallel_group(
                group_stages,
                stage_map,
                stages_done,
                total_cost,
                start,
                session_id,
                plan,
                initial_envelope,
            )
        return await self._run_single_stage_group(
            group_stages[0],
            stage_map,
            stages_done,
            total_cost,
            start,
            session_id,
            plan,
            initial_envelope,
        )

    async def _run_parallel_group(
        self,
        group_stages: list[str],
        stage_map: dict[str, StageSpec],
        stages_done: dict[str, Envelope],
        total_cost: float,
        start: float,
        session_id: str,
        plan: WorkflowPlan,
        initial_envelope: Envelope | None,
    ) -> tuple[PipelineResult | None, float]:
        """Execute a parallel group via TaskGroup, then evaluate gates."""
        results: dict[str, Envelope] = {}
        async with asyncio.TaskGroup() as tg:
            for stage_name in group_stages:
                spec = stage_map[stage_name]

                async def _run_one(
                    s: StageSpec = spec,
                    sid: str = session_id,
                    tc: float = total_cost,
                    res: dict[str, Envelope] = results,
                    ie: Envelope | None = initial_envelope,
                ) -> None:
                    env = await self._execute_stage(s, stages_done, tc, plan, sid, ie)
                    res[s.name] = env

                tg.create_task(_run_one())

        # Accumulate ALL sibling costs and record ALL envelopes BEFORE
        # short-circuiting on any failure. Otherwise, when one parallel
        # sibling FAILS, later siblings (in dict-iteration order) silently
        # lose both their envelope (not added to stages_done) AND their
        # cost (not added to total_cost). The asyncio.TaskGroup above
        # already awaited every sibling to completion -- there is no work
        # to cancel here, only accounting to record.
        first_failed: tuple[str, Envelope] | None = None
        for sname, env in results.items():
            stages_done[sname] = env
            total_cost += env.cost_usd
            if first_failed is None and env.status == TaskStatus.FAILED:
                first_failed = (sname, env)

        if first_failed is not None:
            sname, env = first_failed
            duration = time.monotonic() - start
            error_msg = env.error.message if env.error else "stage failed"
            await self._emit(
                PipelineFailed(
                    session_id=session_id,
                    sequence=0,
                    failed_stage=sname,
                    error_message=error_msg,
                    total_cost_usd=total_cost,
                    duration_seconds=duration,
                    stages_completed=len(stages_done),
                )
            )
            return (
                PipelineResult(
                    success=False,
                    session_id=session_id,
                    stages=stages_done,
                    total_cost_usd=total_cost,
                    duration_seconds=duration,
                    error=error_msg,
                    failed_stage=sname,
                ),
                total_cost,
            )

        # Gate evaluation for parallel stages
        for sname, env in results.items():
            spec = stage_map[sname]
            halt, cost_delta = await self._handle_gate_result(
                spec,
                env,
                sname,
                stages_done,
                total_cost,
                start,
                session_id,
                plan,
                stage_map,
                initial_envelope,
            )
            total_cost += cost_delta
            if halt is not None:
                return halt, total_cost

        return None, total_cost

    async def _run_single_stage_group(
        self,
        stage_name: str,
        stage_map: dict[str, StageSpec],
        stages_done: dict[str, Envelope],
        total_cost: float,
        start: float,
        session_id: str,
        plan: WorkflowPlan,
        initial_envelope: Envelope | None,
    ) -> tuple[PipelineResult | None, float]:
        """Execute a single stage sequentially, then evaluate gates."""
        spec = stage_map[stage_name]

        env = await self._execute_stage(
            spec, stages_done, total_cost, plan, session_id, initial_envelope
        )
        stages_done[stage_name] = env
        total_cost += env.cost_usd

        if env.status == TaskStatus.FAILED:
            duration = time.monotonic() - start
            error_msg = env.error.message if env.error else "stage failed"
            await self._emit(
                PipelineFailed(
                    session_id=session_id,
                    sequence=0,
                    failed_stage=stage_name,
                    error_message=error_msg,
                    total_cost_usd=total_cost,
                    duration_seconds=duration,
                    stages_completed=len(stages_done),
                )
            )
            return (
                PipelineResult(
                    success=False,
                    session_id=session_id,
                    stages=stages_done,
                    total_cost_usd=total_cost,
                    duration_seconds=duration,
                    error=error_msg,
                    failed_stage=stage_name,
                ),
                total_cost,
            )

        # Gate evaluation
        halt, cost_delta = await self._handle_gate_result(
            spec,
            env,
            stage_name,
            stages_done,
            total_cost,
            start,
            session_id,
            plan,
            stage_map,
            initial_envelope,
        )
        total_cost += cost_delta
        if halt is not None:
            return halt, total_cost

        return None, total_cost

    # -- Hands-on check --------------------------------------------------------

    async def _check_hands_on(
        self,
        spec: StageSpec,
        session_id: str,
        envelope: Envelope,
        options: DispatchOptions,
        first: Envelope,
    ) -> Envelope:
        """Check a card role's report against its card's sections; send back at most once.

        Only a card with ``hands_on.checked`` true is checked; otherwise one
        ``unchecked`` event is logged and the first result stands.

        Returns ``first`` when nothing is wrong or the check itself faults. On a short
        report, dispatches once more outside ``max_iterations`` and returns that result
        carrying both costs; the second result is accepted whatever it says.
        """
        card_role = _card_role(spec.role)
        if card_role is None:
            return first

        async def _emit_check(verdict: str, missing: list[str], fault: str = "") -> None:
            await self._emit(
                HandsOnChecked(
                    session_id=session_id,
                    sequence=0,
                    stage_name=spec.name,
                    role=card_role,
                    verdict=verdict,
                    missing=missing,
                    fault=fault,
                )
            )

        try:
            hands_on = load_card(card_role).hands_on
            sections = list(hands_on.sections)
            if not sections:
                return first
            if not hands_on.checked:
                await _emit_check("unchecked", [])
                return first
            missing = missing_sections(first.result, sections)
        except Exception as exc:  # noqa: BLE001 - a broken check never fails a finished stage
            await _emit_check("fault", [], f"{type(exc).__name__}: {exc}")
            return first

        if not missing:
            await _emit_check("pass", [])
            return first

        ambiguous = "verdict" in missing and verdict_problem(first.result) == "ambiguous"

        def _reason(names: list[str]) -> list[str]:
            if not ambiguous:
                return names
            if "verdict" not in names:
                return ["verdict ambiguous", *names]
            return ["verdict ambiguous" if n == "verdict" else n for n in names]

        await _emit_check("block", _reason(missing))
        ask = (
            f"Your report is missing: {', '.join(missing)}. "
            "Send the full report again with each as a heading."
        )
        if ambiguous:
            ask = f"{ask} {_AMBIGUOUS_ASK}"
        report = first.result
        if len(report) > _PASTED_REPORT_LIMIT:
            report = (
                f"[the report was cut to its last {_PASTED_REPORT_LIMIT} characters]\n"
                f"{report[-_PASTED_REPORT_LIMIT:]}"
            )
        again = envelope.model_copy(update={"task": f"{envelope.task}\n\n{report}\n\n{ask}"})
        dispatched = await execute_with_retry(
            self._backend,
            again,
            options,
            max_retries=0,
            timeout_seconds=None,
            event_bus=self._bus,
        )
        # A backend's artifacts replace the envelope's, so the first dispatch's work
        # is carried forward, the first's entry winning on a shared name.
        second = dispatched.envelope.model_copy(
            update={
                "cost_usd": first.cost_usd + dispatched.envelope.cost_usd,
                "artifacts": accumulate_artifacts([first, dispatched.envelope]),
            }
        )
        if second.status == TaskStatus.FAILED:
            await _emit_check("failed", _reason(missing))
            return second
        try:
            still = missing_sections(second.result, sections)
        except Exception as exc:  # noqa: BLE001
            await _emit_check("fault", [], f"{type(exc).__name__}: {exc}")
            return second
        await _emit_check("released" if still else "pass", _reason(still))
        return second

    # -- Stage execution with iteration --------------------------------------

    async def _execute_stage(
        self,
        spec: StageSpec,
        completed: dict[str, Envelope],
        total_cost: float,
        plan: WorkflowPlan,
        session_id: str,
        initial_envelope: Envelope | None = None,
    ) -> Envelope:
        """Execute a single stage with iteration support.

        Tries up to spec.max_iterations times. On success, returns immediately.
        On failure after all iterations, returns the failed envelope.

        The parallel ``StageExecutor.execute_single`` path was deleted
        after an audit surfaced divergence between it and this method
        (unreachable production code path, missing
        ``initial_envelope.metadata`` merge, model-override semantic
        gap). One responsibility the dead path carried -- querying
        ``VaultAdvisor`` for known issues before each dispatch -- is
        intentionally deferred here: a follow-up will add a
        ``vault_advisor=`` kwarg to :class:`PipelineEngine` (and the
        matching ``known_issues=`` thread into ``ContextBuilder.build``)
        once the lifecycle semantics (per-stage vs per-pipeline caching,
        opt-in default) are pinned. The advisor itself remains live at
        :mod:`bonfire.engine.advisor`; only the engine-side wiring is
        parked.
        """
        stage_start = time.monotonic()
        await self._emit(
            StageStarted(
                session_id=session_id,
                sequence=0,
                stage_name=spec.name,
                agent_name=spec.agent_name,
            )
        )

        last_envelope: Envelope | None = None
        # Iterations 0..N-1 of a stage's max_iterations may each fail with
        # a real cost charged by the backend. Without this accumulator,
        # only the FINAL envelope's cost_usd survives -- intermediate
        # failed-iteration spend leaks out of total_cost_usd entirely. We
        # track the sum here and stamp the cumulative value onto the
        # returned envelope so the caller's ``total_cost += env.cost_usd``
        # sees every dollar this stage actually cost.
        cumulative_iteration_cost: float = 0.0

        for _iteration in range(spec.max_iterations):
            # Build context
            context = await self._context_builder.build(
                stage=spec,
                prior_results=completed,
                budget_remaining_usd=max(0, plan.budget_usd - total_cost),
                task=plan.task_description,
            )

            initial_meta: dict[str, Any] = (
                dict(initial_envelope.metadata) if initial_envelope is not None else {}
            )
            stage_role_meta: dict[str, Any] = {"role": spec.role} if spec.role else {}
            # Stage-level role OVERRIDES initial metadata on key collision.
            merged_metadata: dict[str, Any] = {**initial_meta, **stage_role_meta}

            envelope = Envelope(
                envelope_id=session_id,
                task=context,
                context=context,
                agent_name=spec.agent_name,
                model=spec.model_override or "",
                artifacts=accumulate_artifacts(completed.values()),
                metadata=merged_metadata,
            )

            # Execute via handler or backend
            if spec.handler_name is not None:
                handler = self._handlers.get(spec.handler_name)
                if handler is None:
                    # Unknown handler -- fail gracefully
                    error_env = envelope.with_error(
                        ErrorDetail(
                            error_type="config",
                            message=f"Unknown handler: {spec.handler_name}",
                        )
                    )
                    await self._emit(
                        StageFailed(
                            session_id=session_id,
                            sequence=0,
                            stage_name=spec.name,
                            agent_name=spec.agent_name,
                            error_message=f"Unknown handler: {spec.handler_name}",
                        )
                    )
                    return error_env

                # Build prior_results as dict[str, str] for handler interface
                prior_str = {k: v.result for k, v in completed.items()}
                try:
                    result_env = await handler.handle(spec, envelope, prior_str)
                except Exception as exc:  # noqa: BLE001
                    result_env = envelope.with_error(
                        ErrorDetail(
                            error_type="handler",
                            message=f"{type(exc).__name__}: {exc}",
                        )
                    )
            else:
                # Use backend -- route through unified runner.
                # Pipeline iteration IS the only pipeline-layer retry, so we
                # pin max_retries=0; the runner handles per-attempt behavior
                # and emits Dispatch* events.
                # The card ceiling is applied at the backend, where every dispatch passes.
                role_tools: list[str] = (
                    []
                    if self._tool_policy is None or not spec.role
                    else self._tool_policy.tools_for(spec.role)
                )
                options = DispatchOptions(
                    model=resolve_dispatch_model(
                        explicit_override=spec.model_override,
                        role=spec.role,
                        settings=self._settings,
                        config=self._config,
                    ),
                    max_turns=self._config.max_turns,
                    max_budget_usd=self._config.max_budget_usd,
                    cwd=str(self._project_root) if self._project_root else "",
                    tools=role_tools,
                    role=spec.role,
                )
                dispatch_result = await execute_with_retry(
                    self._backend,
                    envelope,
                    options,
                    max_retries=0,
                    timeout_seconds=None,
                    event_bus=self._bus,
                )
                result_env = dispatch_result.envelope
                if result_env.status != TaskStatus.FAILED:
                    result_env = await self._check_hands_on(
                        spec, session_id, envelope, options, result_env
                    )

            last_envelope = result_env
            cumulative_iteration_cost += result_env.cost_usd

            if result_env.status != TaskStatus.FAILED:
                # Stamp the cumulative cost (sum of every iteration this
                # stage attempted) onto the returned envelope so the
                # caller's ``total_cost += env.cost_usd`` captures every
                # dollar, not just the successful iteration's slice.
                final_env = result_env.model_copy(update={"cost_usd": cumulative_iteration_cost})
                await self._emit(
                    StageCompleted(
                        session_id=session_id,
                        sequence=0,
                        stage_name=spec.name,
                        agent_name=spec.agent_name,
                        duration_seconds=time.monotonic() - stage_start,
                        cost_usd=final_env.cost_usd,
                    )
                )
                return final_env

        # All iterations exhausted -- return final failed envelope with
        # the cumulative iteration cost stamped on so the budget watchdog
        # sees every dollar burned by the exhausted retries.
        if last_envelope is None:
            last_envelope = Envelope(
                task=spec.name or "<unnamed>", agent_name=spec.agent_name
            ).with_error(ErrorDetail(error_type="executor", message="no iterations executed"))
        final_failed = last_envelope.model_copy(update={"cost_usd": cumulative_iteration_cost})
        await self._emit(
            StageFailed(
                session_id=session_id,
                sequence=0,
                stage_name=spec.name,
                agent_name=spec.agent_name,
                error_message=(
                    final_failed.error.message if final_failed.error else "exhausted iterations"
                ),
            )
        )
        return final_failed

    # -- Gate evaluation chain -----------------------------------------------

    async def _evaluate_gates(
        self,
        spec: StageSpec,
        envelope: Envelope,
        completed: dict[str, Envelope],
        total_cost: float,
        session_id: str,
    ) -> tuple[bool, GateResult | None]:
        """Evaluate all gates for a stage. Returns (all_passed, first_failure)."""
        prior_str = {k: v.result for k, v in completed.items()}
        context = GateContext(pipeline_cost_usd=total_cost, prior_results=prior_str)

        for gate_name in spec.gates:
            gate = self._gates.get(gate_name)
            if gate is None:
                known = ", ".join(sorted(self._gates)) or "(none)"
                raise UnknownGateError(
                    f"Stage '{spec.name}' names gate '{gate_name}', absent from the gate "
                    f"registry (registered: {known}). An unregistered gate is never "
                    f"evaluated, so continuing would report quality never checked."
                )

            result = await gate.evaluate(envelope, context)

            if result.passed:
                await self._emit(
                    QualityPassed(
                        session_id=session_id,
                        sequence=0,
                        gate_name=gate_name,
                        stage_name=spec.name,
                    )
                )
            elif result.severity == "error":
                await self._emit(
                    QualityFailed(
                        session_id=session_id,
                        sequence=0,
                        gate_name=gate_name,
                        stage_name=spec.name,
                        severity=result.severity,
                        message=result.message,
                    )
                )
                return False, result
            else:
                # Warning -- log but continue
                await self._emit(
                    QualityFailed(
                        session_id=session_id,
                        sequence=0,
                        gate_name=gate_name,
                        stage_name=spec.name,
                        severity=result.severity,
                        message=result.message,
                    )
                )

        return True, None

    # -- Bounce-back logic ---------------------------------------------------

    def _bounce_cap_reached(
        self, plan: WorkflowPlan, spec: StageSpec, session_id: str, stage_bounces: int
    ) -> str | None:
        """The cap that forbids another bounce (``"max_bounces=N"``), else ``None``.

        The stage's own cap is read before the run wide one.
        """
        if stage_bounces >= spec.max_bounces:
            return f"max_bounces={spec.max_bounces}"
        run_cap = plan.max_bounces_total
        if run_cap is not None and self._run_bounces.get(session_id, 0) >= run_cap:
            return f"max_bounces_total={run_cap}"
        return None

    async def _run_bounce_target(
        self,
        target_spec: StageSpec,
        completed: dict[str, Envelope],
        total_cost: float,
        plan: WorkflowPlan,
        session_id: str,
        initial_envelope: Envelope | None,
    ) -> tuple[Envelope, float]:
        """Run the bounce target and record it in ``completed``.

        Returns ``(recorded_envelope, bounce_cost)``: the recorded envelope carries the
        prior target envelope's cost plus this run's, and ``bounce_cost`` is this run's
        alone.
        """
        bounce_env = await self._execute_stage(
            target_spec,
            completed,
            total_cost,
            plan,
            session_id,
            initial_envelope,
        )
        bounce_cost = bounce_env.cost_usd
        # If the bounce target is a stage already in ``completed``
        # (typical: bounce target is the DAG-init stage whose work the
        # original stage's gate flagged), the replacement quietly drops
        # the prior envelope's cost from
        # ``sum(env.cost_usd for env in completed.values())``. The
        # resume-from-checkpoint path reads that sum as the starting total
        # (engine/pipeline.py:165). Stamp the bounce-target envelope
        # with the combined cost so the sum-of-stages invariant matches
        # the engine accumulator. H6.
        prior_target_env = completed.get(target_spec.name)
        if prior_target_env is not None:
            bounce_env = bounce_env.model_copy(
                update={"cost_usd": prior_target_env.cost_usd + bounce_cost}
            )
        completed[target_spec.name] = bounce_env
        return bounce_env, bounce_cost

    async def _handle_bounce(
        self,
        plan: WorkflowPlan,
        spec: StageSpec,
        gate_result: GateResult,
        completed: dict[str, Envelope],
        total_cost: float,
        session_id: str,
        stage_map: dict[str, StageSpec],
        initial_envelope: Envelope | None = None,
    ) -> tuple[Envelope | None, float, str | None, GateResult, str | None]:
        """Execute bounce-back: run target stage, re-run original, re-evaluate gates.

        Repeats while the gates fail and both bounce caps allow another bounce.
        Returns ``(retry_envelope, cost_delta, failed_handler, last_failure, cap)``.

        On success, ``retry_envelope`` is the last retried original's envelope
        stamped with the original's cost plus every retry's (it is also what
        ``completed`` holds for the stage, on a halt as well), ``cost_delta`` is the FULL cost
        added by every bounce (bounce-target cost + retry cost, each round), and
        ``failed_handler`` and ``cap`` are ``None``. The caller must credit
        ``cost_delta`` to its running total so budget accounting includes the
        bounce targets.

        On every failure branch (no target configured, target lookup miss,
        bounce-target failed, retry failed, a cap reached) returns
        ``(None, cost_delta, failed_handler, last_failure, cap)`` where
        ``cost_delta`` reflects every dollar the bounce path actually burned
        before halting. ``failed_handler`` names the bounce TARGET when the
        target's own execution failed (so the emitted ``PipelineFailed`` event can
        identify which handler died); ``None`` on every other branch.
        ``last_failure`` is the latest failed gate result. ``cap`` is
        ``"max_bounces=N"`` or ``"max_bounces_total=N"`` when a cap stopped the
        run, else ``None``.

        Earlier versions returned ``(None, cost_delta)`` and the
        bounce-target's identity was lost from the event stream;
        threading ``failed_handler`` upward closes the H4 naming gap.
        """
        target_name = spec.on_gate_failure
        if not target_name:
            return None, 0.0, None, gate_result, None

        target_spec = stage_map.get(target_name)
        if not target_spec:
            return None, 0.0, None, gate_result, None

        cost_delta = 0.0
        retry_total = 0.0
        stage_bounces = 0
        failure = gate_result
        original_env = completed.get(spec.name)
        original_cost = original_env.cost_usd if original_env is not None else 0.0

        while True:
            cap = self._bounce_cap_reached(plan, spec, session_id, stage_bounces)
            if cap is not None:
                return None, cost_delta, None, failure, cap
            stage_bounces += 1
            self._run_bounces[session_id] = self._run_bounces.get(session_id, 0) + 1

            bounce_env, bounce_cost = await self._run_bounce_target(
                target_spec,
                completed,
                total_cost + cost_delta,
                plan,
                session_id,
                initial_envelope,
            )
            cost_delta += bounce_cost

            if bounce_env.status == TaskStatus.FAILED:
                # Bounce target itself failed -- the dollars it spent still
                # left the wallet; surface them to the caller so budget
                # accounting reflects the partial spend. Surface the
                # bounce-target name so the emitted ``PipelineFailed`` can
                # identify which handler died (H4).
                return None, cost_delta, target_name, failure, None

            # Re-execute the original stage.
            retry_env = await self._execute_stage(
                spec,
                completed,
                total_cost + cost_delta,
                plan,
                session_id,
                initial_envelope,
            )
            gates_cost = total_cost + cost_delta
            cost_delta += retry_env.cost_usd
            retry_total += retry_env.cost_usd
            # Record the latest retry with the original's cost plus every retry's, so a
            # halt at any point leaves the sum of stage costs equal to the total. H6.
            retry_env = retry_env.model_copy(update={"cost_usd": original_cost + retry_total})
            completed[spec.name] = retry_env

            if retry_env.status == TaskStatus.FAILED:
                # The bounce target SUCCEEDED; the original's retry failed.
                # ``failed_stage`` already names the original; no
                # ``failed_handler`` distinction to make on this branch.
                return None, cost_delta, None, failure, None

            passed, new_failure = await self._evaluate_gates(
                spec, retry_env, completed, gates_cost, session_id
            )
            if passed or new_failure is None:
                return retry_env, cost_delta, None, failure, None
            failure = new_failure

    # -- Gate result handling (shared by parallel + sequential) ---------------

    async def _handle_gate_result(
        self,
        spec: StageSpec,
        env: Envelope,
        stage_name: str,
        stages_done: dict[str, Envelope],
        total_cost: float,
        start: float,
        session_id: str,
        plan: WorkflowPlan,
        stage_map: dict[str, StageSpec],
        initial_envelope: Envelope | None = None,
    ) -> tuple[PipelineResult | None, float]:
        """Evaluate gates for a completed stage, attempt bounce on failure.

        Returns ``(None, cost_delta)`` if gates pass -- caller must add
        ``cost_delta`` to its running total (non-zero when a bounce
        succeeded). Returns ``(PipelineResult, 0)`` if the pipeline should
        halt.
        """
        if not spec.gates:
            return None, 0.0

        passed, gate_failure = await self._evaluate_gates(
            spec, env, stages_done, total_cost, session_id
        )
        if passed or gate_failure is None:
            return None, 0.0

        # Try bounce-back if configured. ``_handle_bounce`` now ALWAYS
        # returns a (retry_envelope_or_none, cost_delta, failed_handler)
        # tuple so the bounce-target's spend lands in the running total
        # regardless of whether the bounce succeeded, and the bounce
        # target's identity reaches the emitted ``PipelineFailed`` on
        # bounce-target halt branches.
        bounce_cost_delta = 0.0
        failed_handler: str | None = None
        cap: str | None = None
        if spec.on_gate_failure:
            (
                retry_env,
                bounce_cost_delta,
                failed_handler,
                gate_failure,
                cap,
            ) = await self._handle_bounce(
                plan,
                spec,
                gate_failure,
                stages_done,
                total_cost,
                session_id,
                stage_map,
                initial_envelope,
            )
            if retry_env is not None:
                # ``retry_env`` already carries the original's cost plus every
                # retry's (H6), and ``_handle_bounce`` has recorded it.
                stages_done[spec.name] = retry_env
                return None, bounce_cost_delta

        # Gate failure -- halt pipeline. Credit any cost the bounce
        # path burned before halting so PipelineResult.total_cost_usd
        # (and the PipelineFailed event's total_cost_usd) reflect every
        # dollar that left the wallet.
        total_cost += bounce_cost_delta
        duration = time.monotonic() - start
        error_msg = gate_failure.message
        if cap is not None:
            error_msg = f"bounce cap reached ({cap}): {gate_failure.message}"
        await self._emit(
            PipelineFailed(
                session_id=session_id,
                sequence=0,
                failed_stage=stage_name,
                error_message=error_msg,
                total_cost_usd=total_cost,
                failed_handler=failed_handler,
                duration_seconds=duration,
                stages_completed=len(stages_done),
            )
        )
        return (
            PipelineResult(
                success=False,
                session_id=session_id,
                stages=stages_done,
                total_cost_usd=total_cost,
                duration_seconds=duration,
                error=error_msg,
                failed_stage=stage_name,
                gate_failure=gate_failure,
            ),
            0.0,
        )

    # -- Helpers -------------------------------------------------------------

    async def _emit(self, event: BonfireEvent) -> None:
        """Emit an event through the bus."""
        await self._bus.emit(event)

    @staticmethod
    def _build_stage_map(plan: WorkflowPlan) -> dict[str, StageSpec]:
        """Build a name->StageSpec lookup from a plan."""
        return {s.name: s for s in plan.stages}

    @staticmethod
    def _build_dag(plan: WorkflowPlan, skip: set[str]) -> TopologicalSorter[str]:
        """Build a TopologicalSorter from plan stages, skipping completed ones."""
        dag: TopologicalSorter[str] = TopologicalSorter()
        for stage in plan.stages:
            if stage.name in skip:
                continue
            # Filter deps to only non-skipped stages
            deps = [d for d in stage.depends_on if d not in skip]
            dag.add(stage.name, *deps)
        return dag

    @staticmethod
    def _group_stages(ready: list[str], stage_map: dict[str, StageSpec]) -> list[list[str]]:
        """Group ready stages by parallel_group.

        Stages with the same parallel_group run concurrently.
        Stages without a group each run as their own singleton group.
        """
        groups: dict[str | None, list[str]] = {}
        for name in ready:
            spec = stage_map[name]
            key = spec.parallel_group
            if key is None:
                # Each ungrouped stage is its own group
                groups[name] = [name]
            else:
                groups.setdefault(key, []).append(name)

        return list(groups.values())
