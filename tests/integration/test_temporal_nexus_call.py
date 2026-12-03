# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""One pipeline calls one shared service through a declared Nexus contract, on a real server.

The Temporal server does not enforce this wall today. An endpoint names no allowed callers,
and the dev server has no authorizer, so any namespace on it may call any endpoint.
Bonfire's call helper, ``bonfire.temporal.nexus_client``, refuses an endpoint the
pipeline's topology does not name, before any call into Temporal; the unit tests prove that
refusal. The wall covers only calls made through the helper; a runner that routes every call
through it is a later step. The asserts here are structure: the answer arrives through the
endpoint, the call is in the caller's history, the pipeline namespace runs no worker for the
service, and the shared namespace cannot see the caller's run.

This module needs a live Temporal server. It is marked ``live``, so it is deselected by
default, and it runs with ``-m live`` and ``BONFIRE_TEMPORAL_ADDRESS`` set to the server's
address; with the address unset it skips. Nothing here starts or downloads a server.
Namespaces and the endpoint are named from ``BONFIRE_TEMPORAL_NAMESPACE_PREFIX`` (default
``bonfire-test``) and created only if absent.
"""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta

import nexusrpc.handler
import pytest
from google.protobuf.duration_pb2 import Duration
from temporalio import workflow
from temporalio.api.enums.v1 import EventType, TaskQueueType
from temporalio.api.nexus.v1 import EndpointSpec, EndpointTarget
from temporalio.api.operatorservice.v1 import (
    CreateNexusEndpointRequest,
    ListNexusEndpointsRequest,
)
from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.api.workflowservice.v1 import (
    DescribeTaskQueueRequest,
    ListNamespacesRequest,
    RegisterNamespaceRequest,
)
from temporalio.client import Client, WorkflowFailureError
from temporalio.exceptions import ApplicationError
from temporalio.service import RPCError, RPCStatusCode
from temporalio.worker import Worker
from temporalio.worker.workflow_sandbox import (
    SandboxedWorkflowRunner,
    SandboxRestrictions,
)

with workflow.unsafe.imports_passed_through():
    from bonfire.temporal import (
        CodeGraph,
        LookupSymbolInput,
        LookupSymbolOutput,
        PipelineTopology,
        data_converter,
        nexus_client,
    )

ADDRESS = os.environ.get("BONFIRE_TEMPORAL_ADDRESS", "")
PREFIX = os.environ.get("BONFIRE_TEMPORAL_NAMESPACE_PREFIX", "bonfire-test")
PIPELINE_NS = f"{PREFIX}-pipeline"
SHARED_NS = f"{PREFIX}-shared"
ENDPOINT = f"{PREFIX}-code-graph"
UNDECLARED_ENDPOINT = f"{PREFIX}-undeclared"
SERVICE_QUEUE = f"{PREFIX}-code-graph"
CALLER_QUEUE = f"{PREFIX}-pipeline-caller"
CODE_GRAPH = nexusrpc.get_service_definition(CodeGraph).name

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        not ADDRESS, reason="BONFIRE_TEMPORAL_ADDRESS is not set; no Temporal server to call"
    ),
]


@nexusrpc.handler.service_handler(service=CodeGraph)
class FakeCodeGraph:
    """Answers deterministically, so the asserted answer is a literal."""

    @nexusrpc.handler.sync_operation
    async def lookup_symbol(
        self, ctx: nexusrpc.handler.StartOperationContext, input: LookupSymbolInput
    ) -> LookupSymbolOutput:
        return LookupSymbolOutput(
            symbol=input.symbol, path=f"src/{input.symbol.lower()}.py", line=1
        )


@workflow.defn
class PipelineCaller:
    @workflow.run
    async def run(self, topology: PipelineTopology, symbol: str) -> LookupSymbolOutput:
        # The topology here names exactly one endpoint; the call goes to it.
        endpoint = next(iter(topology.endpoints))
        graph = nexus_client(topology, CodeGraph, endpoint)
        return await graph.execute_operation(
            CodeGraph.lookup_symbol,
            LookupSymbolInput(symbol=symbol),
            schedule_to_close_timeout=timedelta(seconds=10),
        )


@workflow.defn
class UndeclaredCaller:
    @workflow.run
    async def run(self, topology: PipelineTopology) -> None:
        nexus_client(topology, CodeGraph, UNDECLARED_ENDPOINT)


@dataclass(frozen=True)
class CallRecord:
    result: LookupSymbolOutput
    history: list[str]
    workflow_id: str
    pipeline_nexus_pollers: int
    shared_nexus_pollers: int
    pipeline: Client
    shared: Client


async def _connect(namespace: str = "default") -> Client:
    # The bridge raises RuntimeError("Failed client connect: ...") when nothing answers
    # (temporalio/bridge/src/client.rs, connect_client); any other RuntimeError is real.
    try:
        return await Client.connect(ADDRESS, namespace=namespace, data_converter=data_converter)
    except RuntimeError as exc:
        if not str(exc).startswith("Failed client connect"):
            raise
        pytest.skip(f"no Temporal server answered at {ADDRESS}: {exc}")


async def _ensure_namespace(root: Client, name: str) -> bool:
    names: list[str] = []
    page = b""
    while True:
        resp = await root.workflow_service.list_namespaces(
            ListNamespacesRequest(page_size=100, next_page_token=page)
        )
        names += [n.namespace_info.name for n in resp.namespaces]
        page = resp.next_page_token
        if not page:
            break
    if name in names:
        return False
    await root.workflow_service.register_namespace(
        RegisterNamespaceRequest(
            namespace=name,
            description="Bonfire Nexus integration test.",
            workflow_execution_retention_period=Duration(seconds=86400),
        )
    )
    return True


async def _ensure_endpoint(root: Client) -> None:
    resp = await root.operator_service.list_nexus_endpoints(ListNexusEndpointsRequest())
    if any(e.spec.name == ENDPOINT for e in resp.endpoints):
        return
    await root.operator_service.create_nexus_endpoint(
        CreateNexusEndpointRequest(
            spec=EndpointSpec(
                name=ENDPOINT,
                target=EndpointTarget(
                    worker=EndpointTarget.Worker(namespace=SHARED_NS, task_queue=SERVICE_QUEUE)
                ),
            )
        )
    )


async def _nexus_pollers(client: Client, queue: str) -> int:
    resp = await client.workflow_service.describe_task_queue(
        DescribeTaskQueueRequest(
            namespace=client.namespace,
            task_queue=TaskQueue(name=queue),
            task_queue_type=TaskQueueType.TASK_QUEUE_TYPE_NEXUS,
        )
    )
    return len(resp.pollers)


@pytest.fixture
async def call() -> AsyncIterator[CallRecord]:
    """Run one caller workflow through the endpoint and record what the server shows."""
    root = await _connect()
    created = [await _ensure_namespace(root, ns) for ns in (PIPELINE_NS, SHARED_NS)]
    if any(created):
        await asyncio.sleep(2)  # a new namespace is not served until the cache refreshes
    await _ensure_endpoint(root)

    shared = await _connect(SHARED_NS)
    pipeline = await _connect(PIPELINE_NS)
    handler_worker = Worker(
        shared, task_queue=SERVICE_QUEUE, nexus_service_handlers=[FakeCodeGraph()]
    )
    caller_worker = Worker(
        pipeline,
        task_queue=CALLER_QUEUE,
        workflows=[PipelineCaller, UndeclaredCaller],
        # The sandbox re-imports this module, and pytest must not be imported twice.
        workflow_runner=SandboxedWorkflowRunner(
            restrictions=SandboxRestrictions.default.with_passthrough_modules("pytest")
        ),
    )
    topology = PipelineTopology(namespace=PIPELINE_NS, endpoints={ENDPOINT: CODE_GRAPH})
    async with handler_worker, caller_worker:
        workflow_id = f"{PREFIX}-nexus-call-{uuid.uuid4().hex}"
        handle = await pipeline.start_workflow(
            PipelineCaller.run,
            args=[topology, "Pipeline"],
            id=workflow_id,
            task_queue=CALLER_QUEUE,
            execution_timeout=timedelta(seconds=30),
        )
        result = await handle.result()
        history = [EventType.Name(ev.event_type) async for ev in handle.fetch_history_events()]
        yield CallRecord(
            result=result,
            history=history,
            workflow_id=workflow_id,
            pipeline_nexus_pollers=await _nexus_pollers(pipeline, SERVICE_QUEUE),
            shared_nexus_pollers=await _nexus_pollers(shared, SERVICE_QUEUE),
            pipeline=pipeline,
            shared=shared,
        )


async def test_answer_arrives_through_the_declared_endpoint(call: CallRecord) -> None:
    assert call.result == LookupSymbolOutput(symbol="Pipeline", path="src/pipeline.py", line=1)


async def test_call_is_scheduled_then_completed_in_caller_history(call: CallRecord) -> None:
    nexus_events = [name for name in call.history if name.startswith("EVENT_TYPE_NEXUS_")]
    assert nexus_events == [
        "EVENT_TYPE_NEXUS_OPERATION_SCHEDULED",
        "EVENT_TYPE_NEXUS_OPERATION_COMPLETED",
    ], call.history


async def test_pipeline_namespace_runs_no_worker_for_the_service(call: CallRecord) -> None:
    # The shared count proves the queue name is live, so a zero below is not vacuous.
    assert call.shared_nexus_pollers >= 1, "the handler worker is not polling the service queue"
    assert call.pipeline_nexus_pollers == 0


async def test_shared_namespace_cannot_see_the_callers_run(call: CallRecord) -> None:
    # The pipeline sees its own run, so NOT_FOUND below is about the namespace, not the id.
    await call.pipeline.get_workflow_handle(call.workflow_id).describe()
    with pytest.raises(RPCError) as info:
        await call.shared.get_workflow_handle(call.workflow_id).describe()
    assert info.value.status == RPCStatusCode.NOT_FOUND


async def test_undeclared_endpoint_fails_the_workflow_with_the_typed_refusal(
    call: CallRecord,
) -> None:
    # The fixture's workers stay up while the test runs, so this run uses the caller worker.
    topology = PipelineTopology(namespace=PIPELINE_NS, endpoints={ENDPOINT: CODE_GRAPH})
    assert UNDECLARED_ENDPOINT not in topology.endpoints
    started = time.monotonic()
    with pytest.raises(WorkflowFailureError) as info:
        await call.pipeline.execute_workflow(
            UndeclaredCaller.run,
            topology,
            id=f"{PREFIX}-nexus-refusal-{uuid.uuid4().hex}",
            task_queue=CALLER_QUEUE,
            execution_timeout=timedelta(seconds=30),
        )
    elapsed = time.monotonic() - started
    cause = info.value.cause
    assert isinstance(cause, ApplicationError), (
        f"the refusal must fail the workflow as an ApplicationError; the cause was "
        f"{type(cause).__name__}: {cause}, so the workflow task retried instead"
    )
    assert cause.type == "EndpointNotDeclaredError", cause.type
    assert cause.non_retryable is True, "the refusal must reach the client non retryable"
    assert UNDECLARED_ENDPOINT in cause.message, cause.message
    assert elapsed < 15, f"the refusal took {elapsed:.1f}s; it must fail fast, not time out"
