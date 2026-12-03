"""RED: the packaged cards say only what is true.

A wall names where it holds, a rule no Bonfire test proves is words, the scout's
claims match its tools, and every rule speaks to the agent in the second person.
"""

from __future__ import annotations

import pytest

try:
    from bonfire.agent.cards import load_card, load_cards
except ImportError as _exc:  # pragma: no cover
    _IMPORT_ERROR: Exception | None = _exc
else:
    _IMPORT_ERROR = None


@pytest.fixture(autouse=True)
def _require_module() -> None:
    if _IMPORT_ERROR is not None:
        pytest.fail(f"bonfire.agent.cards not importable: {_IMPORT_ERROR}")


_ALL_ROLES = ("scout", "knight", "warrior", "prover", "sage", "wizard", "bard", "foreman")
_SUBJECTS = tuple(f"the {role}" for role in _ALL_ROLES)


def _rules(card):
    return tuple(card.must) + tuple(card.never)


def _walls(by: tuple[str, ...]):
    return [
        (card.role, rule)
        for card in load_cards().values()
        for rule in _rules(card)
        if rule.enforced == "wall" and rule.by in by
    ]


# ---------------------------------------------------------------------------
# A wall says where it holds
# ---------------------------------------------------------------------------


def test_tool_walls_hold_on_the_agent_tool_and_the_engine() -> None:
    walls = _walls(("tools",))
    assert walls, "no card carries a tools wall"
    for role, rule in walls:
        on = list(getattr(rule, "on", None) or ())
        assert on == ["agent_tool", "engine"], f"{role}: tools wall {rule.text!r} has on={on}"


# ---------------------------------------------------------------------------
# No path fence or hook wall on a card
# ---------------------------------------------------------------------------
# Bonfire's own read containment hook keeps reads inside the working folder. The
# path rule on a card is broader than that folder, so no Bonfire test proves it
# and the card keeps it as words. The same holds for the foreman's hook rules.

_PATH_RULE_ROLES = ("knight", "prover", "scout", "warrior", "wizard")


def test_no_card_carries_a_path_fence_or_hook_wall() -> None:
    assert _walls(("tools",)), "no card carries a tools wall; the wall population is empty"
    outside = _walls(("path_fence", "hook"))
    held = [f"{role}: {rule.text!r} by {rule.by}" for role, rule in outside]
    assert held == [], f"walls held outside Bonfire must be words rules: {held}"


def _path_rules(role: str):
    # The rules on reading outside the given folders are the card's never rules that
    # open with "Read": one on knight, scout and wizard; two on warrior and prover,
    # which hold Bash, one for the file tools and one for the shell.
    return [rule for rule in load_card(role).never if rule.text.startswith("Read")]


_PATH_RULE_COUNT = {"knight": 1, "scout": 1, "wizard": 1, "warrior": 2, "prover": 2}


@pytest.mark.parametrize("role", _PATH_RULE_ROLES)
def test_the_path_rule_exists_and_is_words(role: str) -> None:
    rules = _path_rules(role)
    texts = [r.text for r in rules]
    want = _PATH_RULE_COUNT[role]
    assert len(rules) == want, (
        f"{role}.md has {len(rules)} never rules opening with 'Read', wants {want}: {texts}"
    )
    shell = [r for r in rules if "through the shell" in r.text]
    want_shell = 1 if want == 2 else 0
    assert len(shell) == want_shell, (
        f"{role}.md has {len(shell)} path rules naming 'through the shell', "
        f"wants {want_shell}: {texts}"
    )
    for rule in rules:
        assert rule.enforced == "words", (
            f"{role}: {rule.text!r} is {rule.enforced!r}; no Bonfire test proves it, so 'words'"
        )
        assert "Bonfire" in rule.text, (
            f"{role}: {rule.text!r} does not say plainly that nothing in Bonfire stops it"
        )


def test_foreman_code_tree_rules_are_words() -> None:
    tree = [r for r in _rules(load_card("foreman")) if "code tree" in r.text.lower()]
    assert tree, "foreman.md has no rule naming a code tree"
    held = [f"{r.text!r} is {r.enforced!r}" for r in tree if r.enforced != "words"]
    assert held == [], f"foreman code tree rules must be words; no Bonfire test proves: {held}"
    tool = [r for r in tree if "file tools" in r.text]
    texts = [r.text for r in tree]
    assert tool, f"foreman.md has no code tree rule naming the file tools: {texts}"
    assert "Bonfire" in tool[0].text, (
        f"foreman: {tool[0].text!r} does not say plainly that nothing in Bonfire stops it"
    )
    shell = [r for r in tree if "through the shell" in r.text]
    assert len(shell) == 1, (
        f"foreman.md has {len(shell)} code tree rules naming 'through the shell', wants 1: {texts}"
    )
    assert shell[0].enforced == "words", f"foreman: {shell[0].text!r} is {shell[0].enforced!r}"


# ---------------------------------------------------------------------------
# The scout holds Write, and its card says so
# ---------------------------------------------------------------------------


def test_scout_tool_wall_names_the_edit_tool() -> None:
    walls = [r for r in _rules(load_card("scout")) if r.enforced == "wall" and r.by == "tools"]
    assert len(walls) == 1, f"scout.md has {len(walls)} tools walls"
    text = walls[0].text
    assert "Edit tool" in text, f"scout tools wall {text!r} does not name the Edit tool"
    assert "edit existing files" not in text.lower(), f"scout tools wall {text!r} overclaims"


def test_scout_role_text_does_not_claim_read_only_tools() -> None:
    body = load_card("scout").text.lower()
    for phrase in ("read-only tools", "read only tools"):
        assert phrase not in body, f"scout.md role text says {phrase!r}; the scout holds Write"


# ---------------------------------------------------------------------------
# Rules speak to the agent
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", _ALL_ROLES)
def test_no_rule_names_a_role_as_its_subject(role: str) -> None:
    for rule in _rules(load_card(role)):
        text = rule.text.lower()
        for subject in _SUBJECTS:
            assert not text.startswith(subject), f"{role}: {rule.text!r} opens with {subject!r}"
            assert f"{subject} holds" not in text, f"{role}: {rule.text!r} says {subject!r} holds"


def test_knight_has_no_rule_that_gave_no_opinion() -> None:
    for rule in _rules(load_card("knight")):
        assert "gave no opinion" not in rule.text, f"knight: {rule.text!r}"
