# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""A backend pins the dispatch rules it first read and refuses a dispatch if they move.

The rules file lives inside the project, where an agent may write, so a re-read
on every dispatch would let one stage loosen the bounds of every later stage.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from bonfire.dispatch.dispatch_rules import (
    DispatchRules,
    DispatchRulesError,
    load_dispatch_rules,
)

__all__ = ["RulesPin", "pin_rules", "verify_pin"]


@dataclass(frozen=True)
class RulesPin:
    """What a backend saw the first time it read its rules: path, rules, file hashes."""

    path: str
    rules: DispatchRules
    rules_digest: str
    settings_digest: str | None


def _digest(path: str | None) -> str | None:
    """sha256 of the file's bytes; ``absent`` if unreadable; ``None`` for no file."""
    if path is None:
        return None
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return "absent"


def pin_rules(path: str) -> RulesPin:
    """Hash then parse the rules named by *path*, and hash the settings file they name."""
    rules_digest = _digest(path)
    rules = load_dispatch_rules(path)
    return RulesPin(path, rules, str(rules_digest), _digest(rules.resolved_settings))


def verify_pin(pin: RulesPin, path: str | None) -> None:
    """Raise ``DispatchRulesError`` unless *path* and both files are as pinned."""
    if path != pin.path:
        raise DispatchRulesError(
            f"the dispatch rules path changed since the first dispatch: pinned "
            f"{pin.path}, now {path or 'unset'}; a backend keeps the rules it first read"
        )
    files = (
        (pin.path, pin.rules_digest),
        (pin.rules.resolved_settings, pin.settings_digest),
    )
    for name, pinned in files:
        now = _digest(name)
        if now != pinned:
            raise DispatchRulesError(
                f"the dispatch rules file {name} changed since the first dispatch: "
                f"pinned {str(pinned)[:12]}, now {str(now)[:12]}; the dispatch is refused"
            )
