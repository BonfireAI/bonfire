"""RED: ``render_prompt`` turns a card into the role's prompt text.

Six headings in a fixed order, one line per rule tagged ``(wall: <by>)`` or
``(words)``, then the card's role text. Each limit line carries the limits'
tag, and a null limit reads ``not set``.
"""

from __future__ import annotations

import dataclasses
import re
from importlib import resources

import pytest

try:
    from bonfire.agent.cards import load_card, render_prompt
except ImportError as _exc:  # pragma: no cover
    _IMPORT_ERROR: Exception | None = _exc
else:
    _IMPORT_ERROR = None


@pytest.fixture(autouse=True)
def _require_module() -> None:
    if _IMPORT_ERROR is not None:
        pytest.fail(f"bonfire.agent.cards not importable: {_IMPORT_ERROR}")


_HEADINGS = (
    "What you get",
    "What you must do",
    "What you must never do",
    "Your tools",
    "Your limits",
    "What you hand on",
)


@pytest.fixture
def card():
    return load_card("knight")


@pytest.fixture
def rendered(card) -> str:
    return render_prompt(card)


def _rules(card):
    return tuple(card.must) + tuple(card.never)


def _heading_offsets(text: str) -> list[int]:
    offsets = []
    for heading in _HEADINGS:
        match = re.search(rf"^#*\s*{re.escape(heading)}\s*$", text, re.M)
        assert match, f"heading {heading!r} is not a line of its own in the prompt"
        offsets.append(match.start())
    return offsets


def _role_text() -> str:
    """The knight card's Markdown after its closing ``---``, read from the package file."""
    raw = resources.files("bonfire.agent.cards").joinpath("knight.md").read_text(encoding="utf-8")
    _, _, rest = raw.partition("---\n")
    _, _, body = rest.partition("\n---\n")
    return body.strip()


def test_render_returns_a_string(rendered) -> None:
    assert isinstance(rendered, str) and rendered


def test_six_headings_in_order(rendered: str) -> None:
    offsets = _heading_offsets(rendered)
    # One offset per heading, so the lengths are equal by construction.
    order = dict(zip(_HEADINGS, offsets, strict=True))
    assert offsets == sorted(offsets), f"headings out of order: {order}"


def test_knight_card_has_both_kinds_of_rule(card) -> None:
    """Guards the tag tests against an empty population."""
    kinds = {rule.enforced for rule in _rules(card)}
    assert kinds == {"wall", "words"}, f"knight card rule kinds: {kinds}"


def test_each_rule_text_appears_exactly_once(card, rendered: str) -> None:
    for rule in _rules(card):
        count = rendered.count(rule.text)
        assert count == 1, f"{rule.text!r} appears {count} times"


def test_rule_lines_carry_their_tag(card, rendered: str) -> None:
    lines = rendered.splitlines()
    for rule in _rules(card):
        found = [line for line in lines if rule.text in line]
        assert len(found) == 1, f"{rule.text!r} is on {len(found)} lines"
        tag = f"(wall: {rule.by})" if rule.enforced == "wall" else "(words)"
        assert found[0].rstrip().endswith(tag), f"{found[0]!r} does not end with {tag!r}"


def test_must_rules_sit_under_must_and_never_under_never(card, rendered: str) -> None:
    offsets = dict(zip(_HEADINGS, _heading_offsets(rendered), strict=True))
    must_start, never_start = offsets["What you must do"], offsets["What you must never do"]
    tools_start = offsets["Your tools"]
    for rule in card.must:
        assert must_start < rendered.index(rule.text) < never_start, f"{rule.text!r} misplaced"
    for rule in card.never:
        assert never_start < rendered.index(rule.text) < tools_start, f"{rule.text!r} misplaced"


def _limit_lines(text: str) -> list[str]:
    start = text.index("Your limits")
    end = text.index("What you hand on")
    return [line for line in text[start:end].splitlines() if line.startswith("- ")]


def _limit_line(text: str, key: str) -> str:
    found = [line for line in _limit_lines(text) if line.startswith(f"- {key}: ")]
    assert len(found) == 1, f"limit {key!r} is on {len(found)} lines: {_limit_lines(text)}"
    return found[0].rstrip()


def test_knight_turns_line_carries_the_words_tag(rendered: str) -> None:
    line = _limit_line(rendered, "turns")
    assert line.startswith("- turns: 20 (words"), f"{line!r} does not start '- turns: 20 (words'"
    assert line.endswith(")"), f"{line!r} does not close its tag"


@pytest.mark.parametrize("key", ["tries", "turns", "minutes"])
def test_every_limit_line_carries_the_cards_tag(card, rendered: str, key: str) -> None:
    line = _limit_line(rendered, key)
    tag = f"({card.limits.enforced}"
    assert tag in line and line.endswith(")"), f"{line!r} carries no {tag}...) tag"


@pytest.mark.parametrize("key", ["tries", "turns"])
def test_a_null_limit_renders_as_not_set(card, key: str) -> None:
    nulled = dataclasses.replace(card, limits=dataclasses.replace(card.limits, **{key: None}))
    line = _limit_line(render_prompt(nulled), key)
    assert line.startswith(f"- {key}: not set ("), f"{line!r} does not say 'not set' with a tag"


def test_foreman_tries_and_turns_render_as_not_set() -> None:
    text = render_prompt(load_card("foreman"))
    for key in ("tries", "turns"):
        line = _limit_line(text, key)
        assert line.startswith(f"- {key}: not set (words"), f"foreman: {line!r}"


def test_role_text_follows_the_headings(rendered: str) -> None:
    role_text = _role_text()
    assert role_text, "knight.md has no role text"
    assert role_text in rendered, "the card's role text is not in the prompt"
    last_heading = max(_heading_offsets(rendered))
    assert rendered.index(role_text) > last_heading, "role text appears before the last heading"
