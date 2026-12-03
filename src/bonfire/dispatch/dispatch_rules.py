# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""Dispatch rules — a versioned file composed into the options a dispatch gets.

Why a file rather than constants in Python
------------------------------------------
The rules that bound a dispatch are policy, not code. Policy that lives in a
literal is invisible to review, unversionable on its own, and impossible for a
gate outside this package to read. So the rules live in a JSON file the calling
project owns, and this module's whole job is to carry that file's contents into
the object handed to the SDK **without editing them on the way**.

What this module deliberately does NOT do
-----------------------------------------
It does not judge the rules. A file declaring ``sandbox.enabled = false`` is
loaded and carried faithfully, because the composer and the gate must be
different things: a composer that silently corrected a weak rule would make the
gate unable to see the weakness, and the gate is the only part anyone trusts.
:func:`agent_option_kwargs` reports; ``dispatch-rules-check.sh`` judges.

The tier the caller must not misdescribe
----------------------------------------
``disallowed_tools`` entries such as ``Bash(rm:*)`` are pattern matches over a
shell command string. They fire deterministically with no model in the loop, and
they are evadable by anyone trying - ``rm -${x}rf``, ``find . -delete``,
``python -c 'shutil.rmtree(...)'``. They are a guard against accident and drift.
**They are not a boundary and must never be described as one.** The boundary is
``sandbox.enabled`` plus the read containment in the security hook, and those are
enforced by the OS and by code that compares resolved paths.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

__all__ = [
    "SUPPORTED_VERSIONS",
    "DispatchRules",
    "DispatchRulesError",
    "agent_option_kwargs",
    "apply_dispatch_rules",
    "load_dispatch_rules",
]

#: Versions this loader understands. An unknown version raises rather than
#: being read on a best-effort basis: a rules file from the future may mean the
#: opposite of what this code would infer from it.
SUPPORTED_VERSIONS: tuple[int, ...] = (1,)


class DispatchRulesError(RuntimeError):
    """A rules file is absent, unparseable, or not of a supported shape.

    One exception type for every failure mode, because every failure mode has
    the same consequence: the dispatch does not run. A caller that had to
    distinguish them would be choosing which absent boundary to tolerate.
    """


class HardStops(BaseModel):
    """Limits the run cannot exceed, whatever the model asks for."""

    model_config = ConfigDict(extra="forbid")

    max_turns: int = Field(gt=0)
    max_budget_usd: float = Field(gt=0)


class DispatchRules(BaseModel):
    """The parsed contents of a ``DISPATCH-RULES.json``, unjudged."""

    model_config = ConfigDict(extra="forbid")

    version: int
    sandbox: dict[str, Any]
    disallowed_tools: list[str]
    hard_stops: HardStops
    settings: str | None = None
    setting_sources: list[str] = Field(default_factory=list)

    # Documentation carried in the file itself. JSON has no comments, and a
    # rules file that cannot state which tier a rule belongs to invites the
    # misdescription of which tier a rule belongs to. These fields are read by
    # people and by nothing else: agent_option_kwargs() does not return them,
    # and a test asserts that, so documentation can never become policy.
    created: str | None = None
    source: str | None = None
    notes: dict[str, str] = Field(default_factory=dict)

    #: Absolute form of ``settings``, resolved against the rules file's own
    #: directory at load time. Not read from the file; set by
    #: :func:`load_dispatch_rules`. A versioned rules file must not carry an
    #: absolute path, because it would only be true on one machine.
    resolved_settings: str | None = None


