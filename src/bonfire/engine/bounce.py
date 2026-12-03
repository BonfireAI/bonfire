# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""The engine's bounce-back methods, moved out of ``pipeline.py`` for its size.

A mixin because these are the engine's own methods and use its state
(``_run_bounces``, ``_execute_stage``, ``_evaluate_gates``), not a new abstraction.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from bonfire.models.envelope import TaskStatus

if TYPE_CHECKING:
    from bonfire.models.envelope import Envelope
    from bonfire.models.plan import GateResult, StageSpec, WorkflowPlan


class BounceMixin:
    if TYPE_CHECKING:
        _run_bounces: dict[str, int]

        async def _execute_stage(
            self,
            spec: StageSpec,
            completed: dict[str, Envelope],
            total_cost: float,
            plan: WorkflowPlan,
            session_id: str,
            initial_envelope: Envelope | None = None,
        ) -> Envelope: ...

        async def _evaluate_gates(
            self,
            spec: StageSpec,
            envelope: Envelope,
            completed: dict[str, Envelope],
            total_cost: float,
            session_id: str,
        ) -> tuple[bool, GateResult | None]: ...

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

    @staticmethod
    def _bounce_budget_spent(plan: WorkflowPlan, spent: float) -> str | None:
        """``"budget_usd=N"`` when ``spent`` has reached the plan budget, else ``None``."""
        return f"budget_usd={plan.budget_usd:.2f}" if spent >= plan.budget_usd else None

    async def _retry_original(
        self,
        spec: StageSpec,
        completed: dict[str, Envelope],
        spent: float,
        plan: WorkflowPlan,
        session_id: str,
        initial_envelope: Envelope | None,
        original_cost: float,
        retry_total: float,
    ) -> tuple[Envelope | None, float, str | None, GateResult | None]:
        """Re-run the original stage after a bounce target and re-evaluate its gates.

        Returns ``(retry_env, retry_cost, cap, new_failure)``: ``retry_env`` is ``None``
        when the budget or the retry stopped the run, and ``new_failure`` is ``None``
        when the gates passed.
        """
        cap = self._bounce_budget_spent(plan, spent)
        if cap is not None:
            return None, 0.0, cap, None
        retry_env = await self._execute_stage(
            spec,
            completed,
            spent,
            plan,
            session_id,
            initial_envelope,
        )
        retry_cost = retry_env.cost_usd
        # Record the latest retry with the original's cost plus every retry's, so a
        # halt at any point leaves the sum of stage costs equal to the total. H6.
        retry_env = retry_env.model_copy(
            update={"cost_usd": original_cost + (retry_total + retry_cost)}
        )
        completed[spec.name] = retry_env

        if retry_env.status == TaskStatus.FAILED:
            # The bounce target SUCCEEDED; the original's retry failed.
            # ``failed_stage`` already names the original; no
            # ``failed_handler`` distinction to make on this branch.
            return None, retry_cost, None, None

        passed, new_failure = await self._evaluate_gates(
            spec, retry_env, completed, spent, session_id
        )
        return retry_env, retry_cost, None, None if passed else new_failure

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
        ``"max_bounces=N"``, ``"max_bounces_total=N"`` or ``"budget_usd=N"`` (spend
        reached the budget before a dispatch) when a cap stopped the run, else ``None``.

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
            cap = self._bounce_cap_reached(
                plan, spec, session_id, stage_bounces
            ) or self._bounce_budget_spent(plan, total_cost + cost_delta)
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

            retry_env, retry_cost, cap, new_failure = await self._retry_original(
                spec,
                completed,
                total_cost + cost_delta,
                plan,
                session_id,
                initial_envelope,
                original_cost,
                retry_total,
            )
            cost_delta += retry_cost
            retry_total += retry_cost
            # Halted (``retry_env`` None, ``cap`` set only if a cap stopped it) or the
            # gates passed (``retry_env`` set, ``cap`` None).
            if retry_env is None or new_failure is None:
                return retry_env, cost_delta, None, failure, cap
            failure = new_failure
