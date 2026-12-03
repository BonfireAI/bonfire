# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""RED: the foreman's bare cd becomes a wall; dash and disk stay words.

Contract: ``cards-1-20261202/contract-cards.md``, "Amendment 6, 21:10" as corrected by
"Amendment 6b". The bundled never rule on cd, dash and disk splits: the cd rule and the
markdown dash rule are walls held by workspace hooks, each proven by a named workspace
test; the dash through Edit or outside markdown is words; the disk rule is words.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from bonfire.agent.cards import CardError, Rule, load_card

_CD_TEST = (
    "workspace:projects/bin/tests/test_telemetry_broken_writer.py"
    "::test_the_planted_act_is_refused_with_the_writer_healthy[uncontained-cd]"
)
_OLD_TEXT = "Use a bare cd, put a dash in prose, or launch under 50 GB of free disk."
_DASH_TEST = "workspace:projects/bin/tests/test_reflex_wrapper.py::test_a_dash_write_is_refused"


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


def test_the_bare_cd_rule_is_a_hook_wall_with_the_workspace_test() -> None:
    rule = _never("bare cd")
    got = (rule.enforced, rule.by, rule.on, rule.test)
    wanted = ("wall", "hook", ("agent_tool",), _CD_TEST)
    msg = f"wanted the bare cd rule as (enforced, by, on, test) = {wanted}, got {got}"
    assert got == wanted, msg


def test_the_markdown_dash_rule_is_a_hook_wall_with_the_reflex_test() -> None:
    # The Edit rule also says "not markdown", so it is excluded by name.
    rule = _never("markdown", "dash", without="Edit")
    got = (rule.enforced, rule.by, rule.on, rule.test)
    wanted = ("wall", "hook", ("agent_tool",), _DASH_TEST)
    msg = f"wanted the markdown dash rule as (enforced, by, on, test) = {wanted}, got {got}"
    assert got == wanted, msg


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
    bundled = [r.text for r in rules if re.search(r"\bcd\b", r.text) and "dash" in r.text]
    old = [r.text for r in rules if _OLD_TEXT in r.text]
    msg = f"wanted no rule naming both cd and dash, nor the old text; got {bundled}, {old}"
    assert (bundled, old) == ([], []), msg


def test_the_loader_accepts_the_long_workspace_test_id(tmp_path: Path) -> None:
    header = {
        "role": "foreman",
        "version": 1,
        "purpose": "Runs one lane.",
        "model": "opus",
        "gets": ["one boot prompt"],
        "must": [{"text": "Take the census first.", "enforced": "words"}],
        "never": [
            {
                "text": "Start a shell command with a bare cd.",
                "enforced": "wall",
                "by": "hook",
                "on": ["agent_tool"],
                "test": _CD_TEST,
            },
        ],
        "tools": "session",
        "limits": {"enforced": "words", "tries": None, "turns": None, "minutes": None},
        "hands_on": {"sections": ["message", "handoff"], "checked": False},
    }
    text = "---\n" + yaml.safe_dump(header, sort_keys=False) + "---\n# Foreman\n\nRuns.\n"
    (tmp_path / "foreman.md").write_text(text, encoding="utf-8")
    try:
        card = load_card("foreman", folder=tmp_path)
    except CardError as exc:
        pytest.fail(f"wanted the loader to accept the test id {_CD_TEST!r}; {exc}")
    msg = f"wanted the loaded test id {_CD_TEST!r}, got {card.never[0].test!r}"
    assert card.never[0].test == _CD_TEST, msg
