"""RED contract tests: the census corpus passes the allow list fence.

CENSUS_FORMS holds, for every allowed verb in agent-git-census.txt (21,524
agent git invocations, 30 days), its three most used option forms as counted
there, fewer where the census shows fewer. Census rows that are tokenizer
artefacts (``--short)``, ``diff)``, ``repository``, ``$G``) and verbs the
contract refuses (merge, rebase, push) are left out. CONTRACT_EXTRAS is the
contract's Tests item 2 list verbatim, push excepted: agents no longer push.
HOOK_SAMPLE is 20 of these driven through Bonfire's pre-exec hook, as
test_security_hooks_git_fence.py drives it.
"""

from __future__ import annotations

from typing import Any

import pytest

from bonfire.dispatch.git_fence import git_denial
from tests.unit.test_git_fence_rules_round3 import HEREDOC_COMMIT

# (verb, census count of the verb, forms), the forms in census order.
CENSUS_FORMS: list[tuple[str, int, list[str]]] = [
    ("status", 4756, ["git status --short", "git status --porcelain",
                      "git status --untracked-files=all"]),
    ("diff", 4565, ["git diff --stat", "git diff -- f", "git diff --name-only"]),
    ("log", 3376, ["git log --oneline", "git log -1", "git log -3"]),
    ("show", 1907, ["git show --stat HEAD", "git show --format=%H -s HEAD",
                    "git show HEAD -- f"]),
    ("rev-parse", 1372, ["git rev-parse --short HEAD", "git rev-parse --abbrev-ref HEAD",
                         "git rev-parse --verify HEAD"]),
    ("add", 1114, ["git add -A", "git add -- f", "git add -u"]),
    ("commit", 1062, ["git commit -q -m x", "git commit -m x", "git commit -F /tmp/m"]),
    ("grep", 591, ["git grep -n foo", "git grep foo -- src", "git grep -e foo"]),
    ("branch", 233, ["git branch --show-current", "git branch -a",
                     "git branch --contains abc"]),
    ("ls-files", 232, ["git ls-files --exclude-standard", "git ls-files -z",
                       "git ls-files --others"]),
    ("worktree", 220, ["git worktree add --detach /p x", "git worktree add -b x /p base",
                       "git worktree add --force /p x"]),
    ("mv", 220, ["git mv a b", "git mv -f a b"]),
    ("archive", 217, ["git archive -o x.zip HEAD", "git archive --format=tar HEAD",
                      "git archive HEAD -- f"]),
    ("merge-base", 210, ["git merge-base --is-ancestor a b", "git merge-base -C x a b",
                         "git merge-base --format=x a b"]),
    ("checkout", 176, ["git checkout -- f", "git checkout -q x", "git checkout --theirs f"]),
    ("stash", 176, ["git stash -q", "git stash -u", "git stash -- f"]),
    ("ls-tree", 136, ["git ls-tree --name-only HEAD", "git ls-tree -r HEAD",
                      "git ls-tree HEAD -- f"]),
    ("fetch", 122, ["git fetch -q", "git fetch --no-tags origin", "git fetch --dry-run"]),
    ("restore", 86, ["git restore --staged f"]),
    ("apply", 71, ["git apply --check p.diff", "git apply -p1 p.diff", "git apply -R p.diff"]),
    ("cat-file", 64, ["git cat-file -t HEAD", "git cat-file -e HEAD"]),
    ("check-ignore", 56, ["git check-ignore -v f", "git check-ignore --no-index f",
                          "git check-ignore -q f"]),
    ("init", 45, ["git init -q", "git init --bare /x"]),
    # --global and --add are writes in the census, refused now; --get is the read.
    ("config", 32, ["git config --get user.name"]),
    ("reset", 30, ["git reset -q HEAD f", "git reset --soft HEAD~1", "git reset --keep HEAD~1"]),
    ("clone", 29, ["git clone -q /a /b", "git clone --no-hardlinks /a /b",
                   "git clone --no-checkout /a /b"]),
    ("cherry-pick", 25, ["git cherry-pick --continue", "git cherry-pick -x abc"]),
    ("rev-list", 23, ["git rev-list --count HEAD", "git rev-list --parents HEAD",
                      "git rev-list -n1 HEAD"]),
    ("ls-remote", 23, ["git ls-remote --heads origin"]),
    ("remote", 15, ["git remote -v"]),
    ("for-each-ref", 15, ["git for-each-ref --format='%(refname)' refs/heads",
                          "git for-each-ref --sort=-committerdate refs/heads"]),
    ("rm", 13, ["git rm -q f", "git rm --cached f", "git rm -r d"]),
    ("merge-tree", 8, ["git merge-tree --write-tree a b",
                       "git merge-tree --write-tree --name-only a b",
                       "git merge-tree --write-tree --messages a b"]),
    ("write-tree", 8, ["git write-tree"]),
]  # fmt: skip

