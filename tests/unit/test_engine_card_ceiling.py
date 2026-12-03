# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""RED: on the engine, a role's card is the ceiling of the tools it is dispatched with.

The pipeline's ``ToolPolicy`` may narrow a card role below its card, never widen it.
Every dispatch of a card role emits ``card.ceiling``. A card that fails to load stops
its own stage before dispatch; any other fault in the ceiling fails closed: it leaves
the ceiling, the dispatch runner fails the stage naming the exception type, and the
inner backend is never called.

Seam this file assumes (the test writer's choice, not the contract's): since piece 3
the ceiling lives in ``bonfire.dispatch.card_ceiling``, and the engine is handed a
backend wrapped by its ``wrap_backend``, as composition hands it. The ceiling reads the
card through the name ``load_card`` in ``bonfire.dispatch.card_ceiling``, so the fault
tests patch that name alone: the engine's run start check reads the package attribute and
is tested in test_engine_card_ceiling_limits.py.
"""

from __future__ import annotations

from importlib import resources
from pathlib import Path
from typing import Any

import pytest

from bonfire.agent.cards import load_card
from bonfire.dispatch.card_ceiling import _card_role
from bonfire.events.bus import EventBus
from bonfire.models.config import PipelineConfig
from bonfire.models.envelope import Envelope
from bonfire.models.events import BonfireEvent
from bonfire.models.plan import StageSpec, WorkflowPlan, WorkflowType
from bonfire.protocols import DispatchOptions

_CEILING = "card.ceiling"


def _report(role: str) -> str:
    """A report naming every hand-on section of the role's card, so a checked card
    accepts the first dispatch. ``load_card`` is bound at import, so a test that
    patches the name to raise does not reach this."""
    card_role = _card_role(role)
    if card_role is None:
        return "done"
    sections = load_card(card_role).hands_on.sections
    return "".join(f"## {s}\nPASS\n\n" for s in sections)


class _Backend:
    def __init__(self) -> None:
        self.calls: list[tuple[Envelope, DispatchOptions]] = []

    async def execute(self, envelope: Envelope, *, options: DispatchOptions) -> Envelope:
        self.calls.append((envelope, options))
        return envelope.with_result(_report(options.role), cost_usd=0.0)

    async def health_check(self) -> bool:
        return True


class _Policy:
    """Answers the same list for every role, so the card alone decides what is cut."""

    def __init__(self, tools: list[str]) -> None:
        self._tools = tools

    def tools_for(self, role: str) -> list[str]:
        return list(self._tools)


def _plan(role: str) -> WorkflowPlan:
    return WorkflowPlan(
        name="card-ceiling",
        workflow_type=WorkflowType.STANDARD,
        stages=[StageSpec(name="s1", agent_name="a1", role=role)],
    )


async def _run(role: str, policy: Any) -> tuple[Any, _Backend, list[BonfireEvent]]:
    from bonfire.dispatch.card_ceiling import wrap_backend
    from bonfire.engine.pipeline import PipelineEngine

    bus = EventBus()
    seen: list[BonfireEvent] = []

    async def _keep(event: BonfireEvent) -> None:
        seen.append(event)

    bus.subscribe_all(_keep)
    backend = _Backend()
    engine = PipelineEngine(
        backend=wrap_backend(backend, bus=bus), bus=bus, config=PipelineConfig(), tool_policy=policy
    )
    result = await engine.run(_plan(role))
    return result, backend, [e for e in seen if e.event_type == _CEILING]


def _one(events: list[BonfireEvent]) -> Any:
    assert len(events) == 1, f"expected exactly one {_CEILING!r} event, got {len(events)}"
    return events[0]


def _patch_dispatch_load_card(monkeypatch: pytest.MonkeyPatch, fake: Any) -> None:
    """Reach the dispatch ceiling alone, leaving the run-start check its real card."""
    monkeypatch.setattr("bonfire.dispatch.card_ceiling.load_card", fake)


# ---------------------------------------------------------------------------
# The ceiling cuts what the card does not name
# ---------------------------------------------------------------------------


async def test_knight_granted_bash_is_dispatched_without_it() -> None:
    result, backend, events = await _run("knight", _Policy(["Bash", "Read"]))
    assert result.success is True
    assert backend.calls[0][1].tools == ["Read"], "Bash reached a knight past its card"
    event = _one(events)
    assert event.role == "knight"
    assert list(event.card_tools) == ["Read", "Write", "Edit", "Grep", "Glob"]
    assert list(event.asked) == ["Bash", "Read"]
    assert list(event.granted) == ["Read"]
    assert list(event.dropped) == ["Bash"]
    assert dict(event.pending) == {}
    assert event.fault == ""


async def test_granted_tools_keep_the_policy_order() -> None:
    _, backend, events = await _run("knight", _Policy(["Glob", "Bash", "Read", "WebFetch"]))
    assert backend.calls[0][1].tools == ["Glob", "Read"]
    assert list(_one(events).dropped) == ["Bash", "WebFetch"]


async def test_policy_narrower_than_the_card_is_unchanged() -> None:
    _, backend, events = await _run("knight", _Policy(["Grep", "Read"]))
    assert backend.calls[0][1].tools == ["Grep", "Read"]
    event = _one(events)
    assert list(event.granted) == ["Grep", "Read"]
    assert list(event.dropped) == []


async def test_empty_policy_answer_stays_empty() -> None:
    _, backend, events = await _run("knight", _Policy([]))
    assert backend.calls[0][1].tools == [], "the ceiling added a tool the policy never gave"
    event = _one(events)
    assert list(event.granted) == []
    assert list(event.dropped) == []


async def test_generic_role_for_knight_is_capped_by_the_knight_card() -> None:
    _, backend, events = await _run("tester", _Policy(["Bash", "Read"]))
    assert backend.calls[0][1].tools == ["Read"], "'tester' normalizes to knight; Bash leaked"
    assert list(_one(events).dropped) == ["Bash"]


# ---------------------------------------------------------------------------
# Roles with no card, and the card that sets no ceiling
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["steward", "gardener", ""])
async def test_role_without_a_card_is_unchanged_and_silent(role: str) -> None:
    _, backend, events = await _run(role, _Policy(["Bash", "Read"]))
    expected = [] if role == "" else ["Bash", "Read"]
    assert backend.calls[0][1].tools == expected
    assert events == [], f"role {role!r} has no card yet emitted {_CEILING!r}"


async def test_session_card_sets_no_ceiling_but_still_reports() -> None:
    _, backend, events = await _run("foreman", _Policy(["Bash", "Read", "Task"]))
    assert backend.calls[0][1].tools == ["Bash", "Read", "Task"]
    event = _one(events)
    assert list(event.card_tools) == ["session"]
    assert list(event.granted) == ["Bash", "Read", "Task"]
    assert list(event.dropped) == []
    assert event.fault == ""


# ---------------------------------------------------------------------------
# The default pipeline does not change
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("role", "floor"),
    [
        ("scout", ["Read", "Write", "Grep", "WebSearch", "WebFetch"]),
        ("knight", ["Read", "Write", "Edit", "Grep", "Glob"]),
        ("warrior", ["Read", "Write", "Edit", "Bash", "Grep", "Glob"]),
        ("prover", ["Read", "Bash", "Grep", "Glob"]),
        ("sage", ["Read", "Write", "Grep"]),
        ("bard", ["Read", "Write", "Grep", "Glob"]),
        ("wizard", ["Read", "Grep", "Glob"]),
        ("foreman", []),
    ],
)
async def test_default_policy_grants_todays_floor(role: str, floor: list[str]) -> None:
    from bonfire.dispatch.tool_policy import DefaultToolPolicy

    _, backend, events = await _run(role, DefaultToolPolicy())
    assert backend.calls[0][1].tools == floor
    event = _one(events)
    assert list(event.granted) == floor
    assert list(event.dropped) == []


# ---------------------------------------------------------------------------
# Faults: a broken card stops its stage; a ceiling bug fails closed
# ---------------------------------------------------------------------------


def _cards_with_broken_knight(folder: Path) -> Path:
    shipped = resources.files("bonfire.agent.cards")
    for entry in shipped.iterdir():
        if entry.name.endswith(".md"):
            (folder / entry.name).write_text(entry.read_text(encoding="utf-8"), encoding="utf-8")
    (folder / "knight.md").write_text("no header here\n", encoding="utf-8")
    return folder


async def test_broken_knight_card_fails_the_stage_before_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from bonfire.agent import cards

    folder = _cards_with_broken_knight(tmp_path)
    real = cards.load_card

    def _from_folder(role: str, folder_arg: Path | None = None) -> Any:
        return real(role, folder)

    _patch_dispatch_load_card(monkeypatch, _from_folder)
    result, backend, _ = await _run("knight", _Policy(["Read"]))
    assert backend.calls == [], "a knight with a broken card was dispatched"
    assert result.success is False
    assert result.failed_stage == "s1", f"the stage did not fail: {result.error!r}"
    assert "knight.md" in result.error, f"the error does not name the card: {result.error!r}"


async def test_ceiling_bug_fails_the_stage_naming_the_exception_and_never_dispatches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _bug(role: str, folder: Path | None = None) -> Any:
        raise RuntimeError("ceiling bug")

    _patch_dispatch_load_card(monkeypatch, _bug)
    result, backend, events = await _run("knight", _Policy(["Bash", "Read"]))
    assert backend.calls == [], (
        f"a faulted ceiling dispatched the knight with {backend.calls[0][1].tools!r}: "
        "the ceiling failed open"
    )
    assert result.success is False, "a faulted ceiling let the stage pass"
    assert result.failed_stage == "s1", f"the stage did not fail: {result.error!r}"
    error = result.stages["s1"].error
    assert error is not None, "the failed stage carries no error"
    assert error.error_type == "RuntimeError", (
        f"the failed envelope does not name the exception type: {error.error_type!r}"
    )
    assert "ceiling bug" in (result.error or ""), f"the error lost the message: {result.error!r}"
    assert events == [], "a faulted ceiling still reported tools it never decided on"


# ---------------------------------------------------------------------------
# The event is a first-class event
# ---------------------------------------------------------------------------


def test_card_ceiling_event_is_in_the_union_and_the_registry() -> None:
    from bonfire.models import events

    cls = getattr(events, "CardCeilingApplied", None)
    assert cls is not None, "bonfire.models.events has no CardCeilingApplied"
    assert events.EVENT_REGISTRY.get(_CEILING) is cls
    assert cls in events.BonfireEventUnion.__args__[0].__args__
    parsed = events.event_adapter.validate_python(
        {
            "event_type": _CEILING,
            "session_id": "s",
            "sequence": 0,
            "role": "knight",
            "card_tools": ["Read"],
            "asked": ["Bash", "Read"],
            "granted": ["Read"],
            "dropped": ["Bash"],
            "fault": "",
        }
    )
    assert isinstance(parsed, cls)
    assert dict(parsed.pending) == {}, "pending must default to empty"
    held = events.event_adapter.validate_python(
        {
            "event_type": _CEILING,
            "session_id": "s",
            "sequence": 0,
            "role": "sage",
            "card_tools": ["Read", "Write", "Grep"],
            "asked": ["Edit", "Read"],
            "granted": ["Edit", "Read"],
            "dropped": [],
            "pending": {"Edit": "pending a decision"},
        }
    )
    assert dict(held.pending) == {"Edit": "pending a decision"}
