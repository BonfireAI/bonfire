# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""Calls to a shared service, refused unless the pipeline's topology names the endpoint."""

from __future__ import annotations

import temporalio.workflow

from bonfire.temporal.topology import PipelineTopology


class EndpointNotDeclaredError(Exception):
    """The pipeline's topology does not name the endpoint it tried to call."""

    def __init__(self, endpoint: str, namespace: str) -> None:
        super().__init__(f"endpoint {endpoint!r} is not declared by namespace {namespace!r}")
        self.endpoint = endpoint
        self.namespace = namespace


def nexus_client[S](
    topology: PipelineTopology, service: type[S], endpoint: str
) -> temporalio.workflow.NexusClient[S]:
    """Return a Nexus client for a declared endpoint; call inside a workflow."""
    if endpoint not in topology.endpoints:
        raise EndpointNotDeclaredError(endpoint, topology.namespace)
    return temporalio.workflow.create_nexus_client(service=service, endpoint=endpoint)
