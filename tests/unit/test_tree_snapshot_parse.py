"""The ``git status --porcelain=v2 -z`` parse, on literal listings.

Each listing below is written out by hand in git's documented v2 format, so the
expectation comes from the format, not from the parser.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from bonfire.git.tree_snapshot import _listed_paths

_H = "0" * 40  # an object name; the parse never reads it


def test_a_type_1_entry_keeps_a_space_in_its_path() -> None:
    status = f"1 .M N... 100644 100644 100644 {_H} {_H} tests/test a.py\0"
    assert _listed_paths(status) == ["tests/test a.py"]


def test_a_type_2_entry_yields_its_new_path_and_skips_the_origin() -> None:
    status = (
        f"2 R. N... 100644 100644 100644 {_H} {_H} R100 tests/test_moved.py\0"
        "utils/old.py\0"  # starts with "u": read as an entry, it would not parse
        "? tests/new.py\0"
    )
    assert _listed_paths(status) == ["tests/test_moved.py", "tests/new.py"]


def test_a_type_2_entry_with_no_origin_after_it_is_refused() -> None:
    status = f"? tests/new.py\x002 R. N... 100644 100644 100644 {_H} {_H} R100 tests/test_moved.py"
    with pytest.raises(ValueError):
        _listed_paths(status)


def test_an_unmerged_entry_yields_its_path() -> None:
    status = f"u UU N... 100644 100644 100644 100644 {_H} {_H} {_H} src/pkg/mod.py\0"
    assert _listed_paths(status) == ["src/pkg/mod.py"]


def test_an_untracked_entry_yields_its_path() -> None:
    assert _listed_paths("? tests/new.py\0") == ["tests/new.py"]


def test_an_ignored_entry_is_dropped() -> None:
    assert _listed_paths("! build/out.o\0? tests/new.py\0") == ["tests/new.py"]


def test_a_final_path_ending_in_a_space_keeps_it() -> None:
    status = f"? tests/new.py\x001 .M N... 100644 100644 100644 {_H} {_H} tests/trailing \0"
    assert _listed_paths(status) == ["tests/new.py", "tests/trailing "]


@pytest.mark.asyncio
async def test_a_malformed_entry_makes_the_tree_unobservable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import bonfire.git.tree_snapshot as tree_snapshot

    malformed = f"1 .M N... 100644 {_H} tests/test_mod.py\0? tests/new.py\0"

    async def fake_git(repo: Path, *args: str, **_: Any) -> str:
        return str(tmp_path) if args[0] == "rev-parse" else malformed

    monkeypatch.setattr(tree_snapshot, "_run_git", fake_git)

    snapshot = await tree_snapshot.snapshot_tree(tmp_path)

    assert snapshot is None, (
        f"a type 1 entry with too few fields was dropped, not refused: got {snapshot!r}"
    )
