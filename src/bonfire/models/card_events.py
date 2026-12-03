# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""The card events, CardCeilingApplied and HandsOnChecked."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from bonfire.models.event_base import BonfireEvent


class CardCeilingApplied(BonfireEvent):
    """Emitted on every dispatch of a card role: what the policy asked, what the card allowed.

    ``dropped`` is ``asked`` minus ``granted``. ``fault`` is empty unless the ceiling
    itself failed, in which case the policy's tools were dispatched unchanged.
    """

    event_type: Literal["card.ceiling"] = "card.ceiling"
    role: str
    card_tools: list[str]
    asked: list[str]
    granted: list[str]
    dropped: list[str]
    fault: str = ""
    pending: dict[str, str] = Field(default_factory=dict)


class HandsOnChecked(BonfireEvent):
    """Emitted when a card role's report is checked against its card's sections.

    ``verdict`` is ``pass``, ``block`` (sent back once), ``released`` (second report
    accepted still short), ``fault`` (the card could not load or parse during the
    check; the stage failed), ``failed`` (the send back's dispatch failed) or ``unchecked``
    (the card's ``hands_on.checked`` is false; nothing was checked).
    """

    event_type: Literal["card.hands_on"] = "card.hands_on"
    stage_name: str
    role: str
    verdict: str
    missing: list[str]
    fault: str = ""
