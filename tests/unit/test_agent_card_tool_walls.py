# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""RED: a card's tools wall holds at the ceiling the agent actually runs under.

Each wall is proven on what ``CardCeilingBackend.execute`` hands the inner backend when
the dispatch asks for every tool known, under the card role and under a generic role
that maps to it. ``PENDING_RULING`` is part of what the ceiling grants, so a tool it
keeps past a card cannot be claimed as a wall; the sage's Edit is kept by words until
its removal lands.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

from bonfire.agent.cards import load_card, load_cards
from bonfire.dispatch.card_ceiling import PENDING_RULING, CardCeilingBackend
from bonfire.dispatch.tool_policy import DefaultToolPolicy
from bonfire.models.envelope import Envelope
from bonfire.protocols import DispatchOptions

_THIS_FILE = "tests/unit/test_agent_card_tool_walls.py"

# Each card role with a tools wall, and the generic roles that must reach the same card.
_ALIASES = {
    "knight": ("tester",),
    "prover": ("verifier",),
    "wizard": ("reviewer",),
    "scout": ("researcher",),
    "sage": ("synthesizer",),
    "bard": ("publisher",),
}

_EDIT = re.compile(r"\bEdit\b")


def _universe() -> list[str]:
    """Every tool the floor, the cards or the pending allowances name, the basics first."""
    tools = ["Read", "Write", "Edit", "Bash", "Grep", "Glob"]
    known: list[str] = []
    for floor in DefaultToolPolicy._FLOOR.values():
        known.extend(floor)
    for card in load_cards().values():
        if card.tools != "session":
            known.extend(card.tools)
    known.extend(tool for _, tool in PENDING_RULING)
    for tool in known:
        if tool not in tools:
            tools.append(tool)
    return tools


class _Capture:
    """The inner backend: keeps the options that reached it."""

    def __init__(self) -> None:
        self.calls: list[Any] = []

    async def execute(self, envelope: Envelope, *, options: Any) -> Envelope:
        self.calls.append(options)
        return envelope.with_result("done", cost_usd=0.0)

    async def health_check(self) -> bool:
        return True


def _granted(asked_as: str) -> list[str]:
    """The tools the inner backend got when a dispatch under ``asked_as`` asked for all."""
    inner = _Capture()
    options = DispatchOptions(tools=_universe(), role=asked_as)
    asyncio.run(CardCeilingBackend(inner).execute(Envelope(task="t"), options=options))
    assert len(inner.calls) == 1, (
        f"the ceiling called the inner backend {len(inner.calls)} times for role {asked_as!r}"
    )
    return list(inner.calls[0].tools)


def _assert_absent(role: str, *absent: str) -> None:
    for asked_as in (role, *_ALIASES[role]):
        tools = _granted(asked_as)
        for tool in absent:
            assert tool not in tools, (
                f"{tool} reached the inner backend for role {asked_as!r} (card {role}.md): "
                f"granted {tools}"
            )


# ---------------------------------------------------------------------------
# The walls, at the ceiling. Plain functions: the wall citation check in
# test_agent_cards.py finds a cited test by a line starting with ``def``.
# ---------------------------------------------------------------------------


def test_knight_has_no_bash() -> None:
    _assert_absent("knight", "Bash")


def test_prover_has_no_write_or_edit() -> None:
    _assert_absent("prover", "Write", "Edit")


def test_wizard_has_no_write_edit_or_bash() -> None:
    _assert_absent("wizard", "Write", "Edit", "Bash")


def test_scout_has_no_edit_or_bash() -> None:
    _assert_absent("scout", "Edit", "Bash")


def test_sage_has_no_bash() -> None:
    _assert_absent("sage", "Bash")


def test_bard_has_no_bash() -> None:
    _assert_absent("bard", "Bash")


# ---------------------------------------------------------------------------
# What the cards claim
# ---------------------------------------------------------------------------


def test_sage_edit_is_kept_by_words_until_its_removal_lands() -> None:
    sage = load_card("sage")
    rules = (*sage.must, *sage.never)
    walls = [r.text for r in rules if r.enforced == "wall" and _EDIT.search(r.text)]
    assert walls == [], (
        f"sage.md claims a wall that names Edit, but the ceiling still grants the sage Edit "
        f"through PENDING_RULING: {walls}"
    )
    words = [r.text for r in sage.never if r.enforced == "words" and _EDIT.search(r.text)]
    assert words, "sage.md has no never rule enforced by words that names Edit"


def test_every_tools_wall_cites_a_test_in_this_file() -> None:
    cited: list[tuple[str, str | None]] = []
    for role, card in load_cards().items():
        for rule in (*card.must, *card.never):
            if rule.enforced == "wall" and rule.by == "tools":
                cited.append((role, rule.test))
    assert cited, "no card carries a tools wall; this check would pass on nothing"
    for role, test in cited:
        path, _, name = (test or "").partition("::")
        assert path == _THIS_FILE, (
            f"{role}.md tools wall cites {test!r}, not a test in {_THIS_FILE}"
        )
        assert name.startswith("test_") and callable(globals().get(name)), (
            f"{role}.md tools wall cites {test!r}, and {_THIS_FILE} has no test {name!r}"
        )
