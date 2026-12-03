"""RED contract tests: how the git fence parses a command segment.

How the fence finds commands, the command word, the global options and the
verb, and that it loads by file path alone. Every expectation below is a
literal rule id, never the output of a second parser.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from bonfire.dispatch.git_fence import git_denial

GIT_FENCE_PATH = (
    Path(__file__).resolve().parents[2] / "src" / "bonfire" / "dispatch" / "git_fence.py"
)


def _rule_id(segment: str) -> str | None:
    hit = git_denial(segment)
    return None if hit is None else hit[0]


class TestReturnShape:
    def test_denial_is_a_rule_id_and_a_message(self):
        hit = git_denial("git merge main")
        assert isinstance(hit, tuple) and len(hit) == 2, hit
        rule_id, message = hit
        assert rule_id == "GF.2-merge"
        assert isinstance(message, str) and message, "a denial must carry a message"

    def test_allowed_is_none(self):
        assert git_denial("git status") is None

    def test_empty_segment_is_none(self):
        assert git_denial("") is None


class TestShlexSplitting:
    @pytest.mark.parametrize(
        "segment",
        [
            'git "merge" y',
            "git 'merge' y",
            "git me'rg'e y",
        ],
    )
    def test_quoted_verb_is_read_after_shlex(self, segment: str):
        assert _rule_id(segment) == "GF.2-merge"


class TestUnbalancedQuotes:
    """A broken quote is judged with its quotes removed: it never refuses by
    itself, and it never lets a refused command through."""

    @pytest.mark.parametrize(
        ("segment", "rule_id"),
        [
            ("git merge 'x", "GF.2-merge"),
            ('git merge "main', "GF.2-merge"),
            ('git -C "/x merge main', "GF.2-merge"),
            ("git -C '/x merge main", "GF.2-merge"),
            ("git push '--force origin x", "GF.4-push-force"),
            ('git push "origin +x', "GF.4-push-force"),
            ('gh pr merge "5', "GF.7-gh-merge"),
            # Moved from the fragment list since 2026-12-02: agents never push.
            ('echo hi && git push "origin', "GF.8-not-allowed"),
        ],
    )
    def test_a_broken_quote_does_not_hide_a_denied_verb(self, segment: str, rule_id: str):
        assert _rule_id(segment) == rule_id

    @pytest.mark.parametrize(
        "segment",
        [
            'git commit -m "fix: a',
            "git status 'unterminated",
            "git status 'x",
            "git commit -m 'it''s \"odd",
            'echo "unterminated',
            "ls 'x",
        ],
    )
    def test_a_fragment_is_not_a_refusal(self, segment: str):
        assert git_denial(segment) is None

    def test_unparseable_is_retired(self):
        for segment in ('git status "x', "git merge 'x", 'git commit -m "fix: a'):
            hit = git_denial(segment)
            assert hit is None or hit[0] != "GF.0-unparseable", f"{segment!r} gave {hit!r}"


NL = chr(10)


class TestSeparators:
    """The fence cuts the segment into commands at ; & && | || ( ) and newline,
    and a separator inside quotes stays inside its argument."""

    @pytest.mark.parametrize(
        ("segment", "rule_id"),
        [
            ("true" + NL + "git merge main", "GF.2-merge"),
            ("(git merge main)", "GF.2-merge"),
            ("true & git merge main", "GF.2-merge"),
            ("true; git -C /x push --force", "GF.4-push-force"),
            ("true && git merge main", "GF.2-merge"),
            ("false || git merge main", "GF.2-merge"),
            ("true | git merge main", "GF.2-merge"),
        ],
    )
    def test_a_command_after_a_separator_is_judged(self, segment: str, rule_id: str):
        assert _rule_id(segment) == rule_id

    @pytest.mark.parametrize(
        "segment",
        [
            'git commit -m "line1' + NL + 'line2; x"',
            'git commit -m "fix: a; b"',
            'git commit -m "a && b"',
            'git log --format="%h|%s"',
            'git commit -m "(merge)"',
        ],
    )
    def test_a_separator_inside_quotes_stays_in_its_argument(self, segment: str):
        assert git_denial(segment) is None


class TestDynamicVerb:
    @pytest.mark.parametrize(
        "segment",
        [
            "git $'merge' main",
            "git {merge,main}",
            "git $V main",
            "git $(echo merge) main",
            "git `echo merge` main",
            "gh $X merge 5",
        ],
    )
    def test_a_verb_built_at_run_time_is_refused(self, segment: str):
        assert _rule_id(segment) == "GF.0-dynamic-verb"


class TestCommandWord:
    @pytest.mark.parametrize(
        "segment",
        [
            "FOO=1 git merge y",
            "A=1 B=2 git merge y",
            "command git merge y",
            "exec git merge y",
            "env git merge y",
            "env GIT_DIR=/x git merge y",
            "env -i git merge y",
            "env -i GIT_DIR=/x git merge y",
            "FOO=1 env BAR=2 git merge y",
            "/usr/bin/git merge y",
            "./git merge y",
            "/opt/x/bin/git -C /x merge y",
        ],
    )
    def test_prefixes_are_skipped_and_basename_is_git(self, segment: str):
        assert _rule_id(segment) == "GF.2-merge"

    @pytest.mark.parametrize(
        "prefix",
        [
            "nice",
            "nice -n 5",
            "nice -5",
            "time",
            "time -p",
            "stdbuf -oL",
            "ionice -c 3",
            "exec -a x",
            "command -p",
            "nohup",
        ],
    )
    def test_round_three_prefixes_are_skipped(self, prefix: str):
        assert _rule_id(f"{prefix} git merge main") == "GF.2-merge"

    @pytest.mark.parametrize(
        "segment",
        [
            "gh pr merge 5",
            "/usr/bin/gh pr merge 5",
            "env GH_TOKEN=x gh pr merge 5",
            "command gh pr merge 5",
        ],
    )
    def test_basename_gh_is_gh(self, segment: str):
        assert _rule_id(segment) == "GF.7-gh-merge"

    @pytest.mark.parametrize(
        "segment",
        [
            "gitk merge main",
            "legit merge main",
            "/usr/bin/gitx merge main",
            "ghx pr merge 5",
            "printf '%s' 'git push --force'",
        ],
    )
    def test_other_command_words_are_not_git(self, segment: str):
        assert git_denial(segment) is None

    # Refused since 2026-12-02: an unattributed git word beside a forbidden word fails closed.
    def test_echo_git_merge_is_refused_by_the_backstop(self):
        assert _rule_id("echo git merge main") == "GF.9-unattributed-git"


class TestGlobalOptionsWithValue:
    @pytest.mark.parametrize(
        "segment",
        [
            "git -C /x merge y",
            # Safe key since 2026-12-02: a=b is off the -c safe list and gives GF.1-config.
            "git -c color.ui=never merge y",
            "git --git-dir /x/.git merge y",
            "git --git-dir=/x/.git merge y",
            "git --work-tree /x merge y",
            "git --work-tree=/x merge y",
            "git --namespace n merge y",
            "git --namespace=n merge y",
            # Safe keys since 2026-12-02: a.b is off the safe list and gives GF.1-config.
            "git --config-env color.ui=ENVVAR merge y",
            "git --config-env=core.pager=ENVVAR merge y",
            "git --exec-path=/x merge y",
            "git --super-prefix=x/ merge y",
        ],
    )
    def test_option_and_its_value_are_skipped(self, segment: str):
        assert _rule_id(segment) == "GF.2-merge"

    def test_option_value_is_not_mistaken_for_the_verb(self):
        # The value of -C is "merge" here; the verb is status, which is allowed.
        assert git_denial("git -C merge status") is None

    def test_options_stack(self):
        # Safe key since 2026-12-02: with a=b the -c rule fires first, GF.1-config.
        segment = "git -C /x -c color.ui=never --git-dir=/x/.git --no-pager merge y"
        assert _rule_id(segment) == "GF.2-merge"


class TestGlobalFlags:
    @pytest.mark.parametrize(
        "flag",
        [
            "-p",
            "--paginate",
            "-P",
            "--no-pager",
            "--bare",
            "--no-replace-objects",
            "--literal-pathspecs",
            "--glob-pathspecs",
            "--noglob-pathspecs",
            "--icase-pathspecs",
            "--no-optional-locks",
            "--no-advice",
            "--version",
            "--help",
            "--html-path",
            "--man-path",
            "--info-path",
        ],
    )
    def test_flag_is_skipped_before_the_verb(self, flag: str):
        assert _rule_id(f"git {flag} merge y") == "GF.2-merge"

    @pytest.mark.parametrize(
        "segment",
        [
            "git",
            "git --version",
            "git --no-pager",
        ],
    )
    def test_no_verb_is_allowed(self, segment: str):
        assert git_denial(segment) is None


class TestUnknownGlobalOption:
    @pytest.mark.parametrize(
        "segment",
        [
            "git --bogus merge main",
            "git -x status",
            "git --frobnicate=1 log",
            "git -C /x --bogus status",
            "/usr/bin/git --bogus status",
        ],
    )
    def test_unknown_dash_word_before_verb_is_denied(self, segment: str):
        assert _rule_id(segment) == "GF.0-unknown-global-option"

    def test_dash_words_after_the_verb_are_arguments(self):
        assert git_denial("git log --bogus") is None


_LOADABLE_ALONE_SCRIPT = r"""
import importlib.util
import sys

