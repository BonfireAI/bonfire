# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""RED: the wizard's verdict is a hand-on section, beside its knowledge section.

The wizard card hands on ``[verdict, knowledge]`` in that order and stays unchecked
until the flip. Its bundled must rule splits so the could-not-check rule stands alone.
The rendered prompt names the form to write. The report forms below follow the
wizard's real hand-backs, judged by Amendment 2 of the contract: a level two heading
holding the word verdict counts, and the heading or its first non empty line must hold
exactly one of PASS, FAIL or BLOCKING. Amendment 4 of the contract fixes the verdict
rule's wording and drops the body's claim about a wizard record.
"""

from __future__ import annotations

import pytest

from bonfire.agent.cards import load_card, missing_sections, render_prompt

_OLD_BUNDLE = "Give a verdict, say what you could not check, and close with a knowledge section."


def _wizard():
    return load_card("wizard")


# ---------------------------------------------------------------------------
# The card's hand-on form
# ---------------------------------------------------------------------------


def test_wizard_hands_on_verdict_then_knowledge() -> None:
    sections = _wizard().hands_on.sections
    assert sections == ("verdict", "knowledge"), (
        f"wizard hands_on.sections must be ('verdict', 'knowledge') in that order; got {sections!r}"
    )


def test_wizard_hands_on_stays_unchecked() -> None:
    assert _wizard().hands_on.checked is False, (
        "wizard hands_on.checked must stay false until the flip landing"
    )


# ---------------------------------------------------------------------------
# The must rules split
# ---------------------------------------------------------------------------


def test_wizard_says_what_it_could_not_check_in_words() -> None:
    rules = [r for r in _wizard().must if "Say what you could not check" in r.text]
    assert len(rules) == 1, (
        "wizard must hold exactly one rule saying 'Say what you could not check'; "
        f"found {len(rules)} among {[r.text for r in _wizard().must]!r}"
    )
    assert rules[0].enforced == "words", (
        f"'Say what you could not check' must be enforced: words; got {rules[0].enforced!r}"
    )


def test_wizard_old_bundled_rule_is_gone() -> None:
    texts = [r.text for r in (*_wizard().must, *_wizard().never)]
    assert _OLD_BUNDLE not in texts, (
        f"the bundled rule {_OLD_BUNDLE!r} must be split, still present"
    )


def test_no_wizard_rule_bundles_verdict_could_not_check_and_knowledge() -> None:
    bundled = [
        r.text
        for r in _wizard().must
        if all(w in r.text.lower() for w in ("verdict", "could not check", "knowledge"))
    ]
    assert bundled == [], (
        f"no single wizard rule may name the verdict, the could-not-check and knowledge; got {bundled!r}"
    )


def test_wizard_has_one_words_rule_for_verdict_and_knowledge() -> None:
    rules = [
        r
        for r in _wizard().must
        if "verdict" in r.text.lower()
        and "knowledge" in r.text.lower()
        and "could not check" not in r.text.lower()
    ]
    assert len(rules) == 1, (
        "wizard must hold one rule for the verdict and the knowledge section, apart from "
        f"the could-not-check rule; found {[r.text for r in rules]!r}"
    )
    assert rules[0].enforced == "words", (
        f"the verdict rule is words until the flip landing; got {rules[0].enforced!r}"
    )


# Amendment 4, 20:56, item 5: the card says only what the check holds.
_THREE_WORDS = "PASS, FAIL or BLOCKING"
_RECORD_CLAIM = "is not filed as a wizard record"


def _verdict_rule_text() -> str:
    texts = [
        r.text
        for r in _wizard().must
        if "verdict" in r.text.lower()
        and "knowledge" in r.text.lower()
        and "could not check" not in r.text.lower()
    ]
    assert len(texts) == 1, f"wizard must hold one verdict and knowledge rule; found {texts!r}"
    return texts[0]


def test_wizard_verdict_rule_names_all_three_verdict_words() -> None:
    text = _verdict_rule_text()
    assert _THREE_WORDS in text, f"the verdict rule must contain {_THREE_WORDS!r}; got {text!r}"


def test_wizard_verdict_rule_says_the_check_holds_that_both_are_present() -> None:
    text = _verdict_rule_text()
    assert "present" in text, f"the verdict rule must contain 'present'; got {text!r}"


def test_wizard_card_body_drops_the_wizard_record_claim() -> None:
    body = _wizard().text
    assert _RECORD_CLAIM not in body, (
        f"the wizard card body must no longer contain {_RECORD_CLAIM!r}; the check holds no record"
    )


# ---------------------------------------------------------------------------
# The rendered prompt names the form
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("heading", ["## Verdict: PASS", "## Verdict: BLOCKING", "## Knowledge"])
def test_wizard_prompt_names_the_form(heading: str) -> None:
    prompt = render_prompt(_wizard())
    assert heading in prompt, f"the rendered wizard prompt must contain {heading!r}"


# ---------------------------------------------------------------------------
# Real material from the wizard's hand-backs
# ---------------------------------------------------------------------------

_PASSING = {
    "heading_pass_lower_knowledge": (
        "## Verdict: PASS\n\nThe tip at the reviewed commit holds; gates green.\n\n"
        "### knowledge\n\nThe matcher reads labels and headings alike.\n"
    ),
    "heading_blocking_knowledge": (
        "## Verdict: BLOCKING\n\nOne wall rule names a test that does not exist.\n\n"
        "## Knowledge\n\nThe census counts the verdict rule with the section rules.\n"
    ),
    "verdict_inside_a_level_two_heading": (
        "## Wizard verdict on b5416caa: PASS, with two minor notes\n\n"
        "The change does what it says.\n\n"
        "## Knowledge\n\nThe archive was the only route to the tip.\n"
    ),
    # The lower case "blocking" is prose; only the upper case words are verdicts.
    "verdict_on_the_next_line": (
        "## Verdict\n\nPASS, no blocking findings\n\n"
        "## Knowledge\n\nThe card is the ceiling; a dial only lowers a limit.\n"
    ),
}

_FAILING = {
    "verdict_heading_with_no_verdict_word": (
        "## Wizard verdict on abc\n\nThe diff reads cleanly so far.\n\n"
        "## Knowledge\n\nThe heading alone states nothing.\n"
    ),
    "two_verdicts": (
        "## Verdict: PASS or BLOCKING\n\nThe reviewer could not decide.\n\n"
        "## Knowledge\n\nOne clear verdict is the form.\n"
    ),
    "no_verdict_line": (
        "## Findings\n\nI read the diff and reached no verdict I could stand behind.\n\n"
        "## Knowledge\n\nThe archive was the only route to the tip.\n"
    ),
}


@pytest.mark.parametrize("report", list(_PASSING.values()), ids=list(_PASSING))
def test_wizard_passing_forms_miss_nothing(report: str) -> None:
    sections = _wizard().hands_on.sections
    assert "verdict" in sections, (
        f"wizard hands_on.sections must include 'verdict'; got {sections!r}"
    )
    assert missing_sections(report, sections) == [], (
        f"this wizard report form must satisfy sections {sections!r}; "
        f"missing {missing_sections(report, sections)!r}"
    )


@pytest.mark.parametrize("report", list(_FAILING.values()), ids=list(_FAILING))
def test_wizard_failing_forms_miss_the_verdict(report: str) -> None:
    sections = _wizard().hands_on.sections
    assert missing_sections(report, sections) == ["verdict"], (
        f"this wizard report must be judged missing exactly ['verdict'] against {sections!r}; "
        f"got {missing_sections(report, sections)!r}"
    )
