# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""The declared Nexus contract a pipeline uses to reach a shared service, without a server.

A pipeline reaches a shared service only through a contract both sides import, and only
through an endpoint its own ``PipelineTopology`` names. The Temporal server does not refuse
a call to an undeclared endpoint today: an endpoint names no allowed callers, and the dev
server has no authorizer. Bonfire's call helper, ``bonfire.temporal.nexus_client``, refuses
an endpoint the pipeline's topology does not name, before any call into Temporal. That helper
is the enforcement, and the refusal tests below prove it. The wall covers only calls made
through the helper; a runner that routes every call through it is a later step.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from pathlib import Path

import nexusrpc
import pytest
import temporalio.contrib.pydantic
import temporalio.workflow
from pydantic import ValidationError
from temporalio.exceptions import ApplicationError, FailureError

import bonfire.temporal
from bonfire.temporal import contracts, nexus, topology
from bonfire.temporal.contracts import (
    CodeGraph,
    LookupSymbolInput,
    LookupSymbolOutput,
)
from bonfire.temporal.nexus import EndpointNotDeclaredError, nexus_client
from bonfire.temporal.topology import PipelineTopology

PYPROJECT = Path(__file__).resolve().parents[2] / "pyproject.toml"
TEMPORAL_REQUIREMENT = "temporalio>=1.36.1,<2"


class NotAService:
    """A class with no Nexus service definition; ``temporalio`` refuses it with ValueError."""


@nexusrpc.service(name="billing-ledger")
class Billing:
    """An unrelated contract. Its Nexus name is not its class name, so a helper that
    compared ``__name__`` instead of the service definition's name would be caught."""

    charge: nexusrpc.Operation[LookupSymbolInput, LookupSymbolOutput]


CODE_GRAPH = nexusrpc.get_service_definition(CodeGraph).name
BILLING = nexusrpc.get_service_definition(Billing).name
DECLARED = {"code-graph": CODE_GRAPH}
# Both contracts declared, so a helper that only asked "is this service declared anywhere"
# would let Billing through code-graph; the check must be per endpoint.
BOTH = {"code-graph": CODE_GRAPH, "billing": BILLING}


def _pipeline(endpoints: Mapping[str, str]) -> PipelineTopology:
    return PipelineTopology(namespace="bonfire-test-pipeline", endpoints=endpoints)


def _mismatch_error() -> type:
    # Looked up per test so a missing export reds these tests, not the whole module.
    error = getattr(bonfire.temporal, "EndpointContractMismatchError", None)
    if error is None:
        pytest.fail("bonfire.temporal does not export EndpointContractMismatchError")
    return error


