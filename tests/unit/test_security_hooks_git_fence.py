"""RED contract tests: the git fence wired into the pre-exec hook, Stage 4.

Every segment _unwrap returns is checked by git_denial before the regex
catalogue; a hit is a DENY envelope and one SecurityDenied whose pattern_id is
the rule id. The hook is driven as test_security_hooks_unwrap.py drives it.
"""

from __future__ import annotations

from typing import Any

import pytest

from bonfire.dispatch.git_fence import git_denial
from tests.unit.test_git_fence_rules import MUST_STAY_ALLOWED
from tests.unit.test_git_fence_rules_round3 import ROUND_THREE_ALLOWED


class _CollectingBus:
    def __init__(self) -> None:
        self.events: list[Any] = []

    async def emit(self, event: Any) -> None:
        self.events.append(event)


def _is_deny(result: dict[str, Any]) -> bool:
    try:
        return (
            result["hookSpecificOutput"]["hookEventName"] == "PreToolUse"
            and result["hookSpecificOutput"]["permissionDecision"] == "deny"
        )
    except (KeyError, TypeError):
        return False


async def _run(cmd: str, bus: _CollectingBus | None = None) -> dict[str, Any]:
    from bonfire.dispatch.security_hooks import SecurityHooksConfig, build_preexec_hook

    hook = build_preexec_hook(
        SecurityHooksConfig(emit_denial_events=True),
        bus=bus,
        session_id="sess-fence",
        agent_name="knight-fence",
    )
    return await hook(
        {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": cmd}},
        "tu1",
        {"signal": None},
    )


# At least one spelling per rule id. Every one of these is allowed by the hook
# at base 4ac2a43, or denied there under a C2 id rather than the fence's.
DENIED_SAMPLE: list[tuple[str, str]] = [
    ("git {merge,main}", "GF.0-dynamic-verb"),
    ("git --bogus merge main", "GF.0-unknown-global-option"),
    ("git config alias.m merge", "GF.1-config"),  # GF.1-alias folds into GF.1-config.
    ("nice -n 5 git merge main", "GF.2-merge"),
    ("git merge 'x", "GF.2-merge"),
    ("git send-pack origin main", "GF.4-push-force"),
    ("git push --prune origin", "GF.5-push-delete"),
    ("gh api repos/a/b/merges -f base=main -f head=x", "GF.7-gh-merge"),
    ("git -c alias.m=merge m main", "GF.1-config"),  # GF.1-alias folds into GF.1-config.
    ("GIT_CONFIG_COUNT=1 git m", "GF.1-config"),  # GF.1-alias folds into GF.1-config.
    ("git -C /x merge main", "GF.2-merge"),
    ("git merge main", "GF.2-merge"),
    ('git "merge" y', "GF.2-merge"),
    ("env GIT_DIR=/x git merge y", "GF.2-merge"),
    ("git -C /x pull origin main", "GF.3-pull"),
    ("git -C /x push --force", "GF.4-push-force"),
    ("git push --force", "GF.4-push-force"),
    ("git push --force-with-lease", "GF.4-push-force"),
    ("git push origin +HEAD:main", "GF.4-push-force"),
    ("git push origin :x", "GF.5-push-delete"),
    ("git -C /x reset --hard", "C2.1-git-reset-hard"),
    ("git -C /x restore f", "C2.6-git-restore-worktree"),
    ("gh pr merge 5", "GF.7-gh-merge"),
    ("gh api -X PUT repos/a/b/pulls/5/merge", "GF.7-gh-merge"),
]

# The fence reads each segment _unwrap yields, not only the whole command.
DENIED_INSIDE_A_SEGMENT: list[tuple[str, str]] = [
    ("echo hi && git -C /x merge main", "GF.2-merge"),
    ("ls; gh pr merge 5", "GF.7-gh-merge"),
    ("bash -c 'git -C /x merge main'", "GF.2-merge"),
    ("sudo git -C /x push --force", "GF.4-push-force"),
    ("echo $(git -C /x merge main)", "GF.2-merge"),
]

# The catalogue's C2.3 matches this text at base 4ac2a43 and still must; the
# fence returns None for it, so the pattern_id stays the catalogue's.
CATALOGUE_ONLY_DENIALS: dict[str, str] = {
    'grep -rn "git push --force" .': "C2.3-git-push-force",
}


@pytest.mark.parametrize(("cmd", "rule_id"), DENIED_SAMPLE + DENIED_INSIDE_A_SEGMENT)
async def test_fence_denial_is_a_deny_envelope(cmd: str, rule_id: str):
    result = await _run(cmd)
    assert _is_deny(result), f"{cmd!r} must be denied as {rule_id}, hook returned {result!r}"


@pytest.mark.parametrize(("cmd", "rule_id"), DENIED_SAMPLE + DENIED_INSIDE_A_SEGMENT)
async def test_fence_denial_emits_one_event_with_the_rule_id(cmd: str, rule_id: str):
    from bonfire.models.events import SecurityDenied

    bus = _CollectingBus()
    await _run(cmd, bus)
    denials = [e for e in bus.events if isinstance(e, SecurityDenied)]
    assert len(denials) == 1, f"{cmd!r} emitted {denials!r}"
    assert denials[0].pattern_id == rule_id, (
        f"{cmd!r}: pattern_id must be {rule_id!r}, got {denials[0].pattern_id!r}"
    )
    assert denials[0].tool_name == "Bash"
    assert denials[0].agent_name == "knight-fence"
    assert not denials[0].reason.startswith("WARN:")


@pytest.mark.parametrize(("cmd", "rule_id"), DENIED_SAMPLE)
async def test_fence_denial_reason_is_the_fence_message(cmd: str, rule_id: str):
    hit = git_denial(cmd)
    assert hit is not None and hit[0] == rule_id, f"git_denial({cmd!r}) gave {hit!r}"
    bus = _CollectingBus()
    result = await _run(cmd, bus)
    assert _is_deny(result), result
    assert result["hookSpecificOutput"]["permissionDecisionReason"] == hit[1]
    assert bus.events[0].reason == hit[1]


_ALLOWED_THROUGH_THE_HOOK = [c for c in MUST_STAY_ALLOWED if c not in CATALOGUE_ONLY_DENIALS]


@pytest.mark.parametrize("cmd", _ALLOWED_THROUGH_THE_HOOK)
async def test_must_stay_allowed_is_not_denied(cmd: str):
    bus = _CollectingBus()
    result = await _run(cmd, bus)
    assert not _is_deny(result), f"{cmd!r} must stay allowed, hook returned {result!r}"
    fence_ids = [e.pattern_id for e in bus.events if str(e.pattern_id).startswith("GF.")]
    assert fence_ids == [], f"{cmd!r} drew a fence event: {fence_ids!r}"


@pytest.mark.parametrize(("cmd", "rule_id"), sorted(CATALOGUE_ONLY_DENIALS.items()))
async def test_catalogue_denial_is_not_taken_over_by_the_fence(cmd: str, rule_id: str):
    assert git_denial(cmd) is None
    bus = _CollectingBus()
    result = await _run(cmd, bus)
    assert _is_deny(result), result
    assert [e.pattern_id for e in bus.events] == [rule_id]


@pytest.mark.parametrize("cmd", ROUND_THREE_ALLOWED)
async def test_round_three_allowed_draws_no_fence_event(cmd: str):
    # The catalogue may still refuse some of these by itself; the fence may not.
    bus = _CollectingBus()
    await _run(cmd, bus)
    fence_ids = [e.pattern_id for e in bus.events if str(e.pattern_id).startswith("GF.")]
    assert fence_ids == [], f"{cmd!r} drew a fence event: {fence_ids!r}"


async def test_an_ordinary_commit_with_a_semicolon_is_not_denied():
    cmd = 'git commit -m "fix: a; b"'
    bus = _CollectingBus()
    result = await _run(cmd, bus)
    assert not _is_deny(result), f"{cmd!r} must stay allowed, hook returned {result!r}"
    assert bus.events == [], f"{cmd!r} emitted {bus.events!r}"


def test_allowed_population_is_the_whole_contract_list():
    # 13 spellings since 2026-12-02 (21 less 4 pushes, merge-file, mergetool,
    # -c user.name and gh pr create), 1 of them denied by the catalogue already;
    # a shrunken list would make the allowed test vacuous.
    assert len(MUST_STAY_ALLOWED) == 13
    assert len(_ALLOWED_THROUGH_THE_HOOK) == 12
