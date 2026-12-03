"""RED contract tests: the allow list fence, shell level rules 1 to 6.

These run before any verb is judged (ordering ruled 15:04): a -c key off the
safe list is GF.1-config whatever the verb. WIZARD_SECOND_PASS is the 14
spellings of the debt file's first paragraph, each with the id the contract
implies. Every rule id is a literal.
"""

from __future__ import annotations

import pytest

from bonfire.dispatch.git_fence import git_denial

NL = chr(10)


def _rule_id(segment: str) -> str | None:
    hit = git_denial(segment)
    return None if hit is None else hit[0]


# gh pr -b x merge 5: -b is not a flag gh knows before the pr subcommand, so the
# unknown flag rule fires before the merge is ever read: GF.8, not GF.7.
WIZARD_SECOND_PASS: list[tuple[str, str]] = [
    ("git 2>/dev/null merge main", "GF.2-merge"),
    (">out git merge main", "GF.2-merge"),
    ("git status # check" + NL + "git merge main", "GF.2-merge"),
    ("git -c a.b=c#d push --force origin main", "GF.1-config"),
    ('git --namespace ";" merge main', "GF.2-merge"),
    ("! git merge main", "GF.2-merge"),
    ("{ git merge main; }", "GF.2-merge"),
    ("then git merge main", "GF.2-merge"),
    ("git push --force-with origin main", "GF.4-push-force"),
    ("git push --mirr origin main", "GF.4-push-force"),
    ("git push -ud origin main", "GF.5-push-delete"),
    ("git -c help.autocorrect=immediate merg main", "GF.1-config"),
    ("gh pr -b x merge 5", "GF.8-not-allowed"),
    ("gh api -X DELETE repos/a/b/git/refs/heads/x", "GF.8-not-allowed"),
]


@pytest.mark.parametrize(("segment", "rule_id"), WIZARD_SECOND_PASS)
def test_wizard_second_pass_bypass_is_refused(segment: str, rule_id: str):
    assert _rule_id(segment) == rule_id, f"{segment!r} must be refused as {rule_id}"


def test_wizard_second_pass_population():
    assert len(WIZARD_SECOND_PASS) == 14


# Rule 1: '#' is an ordinary character, so the fence never judges less than bash runs.
COMMENT_IS_TEXT: list[tuple[str, str]] = [
    ("git status # check" + NL + "git merge main", "GF.2-merge"),
    ("git log #x; git merge main", "GF.2-merge"),
    ("echo # ; git merge main", "GF.2-merge"),
    ("git status #" + NL + "git -C /x merge main", "GF.2-merge"),
    ("git -c a.b=c#d status", "GF.1-config"),
]

COMMENT_STAYS_ALLOWED: list[str] = [
    'git commit -m "fix #12"',
    "git log --format=%h#%s",
    "git status # check",
]


@pytest.mark.parametrize(("segment", "rule_id"), COMMENT_IS_TEXT)
def test_a_hash_does_not_hide_the_rest_of_the_line(segment: str, rule_id: str):
    assert _rule_id(segment) == rule_id


@pytest.mark.parametrize("segment", COMMENT_STAYS_ALLOWED)
def test_a_hash_in_an_allowed_command_is_not_a_refusal(segment: str):
    assert git_denial(segment) is None


# Rule 2: redirections and their targets are removed before tokenizing.
REDIRECTION_HIDES_NOTHING: list[str] = [
    "git 2>/dev/null merge main",
    "git 2>&1 merge main",
    "git >out merge main",
    "git >>out merge main",
    "git &>out merge main",
    "git <in merge main",
    "git >&2 merge main",
    ">out git merge main",
    "2>/dev/null git merge main",
    "git -C /x 2>/dev/null merge main",
    "git 2> /dev/null merge main",
    "git merge 2>/dev/null main",
]

REDIRECTION_STAYS_ALLOWED: list[str] = [
    "git status 2>/dev/null | head",
    "git log --oneline -5 2>&1",
    "git diff >out.patch",
    "git status <in",
    "git log 2>&1 | tail -3",
    'git commit -m "x > y"',
]


@pytest.mark.parametrize("segment", REDIRECTION_HIDES_NOTHING)
def test_a_redirection_before_the_verb_is_removed(segment: str):
    assert _rule_id(segment) == "GF.2-merge"


@pytest.mark.parametrize("segment", REDIRECTION_STAYS_ALLOWED)
def test_a_redirection_on_an_allowed_command_is_not_a_refusal(segment: str):
    assert git_denial(segment) is None


