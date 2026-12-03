# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""The frozen result of a full pipeline run."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from bonfire.models.envelope import Envelope
from bonfire.models.plan import GateResult

# ---------------------------------------------------------------------------
# PipelineResult -- frozen Pydantic model
# ---------------------------------------------------------------------------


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
