# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""Calls to a shared service, refused unless the topology declares the endpoint for its contract."""

from __future__ import annotations

import nexusrpc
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


class EndpointContractMismatchError(ApplicationError):
    """The endpoint is declared for a different Nexus service than the one asked for.

    Non retryable, like the undeclared case.
    """

    def __init__(self, endpoint: str, declared: str, asked: str) -> None:
        super().__init__(
            f"endpoint {endpoint!r} is declared for service {declared!r}, not {asked!r}",
            type="EndpointContractMismatchError",
            non_retryable=True,
        )
        self.endpoint = endpoint
        self.declared = declared
        self.asked = asked


def nexus_client[S](
    topology: PipelineTopology, service: type[S], endpoint: str
) -> temporalio.workflow.NexusClient[S]:
    """Return a Nexus client for a declared endpoint; call inside a workflow.

    The service's Nexus definition name must match the one the endpoint is declared for.
    """
    if endpoint not in topology.endpoints:
        raise EndpointNotDeclaredError(endpoint, topology.namespace)
    declared = topology.endpoints[endpoint]
    definition = nexusrpc.get_service_definition(service)
    if definition is not None and definition.name != declared:
        raise EndpointContractMismatchError(endpoint, declared, definition.name)
    return temporalio.workflow.create_nexus_client(service=service, endpoint=endpoint)
