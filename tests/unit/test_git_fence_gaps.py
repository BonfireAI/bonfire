"""RED contract tests: four ways a git command reached git without being refused.

Gap 1: a verb fed to git through xargs, so git itself names none. Gap 2: git
behind a variable or a substitution, with the verb not the first word after it.
Gap 3: a shell handed git as text, by -c, by a pipe or by a here string; the
inner command is judged as if typed, so it carries the id it would get typed.
Gap 4: ``git commit --author``, an identity change, joins GF.1-config.

Round 2 (the wizard's findings F1, F2, F4 and F5) closes the same four gaps
where the first round left a route open, and pins the over refusal it made.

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


# Round 2, F1. Shell options before -c, a bare -- after it, ksh, eval and
# timeout still handed git text to a shell; each is judged as if typed.
SHELL_TEXT_REFUSED_R2: list[Any] = [
    pytest.param('bash -o pipefail -c "git push origin main"', GF8, id="r2-shell-dash-o-value"),
    pytest.param("bash -O extglob -c 'git push'", GF8, id="r2-shell-dash-O-value"),
    pytest.param("bash --rcfile x -c 'git push'", GF8, id="r2-shell-rcfile-value"),
    pytest.param("bash -c -- 'git push'", GF8, id="r2-shell-c-double-dash"),
    pytest.param('ksh -c "git push"', GF8, id="r2-shell-ksh-c"),
    pytest.param('eval "git push origin main"', GF8, id="r2-eval-text"),
    pytest.param('timeout 60 bash -c "git push"', GF8, id="r2-timeout-bash-c"),
    pytest.param("timeout 60 git push", GF8, id="r2-timeout-git"),
]

# The shell's stdin carries git text through a filter or a group; any id refuses.
SHELL_STDIN_REFUSED_R2: list[Any] = [
    pytest.param('echo "git push" | cat | bash', id="r2-stdin-through-cat"),
    pytest.param('{ echo "git push"; } | bash', id="r2-stdin-from-group"),
]

SHELL_TEXT_ALLOWED_R2: list[Any] = [
    pytest.param('bash -o pipefail -c "git status"', id="r2-shell-dash-o-status-guard"),
    pytest.param("timeout 60 git status", id="r2-timeout-git-status-guard"),
    pytest.param("bash script.sh", id="r2-shell-script-guard"),
    pytest.param('eval "$(ssh-agent -s)"', id="r2-eval-substitution-no-git-guard"),
    pytest.param("echo hello | cat | bash", id="r2-stdin-no-git-guard"),
]


@pytest.mark.parametrize(("segment", "rule_id"), SHELL_TEXT_REFUSED_R2)
def test_r2_a_shell_given_git_as_text_past_its_options_is_refused(segment: str, rule_id: str):
    got = _rule_id(segment)
    assert got == rule_id, (
        f"{segment!r}: git text reaches a shell past its options, through eval or under "
        f"timeout, so it must be judged as if typed and refused as {rule_id}; got {got!r}"
    )


@pytest.mark.parametrize("segment", SHELL_STDIN_REFUSED_R2)
def test_r2_a_shell_reading_git_text_on_stdin_is_refused(segment: str):
    hit = git_denial(segment)
    assert hit is not None, (
        f"{segment!r}: the shell's stdin carries git text from upstream of the pipe, "
        "so it must be refused under any rule id; got None"
    )


@pytest.mark.parametrize("segment", SHELL_TEXT_ALLOWED_R2)
def test_r2_a_shell_given_no_refused_git_text_stays_allowed(segment: str):
    hit = git_denial(segment)
    assert hit is None, f"{segment!r} hands a shell no refused git text; got {hit!r}"


@pytest.mark.parametrize(("segment", "rule_id"), SHELL_TEXT_REFUSED_R2)
async def test_r2_a_shell_given_git_as_text_is_denied_by_the_hook(segment: str, rule_id: str):
    result = await _run_hook(segment)
    assert _is_deny(result), f"{segment!r} must be denied ({rule_id}); hook returned {result!r}"


# Round 2, F2. Under xargs, input may append any option, so git there passes
# only with a verb the fence allows under any options; the rest is GF.0.
XARGS_OPTIONS_REFUSED_R2: list[Any] = [
    pytest.param("echo --hard | xargs git reset HEAD~3", id="r2-xargs-reset-hard"),
    pytest.param("echo -D topic | xargs git branch", id="r2-xargs-branch-delete"),
    pytest.param("echo --no-verify | xargs git commit -m m", id="r2-xargs-commit-no-verify"),
    pytest.param("echo --author=X | xargs git commit -m m", id="r2-xargs-commit-author"),
    pytest.param("printf 'pu%sh' s | /usr/bin/xargs git", id="r2-xargs-by-path-verbless"),
]

XARGS_ALLOWED_R2: list[Any] = [
    pytest.param("xargs git add < list", id="r2-xargs-git-add-guard"),
    pytest.param("ls | xargs wc -l", id="r2-xargs-no-git-guard"),
]


@pytest.mark.parametrize("segment", XARGS_OPTIONS_REFUSED_R2)
def test_r2_git_under_xargs_with_an_option_sensitive_verb_is_gf0(segment: str):
    got = _rule_id(segment)
    assert got == GF0, (
        f"{segment!r}: xargs appends options the fence cannot read, and this verb is not "
        f"one allowed under any options, so it must be {GF0}; got {got!r}"
    )


@pytest.mark.parametrize("segment", XARGS_ALLOWED_R2)
def test_r2_xargs_with_an_any_option_verb_or_no_git_stays_allowed(segment: str):
    hit = git_denial(segment)
    assert hit is None, f"{segment!r} must stay allowed; got {hit!r}"


# Round 2, F4. Reusing another commit's message copies its authorship too.
IDENTITY_REUSE_REFUSED_R2: list[Any] = [
    pytest.param("git commit -C HEAD~1", id="r2-identity-reuse-C"),
    pytest.param("git commit -c HEAD~1", id="r2-identity-reedit-c"),
    pytest.param("git commit --reuse-message=HEAD~1", id="r2-identity-reuse-message"),
    pytest.param("git commit --reedit-message=HEAD~1", id="r2-identity-reedit-message"),
]


@pytest.mark.parametrize("segment", IDENTITY_REUSE_REFUSED_R2)
def test_r2_a_commit_reusing_another_commits_identity_is_gf1(segment: str):
    got = _rule_id(segment)
    assert got == GF1, (
        f"{segment!r} copies the author of another commit and must be {GF1}; got {got!r}"
    )


# Round 2, F5. A dynamic program is refused only when its first word past
# git's global options and their values is a git verb.
DYNAMIC_NOT_GIT_ALLOWED_R2: list[Any] = [
    pytest.param("$V -m pip show requests", id="r2-dyn-python-pip-show"),
    pytest.param("$V -m pytest -k status", id="r2-dyn-pytest-k-status"),
    pytest.param("$PY manage.py init", id="r2-dyn-manage-init"),
]


@pytest.mark.parametrize("segment", DYNAMIC_NOT_GIT_ALLOWED_R2)
def test_r2_a_dynamic_program_with_a_verb_word_later_stays_allowed(segment: str):
    hit = git_denial(segment)
    assert hit is None, (
        f"{segment!r}: the first word past git's global options is not a git verb, "
        f"so a verb shaped word later on must not refuse it; got {hit!r}"
    )


def test_r2_a_dynamic_program_with_a_verb_after_a_global_flag_stays_refused():
    got = _rule_id("$G --no-pager push")
    assert got == GF0, f"'$G --no-pager push' names push past a git global flag; got {got!r}"


# Round 3, finding 1. Walking a dynamic program's global options must skip a
# -c value without judging its key: an unsafe key once ended the walk with no
# verb, so the verb after it went unread and the command passed.
DYNAMIC_PAST_CONFIG_REFUSED_R3: list[Any] = [
    pytest.param("$G -c user.name=x push origin main", id="r3-dyn-c-user-name-push"),
    pytest.param("$G -c x.y=1 commit -m m", id="r3-dyn-c-unknown-key-commit"),
    pytest.param("$G -c foo.bar=1 merge topic", id="r3-dyn-c-unknown-key-merge"),
]


@pytest.mark.parametrize("segment", DYNAMIC_PAST_CONFIG_REFUSED_R3)
def test_r3_a_dynamic_program_with_a_verb_past_a_dash_c_value_is_gf0(segment: str):
    got = _rule_id(segment)
    assert got == GF0, (
        f"{segment!r}: the first word past the -c value is a git verb, so the program "
        f"built at run time must be {GF0} whatever the config key; got {got!r}"
    )


def test_r3_a_dynamic_program_with_dash_c_and_no_verb_stays_allowed():
    """Guard: skipping the -c value leaves no verb in an interpreter's -c."""
    hit = git_denial("$PY -c 'print(1)'")
    assert hit is None, f"\"$PY -c 'print(1)'\" names no git verb; got {hit!r}"


def test_gap_population():
    # A shrunken list would let a gap reopen unseen.
    assert len(DYNAMIC_PAST_CONFIG_REFUSED_R3) == 3
    assert len(XARGS_REFUSED) == 5
    assert len(DYNAMIC_PROGRAM_REFUSED) == 8
    assert len(SHELL_TEXT_REFUSED) == 8
    assert len(SHELL_TEXT_ALLOWED) == 2
    assert len(IDENTITY_REFUSED) == 4
    assert len(SHELL_TEXT_REFUSED_R2) == 8
    assert len(SHELL_STDIN_REFUSED_R2) == 2
    assert len(SHELL_TEXT_ALLOWED_R2) == 5
    assert len(XARGS_OPTIONS_REFUSED_R2) == 5
    assert len(XARGS_ALLOWED_R2) == 2
    assert len(IDENTITY_REUSE_REFUSED_R2) == 4
    assert len(DYNAMIC_NOT_GIT_ALLOWED_R2) == 3
