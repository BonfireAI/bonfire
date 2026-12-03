"""RED: the card loader refuses every malformed card the contract lists.

The cases cover the card schema: limits tagged, ``on`` on a wall, and a wall's
test written as a Bonfire test id. Each case writes one
card into ``tmp_path`` and loads it with ``load_card(role, folder=tmp_path)``;
the ``CardError`` message must name the file and the offending key.
"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

try:
    from bonfire.agent.cards import CardError, load_card
except ImportError as _exc:  # pragma: no cover
    _IMPORT_ERROR: Exception | None = _exc
    CardError = Exception  # type: ignore[assignment,misc]
else:
    _IMPORT_ERROR = None


@pytest.fixture(autouse=True)
def _require_module() -> None:
    if _IMPORT_ERROR is not None:
        pytest.fail(f"bonfire.agent.cards not importable: {_IMPORT_ERROR}")


_GOOD = {
    "role": "knight",
    "version": 1,
    "purpose": "Writes the failing tests.",
    "model": "opus",
    "gets": ["the scout's report"],
    "must": [{"text": "A red fails for exactly one reason.", "enforced": "words"}],
    "never": [
        {
            "text": "Run what it writes.",
            "enforced": "wall",
            "by": "tools",
            "test": "tests/unit/test_agent_cards.py::test_knight_has_no_bash",
            "on": ["agent_tool", "engine"],
        }
    ],
    "tools": ["Read", "Write", "Edit", "Grep", "Glob"],
    "limits": {"enforced": "words", "tries": 1, "turns": 20, "minutes": None, "bounces": 1},
    "hands_on": {"sections": ["contract", "tests_added", "next"], "checked": False},
}

_BODY = "# Knight\n\nYou write the contract.\n"


def _good() -> dict:
    return copy.deepcopy(_GOOD)


def _write(folder: Path, header: object, body: str = _BODY, name: str = "knight") -> None:
    text = "---\n" + yaml.safe_dump(header, sort_keys=False) + "---\n" + body
    (folder / f"{name}.md").write_text(text, encoding="utf-8")


def _refused(folder: Path, key: str, role: str = "knight") -> None:
    with pytest.raises(CardError) as excinfo:
        load_card(role, folder=folder)
    message = str(excinfo.value)
    assert f"{role}.md" in message, f"CardError does not name the file: {message!r}"
    assert key in message, f"CardError does not name {key!r}: {message!r}"


# ---------------------------------------------------------------------------
# The good card
# ---------------------------------------------------------------------------


def test_good_minimal_card_loads(tmp_path: Path) -> None:
    _write(tmp_path, _good())
    card = load_card("knight", folder=tmp_path)
    assert card.role == "knight"
    assert card.model == "opus"
    assert list(card.tools) == ["Read", "Write", "Edit", "Grep", "Glob"]
    assert card.must[0].text == "A red fails for exactly one reason."
    assert card.must[0].enforced == "words"
    assert card.never[0].by == "tools"
    assert card.limits.tries == 1
    assert card.limits.minutes is None
    assert card.hands_on.checked is False


def test_card_is_frozen(tmp_path: Path) -> None:
    _write(tmp_path, _good())
    card = load_card("knight", folder=tmp_path)
    with pytest.raises(AttributeError):
        card.role = "warrior"  # type: ignore[misc]
    with pytest.raises(AttributeError):
        card.must[0].text = "changed"  # type: ignore[misc]


def test_rules_are_tuples(tmp_path: Path) -> None:
    _write(tmp_path, _good())
    card = load_card("knight", folder=tmp_path)
    assert isinstance(card.must, tuple)
    assert isinstance(card.never, tuple)


def test_minutes_may_be_absent(tmp_path: Path) -> None:
    header = _good()
    del header["limits"]["minutes"]
    _write(tmp_path, header)
    assert load_card("knight", folder=tmp_path).limits.minutes is None


def test_minutes_may_be_an_integer(tmp_path: Path) -> None:
    header = _good()
    header["limits"]["minutes"] = 30
    _write(tmp_path, header)
    assert load_card("knight", folder=tmp_path).limits.minutes == 30


# ---------------------------------------------------------------------------
# Keys: missing, unknown, role against file name
# ---------------------------------------------------------------------------

_REQUIRED = (
    "role",
    "version",
    "purpose",
    "model",
    "gets",
    "must",
    "never",
    "tools",
    "limits",
    "hands_on",
)


@pytest.mark.parametrize("key", _REQUIRED)
def test_missing_top_level_key_is_refused(tmp_path: Path, key: str) -> None:
    header = _good()
    del header[key]
    _write(tmp_path, header)
    _refused(tmp_path, key)


def test_unknown_key_is_refused(tmp_path: Path) -> None:
    header = _good()
    header["colour"] = "red"
    _write(tmp_path, header)
    _refused(tmp_path, "colour")


def test_role_not_equal_to_file_name_is_refused(tmp_path: Path) -> None:
    header = _good()
    header["role"] = "warrior"
    _write(tmp_path, header)
    _refused(tmp_path, "role")


def test_missing_limits_tries_is_refused(tmp_path: Path) -> None:
    header = _good()
    del header["limits"]["tries"]
    _write(tmp_path, header)
    _refused(tmp_path, "tries")


_SHIPPED = ("scout", "knight", "warrior", "prover", "sage", "wizard", "bard", "foreman")


@pytest.mark.parametrize("role", _SHIPPED)
def test_every_shipped_card_carries_bounces(role: str) -> None:
    bounces = getattr(load_card(role).limits, "bounces", None)
    assert isinstance(bounces, int) and bounces >= 0, f"{role}.md limits.bounces is {bounces!r}"


def test_missing_limits_bounces_is_refused(tmp_path: Path) -> None:
    header = _good()
    del header["limits"]["bounces"]
    _write(tmp_path, header)
    _refused(tmp_path, "bounces")


def test_negative_limits_bounces_is_refused(tmp_path: Path) -> None:
    header = _good()
    header["limits"]["bounces"] = -1
    _write(tmp_path, header)
    _refused(tmp_path, "bounces")


def test_zero_limits_bounces_loads(tmp_path: Path) -> None:
    header = _good()
    header["limits"]["bounces"] = 0
    _write(tmp_path, header)
    assert load_card("knight", folder=tmp_path).limits.bounces == 0


def test_missing_hands_on_sections_is_refused(tmp_path: Path) -> None:
    header = _good()
    del header["hands_on"]["sections"]
    _write(tmp_path, header)
    _refused(tmp_path, "sections")


def test_rule_missing_enforced_is_refused(tmp_path: Path) -> None:
    header = _good()
    del header["must"][0]["enforced"]
    _write(tmp_path, header)
    _refused(tmp_path, "enforced")


# ---------------------------------------------------------------------------
# Values
# ---------------------------------------------------------------------------


def test_model_outside_the_three_is_refused(tmp_path: Path) -> None:
    header = _good()
    header["model"] = "gpt"
    _write(tmp_path, header)
    _refused(tmp_path, "model")


def test_enforced_other_than_wall_or_words_is_refused(tmp_path: Path) -> None:
    header = _good()
    header["must"][0]["enforced"] = "maybe"
    _write(tmp_path, header)
    _refused(tmp_path, "enforced")


def test_wall_without_by_is_refused(tmp_path: Path) -> None:
    header = _good()
    del header["never"][0]["by"]
    _write(tmp_path, header)
    _refused(tmp_path, "by")


def test_wall_without_test_is_refused(tmp_path: Path) -> None:
    header = _good()
    del header["never"][0]["test"]
    _write(tmp_path, header)
    _refused(tmp_path, "test")


def test_wall_by_outside_the_list_is_refused(tmp_path: Path) -> None:
    header = _good()
    header["never"][0]["by"] = "hope"
    _write(tmp_path, header)
    _refused(tmp_path, "by")


def test_words_carrying_by_is_refused(tmp_path: Path) -> None:
    header = _good()
    header["must"][0]["by"] = "tools"
    _write(tmp_path, header)
    _refused(tmp_path, "by")


def test_words_carrying_test_is_refused(tmp_path: Path) -> None:
    header = _good()
    header["must"][0]["test"] = "tests/unit/test_agent_cards.py::test_knight_has_no_bash"
    _write(tmp_path, header)
    _refused(tmp_path, "test")


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("tries", 0),
        ("tries", "1"),
        ("tries", 1.5),
        ("tries", True),
        ("turns", 0),
        ("turns", -3),
        # ("turns", None) is not here: a null turns is legal, meaning unbounded.
        ("minutes", 0),
        ("minutes", "30"),
    ],
)
def test_limit_not_an_integer_of_at_least_one_is_refused(
    tmp_path: Path, key: str, value: object
) -> None:
    header = _good()
    header["limits"][key] = value
    _write(tmp_path, header)
    _refused(tmp_path, key)


@pytest.mark.parametrize("key", ["tries", "turns"])
def test_tries_and_turns_may_be_null(tmp_path: Path, key: str) -> None:
    header = _good()
    header["limits"][key] = None
    _write(tmp_path, header)
    assert getattr(load_card("knight", folder=tmp_path).limits, key) is None


def test_missing_limits_enforced_is_refused(tmp_path: Path) -> None:
    header = _good()
    del header["limits"]["enforced"]
    _write(tmp_path, header)
    _refused(tmp_path, "enforced")


@pytest.mark.parametrize("value", ["maybe", "Words", None, True])
def test_limits_enforced_other_than_wall_or_words_is_refused(tmp_path: Path, value: object) -> None:
    header = _good()
    header["limits"]["enforced"] = value
    _write(tmp_path, header)
    _refused(tmp_path, "enforced")


@pytest.mark.parametrize("value", ["words", "wall"])
def test_limits_enforced_is_loaded(tmp_path: Path, value: str) -> None:
    header = _good()
    header["limits"]["enforced"] = value
    _write(tmp_path, header)
    assert load_card("knight", folder=tmp_path).limits.enforced == value


# ---------------------------------------------------------------------------
# A wall says where it holds: ``on``, from agent_tool and engine
# ---------------------------------------------------------------------------

# Quoted, because a bare "on" is a substring of most messages.
_ON = "'on'"


def test_wall_without_on_is_refused(tmp_path: Path) -> None:
    header = _good()
    del header["never"][0]["on"]
    _write(tmp_path, header)
    _refused(tmp_path, _ON)


@pytest.mark.parametrize(
    "value",
    [[], ["sandbox"], ["agent_tool", "hope"], "agent_tool", None, ["agent_tool", 3]],
)
def test_wall_on_not_a_list_from_agent_tool_and_engine_is_refused(
    tmp_path: Path, value: object
) -> None:
    header = _good()
    header["never"][0]["on"] = value
    _write(tmp_path, header)
    _refused(tmp_path, _ON)


@pytest.mark.parametrize("value", [["agent_tool"], ["engine"], ["agent_tool", "engine"]])
def test_wall_on_is_loaded(tmp_path: Path, value: list[str]) -> None:
    header = _good()
    header["never"][0]["on"] = value
    _write(tmp_path, header)
    assert list(load_card("knight", folder=tmp_path).never[0].on) == value


# ---------------------------------------------------------------------------
# A wall's test is a Bonfire test id: tests/<path>.py::<name>, nothing else.
# A test held outside this repository cannot prove a wall, so a rule it would
# back is words.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "test_knight_has_no_bash",
        "tests/unit/test_agent_cards.py",
        "tests/unit/test_agent_cards::test_knight_has_no_bash",
        "tests/unit/test_agent_cards.py::",
        "src/bonfire/agent/cards/__init__.py::load_card",
        "workspace:",
        "workspace:projects/bin/test-layer-c-boundary.py",
        "workspace:tests/unit/test_agent_cards.py::test_knight_has_no_bash",
        "projects/bin/test-layer-c-boundary.py",
        "a person checked it",
    ],
)
def test_wall_test_not_a_bonfire_test_id_is_refused(tmp_path: Path, value: str) -> None:
    header = _good()
    header["never"][0]["test"] = value
    _write(tmp_path, header)
    _refused(tmp_path, "test")


def test_wall_test_refusal_names_only_the_bonfire_form(tmp_path: Path) -> None:
    header = _good()
    header["never"][0]["test"] = "a person checked it"
    _write(tmp_path, header)
    with pytest.raises(CardError) as excinfo:
        load_card("knight", folder=tmp_path)
    message = str(excinfo.value)
    assert "tests/<path>.py::<name>" in message, (
        f"CardError does not name the form tests/<path>.py::<name>: {message!r}"
    )
    assert "workspace" not in message, (
        f"CardError still offers a workspace: form, which is no longer accepted: {message!r}"
    )


@pytest.mark.parametrize(
    "value",
    [
        "tests/unit/test_agent_cards.py::test_knight_has_no_bash",
        "tests/integration/deeper/test_x.py::test_y",
    ],
)
def test_wall_test_of_the_bonfire_form_is_loaded(tmp_path: Path, value: str) -> None:
    header = _good()
    header["never"][0]["test"] = value
    _write(tmp_path, header)
    assert load_card("knight", folder=tmp_path).never[0].test == value


def test_empty_hands_on_sections_is_refused(tmp_path: Path) -> None:
    header = _good()
    header["hands_on"]["sections"] = []
    _write(tmp_path, header)
    _refused(tmp_path, "sections")


# ---------------------------------------------------------------------------
# Shape of the file
# ---------------------------------------------------------------------------


def test_header_that_is_not_a_mapping_is_refused(tmp_path: Path) -> None:
    _write(tmp_path, ["role", "knight"])
    with pytest.raises(CardError) as excinfo:
        load_card("knight", folder=tmp_path)
    assert "knight.md" in str(excinfo.value)


@pytest.mark.parametrize("body", ["", "\n", "   \n\n"])
def test_no_role_text_after_header_is_refused(tmp_path: Path, body: str) -> None:
    _write(tmp_path, _good(), body=body)
    with pytest.raises(CardError) as excinfo:
        load_card("knight", folder=tmp_path)
    assert "knight.md" in str(excinfo.value)
