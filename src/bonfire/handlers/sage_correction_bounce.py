# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""Synthesizer pipeline stage handler -- auto-bounce under-marked xfail to Sage.

The ``sage_correction_bounce`` stage fires after Warrior reports a verdict
and before Bard publishes the PR. It owns three jobs:

1. Classify the warrior verdict + sage decision log via the pure-function
   :func:`bonfire.verify.classifier.classify_warrior_failure`.
2. On :attr:`bonfire.verify.ClassifierVerdict.SAGE_UNDER_MARKED`, dispatch
   a tool-restricted correction agent (``allowed_tools = frozenset({
   "Read", "Edit"})``) as the knight (tester role) to over-specify the
   under-marked xfail decorators. The sage judges; it never edits.
3. Compare the tree before and after the dispatch, hold the knight's
   changed paths to the knight card's ``writes.only`` patterns, hand the
   passing paths to Bard as ``file_modified`` artifacts (the stage commits
   nothing), and re-verify pytest. On re-verify pass:
   ``correction_verdict="corrected"``. On re-verify still-failing, or when
   no change, a stray path or an unobservable tree stops the hand-on:
   ``correction_verdict="escalated"`` + the escalation flag and a named
   reason, and the pipeline proceeds to Wizard with the bounce visible.

Every error path produces a :class:`bonfire.models.envelope.Envelope`
return value -- the handler NEVER raises (StageHandler protocol contract,
mirror :class:`bonfire.handlers.wizard.WizardHandler` lines 419-426).

