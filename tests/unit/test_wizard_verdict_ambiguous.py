# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""RED: a report with no verdict says why, and two verdict words are asked about.

Amendment 3 of the cards contract widens rule 1 of the verdict rule: a candidate is
also a line whose leading bold span holds the word verdict, or a line whose text
before its first colon holds the word and is at most four words. Rules 2 and 3 stand.

``verdict_problem(report)`` is the twin of the workspace report gate's function of
the same name: None when the verdict section counts, "ambiguous" when no candidate
counts and some candidate with its next non empty line names two or more different
verdict words, otherwise "missing". ``missing_sections`` keeps its return type.

On the engine, a checked wizard report that is ambiguous is sent back with the
contract's sentence, and the event records the reason. ``HandsOnChecked`` has no
reason field today; these tests read the reason from ``missing``, the closest field,
as ``verdict ambiguous`` in place of ``verdict``, which is what the workspace gate's
log line writes.

Amendment 4, 20:56, supersedes Amendment 3's wording and its "alone" choice: the send
back always keeps the engine's existing full report ask, and for an ambiguous verdict
the new sentence follows it after one space; every hand-on event for the stage after
an ambiguous first report carries "verdict ambiguous" in its missing list; lines are
split on "\\n" only, a carriage return removed first. The full report ask below is
the engine's wording at the time of writing, read from ``_check_hands_on``.
"""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from bonfire.agent import cards
from bonfire.agent.cards import missing_sections
from bonfire.events.bus import EventBus
from bonfire.models.config import PipelineConfig
from bonfire.models.envelope import Envelope, ErrorDetail
from bonfire.models.events import BonfireEvent
from bonfire.models.plan import StageSpec, WorkflowPlan, WorkflowType
from bonfire.protocols import DispatchOptions

_shipped_load_card = cards.load_card  # taken before the fixture patches the name
_SECTIONS = ("verdict", "knowledge")
_KNOWLEDGE = "\n\n## Knowledge\n\nThe archive was the only route to the tip.\n"
_FULL_ASK = "Send the full report again"
_ASK_VERDICT = "Your report is missing: verdict. Send the full report again with each as a heading."
_ASK_BOTH = (
    "Your report is missing: verdict, knowledge. Send the full report again with each as a heading."
)
_SENTENCE = (
    "Your verdict line, or the line after it, names more than one of PASS, FAIL and "
    "BLOCKING. Give one overall verdict line, for example '## Verdict: PASS', and "
    "finish again."
)
_FAILED = object()


def _verdict_problem(report: str) -> str | None:
    fn = getattr(cards, "verdict_problem", None)
    assert callable(fn), "bonfire.agent.cards has no module level function verdict_problem"
    return fn(report)


# ---------------------------------------------------------------------------
# verdict_problem over the contract's examples
# ---------------------------------------------------------------------------

_COUNTS = {
    "bold_span_overall_verdict": (
        "**Overall verdict: PASS on the code, with one minor prose defect.**"
    ),
    "bold_span_one_word_on_the_line": "**Verdict.** The fix passes. I am still recording **FAIL**",
    "canonical_heading": "## Verdict: PASS",
    # The cases below are the knight's, drawn from the rule's text, not its examples.
    "four_words_before_the_colon": "The overall verdict here: PASS",
    "bullet_then_bold_span": "- **Verdict.** BLOCKING",
    "number_then_short_label": "1. Overall verdict: FAIL",
    "same_word_twice_is_one": "## Verdict: PASS. PASS on every fix.",
    "one_counting_candidate_beats_an_ambiguous_one": (
        "## Verdict: PASS, no BLOCKING finding\n\nThe fixes hold.\n\n**Verdict:** PASS"
    ),
    # Amendment 4 item 3: a carriage return is removed before the split.
    "crlf_heading": "## Verdict: PASS\r\n",
    "crlf_word_on_the_next_line": "## Verdict\r\n\r\nFAIL\r\n",
}

_AMBIGUOUS = {
    "pass_and_blocking_on_the_heading": "## Verdict: PASS, no BLOCKING finding",
    "blocking_on_one_fix_pass_on_two": "## Verdict: BLOCKING, on fix 3 only. Fixes 1 and 2 PASS.",
    # The knight's: the second word sits on the first non empty line after the heading.
    "two_words_across_the_next_line": "## Verdict\n\nPASS or FAIL, I cannot say",
}

_MISSING = {
    "five_words_before_the_colon": "What this verdict rests on: I read the staged material",
    "no_candidate": "## Findings\n\nI read the diff and reached nothing I could stand behind.\n",
    # The knight's: a non candidate line carrying a verdict word must not count.
    "five_words_before_the_colon_with_a_word": (
        "What this verdict rests on: the staged material, and it would PASS"
    ),
    "five_words_before_the_colon_short_form": "So the overall verdict here: PASS",
    "two_words_off_any_candidate_is_not_ambiguous": (
        "## Findings\n\nThe tests PASS and nothing is BLOCKING.\n"
    ),
    "heading_with_no_verdict_word": "## Wizard verdict on abc\n\n## Findings\n",
    "plural_is_not_the_whole_word": "**Verdicts are hard.** PASS",
    # Amendment 4 item 3: lines split on "\n" only, so a form feed, a lone carriage
    # return or a line separator on an earlier line must not shift the candidate's index
    # onto a line holding a verdict word. The line separator case is the knight's.
    "form_feed_on_an_earlier_line": "x\x0cFAIL here\n## Verdict pending\n",
    "lone_carriage_return_on_an_earlier_line": "x\rFAIL here\n## Verdict pending\n",
    "line_separator_on_an_earlier_line": "x FAIL here\n## Verdict pending\n",
}


@pytest.mark.parametrize("report", list(_COUNTS.values()), ids=list(_COUNTS))
def test_verdict_problem_is_none_when_one_verdict_counts(report: str) -> None:
    got = _verdict_problem(report)
    assert got is None, f"verdict_problem must be None for {report!r}; got {got!r}"


@pytest.mark.parametrize("report", list(_AMBIGUOUS.values()), ids=list(_AMBIGUOUS))
def test_verdict_problem_names_two_verdict_words_ambiguous(report: str) -> None:
    got = _verdict_problem(report)
    assert got == "ambiguous", f"verdict_problem must be 'ambiguous' for {report!r}; got {got!r}"


@pytest.mark.parametrize("report", list(_MISSING.values()), ids=list(_MISSING))
def test_verdict_problem_names_no_verdict_missing(report: str) -> None:
    got = _verdict_problem(report)
    assert got == "missing", f"verdict_problem must be 'missing' for {report!r}; got {got!r}"


# ---------------------------------------------------------------------------
# missing_sections keeps its return type and agrees
# ---------------------------------------------------------------------------


_CONTRACT_AMBIGUOUS = ["pass_and_blocking_on_the_heading", "blocking_on_one_fix_pass_on_two"]


@pytest.mark.parametrize(
    "report", [_AMBIGUOUS[k] for k in _CONTRACT_AMBIGUOUS], ids=_CONTRACT_AMBIGUOUS
)
def test_missing_sections_still_lists_verdict_when_ambiguous(report: str) -> None:
    got = missing_sections(report + _KNOWLEDGE, _SECTIONS)
    assert got == ["verdict"], (
        f"an ambiguous verdict must leave missing_sections == ['verdict']; got {got!r}"
    )


@pytest.mark.parametrize(
    "report",
    [_COUNTS["bold_span_overall_verdict"], _COUNTS["bold_span_one_word_on_the_line"]],
    ids=["bold_span_overall_verdict", "bold_span_one_word_on_the_line"],
)
def test_missing_sections_counts_the_newly_read_forms(report: str) -> None:
    got = missing_sections(report + _KNOWLEDGE, _SECTIONS)
    assert got == [], f"Amendment 3's rule 1 must read {report!r} as the verdict; missing {got!r}"


def test_missing_sections_lists_verdict_when_a_form_feed_shifts_the_lines() -> None:
    report = _MISSING["form_feed_on_an_earlier_line"] + _KNOWLEDGE
    got = missing_sections(report, _SECTIONS)
    assert got == ["verdict"], (
        f"lines split on '\\n' only: {report!r} must miss ['verdict']; got {got!r}"
    )


def test_missing_sections_reads_a_crlf_verdict() -> None:
    report = "## Verdict: PASS\r\n\r\n## Knowledge\r\n\r\nThe tip holds.\r\n"
    got = missing_sections(report, _SECTIONS)
    assert got == [], f"a CRLF report {report!r} must miss nothing; got {got!r}"


# ---------------------------------------------------------------------------
# The engine sends an ambiguous wizard report back with the reason
# ---------------------------------------------------------------------------

_HANDS_ON = "card.hands_on"
_AMBIGUOUS_REPORT = _AMBIGUOUS["pass_and_blocking_on_the_heading"] + _KNOWLEDGE
_NO_VERDICT_REPORT = _MISSING["no_candidate"] + _KNOWLEDGE
_CLEAN_REPORT = "## Verdict: PASS\n\nThe tip holds." + _KNOWLEDGE


class _Backend:
    """Answers each dispatch with the next scripted report, at no cost; ``_FAILED`` fails.

    The failure follows test_engine_hands_on.py's backend.
    """

    def __init__(self, replies: list[Any]) -> None:
        self._replies = list(replies)
        self.calls: list[Envelope] = []

    async def execute(self, envelope: Envelope, *, options: DispatchOptions) -> Envelope:
        self.calls.append(envelope)
        assert self._replies, f"dispatch {len(self.calls)} was not expected"
        reply = self._replies.pop(0)
        if reply is _FAILED:
            return envelope.with_error(ErrorDetail(error_type="agent", message="agent failed"))
        return envelope.with_result(reply, cost_usd=0.0)

    async def health_check(self) -> bool:
        return True


class _Policy:
    def tools_for(self, role: str) -> list[str]:
        return ["Read"]


@pytest.fixture(autouse=True)
def _wizard_card_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    """The shipped cards say ``checked: false`` today; the card is the switch."""

    def _load(role: str, folder: Any = None) -> Any:
        card = _shipped_load_card(role, folder)
        return dataclasses.replace(card, hands_on=dataclasses.replace(card.hands_on, checked=True))

    monkeypatch.setattr("bonfire.agent.cards.load_card", _load)
    monkeypatch.setattr("bonfire.engine.pipeline.load_card", _load, raising=False)


async def _run(replies: list[Any]) -> tuple[_Backend, list[BonfireEvent]]:
    from bonfire.engine.pipeline import PipelineEngine

    bus = EventBus()
    seen: list[BonfireEvent] = []

    async def _keep(event: BonfireEvent) -> None:
        seen.append(event)

    bus.subscribe_all(_keep)
    backend = _Backend(replies)
    stage = StageSpec(name="s1", agent_name="a1", role="wizard")
    plan = WorkflowPlan(
        name="wizard-verdict",
        workflow_type=WorkflowType.STANDARD,
        task_description="review the change",
        stages=[stage],
    )
    engine = PipelineEngine(
        backend=backend, bus=bus, config=PipelineConfig(), tool_policy=_Policy()
    )
    await engine.run(plan)
    return backend, [e for e in seen if e.event_type == _HANDS_ON]


async def test_ambiguous_send_back_keeps_the_full_report_ask() -> None:
    backend, _ = await _run([_AMBIGUOUS_REPORT, _CLEAN_REPORT])
    assert len(backend.calls) == 2, "an ambiguous wizard report was not sent back"
    second = backend.calls[1].task
    assert _FULL_ASK in second, (
        f"the send back must always contain {_FULL_ASK!r}; its task ends {second[-300:]!r}"
    )


async def test_ambiguous_send_back_carries_the_contracts_sentence() -> None:
    backend, _ = await _run([_AMBIGUOUS_REPORT, _CLEAN_REPORT])
    assert len(backend.calls) == 2, "an ambiguous wizard report was not sent back"
    second = backend.calls[1].task
    assert _SENTENCE in second, (
        f"the send back must carry the sentence {_SENTENCE!r}; its task ends {second[-300:]!r}"
    )


async def test_ambiguous_sentence_follows_the_full_report_ask_after_one_space() -> None:
    backend, _ = await _run([_AMBIGUOUS_REPORT, _CLEAN_REPORT])
    assert len(backend.calls) == 2, "an ambiguous wizard report was not sent back"
    second = backend.calls[1].task
    want = f"{_ASK_VERDICT} {_SENTENCE}"
    assert second.endswith(want), (
        f"the send back must end with the full report ask, one space, then the sentence: "
        f"{want!r}; its task ends {second[-300:]!r}"
    )


async def test_ambiguous_pass_event_after_the_send_back_carries_the_reason() -> None:
    _, events = await _run([_AMBIGUOUS_REPORT, _CLEAN_REPORT])
    verdicts = [e.verdict for e in events]
    assert verdicts == ["block", "pass"], f"expected 'block' then 'pass'; got {verdicts!r}"
    missing = list(events[1].missing)
    assert "verdict ambiguous" in missing, (
        f"the pass event after an ambiguous send back must carry 'verdict ambiguous'; got {missing!r}"
    )


async def test_ambiguous_released_event_carries_the_reason() -> None:
    _, events = await _run([_AMBIGUOUS_REPORT, _AMBIGUOUS_REPORT])
    verdicts = [e.verdict for e in events]
    assert verdicts == ["block", "released"], f"expected 'block' then 'released'; got {verdicts!r}"
    missing = list(events[1].missing)
    assert "verdict ambiguous" in missing, (
        f"the released event after an ambiguous send back must carry 'verdict ambiguous'; "
        f"got {missing!r}"
    )


async def test_ambiguous_failed_event_carries_the_reason() -> None:
    _, events = await _run([_AMBIGUOUS_REPORT, _FAILED])
    verdicts = [e.verdict for e in events]
    assert verdicts == ["block", "failed"], f"expected 'block' then 'failed'; got {verdicts!r}"
    missing = list(events[1].missing)
    assert "verdict ambiguous" in missing, (
        f"the failed event after an ambiguous send back must carry 'verdict ambiguous'; "
        f"got {missing!r}"
    )


async def test_ambiguous_block_event_records_the_reason() -> None:
    _, events = await _run([_AMBIGUOUS_REPORT, _CLEAN_REPORT])
    verdicts = [e.verdict for e in events]
    assert verdicts == ["block", "pass"], f"expected 'block' then 'pass'; got {verdicts!r}"
    missing = list(events[0].missing)
    assert missing == ["verdict ambiguous"], (
        "the block event must record the reason as missing == ['verdict ambiguous'] "
        f"(HandsOnChecked has no reason field); got {missing!r}"
    )


async def test_ambiguous_with_another_section_missing_gives_both() -> None:
    report = _AMBIGUOUS["pass_and_blocking_on_the_heading"] + "\n"
    backend, _ = await _run([report, _CLEAN_REPORT])
    assert len(backend.calls) == 2, "a report missing two sections was not sent back"
    second = backend.calls[1].task
    want = f"{_ASK_BOTH} {_SENTENCE}"
    assert second.endswith(want), (
        f"the send back must end with the full report ask naming 'verdict, knowledge', one "
        f"space, then the sentence: {want!r}; its task ends {second[-300:]!r}"
    )


async def test_missing_verdict_is_not_asked_about_as_ambiguous() -> None:
    backend, events = await _run([_NO_VERDICT_REPORT, _CLEAN_REPORT])
    assert len(backend.calls) == 2, "a wizard report with no verdict was not sent back"
    added = backend.calls[1].task.replace(backend.calls[0].task, "")
    assert _SENTENCE not in added, (
        f"a report with no verdict must not be told {_SENTENCE!r}; that sentence is for two words"
    )
    assert added.endswith(_ASK_VERDICT), (
        f"a report with no verdict must end with the full report ask {_ASK_VERDICT!r}; "
        f"its task ends {added[-300:]!r}"
    )
    missing = list(events[0].missing)
    assert missing == ["verdict"], f"a missing verdict must record ['verdict']; got {missing!r}"
