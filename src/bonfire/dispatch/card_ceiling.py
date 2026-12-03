# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""A backend wrapper that holds every dispatch to its role's card.

Every dispatch, whether the engine's, a handler's or the sage correction stage's, ends at
``AgentBackend.execute``, so the card ceiling is applied here, once, and nowhere else.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from bonfire.agent.cards import ROLES, CardError, load_card
from bonfire.dispatch.tool_policy import _GENERIC_TO_GAMIFIED
from bonfire.models.envelope import ErrorDetail
from bonfire.models.events import CardCeilingApplied

if TYPE_CHECKING:
    from bonfire.events.bus import EventBus
    from bonfire.models.envelope import Envelope
    from bonfire.protocols import AgentBackend, DispatchOptions

__all__ = ["PENDING_RULING", "CardCeilingBackend", "load_card", "wrap_backend"]

# (card role, tool) -> the reason the tool is kept past the card until a decision lands.
PENDING_RULING: dict[tuple[str, str], str] = {
    ("sage", "Edit"): (
        "the sage correction stage edits what it judges; "
        "kept pending a decision on whether a judge may edit"
    ),
}


def _card_role(role: str) -> str | None:
    """The card a stage role reads from (generic names normalized), or ``None``."""
    normalized = role.strip().lower() if isinstance(role, str) else ""
    card_role = normalized if normalized in ROLES else _GENERIC_TO_GAMIFIED.get(normalized)
    return card_role if card_role in ROLES else None


card_role = _card_role


class CardCeilingBackend:
    """Wraps an ``AgentBackend``; any attribute it lacks is the inner backend's."""

    def __init__(self, inner: AgentBackend, *, bus: EventBus | None = None) -> None:
        self.inner = inner
        self._bus = bus

    async def health_check(self) -> bool:
        # Explicit, so the wrapper satisfies the ``AgentBackend`` protocol check.
        return await self.inner.health_check()

    async def execute(self, envelope: Envelope, *, options: DispatchOptions) -> Envelope:
        """Cap ``options.tools`` at the card of ``options.role``, report it, then dispatch.

        A card that cannot load returns a failed envelope and the inner backend is never
        called. Any other fault in the ceiling dispatches the options as asked and is
        recorded on the event.
        """
        card_role = _card_role(options.role)
        if card_role is None:
            return await self.inner.execute(envelope, options=options)

        asked = list(options.tools)
        card_tools: list[str] = []
        granted = asked
        pending: dict[str, str] = {}
        fault = ""
        try:
            card = load_card(card_role)
            if card.tools == "session":
                card_tools = ["session"]
            else:
                card_tools = list(card.tools)
                pending = {
                    tool: PENDING_RULING[(card_role, tool)]
                    for tool in asked
                    if tool not in card_tools and (card_role, tool) in PENDING_RULING
                }
                granted = [tool for tool in asked if tool in card_tools or tool in pending]
        except CardError as exc:
            return envelope.with_error(
                ErrorDetail(
                    error_type="config",
                    message=(
                        f"{exc}: the card for role {options.role!r} is broken; "
                        "repair or restore that card file before running this stage"
                    ),
                )
            )
        except Exception as exc:  # noqa: BLE001 - the ceiling's own bug never blocks dispatch
            fault = f"{type(exc).__name__}: {exc}"
            granted = asked
            pending = {}

        if self._bus is not None:
            await self._bus.emit(
                CardCeilingApplied(
                    session_id=envelope.envelope_id,
                    sequence=0,
                    role=card_role,
                    card_tools=card_tools,
                    asked=asked,
                    granted=list(granted),
                    dropped=[tool for tool in asked if tool not in granted],
                    fault=fault,
                    pending=pending,
                )
            )
        capped = options if granted == asked else options.model_copy(update={"tools": granted})
        return await self.inner.execute(envelope, options=capped)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)


def wrap_backend(backend: AgentBackend, *, bus: EventBus | None = None) -> CardCeilingBackend:
    """The one way to wrap; a backend already wrapped is returned unchanged."""
    if isinstance(backend, CardCeilingBackend):
        return backend
    return CardCeilingBackend(backend, bus=bus)