The module exposes ``ROLE: AgentRole = AgentRole.SYNTHESIZER`` for
generic-vocabulary discipline. Display translation
(synthesizer -> "Sage") happens in the display layer via
``ROLE_DISPLAY[ROLE].gamified``.
"""

from __future__ import annotations

import asyncio
import contextlib
import fnmatch
import hashlib
import logging
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from bonfire.agent.cards import load_card
from bonfire.agent.roles import AgentRole
from bonfire.dispatch.card_ceiling import wrap_backend
from bonfire.dispatch.handler_runner import run_handler_dispatch
from bonfire.handlers.sage_dispatch_options import (
    SAGE_CORRECTION_ALLOWED_TOOLS,
    SageCorrectionDispatchOptions,
)
from bonfire.models.envelope import (
    META_CLASSIFIER_VERDICT,
    META_CORRECTION_CYCLES,
    META_CORRECTION_ESCALATED,
    META_CORRECTION_ESCALATION_REASON,
    META_CORRECTION_SKIPPED_REASON,
    META_CORRECTION_STRAY_PATHS,
    META_CORRECTION_VERDICT,
    META_REVIEW_VERDICT,
    Artifact,
    ErrorDetail,
    TaskStatus,
)
from bonfire.models.events import CorrectionPathsChecked

if TYPE_CHECKING:
    from bonfire.models.envelope import Envelope
    from bonfire.models.plan import StageSpec


logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Module-level role binding (generic-vocabulary discipline)
# ---------------------------------------------------------------------------

ROLE: AgentRole = AgentRole.SYNTHESIZER


# ---------------------------------------------------------------------------
# Module-scope constants
# ---------------------------------------------------------------------------

# Maximum correction cycles per pipeline run. v0.1 ships single-cycle
# correction; multi-cycle is a follow-up.
_MAX_CORRECTION_CYCLES: int = 1

# Verdict strings the handler routes on. Mirrors the StrEnum values from
# :mod:`bonfire.verify.classifier` plus the auxiliary "green" / "skipped"
# pseudo-verdicts the handler emits.
_VERDICT_SAGE_UNDER_MARKED: str = "sage_under_marked"
_VERDICT_WARRIOR_BUG: str = "warrior_bug"
_VERDICT_AMBIGUOUS: str = "ambiguous"
_VERDICT_GREEN: str = "green"
_VERDICT_NOT_NEEDED_WARRIOR_GREEN: str = "not_needed_warrior_green"

# Warrior-was-already-green skip signals. Two spellings carry the same
# routing intent: ``"green"`` (canonical classifier output) and the legacy
# ``"not_needed_warrior_green"`` from an earlier design. Treating them as
# a single set keeps ``_route_verdict`` symmetric and prevents the legacy
# spelling from silently falling through to the SAGE_UNDER_MARKED path.
_GREEN_VERDICTS: frozenset[str] = frozenset(
    {_VERDICT_GREEN, _VERDICT_NOT_NEEDED_WARRIOR_GREEN},
)
_KNOWN_VERDICTS: frozenset[str] = frozenset(
    {
        _VERDICT_SAGE_UNDER_MARKED,
        _VERDICT_WARRIOR_BUG,
        _VERDICT_AMBIGUOUS,
        _VERDICT_GREEN,
        _VERDICT_NOT_NEEDED_WARRIOR_GREEN,
    }
)

# Fail-safe error-type literals (never silently pass on unknowns).
_ERROR_UNKNOWN_VERDICT: str = "UnknownClassifierVerdict"
_ERROR_CORRECTION_EXHAUSTED: str = "sage_correction_exhausted"

# Default re-verify pytest invocation. Tuple args -- never `shell=True`.
_DEFAULT_PYTEST_ARGS: tuple[str, ...] = ("pytest",)

# Outcomes of the post-dispatch path check; also the escalation reasons
# (``tree_unobservable`` is an event verdict only when the second snapshot fails).
_PATHS_HANDED_ON: str = "handed_on"
_PATHS_NO_CORRECTION: str = "no_correction_made"
_PATHS_STRAY: str = "stray_paths"
_REASON_TREE_UNOBSERVABLE: str = "tree_unobservable"


# ---------------------------------------------------------------------------
# Frozen value types (innovation: type-driven contracts)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _CorrectionCycleOutcome:
    """Structured result of a single correction cycle.

    Carried between :py:meth:`SageCorrectionBounceHandler._run_correction_cycle`
    and the envelope-build path. why: keeping the orchestration result
    structured (instead of inlining branches in the cycle method) makes
    every status transition addressable as a single value -- testability
    via the integration suite improves and the routing logic on the
    return path stays linear.

    ``cost_usd`` carries the dollars the backend reported through
    ``backend_result.cost_usd``. Parity fix — without this field,
    ``_build_envelope_from_cycle_outcome`` returned an envelope with
    ``cost_usd = 0.0`` regardless of how much Sage actually spent, and
    the engine's per-iteration cost accumulator
    (``engine/pipeline.py:565``) under-counted ``PipelineResult.total_cost_usd``
    by every dollar Sage burned on correction cycles.
    """

    status: TaskStatus
    correction_verdict: str = ""
    cycles: int = 1
    escalated: bool = False
    error_type: str = ""
    error_message: str = ""
    escalation_reason: str = ""
    handed_on: tuple[str, ...] = ()
    stray_paths: tuple[str, ...] = ()
    cost_usd: float = 0.0


# ---------------------------------------------------------------------------
# Verdict-routing helpers (pure)
# ---------------------------------------------------------------------------


def _cycles_from_prior_results(prior_results: dict[str, Any]) -> int:
    """Read the correction-cycle counter from ``prior_results`` (string-tolerant).

    The pipeline contract types ``prior_results`` as ``dict[str, str]``
    so the counter arrives as a stringified int. Tolerant of int or str;
    parse failure -> 0.
    """
    raw = prior_results.get(META_CORRECTION_CYCLES)
    if raw is None:
        return 0
    try:
        return int(raw)
    except (ValueError, TypeError):
        return 0


def _extract_verdict_from_prior(prior_results: dict[str, Any]) -> str | None:
    """Look in ``prior_results`` for an upstream classifier verdict.

    The pipeline may set either :data:`META_CLASSIFIER_VERDICT` or (for
    historical compat with sibling stages) :data:`META_CORRECTION_VERDICT`.
    Returns the first non-empty string found, or ``None`` if neither key
    is present.
    """
    for key in (META_CLASSIFIER_VERDICT, META_CORRECTION_VERDICT):
        raw = prior_results.get(key)
        if raw:
            return str(raw)
    return None


def _warrior_reports_green(prior_results: dict[str, Any]) -> bool:
    """Detect a green warrior verdict from ``prior_results`` heuristics.

    Tolerant: if ``META_REVIEW_VERDICT == "approve"`` AND the ``warrior``
    string contains "passed" with no failure indicators, treat as green.
    Mirrors :py:func:`bonfire.handlers.steward._extract_verdict` discipline.
    """
    review = str(prior_results.get(META_REVIEW_VERDICT, "")).lower()
    warrior = str(prior_results.get("warrior", "")).lower()
    has_pass = "passed" in warrior
    has_fail = "failed" in warrior or "error" in warrior
    return review == "approve" and has_pass and not has_fail


# ---------------------------------------------------------------------------
# Tree observation (the stage watches its own tree; it never trusts a report)
# ---------------------------------------------------------------------------


def _git_output(repo: Path, *args: str) -> bytes | None:
    """Run ``git`` in ``repo`` with tuple args; ``None`` on any failure."""
    try:
        done = subprocess.run(  # noqa: S603 -- tuple args, no shell
            ("git", *args), cwd=repo, capture_output=True, check=True, timeout=60
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout


def _snapshot_tree(repo: Path) -> dict[str, str | None] | None:
    """Map every path ``git status`` lists to a content hash (``None`` if absent).

    Paths are posix and relative to the repository root. Returns ``None``
    when ``repo`` is not a git repository or git fails: the tree cannot be
    observed.
    """
    top = _git_output(repo, "rev-parse", "--show-toplevel")
    status = _git_output(repo, "status", "--porcelain", "-z", "--untracked-files=all")
    if top is None or status is None:
        return None
    root = Path(top.decode(errors="surrogateescape").strip())
    snapshot: dict[str, str | None] = {}
    entries = iter(status.decode(errors="surrogateescape").split("\0"))
    for entry in entries:
        if len(entry) < 4:
            continue
        rel = entry[3:]
        if entry[0] in "RC" or entry[1] in "RC":
            next(entries, None)  # a rename or copy is followed by its origin path
        try:
            snapshot[rel] = hashlib.sha256((root / rel).read_bytes()).hexdigest()
        except OSError:
            snapshot[rel] = None
    return snapshot


def _glob_match(pattern: tuple[str, ...], parts: tuple[str, ...]) -> bool:
    """Match path segments against glob segments; ``**`` spans zero or more folders."""
    if not pattern:
        return not parts
    head, rest = pattern[0], pattern[1:]
    if head == "**":
        if not rest:
            return bool(parts)
        return any(_glob_match(rest, parts[i:]) for i in range(len(parts) + 1))
    return bool(parts) and fnmatch.fnmatchcase(parts[0], head) and _glob_match(rest, parts[1:])


def _matches_any(path: str, patterns: tuple[str, ...]) -> bool:
    """True iff the posix ``path`` matches one of the card's ``writes.only`` globs."""
    parts = tuple(path.split("/"))
    return any(_glob_match(tuple(p.split("/")), parts) for p in patterns)


