# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""Calls to a shared service, refused unless the pipeline's topology names the endpoint."""

from __future__ import annotations

import temporalio.workflow
from temporalio.exceptions import ApplicationError

from bonfire.temporal.topology import PipelineTopology


class EndpointNotDeclaredError(ApplicationError):
    """The pipeline's topology does not name the endpoint it tried to call.

    It is Temporal's non retryable application failure, so inside a workflow it
    fails the workflow instead of retrying the task.
    """

    def __init__(self, endpoint: str, namespace: str) -> None:
        super().__init__(
            f"endpoint {endpoint!r} is not declared by namespace {namespace!r}",
            type="EndpointNotDeclaredError",
            non_retryable=True,
        )
        self.endpoint = endpoint
        self.namespace = namespace


def nexus_client[S](
    topology: PipelineTopology, service: type[S], endpoint: str
) -> temporalio.workflow.NexusClient[S]:
    """Return a Nexus client for a declared endpoint; call inside a workflow."""
    if endpoint not in topology.endpoints:
        raise EndpointNotDeclaredError(endpoint, topology.namespace)
    return temporalio.workflow.create_nexus_client(service=service, endpoint=endpoint)
