# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""The composition root — what a real ``bonfire`` invocation is actually wired to.

Every other module in Bonfire takes its collaborators by keyword argument, so
every other module can be unit-tested against fakes. That is good design, and
it leaves exactly one thing untested: the place where the real objects are
finally chosen. This module is that place, and it is written to be called by
tests, not merely by ``main``.

What ``PipelineEngine`` does when an argument is omitted
-------------------------------------------------------
The engine's constructor defaults are all permissive, because a test that
cares about the DAG should not have to supply a gate registry. The costs of
those defaults land on whoever forgets them in production:

``handlers``
    Defaults to ``{}``. Any stage carrying a ``handler_name`` fails with
    ``Unknown handler: <name>``. ``standard_build`` has five such stages, so
    the pipeline dies at the first one.

``gate_registry``
    Defaults to ``{}``. A gate named by a stage but absent from the registry
    raises ``UnknownGateError`` when the stage is reached, so an empty registry
    disables quality control loudly rather than reporting every stage as passed.

``tool_policy``
    Defaults to ``None``, which the engine turns into an empty tool list for
    every role. Dispatched agents get no Read, no Write, no Bash.

``project_root``
    Defaults to ``None``, which the engine renders as ``cwd=""``. The SDK
    backend resolves an empty ``cwd`` to the process directory and judges it
    like any other against the operator's ``BONFIRE_TRUST_ROOTS``, so
    ``CLAUDE.md`` and ``.claude/settings.json`` load only from trusted roots.

Which consumers are subscribed, and which are deliberately not
-------------------------------------------------------------
``CostLedgerConsumer``, ``SessionLoggerConsumer`` and ``CostTracker`` are wired:
each needs only the bus, the settings and the plan, and each leaves an effect a
caller can observe (a ledger row, a JSONL event log, a budget-warning event).

Three consumers exist and are deliberately NOT wired here:

``DisplayConsumer``
    Writes to a callback, which is a presentation choice this layer does not
    own. Its ``PipelineCompleted`` / ``PipelineFailed`` / ``QualityFailed``
    messages restate the summary ``cli/commands/run.py`` already prints, so
    subscribing it by default double-prints the end of every run.

``KnowledgeIngestConsumer``
    Needs a ``VaultBackend``. The default from ``get_vault_backend()`` is
    ``InMemoryVaultBackend``, which is discarded at process exit -- ingest with
    no observable effect. The backends that do persist are opt-in
    (``sqlite``), or pull an optional dependency and a local Ollama server
    (``lancedb``), which is not something a stranger's first run should trigger.

``XPConsumer``
    Needs a tracker and a calculator this root does not build, and nothing in
    the CLI reads XP state back, so wiring it would produce no observable
    effect either.

Nothing here is clever. The point is that it exists, that it is one function,
and that ``tests/integration/test_composition_root.py`` calls *this* code
rather than a stand-in for it.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from bonfire.engine import gates as _gates
from bonfire.engine.gate_state import PytestSuiteProbe

if TYPE_CHECKING:
    from bonfire.dispatch.tool_policy import ToolPolicy
    from bonfire.engine.pipeline import PipelineEngine
    from bonfire.events.bus import EventBus
    from bonfire.models.config import BonfireSettings, PipelineConfig
    from bonfire.models.plan import WorkflowPlan
    from bonfire.protocols import AgentBackend, QualityGate, StageHandler

__all__ = [
    "PipelineWiringError",
    "build_default_engine",
    "build_default_gates",
    "build_default_handlers",
    "resolve_project_root",
    "validate_plan_wiring",
]


class PipelineWiringError(RuntimeError):
    """A plan names a handler or a gate that the engine was not given.

    Raised *before* the engine runs, so the operator is told which name is
    missing instead of paying for the stages that precede the discovery.

    The engine now refuses both a missing handler and a missing gate, so this
    is no longer the only thing standing between a typo and a green run. It is
    still the cheapest: the engine's refusal arrives at the stage that names
    the missing wiring, and every stage before it has already been billed.
    """


# ---------------------------------------------------------------------------
# Environment discovery
# ---------------------------------------------------------------------------


