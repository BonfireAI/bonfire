"""RED contract tests: the foreman's hand probe of the green fence (amendment 15:18).

Items 1 to 3 of the amendment: the stash subcommand is the first non-option
argument, a run time command word before a git verb name is refused, and sudo
is a prefix. Every rule id is a literal.
"""

from __future__ import annotations

import pytest

from bonfire.dispatch.git_fence import git_denial


def _rule_id(segment: str) -> str | None:
    hit = git_denial(segment)
    return None if hit is None else hit[0]


PROBE_REFUSED: list[tuple[str, str]] = [
    ("git stash -q drop", "C2.7-git-stash-drop-clear"),
    ("git stash -q clear", "C2.7-git-stash-drop-clear"),
    ("git stash drop -q", "C2.7-git-stash-drop-clear"),
    ("$G merge", "GF.0-dynamic-verb"),
    ("`which git` push", "GF.0-dynamic-verb"),
    ("${GIT} merge main", "GF.0-dynamic-verb"),
    ("sudo git merge x", "GF.2-merge"),
    ("sudo -u a git push", "GF.8-not-allowed"),
]

PROBE_ALLOWED: list[str] = [
    "$V -m pytest",
    "$EDITOR file",
    "sudo git status",
    # stash's -m and --message take a value, so the message is never the subcommand (census: stash -m used 4 times)
    "git stash -m msg",
    'git stash -q -m "wip x"',
    "git stash -u -m x",
    "git stash --message x",
    "git stash -m drop",
    "git stash push -m clear",
]


@pytest.mark.parametrize(("segment", "rule_id"), PROBE_REFUSED)
def test_hand_probe_bypass_is_refused(segment: str, rule_id: str):
    assert _rule_id(segment) == rule_id, f"{segment!r} must be refused as {rule_id}"


@pytest.mark.parametrize("segment", PROBE_ALLOWED)
def test_hand_probe_allowed_passes(segment: str):
    hit = git_denial(segment)
    assert hit is None, f"{segment!r} must pass, got {hit!r}"


def test_hand_probe_population():
    assert len(PROBE_REFUSED) == 8
    assert len(PROBE_ALLOWED) == 9
