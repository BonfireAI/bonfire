# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""Publisher pipeline stage handler (gamified display: Bard).

Creates feature branches, stages listed artifacts, commits, verifies the
commit introduced a real diff against base, pushes, and opens pull requests.

Contract preserved from the reference implementation:

  - Stages only files from ``envelope.artifacts`` (type-filtered); empty
    artifact list -> FAILED envelope before any git call.
  - Branch is ``bonfire/fix/<slug>-<8-hex>``: slug capped at 40 chars,
    ``GitWorkflow.create_branch`` owns the ``bonfire/`` auto-prefix and
    returns the prefixed name the handler then pushes and PRs against.
  - Post-commit SHA is compared to the base SHA captured at handler entry;
    equality -> FAILED with ``error_type="no_diff_after_commit"``.
  - ``TaskStatus.COMPLETED`` enum identity is the only success marker.

Not a retry-wrapped LLM dispatcher: this handler has no ``.execute`` method
and dispatches no sub-agent. Stage-iteration retry (via
``StageSpec.max_iterations``) is the only retry layer.

The module exposes ``ROLE: AgentRole = AgentRole.PUBLISHER`` for generic-
vocabulary discipline. Display translation (publisher -> "Bard") happens in
the display layer via ``ROLE_DISPLAY[ROLE].gamified``; this module never
hardcodes the gamified name in code.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
from typing import TYPE_CHECKING, Any

from bonfire.agent.roles import AgentRole
from bonfire.git.workflow import CommitUnreadableError
from bonfire.models.envelope import (
    META_PR_NUMBER,
    META_PR_URL,
    ErrorDetail,
    TaskStatus,
)
from bonfire.models.events import GitCommitCreated

if TYPE_CHECKING:
    from bonfire.models.config import PipelineConfig
    from bonfire.models.envelope import Envelope
    from bonfire.models.plan import StageSpec

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Module-level role binding (generic-vocabulary discipline)
# ---------------------------------------------------------------------------

ROLE: AgentRole = AgentRole.PUBLISHER

# ---------------------------------------------------------------------------
# Module-scope constants
# ---------------------------------------------------------------------------

_SLUG_MAX_LEN: int = 40
#: Hex id length. The release gate greps branches against
#: ``^bonfire/fix/[a-z0-9-]+-[0-9a-f]{8}$``; a longer id reads as "no PR opened".
_SLUG_ID_LEN: int = 8
_SLUG_RE: re.Pattern[str] = re.compile(r"[^a-z0-9]+")
_SLUG_FALLBACK: str = "task"

#: Second branch segment: the kind of change, not the stage name. The gate,
#: the operator docs and the runner prompt all specify "fix";
#: ``GitWorkflow.create_branch`` supplies the leading ``bonfire/``.
_BRANCH_KIND: str = "fix"

_FILE_ARTIFACT_TYPES: frozenset[str] = frozenset(
    {"file_written", "file_modified"},
)

# Metadata keys. When the authoritative META_* constants land in
# ``bonfire.models.envelope`` they will hold these exact string values,
# which makes the xfail'd tests flip GREEN automatically.
_META_BRANCH: str = "bard_branch"
_META_BASE_SHA: str = "bard_base_sha"
_META_COMMIT_SHA: str = "bard_commit_sha"
_META_STAGED_FILES: str = "bard_staged_files"
_META_STAGING_FAILURE_REASON: str = "bard_staging_failure_reason"


# ---------------------------------------------------------------------------
# Module-scope helpers
# ---------------------------------------------------------------------------


def _slugify_task(task: str, envelope_id: str) -> str:
    """Build a deterministic, collision-resistant branch slug.

    Pure (no I/O, no ``self``). Final length bound:
    ``_SLUG_MAX_LEN + 1 + _SLUG_ID_LEN`` = 53 chars. Empty-after-sanitization
    falls back to ``_SLUG_FALLBACK`` ("task") so the slug never begins with
    the id suffix alone.
    """
    sanitized = _SLUG_RE.sub("-", task.lower()).strip("-")
    truncated = sanitized[:_SLUG_MAX_LEN].rstrip("-")
    if not truncated:
        truncated = _SLUG_FALLBACK
    return f"{truncated}-{envelope_id[:_SLUG_ID_LEN]}"


