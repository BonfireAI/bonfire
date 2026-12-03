# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""The one check of a stage against its role's card ceilings on tries and send backs.

The plan loader and the engine both call it. It catches nothing: a ``CardError`` and
every other fault reading the card rise to the caller.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from bonfire.agent import cards

if TYPE_CHECKING:
    from bonfire.models.plan import StageSpec


def stage_ceiling_breach(stage: StageSpec) -> str | None:
    """The words of the first ceiling ``stage`` breaches, else ``None``.

    A role with no card passes.
    """
    role = cards.card_role(stage.role)
    if role is None:
        return None
    limits = cards.load_card(role).limits
    for field, asked, allowed in (
        ("max_iterations", stage.max_iterations, limits.tries),
        ("max_bounces", stage.max_bounces, limits.bounces),
    ):
        if allowed is not None and asked > allowed:
            return (
                f"stage '{stage.name}' asks for {field} {asked}, "
                f"above the {role} card's limit of {allowed}"
            )
    return None
