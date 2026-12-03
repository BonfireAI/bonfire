"""Bard announces its commit: case C8 of the correction lands contract.

Bard is the only stage that commits, so the ``git.commit_created`` event is its
to emit, after the post commit diff check passes and before the push.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from bonfire.models.envelope import Artifact, Envelope, TaskStatus
from bonfire.models.plan import StageSpec

_BASE_SHA = "a" * 40
_COMMIT_SHA = "b" * 40


class _FakeGitWorkflow:
    """Only methods ``GitWorkflow`` defines; every call lands in the shared log."""

    def __init__(self, log: list[Any], *, commit_sha: str) -> None:
        self.log = log
        self._commit_sha = commit_sha

    async def rev_parse(self, ref: str) -> str:
        self.log.append("rev_parse")
        return _BASE_SHA

    async def create_branch(self, name: str) -> str:
        self.log.append("create_branch")
        return f"bonfire/{name}"

    async def commit(self, message: str, *, paths: list[str] | None = None) -> str:
        self.log.append("commit")
        return self._commit_sha

    async def push(self, *, remote: str = "origin", branch: str | None = None) -> None:
        self.log.append("push")


class _UnreadableCommit(_FakeGitWorkflow):
    """The commit lands but its sha cannot be read back."""

    async def commit(self, message: str, *, paths: list[str] | None = None) -> str:
        from bonfire.git.workflow import CommitUnreadableError

        self.log.append("commit")
        raise CommitUnreadableError("git rev-parse failed (exit 128)")


class _FakeGitHub:
    async def create_pr(self, title: str, head: str, base: str) -> SimpleNamespace:
        return SimpleNamespace(number=7, url="https://example.invalid/pull/7")


class _Bus:
    def __init__(self, log: list[Any]) -> None:
        self.log = log

    async def emit(self, event: Any) -> None:
        self.log.append(event)


def _bard(git: Any, bus: Any) -> Any:
    from bonfire.handlers.bard import BardHandler

    params = inspect.signature(BardHandler.__init__).parameters
    assert "event_bus" in params, "BardHandler.__init__ takes no event_bus; bard cannot emit"
    return BardHandler(git_workflow=git, github_client=_FakeGitHub(), event_bus=bus)


def _stage() -> StageSpec:
    return StageSpec(name="bard", agent_name="bard", role="publisher", handler_name="bard")


def _envelope() -> Envelope:
    return Envelope(
        task="correct the marks",
        artifacts=[Artifact(name="tests/test_mod.py", content="", artifact_type="file_modified")],
    )


def _commit_events(log: list[Any]) -> list[Any]:
    return [e for e in log if getattr(e, "event_type", "") == "git.commit_created"]


def test_the_fake_offers_only_what_git_workflow_has() -> None:
    from bonfire.git.workflow import GitWorkflow

    for name in ("rev_parse", "create_branch", "commit", "push"):
        assert hasattr(GitWorkflow, name), f"GitWorkflow has no {name}; the fake must not either"


@pytest.mark.asyncio
async def test_c8_bard_emits_one_commit_event_before_the_push() -> None:
    log: list[Any] = []
    envelope = _envelope()
    bard = _bard(_FakeGitWorkflow(log, commit_sha=_COMMIT_SHA), _Bus(log))

    result = await bard.handle(_stage(), envelope, {})

    assert result.status == TaskStatus.COMPLETED, result.error
    events = _commit_events(log)
    assert len(events) == 1, f"expected one git.commit_created event, got {len(events)}"
    event = events[0]
    assert event.sha == _COMMIT_SHA
    assert event.message == envelope.task
    assert event.session_id == envelope.envelope_id
    assert log.index(event) < log.index("push"), "the commit is announced before the push"


@pytest.mark.asyncio
async def test_c8_no_commit_event_when_the_diff_check_fails() -> None:
    log: list[Any] = []
    bard = _bard(_FakeGitWorkflow(log, commit_sha=_BASE_SHA), _Bus(log))

    result = await bard.handle(_stage(), _envelope(), {})

    assert result.status == TaskStatus.FAILED
    assert _commit_events(log) == [], "a phantom commit is not announced"
    assert "push" not in log


def test_c8_the_composition_gives_bard_the_bus(tmp_path: Path) -> None:
    from bonfire.engine.composition import build_default_handlers

    bus = object()
    handlers = build_default_handlers(
        project_root=tmp_path,
        backend=object(),
        bus=bus,
        config=object(),
        settings=object(),
        repo_slug="owner/repo",
    )

    assert getattr(handlers["bard"], "_event_bus", None) is bus, (
        "build_default_handlers must pass event_bus=bus to BardHandler"
    )


# A commit never lands without a log entry: R4 to R7.


def test_r4_bard_without_a_bus_is_refused() -> None:
    from bonfire.handlers.bard import BardHandler

    with pytest.raises(TypeError):
        BardHandler(
            git_workflow=_FakeGitWorkflow([], commit_sha=_COMMIT_SHA), github_client=_FakeGitHub()
        )


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(("git", *args), cwd=repo, check=True, capture_output=True, text=True)
    return done.stdout.strip()


@pytest.mark.asyncio
async def test_r5_a_commit_whose_sha_cannot_be_read_raises_commit_unreadable(
    correction_repo: Path, knight_edits: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import bonfire.git.workflow as workflow
    from bonfire.git.workflow import CommitUnreadableError

    assert issubclass(CommitUnreadableError, RuntimeError)
    # GitWorkflow.commit passes no identity, so the repository carries its own.
    _git(correction_repo, "config", "user.name", "bonfire-test")
    _git(correction_repo, "config", "user.email", "test@example.invalid")
    _git(correction_repo, "config", "commit.gpgsign", "false")
    head = _git(correction_repo, "rev-parse", "HEAD")
    knight_edits(correction_repo, "tests/test_mod.py")

    real = workflow._run_git

    async def rev_parse_fails(repo_path: Path, *args: str, **kwargs: Any) -> str:
        if args and args[0] == "rev-parse":
            raise RuntimeError("git rev-parse failed (exit 128)")
        return await real(repo_path, *args, **kwargs)

    monkeypatch.setattr(workflow, "_run_git", rev_parse_fails)

    with pytest.raises(CommitUnreadableError):
        await workflow.GitWorkflow(correction_repo).commit("land it", paths=["tests/test_mod.py"])
    assert _git(correction_repo, "rev-parse", "HEAD") != head, "the commit itself must land"


@pytest.mark.asyncio
async def test_r6_an_unreadable_commit_is_still_logged_and_not_pushed() -> None:
    log: list[Any] = []
    envelope = _envelope()
    result = await _bard(_UnreadableCommit(log, commit_sha=_COMMIT_SHA), _Bus(log)).handle(
        _stage(), envelope, {}
    )

    events = _commit_events(log)
    assert len(events) == 1, f"a landed commit must be logged once, got {len(events)} events"
    assert (events[0].sha, events[0].message) == ("unknown", envelope.task)
    assert result.status == TaskStatus.FAILED
    assert result.error is not None
    assert result.error.error_type == "CommitUnreadableError"
    assert "push" not in log


@pytest.mark.asyncio
async def test_r7_a_cancel_after_the_commit_keeps_its_log_entry() -> None:
    class _PushHangs(_FakeGitWorkflow):
        async def push(self, *, remote: str = "origin", branch: str | None = None) -> None:
            self.log.append("push")
            await asyncio.Event().wait()

    log: list[Any] = []
    task = asyncio.create_task(
        _bard(_PushHangs(log, commit_sha=_COMMIT_SHA), _Bus(log)).handle(_stage(), _envelope(), {})
    )
    for _ in range(1000):
        if "push" in log:
            break
        await asyncio.sleep(0)
    assert "push" in log, "the handle never reached the push"
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert len(_commit_events(log)) == 1


# R8 to R10: a bus that is absent or down never leaves a commit unlogged.


class _DownBus:
    async def emit(self, event: Any) -> None:
        raise RuntimeError("bus down")


def _error_records(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        r.getMessage()
        for r in caplog.records
        if r.name == "bonfire.handlers.bard" and r.levelno >= logging.ERROR
    ]


def test_r8_bard_with_event_bus_none_is_refused() -> None:
    from bonfire.handlers.bard import BardHandler

    with pytest.raises(TypeError):
        BardHandler(
            git_workflow=_FakeGitWorkflow([], commit_sha=_COMMIT_SHA),
            github_client=_FakeGitHub(),
            event_bus=None,
        )


@pytest.mark.asyncio
async def test_r9_a_bus_that_fails_leaves_an_error_record_naming_the_sha(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.ERROR, logger="bonfire.handlers.bard")
    log: list[Any] = []

    result = await _bard(_FakeGitWorkflow(log, commit_sha=_COMMIT_SHA), _DownBus()).handle(
        _stage(), _envelope(), {}
    )

    records = _error_records(caplog)
    assert any(_COMMIT_SHA in m and "emit" in m.lower() for m in records), (
        f"no ERROR record from bonfire.handlers.bard names {_COMMIT_SHA} and the failed emit: "
        f"{records}"
    )
    assert result.status == TaskStatus.FAILED
    assert "push" not in log


@pytest.mark.asyncio
async def test_r10_a_bus_that_fails_on_an_unreadable_commit_keeps_the_commit_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.ERROR, logger="bonfire.handlers.bard")
    log: list[Any] = []

    result = await _bard(_UnreadableCommit(log, commit_sha=_COMMIT_SHA), _DownBus()).handle(
        _stage(), _envelope(), {}
    )

    records = _error_records(caplog)
    assert any("unknown" in m and "emit" in m.lower() for m in records), (
        f"no ERROR record from bonfire.handlers.bard names sha 'unknown' and the failed emit: "
        f"{records}"
    )
    assert result.status == TaskStatus.FAILED
    assert result.error is not None
    assert result.error.error_type == "CommitUnreadableError", (
        "the bus failure must not replace the commit's own error"
    )
    assert "push" not in log
