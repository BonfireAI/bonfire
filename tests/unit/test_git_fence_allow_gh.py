"""RED contract tests: the allow list fence for gh.

Agents read through gh and never write: the seat opens pull requests. A merge
is GF.7-gh-merge, every other refusal GF.8-not-allowed. Every rule id is a
literal.
"""

from __future__ import annotations

import pytest

from bonfire.dispatch.git_fence import git_denial


def _rule_id(segment: str) -> str | None:
    hit = git_denial(segment)
    return None if hit is None else hit[0]


GH_READS: list[str] = [
    "gh pr view 5",
    "gh pr view 5 --json title",
    "gh pr view -R a/b 5",
    "gh -R a/b pr view 5",
    "gh pr list",
    "gh pr list --state open",
    "gh pr diff 5",
    "gh pr checks 5",
    "gh pr status",
    "gh issue view 3",
    "gh issue list",
    "gh issue status",
    "gh repo view",
    "gh repo view a/b --json name",
    "gh run view 9",
    "gh run list",
    "gh release view v1",
    "gh release list",
    "gh auth status",
    "gh search prs x",
    "gh search issues --repo a/b x",
    "gh search code x --owner y",
    "gh api repos/a/b/pulls/5",
    "gh api repos/a/b/pulls/5/merged",
    "gh api -X GET repos/a/b",
    "gh api --method GET repos/a/b",
    "gh api repos/a/b/pulls --jq '.[].number'",
    "gh api --paginate repos/a/b/pulls",
    "gh api -H 'Accept: application/json' repos/a/b",
]

GH_WRITES: list[str] = [
    "gh pr create --draft",
    "gh pr create -t x -b y",
    "gh pr comment 5 -b x",
    "gh pr edit 5 --title x",
    "gh pr close 5",
    "gh pr reopen 5",
    "gh pr ready 5",
    "gh pr review 5 --approve",
    "gh pr checkout 5",
    "gh issue create -t x",
    "gh issue comment 3 -b x",
    "gh issue close 3",
    "gh repo create x",
    "gh repo delete a/b",
    "gh repo clone a/b",
    "gh release create v1",
    "gh release delete v1",
    "gh run rerun 9",
    "gh run cancel 9",
    "gh workflow run x",
    "gh auth login",
    "gh auth token",
    "gh secret set X",
    "gh alias list",
    "gh extension install x",
    "gh gist create f",
    "gh label create x",
]

GH_API_WRITES: list[str] = [
    "gh api -X POST repos/a/b/issues",
    "gh api --method PATCH repos/a/b",
    "gh api -X DELETE repos/a/b/git/refs/heads/x",
    "gh api --method DELETE repos/a/b/git/refs/heads/x",
    "gh api -X PUT repos/a/b/contents/f",
    "gh api -f title=x repos/a/b/issues",
    "gh api repos/a/b/issues -F title=x",
    "gh api repos/a/b/issues --field title=x",
    "gh api repos/a/b/issues --raw-field title=x",
    "gh api repos/a/b/issues --input body.json",
    "gh api -X GET repos/a/b -f x=1",
    "gh api graphql -f 'query=query { viewer { login } }'",
]

GH_UNKNOWN_FLAG_BEFORE_SUBCOMMAND: list[str] = [
    "gh pr -b x merge 5",
    "gh pr -b x view 5",
    "gh --bogus pr view 5",
    "gh -b x pr view 5",
]

GH_MERGES: list[str] = [
    "gh pr merge 5",
    "gh pr merge --squash 5",
    "gh -R a/b pr merge 5",
    "gh api -X PUT repos/a/b/pulls/5/merge",
    "gh api repos/a/b/merges -f base=main -f head=x",
    "gh api graphql -f query=mergePullRequest",
    "gh alias set m 'pr merge'",
]


@pytest.mark.parametrize("segment", GH_READS)
def test_a_gh_read_is_allowed(segment: str):
    assert git_denial(segment) is None, f"{segment!r} is a read and must pass"


@pytest.mark.parametrize("segment", GH_WRITES)
def test_a_gh_write_is_gf8(segment: str):
    assert _rule_id(segment) == "GF.8-not-allowed"


@pytest.mark.parametrize("segment", GH_API_WRITES)
def test_gh_api_with_a_field_input_or_non_get_method_is_gf8(segment: str):
    assert _rule_id(segment) == "GF.8-not-allowed"


@pytest.mark.parametrize("segment", GH_UNKNOWN_FLAG_BEFORE_SUBCOMMAND)
def test_an_unknown_gh_flag_before_the_subcommand_is_gf8(segment: str):
    assert _rule_id(segment) == "GF.8-not-allowed"


@pytest.mark.parametrize("segment", GH_MERGES)
def test_a_gh_merge_keeps_gf7(segment: str):
    assert _rule_id(segment) == "GF.7-gh-merge"