def resolve_project_root(start: Path | None = None) -> Path:
    """Return the repository root containing *start* (default: the cwd).

    Walks upward looking for a ``.git`` entry, accepting a file as well as a
    directory: linked work trees and submodules write ``.git`` as a file
    containing a ``gitdir:`` pointer, and treating those as "not a repository"
    would silently pick the wrong root inside exactly the setups this project
    is developed in.

    Deliberately no subprocess. Shelling out to ``git rev-parse`` would make
    the security-relevant answer depend on ``git`` being installed and on
    ``PATH``, and the fallback below would then fire for reasons that have
    nothing to do with where the user is.

    Falls back to the resolved *start* directory when no ``.git`` is found.
    The fallback still returns a concrete path: the property this feeds is
    that ``project_root`` is *non-empty*, and a directory that is merely
    un-versioned is not thereby trustworthy.
    """
    base = (start or Path.cwd()).resolve()
    for candidate in (base, *base.parents):
        if (candidate / ".git").exists():
            return candidate
    return base


class UnconfiguredGitHubClient:
    """Stands in for :class:`~bonfire.github.client.GitHubClient` with no remote.

    Every attribute access returns a coroutine function that raises. The
    alternative — substituting ``MockGitHubClient`` — would let a pipeline
    report that it opened and merged a pull request that never existed, which
    is precisely the failure mode this change is here to remove. Refusing
    loudly at the call site keeps the handler's own error path (a ``FAILED``
    envelope naming the cause) intact.
    """

    def __init__(self, reason: str) -> None:
        self._reason = reason

    def __getattr__(self, name: str) -> Any:
        async def _refuse(*_args: Any, **_kwargs: Any) -> Any:
            raise RuntimeError(
                f"GitHub operation {name!r} is unavailable: {self._reason}. "
                "Run bonfire from a clone with an 'origin' remote, or wire a "
                "GitHub client explicitly."
            )

        return _refuse


# ---------------------------------------------------------------------------
# Registries
# ---------------------------------------------------------------------------


def build_default_gates(
    *,
    budget_usd: float | None = None,
    project_root: Path | None = None,
    suite_root: Path | None = None,
    suite_command: tuple[str, ...] = (),
) -> dict[str, QualityGate]:
    """Return the built-in gate registry, keyed by the name plans use.

    The keys are the strings that appear in ``StageSpec.gates``. They are also
    the ``gate_name`` each gate stamps onto its own :class:`GateResult`, and
    ``test_composition_root.py`` asserts that correspondence rather than
    trusting this dict — a registry that files ``TestPassGate`` under
    ``"verification"`` would otherwise pass every structural check while
    reporting the wrong gate in every failure message.

    ``project_root`` is the collaborator the three suite-backed gates need:
    it is where their pytest observation runs. Omitting it does not produce
    permissive gates — it produces gates that raise
    ``GateStateUnavailableError`` when evaluated, because a gate with no way
    to see the tests must fail loudly rather than wave the run through.

    ``suite_root`` and ``suite_command`` aim that probe somewhere other than
    the repository root under Bonfire's own interpreter. Both default to the
    shipped behaviour, so a caller that passes neither gets exactly what it
    got before.

    They exist because the defaults are wrong for a monorepo whose apps each
    carry their own virtual environment. Measured on such a tree:
    the repository root collects an unrelated template directory, and
    Bonfire's interpreter cannot import the app's own dependencies, so pytest
    exits 2 on a collection crash. Exit 2 is not a red — ``RedPhaseGate`` and
    ``VerificationGate`` both refuse to read it as either verdict — so all
    three suite-backed gates stop being able to OBSERVE rather than merely
    failing. A gate that cannot pass reports a verdict; a gate that cannot
    observe halts the run.
    """
    probe = (
        PytestSuiteProbe(
            project_root=suite_root if suite_root is not None else project_root,
            command=suite_command,
        )
        if project_root is not None or suite_root is not None
        else None
    )
    registry: dict[str, QualityGate] = {
        "completion": _gates.CompletionGate(),
        "test_pass": _gates.TestPassGate(probe),
        "red_phase": _gates.RedPhaseGate(probe),
        "verification": _gates.VerificationGate(probe),
        "review_approval": _gates.ReviewApprovalGate(),
        "merge_preflight_passed": _gates.MergePreflightGate(),
        "sage_correction_resolved": _gates.SageCorrectionResolvedGate(),
    }
    if budget_usd is not None:
        registry["cost_limit"] = _gates.CostLimitGate(budget_usd=budget_usd)
    return registry


