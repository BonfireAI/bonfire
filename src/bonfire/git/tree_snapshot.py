# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""Watch a working tree: snapshot what git lists, find what changed, check the wall.

The correction stage cannot take the knight's word for what it edited, so it
compares the tree before and after the dispatch. Git runs through the project's
own runner, :func:`bonfire.git.workflow._run_git`.
"""

from __future__ import annotations

import asyncio
import fnmatch
import hashlib
from pathlib import Path

from bonfire.git.workflow import _run_git

__all__ = [
    "PATHS_HANDED_ON",
    "PATHS_NO_CORRECTION",
    "PATHS_STRAY",
    "TREE_UNOBSERVABLE",
    "changed_paths",
    "judge_tree",
    "matches_any",
    "snapshot_tree",
]

# Outcomes of the post-dispatch path check; the first three are also escalation
# reasons, and ``TREE_UNOBSERVABLE`` is both a verdict and a reason.
PATHS_HANDED_ON = "handed_on"
PATHS_NO_CORRECTION = "no_correction_made"
PATHS_STRAY = "stray_paths"
TREE_UNOBSERVABLE = "tree_unobservable"

# Field counts of a ``--porcelain=v2`` entry before its path, by type code. A
# path may hold spaces, so the entry is split only this many times.
_V2_FIELDS_BEFORE_PATH: dict[str, int] = {"1": 8, "2": 9, "u": 10}


def _listed_paths(status: str) -> list[str]:
    """Paths of a ``git status --porcelain=v2 -z`` listing, ignored entries dropped.

    Raises ``ValueError`` on an entry too short for its type, or a rename with no origin path.
    """
    paths: list[str] = []
    entries = iter(status.split("\0"))
    for entry in entries:
        code = entry[:1]
        if code == "?":
            paths.append(entry[2:])
        elif code in _V2_FIELDS_BEFORE_PATH:
            fields = entry.split(" ", _V2_FIELDS_BEFORE_PATH[code])
            if len(fields) <= _V2_FIELDS_BEFORE_PATH[code]:
                raise ValueError(f"malformed status entry of type {code!r}")
            paths.append(fields[-1])
            # a rename or copy is followed by its origin path
            if code == "2" and next(entries, None) is None:
                raise ValueError("rename entry with no origin path")
    return paths


def _digest(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


async def snapshot_tree(repo: Path) -> dict[str, str | None] | None:
    """Map every path ``git status`` lists to a content hash (``None`` if absent).

    Paths are posix and relative to the repository root. Returns ``None`` when
    ``repo`` is not a git repository or git fails: the tree cannot be observed.
    """
    try:
        top = await _run_git(repo, "rev-parse", "--show-toplevel")
        status = await _run_git(repo, "status", "--porcelain=v2", "-z", "--untracked-files=all")
        paths = _listed_paths(status)
    except (RuntimeError, UnicodeDecodeError, OSError, ValueError):
        return None
    root = Path(top)
    digests = await asyncio.to_thread(lambda: [_digest(root / p) for p in paths])
    return dict(zip(paths, digests, strict=True))


def changed_paths(before: dict[str, str | None], after: dict[str, str | None]) -> list[str]:
    """Paths whose hash differs, that were not listed before, or that are listed no more.

    A path listed before and absent after was restored to its committed
    content: git lists it no longer, but it changed all the same.
    """
    return sorted(
        {p for p, digest in after.items() if p not in before or before[p] != digest}
        | (before.keys() - after.keys())
    )


# recursion: bounded by the pattern's segment count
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


def matches_any(path: str, patterns: tuple[str, ...]) -> bool:
    """True iff the posix ``path`` matches one of the card's ``writes.only`` globs."""
    parts = tuple(path.split("/"))
    return any(_glob_match(tuple(p.split("/")), parts) for p in patterns)


async def judge_tree(
    repo: Path, before: dict[str, str | None], patterns: tuple[str, ...]
) -> tuple[str, list[str], list[str]]:
    """Snapshot again and judge the change against ``patterns``.

    Returns ``(verdict, handed_on, stray)``. Nothing is handed on unless every
    changed path matches; ``TREE_UNOBSERVABLE`` when the snapshot fails.
    """
    after = await snapshot_tree(repo)
    if after is None:
        return TREE_UNOBSERVABLE, [], []
    changed = changed_paths(before, after)
    stray = [path for path in changed if not matches_any(path, patterns)]
    if stray:
        return PATHS_STRAY, [], stray
    if not changed:
        return PATHS_NO_CORRECTION, [], []
    return PATHS_HANDED_ON, changed, []