def _failed(
    envelope: Envelope,
    stage: StageSpec,
    *,
    metadata: dict[str, Any],
    error_type: str,
    message: str,
) -> Envelope:
    """Build the FAILED envelope every refusal path in this handler returns.

    *metadata* is layered over ``envelope.metadata``, which is what each
    inlined ``model_copy`` did by hand.
    """
    return envelope.model_copy(
        update={
            "metadata": {**envelope.metadata, **metadata},
            "error": ErrorDetail(
                error_type=error_type,
                message=message,
                stage_name=stage.name,
            ),
            "status": TaskStatus.FAILED,
        },
    )


def _partial_metadata(
    *,
    branch_name: str | None,
    base_sha: str | None,
    commit_sha: str | None,
    staged_paths: list[str],
) -> dict[str, Any]:
    """Carry forward whatever the run got far enough to learn before it threw."""
    partial: dict[str, Any] = {}
    if branch_name is not None:
        partial[_META_BRANCH] = branch_name
    if base_sha is not None:
        partial[_META_BASE_SHA] = base_sha
    if commit_sha is not None:
        partial[_META_COMMIT_SHA] = commit_sha
        partial[_META_STAGED_FILES] = json.dumps(staged_paths)
    return partial


# ---------------------------------------------------------------------------
# Handler
# ---------------------------------------------------------------------------


