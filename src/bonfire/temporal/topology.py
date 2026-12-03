# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""The namespace a pipeline runs in and the endpoints it may call."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

NonEmpty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class PipelineTopology(BaseModel):
    """A pipeline's namespace and the endpoints it may call.

    Each endpoint maps to the Nexus service name its contract declares.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)

    namespace: str = Field(min_length=1)
    endpoints: dict[NonEmpty, NonEmpty] = {}