@pytest.fixture
def unreachable_temporal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail the test if the helper reaches Temporal; patched where nexus.py resolves it."""

    def _reached(**kwargs: object) -> None:
        pytest.fail(
            f"nexus_client reached temporalio.workflow.create_nexus_client with {kwargs!r}; "
            "the refusal must come before any call into Temporal"
        )

    monkeypatch.setattr(nexus.temporalio.workflow, "create_nexus_client", _reached)


# The contract.


def test_code_graph_declares_exactly_lookup_symbol() -> None:
    definition = nexusrpc.get_service_definition(CodeGraph)
    assert definition is not None, "CodeGraph must be decorated with @nexusrpc.service"
    assert set(definition.operation_definitions) == {"lookup_symbol"}


def test_lookup_symbol_input_refuses_unknown_key() -> None:
    with pytest.raises(ValidationError):
        LookupSymbolInput(symbol="Pipeline", extra="x")


def test_lookup_symbol_input_is_frozen() -> None:
    model = LookupSymbolInput(symbol="Pipeline")
    with pytest.raises(ValidationError):
        model.symbol = "Other"


def test_lookup_symbol_output_refuses_unknown_key() -> None:
    with pytest.raises(ValidationError):
        LookupSymbolOutput(symbol="Pipeline", path="src/pipeline.py", line=1, extra="x")


def test_lookup_symbol_output_is_frozen() -> None:
    model = LookupSymbolOutput(symbol="Pipeline", path="src/pipeline.py", line=1)
    with pytest.raises(ValidationError):
        model.line = 2


# The topology.


def test_topology_refuses_unknown_key() -> None:
    with pytest.raises(ValidationError):
        PipelineTopology(namespace="bonfire-test-pipeline", task_queue="anything")


@pytest.mark.parametrize("blank", ["", "   ", "\t\n"])
def test_topology_refuses_blank_namespace(blank: str) -> None:
    with pytest.raises(ValidationError):
        PipelineTopology(namespace=blank)


def test_topology_declares_no_endpoints_by_default() -> None:
    assert PipelineTopology(namespace="bonfire-test-pipeline").endpoints == {}


def test_topology_is_frozen() -> None:
    model = _pipeline(DECLARED)
    with pytest.raises(ValidationError):
        model.namespace = "elsewhere"


def test_topology_maps_each_endpoint_to_its_service_name_stripped() -> None:
    model = _pipeline({" code-graph ": " CodeGraph ", "billing\t": "\nbilling-ledger"})
    assert model.endpoints == {"code-graph": "CodeGraph", "billing": "billing-ledger"}


@pytest.mark.parametrize(
    "endpoints",
    [
        {"": "CodeGraph"},
        {"   ": "CodeGraph"},
        {"code-graph": ""},
        {"code-graph": " \t"},
        {"code-graph": "CodeGraph", "": "billing-ledger"},
    ],
    ids=["empty-endpoint", "blank-endpoint", "empty-service", "blank-service", "one-of-two"],
)
def test_topology_refuses_an_empty_endpoint_or_service_name(endpoints: dict[str, str]) -> None:
    with pytest.raises(ValidationError) as info:
        _pipeline(endpoints)
    # A refusal of the mapping's shape would make this pass with no name ever checked.
    shape = [e for e in info.value.errors() if e["type"] in {"dict_type", "frozen_set_type"}]
    assert not shape, f"the mapping shape was refused, not the empty name: {shape}"


# The call helper: Bonfire's wall, since the server has none.


def test_nexus_client_refuses_endpoint_the_topology_does_not_name() -> None:
    with pytest.raises(EndpointNotDeclaredError) as info:
        nexus_client(_pipeline(DECLARED), CodeGraph, "billing")
    assert (info.value.endpoint, info.value.namespace) == ("billing", "bonfire-test-pipeline")


def test_nexus_client_refuses_every_endpoint_when_topology_names_none() -> None:
    with pytest.raises(EndpointNotDeclaredError):
        nexus_client(PipelineTopology(namespace="bonfire-test-pipeline"), CodeGraph, "code-graph")


def test_endpoint_not_declared_error_message_names_endpoint_and_namespace() -> None:
    with pytest.raises(EndpointNotDeclaredError) as info:
        nexus_client(_pipeline(DECLARED), CodeGraph, "billing")
    message = str(info.value)
    assert "billing" in message and "bonfire-test-pipeline" in message, message


def test_refusal_is_a_non_retryable_application_error_that_fails_the_workflow() -> None:
    # Inside a workflow, an exception that is not a FailureError fails the task, which
    # Temporal retries until the execution timeout, instead of failing the workflow.
    with pytest.raises(EndpointNotDeclaredError) as info:
        nexus_client(_pipeline(DECLARED), CodeGraph, "billing")
    refusal = info.value
    assert isinstance(refusal, FailureError), (
        f"EndpointNotDeclaredError must subclass temporalio.exceptions.FailureError; "
        f"its bases are {[c.__name__ for c in type(refusal).__mro__]}"
    )
    assert isinstance(refusal, ApplicationError), (
        "EndpointNotDeclaredError must subclass temporalio.exceptions.ApplicationError"
    )
    assert refusal.non_retryable is True, "the refusal must be constructed non_retryable=True"
    assert refusal.type == "EndpointNotDeclaredError", refusal.type
    # ApplicationError's str() prefixes the type, so the unchanged text is .message.
    expected = "endpoint 'billing' is not declared by namespace 'bonfire-test-pipeline'"
    assert refusal.message == expected
    assert (refusal.endpoint, refusal.namespace) == ("billing", "bonfire-test-pipeline")


def test_nexus_client_refuses_before_any_call_into_temporalio() -> None:
    # temporalio raises ValueError for a class with no service definition. The refusal
    # must win: if Bonfire's check ran second, this would be Temporal's ValueError.
    with pytest.raises(EndpointNotDeclaredError):
        nexus_client(_pipeline(DECLARED), NotAService, "billing")


def test_nexus_client_with_declared_endpoint_reaches_temporalio() -> None:
    with pytest.raises(ValueError) as info:
        nexus_client(_pipeline(DECLARED), NotAService, "code-graph")
    assert not isinstance(info.value, EndpointNotDeclaredError), info.value


def test_nexus_client_with_declared_endpoint_returns_temporal_nexus_client() -> None:
    client = nexus_client(_pipeline(DECLARED), CodeGraph, "code-graph")
    assert isinstance(client, temporalio.workflow.NexusClient), type(client)


# The call helper: an endpoint is tied to the contract it was declared for.


def test_nexus_client_refuses_a_service_the_endpoint_is_not_declared_for(
    unreachable_temporal: None,
) -> None:
    with pytest.raises(_mismatch_error()) as info:
        nexus_client(_pipeline(BOTH), Billing, "code-graph")
    refusal = info.value
    assert (refusal.endpoint, refusal.declared, refusal.asked) == (
        "code-graph",
        "CodeGraph",
        "billing-ledger",
    )


@pytest.mark.parametrize(("service", "endpoint"), [(CodeGraph, "code-graph"), (Billing, "billing")])
def test_declared_contract_through_its_own_endpoint_reaches_temporalio(
    monkeypatch: pytest.MonkeyPatch, service: type, endpoint: str
) -> None:
    sentinel = object()
    calls: list[tuple[type, str]] = []

    def _create(*, service: type, endpoint: str) -> object:
        calls.append((service, endpoint))
        return sentinel

    monkeypatch.setattr(nexus.temporalio.workflow, "create_nexus_client", _create)
    assert nexus_client(_pipeline(BOTH), service, endpoint) is sentinel
    assert calls == [(service, endpoint)]


@pytest.mark.parametrize("spaced", [" code-graph", "code-graph ", "\tcode-graph\n", "", " "])
def test_nexus_client_compares_the_endpoint_argument_unstripped(
    unreachable_temporal: None, spaced: str
) -> None:
    with pytest.raises(EndpointNotDeclaredError) as info:
        nexus_client(_pipeline(DECLARED), CodeGraph, spaced)
    assert info.value.endpoint == spaced, repr(info.value.endpoint)


def test_mismatch_is_a_non_retryable_application_error_that_fails_the_workflow() -> None:
    with pytest.raises(_mismatch_error()) as info:
        nexus_client(_pipeline(DECLARED), Billing, "code-graph")
    refusal = info.value
    assert isinstance(refusal, ApplicationError), (
        "EndpointContractMismatchError must subclass temporalio.exceptions.ApplicationError; "
        f"its bases are {[c.__name__ for c in type(refusal).__mro__]}"
    )
    assert refusal.non_retryable is True, "the mismatch must be constructed non_retryable=True"
    assert refusal.type == "EndpointContractMismatchError", refusal.type
    expected = "endpoint 'code-graph' is declared for service 'CodeGraph', not 'billing-ledger'"
    assert refusal.message == expected


# The public surface.


@pytest.mark.parametrize(
    ("name", "home"),
    [
        ("CodeGraph", contracts),
        ("LookupSymbolInput", contracts),
        ("LookupSymbolOutput", contracts),
        ("PipelineTopology", topology),
        ("EndpointNotDeclaredError", nexus),
        ("EndpointContractMismatchError", nexus),
        ("nexus_client", nexus),
    ],
)
def test_package_reexports_name_from_its_module(name: str, home: object) -> None:
    assert getattr(bonfire.temporal, name) is getattr(home, name)


def test_package_data_converter_is_temporal_pydantic_converter() -> None:
    expected = temporalio.contrib.pydantic.pydantic_data_converter
    assert bonfire.temporal.data_converter is expected


# The dependency.


def test_temporal_extra_is_exactly_the_pinned_requirement() -> None:
    extras = tomllib.loads(PYPROJECT.read_text())["project"]["optional-dependencies"]
    assert extras.get("temporal") == [TEMPORAL_REQUIREMENT]


def test_dev_extra_holds_exactly_the_pinned_temporal_requirement() -> None:
    dev = tomllib.loads(PYPROJECT.read_text())["project"]["optional-dependencies"]["dev"]
    assert [req for req in dev if req.startswith("temporalio")] == [TEMPORAL_REQUIREMENT]
