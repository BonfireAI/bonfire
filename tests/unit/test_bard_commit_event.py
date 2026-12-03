"""Bard announces its commit: case C8 of the correction lands contract.

Bard is the only stage that commits, so the ``git.commit_created`` event is its
to emit, after the post commit diff check passes and before the push.
"""

from __future__ import annotations

import inspect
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
