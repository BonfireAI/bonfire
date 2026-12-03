# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""RED: the foreman's cd, dash and file tool rules are words; the disk rule stays words.

A wall on a card must name a test inside Bonfire that proves it. The bare cd rule, the
markdown dash rule and the code tree file tool rule are kept, when they are kept at all,
by hooks the host installs outside this repository, and no Bonfire test can prove them.
So each is a words rule, and its text says plainly that nothing in Bonfire stops it. The
disk rule was always words and stays a rule of its own.
"""

from __future__ import annotations

import re

from bonfire.agent.cards import Rule, load_card

_OLD_TEXT = "Use a bare cd, put a dash in prose, or launch under 50 GB of free disk."


def _never(*fragments: str, without: str | None = None) -> Rule:
    found = [
        r
        for r in load_card("foreman").never
        if all(f in r.text for f in fragments) and (without is None or without not in r.text)
    ]
    texts = [r.text for r in found]
    wanted = f"containing {fragments}" + (f" and not {without!r}" if without else "")
    msg = f"wanted one foreman never rule {wanted}, found {len(found)}: {texts}"
    assert len(found) == 1, msg
    return found[0]


def _assert_words_kept_by_words(rule: Rule, name: str) -> None:
    got = (rule.enforced, rule.by, rule.on, rule.test)
    wanted = ("words", None, None, None)
    msg = f"wanted the {name} rule as (enforced, by, on, test) = {wanted}, got {got}"
    assert got == wanted, msg
    assert "Bonfire" in rule.text, (
        f"the {name} rule {rule.text!r} does not say plainly that nothing in Bonfire stops it"
    )


def test_the_bare_cd_rule_is_words() -> None:
    _assert_words_kept_by_words(_never("bare cd"), "bare cd")


def test_the_markdown_dash_rule_is_words() -> None:
    # The Edit rule also says "not markdown", so it is excluded by name.
    _assert_words_kept_by_words(_never("markdown", "dash", without="Edit"), "markdown dash")


def test_the_code_tree_file_tool_rule_is_words() -> None:
    _assert_words_kept_by_words(_never("code tree", "file tools"), "code tree file tool")


def test_the_edit_dash_rule_is_words() -> None:
    rule = _never("Edit", "dash")
    msg = f"wanted the Edit dash rule enforced 'words', got {rule.enforced!r}"
    assert rule.enforced == "words", msg


def test_the_disk_rule_is_words() -> None:
    rule = _never("50 GB")
    msg = f"wanted the 50 GB rule enforced 'words', got {rule.enforced!r}"
    assert rule.enforced == "words", msg


def test_no_foreman_rule_still_bundles_cd_with_dash() -> None:
    card = load_card("foreman")
    rules = (*card.must, *card.never)
    assert rules, "foreman.md has no rules; the bundling check would pass over nothing"
    bundled = [r.text for r in rules if re.search(r"\bcd\b", r.text) and "dash" in r.text]
    old = [r.text for r in rules if _OLD_TEXT in r.text]
    msg = f"wanted no rule naming both cd and dash, nor the old text; got {bundled}, {old}"
    assert (bundled, old) == ([], []), msg


def test_no_foreman_rule_claims_a_hook_refuses_it() -> None:
    card = load_card("foreman")
    rules = (*card.must, *card.never)
    assert rules, "foreman.md has no rules; the claim check would pass over nothing"
    marks = ("hook refuse", "hook stops", "fence refuse")
    claims = [r.text for r in rules if any(m in r.text.lower() for m in marks)]
    assert claims == [], f"foreman rules claim a hook refuses them; Bonfire holds none: {claims}"
