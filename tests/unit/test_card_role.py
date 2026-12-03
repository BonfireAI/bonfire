# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""The one role to card rule lives with the cards: ``bonfire.agent.cards.card_role``.

Locks amendment 4 item 1: dispatch and the plan loader read a stage's role
through the same function, so the card a plan is checked against is the card
dispatch applies.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest

from bonfire.dispatch import card_ceiling


def _cards_rule() -> Callable[[object], str | None]:
    from bonfire.agent import cards

    rule = getattr(cards, "card_role", None)
    assert rule is not None, "bonfire.agent.cards.card_role is missing"
    return rule


@pytest.mark.parametrize("role", ["Knight", " knight", "tester", "reviewer", "linter", "", None])
def test_cards_rule_agrees_with_dispatch(role: object) -> None:
    assert _cards_rule()(role) == card_ceiling._card_role(role)


def test_dispatch_names_the_cards_rule_itself() -> None:
    rule = _cards_rule()
    assert card_ceiling._card_role is rule
    assert getattr(card_ceiling, "card_role", None) is rule
