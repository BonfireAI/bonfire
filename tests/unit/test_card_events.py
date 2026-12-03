"""Tests for the card events, CardCeilingApplied and HandsOnChecked, and the correction
stage's CorrectionPathsChecked.

They live in bonfire.models.card_events, on the base in bonfire.models.event_base,
and bonfire.models.events re-exports them so the old import path keeps working.
"""

from __future__ import annotations

import pytest

from bonfire.models.card_events import CorrectionPathsChecked
from bonfire.models.events import EVENT_REGISTRY, CardCeilingApplied, HandsOnChecked

# test_events.py builds every registry class from these, so they are the one copy.
CARD_EVENT_KWARGS: dict[type, dict] = {
    CardCeilingApplied: {
        "role": "knight",
        "card_tools": ["Read"],
        "asked": ["Bash", "Read"],
        "granted": ["Read"],
        "dropped": ["Bash"],
        "fault": "",
    },
    HandsOnChecked: {
        "stage_name": "s",
        "role": "knight",
        "verdict": "pass",
        "missing": [],
        "fault": "",
    },
    CorrectionPathsChecked: {
        "stage_name": "s",
        "verdict": "handed_on",
        "handed_on": ["tests/test_x.py"],
        "stray": [],
    },
}


class TestCardEventRegistry:
    def test_registry_maps_card_ceiling_to_its_class(self):
        cls = EVENT_REGISTRY.get("card.ceiling")
        assert cls is not None, "EVENT_REGISTRY has no 'card.ceiling' entry"
        assert cls.__name__ == "CardCeilingApplied"

    def test_registry_maps_card_hands_on_to_its_class(self):
        cls = EVENT_REGISTRY.get("card.hands_on")
        assert cls is not None, "EVENT_REGISTRY has no 'card.hands_on' entry"
        assert cls.__name__ == "HandsOnChecked"

    def test_registry_maps_correction_paths_to_its_class(self):
        cls = EVENT_REGISTRY.get("correction.paths")
        assert cls is not None, "EVENT_REGISTRY has no 'correction.paths' entry"
        assert cls.__name__ == "CorrectionPathsChecked"


def test_card_events_and_base_stay_importable_from_events():
    try:
        from bonfire.models import card_events, event_base
    except ImportError as exc:
        pytest.fail(
            "bonfire.models.card_events and bonfire.models.event_base must exist, "
            f"holding the card events and BonfireEvent: {exc}"
        )
    from bonfire.models import events

    for name, home in (
        ("CardCeilingApplied", card_events),
        ("HandsOnChecked", card_events),
        ("BonfireEvent", event_base),
    ):
        assert getattr(events, name, None) is getattr(home, name, object()), (
            f"bonfire.models.events.{name} is not the object defined in {home.__name__}"
        )
