# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""RED: the prover quotes its run's summary line word for word.

Contract: ``cards-1-20261202/contract-prover-quote.md``, section "The card (Bonfire)".
``hands_on`` gains an optional ``verbatim`` key naming one of the card's own sections;
the loader refuses any other value with an error naming the key. The prover card sets
``verbatim: summary_line``, its quote rule stays words and names the report gate, and
its rendered prompt says to paste the line exactly as the run printed it. No other
shipped card carries a ``verbatim``.
"""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

from bonfire.agent.cards import ROLES, CardError, load_card, render_prompt

_GOOD = {
    "role": "prover",
    "version": 1,
    "purpose": "Runs the suite.",
    "model": "haiku",
    "gets": ["the tip to run"],
    "must": [{"text": "Quote the summary line the run printed.", "enforced": "words"}],
    "never": [{"text": "Merge anything.", "enforced": "words"}],
    "tools": ["Read", "Bash", "Grep", "Glob"],
    "limits": {"enforced": "words", "tries": 1, "turns": 20, "minutes": None},
    "hands_on": {"sections": ["summary_line", "next"], "checked": False},
}

_BODY = "# Prover\n\nYou run the suite.\n"

# A sentinel, so a HandsOn with no ``verbatim`` field fails an assertion, not a lookup.
_ABSENT = object()


def _header(**hands_on: object) -> dict:
    header = copy.deepcopy(_GOOD)
    header["hands_on"].update(hands_on)
    return header


def _write(folder: Path, header: dict) -> None:
    text = "---\n" + yaml.safe_dump(header, sort_keys=False) + "---\n" + _BODY
    (folder / "prover.md").write_text(text, encoding="utf-8")


def _load(folder: Path):
    try:
        return load_card("prover", folder=folder)
    except CardError as exc:
        pytest.fail(f"a card with hands_on.verbatim naming one of its sections must load; {exc}")


def _verbatim(card) -> object:
    return getattr(card.hands_on, "verbatim", _ABSENT)


# ---------------------------------------------------------------------------
# The loader reads hands_on.verbatim
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("section", ["summary_line", "next"])
def test_verbatim_naming_a_section_loads(tmp_path: Path, section: str) -> None:
    _write(tmp_path, _header(verbatim=section))
    got = _verbatim(_load(tmp_path))
    assert got is not _ABSENT, "HandsOn must carry a 'verbatim' field"
    assert got == section, f"hands_on.verbatim must load as {section!r}; got {got!r}"


def test_verbatim_absent_loads_as_none(tmp_path: Path) -> None:
    _write(tmp_path, _header())
    got = _verbatim(load_card("prover", folder=tmp_path))
    assert got is not _ABSENT, "HandsOn must carry a 'verbatim' field, None when the key is absent"
    assert got is None, f"a card without hands_on.verbatim must load verbatim None; got {got!r}"


def test_unknown_hands_on_key_is_still_refused(tmp_path: Path) -> None:
    _write(tmp_path, _header(colour="red"))
    with pytest.raises(CardError, match="colour"):
        load_card("prover", folder=tmp_path)


# ---------------------------------------------------------------------------
# The loader refuses a verbatim that is not one of the sections
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    ["verdict", "Summary_Line", "", "summary line", 3, True, None, ["summary_line"]],
    ids=["other_name", "other_case", "empty", "space_form", "int", "bool", "null", "list"],
)
def test_verbatim_not_one_of_the_sections_is_refused(tmp_path: Path, value: object) -> None:
    # Today any verbatim is refused as an unknown key, so the refusal alone proves
    # nothing; the good card must load first, which pins that the key is understood.
    good = tmp_path / "good"
    good.mkdir()
    _write(good, _header(verbatim="summary_line"))
    _load(good)
    _write(tmp_path, _header(verbatim=value))
    with pytest.raises(CardError) as excinfo:
        load_card("prover", folder=tmp_path)
    message = str(excinfo.value)
    assert "prover.md" in message, f"CardError must name the file: {message!r}"
    assert "'verbatim'" in message, f"CardError must name the key 'verbatim': {message!r}"


# ---------------------------------------------------------------------------
# The shipped prover card
# ---------------------------------------------------------------------------


def _prover():
    return load_card("prover")


def test_prover_verbatim_is_summary_line() -> None:
    got = _verbatim(_prover())
    assert got == "summary_line", f"prover hands_on.verbatim must be 'summary_line'; got {got!r}"


def test_prover_hands_on_stays_unchecked() -> None:
    assert _prover().hands_on.checked is False, (
        "prover hands_on.checked must stay false until the flip landing"
    )


def _quote_rule():
    rules = [r for r in _prover().must if "summary line" in r.text.lower()]
    assert len(rules) == 1, (
        "prover must hold exactly one must rule naming the summary line; "
        f"found {[r.text for r in _prover().must]!r}"
    )
    return rules[0]


def test_prover_quote_rule_stays_words() -> None:
    rule = _quote_rule()
    assert rule.enforced == "words", (
        f"the summary line rule stays words until the flip landing; got {rule.enforced!r}"
    )


def test_prover_quote_rule_names_the_report_gate() -> None:
    text = _quote_rule().text
    assert "report gate" in text.lower(), (
        f"the summary line rule must say the report gate holds it; got {text!r}"
    )


def test_prover_quote_rule_names_the_agent_tool_path() -> None:
    text = _quote_rule().text
    assert "agent tool path" in text.lower(), (
        f"the summary line rule must say the gate holds it on the Agent tool path; got {text!r}"
    )


def test_prover_prompt_says_paste_it_exactly() -> None:
    prompt = render_prompt(_prover())
    assert "exactly as the run printed" in prompt, (
        "the rendered prover prompt must tell the prover to paste the summary line "
        "'exactly as the run printed' it"
    )


# ---------------------------------------------------------------------------
# No other shipped card carries a verbatim
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", [r for r in ROLES if r != "prover"])
def test_other_cards_carry_no_verbatim(role: str) -> None:
    got = _verbatim(load_card(role))
    assert got is not _ABSENT, "HandsOn must carry a 'verbatim' field, None when the key is absent"
    assert got is None, f"the {role} card must carry no hands_on.verbatim; got {got!r}"
