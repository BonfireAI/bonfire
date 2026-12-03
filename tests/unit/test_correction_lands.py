"""The correction lands: the stage watches its own tree, never a sha from prose.

Cases C1 to C7 of the correction lands contract. Each runs the correction stage
against a real git repository, with a stand in for the knight that changes files
the way the knight's Edit tool would and that cannot commit. The stage must find
the knight's change itself, hold it to the knight card's ``writes.only`` patterns,
and hand what passes to bard as ``file_modified`` artifacts.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from bonfire.models.envelope import (
    META_CORRECTION_ESCALATED,
    META_CORRECTION_VERDICT,
    Artifact,
    Envelope,
)
from bonfire.models.plan import StageSpec

_TEST_FILE = "tests/test_mod.py"
_SRC_FILE = "src/pkg/mod.py"


class _Knight:
    """Stand in backend: records the options, changes the named files, then replies."""

    def __init__(self, repo: Path, edit: Any, *paths: str, reply: str = "marks corrected") -> None:
        self.repo = repo
        self.edit = edit
        self.paths = paths
        self.reply = reply
        self.options: list[Any] = []

    async def execute(self, envelope: Envelope, *, options: Any) -> Envelope:
        self.options.append(options)
        self.edit(self.repo, *self.paths)
        return envelope.with_result(self.reply)

    async def health_check(self) -> bool:
        return True


class _Bus:
    def __init__(self) -> None:
        self.events: list[Any] = []

    async def emit(self, event: Any) -> None:
        self.events.append(event)

    def correction_paths(self) -> list[Any]:
        return [e for e in self.events if getattr(e, "event_type", "") == "correction.paths"]


class _Runner:
    def __init__(self, returncode: int = 0) -> None:
        self.returncode = returncode
        self.calls: list[Any] = []

    def run(self, args: Any) -> SimpleNamespace:
        self.calls.append(args)
        return SimpleNamespace(returncode=self.returncode)


def _stage() -> StageSpec:
    return StageSpec(
        name="sage_correction_bounce",
        agent_name="sage-correction",
        role="synthesizer",
        handler_name="sage_correction_bounce",
        depends_on=["warrior"],
    )


async def _handle(
    backend: _Knight | None,
    runner: _Runner | None,
    repo_path: Path | None,
    envelope: Envelope | None = None,
) -> tuple[Envelope, _Bus]:
    from bonfire.handlers.sage_correction_bounce import SageCorrectionBounceHandler

    bus = _Bus()
    handler = SageCorrectionBounceHandler(
        backend=backend,
        repo_path=repo_path,
        event_bus=bus,
        pytest_runner=runner,
        config=None,
    )
    result = await handler.handle(
        _stage(),
        envelope or Envelope(task="correct the marks"),
        {"classifier_verdict": "sage_under_marked"},
    )
    return result, bus


async def _run(
    knight: _Knight,
    repo_path: Path | None,
    envelope: Envelope | None = None,
) -> tuple[Envelope, _Bus, _Runner]:
    runner = _Runner()
    result, bus = await _handle(knight, runner, repo_path, envelope)
    return result, bus, runner


def _files(envelope: Envelope) -> list[tuple[str, str]]:
    return [(a.name, a.artifact_type) for a in envelope.artifacts]


def _one_event(bus: _Bus) -> Any:
    events = bus.correction_paths()
    assert len(events) == 1, f"expected one correction.paths event per cycle, got {len(events)}"
    return events[0]


@pytest.mark.asyncio
async def test_c1_a_test_edit_is_handed_on_and_nothing_is_committed(
    correction_repo: Path, git_head: Any, knight_edits: Any
) -> None:
    head = git_head(correction_repo)
    result, bus, runner = await _run(
        _Knight(correction_repo, knight_edits, _TEST_FILE), correction_repo
    )

    assert result.metadata.get(META_CORRECTION_VERDICT) == "corrected"
    assert git_head(correction_repo) == head, "the correction stage must commit nothing"
    assert _files(result) == [(_TEST_FILE, "file_modified")], (
        "the knight's changed test file must reach bard as a file_modified artifact"
    )
    event = _one_event(bus)
    assert event.stage_name == "sage_correction_bounce"
    assert (event.verdict, event.handed_on, event.stray) == ("handed_on", [_TEST_FILE], [])
    assert len(runner.calls) == 1


@pytest.mark.asyncio
async def test_c1_a_path_already_listed_is_not_listed_twice(
    correction_repo: Path, knight_edits: Any
) -> None:
    listed = Artifact(name=_TEST_FILE, content="", artifact_type="file_modified")
    envelope = Envelope(task="correct the marks", artifacts=[listed])
    result, bus, _ = await _run(
        _Knight(correction_repo, knight_edits, _TEST_FILE), correction_repo, envelope
    )

    assert [a.name for a in result.artifacts].count(_TEST_FILE) == 1
    assert _one_event(bus).handed_on == [_TEST_FILE]


@pytest.mark.asyncio
async def test_c2_the_warriors_pending_change_is_not_the_knights(
    correction_repo: Path, knight_edits: Any
) -> None:
    from bonfire.models.envelope import META_CORRECTION_STRAY_PATHS

    knight_edits(correction_repo, _SRC_FILE)  # the warrior's work, uncommitted until bard
    result, bus, _ = await _run(_Knight(correction_repo, knight_edits, _TEST_FILE), correction_repo)

    assert result.metadata.get(META_CORRECTION_STRAY_PATHS) in (None, [])
    assert result.metadata.get(META_CORRECTION_ESCALATED) is not True
    assert result.metadata.get(META_CORRECTION_VERDICT) == "corrected"
    assert _files(result) == [(_TEST_FILE, "file_modified")]
    event = _one_event(bus)
    assert (event.verdict, event.handed_on, event.stray) == ("handed_on", [_TEST_FILE], [])


@pytest.mark.asyncio
async def test_c3_a_sha_in_prose_with_no_change_is_no_correction(
    correction_repo: Path, git_head: Any, knight_edits: Any
) -> None:
    from bonfire.models.envelope import META_CORRECTION_ESCALATION_REASON

    head = git_head(correction_repo)
    knight = _Knight(correction_repo, knight_edits, reply="correction commit sha deadbeef")
    result, bus, runner = await _run(knight, correction_repo)

    assert result.error is None, f"the stage crashed: {result.error}"
    assert result.metadata.get(META_CORRECTION_ESCALATION_REASON) == "no_correction_made"
    assert result.metadata.get(META_CORRECTION_ESCALATED) is True
    assert result.artifacts == []
    assert runner.calls == [], "with no correction there is nothing to rerun"
    assert git_head(correction_repo) == head
    event = _one_event(bus)
    assert (event.verdict, event.handed_on, event.stray) == ("no_correction_made", [], [])


@pytest.mark.asyncio
async def test_c4_a_change_outside_the_card_stops_the_hand_on(
    correction_repo: Path, git_head: Any, knight_edits: Any
) -> None:
    from bonfire.models.envelope import (
        META_CORRECTION_ESCALATION_REASON,
        META_CORRECTION_STRAY_PATHS,
    )

    head = git_head(correction_repo)
    knight = _Knight(correction_repo, knight_edits, _TEST_FILE, _SRC_FILE)
    result, bus, runner = await _run(knight, correction_repo)

    assert result.metadata.get(META_CORRECTION_ESCALATION_REASON) == "stray_paths"
    assert result.metadata.get(META_CORRECTION_STRAY_PATHS) == [_SRC_FILE]
    assert result.metadata.get(META_CORRECTION_ESCALATED) is True
    assert result.artifacts == [], "nothing is handed on when any path strays"
    assert runner.calls == []
    assert git_head(correction_repo) == head
    event = _one_event(bus)
    assert (event.verdict, event.handed_on, event.stray) == ("stray_paths", [], [_SRC_FILE])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path",
    ["tests/test_new.py", "test_root.py", "src/pkg/tests/helper.py", "src/pkg/conftest.py"],
)
async def test_c5_a_new_or_nested_file_inside_the_patterns_is_handed_on(
    correction_repo: Path, knight_edits: Any, path: str
) -> None:
    result, bus, _ = await _run(_Knight(correction_repo, knight_edits, path), correction_repo)

    assert _files(result) == [(path, "file_modified")], (
        f"{path} is untracked and inside the knight card's writes.only; it must be handed on"
    )
    assert result.metadata.get(META_CORRECTION_VERDICT) == "corrected"
    event = _one_event(bus)
    assert (event.verdict, event.handed_on, event.stray) == ("handed_on", [path], [])


@pytest.mark.asyncio
async def test_c6_no_repo_path_means_no_dispatch(correction_repo: Path, knight_edits: Any) -> None:
    from bonfire.models.envelope import META_CORRECTION_ESCALATION_REASON

    knight = _Knight(correction_repo, knight_edits, _TEST_FILE)
    result, _, runner = await _run(knight, None)

    assert knight.options == [], "a stage that cannot observe its tree must not dispatch"
    assert result.metadata.get(META_CORRECTION_ESCALATION_REASON) == "tree_unobservable"
    assert result.metadata.get(META_CORRECTION_ESCALATED) is True
    assert runner.calls == []


@pytest.mark.asyncio
async def test_c11_a_warriors_file_restored_to_head_is_a_stray(
    correction_repo: Path, knight_edits: Any
) -> None:
    from bonfire.models.envelope import (
        META_CORRECTION_ESCALATION_REASON,
        META_CORRECTION_STRAY_PATHS,
    )

    committed = (correction_repo / _SRC_FILE).read_text(encoding="utf-8")
    knight_edits(correction_repo, _SRC_FILE)  # the warrior's work, uncommitted until bard

    def restore(repo: Path, *paths: str) -> None:
        for rel in paths:
            (repo / rel).write_text(committed, encoding="utf-8")

    result, bus, runner = await _run(_Knight(correction_repo, restore, _SRC_FILE), correction_repo)

    assert result.metadata.get(META_CORRECTION_ESCALATION_REASON) == "stray_paths", (
        "a path listed before the dispatch and gone after is a change; restoring the "
        "warrior's source file is outside the knight's card"
    )
    assert result.metadata.get(META_CORRECTION_STRAY_PATHS) == [_SRC_FILE]
    assert result.metadata.get(META_CORRECTION_ESCALATED) is True
    assert result.artifacts == []
    assert runner.calls == []
    event = _one_event(bus)
    assert (event.verdict, event.handed_on, event.stray) == ("stray_paths", [], [_SRC_FILE])


@pytest.mark.asyncio
async def test_c12_a_failed_after_snapshot_is_reported(correction_repo: Path) -> None:
    from bonfire.models.envelope import META_CORRECTION_ESCALATION_REASON

    def remove_git(repo: Path, *_: str) -> None:
        shutil.rmtree(repo / ".git")

    result, bus, runner = await _run(_Knight(correction_repo, remove_git), correction_repo)

    assert result.metadata.get(META_CORRECTION_ESCALATION_REASON) == "tree_unobservable"
    assert result.metadata.get(META_CORRECTION_ESCALATED) is True
    assert runner.calls == []
    event = _one_event(bus)
    assert (event.verdict, event.handed_on, event.stray) == ("tree_unobservable", [], [])


@pytest.mark.asyncio
async def test_c13_no_backend_escalates_as_backend_unavailable(correction_repo: Path) -> None:
    from bonfire.models.envelope import META_CORRECTION_ESCALATION_REASON

    runner = _Runner()
    result, _ = await _handle(None, runner, correction_repo)

    assert result.metadata.get(META_CORRECTION_ESCALATED) is True
    assert result.metadata.get(META_CORRECTION_ESCALATION_REASON) == "backend_unavailable"
    assert runner.calls == []


@pytest.mark.asyncio
async def test_c13_no_runner_escalates_as_no_rerun(
    correction_repo: Path, knight_edits: Any
) -> None:
    from bonfire.models.envelope import META_CORRECTION_ESCALATION_REASON

    knight = _Knight(correction_repo, knight_edits, _TEST_FILE)
    result, bus = await _handle(knight, None, correction_repo)

    assert _one_event(bus).verdict == "handed_on", "the case must reach the rerun step"
    assert result.metadata.get(META_CORRECTION_ESCALATED) is True
    assert result.metadata.get(META_CORRECTION_ESCALATION_REASON) == "no_rerun"


@pytest.mark.asyncio
async def test_c13_a_red_rerun_escalates_as_rerun_red(
    correction_repo: Path, knight_edits: Any
) -> None:
    from bonfire.models.envelope import META_CORRECTION_ESCALATION_REASON

    knight = _Knight(correction_repo, knight_edits, _TEST_FILE)
    runner = _Runner(returncode=1)
    result, _ = await _handle(knight, runner, correction_repo)

    assert len(runner.calls) == 1, "the case must reach the rerun"
    assert result.metadata.get(META_CORRECTION_ESCALATED) is True
    assert result.metadata.get(META_CORRECTION_ESCALATION_REASON) == "rerun_red"


# R3, a green rerun still hands the path on, is test_c1 above.
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("runner", "reason"), [(_Runner(returncode=1), "rerun_red"), (None, "no_rerun")]
)
async def test_r1_r2_an_unconfirmed_correction_does_not_reach_bard(
    correction_repo: Path, knight_edits: Any, runner: _Runner | None, reason: str
) -> None:
    from bonfire.models.envelope import META_CORRECTION_ESCALATION_REASON

    knight = _Knight(correction_repo, knight_edits, _TEST_FILE)
    result, _ = await _handle(knight, runner, correction_repo)

    assert result.metadata.get(META_CORRECTION_ESCALATION_REASON) == reason
    assert _TEST_FILE not in [a.name for a in result.artifacts], (
        f"the rerun did not confirm the correction ({reason}); bard must not commit it"
    )


@pytest.mark.asyncio
async def test_c14_a_plain_folder_is_unobservable(tmp_path: Path, knight_edits: Any) -> None:
    from bonfire.models.envelope import META_CORRECTION_ESCALATION_REASON

    plain = tmp_path / "plain"
    (plain / "tests").mkdir(parents=True)
    (plain / _TEST_FILE).write_text("def test_f():\n    pass\n", encoding="utf-8")
    knight = _Knight(plain, knight_edits, _TEST_FILE)
    result, _, runner = await _run(knight, plain)

    assert knight.options == [], "a folder that is not a git repository must not be dispatched to"
    assert result.metadata.get(META_CORRECTION_ESCALATION_REASON) == "tree_unobservable"
    assert result.metadata.get(META_CORRECTION_ESCALATED) is True
    assert runner.calls == []


@pytest.mark.asyncio
async def test_g1_a_renamed_test_file_hands_on_both_paths(correction_repo: Path) -> None:
    renamed = "tests/test_renamed.py"

    def rename(repo: Path, *_: str) -> None:
        old = repo / _TEST_FILE
        (repo / renamed).write_text(old.read_text(encoding="utf-8"), encoding="utf-8")
        old.unlink()

    result, bus, _ = await _run(_Knight(correction_repo, rename), correction_repo)

    assert sorted(_files(result)) == [(_TEST_FILE, "file_modified"), (renamed, "file_modified")]
    event = _one_event(bus)
    assert (event.verdict, event.handed_on, event.stray) == (
        "handed_on",
        [_TEST_FILE, renamed],
        [],
    )


@pytest.mark.asyncio
async def test_g1b_a_staged_rename_is_one_path_and_its_edit_is_handed_on(
    correction_repo: Path, knight_edits: Any, git_in: Any
) -> None:
    moved = "tests/test_moved.py"
    git_in(correction_repo, "mv", _TEST_FILE, moved)  # as the warrior would leave it
    result, bus, _ = await _run(_Knight(correction_repo, knight_edits, moved), correction_repo)

    event = _one_event(bus)
    assert (event.verdict, event.handed_on, event.stray) == ("handed_on", [moved], [])
    assert _files(result) == [(moved, "file_modified")]


@pytest.mark.asyncio
async def test_g2_the_first_listed_path_keeps_its_first_character(
    correction_repo: Path, knight_edits: Any, git_in: Any
) -> None:
    from bonfire.models.envelope import META_CORRECTION_STRAY_PATHS

    knight_edits(correction_repo, _SRC_FILE)  # the warrior's work, modified and unstaged
    listed = git_in(correction_repo, "status", "--porcelain=v2", "-z")
    first = listed.split("\0")[0]
    assert first.startswith("1 .M ") and first.endswith(f" {_SRC_FILE}"), (
        f"precondition: git lists {first!r} first"
    )

    knight = _Knight(correction_repo, knight_edits, _SRC_FILE, _TEST_FILE)
    result, bus, _ = await _run(knight, correction_repo)

    event = _one_event(bus)
    assert (event.verdict, event.handed_on, event.stray) == ("stray_paths", [], [_SRC_FILE])
    assert result.metadata.get(META_CORRECTION_STRAY_PATHS) == [_SRC_FILE]
    shifted = {_SRC_FILE[1:], _TEST_FILE[1:]}
    named: list[str] = []
    for value in result.metadata.values():
        named.extend(value if isinstance(value, list) else [value])
    misread = sorted(v for v in named if isinstance(v, str) and v in shifted)
    assert misread == [], f"a path lost its first character: {misread}"


@pytest.mark.asyncio
async def test_g3_a_tracked_path_with_a_space_is_handed_on_by_its_exact_name(
    correction_repo: Path, knight_edits: Any, git_in: Any
) -> None:
    spaced = "tests/test a.py"
    knight_edits(correction_repo, spaced)
    git_in(correction_repo, "add", "--", spaced)
    git_in(correction_repo, "commit", "-q", "-m", "a tracked path with a space")
    result, bus, _ = await _run(_Knight(correction_repo, knight_edits, spaced), correction_repo)

    assert _files(result) == [(spaced, "file_modified")]
    event = _one_event(bus)
    assert (event.verdict, event.handed_on, event.stray) == ("handed_on", [spaced], [])


@pytest.mark.asyncio
async def test_c7_the_knight_is_dispatched_with_read_and_edit_only(
    correction_repo: Path, knight_edits: Any
) -> None:
    knight = _Knight(correction_repo, knight_edits, _TEST_FILE)
    await _run(knight, correction_repo)

    assert len(knight.options) == 1
    assert set(knight.options[0].tools) == {"Read", "Edit"}
