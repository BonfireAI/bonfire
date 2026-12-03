# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""The hands-on check: a card role's report against its card's sections.

The check fails closed. A ``CardError`` while reading the card or checking a report
emits a ``fault`` event and fails the stage; any other exception is not caught here and
reaches the engine's run boundary.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from bonfire.agent.cards import CardError, load_card, missing_sections, verdict_problem
from bonfire.dispatch.card_ceiling import _card_role
from bonfire.dispatch.runner import execute_with_retry
from bonfire.models.envelope import Envelope, ErrorDetail, TaskStatus, accumulate_artifacts
from bonfire.models.events import BonfireEvent, HandsOnChecked

if TYPE_CHECKING:
    from bonfire.events.bus import EventBus
    from bonfire.models.plan import StageSpec
    from bonfire.protocols import AgentBackend, DispatchOptions

_PASTED_REPORT_LIMIT = 20_000  # characters of the first report pasted into a send back
_AMBIGUOUS_ASK = (
    "Your verdict line, or the line after it, names more than one of PASS, FAIL and "
    "BLOCKING. Give one overall verdict line, for example '## Verdict: PASS', and finish again."
)

_Note = Callable[..., Awaitable[None]]


def _reason(names: list[str], ambiguous: bool) -> list[str]:
    if not ambiguous:
        return names
    if "verdict" not in names:
        return ["verdict ambiguous", *names]
    return ["verdict ambiguous" if n == "verdict" else n for n in names]


async def _fault(note: _Note, envelope: Envelope, exc: CardError) -> Envelope:
    """Emit the fault and fail the stage's envelope with it."""
    fault = f"{type(exc).__name__}: {exc}"
    await note("fault", [], fault)
    return envelope.with_error(
        ErrorDetail(error_type="hands_on", message=f"hands-on check fault: {fault}")
    )


async def _first_check(
    note: _Note, card_role: str, first: Envelope
) -> tuple[list[str], list[str]] | None:
    """Check the first report; ``None`` when nothing more is to be done."""
    hands_on = load_card(card_role).hands_on
    sections = list(hands_on.sections)
    if not sections:
        return None
    if not hands_on.checked:
        await note("unchecked", [])
        return None
    missing = missing_sections(first.result, sections)
    if not missing:
        await note("pass", [])
        return None
    return sections, missing


async def _send_back(
    backend: AgentBackend,
    bus: EventBus,
    envelope: Envelope,
    options: DispatchOptions,
    first: Envelope,
    missing: list[str],
    ambiguous: bool,
) -> Envelope:
    """Dispatch once more with the first report and the ask; carry both costs and artifacts."""
    ask = (
        f"Your report is missing: {', '.join(missing)}. "
        "Send the full report again with each as a heading."
    )
    if ambiguous:
        ask = f"{ask} {_AMBIGUOUS_ASK}"
    report = first.result
    if len(report) > _PASTED_REPORT_LIMIT:
        report = (
            f"[the report was cut to its last {_PASTED_REPORT_LIMIT} characters]\n"
            f"{report[-_PASTED_REPORT_LIMIT:]}"
        )
    again = envelope.model_copy(update={"task": f"{envelope.task}\n\n{report}\n\n{ask}"})
    dispatched = await execute_with_retry(
        backend,
        again,
        options,
        max_retries=0,
        timeout_seconds=None,
        event_bus=bus,
    )
    # A backend's artifacts replace the envelope's, so the first dispatch's work
    # is carried forward, the first's entry winning on a shared name.
    return dispatched.envelope.model_copy(
        update={
            "cost_usd": first.cost_usd + dispatched.envelope.cost_usd,
            "artifacts": accumulate_artifacts([first, dispatched.envelope]),
        }
    )


async def check_hands_on(
    emit: Callable[[BonfireEvent], Awaitable[None]],
    backend: AgentBackend,
    bus: EventBus,
    spec: StageSpec,
    session_id: str,
    envelope: Envelope,
    options: DispatchOptions,
    first: Envelope,
) -> Envelope:
    """Check a card role's report against its card's sections; send back at most once.

    Only a card with ``hands_on.checked`` true is checked; otherwise one
    ``unchecked`` event is logged and the first result stands.

    Returns ``first`` when nothing is wrong. On a short report, dispatches once more
    outside ``max_iterations`` and returns that result carrying both costs; the second
    result is accepted whatever it says. A ``CardError`` in either check returns the
    report's envelope failed. A failed dispatch is returned unchanged, never checked.
    """
    if first.status == TaskStatus.FAILED:
        return first

    card_role = _card_role(spec.role)
    if card_role is None:
        return first

    async def note(verdict: str, missing: list[str], fault: str = "") -> None:
        await emit(
            HandsOnChecked(
                session_id=session_id,
                sequence=0,
                stage_name=spec.name,
                role=card_role,
                verdict=verdict,
                missing=missing,
                fault=fault,
            )
        )

    try:
        checked = await _first_check(note, card_role, first)
    except CardError as exc:
        return await _fault(note, first, exc)
    if checked is None:
        return first
    sections, missing = checked

    ambiguous = "verdict" in missing and verdict_problem(first.result) == "ambiguous"
    await note("block", _reason(missing, ambiguous))
    second = await _send_back(backend, bus, envelope, options, first, missing, ambiguous)
    if second.status == TaskStatus.FAILED:
        await note("failed", _reason(missing, ambiguous))
        return second
    try:
        still = missing_sections(second.result, sections)
    except CardError as exc:
        return await _fault(note, second, exc)
    await note("released" if still else "pass", _reason(still, ambiguous))
    return second
