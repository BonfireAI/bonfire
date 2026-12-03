"""RED: the packaged cards say only what is true.

Contract: ``cards-1-20261202/contract-cards.md``, the 17:1x amendment items 2,
3, 4 and 6: a wall names where it holds, a shell route is words, the scout's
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
# Item 2: a wall says where it holds
# ---------------------------------------------------------------------------


def test_tool_walls_hold_on_the_agent_tool_and_the_engine() -> None:
    walls = _walls(("tools",))
    assert walls, "no card carries a tools wall"
    for role, rule in walls:
        on = list(getattr(rule, "on", None) or ())
        assert on == ["agent_tool", "engine"], f"{role}: tools wall {rule.text!r} has on={on}"


def test_fence_and_hook_walls_hold_on_the_agent_tool_only() -> None:
    walls = _walls(("path_fence", "hook"))
    assert walls, "no card carries a path_fence or hook wall"
    for role, rule in walls:
        on = list(getattr(rule, "on", None) or ())
        assert on == ["agent_tool"], f"{role}: {rule.by} wall {rule.text!r} has on={on}"


# ---------------------------------------------------------------------------
# Item 3: a shell route is words, the file tool route a wall
# ---------------------------------------------------------------------------


def test_no_fence_or_hook_wall_mentions_the_shell() -> None:
    for role, rule in _walls(("path_fence", "hook")):
        assert "shell" not in rule.text.lower(), (
            f"{role}: {rule.by} wall {rule.text!r} claims the shell route; it is words"
        )


@pytest.mark.parametrize("role", ("warrior", "prover"))
def test_path_fence_is_split_into_a_file_tool_wall_and_a_shell_words_rule(role: str) -> None:
    path_rules = [
        rule
        for rule in _rules(load_card(role))
        if rule.by == "path_fence" or "path fence" in rule.text.lower()
    ]
    assert len(path_rules) == 2, (
        f"{role}.md has {len(path_rules)} path fence rules, wants a wall and a words rule: "
        f"{[r.text for r in path_rules]}"
    )
    walls = [r for r in path_rules if r.enforced == "wall"]
    words = [r for r in path_rules if r.enforced == "words"]
    assert len(walls) == 1 and len(words) == 1, f"{role}: path fence rules {path_rules}"
    wall, word = walls[0], words[0]
    assert wall.by == "path_fence", f"{role}: path fence wall is by {wall.by!r}"
    for tool in ("Read", "Grep", "Glob"):
        assert tool in wall.text, f"{role}: path fence wall {wall.text!r} does not name {tool}"
    assert "shell" in word.text.lower(), f"{role}: path fence words {word.text!r} name no shell"


def test_foreman_code_tree_is_a_file_tool_wall_and_a_shell_words_rule() -> None:
    tree = [r for r in _rules(load_card("foreman")) if "code tree" in r.text.lower()]
    walls = [r for r in tree if r.enforced == "wall"]
    words = [r for r in tree if r.enforced == "words"]
    assert len(walls) == 1 and len(words) == 1, (
        f"foreman.md code tree rules, wants one wall and one words: {[r.text for r in tree]}"
    )
    assert walls[0].by == "hook", f"foreman: code tree wall is by {walls[0].by!r}"
    assert "file tools" in walls[0].text, f"foreman: wall {walls[0].text!r} names no file tools"
    assert "shell" in words[0].text.lower(), f"foreman: words {words[0].text!r} name no shell"


# ---------------------------------------------------------------------------
# Item 4: the scout holds Write, and its card says so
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
# Item 6: rules speak to the agent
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