class BardHandler:
    """Pipeline stage handler for the publisher role.

    Stages typed artifacts from the envelope, opens a feature branch,
    commits with a diff check, pushes, and opens a pull request. Not an
    LLM caller.
    """

    def __init__(
        self,
        *,
        git_workflow: Any,
        github_client: Any,
        event_bus: Any,
        base_branch: str = "main",
        config: PipelineConfig | None = None,
    ) -> None:
        # ``base_branch`` default is ``"main"`` (modern OSS convention; GitHub
        # default since 2020). Repos still on ``master`` should pass
        # ``base_branch="master"`` explicitly at construction. A future
        # enhancement may auto-detect via ``git symbolic-ref
        # refs/remotes/origin/HEAD`` and fall back to ``"main"`` -- deferred
        # because async-detection-at-construction would change the handler's
        # sync constructor contract.
        self._git_workflow = git_workflow
        self._github_client = github_client
        self._base_branch = base_branch
        # ``config`` is accepted and stored but not yet consumed by the
        # handler body: it is held so future policy (retry caps, PR
        # templating) can read it without a constructor churn.
        self._config = config
        if event_bus is None:
            raise TypeError("BardHandler needs an event_bus; a commit must never land unlogged")
        self._event_bus = event_bus

    async def _announce_commit(self, envelope: Envelope, sha: str) -> None:
        """Log the commit on the bus; ``sha`` is ``"unknown"`` when it cannot be read."""
        try:
            await self._event_bus.emit(
                GitCommitCreated(
                    session_id=envelope.envelope_id,
                    sequence=0,
                    sha=sha,
                    message=envelope.task,
                )
            )
        except Exception:
            logger.exception("could not emit the commit event for commit %s", sha)
            raise

    async def _create_branch(self, branch_name: str) -> str | None:
        """Create *branch_name*; ``None`` reports an "already exists" collision.

        Takes the created name back rather than assuming it: ``create_branch``
        owns the ``bonfire/`` prefix, and push/PR head/metadata must all name
        the ref that actually exists. Every other ``RuntimeError`` propagates.
        """
        try:
            created = await self._git_workflow.create_branch(branch_name)
            if not isinstance(created, str) or not created:
                # Falling back to the requested name IS the original
                # defect: it lacks the prefix, so the ref would not exist.
                raise RuntimeError(
                    "create_branch did not return the branch it created "
                    f"(got {created!r}); cannot determine the ref to push."
                )
        except RuntimeError as branch_exc:
            if "already exists" in str(branch_exc):
                return None
            raise
        return created

    async def handle(
        self,
        stage: StageSpec,
        envelope: Envelope,
        prior_results: dict[str, str],
    ) -> Envelope:
        """Stage artifacts, open a branch, commit with a diff check, and PR it."""
        base_sha: str | None = None
        branch_name: str | None = None
        commit_sha: str | None = None
        staged_paths: list[str] = []

        try:
            # 1. Derive staged paths from typed artifacts.
            staged_paths = [
                a.name for a in envelope.artifacts if a.artifact_type in _FILE_ARTIFACT_TYPES
            ]

            # 2. Empty-artifacts precondition: fail BEFORE any git call.
            if not staged_paths:
                return _failed(
                    envelope,
                    stage,
                    metadata={_META_STAGING_FAILURE_REASON: "empty_artifacts"},
                    error_type="empty_artifacts",
                    message=(
                        "BardHandler refused to commit: envelope.artifacts "
                        "contains no file_written/file_modified entries. "
                        f"envelope_id={envelope.envelope_id}, stage={stage.name}."
                    ),
                )

            # 3. Capture base SHA at entry -- before any branch-moving operation.
            base_sha = await self._git_workflow.rev_parse(self._base_branch)

            # 4. Build branch name (no leading "bonfire/" -- create_branch adds it).
            branch_name = f"{_BRANCH_KIND}/{_slugify_task(envelope.task, envelope.envelope_id)}"

            # 5. Create branch; structured error on collision.
            created = await self._create_branch(branch_name)
            if created is None:
                return _failed(
                    envelope,
                    stage,
                    metadata={
                        _META_BRANCH: branch_name,
                        _META_BASE_SHA: base_sha,
                        _META_STAGING_FAILURE_REASON: "branch_collision",
                    },
                    error_type="branch_collision",
                    message=(
                        f"Branch {branch_name!r} already exists; refusing to rewrite history."
                    ),
                )
            branch_name = created

            # 6. Stage + commit. Returns full HEAD SHA.
            try:
                commit_sha = await self._git_workflow.commit(
                    envelope.task,
                    paths=staged_paths,
                )
            except CommitUnreadableError:
                # The commit landed; log it, then fail without pushing.
                with contextlib.suppress(Exception):  # logged by _announce_commit
                    await self._announce_commit(envelope, "unknown")
                raise

            # 7. Post-commit assert: did the commit actually introduce a diff?
            if commit_sha == base_sha:
                return _failed(
                    envelope,
                    stage,
                    metadata={
                        _META_BRANCH: branch_name,
                        _META_BASE_SHA: base_sha,
                        _META_COMMIT_SHA: commit_sha,
                        _META_STAGED_FILES: json.dumps(staged_paths),
                        _META_STAGING_FAILURE_REASON: "no_diff_after_commit",
                    },
                    error_type="no_diff_after_commit",
                    message=(
                        f"BardHandler detected phantom commit: HEAD SHA "
                        f"{commit_sha} equals base ({self._base_branch}) "
                        f"SHA {base_sha}. No changes were introduced -- "
                        "refusing to push or open PR."
                    ),
                )

            await self._announce_commit(envelope, commit_sha)

            # 8. Push (keyword-only branch arg -- GitWorkflow.push signature).
            await self._git_workflow.push(branch=branch_name)

            # 9. Open PR.
            pr_info = await self._github_client.create_pr(
                envelope.task,
                branch_name,
                self._base_branch,
            )

            # 10. Happy-path envelope.
            new_metadata = {
                **envelope.metadata,
                _META_BRANCH: branch_name,
                _META_BASE_SHA: base_sha,
                _META_COMMIT_SHA: commit_sha,
                _META_STAGED_FILES: json.dumps(staged_paths),
                META_PR_NUMBER: str(pr_info.number),
                META_PR_URL: pr_info.url,
            }
            return envelope.model_copy(
                update={
                    "metadata": new_metadata,
                    "status": TaskStatus.COMPLETED,
                    "result": f"PR #{pr_info.number}: {pr_info.url}",
                },
            )

        except Exception as exc:  # noqa: BLE001
            return _failed(
                envelope,
                stage,
                metadata=_partial_metadata(
                    branch_name=branch_name,
                    base_sha=base_sha,
                    commit_sha=commit_sha,
                    staged_paths=staged_paths,
                ),
                error_type=type(exc).__name__,
                message=str(exc),
            )
