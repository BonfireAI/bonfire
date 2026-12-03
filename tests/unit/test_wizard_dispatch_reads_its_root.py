# SPDX-License-Identifier: Apache-2.0
"""The reviewer's dispatch carries the project root as its working directory.

The SDK backend hands ``DispatchOptions.cwd`` to the pre-exec hook as the
project root, and read containment denies every Read, Grep and Glob when that
root is absent. A reviewer dispatched with an empty ``cwd`` therefore cannot
read a single file of the tree it was asked to review.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from bonfire.dispatch.sdk_backend import DISPATCH_RULES_ENV, ClaudeSDKBackend
from bonfire.dispatch.security_hooks import build_preexec_hook
from bonfire.handlers.wizard import WizardHandler
from bonfire.models.config import PipelineConfig
from bonfire.models.envelope import META_PR_NUMBER, Envelope
from bonfire.models.plan import StageSpec
from bonfire.protocols import DispatchOptions


class _CapturingBackend:
    """Backend that records the DispatchOptions it was handed."""

    def __init__(self) -> None:
        self.captured_options: DispatchOptions | None = None

    async def execute(self, envelope: Envelope, *, options: Any) -> Envelope:
        self.captured_options = options
        return envelope.with_result(result="<verdict>APPROVE</verdict>", cost_usd=0.0)

    async def health_check(self) -> bool:
        return True


class _QuietGH:
    async def get_pr_diff(self, number: int) -> str:
        return ""

    async def get_pr_files(self, number: int) -> list[dict]:
        return [{"path": "src/a.py", "additions": 1, "deletions": 0}]

    async def post_review(self, number: int, body: str, *, event: str) -> None:
        return None


def _dispatched_options(project_root: Path | None) -> DispatchOptions:
    backend = _CapturingBackend()
    kwargs: dict[str, Any] = {
        "github_client": _QuietGH(),
        "backend": backend,
        "config": PipelineConfig(tier="pro", model="claude-opus-4-7", max_budget_usd=5.0),
    }
    if project_root is not None:
        kwargs["project_root"] = project_root
    handler = WizardHandler(**kwargs)
    stage = StageSpec(name="wizard", agent_name="wizard", role="reviewer")
    envelope = Envelope(task="Review PR", metadata={META_PR_NUMBER: "1"})
    asyncio.run(handler.handle(stage, envelope, {}))
    assert backend.captured_options is not None, (
        "the reviewer handler never reached the backend, so no dispatch options exist to check"
    )
    return backend.captured_options


def _read(options: DispatchOptions, file_path: Path) -> dict:
    # The hook the SDK backend installs, given the root the backend derives from cwd.
    hook = build_preexec_hook(options.security_hooks, project_root=options.cwd)
    return asyncio.run(
        hook(
            {
                "hook_event_name": "PreToolUse",
                "tool_name": "Read",
                "tool_input": {"file_path": str(file_path)},
            },
            "tool-use-id",
            {},
        )
    )


def _denied(result: dict) -> bool:
    return result.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"


def test_dispatch_cwd_is_the_handlers_project_root(tmp_path: Path) -> None:
    options = _dispatched_options(tmp_path)
    assert options.cwd == str(tmp_path), (
        f"the reviewer dispatched with cwd={options.cwd!r}; it must carry its "
        f"project_root {str(tmp_path)!r}, or read containment denies every read"
    )


def test_reviewer_may_read_a_file_inside_its_project_root(tmp_path: Path) -> None:
    target = tmp_path / "src" / "a.py"
    target.parent.mkdir()
    target.write_text("x = 1\n")
    options = _dispatched_options(tmp_path)
    result = _read(options, target)
    assert not _denied(result), (
        f"a Read of {target} inside the reviewer's own project root was denied "
        f"(dispatch cwd={options.cwd!r}): {result}"
    )


def test_reviewer_is_still_denied_a_file_outside_its_project_root(
    tmp_path: Path, tmp_path_factory: Any
) -> None:
    outside = tmp_path_factory.mktemp("outside") / "secret.txt"
    outside.write_text("not for a remote model\n")
    options = _dispatched_options(tmp_path)
    assert _denied(_read(options, outside)), (
        f"a Read of {outside}, outside the project root {tmp_path}, was allowed"
    )


def test_the_hook_the_sdk_backend_installs_contains_reads_to_the_project_root(
    tmp_path: Path, tmp_path_factory: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Through the real backend: its own cwd-to-project_root handoff is under test.
    built: list[dict[str, Any]] = []

    class _RecordedOptions:
        def __init__(self, **kwargs: Any) -> None:
            built.append(kwargs)

    async def _query(*, prompt: str = "", options: Any = None) -> AsyncIterator[None]:
        if False:  # pragma: no cover
            yield None

    monkeypatch.delenv(DISPATCH_RULES_ENV, raising=False)
    monkeypatch.setattr("bonfire.dispatch.sdk_backend.ClaudeAgentOptions", _RecordedOptions)
    monkeypatch.setattr("bonfire.dispatch.sdk_backend.query", _query)
    inside = tmp_path / "src" / "a.py"
    inside.parent.mkdir()
    inside.write_text("x = 1\n")
    outside = tmp_path_factory.mktemp("outside") / "secret.txt"
    outside.write_text("not for a remote model\n")

    handler = WizardHandler(
        github_client=_QuietGH(),
        backend=ClaudeSDKBackend(),
        config=PipelineConfig(tier="pro", model="claude-opus-4-7", max_budget_usd=5.0),
        project_root=tmp_path,
    )
    stage = StageSpec(name="wizard", agent_name="wizard", role="reviewer")
    envelope = Envelope(task="Review PR", metadata={META_PR_NUMBER: "1"})
    asyncio.run(handler.handle(stage, envelope, {}))
    assert len(built) == 1, f"the SDK backend built {len(built)} options objects; expected one"
    hooks = built[0].get("hooks")
    assert hooks is not None, "the SDK backend installed no hooks on the reviewer's dispatch"
    hook = hooks["PreToolUse"][0].hooks[0]

    def read(path: Path) -> dict:
        event = {
            "hook_event_name": "PreToolUse",
            "tool_name": "Read",
            "tool_input": {"file_path": str(path)},
        }
        return asyncio.run(hook(event, "tool-use-id", {}))

    allowed = read(inside)
    assert not _denied(allowed), (
        f"the installed hook denied a Read of {inside} inside the project root "
        f"(options cwd={built[0].get('cwd')!r}): {allowed}"
    )
    assert _denied(read(outside)), (
        f"the installed hook allowed a Read of {outside}, outside the project root {tmp_path}"
    )


def test_reviewer_without_a_project_root_dispatches_with_no_cwd() -> None:
    # Fail closed: no root supplied means no cwd, and the hook then denies reads.
    options = _dispatched_options(None)
    assert options.cwd == "", (
        f"a reviewer given no project_root dispatched with cwd={options.cwd!r}; "
        "it must stay empty so read containment keeps failing closed"
    )
