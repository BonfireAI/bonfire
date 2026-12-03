"""RED contract tests: the backstop for indirect commands, and the declared gaps.

Item 1: find with -exec, -execdir, -ok or -okdir judges the words after it up
to ; or \\; or + as a command, and xargs is a prefix. Item 2: a line holding an
unattributed git or gh word and any forbidden word is GF.9-unattributed-git.
Item 3: named commands that must be refused or allowed. The out of reach section is pinned
as passing so that no reader takes this fence for a wall it is not.

Every rule id and every command is a literal.
"""

from __future__ import annotations

import pytest

from bonfire.dispatch.git_fence import git_denial

GF9 = "GF.9-unattributed-git"


def _rule_id(segment: str) -> str | None:
    hit = git_denial(segment)
    return None if hit is None else hit[0]


# Item 3, refused. The find and xargs forms that item 1 makes fully understood
# carry the id of the inner command, which the verb rules already fix:
# merge is GF.2-merge, rebase is GF.8-not-allowed, and a plain push is
# GF.8-not-allowed because agents never push.
ITEM3_REFUSED: list[tuple[str, str]] = [
    (r"find . -exec git merge {} \;", "GF.2-merge"),
    (r"find . -name x -execdir git push \;", "GF.8-not-allowed"),
    ("find . -exec git merge {} +", "GF.2-merge"),
    ("xargs git merge < f", "GF.2-merge"),
    ("parallel git merge ::: a", GF9),
    ("chronic git push", GF9),
    ("unbuffer git merge x", GF9),
    ("watch -n1 git push", GF9),
    ("nice -n 5 ionice -c3 chronic git merge x", GF9),
    ("echo git merge", GF9),
    (r"git status && find . -exec git rebase {} \;", "GF.8-not-allowed"),
]

# Two item 3 reds whose id the contract leaves open, so either is accepted.
# xargs -I{} attaches its value to the option; item 1 does not say whether an
# attached value is understood, so the line is either judged (push, GF.8) or
# caught by the backstop (GF.9). The contract itself writes "GF.9 or GF.7"
# for the gh wrapper.
ITEM3_REFUSED_EITHER: list[tuple[str, frozenset[str]]] = [
    ("xargs -I{} git push origin {}", frozenset({"GF.8-not-allowed", GF9})),
    ("gh-wrapper gh pr merge 5", frozenset({GF9, "GF.7-gh-merge"})),
]

ITEM3_ALLOWED: list[str] = [
    'find . -name "*.py" -exec wc -l {} +',
    r"find . -name x -exec git status {} \;",
    "xargs git add < list",
    'grep -rn "git merge" .',
    'git commit -m "push the fix"',
    "echo done",
    "ls | xargs wc -l",
]


@pytest.mark.parametrize(("segment", "rule_id"), ITEM3_REFUSED)
def test_backstop_item3_is_refused(segment: str, rule_id: str):
    assert _rule_id(segment) == rule_id, f"{segment!r} must be refused as {rule_id}"


@pytest.mark.parametrize(("segment", "rule_ids"), ITEM3_REFUSED_EITHER)
def test_backstop_item3_is_refused_with_an_open_id(segment: str, rule_ids: frozenset[str]):
    got = _rule_id(segment)
    assert got in rule_ids, f"{segment!r} must be refused as one of {sorted(rule_ids)}, got {got!r}"


@pytest.mark.parametrize("segment", ITEM3_ALLOWED)
def test_backstop_item3_passes(segment: str):
    hit = git_denial(segment)
    assert hit is None, f"{segment!r} must pass, got {hit!r}"


# Item 2, the boundary. "+main" stands for any word starting with "+".
GIT_FORBIDDEN_WORDS: list[str] = [
    "merge",
    "pull",
    "rebase",
    "push",
    "send-pack",
    "update-ref",
    "filter-branch",
    "filter-repo",
    "reset",
    "clean",
    "config",
    "--force",
    "--force-with-lease",
    "--mirror",
    "--no-verify",
    "--delete",
    "-D",
    "-f",
    "+main",
]

GH_FORBIDDEN_WORDS: list[str] = [
    "merge",
    "create",
    "comment",
    "edit",
    "delete",
    "close",
    "reopen",
    "review",
    "api",
    "alias",
]


@pytest.mark.parametrize("word", GIT_FORBIDDEN_WORDS)
def test_backstop_unattributed_git_with_forbidden_word_is_refused(word: str):
    segment = "chronic git " + word
    assert _rule_id(segment) == GF9, f"{segment!r} must be refused as {GF9}"