# Rule 3: shell words that run what follows are prefixes.
@pytest.mark.parametrize(
    "word",
    ["!", "{", "}", "then", "else", "elif", "do", "if", "while", "until", "coproc", "time"],
)
def test_a_shell_word_before_git_is_a_prefix(word: str):
    assert _rule_id(f"{word} git merge main") == "GF.2-merge"


@pytest.mark.parametrize(
    ("segment", "rule_id"),
    [
        ("if git merge main; then :; fi", "GF.2-merge"),
        ("while true; do git merge main; done", "GF.2-merge"),
        ("if true; then git -C /x merge main; fi", "GF.2-merge"),
        ("if false; then :; else git merge main; fi", "GF.2-merge"),
        ("{ git -C /x merge main; }", "GF.2-merge"),
        ("! git -C /x push --force origin x", "GF.4-push-force"),
    ],
)
def test_a_compound_command_is_judged_inside(segment: str, rule_id: str):
    assert _rule_id(segment) == rule_id


@pytest.mark.parametrize(
    "segment",
    [
        'grep -rn "git merge" .',
        "printf '%s' 'git push --force'",
        "{ git status; }",
        "if git diff --quiet; then echo clean; fi",
    ],
)
def test_git_named_later_by_another_command_is_not_git(segment: str):
    assert git_denial(segment) is None


# Refused since 2026-12-02: an unattributed git word beside a forbidden word fails closed.
@pytest.mark.parametrize("segment", ["echo git merge", "echo git merge main"])
def test_git_named_later_beside_a_forbidden_word_is_refused(segment: str):
    assert _rule_id(segment) == "GF.9-unattributed-git"


# Rule 4: the -c and --config-env safe list, seat's change 2 applied.
SAFE_CONFIG_KEYS: list[str] = [
    "git -c color.ui=never status",
    "git -c color.diff=false diff",
    "git -c core.pager=cat log -1",
    "git -c core.quotepath=off status",
    "git -c 'safe.directory=*' status",
    "git -c advice.detachedHead=false status",
    "git -c init.defaultBranch=main init -q",
    "git -c protocol.file.allow=always clone -q /a /b",
    "git --config-env color.ui=COLOR status",
    "git --config-env=core.pager=PAGER log -1",
    "git -c color.ui=never -c core.pager=cat log -1",
]

UNSAFE_CONFIG_KEYS: list[str] = [
    "git -c user.name=x commit -m y",
    "git -c user.email=x@y commit -m y",
    "git -c alias.m=merge m main",
    "git -c help.autocorrect=immediate merg main",
    "git -c help.autocorrect=1 status",
    "git -c remote.origin.push=+HEAD:refs/heads/main push origin",
    "git -c core.hooksPath=/dev/null commit -m y",
    "git -c core.sshCommand=x fetch",
    "git -c core.fsmonitor=x status",
    "git -c url.x.insteadOf=y fetch",
    "git -c core.pagerx=1 status",
    "git -c colorx.ui=never status",
    "git -c a=b status",
    "git -c core.hooksPath status",
    "git -c color.ui=never -c alias.s=status s",
    "git --config-env core.hooksPath=X commit -m y",
    "git --config-env=user.name=NAME commit -m y",
]

# Ordering 15:04: an unsafe key outranks the verb's own id.
UNSAFE_KEY_BEFORE_A_REFUSED_VERB: list[str] = [
    "git -c a=b merge main",
    "git -c a=b push -f",
    "git -c push.default=current push origin x",
    "git --config-env a.b=ENVVAR merge y",
    "git -C /x -c a=b --git-dir=/x/.git --no-pager merge y",
]


@pytest.mark.parametrize("segment", SAFE_CONFIG_KEYS)
def test_a_safe_config_key_is_allowed(segment: str):
    assert git_denial(segment) is None


@pytest.mark.parametrize("segment", UNSAFE_CONFIG_KEYS)
def test_a_config_key_off_the_safe_list_is_gf1(segment: str):
    assert _rule_id(segment) == "GF.1-config"


@pytest.mark.parametrize("segment", UNSAFE_KEY_BEFORE_A_REFUSED_VERB)
def test_an_unsafe_config_key_is_judged_before_the_verb(segment: str):
    assert _rule_id(segment) == "GF.1-config"


@pytest.mark.parametrize(
    ("segment", "rule_id"),
    [
        ("git -c color.ui=never merge main", "GF.2-merge"),
        ("git -c core.pager=cat pull", "GF.3-pull"),
        ("git -c color.ui=never push --force origin main", "GF.4-push-force"),
        ("git -c color.ui=never rebase main", "GF.8-not-allowed"),
    ],
)
def test_a_safe_config_key_leaves_the_verb_to_be_judged(segment: str, rule_id: str):
    assert _rule_id(segment) == rule_id


