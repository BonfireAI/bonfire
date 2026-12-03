# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""RED: the card is the ceiling at the backend, the one point every dispatch passes.

``bonfire.dispatch.card_ceiling.CardCeilingBackend`` wraps any ``AgentBackend``. On
``execute`` it caps ``options.tools`` at the card of ``options.role``, emits one
``card.ceiling`` and hands the inner backend a capped copy. Composition hands that one
wrapped backend to the engine and to every handler, so the wizard and the sage
correction stage are capped too.

The sage is a judge and never edits what it judges. The correction stage dispatches
its edit as the knight, whose card lists Edit, and ``PENDING_RULING`` names nothing,
so no stage keeps a tool past its card.

Seams this file assumes (the test writer's choice, not the contract's):
``wrap_backend(backend, *, bus)`` is the one way to wrap, returning an already wrapped
backend unchanged; ``CardCeilingBackend`` emits on the bus it was wrapped with; the
event's ``pending`` is a mapping of tool to reason, empty by default; the card is read
through the name ``load_card``, so patching it in ``bonfire.dispatch.card_ceiling``
or in ``bonfire.agent.cards`` reaches it.
"""

from __future__ import annotations

import dataclasses
from importlib import resources
from pathlib import Path
from typing import Any

import pytest

from bonfire.agent.cards import load_card
from bonfire.dispatch.card_ceiling import _card_role
from bonfire.events.bus import EventBus
from bonfire.models.config import PipelineConfig
from bonfire.models.envelope import Envelope, TaskStatus
from bonfire.models.events import BonfireEvent
from bonfire.models.plan import StageSpec, WorkflowPlan, WorkflowType
from bonfire.protocols import DispatchOptions

_CEILING = "card.ceiling"


def _report(role: Any) -> str:
    """A report naming every hand-on section of the role's card, so a checked card
    accepts the first dispatch. ``load_card`` is bound at import, so a test that
    patches the name does not reach this."""
    card_role = _card_role(role) if isinstance(role, str) else None
    if card_role is None:
        return "done"
    sections = load_card(card_role).hands_on.sections
    return "".join(f"## {s}\nPASS\n\n" for s in sections)


class _Recorder:
    """The inner backend: records what reached it."""

    marker = "inner"

    def __init__(self, healthy: bool = True) -> None:
        self.calls: list[tuple[Envelope, Any]] = []
        self._healthy = healthy

    async def execute(self, envelope: Envelope, *, options: Any) -> Envelope:
        self.calls.append((envelope, options))
        role = getattr(options, "role", None)
        return envelope.with_result(_report(role), cost_usd=0.0)

    async def health_check(self) -> bool:
        return self._healthy


def _bus() -> tuple[EventBus, list[BonfireEvent]]:
    bus = EventBus()
    seen: list[BonfireEvent] = []

    async def _keep(event: BonfireEvent) -> None:
        seen.append(event)

    bus.subscribe_all(_keep)
    return bus, seen


def _ceilings(seen: list[BonfireEvent]) -> list[Any]:
    return [e for e in seen if e.event_type == _CEILING]


def _one(seen: list[BonfireEvent]) -> Any:
    events = _ceilings(seen)
    assert len(events) == 1, f"expected exactly one {_CEILING!r} event, got {len(events)}"
    return events[0]


def _wrap(inner: Any, bus: EventBus) -> Any:
    from bonfire.dispatch.card_ceiling import wrap_backend

    return wrap_backend(inner, bus=bus)


def _patch_load_card(monkeypatch: pytest.MonkeyPatch, fake: Any) -> None:
    monkeypatch.setattr("bonfire.agent.cards.load_card", fake)
    monkeypatch.setattr("bonfire.dispatch.card_ceiling.load_card", fake, raising=False)


# ---------------------------------------------------------------------------
# The backend called directly
# ---------------------------------------------------------------------------


async def test_knight_options_holding_bash_reach_the_inner_backend_with_read_only() -> None:
    bus, seen = _bus()
    inner = _Recorder()
    asked = DispatchOptions(model="m", max_turns=3, tools=["Bash", "Read"], role="knight")
    await _wrap(inner, bus).execute(Envelope(task="t"), options=asked)

    assert len(inner.calls) == 1, "the wrapper did not call the inner backend exactly once"
    received = inner.calls[0][1]
    assert received.tools == ["Read"], f"Bash reached a knight past its card: {received.tools}"
    assert (received.model, received.max_turns, received.role) == ("m", 3, "knight")
    assert asked.tools == ["Bash", "Read"], "the caller's options were changed in place"
    event = _one(seen)
    assert event.role == "knight"
    assert list(event.granted) == ["Read"]
    assert list(event.dropped) == ["Bash"]
    assert dict(event.pending) == {}


async def test_every_other_attribute_passes_through_to_the_inner_backend() -> None:
    bus, _ = _bus()
    wrapped = _wrap(_Recorder(healthy=False), bus)
    assert wrapped.marker == "inner", "an attribute of the inner backend did not pass through"
    assert await wrapped.health_check() is False, "health_check did not reach the inner backend"


def test_wrapping_twice_is_a_no_op() -> None:
    from bonfire.dispatch.card_ceiling import CardCeilingBackend

    bus, _ = _bus()
    once = _wrap(_Recorder(), bus)
    assert isinstance(once, CardCeilingBackend)
    assert _wrap(once, bus) is once, "an already wrapped backend was wrapped again"


def test_the_wrapped_backend_exposes_the_backend_it_was_given_as_inner() -> None:
    bus, _ = _bus()
    given = _Recorder()
    assert _wrap(given, bus).inner is given, "`.inner` is not the backend that was wrapped"


def _cards_with_broken_knight(folder: Path) -> Path:
    shipped = resources.files("bonfire.agent.cards")
    for entry in shipped.iterdir():
        if entry.name.endswith(".md"):
            (folder / entry.name).write_text(entry.read_text(encoding="utf-8"), encoding="utf-8")
    (folder / "knight.md").write_text("no header here\n", encoding="utf-8")
    return folder


async def test_broken_card_returns_a_failed_envelope_and_never_reaches_the_inner_backend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bonfire.agent import cards

    folder = _cards_with_broken_knight(tmp_path)
    real = cards.load_card

    def _from_folder(role: str, folder_arg: Path | None = None) -> Any:
        return real(role, folder)

    _patch_load_card(monkeypatch, _from_folder)
    bus, _ = _bus()
    inner = _Recorder()
    result = await _wrap(inner, bus).execute(
        Envelope(task="t"), options=DispatchOptions(tools=["Read"], role="knight")
    )
    assert inner.calls == [], "a knight with a broken card reached the inner backend"
    assert result.status == TaskStatus.FAILED
    message = result.error.message if result.error else ""
    assert "knight.md" in message, f"the failure does not name the card: {message!r}"
    assert "repair" in message or "restore" in message, f"no fix is named: {message!r}"


async def test_the_sage_asking_for_edit_reaches_the_backend_with_read_only() -> None:
    bus, seen = _bus()
    inner = _Recorder()
    await _wrap(inner, bus).execute(
        Envelope(task="t"), options=DispatchOptions(tools=["Edit", "Bash", "Read"], role="sage")
    )
    assert inner.calls[0][1].tools == ["Read"], (
        f"the sage reached the backend holding {inner.calls[0][1].tools}; its card lists no "
        "Edit and no stage may keep a tool past a card"
    )
    event = _one(seen)
    assert list(event.dropped) == ["Edit", "Bash"]
    assert dict(event.pending) == {}, f"the sage's Edit is still pending: {dict(event.pending)}"


async def test_the_pending_allowance_is_for_the_sage_alone() -> None:
    bus, seen = _bus()
    inner = _Recorder()
    await _wrap(inner, bus).execute(
        Envelope(task="t"), options=DispatchOptions(tools=["Edit", "Read"], role="wizard")
    )
    assert inner.calls[0][1].tools == ["Read"], "the sage's pending Edit leaked to the wizard"
    event = _one(seen)
    assert list(event.dropped) == ["Edit"]
    assert dict(event.pending) == {}


def test_the_pending_map_names_no_allowance() -> None:
    from bonfire.dispatch.card_ceiling import PENDING_RULING

    assert PENDING_RULING == {}, (
        f"PENDING_RULING holds {sorted(PENDING_RULING)}: no stage may keep a tool past a card; "
        "a new allowance needs this test changed with it"
    )


# ---------------------------------------------------------------------------
# The engine path: still capped, one event per dispatch
# ---------------------------------------------------------------------------


class _Policy:
    def __init__(self, tools: list[str]) -> None:
        self._tools = tools

    def tools_for(self, role: str) -> list[str]:
        return list(self._tools)


async def test_engine_path_caps_with_exactly_one_event_per_dispatch() -> None:
    from bonfire.engine.pipeline import PipelineEngine

    bus, seen = _bus()
    inner = _Recorder()
    plan = WorkflowPlan(
        name="card-ceiling-everywhere",
        workflow_type=WorkflowType.STANDARD,
        stages=[
            StageSpec(name="s1", agent_name="a1", role="knight"),
            StageSpec(name="s2", agent_name="a2", role="knight", depends_on=["s1"]),
        ],
    )
    engine = PipelineEngine(
        backend=_wrap(inner, bus),
        bus=bus,
        config=PipelineConfig(),
        tool_policy=_Policy(["Bash", "Read"]),
    )
    result = await engine.run(plan)
    assert result.success is True, f"the run failed: {result.error!r}"
    assert [o.tools for _, o in inner.calls] == [["Read"], ["Read"]]
    events = _ceilings(seen)
    assert len(events) == len(inner.calls), (
        f"{len(events)} {_CEILING!r} events for {len(inner.calls)} dispatches; the engine "
        "and the backend both capped"
    )


# ---------------------------------------------------------------------------
# Handler built stages
# ---------------------------------------------------------------------------


class _GitHub:
    async def get_pr_diff(self, number: int) -> str:
        return "diff --git a/x b/x\n"

    async def get_pr_files(self, number: int) -> list[Any]:
        return []

    async def post_review(self, number: int, body: str, event: str = "COMMENT") -> None:
        return None


async def _run_wizard(inner: _Recorder, *, raw: bool = False) -> list[BonfireEvent]:
    from bonfire.handlers.wizard import WizardHandler

    bus, seen = _bus()
    backend = inner if raw else _wrap(inner, bus)
    handler = WizardHandler(
        github_client=_GitHub(), backend=backend, config=PipelineConfig(), event_bus=bus
    )
    await handler.handle(
        StageSpec(name="wizard", agent_name="wizard", role="wizard", handler_name="wizard"),
        Envelope(task="review"),
        {"pr_number": "7"},
    )
    assert len(inner.calls) == 1, "the wizard handler never dispatched"
    return seen


async def test_wizard_handler_dispatch_reports_its_ceiling() -> None:
    inner = _Recorder()
    event = _one(await _run_wizard(inner))
    assert event.role == "wizard"
    assert list(event.granted) == ["Read", "Grep", "Glob"]
    assert list(event.dropped) == []


async def test_wizard_options_wider_than_its_card_are_capped_at_the_backend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from bonfire.agent import cards

    real = cards.load_card
    narrowed = dataclasses.replace(real("wizard"), tools=("Read",))

    def _narrow_wizard(role: str, folder: Path | None = None) -> Any:
        return narrowed if role == "wizard" else real(role, folder)

    _patch_load_card(monkeypatch, _narrow_wizard)
    inner = _Recorder()
    event = _one(await _run_wizard(inner))
    assert inner.calls[0][1].tools == ["Read"], "the wizard handler dispatched past its card"
    assert list(event.dropped) == ["Grep", "Glob"]


async def _run_sage_correction(
    inner: _Recorder, repo: Path, *, raw: bool = False
) -> list[BonfireEvent]:
    """Run the correction stage over *repo*, a git repository; without one it dispatches nothing."""
    from bonfire.handlers.sage_correction_bounce import SageCorrectionBounceHandler

    class _Verdict:
        verdict = "sage_under_marked"

    class _Classifier:
        def classify(self, **_kw: Any) -> Any:
            return _Verdict()

    bus, seen = _bus()
    handler = SageCorrectionBounceHandler(
        backend=inner if raw else _wrap(inner, bus),
        classifier=_Classifier(),
        config=PipelineConfig(),
        event_bus=bus,
        repo_path=repo,
    )
    await handler.handle(
        StageSpec(name="sage", agent_name="sage", role="synthesizer"),
        Envelope(task="t"),
        {"warrior": "1 failed"},
    )
    assert len(inner.calls) == 1, "the sage correction handler never dispatched"
    return seen


async def test_the_correction_is_dispatched_as_the_knight_with_read_and_edit(
    correction_repo: Path,
) -> None:
    from bonfire.handlers.sage_dispatch_options import SageCorrectionDispatchOptions

    inner = _Recorder()
    event = _one(await _run_sage_correction(inner, correction_repo))
    received = inner.calls[0][1]
    assert isinstance(received, SageCorrectionDispatchOptions), "the capped copy lost its type"
    assert _card_role(received.role) == "knight", (
        f"the correction reached the backend as role {received.role!r}, card "
        f"{_card_role(received.role)!r}; it edits tests, so it is the knight's dispatch"
    )
    assert sorted(received.tools) == ["Edit", "Read"]
    assert event.role == "knight"
    assert sorted(event.granted) == ["Edit", "Read"]
    assert list(event.dropped) == []
    assert dict(event.pending) == {}, f"the correction kept a tool pending: {dict(event.pending)}"


async def test_the_sage_never_reaches_the_backend_holding_edit_yet_the_correction_does(
    correction_repo: Path,
) -> None:
    inner = _Recorder()
    await _run_sage_correction(inner, correction_repo)
    sage_with_edit = [
        o.role for _, o in inner.calls if _card_role(o.role) == "sage" and "Edit" in o.tools
    ]
    assert sage_with_edit == [], (
        f"the sage reached the backend holding Edit as {sage_with_edit}; a judge never edits "
        "what it judges"
    )
    # Emptying the allowance alone would leave the sage with Read and the correction unmade.
    holding_edit = [o.role for _, o in inner.calls if "Edit" in o.tools]
    assert holding_edit, "no dispatch from the correction stage holds Edit; it can never land"


# ---------------------------------------------------------------------------
# Each constructor wraps the backend it is given, once
# ---------------------------------------------------------------------------


async def test_engine_built_with_a_raw_backend_still_caps_a_knights_bash() -> None:
    from bonfire.engine.pipeline import PipelineEngine

    bus, seen = _bus()
    inner = _Recorder()
    plan = WorkflowPlan(
        name="raw-engine",
        workflow_type=WorkflowType.STANDARD,
        stages=[StageSpec(name="s1", agent_name="a1", role="knight")],
    )
    engine = PipelineEngine(
        backend=inner, bus=bus, config=PipelineConfig(), tool_policy=_Policy(["Bash", "Read"])
    )
    result = await engine.run(plan)
    assert result.success is True, f"the run failed: {result.error!r}"
    assert inner.calls[0][1].tools == ["Read"], "an engine built directly dispatched Bash uncapped"
    assert list(_one(seen).dropped) == ["Bash"]


async def test_wizard_handler_built_with_a_raw_backend_still_caps_at_its_card(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from bonfire.agent import cards

    real = cards.load_card
    narrowed = dataclasses.replace(real("wizard"), tools=("Read",))

    def _narrow_wizard(role: str, folder: Path | None = None) -> Any:
        return narrowed if role == "wizard" else real(role, folder)

    _patch_load_card(monkeypatch, _narrow_wizard)
    inner = _Recorder()
    seen = await _run_wizard(inner, raw=True)
    assert inner.calls[0][1].tools == ["Read"], "a wizard handler built directly went uncapped"
    assert list(_one(seen).dropped) == ["Grep", "Glob"]


async def test_sage_handler_built_with_a_raw_backend_caps_the_knight_with_nothing_pending(
    monkeypatch: pytest.MonkeyPatch,
    correction_repo: Path,
) -> None:
    monkeypatch.setattr(
        "bonfire.handlers.sage_correction_bounce.SAGE_CORRECTION_ALLOWED_TOOLS",
        frozenset({"Read", "Edit", "Bash"}),
    )
    inner = _Recorder()
    seen = await _run_sage_correction(inner, correction_repo, raw=True)
    event = _one(seen)
    assert event.role == "knight", f"the correction was capped at the {event.role!r} card"
    assert sorted(inner.calls[0][1].tools) == ["Edit", "Read"], (
        f"a sage handler built directly dispatched {inner.calls[0][1].tools}"
    )
    assert list(event.dropped) == ["Bash"]
    assert dict(event.pending) == {}


def test_no_constructor_wraps_an_already_wrapped_backend_twice() -> None:
    from bonfire.engine.pipeline import PipelineEngine
    from bonfire.handlers.sage_correction_bounce import SageCorrectionBounceHandler
    from bonfire.handlers.wizard import WizardHandler

    bus, _ = _bus()
    wrapped = _wrap(_Recorder(), bus)
    built = {
        "engine": PipelineEngine(backend=wrapped, bus=bus, config=PipelineConfig()),
        "wizard": WizardHandler(
            github_client=_GitHub(), backend=wrapped, config=PipelineConfig(), event_bus=bus
        ),
        "sage": SageCorrectionBounceHandler(
            backend=wrapped, config=PipelineConfig(), event_bus=bus
        ),
    }
    rewrapped = sorted(name for name, obj in built.items() if obj._backend is not wrapped)
    assert rewrapped == [], f"wrapped a second time by: {rewrapped}"


def test_the_wrapped_backend_is_an_agent_backend() -> None:
    from bonfire.dispatch.card_ceiling import wrap_backend
    from bonfire.protocols import AgentBackend

    wrapped = wrap_backend(_Recorder(), bus=None)
    assert isinstance(wrapped, AgentBackend), "the wrapper fails the AgentBackend protocol check"


async def test_a_backend_wrapped_with_no_bus_still_caps() -> None:
    from bonfire.dispatch.card_ceiling import wrap_backend

    inner = _Recorder()
    await wrap_backend(inner, bus=None).execute(
        Envelope(task="t"), options=DispatchOptions(tools=["Bash", "Read"], role="knight")
    )
    assert inner.calls[0][1].tools == ["Read"], "with no bus the ceiling did not hold"


# ---------------------------------------------------------------------------
# Composition hands the one wrapped backend to the engine and every handler
# ---------------------------------------------------------------------------


def test_composition_hands_one_wrapped_backend_to_the_engine_and_the_handlers(
    tmp_path: Path,
) -> None:
    from bonfire.dispatch.card_ceiling import CardCeilingBackend
    from bonfire.engine.composition import build_default_engine
    from bonfire.workflow.standard import debug

    engine = build_default_engine(debug(), project_root=tmp_path)
    assert isinstance(engine._backend, CardCeilingBackend), "the engine's backend is unwrapped"
    holders = {n: h for n, h in engine._handlers.items() if hasattr(h, "_backend")}
    assert {"wizard", "sage_correction_bounce"} <= set(holders), f"holders: {sorted(holders)}"
    strays = sorted(n for n, h in holders.items() if h._backend is not engine._backend)
    assert strays == [], f"handlers holding another backend: {strays}"
    assert _wrap(engine._backend, EventBus()) is engine._backend
