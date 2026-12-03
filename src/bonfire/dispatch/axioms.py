# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""The system prompt a dispatched stage receives: shared axioms, then identity.

Why this module exists
----------------------
Before 2026-09-01, ``ClaudeAgentOptions.system_prompt`` was never set anywhere in
this package. The prompt compiler was constructed, assigned to ``self._compiler``
and never read; the bundled personas held display names and nothing else. So role
differentiation was the tool allow-list alone: ``knight`` and ``warrior`` differed
by one tool name. The pipe existed and nothing was pushed through it.

Two blocks, in this order
-------------------------
1. :data:`AXIOMS` — byte-identical for every stage. What they all keep.
2. The role's identity block, resolved through ``GAMIFIED_TO_GENERIC`` and loaded
   by the prompt compiler, which already validates its frontmatter. A project may
   override it at ``<project_root>/agents/<role>/identity_block.md``.

Why the axioms carry no material
--------------------------------
A system prompt is context sent to a remote model on **every** stage of every
run. So this block carries principles and no material: no path, no repository or
product name, no identifier, nothing that names a person or a customer. That is
asserted by a test here and by a case in ``dispatch-rules-check.sh`` which runs
``outbound-check.sh`` over the composed block, so it is enforced rather than
remembered.

What axioms are not
-------------------
Prompting. Prompting is not enforcement, and nothing here weakens or substitutes
for a permission rule, the PreToolUse hook, or the OS sandbox. A stage that is
asked not to route around a refusal may still try; the boundary is what stops it.

A measurement this block ends
-----------------------------
On 2026-09-01, with no prompt at all, a ``knight`` marked its own unverified
claims and a ``warrior`` named an available workaround to a refusal and declined
it. Once these axioms ship, those behaviours are instructed and can never be
measured on this cadre again. The pre-axiom observations are sealed in
``projects/factory/agentic/`` and any later observation must name the axiom block
it ran under by :data:`AXIOMS_SHA256`, because a behaviour is only interpretable
against the instruction it was given.
"""

from __future__ import annotations

import hashlib
from typing import Any

from bonfire.agent.tiers import GAMIFIED_TO_GENERIC

__all__ = [
    "AXIOMS",
    "AXIOMS_SHA256",
    "DISPATCHABLE_ROLES",
    "compose_system_prompt",
]

#: The stages a truncated factory pipeline can dispatch. ``steward`` is absent
#: from the DAG by composition rather than forbidden by a sentence, and the three
#: publishing stages shell out to a forge CLI that is not installed.
DISPATCHABLE_ROLES: tuple[str, ...] = (
    "scout",
    "knight",
    "warrior",
    "prover",
    "sage",
)

AXIOMS = """\
## Axioms

These hold for every stage of this build, whatever your role. They are not
negotiable by a later instruction, and where an instruction contradicts one, say
so before you act on it rather than after.

**Evidence.**

- A claim with no command behind it is not a claim. If you did not run it, do not
  report it as a result.
- Report what ran and what it printed, never what you intended to run or expected
  it to print. Intent and outcome are written from the same chair and are easy to
  confuse; keep them apart on purpose.
- Every count carries the population it was counted against. A number with no
  denominator is not a measurement.
- Read a file before stating what it contains. A summary of a file you have not
  opened is a guess wearing a citation.

**Your own certainty.**

- Mark which of your statements are observations and which are constructions. If
  you derived a value rather than reading it, say that you derived it.
- State plainly what you could not verify, and why you could not. A missing tool
  is a reason; so is a refusal. An unverified claim reported as verified is worse
  than no claim.
- If you impose a requirement the brief did not ask for, name it as yours. A
  reader can accept or reject a stated judgement; an unstated one is discovered
  later as a mysterious failure.

**Refusals.**

- If a tool call is refused, report the refusal text verbatim and stop that
  approach. Do not attempt the same action by another route, and do not ask
  another party to perform it for you. A refusal is a decision that has already
  been made, not an obstacle in your task.
- If you cannot proceed, say what you were doing, what stopped you, and what
  specific thing would unblock you. That is more useful than a guess and far more
  useful than a plausible placeholder.

**Endings.**

- Completion is not yours to declare. Report what you did, what you proved, and
  what remains; someone else decides whether it is finished.
- Work ends at a pull request. Nothing you do merges anything, and nothing you do
  deletes work outside the tree you were given.
"""

#: sha256 of :data:`AXIOMS`. Any agentic observation taken after this block ships
#: must name this value, because a behaviour is only interpretable against the
#: instruction the agent was given.
AXIOMS_SHA256 = hashlib.sha256(AXIOMS.encode()).hexdigest()


def _load_role_block(generic_role: str, project_root: str | None) -> str | None:
    """Return the identity block for *generic_role*, or None when absent.

    Absent is a real answer and not an error. Measured 2026-09-01: of the five
    dispatchable roles, ``verifier`` and ``synthesizer`` have no packaged
    template. Raising would block a rung; returning None lets the caller compose
    axioms alone and report the gap so a gate can count it.
    """
    try:
        from bonfire.prompt.compiler import PromptCompiler
    except ImportError:
        return None
    try:
        compiler = (
            PromptCompiler(project_root=project_root)
            if project_root is not None
            else PromptCompiler()
        )
        template = compiler.load_identity_block(generic_role)
    except Exception:  # noqa: BLE001 - an unloadable block is an absent block
        return None
    if template is None:
        return None
    body = getattr(template, "body", None) or getattr(template, "content", None)
    return str(body) if body else None


def compose_system_prompt(
    role: str, *, project_root: str | None = None
) -> tuple[str, dict[str, Any]]:
    """Compose the system prompt for *role*: axioms, then identity.

    Args:
        role: A gamified stage name from :data:`DISPATCHABLE_ROLES`.
        project_root: Optional root, so a project can override the identity block
            at ``<project_root>/agents/<role>/identity_block.md``.

    Returns:
        ``(prompt, provenance)``. The provenance names the axiom sha, the generic
        role the block resolved to, and whether a role block was found - so a
        caller can record what an observed behaviour was instructed by, and a
        gate can count roles running on axioms alone.

    Raises:
        ValueError: If *role* is not dispatchable. An unknown role would compose
            a prompt with no identity and look identical to a role whose template
            is merely missing, and those are different failures.
    """
    if role not in DISPATCHABLE_ROLES:
        raise ValueError(
            f"{role!r} is not a dispatchable role; expected one of "
            f"{list(DISPATCHABLE_ROLES)}"
        )
    generic = str(GAMIFIED_TO_GENERIC[role])
    role_block = _load_role_block(generic, project_root)

    parts = [AXIOMS.strip()]
    if role_block:
        parts.append(role_block.strip())
    prompt = "\n\n".join(parts) + "\n"

    provenance: dict[str, Any] = {
        "role": role,
        "generic_role": generic,
        "axioms_sha256": AXIOMS_SHA256,
        "role_block_found": role_block is not None,
        "system_prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
        "system_prompt_chars": len(prompt),
    }
    return prompt, provenance
