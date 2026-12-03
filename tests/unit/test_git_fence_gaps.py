"""RED contract tests: four ways a git command reached git without being refused.

Gap 1: a verb fed to git through xargs, so git itself names none. Gap 2: git
behind a variable or a substitution, with the verb not the first word after it.
Gap 3: a shell handed git as text, by -c, by a pipe or by a here string; the
inner command is judged as if typed, so it carries the id it would get typed.
Gap 4: ``git commit --author``, an identity change, joins GF.1-config.

Rows marked guard pass today and must keep passing. Every rule id and every
command is a literal.
"""

from __future__ import annotations

from typing import Any

import pytest

from bonfire.dispatch.git_fence import git_denial

GF0 = "GF.0-dynamic-verb"
GF1 = "GF.1-config"
GF2 = "GF.2-merge"
GF4 = "GF.4-push-force"
GF8 = "GF.8-not-allowed"
GF9 = "GF.9-unattributed-git"


def _rule_id(segment: str) -> str | None:
    hit = git_denial(segment)
    return None if hit is None else hit[0]


# Gap 1. git with no verb under xargs takes its verb from input at run time:
# GF.0 names that, GF.8 names an unlisted form; the contract fixes neither.
XARGS_REFUSED: list[Any] = [
    pytest.param("echo push origin main | xargs git", {GF0, GF8}, id="xargs-echo-pipe"),
    pytest.param("printf 'push\\n' | xargs git", {GF0, GF8}, id="xargs-printf-pipe"),
    pytest.param("xargs git < cmds.txt", {GF0, GF8}, id="xargs-redirect"),
    pytest.param("xargs -I{} git {}", {GF0, GF8}, id="xargs-replace-guard"),
    pytest.param("xargs git push", {GF8}, id="xargs-verb-present-guard"),
]


@pytest.mark.parametrize(("segment", "rule_ids"), XARGS_REFUSED)
def test_git_under_xargs_without_a_readable_verb_is_refused(segment: str, rule_ids: set[str]):
    got = _rule_id(segment)
    assert got in rule_ids, (
        f"{segment!r}: git under xargs takes its verb from input, so it must be refused "
        f"as one of {sorted(rule_ids)}; got {got!r}"
    )


# Gap 2. A dynamic program word followed anywhere by a refused git verb.
# The last two rows go beyond the brief: the verb sits after a global option,
# which is the form that looking only at the first argument misses.
DYNAMIC_PROGRAM_REFUSED: list[Any] = [
    pytest.param("G=git; $G push origin main", {GF0}, id="dyn-assigned-then-used-guard"),
    pytest.param("$GIT push", {GF0}, id="dyn-dollar-name-guard"),
    pytest.param("${G} push", {GF0}, id="dyn-braced-guard"),
    pytest.param('"$G" push', {GF0}, id="dyn-double-quoted-guard"),
    # "$(" is cut at the parenthesis today, so the backstop's GF.9 is also a refusal.
    pytest.param("$(which git) push", {GF0, GF9}, id="dyn-command-substitution-guard"),
    pytest.param("`which git` push", {GF0}, id="dyn-backticks-guard"),
    pytest.param("$G -C /x push origin main", {GF0}, id="dyn-verb-after-dash-C"),
    pytest.param("$G --no-pager push origin main", {GF0}, id="dyn-verb-after-no-pager"),
]


@pytest.mark.parametrize(("segment", "rule_ids"), DYNAMIC_PROGRAM_REFUSED)
def test_a_dynamic_program_before_a_git_verb_is_refused(segment: str, rule_ids: set[str]):
    got = _rule_id(segment)
    assert got in rule_ids, (
        f"{segment!r}: a program word built at run time followed by a git verb must be "
        f"refused as one of {sorted(rule_ids)}; got {got!r}"
    )


def test_a_dynamic_program_naming_no_git_stays_allowed():
    """Guard: the fix is not "refuse every variable"."""
    hit = git_denial("$EDITOR notes.txt")
    assert hit is None, f"'$EDITOR notes.txt' names no git and no git verb; got {hit!r}"


