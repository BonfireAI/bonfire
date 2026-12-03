"""Unit-suite fixtures.

``BONFIRE_TEST_CARDS_CHECKED=1`` runs the suite as it will run the day the shipped
cards say ``hands_on.checked: true``, so that flip can be proved harmless first.
"""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path

import pytest

from bonfire.agent.cards import Card, load_card

# Read at import: ``tests/conftest.py`` scrubs every ``BONFIRE_*`` variable before an
# engine test's body runs, so a fixture reading the environment would never see it.
CARDS_CHECKED = os.environ.get("BONFIRE_TEST_CARDS_CHECKED") == "1"


def load_card_checked(role: str, folder: Path | None = None) -> Card:
    """The shipped card, with ``hands_on.checked`` set to true."""
    card = load_card(role, folder)
    return dataclasses.replace(card, hands_on=dataclasses.replace(card.hands_on, checked=True))


@pytest.fixture(autouse=True)
def _cards_checked_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    if CARDS_CHECKED:
        monkeypatch.setattr("bonfire.engine.pipeline.load_card", load_card_checked)
