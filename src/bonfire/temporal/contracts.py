# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""The Nexus contract both a pipeline and the shared code graph service import."""

from __future__ import annotations

import nexusrpc
from pydantic import BaseModel, ConfigDict


class LookupSymbolInput(BaseModel):
    """The symbol to look up."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: str


class LookupSymbolOutput(BaseModel):
    """Where the symbol is defined."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: str
    path: str
    line: int


@nexusrpc.service
class CodeGraph:
    """The shared code graph service."""

    lookup_symbol: nexusrpc.Operation[LookupSymbolInput, LookupSymbolOutput]
