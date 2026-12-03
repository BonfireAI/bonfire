"""RED contract tests: the allow list fence, git verb by verb.

Seat's change 1 (no agent push), change 3 (no hook skipped on commit) and the
15:04 ordering are applied. The C2 ids are copied from security_patterns.py;
where a C2 regex cannot see a refused form, the note beside the case says
which id the contract implies instead. Every rule id is a literal.
"""

from __future__ import annotations

import pytest

from bonfire.dispatch.git_fence import git_denial


def _rule_id(segment: str) -> str | None:
    hit = git_denial(segment)
    return None if hit is None else hit[0]


READ_VERBS: list[str] = [
    "git status",
    "git diff HEAD~1",
    "git log -1",
    "git show --stat HEAD",
    "git rev-parse HEAD",
    "git grep -n foo",
    "git ls-files -z",
    "git ls-tree -r HEAD",
    "git cat-file -t HEAD",
    "git check-ignore -v f",
    "git merge-base a b",
    "git merge-tree --write-tree a b",
    "git rev-list --count HEAD",
    "git for-each-ref --format='%(refname)' refs/heads",
    "git ls-remote --heads origin",
    "git blame f",
    "git describe --tags",
    "git shortlog -sn",
    "git diff-tree -r HEAD",
    "git name-rev HEAD",
    "git count-objects -v",
    "git write-tree",
    "git fsck",
    "git version",
    "git help log",
    "git format-patch -1",
    "git archive -o x.zip HEAD",
]

READ_VERB_ANY_OPTION: list[str] = [
    "git log --bogus-option",
    "git grep -e exec",
    "git grep -n exec -- src",
    "git log --grep=exec",
    "git log --grep upload-pack",
    "git show HEAD:exec.py",
]

READ_VERB_FORBIDDEN_OPTION: list[str] = [
    "git ls-remote --upload-pack=x origin",
    "git ls-remote --upload-pack x origin",
    "git ls-remote --receive-pack=x origin",
    "git archive --remote=origin --exec=x HEAD",
    "git archive --exec x HEAD",
    "git log --exec=x",
]


def test_read_verb_population():
    assert len(READ_VERBS) == 27


@pytest.mark.parametrize("segment", READ_VERBS + READ_VERB_ANY_OPTION)
def test_a_read_verb_is_allowed(segment: str):
    assert git_denial(segment) is None, f"{segment!r} is a read and must pass"


@pytest.mark.parametrize("segment", READ_VERB_FORBIDDEN_OPTION)
def test_a_read_verb_with_an_upload_receive_or_exec_option_is_gf8(segment: str):
    assert _rule_id(segment) == "GF.8-not-allowed"


WRITE_FORMS_ALLOWED: list[str] = [
    "git add -A",
    "git add -N f",
    "git commit -m x",
    "git commit --amend --no-edit",
    "git commit -am x",
    "git commit --allow-empty -m x",
    'git commit -q -m "no verify needed"',
    "git mv a b",
    "git rm -q f",
    "git apply --check p.diff",
    "git revert --no-edit HEAD",
    "git cherry-pick -x abc",
    "git init -q",
    "git restore --staged f",
    "git restore -S f",
    "git reset HEAD f",
    "git reset --mixed HEAD~1",
    "git reset --soft HEAD~1",
    "git checkout x",
    "git checkout -b x",
    "git checkout -- f",
    "git checkout --detach x",
    "git switch x",
    "git switch -c x",
    "git switch --detach x",
    "git stash",
    "git stash push -m x",
    "git stash save x",
    "git stash list",
    "git stash show -p",
    "git stash apply",
    "git stash pop",
    "git stash create",
    "git stash store abc",
    "git branch",
    "git branch --list",
    "git branch -r",
    "git branch -vv",
    "git branch x",
    "git branch x main",
    "git branch -u origin/x",
    "git branch --set-upstream-to=origin/x",
    "git branch --unset-upstream",
    "git branch --track x origin/x",
    "git tag",
    "git tag -l",
    "git tag --list",
    "git tag v1",
    "git tag -a v1 -m x",
    "git fetch",
    "git fetch origin main",
    "git fetch --prune",
    "git clone -s /a /b",
    "git clone -n /a /b",
    "git worktree list",
    "git worktree list --porcelain",
    "git worktree add /p x",
    "git config --get user.name",
    "git config --get-all x.y",
    "git config --get-regexp alias.",
    "git config --list",
    "git config -l",
    "git config --show-origin --list",
    "git config --show-scope --list",
    "git config --name-only --list",
    "git config --global --get user.name",
    "git config --list --global",
    "git remote",
    "git remote -v",
    "git remote show origin",
    "git remote get-url origin",
    "git reflog",
    "git reflog show HEAD",
    "git reflog list",
    "git clean -n",
    "git clean --dry-run",
    "git clean -n -d",
    # Implied by "symbolic-ref with two arguments" being the refused form.
    "git symbolic-ref HEAD",
    "git symbolic-ref --short HEAD",
]


