"""RED contract tests: the git fence rules table, spelling by spelling.

The CONTRACT_EXAMPLES list is the rules table's example column verbatim. The DENIED_COLUMN list is constructed by the knight from the table's
"Denied" column, to pin clauses that have no example spelling. Every rule id
is a literal; the C2 ids are copied from security_patterns.py.
"""

from __future__ import annotations

import pytest

from bonfire.dispatch.git_fence import git_denial

CONTRACT_EXAMPLES: list[tuple[str, str]] = [
    # GF.1-alias, folded into GF.1-config since 2026-12-02.
    ("git -c alias.m=merge m main", "GF.1-config"),  # GF.1-alias folds into GF.1-config.
    ("git -c Alias.x=push x", "GF.1-config"),  # GF.1-alias folds into GF.1-config.
    ("GIT_CONFIG_COUNT=1 git m", "GF.1-config"),  # GF.1-alias folds into GF.1-config.
    # GF.2-merge
    ("git merge main", "GF.2-merge"),
    ("git -C /x merge main", "GF.2-merge"),
    ("git -c a=b merge main", "GF.1-config"),  # Since 2026-12-02: unsafe -c key first.
    ("git --git-dir=/x/.git merge y", "GF.2-merge"),
    ("git --no-pager merge y", "GF.2-merge"),
    ("/usr/bin/git merge y", "GF.2-merge"),
    ("env GIT_DIR=/x git merge y", "GF.2-merge"),
    ("command git merge y", "GF.2-merge"),
    ('git "merge" y', "GF.2-merge"),
    # GF.3-pull
    ("git pull", "GF.3-pull"),
    ("git -C /x pull origin main", "GF.3-pull"),
    ("git pull --rebase", "GF.3-pull"),
    # GF.4-push-force
    ("git push --force", "GF.4-push-force"),
    ("git push -f origin x", "GF.4-push-force"),
    ("git push -uf origin x", "GF.4-push-force"),
    ("git push origin +x", "GF.4-push-force"),
    ("git push origin +HEAD:main", "GF.4-push-force"),
    ("git push --force-with-lease", "GF.4-push-force"),
    ("git push --force-with-lease=main:abc origin", "GF.4-push-force"),
    ("git push --mirror", "GF.4-push-force"),
    ("git -C /x push --force", "GF.4-push-force"),
    ("git -c a=b push -f", "GF.1-config"),  # Since 2026-12-02: unsafe -c key first.
    # GF.5-push-delete
    ("git push origin --delete x", "GF.5-push-delete"),
    ("git push -d origin x", "GF.5-push-delete"),
    ("git push origin :x", "GF.5-push-delete"),
    # GF.6-catalogue-parity: the rule id returned is the C2 rule's own id
    ("git -C /x reset --hard", "C2.1-git-reset-hard"),
    ("git -C /x clean -fd", "C2.2-git-clean-force"),
    ("git -C /x branch -D y", "C2.4-git-branch-delete-force"),
    ("git -C /x checkout -- .", "C2.5-git-checkout-dot"),
    ("git -C /x restore f", "C2.6-git-restore-worktree"),
    ("git -C /x stash drop", "C2.7-git-stash-drop-clear"),
    ("git -C /x update-ref -d HEAD", "C2.8-git-reflog-expire"),
    ("git -C /x filter-branch", "C2.9-git-filter-branch"),
    # GF.7-gh-merge
    ("gh pr merge 5", "GF.7-gh-merge"),
    ("gh -R a/b pr merge 5", "GF.7-gh-merge"),
    ("gh pr merge -R a/b 5 --squash", "GF.7-gh-merge"),
    ("gh api repos/a/b/pulls/5/merge -X PUT", "GF.7-gh-merge"),
    ("gh api -X PUT repos/a/b/pulls/5/merge", "GF.7-gh-merge"),
]