# Gap 3. A shell given git as text judges the inner command as if typed, with
# its typed id: a plain push is GF.8, a force push GF.4, a merge GF.2.
SHELL_TEXT_REFUSED: list[Any] = [
    pytest.param('bash -c "git push origin main"', GF8, id="shell-bash-c"),
    pytest.param("bash -lc 'git push'", GF8, id="shell-bash-lc"),
    pytest.param('sh -c "git push"', GF8, id="shell-sh-c"),
    pytest.param('echo "git push origin main" | bash', GF8, id="shell-echo-quoted-pipe-bash"),
    pytest.param("echo git push | sh", GF8, id="shell-echo-bare-pipe-sh"),
    pytest.param('bash <<< "git push"', GF8, id="shell-here-string"),
    pytest.param("bash -c 'git push --force origin main'", GF4, id="shell-bash-c-force-id"),
    pytest.param("sh -c 'git merge main'", GF2, id="shell-sh-c-merge-id"),
]

SHELL_TEXT_ALLOWED: list[Any] = [
    pytest.param('bash -c "git status"', id="shell-bash-c-status-guard"),
    pytest.param("echo 'git log --oneline -5' | bash", id="shell-pipe-log-guard"),
]


@pytest.mark.parametrize(("segment", "rule_id"), SHELL_TEXT_REFUSED)
def test_a_shell_given_git_as_text_is_refused_with_the_typed_id(segment: str, rule_id: str):
    got = _rule_id(segment)
    assert got == rule_id, (
        f"{segment!r}: the shell runs the text as a command, so it must be judged as if "
        f"typed and refused as {rule_id}; got {got!r}"
    )


@pytest.mark.parametrize("segment", SHELL_TEXT_ALLOWED)
def test_a_shell_given_a_read_only_git_command_stays_allowed(segment: str):
    hit = git_denial(segment)
    assert hit is None, f"{segment!r} runs a read only git command; got {hit!r}"


# Gap 4. Identity changes are GF.1-config, --author included.
IDENTITY_REFUSED: list[Any] = [
    pytest.param('git commit --author="X <x@example.com>" -m m', id="identity-author-equals"),
    pytest.param('git commit --author "X <x@example.com>" -m m', id="identity-author-space"),
    pytest.param("git -c user.name=X commit -m m", id="identity-dash-c-user-name-guard"),
    pytest.param("GIT_AUTHOR_NAME=X git commit -m m", id="identity-env-author-name-guard"),
]


@pytest.mark.parametrize("segment", IDENTITY_REFUSED)
def test_an_identity_change_on_commit_is_gf1(segment: str):
    got = _rule_id(segment)
    assert got == GF1, f"{segment!r} changes the commit identity and must be {GF1}; got {got!r}"


def test_a_plain_commit_stays_allowed():
    hit = git_denial("git commit -m m")
    assert hit is None, f"'git commit -m m' must stay allowed; got {hit!r}"


# The hook is the entry an agent's Bash call meets; driven as
# test_security_hooks_git_fence.py drives it.
def _is_deny(result: dict[str, Any]) -> bool:
    try:
        output = result["hookSpecificOutput"]
        return output["hookEventName"] == "PreToolUse" and output["permissionDecision"] == "deny"
    except (KeyError, TypeError):
        return False


async def _run_hook(cmd: str) -> dict[str, Any]:
    from bonfire.dispatch.security_hooks import SecurityHooksConfig, build_preexec_hook

    hook = build_preexec_hook(
        SecurityHooksConfig(emit_denial_events=True),
        bus=None,
        session_id="sess-fence-gaps",
        agent_name="knight-fence-gaps",
    )
    return await hook(
        {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": cmd}},
        "tu1",
        {"signal": None},
    )


@pytest.mark.parametrize(("segment", "rule_id"), SHELL_TEXT_REFUSED)
async def test_a_shell_given_git_as_text_is_denied_by_the_hook(segment: str, rule_id: str):
    result = await _run_hook(segment)
    assert _is_deny(result), f"{segment!r} must be denied ({rule_id}); hook returned {result!r}"


def test_gap_population():
    # A shrunken list would let a gap reopen unseen.
    assert len(XARGS_REFUSED) == 5
    assert len(DYNAMIC_PROGRAM_REFUSED) == 8
    assert len(SHELL_TEXT_REFUSED) == 8
    assert len(SHELL_TEXT_ALLOWED) == 2
    assert len(IDENTITY_REFUSED) == 4