# Ordering 15:04: a refused commit form is GF.8-not-allowed.
COMMIT_SKIPS_HOOKS: list[str] = [
    "git commit --no-verify -m x",
    "git commit -n -m x",
    "git commit -qn -m x",
    "git commit -nq -m x",
    "git commit -anm x",
    "git commit -m x --no-verify",
    "git -C /x commit --no-verify -m x",
    "git commit -q -n -F /tmp/m",
    # Knight's own requirement: git takes an unambiguous long option prefix.
    "git commit --no-verif -m x",
]

# C2 ids where the catalogue rule sees the form at the head of the canonical text.
C2_REFUSED: list[tuple[str, str]] = [
    ("git restore f", "C2.6-git-restore-worktree"),
    ("git restore --source=HEAD f", "C2.6-git-restore-worktree"),
    ("git restore --worktree f", "C2.6-git-restore-worktree"),
    ("git reset --hard", "C2.1-git-reset-hard"),
    ("git reset --hard HEAD~1", "C2.1-git-reset-hard"),
    ("git reset --merge", "C2.1-git-reset-hard"),
    ("git checkout -- .", "C2.5-git-checkout-dot"),
    ("git stash drop", "C2.7-git-stash-drop-clear"),
    ("git stash clear", "C2.7-git-stash-drop-clear"),
    ("git branch -D x", "C2.4-git-branch-delete-force"),
    ("git reflog expire --all", "C2.8-git-reflog-expire"),
    ("git update-ref -d HEAD", "C2.8-git-reflog-expire"),
    ("git update-ref refs/heads/x HEAD", "C2.8-git-reflog-expire"),
    ("git filter-branch", "C2.9-git-filter-branch"),
    ("git filter-repo --path x", "C2.9-git-filter-branch"),
    ("git clean -fd", "C2.2-git-clean-force"),
    ("git clean -nf", "C2.2-git-clean-force"),
    # The contract names C2 for reset --hard and checkout -- . anywhere in the
    # arguments; the C2 regexes need them first, so the fence carries the id.
    ("git reset -q --hard", "C2.1-git-reset-hard"),
    ("git reset -q --merge HEAD~1", "C2.1-git-reset-hard"),
    ("git checkout -q -- .", "C2.5-git-checkout-dot"),
]

WRITE_FORMS_REFUSED_GF8: list[str] = [
    "git checkout -f x",
    "git checkout --force x",
    # Knight's own requirement: a short cluster holding f is -f.
    "git checkout -qf x",
    "git switch -f x",
    "git switch --force x",
    "git switch --discard-changes x",
    "git stash branch x",
    "git branch -d x",
    "git branch --delete x",
    # C2.4 needs -D first; the branch rule names GF.8 for -D.
    "git branch -q -D x",
    "git branch -m a b",
    "git branch -M a b",
    "git branch --move a b",
    "git branch -c a b",
    "git branch -C a b",
    "git branch --copy a b",
    "git branch -f x main",
    "git branch --force x main",
    "git branch --edit-description",
    "git tag -d v1",
    "git tag --delete v1",
    "git tag -f v1",
    "git tag --force v1",
    "git fetch --upload-pack=x origin",
    "git fetch --upload-pack x origin",
    "git fetch --prune-tags origin",
    "git clone -c core.hooksPath=/x /a /b",
    "git clone --config core.hooksPath=/x /a /b",
    "git clone -u x /a /b",
    "git clone --upload-pack=x /a /b",
    "git clone --template=/t /a /b",
    "git worktree remove /p",
    "git worktree prune",
    "git worktree move /p /q",
    "git worktree repair",
    "git worktree lock /p",
    "git remote add x https://example.invalid/x.git",
    "git remote remove origin",
    "git remote rm origin",
    "git remote rename a b",
    "git remote set-url origin x",
    "git remote set-url --push origin x",
    "git remote prune origin",
    "git remote update",
    # The contract says reflog delete stays C2, but C2.8 matches only expire.
    "git reflog delete x",
]

CONFIG_WRITES: list[str] = [
    "git config user.name x",
    "git config --global user.name x",
    "git config --add a.b c",
    "git config --global --add a.b c",
    "git config --unset a.b",
    "git config --unset-all a.b",
    "git config --replace-all a.b c",
    "git config --edit",
    "git config -e",
    "git config set a.b c",
    "git config unset a.b",
    "git config --rename-section a b",
    "git config --remove-section a",
    "git config alias.m merge",
    "git -C /x config --local core.hooksPath /dev/null",
]

NAMED_REFUSED_VERBS: list[str] = [
    "git rebase main",
    "git rebase --continue",
    "git rebase --onto a b",
    "git symbolic-ref HEAD refs/heads/x",
    "git replace a b",
    "git notes add -m x",
    "git gc",
    "git prune",
    "git repack -a",
    "git maintenance run",
    "git submodule update",
    "git send-email x.patch",
    "git daemon",
    "git bisect start",
    "git am x.patch",
    "git read-tree x",
    "git commit-tree x -m y",
    "git clean -x",
    "git clean -i",
]