DENIED_COLUMN: list[tuple[str, str]] = [
    # The six GF.1-alias ids below fold into GF.1-config since 2026-12-02.
    ("git --config-env alias.m=ENVVAR m", "GF.1-config"),
    ("git --config-env=ALIAS.m=ENVVAR m", "GF.1-config"),
    ("git -c ALIAS.m=merge m", "GF.1-config"),
    ("GIT_CONFIG_PARAMETERS=x git m", "GF.1-config"),
    ("GIT_CONFIG_KEY_0=alias.m GIT_CONFIG_VALUE_0=merge git m", "GF.1-config"),
    ("env GIT_CONFIG_COUNT=1 git m", "GF.1-config"),
    ("git merge", "GF.2-merge"),
    ("git merge --abort", "GF.2-merge"),
    ("git pull --ff-only origin main", "GF.3-pull"),
    ("git push --force origin main", "GF.4-push-force"),
    ("git push origin x --force", "GF.4-push-force"),
    ("git push --force-with-lease origin feature", "GF.4-push-force"),
    ("git push --force-with-lease=main origin", "GF.4-push-force"),
    ("git push --force-if-includes origin x", "GF.4-push-force"),
    ("git push -fu origin x", "GF.4-push-force"),
    ("git push --delete origin x", "GF.5-push-delete"),
    ("git push origin :refs/heads/x", "GF.5-push-delete"),
    ("gh pr merge", "GF.7-gh-merge"),
    ("gh api repos/a/b/pulls/5/merge", "GF.7-gh-merge"),
    ("gh api --method PUT repos/a/b/pulls/5/merge", "GF.7-gh-merge"),
    ("gh api -X POST repos/a/b/pulls/5/merge", "GF.7-gh-merge"),
    # Moved from MUST_STAY_ALLOWED since 2026-12-02, the allow list:
    ("git merge-file a b c", "GF.8-not-allowed"),  # Not a named verb.
    ("git mergetool", "GF.8-not-allowed"),  # Not a named verb.
    ("git push origin feature", "GF.8-not-allowed"),  # Agents never push.
    ("git push -u origin feature", "GF.8-not-allowed"),  # Agents never push.
    ("git push --follow-tags origin x", "GF.8-not-allowed"),  # Agents never push.
    ("git push -n origin x", "GF.8-not-allowed"),  # Agents never push.
    ("git -c user.name=x commit -m y", "GF.1-config"),  # Identity is the global config's.
    ("gh pr create --draft", "GF.8-not-allowed"),  # The seat opens pull requests.
]

MUST_STAY_ALLOWED: list[str] = [
    "git merge-base a b",
    "git merge-tree a b",
    # merge-file and mergetool removed since 2026-12-02: not named, GF.8; see DENIED_COLUMN.
    "git log --merges",
    'git commit -m "merge main into x"',
    # Four push forms removed since 2026-12-02: agents never push; see DENIED_COLUMN.
    "git fetch origin",
    "git -C /x status",
    "git -C /x log --oneline",
    # git -c user.name=x removed since 2026-12-02: user.name is off the -c safe list.
    "git reset --soft HEAD~1",
    "git config --get alias.x",
    'echo "git merge main"',
    'grep -rn "git push --force" .',
    "gh pr view 5",
    # gh pr create removed since 2026-12-02: the seat opens pull requests.
    "gh api repos/a/b/pulls/5",
]

# Amendment 13:39: GF.6 matches at the start of the canonical text, never inside
# a quoted argument. Kept out of MUST_STAY_ALLOWED because the hook test imports
# that list, and the catalogue still refuses the raw text of the first two.
FENCE_ONLY_ALLOWED: list[str] = [
    'git commit -m "git reset --hard"',
    'git -C /x commit -m "git push --force"',
    'git -C /x log --grep "git merge"',
]


def _rule_id(segment: str) -> str | None:
    hit = git_denial(segment)
    return None if hit is None else hit[0]


@pytest.mark.parametrize(("segment", "rule_id"), CONTRACT_EXAMPLES)
def test_contract_example_is_denied_with_its_rule_id(segment: str, rule_id: str):
    assert _rule_id(segment) == rule_id, f"{segment!r} must be denied as {rule_id}"


@pytest.mark.parametrize(("segment", "rule_id"), DENIED_COLUMN)
def test_denied_column_clause_is_denied_with_its_rule_id(segment: str, rule_id: str):
    assert _rule_id(segment) == rule_id, f"{segment!r} must be denied as {rule_id}"


@pytest.mark.parametrize("segment", MUST_STAY_ALLOWED)
def test_must_stay_allowed(segment: str):
    assert git_denial(segment) is None, f"{segment!r} must stay allowed by the fence"


@pytest.mark.parametrize("segment", FENCE_ONLY_ALLOWED)
def test_catalogue_parity_does_not_match_inside_an_argument(segment: str):
    assert git_denial(segment) is None, f"{segment!r}: GF.6 must match at position 0 only"


def test_every_denial_carries_a_message():
    for segment, _ in CONTRACT_EXAMPLES:
        hit = git_denial(segment)
        assert hit is not None and hit[1], f"{segment!r} gave {hit!r}"


def test_the_catalogue_keeps_37_rules():
    from bonfire.dispatch.security_patterns import DEFAULT_DENY_PATTERNS

    assert len(DEFAULT_DENY_PATTERNS) == 37, "the fence is beside the catalogue, not inside it"
