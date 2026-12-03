# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""RED: ``bonfire.agent.cards.missing_sections`` names the card sections a report lacks.

A section is present when a line names it as a heading (one to six ``#``, optional
leading spaces, an optional bullet or number, an optional ``**`` or backtick around the
name) or as a label ``name:``, or a line that is just the name in bold. A heading counts
when it starts with the name and a word boundary follows. ``_``, ``-`` and one space read
alike, exactly one between words, and case is ignored. A word inside a sentence never
counts. The answer keeps card order.

The forms follow the workspace gate's matcher, which the foreman ran these cases
against; this file's writer could not read that gate (path fence).
"""

from __future__ import annotations

import time
from collections.abc import Sequence

import pytest

_KNIGHT = ("contract", "tests_added", "next")


def _missing(report: str, sections: Sequence[str] = _KNIGHT) -> list[str]:
    from bonfire.agent import cards

    matcher = getattr(cards, "missing_sections", None)
    assert matcher is not None, "bonfire.agent.cards has no missing_sections(report, sections)"
    return matcher(report, sections)


def _report(form: str, names: Sequence[str] = _KNIGHT) -> str:
    return "\n\n".join(f"{form.format(name)}\nbody of {name.upper()}" for name in names) + "\n"


# ---------------------------------------------------------------------------
# Every natural form counts
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "form",
    [
        "# {}",
        "## {}",
        "###### {}",
        "   ## {}",
        "## - {}",
        "## * {}",
        "## 1. {}",
        "## **{}**",
        "## `{}`",
        "## - **{}**",
        "{}:",
        "{}: said on the same line",
    ],
)
def test_knight_report_in_each_form_misses_nothing(form: str) -> None:
    report = _report(form)
    assert _missing(report) == [], f"form {form!r} was not read as a section heading:\n{report}"


def test_case_is_ignored() -> None:
    report = _report("## {}", ["CONTRACT", "Tests_Added", "Next"])
    assert _missing(report) == []


@pytest.mark.parametrize(
    "line",
    ["## tests-added", "## Tests added", "## tests_added", "tests added:", "## TESTS ADDED"],
)
def test_underscore_hyphen_and_space_read_alike(line: str) -> None:
    assert _missing(f"{line}\nthe new cases\n", ["tests_added"]) == [], (
        f"{line!r} should name the section 'tests_added'"
    )


# ---------------------------------------------------------------------------
# A word inside a sentence never counts
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("sentence", ["the next step is to wire it", "**Next** comes the hook"])
def test_a_word_in_a_sentence_is_missing(sentence: str) -> None:
    report = _report("## {}", ["contract", "tests_added"]) + f"\n{sentence}\n"
    assert _missing(report) == ["next"], f"{sentence!r} was read as the 'next' section"


def test_a_bold_name_alone_on_its_line_counts() -> None:
    report = _report("## {}", ["contract", "tests_added"]) + "\n**Next**\nthe step\n"
    assert _missing(report) == [], "a line that is just '**Next**' was not read as 'next'"


def test_a_heading_that_starts_with_the_name_counts() -> None:
    report = _report("## {}", ["contract", "tests_added"]) + "\n## Next steps were skipped\n"
    assert _missing(report) == [], "'## Next steps were skipped' was not read as 'next'"


def test_a_heading_needs_a_word_boundary_after_the_name() -> None:
    report = _report("## {}", ["contract", "tests_added"]) + "\n## Nextstep\nthe step\n"
    assert _missing(report) == ["next"], "'## Nextstep' was read as 'next'"


def test_two_spaces_between_words_do_not_count() -> None:
    assert _missing("tests  added:\nthe new cases\n", ["tests_added"]) == ["tests_added"], (
        "'tests  added:' with two spaces was read as 'tests_added'"
    )


def test_seven_hashes_is_not_a_heading() -> None:
    report = _report("## {}", ["contract", "tests_added"]) + "\n####### next\nstep\n"
    assert _missing(report) == ["next"]


# ---------------------------------------------------------------------------
# What comes back
# ---------------------------------------------------------------------------


def test_empty_report_misses_every_section_in_card_order() -> None:
    assert _missing("") == ["contract", "tests_added", "next"]


def test_card_order_is_kept_whatever_the_report_order() -> None:
    report = "## next\nstep\n\n## contract\nterms\n"
    assert _missing(report) == ["tests_added"]
    assert _missing("## tests_added\ncases\n") == ["contract", "next"]


def test_missing_names_are_spelled_as_the_card_spells_them() -> None:
    assert _missing("## Contract\nterms\n## Next\nstep\n") == ["tests_added"]


def test_no_sections_means_nothing_missing() -> None:
    assert _missing("anything at all", []) == []


@pytest.mark.parametrize(
    "line",
    [
        "contract" + " " * 50_000,
        "contract" + " " * 50_000 + "x",
        "## contract" + " " * 50_000 + "x",
    ],
    ids=["name-then-spaces", "spaces-then-a-word", "heading-spaces-then-a-word"],
)
def test_a_long_run_of_spaces_is_judged_quickly(line: str) -> None:
    _missing("")  # import and compile outside the timed call
    started = time.perf_counter()
    answer = _missing(line + "\n", ["contract"])
    elapsed = time.perf_counter() - started
    assert isinstance(answer, list)
    assert elapsed < 1.0, f"a 50,000 space line took {elapsed:.2f}s; the pattern backtracks"


def test_answer_is_a_list() -> None:
    assert isinstance(_missing("## contract\n", _KNIGHT), list)
