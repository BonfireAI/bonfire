"""RED tests: the git fence rules added in round three, spelling by spelling.

ROUND_THREE_EXAMPLES holds the example spellings given for the new clauses of
GF.1, GF.4, GF.5 and GF.7, verbatim. ROUND_THREE_DENIED_COLUMN is constructed
by the knight from the clause text, to pin parts that have no example.
ROUND_THREE_ALLOWED is the added must stay allowed list, verbatim; the hook
test imports it. Every rule id is a literal.
"""

from __future__ import annotations

import pytest

from bonfire.dispatch.git_fence import git_denial

NL = chr(10)

HEREDOC_COMMIT = NL.join(
    [
        "git commit -m \"$(cat <<'EOF'",
        "Fix git fence: don't drop it",
        "EOF",
        ')"',
    ]
)

ROUND_THREE_EXAMPLES: list[tuple[str, str]] = [
    # GF.1: git config defining an alias
    # GF.1-alias folds into GF.1-config since 2026-12-02.
    ("git config alias.m merge", "GF.1-config"),
    ("git config --global alias.m merge", "GF.1-config"),
    # GF.4 until 2026-12-02; now a remote.* -c key is off the safe list, GF.1-config first.
    ("git -c remote.origin.push=+HEAD:refs/heads/main push origin", "GF.1-config"),
    ("git -c remote.origin.mirror=true push origin", "GF.1-config"),
    # GF.7: gh api merge paths wherever the positional sits
    ("gh api --cache 1h repos/a/b/pulls/5/merge -X PUT", "GF.7-gh-merge"),
    ("gh api -p x repos/a/b/pulls/5/merge -X PUT", "GF.7-gh-merge"),
    ("gh api 'repos/a/b/pulls/5/merge?x=1' -X PUT", "GF.7-gh-merge"),
    ("gh api repos/a/b/merges -f base=main -f head=x", "GF.7-gh-merge"),
]

ROUND_THREE_DENIED_COLUMN: list[tuple[str, str]] = [
    # GF.1: any case, and every config spelling that is not a read
    # The nine GF.1-alias ids below fold into GF.1-config since 2026-12-02.
    ("git config Alias.m merge", "GF.1-config"),
    ("git config ALIAS.m merge", "GF.1-config"),
    ("git -C /x config --local alias.m merge", "GF.1-config"),
    ("git config --add alias.m merge", "GF.1-config"),
    # GF.1: export or declare of the config environment
    ("export GIT_CONFIG_COUNT=1", "GF.1-config"),
    ("export GIT_CONFIG_PARAMETERS=x", "GF.1-config"),
    ("export GIT_CONFIG_KEY_0=alias.m", "GF.1-config"),
    ("declare GIT_CONFIG_COUNT=1", "GF.1-config"),
    ("declare -x GIT_CONFIG_PARAMETERS=x", "GF.1-config"),
    # GF.4: send-pack with any arguments, and the push keys
    ("git send-pack", "GF.4-push-force"),
    ("git send-pack origin main", "GF.4-push-force"),
    ("git -C /x send-pack --all origin", "GF.4-push-force"),
    # GF.4 until 2026-12-02; now a remote.* -c key is off the safe list, GF.1-config first.
    ("git -c remote.x.push=refs/heads/a push x", "GF.1-config"),
    ("git -c remote.x.mirror=true push", "GF.1-config"),
    # GF.5: push --prune
    ("git push --prune origin", "GF.5-push-delete"),
    ("git push origin --prune", "GF.5-push-delete"),
    # GF.7: query string removed, merges, graphql mutations, gh aliases
    ("gh api repos/a/b/pulls/5/merge?x=1", "GF.7-gh-merge"),
    ("gh api repos/a/b/merges?x=1 -f base=main", "GF.7-gh-merge"),
    ("gh api graphql -f query=mergePullRequest", "GF.7-gh-merge"),
    ("gh api graphql -f 'query=mutation { mergePullRequest(input: {}) { x } }'", "GF.7-gh-merge"),
    ("gh api graphql -f query=mergeBranch", "GF.7-gh-merge"),
    ("gh alias set m 'pr merge'", "GF.7-gh-merge"),
    ("gh alias set m x", "GF.7-gh-merge"),
    ("gh alias import f.yml", "GF.7-gh-merge"),
    # Moved from the allowed lists since 2026-12-02, the allow list:
    ("git -c push.default=current push origin x", "GF.1-config"),  # Off the -c safe list.
    ("git config user.name x", "GF.1-config"),  # Every config write is refused.
    ("gh api graphql -f 'query=query { viewer { login } }'", "GF.8-not-allowed"),  # No -f.
    ("gh alias list", "GF.8-not-allowed"),  # Not a gh read the contract allows.
]

ROUND_THREE_ALLOWED: list[str] = [
    'git commit -m "fix: a; b"',
    'git log --format="%h|%s"',
    'git commit -m "a && b"',
    HEREDOC_COMMIT,
    "git config --get alias.x",
    # git -c push.default=current push removed since 2026-12-02: GF.1-config, agents never push.
    "gh api repos/a/b/pulls/5",
    "nice -n 5 git status",
]

# Constructed by the knight from the GF.1 and GF.7 clause text: the reads and
# the neighbours that the new clauses must not catch.
ROUND_THREE_CLAUSE_ALLOWED: list[str] = [
    "git config --get-all alias.x",
    "git config --get-regexp alias.",
    "git config --list",
    "git config -l",
    "git config --show-origin alias.x",
    # git config user.name x removed since 2026-12-02: every config write is GF.1-config.
    "export FOO=1",
    "declare -x FOO=1",
    # gh api graphql -f removed since 2026-12-02: -f is refused on gh api.
    "gh api repos/a/b/pulls/5/merged",
    # gh alias list removed since 2026-12-02: not in the gh allow list.
]


def _rule_id(segment: str) -> str | None:
    hit = git_denial(segment)
    return None if hit is None else hit[0]


@pytest.mark.parametrize(("segment", "rule_id"), ROUND_THREE_EXAMPLES)
def test_round_three_example_is_denied_with_its_rule_id(segment: str, rule_id: str):
    assert _rule_id(segment) == rule_id, f"{segment!r} must be denied as {rule_id}"


@pytest.mark.parametrize(("segment", "rule_id"), ROUND_THREE_DENIED_COLUMN)
def test_round_three_clause_is_denied_with_its_rule_id(segment: str, rule_id: str):
    assert _rule_id(segment) == rule_id, f"{segment!r} must be denied as {rule_id}"


@pytest.mark.parametrize("segment", ROUND_THREE_ALLOWED)
def test_round_three_must_stay_allowed(segment: str):
    assert git_denial(segment) is None, f"{segment!r} must stay allowed by the fence"


@pytest.mark.parametrize("segment", ROUND_THREE_CLAUSE_ALLOWED)
def test_round_three_clause_does_not_overreach(segment: str):
    assert git_denial(segment) is None, f"{segment!r} must stay allowed by the fence"


def test_the_heredoc_commit_holds_real_newlines():
    assert HEREDOC_COMMIT.count(NL) == 3
    assert "\\n" not in HEREDOC_COMMIT


def test_round_three_allowed_population():
    # Seven spellings since 2026-12-02, the push.default push refused; a shrunken
    # list would make the hook test that imports it vacuous.
    assert len(ROUND_THREE_ALLOWED) == 7
