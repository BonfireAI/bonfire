"""RED: the eight packaged agent cards, and the tool walls they cite.

Contract: ``cards-1-20261202/contract-cards.md`` steps 1 and 2. The cards live
in ``src/bonfire/agent/cards/<role>.md`` and load through
``bonfire.agent.cards``. The six ``test_*_has_no_*`` walls at the bottom are
the tests the cards' ``enforced: wall`` rules name; they assert on
``DefaultToolPolicy`` directly and are green before the cards exist.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from bonfire.dispatch.tool_policy import DefaultToolPolicy

try:
    from bonfire.agent.cards import CardError, load_card, load_cards, render_prompt  # noqa: F401
except ImportError as _exc:  # pragma: no cover
    _IMPORT_ERROR: Exception | None = _exc
else:
    _IMPORT_ERROR = None


def _require_cards() -> None:
    if _IMPORT_ERROR is not None:
        pytest.fail(f"bonfire.agent.cards not importable: {_IMPORT_ERROR}")


_ALL_ROLES = ("scout", "knight", "warrior", "prover", "sage", "wizard", "bard", "foreman")
_DISPATCHED = ("scout", "knight", "warrior", "prover", "sage", "wizard", "bard")
_BY_VALUES = {"tools", "path_fence", "hook", "runner", "launcher", "sandbox"}

# tests/unit/test_agent_cards.py -> repository root is two parents above tests/.
_REPO_ROOT = Path(__file__).resolve().parents[2]


def _rules(card):
    return tuple(card.must) + tuple(card.never)


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


def test_load_cards_returns_exactly_the_eight_roles() -> None:
    _require_cards()
    cards = load_cards()
    assert sorted(cards) == sorted(_ALL_ROLES), f"load_cards() keys: {sorted(cards)}"


@pytest.mark.parametrize("role", _ALL_ROLES)
def test_card_role_equals_its_key(role: str) -> None:
    _require_cards()
    cards = load_cards()
    assert role in cards, f"no card for {role!r}"
    assert cards[role].role == role


@pytest.mark.parametrize("role", _ALL_ROLES)
def test_load_card_by_role_matches_load_cards(role: str) -> None:
    _require_cards()
    assert load_card(role) == load_cards()[role]


# ---------------------------------------------------------------------------
# Tools agree with the dispatch floor
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", _DISPATCHED)
def test_card_tools_equal_the_default_floor_in_order(role: str) -> None:
    _require_cards()
    card = load_card(role)
    expected = DefaultToolPolicy().tools_for(role)
    assert list(card.tools) == expected, (
        f"{role}.md tools {list(card.tools)} differ from DefaultToolPolicy {expected}"
    )


def test_foreman_tools_are_session() -> None:
    _require_cards()
    assert load_card("foreman").tools == "session"


# ---------------------------------------------------------------------------
# Rules: walls carry by and test, words carry neither
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", _ALL_ROLES)
def test_every_rule_is_wall_or_words(role: str) -> None:
    _require_cards()
    rules = _rules(load_card(role))
    assert rules, f"{role}.md has no must or never rules"
    for rule in rules:
        assert rule.enforced in ("wall", "words"), f"{role}: {rule.text!r} is {rule.enforced!r}"


@pytest.mark.parametrize("role", _ALL_ROLES)
def test_every_wall_rule_has_by_and_test(role: str) -> None:
    _require_cards()
    for rule in _rules(load_card(role)):
        if rule.enforced != "wall":
            continue
        assert rule.by in _BY_VALUES, f"{role}: wall {rule.text!r} has by={rule.by!r}"
        assert isinstance(rule.test, str) and rule.test, (
            f"{role}: wall {rule.text!r} has test={rule.test!r}"
        )


@pytest.mark.parametrize("role", _ALL_ROLES)
def test_every_words_rule_has_neither_by_nor_test(role: str) -> None:
    _require_cards()
    for rule in _rules(load_card(role)):
        if rule.enforced != "words":
            continue
        assert rule.by is None, f"{role}: words {rule.text!r} carries by={rule.by!r}"
        assert rule.test is None, f"{role}: words {rule.text!r} carries test={rule.test!r}"


def test_at_least_one_wall_names_a_bonfire_test() -> None:
    """Guards the next test against passing over an empty population."""
    _require_cards()
    named = [
        rule.test
        for card in load_cards().values()
        for rule in _rules(card)
        if rule.enforced == "wall" and rule.test.startswith("tests/")
    ]
    assert named, "no wall rule on any card names a tests/ test"


@pytest.mark.parametrize("role", _ALL_ROLES)
def test_every_bonfire_wall_test_exists(role: str) -> None:
    _require_cards()
    for rule in _rules(load_card(role)):
        if rule.enforced != "wall" or not rule.test.startswith("tests/"):
            continue
        assert "::" in rule.test, f"{role}: {rule.test!r} has no ::<name>"
        rel, name = rule.test.split("::", 1)
        path = _REPO_ROOT / rel
        assert path.is_file(), f"{role}: {rule.test!r} names missing file {path}"
        text = path.read_text(encoding="utf-8")
        assert re.search(rf"^\s*def {re.escape(name)}\(", text, re.M), (
            f"{role}: {path} defines no function {name!r}"
        )


# ---------------------------------------------------------------------------
# Census facts: nothing checks the hand on, nothing sets a clock
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", _ALL_ROLES)
def test_hands_on_is_not_checked(role: str) -> None:
    _require_cards()
    assert load_card(role).hands_on.checked is False


@pytest.mark.parametrize("role", _ALL_ROLES)
def test_limits_minutes_is_none(role: str) -> None:
    _require_cards()
    assert load_card(role).limits.minutes is None


@pytest.mark.parametrize("role", _ALL_ROLES)
def test_limits_are_words_on_every_card(role: str) -> None:
    _require_cards()
    enforced = load_card(role).limits.enforced
    assert enforced == "words", f"{role}.md limits.enforced is {enforced!r}, must be 'words'"


def test_foreman_tries_and_turns_are_not_set() -> None:
    _require_cards()
    limits = load_card("foreman").limits
    assert limits.tries is None, f"foreman.md tries is {limits.tries!r}; its text says unbounded"
    assert limits.turns is None, f"foreman.md turns is {limits.turns!r}; its text says unbounded"


# ---------------------------------------------------------------------------
# Workspace walls cite files that exist, when the workspace is beside Bonfire
# ---------------------------------------------------------------------------

_WORKSPACE = _REPO_ROOT.parent
_WORKSPACE_PREFIX = "workspace:"


def _workspace_tests() -> list[tuple[str, str]]:
    return [
        (card.role, rule.test.removeprefix(_WORKSPACE_PREFIX))
        for card in load_cards().values()
        for rule in _rules(card)
        if rule.enforced == "wall" and rule.test.startswith(_WORKSPACE_PREFIX)
    ]


def test_at_least_one_wall_names_a_workspace_test() -> None:
    """Guards the next test against passing over an empty population."""
    _require_cards()
    assert _workspace_tests(), "no wall rule on any card names a workspace: test"


def test_every_workspace_wall_test_exists() -> None:
    _require_cards()
    marker = _WORKSPACE / "projects" / "bin"
    if not marker.is_dir():
        pytest.skip(f"no workspace beside Bonfire: {marker} is not a folder")
    for role, rel in _workspace_tests():
        assert rel, f"{role}: a workspace: test names no path"
        path = _WORKSPACE / rel
        assert path.is_file(), f"{role}: workspace:{rel} names missing file {path}"


# ---------------------------------------------------------------------------
# The git fence is words, never a wall
# ---------------------------------------------------------------------------

_GIT_FENCE_MARKS = ("git merge", "force push", "force-push")


@pytest.mark.parametrize("role", ("warrior", "prover"))
def test_git_fence_is_words_not_wall(role: str) -> None:
    _require_cards()
    fence = [
        rule
        for rule in _rules(load_card(role))
        if any(mark in rule.text.lower() for mark in _GIT_FENCE_MARKS)
    ]
    assert fence, f"{role}.md has no rule mentioning git merge or force push"
    for rule in fence:
        assert rule.enforced == "words", (
            f"{role}: git fence {rule.text!r} is {rule.enforced!r}, must be 'words'"
        )


# ---------------------------------------------------------------------------
# Write paths: the optional ``writes`` key (contract-write-paths.md, "The card")
# ---------------------------------------------------------------------------

_TEST_GLOBS = (
    "**/tests/**",
    "**/test/**",
    "**/test_*.py",
    "**/*_test.py",
    "**/test-*.py",
    "**/conftest.py",
    "**/*.test.*",
    "**/*.spec.*",
)

_MINIMAL_HEADER = """\
role: scout
version: 1
purpose: A card for the loader tests.
model: sonnet
gets: [a brief]
must:
  - text: Report what ran.
    enforced: words