CONTRACT_EXTRAS: list[str] = [
    "git -C /x status --short",
    "git log --oneline -5 2>&1",
    "git diff --stat -- a b",
    "git commit -q -F /tmp/m",
    HEREDOC_COMMIT,
    "git worktree add -b x /p base",
    "git merge-base --is-ancestor a b",
    "git status 2>/dev/null | head",
    "git log --format=%h%x09%s",
    'grep -rn "git merge" .',
]

# Refused since 2026-12-02: an unattributed git word beside a forbidden word fails closed.
CONTRACT_EXTRAS_REFUSED: list[str] = ["echo git merge"]

CORPUS: list[str] = [form for _, _, forms in CENSUS_FORMS for form in forms] + CONTRACT_EXTRAS

HOOK_SAMPLE: list[str] = [
    "git status --short",
    "git status --porcelain",
    "git diff --stat",
    "git diff --name-only",
    "git log --oneline",
    "git log -1",
    "git show --stat HEAD",
    "git rev-parse --short HEAD",
    "git add -A",
    "git commit -q -m x",
    "git grep -n foo",
    "git branch --show-current",
    "git worktree add -b x /p base",
    "git merge-base --is-ancestor a b",
    "git checkout -q x",
    "git fetch -q",
    "git -C /x status --short",
    "git log --oneline -5 2>&1",
    "git status 2>/dev/null | head",
    HEREDOC_COMMIT,
]


def test_census_verb_population():
    # 34 allowed verbs carry a census count; each has between one and three forms.
    assert len(CENSUS_FORMS) == 34
    assert all(1 <= len(forms) <= 3 for _, _, forms in CENSUS_FORMS)


def test_contract_extras_population():
    # 12 spellings in Tests item 2, less git push -u origin feat/x and echo git merge.
    assert len(CONTRACT_EXTRAS) == 10
    assert len(CONTRACT_EXTRAS_REFUSED) == 1


@pytest.mark.parametrize("segment", CONTRACT_EXTRAS_REFUSED)
def test_contract_extras_refused_by_the_backstop(segment: str):
    hit = git_denial(segment)
    assert hit is not None and hit[0] == "GF.9-unattributed-git", f"{segment!r} got {hit!r}"


def test_hook_sample_is_drawn_from_the_corpus():
    assert len(HOOK_SAMPLE) == 20
    assert len(set(HOOK_SAMPLE)) == 20
    missing = [c for c in HOOK_SAMPLE if c not in CORPUS]
    assert missing == [], f"hook sample outside the corpus: {missing!r}"


@pytest.mark.parametrize("segment", CORPUS)
def test_the_census_corpus_passes_the_fence(segment: str):
    assert git_denial(segment) is None, f"{segment!r} is an agent's everyday form"


class _CollectingBus:
    def __init__(self) -> None:
        self.events: list[Any] = []

    async def emit(self, event: Any) -> None:
        self.events.append(event)


async def _run(cmd: str, bus: _CollectingBus) -> dict[str, Any]:
    from bonfire.dispatch.security_hooks import SecurityHooksConfig, build_preexec_hook

    hook = build_preexec_hook(
        SecurityHooksConfig(emit_denial_events=True),
        bus=bus,
        session_id="sess-fence-corpus",
        agent_name="knight-fence",
    )
    return await hook(
        {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": cmd}},
        "tu1",
        {"signal": None},
    )


async def test_the_hook_reports_a_gf8_event_so_the_sample_is_not_vacuous():
    bus = _CollectingBus()
    await _run("git rebase main", bus)
    assert [e.pattern_id for e in bus.events] == ["GF.8-not-allowed"]


@pytest.mark.parametrize("cmd", HOOK_SAMPLE)
async def test_the_hook_sample_draws_no_fence_event(cmd: str):
    bus = _CollectingBus()
    await _run(cmd, bus)
    fence_ids = [e.pattern_id for e in bus.events if str(e.pattern_id).startswith("GF.")]
    assert fence_ids == [], f"{cmd!r} drew a fence event: {fence_ids!r}"
