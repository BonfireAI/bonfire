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

__all__ = ["changed_paths", "matches_any", "snapshot_tree"]

# Field counts of a ``--porcelain=v2`` entry before its path, by type code. A
# path may hold spaces, so the entry is split only this many times.
_V2_FIELDS_BEFORE_PATH: dict[str, int] = {"1": 8, "2": 9, "u": 10}


def _listed_paths(status: str) -> list[str]:
    """Paths of a ``git status --porcelain=v2 -z`` listing, ignored entries dropped."""
    paths: list[str] = []
    entries = iter(status.split("\0"))
    for entry in entries:
        code = entry[:1]
        if code == "?":
            paths.append(entry[2:])
        elif code in _V2_FIELDS_BEFORE_PATH:
            fields = entry.split(" ", _V2_FIELDS_BEFORE_PATH[code])
            if len(fields) > _V2_FIELDS_BEFORE_PATH[code]:
                paths.append(fields[-1])
            if code == "2":
                next(entries, None)  # a rename or copy is followed by its origin path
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
    except (RuntimeError, UnicodeDecodeError, OSError):
        return None
    root = Path(top)
    paths = _listed_paths(status)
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