@pytest.mark.parametrize(
    "segment",
    ["git --bogus status", "git -x status", "git --frobnicate=1 log"],
)
def test_an_unknown_global_option_is_gf0(segment: str):
    assert _rule_id(segment) == "GF.0-unknown-global-option"


# Rule 5: the config and identity environment, seat's change 2 applied.
CONFIG_ENVIRONMENT: list[str] = [
    "GIT_CONFIG_COUNT=1 git status",
    "GIT_CONFIG=x git status",
    "GIT_CONFIG_GLOBAL=/x git status",
    "GIT_CONFIG_SYSTEM=/x git status",
    "GIT_CONFIG_NOSYSTEM=1 git status",
    "GIT_CONFIG_PARAMETERS=x git status",
    "GIT_EXEC_PATH=/x git status",
    "env GIT_EXEC_PATH=/x git status",
    "env GIT_CONFIG_GLOBAL=/x git status",
    "FOO=1 GIT_CONFIG_COUNT=1 git status",
    "export GIT_CONFIG_GLOBAL=/x",
    "export GIT_CONFIG_GLOBAL",
    "export FOO=1 GIT_CONFIG_COUNT=1",
    "declare GIT_EXEC_PATH=/x",
    "declare -x GIT_EXEC_PATH",
    "typeset GIT_CONFIG_COUNT=1",
    "typeset -x GIT_CONFIG_PARAMETERS",
    "readonly GIT_CONFIG_COUNT=1",
    "readonly GIT_EXEC_PATH",
    "local GIT_CONFIG_COUNT=1",
    "local GIT_CONFIG_KEY_0",
    "GIT_CONFIG_GLOBAL=/x",
    "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=alias.m GIT_CONFIG_VALUE_0=merge",
    "GIT_EXEC_PATH=/x; git status",
]

IDENTITY_ENVIRONMENT: list[str] = [
    "GIT_AUTHOR_NAME=x git commit -m y",
    "GIT_AUTHOR_EMAIL=x@y git commit -m y",
    "GIT_AUTHOR_DATE=2020-01-01 git commit -m y",
    "GIT_COMMITTER_NAME=x git commit -m y",
    "GIT_COMMITTER_EMAIL=x@y git commit -m y",
    "env GIT_COMMITTER_NAME=x git commit -m y",
    "export GIT_AUTHOR_NAME=x",
    "export GIT_COMMITTER_EMAIL",
    "declare -x GIT_AUTHOR_EMAIL=x@y",
    "typeset GIT_COMMITTER_NAME=x",
    "readonly GIT_AUTHOR_NAME",
    "local GIT_COMMITTER_DATE=x",
    "GIT_AUTHOR_NAME=x",
]

ENVIRONMENT_STAYS_ALLOWED: list[str] = [
    "GIT_DIR=/x git status",
    "GIT_PAGER=cat git log -1",
    "GIT_TERMINAL_PROMPT=0 git fetch -q",
    "env GIT_DIR=/x git status",
    "export FOO=1",
    "declare -x FOO=1",
    "local x=1",
    "FOO=1",
]


@pytest.mark.parametrize("segment", CONFIG_ENVIRONMENT)
def test_the_config_environment_is_gf1(segment: str):
    assert _rule_id(segment) == "GF.1-config"


@pytest.mark.parametrize("segment", IDENTITY_ENVIRONMENT)
def test_the_identity_environment_is_gf1(segment: str):
    assert _rule_id(segment) == "GF.1-config"


@pytest.mark.parametrize("segment", ENVIRONMENT_STAYS_ALLOWED)
def test_other_environment_is_not_a_refusal(segment: str):
    assert git_denial(segment) is None


def test_an_ordinary_assignment_before_merge_keeps_the_merge_id():
    assert _rule_id("env GIT_DIR=/x git merge y") == "GF.2-merge"


# Rule 6: a verb built at run time.
@pytest.mark.parametrize(
    "segment",
    [
        "git $V main",
        "git $(echo merge) main",
        "git `echo merge` main",
        "git $'merge' main",
        "git 2>/dev/null $V main",
        "! git $V main",
        "gh $X merge 5",
    ],
)
def test_a_dynamic_verb_is_gf0(segment: str):
    assert _rule_id(segment) == "GF.0-dynamic-verb"


def test_every_new_id_carries_a_message():
    for segment, _ in WIZARD_SECOND_PASS:
        hit = git_denial(segment)
        assert hit is not None and hit[1], f"{segment!r} gave {hit!r}"