@pytest.mark.parametrize("word", GH_FORBIDDEN_WORDS)
def test_backstop_unattributed_gh_with_forbidden_word_is_refused(word: str):
    segment = "chronic gh " + word
    assert _rule_id(segment) == GF9, f"{segment!r} must be refused as {GF9}"


@pytest.mark.parametrize("word", GIT_FORBIDDEN_WORDS)
def test_backstop_quoted_git_with_forbidden_word_passes(word: str):
    segment = 'echo "git ' + word + '"'
    hit = git_denial(segment)
    assert hit is None, f"{segment!r} holds no git word, quoted text is never one; got {hit!r}"


@pytest.mark.parametrize("word", GH_FORBIDDEN_WORDS)
def test_backstop_quoted_gh_with_forbidden_word_passes(word: str):
    segment = 'echo "gh ' + word + '"'
    hit = git_denial(segment)
    assert hit is None, f"{segment!r} holds no gh word, quoted text is never one; got {hit!r}"


@pytest.mark.parametrize("word", GIT_FORBIDDEN_WORDS)
def test_backstop_attributed_commit_message_passes(word: str):
    segment = 'git commit -m "fix: ' + word + ' it"'
    hit = git_denial(segment)
    assert hit is None, f"{segment!r} has an attributed git word, got {hit!r}"


@pytest.mark.parametrize("word", GIT_FORBIDDEN_WORDS)
def test_backstop_attributed_log_grep_passes(word: str):
    segment = "git log --grep=" + word
    hit = git_denial(segment)
    assert hit is None, f"{segment!r} has an attributed git word, got {hit!r}"


@pytest.mark.parametrize("word", GH_FORBIDDEN_WORDS)
def test_backstop_attributed_gh_search_passes(word: str):
    segment = "gh search prs " + word
    hit = git_denial(segment)
    assert hit is None, f"{segment!r} has an attributed gh word, got {hit!r}"


def test_backstop_attributed_git_beside_echo_passes():
    assert git_denial("git status && echo done") is None


def test_backstop_second_line_unattributed_is_refused():
    segment = "git status" + chr(10) + "chronic git push"
    assert _rule_id(segment) == GF9, f"{segment!r} must be refused as {GF9}"


# Out of reach. Each test below pins a declared gap: git_denial returns None
# because the fence reads command lines only. A change that makes one of them
# refused is welcome, and should move the case out of this section.


def test_out_of_reach_interpreter_calling_git_is_not_seen():
    """Declared gap, not a wall: an interpreter calls git from inside its program."""
    for segment in [
        "python -c \"import subprocess; subprocess.run(['git','merge','x'])\"",
        "node -e \"require('child_process').execSync('git merge x')\"",
        "perl -e \"system('git push --force')\"",
        "python tools/land.py",
        "make release",
        "npm run release",
    ]:
        assert git_denial(segment) is None, f"declared gap: {segment!r} is not seen by the fence"


def test_out_of_reach_user_git_config_aliases_are_not_seen():
    """Declared gap, not a wall: aliases and settings already in the user's git config.

    An allowed verb passes on its spelling alone; whatever the user's config
    makes it do, core.hooksPath included, is invisible on the command line.
    """
    for segment in ["git status", "git log --oneline -5", 'git commit -m "x"']:
        assert git_denial(segment) is None, f"declared gap: {segment!r} is not seen by the fence"


def test_out_of_reach_repository_hooks_and_filters_are_not_seen():
    """Declared gap, not a wall: git's own hooks and filters run commands git chooses."""
    for segment in ["git add file", 'git commit -m "x"', "git checkout feat/x"]:
        assert git_denial(segment) is None, f"declared gap: {segment!r} is not seen by the fence"


def test_out_of_reach_script_written_then_run_is_not_seen():
    """Declared gap, not a wall: a file the agent writes and then runs."""
    for segment in ["bash file.sh", "sh ./land.sh", "./land.sh", "source land.sh"]:
        assert git_denial(segment) is None, f"declared gap: {segment!r} is not seen by the fence"


def test_out_of_reach_network_client_to_forge_api_is_not_seen():
    """Declared gap, not a wall: a network client other than git and gh talks to the forge."""
    for segment in [
        "curl -X PUT https://api.github.com/repos/o/r/pulls/5/merge",
        "wget --method=PUT https://api.github.com/repos/o/r/pulls/5/merge",
    ]:
        assert git_denial(segment) is None, f"declared gap: {segment!r} is not seen by the fence"


def test_backstop_population():
    assert len(ITEM3_REFUSED) == 11
    assert len(ITEM3_REFUSED_EITHER) == 2
    assert len(ITEM3_ALLOWED) == 7
    assert len(GIT_FORBIDDEN_WORDS) == 19
    assert len(GH_FORBIDDEN_WORDS) == 10