never:
  - text: Guess.
    enforced: words
tools: [Read]
limits:
  enforced: words
  tries: 1
  turns: 1
hands_on:
  sections: [findings]
  checked: false
"""


def _card_with(tmp_path: Path, writes: str = ""):
    """Load a minimal scout card from ``tmp_path``, with ``writes`` YAML appended."""
    (tmp_path / "scout.md").write_text(
        f"---\n{_MINIMAL_HEADER}{writes}---\n# Scout\n\nBody.\n", encoding="utf-8"
    )
    return load_card("scout", tmp_path)


def test_minimal_card_without_writes_loads(tmp_path: Path) -> None:
    """Guards the malformed cases below: the base card is valid on its own."""
    _require_cards()
    assert _card_with(tmp_path).role == "scout"


def test_writes_absent_gives_empty_only_and_never(tmp_path: Path) -> None:
    _require_cards()
    card = _card_with(tmp_path)
    assert hasattr(card, "writes"), "Card has no 'writes' field"
    assert card.writes.only == (), f"absent writes gave only={card.writes.only!r}"
    assert card.writes.never == (), f"absent writes gave never={card.writes.never!r}"


def test_writes_parses_only_and_never_as_tuples(tmp_path: Path) -> None:
    _require_cards()
    card = _card_with(
        tmp_path, 'writes:\n  only: ["**/tests/**", "**/conftest.py"]\n  never: ["src/**"]\n'
    )
    assert card.writes.only == ("**/tests/**", "**/conftest.py")
    assert card.writes.never == ("src/**",)


def test_writes_with_only_alone_gives_empty_never(tmp_path: Path) -> None:
    _require_cards()
    card = _card_with(tmp_path, 'writes:\n  only: ["**/tests/**"]\n')
    assert card.writes.only == ("**/tests/**",)
    assert card.writes.never == ()


def test_writes_with_never_alone_gives_empty_only(tmp_path: Path) -> None:
    _require_cards()
    card = _card_with(tmp_path, 'writes:\n  never: ["**/tests/**"]\n')
    assert card.writes.only == ()
    assert card.writes.never == ("**/tests/**",)


# Each malformed form must be refused for its own fault, so the message must
# quote the offending key: a refusal of ``writes`` as an unknown top key does
# not count.
@pytest.mark.parametrize(
    ("writes", "named"),
    [
        pytest.param('writes: ["**/tests/**"]\n', r"'writes'.*mapping", id="not-a-mapping"),
        pytest.param("writes: text\n", r"'writes'.*mapping", id="scalar-not-a-mapping"),
        pytest.param('writes:\n  always: ["a/**"]\n', r"'always'", id="unknown-key"),
        pytest.param('writes:\n  only: "**/tests/**"\n', r"'only'", id="only-not-a-list"),
        pytest.param('writes:\n  never: "**/tests/**"\n', r"'never'", id="never-not-a-list"),
        pytest.param('writes:\n  only: [""]\n', r"'only'", id="only-empty-glob"),
        pytest.param('writes:\n  never: [""]\n', r"'never'", id="never-empty-glob"),
        pytest.param("writes:\n  only: [3]\n", r"'only'", id="only-non-string-glob"),
        pytest.param("writes:\n  never: [null]\n", r"'never'", id="never-non-string-glob"),
    ],
)
def test_malformed_writes_raises_card_error_naming_the_key(
    tmp_path: Path, writes: str, named: str
) -> None:
    _require_cards()
    with pytest.raises(CardError) as caught:
        _card_with(tmp_path, writes)
    message = str(caught.value)
    assert "scout.md" in message, f"CardError does not name the file: {message!r}"
    assert re.search(named, message), f"CardError {message!r} does not match {named!r}"


def test_card_with_invalid_utf8_raises_card_error_naming_the_file(tmp_path: Path) -> None:
    _require_cards()
    good = f"---\n{_MINIMAL_HEADER}---\n# Scout\n\nBody.\n".encode()
    (tmp_path / "scout.md").write_bytes(good.replace(b"Body.", b"Body \xff\xfe."))
    with pytest.raises(CardError) as caught:
        load_card("scout", tmp_path)
    message = str(caught.value)
    assert "scout.md" in message, f"CardError does not name the file: {message!r}"


def test_knight_writes_only_the_test_globs() -> None:
    _require_cards()
    writes = load_card("knight").writes
    assert len(writes.only) == 8, f"knight.md writes.only has {len(writes.only)} globs, not 8"
    assert sorted(writes.only) == sorted(_TEST_GLOBS), f"knight.md writes.only {writes.only}"
    assert writes.never == (), f"knight.md carries writes.never {writes.never}"


def test_warrior_never_writes_the_test_globs() -> None:
    _require_cards()
    writes = load_card("warrior").writes
    assert len(writes.never) == 8, f"warrior.md writes.never has {len(writes.never)} globs, not 8"
    assert sorted(writes.never) == sorted(_TEST_GLOBS), f"warrior.md writes.never {writes.never}"
    assert writes.only == (), f"warrior.md carries writes.only {writes.only}"


@pytest.mark.parametrize("role", [r for r in _ALL_ROLES if r not in ("knight", "warrior")])
def test_no_other_card_carries_a_write_rule(role: str) -> None:
    _require_cards()
    writes = load_card(role).writes
    assert writes.only == () and writes.never == (), f"{role}.md carries writes {writes}"


@pytest.mark.parametrize(
    ("role", "prefix"),
    [("knight", "Edit the implementation"), ("warrior", "Edit a test file")]
    + [("scout", "Write anything beyond"), ("sage", "Change anything with Write")]
    + [("bard", "Write files other than the report")],
)
def test_write_path_rule_stays_words_until_the_hook_is_wired(role: str, prefix: str) -> None:
    _require_cards()
    found = [rule for rule in load_card(role).never if rule.text.startswith(prefix)]
    assert len(found) == 1, f"{role}.md has {len(found)} never rules starting {prefix!r}"
    assert found[0].enforced == "words", (
        f"{role}: {found[0].text!r} is {found[0].enforced!r}, must stay 'words' in this change"
    )


# ---------------------------------------------------------------------------
# Create only: scout, sage and bard create files, never change one (contract-create-only)
# ---------------------------------------------------------------------------

_CREATE_ONLY = ("scout", "sage", "bard")
_CO, _ONLY = "writes:\n  create_only: {}\n", 'writes:\n  only: ["**/tests/**"]\n'


@pytest.mark.parametrize(
    ("writes", "want"),
    [(_CO.format("true"), True), (_CO.format("false"), False), ("", False), (_ONLY, False)],
    ids=["true", "false", "no-writes", "writes-without-create-only"],
)
def test_writes_create_only_parses_and_defaults_false(
    tmp_path: Path, writes: str, want: bool
) -> None:
    _require_cards()
    try:
        got = getattr(_card_with(tmp_path, writes).writes, "create_only", "absent")
    except CardError as exc:
        pytest.fail(f"{writes!r} does not load: {exc}")
    assert got is want, f"{writes!r} gave writes.create_only {got!r}, want {want}"


# ``0`` and ``1`` are ints, not bools. A bare ``yes`` is left out: PyYAML reads it as true.
@pytest.mark.parametrize("value", ['"true"', "1", "0", "null", "[true]", "yes please"])
def test_non_boolean_create_only_is_refused_naming_the_key(tmp_path: Path, value: str) -> None:
    _require_cards()
    try:
        _card_with(tmp_path, _CO.format("true"))
    except CardError as exc:  # the key must be known, so the refusal below is for the value
        pytest.fail(f"writes.create_only: true does not load: {exc}")
    with pytest.raises(CardError) as caught:
        _card_with(tmp_path, _CO.format(value))
    message = str(caught.value)
    assert "scout.md" in message, f"CardError does not name the file: {message!r}"
    assert "'create_only'" in message, f"CardError does not quote 'create_only': {message!r}"


@pytest.mark.parametrize("role", _ALL_ROLES)
def test_only_scout_sage_and_bard_are_create_only(role: str) -> None:
    _require_cards()
    want = role in _CREATE_ONLY
    got = getattr(load_card(role).writes, "create_only", "absent")
    assert got is want, f"{role}.md writes.create_only is {got!r}, want {want}"


def test_the_sage_card_and_the_pending_ruling_agree() -> None:
    """The sage card is create only, and the engine still keeps the sage correction stage's
    Edit as a pending allowance. The card's wall is the Agent tool path, where the sage
    holds no Edit; the engine question waits on the owner's ruling. Neither overrides the
    other silently."""
    _require_cards()
    from bonfire.dispatch.card_ceiling import PENDING_RULING

    sage = load_card("sage")
    got = getattr(sage.writes, "create_only", "absent")
    assert got is True, f"sage.md writes.create_only is {got!r}, want True"
    assert "Edit" not in sage.tools, f"sage.md tools {sage.tools} hold Edit"
    assert ("sage", "Edit") in PENDING_RULING, (
        "PENDING_RULING lost ('sage', 'Edit'); that waits on the owner's ruling, not on this card"
    )


# ---------------------------------------------------------------------------
# The walls the cards cite. They assert on the floor itself.
# ---------------------------------------------------------------------------


def test_knight_has_no_bash() -> None:
    assert "Bash" not in DefaultToolPolicy().tools_for("knight")


def test_prover_has_no_write_or_edit() -> None:
    tools = DefaultToolPolicy().tools_for("prover")
    assert "Write" not in tools
    assert "Edit" not in tools


def test_wizard_has_no_write_edit_or_bash() -> None:
    tools = DefaultToolPolicy().tools_for("wizard")
    assert "Write" not in tools
    assert "Edit" not in tools
    assert "Bash" not in tools


def test_scout_has_no_edit_or_bash() -> None:
    tools = DefaultToolPolicy().tools_for("scout")
    assert "Edit" not in tools
    assert "Bash" not in tools


def test_sage_has_no_edit_or_bash() -> None:
    tools = DefaultToolPolicy().tools_for("sage")
    assert "Edit" not in tools
    assert "Bash" not in tools


def test_bard_has_no_bash() -> None:
    assert "Bash" not in DefaultToolPolicy().tools_for("bard")
