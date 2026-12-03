# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""Read containment for the pre-execution security hook."""

from __future__ import annotations

import os
from typing import Any

# ---------------------------------------------------------------------------
# Read containment - the boundary the write family does not provide
# ---------------------------------------------------------------------------
#
# The Write/Edit family in security_hooks.py protects the HOST from a stage:
# credential paths it may not write to. That is a write boundary. A stage that READS a file
# places its contents into a prompt bound for a remote model, and no prefix
# list can express "everything except one tree" - the deny list would have to
# enumerate the disk.
#
# So reads are contained rather than screened: a path-shaped read resolves
# inside the project root or it is denied. Every tool that returns file
# CONTENT or file NAMES is included, because gating Read alone leaves Grep,
# which returns matching lines, and every role in the tool-policy floor holds
# both.
#
# An absent root denies. A working directory is where a process starts, not
# what it can read, and an absent boundary is not a boundary.

READ_SHAPED_TOOLS: tuple[str, ...] = ("Read", "Grep", "Glob")

#: Event id for a read denied by containment, distinct from the Bash pattern
#: catalogue so the two are countable apart.
_READ_CONTAINMENT_PATTERN_ID = "_containment.read-outside-project-root"

#: Where each read-shaped tool carries the path it would reach. Grep and Glob
#: omit theirs to mean "the working directory", which is the root itself.
_READ_PATH_KEY: dict[str, str] = {
    "Read": "file_path",
    "Grep": "path",
    "Glob": "path",
}


def _read_containment_denial(
    tool_name: str, tool_input: Any, project_root: str | None
) -> str | None:
    """Return a denial reason for an out-of-root read, or None to allow."""
    if not project_root:
        return (
            f"{tool_name} is denied: no project root was supplied to the "
            "security hook, and an absent boundary is not a boundary."
        )
    if not isinstance(tool_input, dict):
        return f"{tool_name} is denied: its input was not a mapping."

    root = os.path.realpath(project_root)
    raw = tool_input.get(_READ_PATH_KEY[tool_name])

    if raw is None:
        # Grep and Glob default to the working directory, which is the root.
        # A Read with no path is malformed, and malformed fails closed.
        if tool_name == "Read":
            return "Read is denied: it named no file_path."
        return None
    if not isinstance(raw, str) or not raw:
        return f"{tool_name} is denied: its path was not a non-empty string."
    if "\x00" in raw:
        return f"{tool_name} is denied: its path contained a NUL byte."

    candidate = raw if os.path.isabs(raw) else os.path.join(root, raw)
    resolved = os.path.realpath(candidate)
    if resolved != root and not resolved.startswith(root + os.sep):
        return (
            f"{tool_name} is denied: {raw} resolves outside the project root. "
            "A stage may read only inside the tree it was given."
        )
    return None


def read_containment_hit(
    tool_name: str, tool_input: Any, project_root: str | None
) -> tuple[str, str] | None:
    """Return ``(reason, pattern_id)`` for an out-of-root read, or None to allow."""
    reason = _read_containment_denial(tool_name, tool_input, project_root)
    if reason is None:
        return None
    return reason, _READ_CONTAINMENT_PATTERN_ID