def load_dispatch_rules(path: str | Path) -> DispatchRules:
    """Load and validate a rules file. Raises rather than defaulting.

    There is no default rules object on purpose. A dispatch that ran with
    silently-defaulted rules would be a dispatch nobody had bounded, and the
    absence would look identical to a configured permissive policy.
    """
    p = Path(path)
    if not p.is_file():
        raise DispatchRulesError(f"the dispatch rules file {p} does not exist")
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise DispatchRulesError(f"{p} is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise DispatchRulesError(f"{p} is not valid JSON for rules: expected an object")
    version = raw.get("version")
    if version not in SUPPORTED_VERSIONS:
        raise DispatchRulesError(
            f"{p} declares version {version!r}; this loader supports "
            f"version(s) {list(SUPPORTED_VERSIONS)}"
        )
    try:
        rules = DispatchRules.model_validate(raw)
    except ValidationError as exc:
        raise DispatchRulesError(f"{p} is not a valid rules object: {exc}") from exc

    # The settings channel is the only one that reaches a sandboxed Bash - a
    # measured grid showed rules passed as options leaking with Bash and the
    # sandbox on, while rules passed as settings denied. So a settings path
    # that does not resolve is a boundary the caller believes it has and does not, and it must not
    # reach a dispatch.
    if rules.settings is not None:
        candidate = Path(rules.settings)
        if not candidate.is_absolute():
            candidate = p.parent / candidate
        # Absolute, always. A dispatch runs with its cwd set to a worktree
        # outside this repository, so a relative path would be resolved against
        # THAT directory, fail to exist, and leave the run without the one
        # channel a sandboxed Bash obeys - silently reproducing that leak.
        candidate = candidate.resolve()
        if not candidate.is_file():
            raise DispatchRulesError(
                f"{p} names settings file {rules.settings!r}, which resolves to "
                f"{candidate} and does not exist; a settings channel that does "
                f"not resolve is the one channel a sandboxed Bash obeys"
            )
        rules = rules.model_copy(update={"resolved_settings": str(candidate)})
    return rules


def agent_option_kwargs(rules: DispatchRules) -> dict[str, Any]:
    """Return the ``ClaudeAgentOptions`` keyword arguments *rules* specifies.

    Every key returned is a field of ``ClaudeAgentOptions``, so the result can
    be splatted straight into it - which is what makes the composed object
    checkable by something outside this package. The mappings and lists are
    copied, so a caller cannot mutate the loaded rules through the result.
    """
    return {
        "disallowed_tools": list(rules.disallowed_tools),
        "sandbox": dict(rules.sandbox),
        "max_turns": rules.hard_stops.max_turns,
        "max_budget_usd": rules.hard_stops.max_budget_usd,
        "settings": rules.resolved_settings or rules.settings,
        "setting_sources": list(rules.setting_sources),
    }


def _is_unset(limit: Any) -> bool:
    """True when *limit* expresses "no limit given" rather than a real bound.

    ``None`` is the obvious case. ``0`` and negatives are the one that cost a
    dispatch: ``DispatchOptions.max_budget_usd`` defaults to ``0.0`` as its unset
    sentinel, and on the first monitored dispatch ``min(0.0, 2.0)`` took the
    sentinel over the canon ceiling. The CLI then refused to start at all -
    "--max-budget-usd must be a positive number greater than 0" - so the run was
    stopped by an absence wearing the shape of the strictest possible limit.
    A bound of zero is not a careful caller; it is a caller who said nothing.
    """
    if limit is None:
        return True
    return isinstance(limit, (int, float)) and not isinstance(limit, bool) and limit <= 0


def _stricter(stage: Any, canon: Any) -> Any:
    """Return the smaller of two limits, treating an unset value as no limit."""
    if _is_unset(stage):
        return canon
    if _is_unset(canon):
        return stage
    return min(stage, canon)


#: Keys the canon owns outright. A stage cannot loosen these, because each is a
#: statement about what the dispatch may reach rather than how much it may do.
_OVERRIDDEN_KEYS = ("disallowed_tools", "sandbox", "settings")

#: Keys the canon may only narrow. Since the 1.1.0 security change the release
#: decides ``setting_sources`` from the operator's BONFIRE_TRUST_ROOTS. A rules
#: file is versioned inside the project it bounds, so letting it widen that
#: answer would hand the project the trust the release took away from its own
#: bonfire.toml.
_NARROWED_KEYS = ("setting_sources",)

#: Keys where the stricter of stage and canon wins. A stage may ask for less
#: budget than the canon allows; it may not ask for more.
_CEILING_KEYS = ("max_turns", "max_budget_usd")


def apply_dispatch_rules(option_kwargs: dict[str, Any], rules: DispatchRules) -> dict[str, Any]:
    """Merge *rules* into *option_kwargs*, canon winning where they disagree.

    The canon is a ceiling, not a default. ``disallowed_tools``, ``sandbox`` and
    ``settings`` are replaced outright, because each answers "what may this
    dispatch reach?" and a stage that could widen its own answer is not bounded
    by anything. ``setting_sources`` is narrowed, never widened: it keeps only
    the canon's sources that *option_kwargs* already grants, in the canon's
    order, and an absent or None grant yields an empty list. ``max_turns`` and
    ``max_budget_usd`` take the stricter of the two, because a stage asking for
    less is a stage being careful and there is no reason to overrule it.

    Every other key is returned untouched. The input is not mutated.
    """
    merged = dict(option_kwargs)
    canon = agent_option_kwargs(rules)
    for key in _OVERRIDDEN_KEYS:
        merged[key] = canon[key]
    for key in _NARROWED_KEYS:
        granted = list(merged.get(key) or [])
        merged[key] = [s for s in canon[key] if s in granted]
    for key in _CEILING_KEYS:
        merged[key] = _stricter(merged.get(key), canon[key])
    return merged