def _unobservable(cycles: int, cost_usd: float = 0.0) -> _CorrectionCycleOutcome:
    """The escalation for a tree the stage could not snapshot."""
    return _CorrectionCycleOutcome(
        status=TaskStatus.COMPLETED,
        correction_verdict="escalated",
        cycles=cycles,
        escalated=True,
        escalation_reason=_REASON_TREE_UNOBSERVABLE,
        cost_usd=cost_usd,
    )


# ---------------------------------------------------------------------------
# Handler
# ---------------------------------------------------------------------------


class SageCorrectionBounceHandler:
    """Pipeline stage handler for the synthesizer role -- auto-correction bounce.

    Constructor accepts a generous set of dependency injections so the
    Knight A spine tests (4-arg constructor) and the Knight B innovation
    tests (7-arg constructor with mocked deps) both wire cleanly.

    Every dependency is optional -- the handler degrades gracefully when
    a dep is absent (skips the correction-cycle, returns COMPLETED with
    a skip reason). The full correction cycle requires ``backend``,
    ``classifier`` and ``repo_path``; ``pytest_runner`` is needed to
    confirm the correction, and ``git_workflow`` is accepted but unused.
    """

    def __init__(
        self,
        *,
        backend: Any = None,
        classifier: Any = None,
        sage_decision_log_loader: Callable[[], str] | None = None,
        git_workflow: Any = None,
        pytest_runner: Any = None,
        config: Any = None,
        github_client: Any = None,
        repo_path: Path | None = None,
        event_bus: Any = None,
        max_cycles: int = _MAX_CORRECTION_CYCLES,
    ) -> None:
        self._backend = None if backend is None else wrap_backend(backend, bus=event_bus)
        self._classifier = classifier
        self._decision_log_loader = sage_decision_log_loader
        self._git_workflow = git_workflow
        self._pytest_runner = pytest_runner
        self._config = config
        self._github_client = github_client
        self._repo_path = repo_path
        self._event_bus = event_bus
        self._max_cycles = max_cycles

    # -- public Protocol surface ------------------------------------------

    async def handle(
        self,
        stage: StageSpec,
        envelope: Envelope,
        prior_results: dict[str, str],
    ) -> Envelope:
        """Route the sage-correction-bounce stage.

        Outer try/except wraps the entire body (StageHandler protocol
        contract: never raises). Routing is verdict-driven; the four
        possible classifier verdicts (sage_under_marked, warrior_bug,
        ambiguous, green/missing) are exhaustively handled.
        """
        try:
            cycles_in = _cycles_from_prior_results(prior_results)

            # Step 1: warrior-green short-circuit (no classification needed).
            if _warrior_reports_green(prior_results):
                return self._build_skip_envelope(
                    envelope=envelope,
                    reason="warrior_green",
                    classifier_verdict=_VERDICT_NOT_NEEDED_WARRIOR_GREEN,
                    cycles=cycles_in,
                )

            # Step 2: extract / resolve the classifier verdict. We only
            # invoke the live classifier when prior_results carries an
            # actionable warrior signal (e.g. "1 failed"); otherwise an
            # empty prior_results dict is the "no input -> skip" path.
            verdict = _extract_verdict_from_prior(prior_results)
            if (
                verdict is None
                and self._classifier is not None
                and self._has_actionable_warrior_signal(prior_results)
            ):
                verdict = self._invoke_classifier(prior_results)

            # Step 3: missing verdict -> skip-pass (pipeline must continue).
            if verdict is None or not verdict:
                return self._build_skip_envelope(
                    envelope=envelope,
                    reason="no_classifier_verdict",
                    classifier_verdict="",
                    cycles=cycles_in,
                )

            # Step 4: route on verdict (dict-dispatch keeps the four-row
            # routing on a single screen). why: dict-dispatch is the
            # canonical "wrong states unrepresentable" pattern.
            return await self._route_verdict(
                verdict=verdict,
                stage=stage,
                envelope=envelope,
                prior_results=prior_results,
                cycles_in=cycles_in,
            )

        except asyncio.CancelledError:
            # Cancellation propagates -- the handler does NOT swallow it
            # (pipeline orchestration relies on cancellation surfacing).
            raise
        except Exception as exc:  # noqa: BLE001
            return envelope.model_copy(
                update={
                    "metadata": {
                        **envelope.metadata,
                    },
                    "error": ErrorDetail(
                        error_type=type(exc).__name__,
                        message=str(exc),
                        stage_name=stage.name,
                    ),
                    "status": TaskStatus.FAILED,
                },
            )

    # -- routing / cycle ---------------------------------------------------

    @staticmethod
    def _has_actionable_warrior_signal(prior_results: dict[str, Any]) -> bool:
        """True iff ``prior_results`` carries warrior data worth classifying.

        Empty ``prior_results`` -> skip-pass; the handler must NOT
        invent a classification on no input. The signal we look for is
        any non-empty ``warrior`` key OR any ``failed``/``error`` token
        in another result field.
        """
        warrior = prior_results.get("warrior")
        if warrior:
            text = str(warrior).lower()
            return "failed" in text or "error" in text or "passed" in text
        return False

    def _invoke_classifier(self, prior_results: dict[str, Any]) -> str | None:
        """Invoke the injected classifier; return its verdict string.

        The classifier may be either:
            - a plain callable (the pure function in
              ``bonfire.verify.classifier.classify_warrior_failure``),
            - an object exposing a ``.classify`` method (mock-friendly,
              and what the integration tests inject).

        Prefer ``.classify`` when present (the integration shape); fall
        back to calling the classifier itself. Errors degrade to
        ``None`` (handler returns the skip envelope).
        """
        classify = getattr(self._classifier, "classify", None)
        if classify is None:
            classify = self._classifier
        if classify is None or not callable(classify):
            return None

        decision_log_text = ""
        if self._decision_log_loader is not None:
            with contextlib.suppress(Exception):
                decision_log_text = self._decision_log_loader() or ""

        try:
            result = classify(
                warrior_failures=(),
                sage_decision_log=decision_log_text,
                junit_xml=None,
            )
        except TypeError:
            # Fallback signature: classifier expects the warrior text.
            try:
                result = classify(prior_results.get("warrior", ""))
            except (TypeError, ValueError, AttributeError):
                logger.warning("sage_correction_bounce.classifier_invocation_failed")
                return None
        except (ValueError, AttributeError, RuntimeError):
            logger.warning("sage_correction_bounce.classifier_invocation_failed")
            return None

        # Mock-tolerant verdict extraction: result.verdict could be a
        # StrEnum, a plain string, or a MagicMock-backed attribute.
        verdict_attr = getattr(result, "verdict", None)
        if verdict_attr is None:
            return None
        return str(verdict_attr)

    async def _route_verdict(
        self,
        *,
        verdict: str,
        stage: StageSpec,
        envelope: Envelope,
        prior_results: dict[str, Any],
        cycles_in: int,
    ) -> Envelope:
        """Dispatch on the classifier verdict.

        why: dict-dispatch keeps the routing matrix to one screen. An
        if/elif chain spreads the four cases across 25+ lines and makes
        the "unknown verdict" fail-safe easy to drop on a future edit.
        """
        if verdict not in _KNOWN_VERDICTS:
            return envelope.model_copy(
                update={
                    "metadata": {
                        **envelope.metadata,
                        META_CLASSIFIER_VERDICT: verdict,
                    },
                    "error": ErrorDetail(
                        error_type=_ERROR_UNKNOWN_VERDICT,
                        message=f"Unknown classifier verdict: {verdict!r}",
                        stage_name=stage.name,
                    ),
                    "status": TaskStatus.FAILED,
                },
            )

        if verdict in _GREEN_VERDICTS:
            return self._build_skip_envelope(
                envelope=envelope,
                reason="warrior_green",
                classifier_verdict=verdict,
                cycles=cycles_in,
            )

        if verdict == _VERDICT_WARRIOR_BUG:
            return self._build_escalation_envelope(
                envelope=envelope,
                stage=stage,
                classifier_verdict=verdict,
                cycles=cycles_in,
            )

        if verdict == _VERDICT_AMBIGUOUS:
            # Ambiguous: handler marks the envelope so the gate can read
            # it and block the pipeline; no dispatch (Sage cannot fix
            # what the classifier cannot decisively name).
            return envelope.model_copy(
                update={
                    "metadata": {
                        **envelope.metadata,
                        META_CLASSIFIER_VERDICT: verdict,
                        META_CORRECTION_VERDICT: verdict,
                        META_CORRECTION_CYCLES: str(cycles_in),
                    },
                    "status": TaskStatus.COMPLETED,
                    "result": "sage_correction_bounce: ambiguous (gate blocks)",
                },
            )

        # SAGE_UNDER_MARKED: full correction cycle.
        # Cycle cap: if the upstream cycles >= max, escalate without dispatch.
        if cycles_in >= self._max_cycles:
            return self._build_escalation_envelope(
                envelope=envelope,
                stage=stage,
                classifier_verdict=verdict,
                cycles=cycles_in,
                reason="max_cycles_exhausted",
            )

        outcome = await self._run_correction_cycle(
            stage=stage,
            envelope=envelope,
            prior_results=prior_results,
            cycles_in=cycles_in,
        )
        return self._build_envelope_from_cycle_outcome(
            envelope=envelope,
            stage=stage,
            outcome=outcome,
            classifier_verdict=verdict,
        )

    async def _run_correction_cycle(  # noqa: C901
        self,
        *,
        stage: StageSpec,
        envelope: Envelope,
        prior_results: dict[str, Any],
        cycles_in: int,
    ) -> _CorrectionCycleOutcome:
        """Drive one correction cycle: snapshot -> dispatch -> path check -> re-verify.

        The knight makes the correction; the sage judges and never edits.

        Returns a structured :class:`_CorrectionCycleOutcome` so the
        envelope-build path stays linear. The cycle increments the
        counter regardless of the outcome (one pipeline run, one cycle
        billed).
        """
        cycles_out = cycles_in + 1

        # Step 1: dispatch backend (if available).
        if self._backend is None:
            return _CorrectionCycleOutcome(
                status=TaskStatus.COMPLETED,
                correction_verdict="escalated",
                cycles=cycles_out,
                escalated=True,
                escalation_reason="backend_unavailable",
                error_message="sage_correction_bounce: backend unavailable",
            )

        del prior_results  # not yet consumed in cycle body; reserved for future

        # The stage cannot tell what the knight changed without watching the
        # tree, so it dispatches nothing when it cannot observe it.
        if self._repo_path is None:
            return _unobservable(cycles_out)
        repo = self._repo_path
        before = await asyncio.to_thread(_snapshot_tree, repo)
        if before is None:
            return _unobservable(cycles_out)

        # Naming the repository root makes the backend judge that directory
        # against the operator's BONFIRE_TRUST_ROOTS, as the composition
        # root does for the dispatched stages; an empty ``cwd`` would be
        # judged as the process directory instead.
        dispatch_options = SageCorrectionDispatchOptions(
            allowed_tools=SAGE_CORRECTION_ALLOWED_TOOLS,
            role=AgentRole.TESTER.value,
            permission_mode="dontAsk",
            correction_mode=True,
            cwd=str(repo),
            max_turns=getattr(self._config, "max_turns", 10),
            max_budget_usd=getattr(self._config, "max_budget_usd", 0.0),
        )

        try:
            backend_result = await self._call_backend_execute(
                envelope=envelope,
                options=dispatch_options,
            )
        except asyncio.CancelledError:
            # Async cancellation propagates; do not silently swallow
            # (the parent pipeline relies on cancellation reaching it).
            raise
        except Exception as exc:  # noqa: BLE001
            return _CorrectionCycleOutcome(
                status=TaskStatus.FAILED,
                correction_verdict="escalated",
                cycles=cycles_out,
                escalated=True,
                error_type=type(exc).__name__,
                error_message=f"sage_correction dispatch failed: {exc}",
            )

        # Pull the cost the backend charged so the returned envelope
        # carries it (and the engine accumulator counts it). Without
        # this, the handler swallowed every dollar Sage spent.
        backend_cost = self._extract_backend_cost(backend_result)

        # Step 2: find what the knight changed, from the tree itself, and hold
        # it to the knight card's write patterns. The stage commits nothing:
        # bard stages the paths handed on and makes the one commit.
        async def announce(verdict: str, handed_on: list[str], stray: list[str]) -> None:
            if self._event_bus is not None:
                await self._event_bus.emit(
                    CorrectionPathsChecked(
                        session_id=envelope.envelope_id,
                        sequence=0,
                        stage_name=stage.name,
                        verdict=verdict,
                        handed_on=handed_on,
                        stray=stray,
                    )
                )

        after = await asyncio.to_thread(_snapshot_tree, repo)
        if after is None:
            await announce(_REASON_TREE_UNOBSERVABLE, [], [])
            return _unobservable(cycles_out, backend_cost)
        # A path listed before and absent after was restored to its committed
        # content: git no longer lists it, but it changed all the same.
        changed = sorted(
            {p for p, digest in after.items() if p not in before or before[p] != digest}
            | (before.keys() - after.keys())
        )
        patterns = load_card("knight").writes.only
        stray = [path for path in changed if not _matches_any(path, patterns)]
        if not changed:
            verdict_name, handed_on = _PATHS_NO_CORRECTION, []
        elif stray:
            verdict_name, handed_on = _PATHS_STRAY, []
        else:
            verdict_name, handed_on = _PATHS_HANDED_ON, changed
        await announce(verdict_name, handed_on, stray)
        if verdict_name != _PATHS_HANDED_ON:
            return _CorrectionCycleOutcome(
                status=TaskStatus.COMPLETED,
                correction_verdict="escalated",
                cycles=cycles_out,
                escalated=True,
                escalation_reason=verdict_name,
                stray_paths=tuple(stray),
                cost_usd=backend_cost,
            )

        # Step 3: re-verify pytest. why: pull pytest args from prior
        # warrior result if structured; else fall back to the bare
        # invocation. NEVER `shell=True`, ALWAYS tuple args.
        if self._pytest_runner is None:
            # No re-verify possible -> escalate (we cannot confirm correction).
            return _CorrectionCycleOutcome(
                status=TaskStatus.COMPLETED,
                correction_verdict="escalated",
                cycles=cycles_out,
                escalated=True,
                escalation_reason="no_rerun",
                handed_on=tuple(handed_on),
                cost_usd=backend_cost,
            )

        try:
            reverify_result = await self._call_pytest_runner(_DEFAULT_PYTEST_ARGS)
        except asyncio.CancelledError:
            raise
        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
            return _CorrectionCycleOutcome(
                status=TaskStatus.FAILED,
                correction_verdict="escalated",
                cycles=cycles_out,
                escalated=True,
                error_type=type(exc).__name__,
                error_message=f"re-verify pytest failed: {exc}",
                handed_on=tuple(handed_on),
                cost_usd=backend_cost,
            )

        returncode = self._extract_returncode(reverify_result)
        if returncode == 0:
            return _CorrectionCycleOutcome(
                status=TaskStatus.COMPLETED,
                correction_verdict="corrected",
                cycles=cycles_out,
                escalated=False,
                handed_on=tuple(handed_on),
                cost_usd=backend_cost,
            )

        return _CorrectionCycleOutcome(
            status=TaskStatus.COMPLETED,
            correction_verdict="escalated",
            cycles=cycles_out,
            escalated=True,
            escalation_reason="rerun_red",
            handed_on=tuple(handed_on),
            cost_usd=backend_cost,
        )

    # -- backend / runner adapters ----------------------------------------

    async def _call_backend_execute(
        self,
        *,
        envelope: Envelope,
        options: SageCorrectionDispatchOptions,
    ) -> Any:
        """Invoke the backend through the shared handler-dispatch helper.

        Routes through :func:`bonfire.dispatch.handler_runner.run_handler_dispatch`
        so the three ``Dispatch*`` events fire on the event bus and the
        backend's ``cost_usd`` reaches bus observers (``CostTracker``,
        ``CostLedgerConsumer``, the budget watchdog,
        ``KnowledgeIngestConsumer``). Parity fix —
        without this routing the handler-seam silently bypassed every
        observer that subscribed to the dispatch lifecycle.

        Mock-tolerant: if the injected backend has no ``.execute``
        attribute (test-double shape) but exposes ``.dispatch``, fall
        back to that legacy call shape without event emission (preserves
        the few legacy ``AsyncMock(spec=...)`` injections that elide
        ``.execute``). The protocol-conformant production backend
        always has ``.execute``.
        """
        execute_attr = getattr(self._backend, "execute", None)
        if execute_attr is not None:
            return await run_handler_dispatch(
                backend=self._backend,
                envelope=envelope,
                options=options,
                event_bus=self._event_bus,
            )
        dispatch = getattr(self._backend, "dispatch", None)
        if dispatch is not None:
            result = dispatch(envelope, options=options)
            if asyncio.iscoroutine(result):
                return await result
            return result
        raise RuntimeError("backend has neither .execute nor .dispatch")

    async def _call_pytest_runner(self, args: tuple[str, ...]) -> Any:
        """Invoke the pytest runner with sequence-of-str args (never shell).

        The test mock signature is ``pytest_runner.run(...)``. Args are
        passed positionally as a tuple. NEVER `shell=True`.
        """
        run = getattr(self._pytest_runner, "run", None)
        if run is None:
            raise RuntimeError("pytest_runner has no .run method")
        result = run(args)
        if asyncio.iscoroutine(result):
            return await result
        return result

    @staticmethod
    def _extract_backend_cost(backend_result: Any) -> float:
        """Pull a ``cost_usd`` out of the backend result (mock-tolerant).

        The protocol-conformant backend returns an :class:`Envelope`
        with ``cost_usd`` populated; mock-based tests sometimes return
        a ``MagicMock`` whose ``cost_usd`` attribute is itself a
        ``MagicMock`` (truthy but not coercible to ``float``). Degrade
        to ``0.0`` on shape mismatch so the cycle outcome envelope's
        cost stays valid (``Envelope.cost_usd`` field validator
        rejects negative + non-numeric values).
        """
        raw = getattr(backend_result, "cost_usd", None)
        if raw is None:
            return 0.0
        try:
            value = float(raw)
        except (ValueError, TypeError):
            return 0.0
        if value < 0:
            return 0.0
        return value

    @staticmethod
    def _extract_returncode(reverify_result: Any) -> int:
        """Pull a returncode out of the pytest-runner result (mock-tolerant).

        Returns ``0`` on green, ``1`` on red, or ``-1`` on shape mismatch.
        Mock-tolerant: ``MagicMock.returncode`` is itself a MagicMock; we
        coerce via ``int(...)`` and degrade to ``-1`` on failure.
        """
        rc = getattr(reverify_result, "returncode", None)
        if rc is None:
            return -1
        try:
            return int(rc)
        except (ValueError, TypeError):
            return -1

    # -- envelope builders -------------------------------------------------

    def _build_skip_envelope(
        self,
        *,
        envelope: Envelope,
        reason: str,
        classifier_verdict: str,
        cycles: int,
    ) -> Envelope:
        """Build a COMPLETED envelope on the skip path (Bardo-style merge).

        Preserves all upstream metadata; adds the skip-reason +
        classifier verdict so downstream stages can read why the bounce
        was skipped.
        """
        new_metadata: dict[str, Any] = {
            **envelope.metadata,
            META_CORRECTION_SKIPPED_REASON: reason,
            META_CORRECTION_CYCLES: str(cycles),
        }
        if classifier_verdict:
            new_metadata[META_CLASSIFIER_VERDICT] = classifier_verdict
            new_metadata[META_CORRECTION_VERDICT] = classifier_verdict
        return envelope.model_copy(
            update={
                "metadata": new_metadata,
                "status": TaskStatus.COMPLETED,
                "result": f"sage_correction_bounce: skipped ({reason})",
            },
        )

    def _build_escalation_envelope(
        self,
        *,
        envelope: Envelope,
        stage: StageSpec,
        classifier_verdict: str,
        cycles: int,
        reason: str = "warrior_bug_or_max_cycles",
    ) -> Envelope:
        """Build a COMPLETED escalation envelope (Wizard sees the bounce).

        Escalation is a successful pipeline outcome (the Wizard reviews
        the warrior failure as-is). Preserves upstream metadata; sets
        :data:`META_CORRECTION_ESCALATED` so the gate routes to warning
        severity.
        """
        del reason  # reserved for future structured logging
        new_metadata: dict[str, Any] = {
            **envelope.metadata,
            META_CLASSIFIER_VERDICT: classifier_verdict,
            META_CORRECTION_VERDICT: classifier_verdict,
            META_CORRECTION_ESCALATED: True,
            META_CORRECTION_CYCLES: str(cycles),
        }
        return envelope.model_copy(
            update={
                "metadata": new_metadata,
                "status": TaskStatus.COMPLETED,
                "result": (
                    f"sage_correction_bounce: escalated to Wizard (verdict={classifier_verdict})"
                ),
            },
        )

    def _build_envelope_from_cycle_outcome(
        self,
        *,
        envelope: Envelope,
        stage: StageSpec,
        outcome: _CorrectionCycleOutcome,
        classifier_verdict: str,
    ) -> Envelope:
        """Translate a :class:`_CorrectionCycleOutcome` into an Envelope.

        Stamps ``outcome.cost_usd`` onto the returned envelope so the
        engine's per-iteration cost accumulator
        (``engine/pipeline.py:565`` —
        ``cumulative_iteration_cost += result_env.cost_usd``) counts
        every dollar the Sage backend charged. Parity fix —
        without this stamp, ``PipelineResult.total_cost_usd``
        under-counted by every Sage correction-cycle spend.
        """
        new_metadata: dict[str, Any] = {
            **envelope.metadata,
            META_CLASSIFIER_VERDICT: classifier_verdict,
            META_CORRECTION_VERDICT: outcome.correction_verdict,
            META_CORRECTION_CYCLES: str(outcome.cycles),
        }
        if outcome.escalated:
            new_metadata[META_CORRECTION_ESCALATED] = True
        if outcome.escalation_reason:
            new_metadata[META_CORRECTION_ESCALATION_REASON] = outcome.escalation_reason
        if outcome.stray_paths:
            new_metadata[META_CORRECTION_STRAY_PATHS] = sorted(outcome.stray_paths)
        listed = {a.name for a in envelope.artifacts}
        artifacts = [
            *envelope.artifacts,
            *(
                Artifact(name=path, content="", artifact_type="file_modified")
                for path in outcome.handed_on
                if path not in listed
            ),
        ]

        if outcome.status == TaskStatus.FAILED:
            return envelope.model_copy(
                update={
                    "metadata": new_metadata,
                    "error": ErrorDetail(
                        error_type=outcome.error_type or _ERROR_CORRECTION_EXHAUSTED,
                        message=(
                            outcome.error_message
                            or "sage_correction_bounce: correction cycle failed"
                        ),
                        stage_name=stage.name,
                    ),
                    "status": TaskStatus.FAILED,
                    "cost_usd": outcome.cost_usd,
                },
            )

        result_text = (
            f"sage_correction_bounce: {outcome.correction_verdict} (cycles={outcome.cycles})"
        )
        return envelope.model_copy(
            update={
                "metadata": new_metadata,
                "status": TaskStatus.COMPLETED,
                "result": result_text,
                "cost_usd": outcome.cost_usd,
                "artifacts": artifacts,
            },
        )


# ---------------------------------------------------------------------------
# Public exports
# ---------------------------------------------------------------------------


__all__ = [
    "ROLE",
    "SageCorrectionBounceHandler",
    "SageCorrectionDispatchOptions",
]