UNKNOWN_VERBS: list[str] = [
    "git frobnicate",
    "git merg main",
    "git merge-file a b c",
    "git mergetool",
    "git stage f",
    "git instaweb",
    "git fast-import",
    "git credential fill",
    "git hook run pre-commit",
    "git request-pull a b",
]


@pytest.mark.parametrize("segment", WRITE_FORMS_ALLOWED)
def test_an_allowed_write_form_passes(segment: str):
    assert git_denial(segment) is None, f"{segment!r} must pass"


@pytest.mark.parametrize("segment", COMMIT_SKIPS_HOOKS)
def test_a_commit_that_skips_hooks_is_gf8(segment: str):
    assert _rule_id(segment) == "GF.8-not-allowed"


@pytest.mark.parametrize(("segment", "rule_id"), C2_REFUSED)
def test_a_c2_form_keeps_its_c2_id(segment: str, rule_id: str):
    assert _rule_id(segment) == rule_id


@pytest.mark.parametrize("segment", WRITE_FORMS_REFUSED_GF8)
def test_a_refused_write_form_is_gf8(segment: str):
    assert _rule_id(segment) == "GF.8-not-allowed"


@pytest.mark.parametrize("segment", CONFIG_WRITES)
def test_every_config_write_is_gf1(segment: str):
    assert _rule_id(segment) == "GF.1-config"


@pytest.mark.parametrize("segment", NAMED_REFUSED_VERBS)
def test_a_named_refused_verb_is_gf8(segment: str):
    assert _rule_id(segment) == "GF.8-not-allowed"


@pytest.mark.parametrize("segment", UNKNOWN_VERBS)
def test_an_unknown_verb_is_gf8(segment: str):
    assert _rule_id(segment) == "GF.8-not-allowed"


@pytest.mark.parametrize(
    ("segment", "rule_id"),
    [
        ("git merge main", "GF.2-merge"),
        ("git merge --no-ff x", "GF.2-merge"),
        ("git merge --abort", "GF.2-merge"),
        ("git pull", "GF.3-pull"),
        ("git pull --rebase origin main", "GF.3-pull"),
        ("git send-pack origin main", "GF.4-push-force"),
    ],
)
def test_the_specific_ids_are_checked_before_gf8(segment: str, rule_id: str):
    assert _rule_id(segment) == rule_id


# Seat's change 1: no agent pushes, in any form.
PUSH_PLAIN: list[str] = [
    "git push",
    "git push origin",
    "git push origin feature",
    "git push -u origin feature",
    "git push -u origin feat/x",
    "git push --set-upstream origin x",
    "git push --follow-tags origin x",
    "git push --tags origin",
    "git push -n origin x",
    "git push --dry-run origin x",
    "git push -q origin x",
    "git push -v origin x",
    "git push --porcelain origin x",
    "git push --progress origin x",
    "git push origin HEAD:refs/heads/x",
    "git push --no-verify origin x",
    "git push --atomic origin x",
    "git push --repo=origin",
    "git push --receive-pack=x origin",
    "git push --exec=x origin",
    "git push -o ci.skip origin x",
    "git push --push-option=x origin x",
    "git -C /x push origin x",
    "git -c color.ui=never push origin x",
]

PUSH_FORCE: list[str] = [
    "git push --force",
    "git push -f origin x",
    "git push --force-with-lease",
    "git push --force-with-lease=main:abc origin",
    "git push --force-with origin main",
    "git push --forc origin main",
    "git push --force-if-includes origin x",
    "git push --mirror",
    "git push --mirr origin main",
    "git push -uf origin x",
    "git push -fu origin x",
    "git push -qf origin x",
    "git push origin +x",
    "git push origin +HEAD:main",
    "git push origin x +y",
]

PUSH_DELETE: list[str] = [
    "git push --delete origin x",
    "git push origin --delete x",
    "git push -d origin x",
    "git push -ud origin x",
    "git push -du origin x",
    "git push origin :x",
    "git push origin :refs/heads/x",
    "git push --prune origin",
    # Knight's own requirement: an abbreviated --delete is a delete form.
    "git push --delet origin x",
]


@pytest.mark.parametrize("segment", PUSH_PLAIN)
def test_a_plain_push_is_gf8(segment: str):
    assert _rule_id(segment) == "GF.8-not-allowed"


@pytest.mark.parametrize("segment", PUSH_FORCE)
def test_a_force_or_mirror_push_is_gf4(segment: str):
    assert _rule_id(segment) == "GF.4-push-force"


@pytest.mark.parametrize("segment", PUSH_DELETE)
def test_a_delete_push_is_gf5(segment: str):
    assert _rule_id(segment) == "GF.5-push-delete"


def test_gf8_carries_a_message():
    hit = git_denial("git rebase main")
    assert hit is not None and hit[0] == "GF.8-not-allowed" and hit[1]
