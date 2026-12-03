# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""Temporal Nexus calls from a pipeline to a shared service, behind a declared contract."""

from __future__ import annotations

from temporalio.contrib.pydantic import pydantic_data_converter as data_converter

from bonfire.temporal.contracts import CodeGraph, LookupSymbolInput, LookupSymbolOutput
from bonfire.temporal.nexus import (
    EndpointContractMismatchError,
    EndpointNotDeclaredError,
    nexus_client,
)
from bonfire.temporal.topology import PipelineTopology

__all__ = [
    "CodeGraph",
    "EndpointContractMismatchError",
    "EndpointNotDeclaredError",
    "LookupSymbolInput",
    "LookupSymbolOutput",
    "PipelineTopology",
    "data_converter",
    "nexus_client",
]