def build_default_handlers(
    *,
    project_root: Path,
    backend: AgentBackend,
    bus: EventBus,
    config: PipelineConfig,
    settings: BonfireSettings,
    repo_slug: str | None = None,
    base_branch: str = "main",
) -> dict[str, StageHandler]:
    """Return the built-in handler registry, keyed by ``StageSpec.handler_name``.

    ``project_root`` is also where the reviewer records its verdict, so the
    run leaves ``.bonfire/review-verdict.json`` beside the repository it
    reviewed rather than only in the envelope it returns.

    Covers every ``handler_name`` any built-in workflow names.
    ``ArchitectHandler`` is deliberately absent: no built-in plan references
    it, and constructing it would require a knowledge-vault backend from the
    optional ``knowledge`` extra. Registering a handler no plan can reach
    would add an import cost and a failure mode for nothing.
    """
    from bonfire.git.scratch import ScratchWorktreeFactory
    from bonfire.git.workflow import GitWorkflow
    from bonfire.github.client import GitHubClient, detect_github_repo
    from bonfire.handlers.bard import BardHandler
    from bonfire.handlers.merge_preflight import MergePreflightHandler
    from bonfire.handlers.sage_correction_bounce import SageCorrectionBounceHandler
    from bonfire.handlers.steward import StewardHandler
    from bonfire.handlers.wizard import WizardHandler

    slug = detect_github_repo(project_root) if repo_slug is None else repo_slug
    github_client: Any = (
        GitHubClient(slug)
        if slug
        else UnconfiguredGitHubClient(f"no GitHub 'origin' remote was found for {project_root}")
    )
    git_workflow = GitWorkflow(project_root)

    return {
        "bard": BardHandler(
            git_workflow=git_workflow,
            github_client=github_client,
            base_branch=base_branch,
            config=config,
            event_bus=bus,
        ),
        "wizard": WizardHandler(
            github_client=github_client,
            backend=backend,
            config=config,
            event_bus=bus,
            settings=settings,
            project_root=project_root,
        ),
        "merge_preflight": MergePreflightHandler(
            github_client=github_client,
            scratch_worktree_factory=ScratchWorktreeFactory(project_root),
            repo_path=project_root,
            base_branch=base_branch,
        ),
        "sage_correction_bounce": SageCorrectionBounceHandler(
            backend=backend,
            git_workflow=git_workflow,
            config=config,
            github_client=github_client,
            repo_path=project_root,
            event_bus=bus,
        ),
        "steward": StewardHandler(github_client=github_client),
    }


# ---------------------------------------------------------------------------
# Preflight
# ---------------------------------------------------------------------------


def validate_plan_wiring(
    plan: WorkflowPlan,
    *,
    handlers: dict[str, StageHandler],
    gates: dict[str, QualityGate],
) -> None:
    """Raise :class:`PipelineWiringError` if *plan* names anything unregistered.

    Checks every ``handler_name`` and every entry of every stage's ``gates``
    against the registries the engine is about to be given, and reports *all*
    missing names at once — fixing them one run at a time would mean paying
    for the earlier stages again on each attempt.

    The engine also refuses an unregistered gate, but only once the stage
    naming it is reached — by which point the earlier stages have been paid
    for. Checking here turns that into a startup error costing nothing.
    """
    missing_handlers: list[tuple[str, str]] = []
    missing_gates: list[tuple[str, str]] = []
    for stage in plan.stages:
        if stage.handler_name is not None and stage.handler_name not in handlers:
            missing_handlers.append((stage.name, stage.handler_name))
        for gate_name in stage.gates:
            if gate_name not in gates:
                missing_gates.append((stage.name, gate_name))

    if not missing_handlers and not missing_gates:
        return

    lines = [f"Workflow '{plan.name}' names wiring the engine does not have."]
    for stage_name, handler_name in missing_handlers:
        lines.append(
            f"  unknown handler '{handler_name}' (stage '{stage_name}'); "
            f"registered: {', '.join(sorted(handlers)) or '(none)'}"
        )
    for stage_name, gate_name in missing_gates:
        lines.append(
            f"  unknown gate '{gate_name}' (stage '{stage_name}'); "
            f"registered: {', '.join(sorted(gates)) or '(none)'}"
        )
    lines.append(
        "Refusing to run: naming wiring the engine lacks fails the run at the "
        "stage that names it, after the earlier stages have already been paid for."
    )
    raise PipelineWiringError("\n".join(lines))