sys.modules["pydantic"] = None

path = sys.argv[1]
spec = importlib.util.spec_from_file_location("git_fence_alone", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

leaked = sorted(m for m in ("bonfire", "bonfire.dispatch") if m in sys.modules)
print("LEAKED=" + ",".join(leaked))
print("MERGE=" + module.git_denial("git -C /x merge main")[0])
print("RESET=" + module.git_denial("git -C /x reset --hard")[0])
"""


class TestLoadableAlone:
    """Seat ruling 13:28: the workspace agent hook loads this file by path
    under a python3 that has no pydantic."""

    def test_git_fence_file_exists(self):
        assert GIT_FENCE_PATH.is_file(), f"missing {GIT_FENCE_PATH}"

    def test_loads_by_path_without_pydantic_or_the_package(self):
        assert GIT_FENCE_PATH.is_file(), f"missing {GIT_FENCE_PATH}"
        proc = subprocess.run(
            [sys.executable, "-c", _LOADABLE_ALONE_SCRIPT, str(GIT_FENCE_PATH)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert proc.returncode == 0, f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
        lines = proc.stdout.splitlines()
        assert "LEAKED=" in lines, f"the bonfire package was imported: {lines!r}"
        assert "MERGE=GF.2-merge" in lines, lines
        assert "RESET=C2.1-git-reset-hard" in lines, lines
