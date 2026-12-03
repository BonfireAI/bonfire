# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""The value the correction stage's cycle returns, and the readers of its inputs.

Moved out of the stage handler so the handler holds orchestration only.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from bonfire.git.tree_snapshot import TREE_UNOBSERVABLE
from bonfire.models.envelope import TaskStatus

__all__ = [
    "CorrectionCycleOutcome",
    "extract_backend_cost",
    "extract_returncode",
    "unobservable",
]


@dataclass(frozen=True)
class CorrectionCycleOutcome:
    """Structured result of a single correction cycle.

    Carried between :py:meth:`SageCorrectionBounceHandler._run_correction_cycle`
    and the envelope-build path. why: keeping the orchestration result
    structured (instead of inlining branches in the cycle method) makes
    every status transition addressable as a single value -- testability
    via the integration suite improves and the routing logic on the
    return path stays linear.

    ``cost_usd`` carries the dollars the backend reported through
    ``backend_result.cost_usd``. Parity fix — without this field,
    ``_build_envelope_from_cycle_outcome`` returned an envelope with
    ``cost_usd = 0.0`` regardless of how much Sage actually spent, and
    the engine's per-iteration cost accumulator
    (``engine/pipeline.py:565``) under-counted ``PipelineResult.total_cost_usd``
    by every dollar Sage burned on correction cycles.
    """

    status: TaskStatus
    correction_verdict: str = ""
    cycles: int = 1
    escalated: bool = False
    error_type: str = ""
    error_message: str = ""
    escalation_reason: str = ""
    handed_on: tuple[str, ...] = ()
    stray_paths: tuple[str, ...] = ()
    cost_usd: float = 0.0


def unobservable(cycles: int, cost_usd: float = 0.0) -> CorrectionCycleOutcome:
    """The escalation for a tree the stage could not snapshot."""
    return CorrectionCycleOutcome(
        status=TaskStatus.COMPLETED,
        correction_verdict="escalated",
        cycles=cycles,
        escalated=True,
        escalation_reason=TREE_UNOBSERVABLE,
        cost_usd=cost_usd,
    )


def extract_backend_cost(backend_result: Any) -> float:
    """Pull a ``cost_usd`` out of the backend result (mock-tolerant).

    The protocol-conformant backend returns an :class:`Envelope`
    with ``cost_usd`` populated; mock-based tests sometimes return
    a ``MagicMock`` whose ``cost_usd`` attribute is itself a
    ``MagicMock`` (truthy but not coercible to ``float``). Degrade
    to ``0.0`` on shape mismatch so the cycle outcome envelope's
    cost stays valid (``Envelope.cost_usd`` field validator
    rejects negative + non-numeric values).
    """
    raw = getattr(backend_result, "cost_usd", None)
    if raw is None:
        return 0.0
    try:
        value = float(raw)
    except (ValueError, TypeError):
        return 0.0
    if value < 0:
        return 0.0
    return value


def extract_returncode(reverify_result: Any) -> int:
    """Pull a returncode out of the pytest-runner result (mock-tolerant).

    Returns ``0`` on green, ``1`` on red, or ``-1`` on shape mismatch.
    Mock-tolerant: ``MagicMock.returncode`` is itself a MagicMock; we
    coerce via ``int(...)`` and degrade to ``-1`` on failure.
    """
    rc = getattr(reverify_result, "returncode", None)
    if rc is None:
        return -1
    try:
        return int(rc)
    except (ValueError, TypeError):
        return -1