# ---------------------------------------------------------------------------
# The root itself
# ---------------------------------------------------------------------------


def build_default_engine(
    plan: WorkflowPlan,
    *,
    project_root: Path | None = None,
    suite_root: Path | None = None,
    suite_command: tuple[str, ...] = (),
) -> PipelineEngine:
    """Build the engine a real ``bonfire run`` executes, fully wired.

    Validates *plan* against the registries before returning, so a plan the
    engine cannot honour fails here rather than partway through a billed run.

    Args:
        plan: The workflow about to be executed. Used for the wiring check
            and to size the cost gate against the plan's budget.
        project_root: Override for the detected repository root. Tests pass
            this; the CLI does not.
        suite_root: Where the suite-backed gates run pytest, when that is not
            the repository root. A monorepo whose apps each own a virtual
            environment needs this; a single-package repository does not.
        suite_command: The argv those gates run, when Bonfire's own
            interpreter is not the one that can import the app's
            dependencies. Both default to the shipped behaviour, so a caller
            that passes neither is unaffected.

    Raises:
        PipelineWiringError: If *plan* names an unregistered handler or gate.
    """
    from bonfire.cost.consumer import CostLedgerConsumer
    from bonfire.dispatch.card_ceiling import wrap_backend
    from bonfire.dispatch.sdk_backend import ClaudeSDKBackend
    from bonfire.dispatch.tool_policy import DefaultToolPolicy
    from bonfire.engine.factory import load_settings_or_default
    from bonfire.engine.pipeline import PipelineEngine
    from bonfire.events.bus import EventBus
    from bonfire.events.consumers import CostTracker, SessionLoggerConsumer
    from bonfire.session.persistence import SessionPersistence
    from bonfire.session.store import SessionStore

    root = resolve_project_root() if project_root is None else project_root.resolve()
    settings = load_settings_or_default()
    bus = EventBus()
    # The bus with nothing on it was a wallet hole: every dispatch emitted its
    # cost, no consumer was subscribed, so a run that spent real money left no
    # ledger and ``bonfire cost`` answered $0.00 forever.
    CostLedgerConsumer().register(bus)
    # The session log is the only durable record of what the bus carried. It is
    # a global subscriber, so it is also what makes every *other* consumer's
    # events inspectable after the fact -- including the budget warning below.
    session_events = SessionPersistence(root / settings.memory.session_dir)
    SessionLoggerConsumer(persistence=session_events).register(bus)
    # The engine's own budget stop is a hard halt at 100%, checked only between
    # stage groups. The tracker watches every dispatch and emits the 80% warning
    # that the halt cannot give, in time for the operator to still act on it.
    CostTracker(budget_usd=plan.budget_usd, bus=bus).register(bus)
    # One wrapped backend for the engine and every handler: the card ceiling is applied
    # where every dispatch passes, so no handler can reach an uncapped backend.
    backend = wrap_backend(ClaudeSDKBackend(bus=bus), bus=bus)

    handlers = build_default_handlers(
        project_root=root,
        backend=backend,
        bus=bus,
        config=settings.bonfire,
        settings=settings,
    )
    gate_registry = build_default_gates(
        budget_usd=plan.budget_usd,
        project_root=root,
        suite_root=suite_root,
        suite_command=suite_command,
    )
    validate_plan_wiring(plan, handlers=handlers, gates=gate_registry)

    tool_policy: ToolPolicy = DefaultToolPolicy()
    return PipelineEngine(
        backend=backend,
        bus=bus,
        config=settings.bonfire,
        handlers=handlers,
        gate_registry=gate_registry,
        project_root=root,
        tool_policy=tool_policy,
        settings=settings,
        # The read side of this store was already wired to three shipped
        # verbs: ``bonfire status``, ``bonfire resume`` and ``bonfire
        # handoff`` all ask ``SessionStore`` what the last run left behind.
        # Nothing answered. ``SessionStore.save`` had no caller anywhere in
        # ``src/bonfire`` and the engine had no write site, so every one of
        # the three reported an empty store after a run that really happened.
        # The same object is passed here so the write and the three reads
        # resolve one directory by one rule (``BONFIRE_CHECKPOINT_DIR``, then
        # ``~/.bonfire/checkpoints``) rather than agreeing by coincidence.
        checkpoint_sink=SessionStore(),
    )
