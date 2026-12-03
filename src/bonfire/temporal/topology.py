# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""The namespace a pipeline runs in and the endpoints it may call."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class PipelineTopology(BaseModel):
    """A pipeline's namespace and the Nexus endpoint names it declares."""

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    namespace: str = Field(min_length=1)
    endpoints: frozenset[str] = frozenset()
