# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""Calls to a shared service, refused unless the topology declares the endpoint for its contract."""

from __future__ import annotations

from typing import Any, overload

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


def _asked_name(service: object, endpoint: str, declared: str) -> str:
    """The service name being asked for, or a refusal when there is none to compare."""
    if isinstance(service, str):
        return service
    definition = nexusrpc.get_service_definition(service)
    if definition is None:
        described = getattr(service, "__qualname__", type(service).__qualname__)
        raise EndpointContractMismatchError(
            endpoint, declared, f"{described} (no Nexus service definition)"
        )
    return definition.name


@overload
def nexus_client[S](
    topology: PipelineTopology, service: type[S], endpoint: str
) -> temporalio.workflow.NexusClient[S]: ...


@overload
def nexus_client(
    topology: PipelineTopology, service: str, endpoint: str
) -> temporalio.workflow.NexusClient[Any]: ...


def nexus_client(topology: PipelineTopology, service: Any, endpoint: str) -> Any:
    """Return a Nexus client for a declared endpoint; call inside a workflow.

    A service may be given as its contract class or its name, and anything with
    neither is refused. The name must match the one the endpoint is declared for.
    """
    if endpoint not in topology.endpoints:
        raise EndpointNotDeclaredError(endpoint, topology.namespace)
    declared = topology.endpoints[endpoint]
    asked = _asked_name(service, endpoint, declared)
    if asked != declared:
        raise EndpointContractMismatchError(endpoint, declared, asked)
    return temporalio.workflow.create_nexus_client(service=service, endpoint=endpoint)
