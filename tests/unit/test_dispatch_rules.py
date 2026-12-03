# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""Dispatch rules: a versioned file composed into the options a dispatch gets.

The property under test is not "the file parses". It is that every rule in the
file REACHES the object handed to the SDK. A rule that exists in a file and
never reaches the dispatch is prose.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from bonfire.dispatch.dispatch_rules import (
    DispatchRulesError,
    agent_option_kwargs,
    load_dispatch_rules,
)

MINIMAL: dict = {
    "version": 1,
    "sandbox": {
        "enabled": True,
        "allowUnsandboxedCommands": False,
        "autoAllowBashIfSandboxed": True,
        "excludedCommands": [],
    },
    "disallowed_tools": ["Bash(rm:*)", "Bash(git merge:*)"],
    "hard_stops": {"max_turns": 12, "max_budget_usd": 2.0},
    "settings": None,
    "setting_sources": [],
}


def _write(tmp_path: Path, obj: dict) -> Path:
    p = tmp_path / "DISPATCH-RULES.json"
    p.write_text(json.dumps(obj))
    return p


class TestLoading:
    def test_a_well_formed_file_loads(self, tmp_path):
        r = load_dispatch_rules(_write(tmp_path, MINIMAL))
        assert r.version == 1
        assert r.sandbox["enabled"] is True

    def test_a_missing_file_raises_rather_than_defaulting(self, tmp_path):
        with pytest.raises(DispatchRulesError, match="does not exist"):
            load_dispatch_rules(tmp_path / "absent.json")

    def test_malformed_json_raises(self, tmp_path):
        p = tmp_path / "DISPATCH-RULES.json"
        p.write_text("{not json")
        with pytest.raises(DispatchRulesError, match="is not valid JSON"):
            load_dispatch_rules(p)

    def test_an_unknown_version_raises_rather_than_guessing(self, tmp_path):
        bad = {**MINIMAL, "version": 99}
        with pytest.raises(DispatchRulesError, match="version"):
            load_dispatch_rules(_write(tmp_path, bad))


class TestEveryRuleReachesTheComposedObject:
    def test_disallowed_tools_reach_it_verbatim(self, tmp_path):
        r = load_dispatch_rules(_write(tmp_path, MINIMAL))
        kw = agent_option_kwargs(r)
        assert kw["disallowed_tools"] == ["Bash(rm:*)", "Bash(git merge:*)"]

    def test_sandbox_reaches_it_verbatim(self, tmp_path):
        r = load_dispatch_rules(_write(tmp_path, MINIMAL))
        kw = agent_option_kwargs(r)
        assert kw["sandbox"]["enabled"] is True
        assert kw["sandbox"]["allowUnsandboxedCommands"] is False

    def test_hard_stops_reach_it(self, tmp_path):
        kw = agent_option_kwargs(load_dispatch_rules(_write(tmp_path, MINIMAL)))
        assert kw["max_turns"] == 12
        assert kw["max_budget_usd"] == 2.0

    def test_setting_sources_empty_means_inherit_nothing(self, tmp_path):
        kw = agent_option_kwargs(load_dispatch_rules(_write(tmp_path, MINIMAL)))
        assert kw["setting_sources"] == []
        assert kw["settings"] is None

    def test_the_kwargs_are_accepted_by_the_real_options_class(self, tmp_path):
        """The composed object must be constructible, not merely dict-shaped."""
        from claude_agent_sdk import ClaudeAgentOptions

        kw = agent_option_kwargs(load_dispatch_rules(_write(tmp_path, MINIMAL)))
        opts = ClaudeAgentOptions(**kw)
        assert opts.disallowed_tools == ["Bash(rm:*)", "Bash(git merge:*)"]
        assert opts.sandbox is not None
        assert opts.sandbox["enabled"] is True


class TestSandboxCannotBeSilentlyWeakened:
    def test_a_disabled_sandbox_is_carried_not_corrected(self, tmp_path):
        """The composer reports what the file says. The gate judges it."""
        weak = {**MINIMAL, "sandbox": {**MINIMAL["sandbox"], "enabled": False}}
        kw = agent_option_kwargs(load_dispatch_rules(_write(tmp_path, weak)))
        assert kw["sandbox"]["enabled"] is False

    def test_a_non_mapping_sandbox_raises(self, tmp_path):
        bad = {**MINIMAL, "sandbox": ["enabled"]}
        with pytest.raises(DispatchRulesError):
            load_dispatch_rules(_write(tmp_path, bad))


class TestDocumentationIsNotPolicy:
    """A rules file documents its own tiering. That text must never be policy."""

    def test_notes_do_not_reach_the_composed_object(self, tmp_path):
        documented = {
            **MINIMAL,
            "created": "2026-09-01",
            "source": "the rule that inherited Bash permissions are deterministic",
            "notes": {"tier2": "evadable by anyone trying; not a boundary"},
        }
        r = load_dispatch_rules(_write(tmp_path, documented))
        assert r.notes["tier2"].startswith("evadable")
        kw = agent_option_kwargs(r)
        assert "notes" not in kw
        assert "source" not in kw
        assert "created" not in kw

    def test_a_documented_file_still_builds_real_options(self, tmp_path):
        from claude_agent_sdk import ClaudeAgentOptions

        documented = {**MINIMAL, "notes": {"tier2": "not a boundary"}}
        kw = agent_option_kwargs(load_dispatch_rules(_write(tmp_path, documented)))
        assert ClaudeAgentOptions(**kw).sandbox["enabled"] is True


class TestRulesAreACeiling:
    """A stage may be stricter than the canon. It may never be looser."""

    def test_rules_override_sandbox_and_disallowed_tools(self, tmp_path):
        from bonfire.dispatch.dispatch_rules import apply_dispatch_rules

        base = {"disallowed_tools": [], "sandbox": None, "max_turns": 50}
        merged = apply_dispatch_rules(base, load_dispatch_rules(_write(tmp_path, MINIMAL)))
        assert merged["disallowed_tools"] == ["Bash(rm:*)", "Bash(git merge:*)"]
        assert merged["sandbox"]["enabled"] is True

    def test_the_stricter_turn_limit_wins_when_the_stage_is_lower(self, tmp_path):
        from bonfire.dispatch.dispatch_rules import apply_dispatch_rules

        merged = apply_dispatch_rules(
            {"max_turns": 3}, load_dispatch_rules(_write(tmp_path, MINIMAL))
        )
        assert merged["max_turns"] == 3

    def test_the_stricter_turn_limit_wins_when_the_rules_are_lower(self, tmp_path):
        from bonfire.dispatch.dispatch_rules import apply_dispatch_rules

        merged = apply_dispatch_rules(
            {"max_turns": 500}, load_dispatch_rules(_write(tmp_path, MINIMAL))
        )
        assert merged["max_turns"] == 12

    def test_an_absent_stage_limit_takes_the_rules_limit(self, tmp_path):
        from bonfire.dispatch.dispatch_rules import apply_dispatch_rules

        merged = apply_dispatch_rules(
            {"max_turns": None, "max_budget_usd": None},
            load_dispatch_rules(_write(tmp_path, MINIMAL)),
        )
        assert merged["max_turns"] == 12
        assert merged["max_budget_usd"] == 2.0

    def test_the_stricter_budget_wins(self, tmp_path):
        from bonfire.dispatch.dispatch_rules import apply_dispatch_rules

        merged = apply_dispatch_rules(
            {"max_budget_usd": 0.25}, load_dispatch_rules(_write(tmp_path, MINIMAL))
        )
        assert merged["max_budget_usd"] == 0.25

    def test_untouched_keys_survive(self, tmp_path):
        from bonfire.dispatch.dispatch_rules import apply_dispatch_rules

        merged = apply_dispatch_rules(
            {"model": "claude-opus-5", "cwd": "/work"},
            load_dispatch_rules(_write(tmp_path, MINIMAL)),
        )
        assert merged["model"] == "claude-opus-5"
        assert merged["cwd"] == "/work"


class TestSettingSourcesNarrowOnly:
    """A rules file may narrow what the trust check granted, never widen it.

    The granted list is option_kwargs["setting_sources"], set by
    _resolve_setting_sources from BONFIRE_TRUST_ROOTS. A rules file that could
    replace it would grant project settings to a folder the operator never
    trusted.
    """

    @staticmethod
    def _merge(tmp_path: Path, rules_sources: list[str], base: dict) -> dict:
        from bonfire.dispatch.dispatch_rules import apply_dispatch_rules

        rules = {**MINIMAL, "setting_sources": rules_sources}
        return apply_dispatch_rules(base, load_dispatch_rules(_write(tmp_path, rules)))

    def test_rules_cannot_grant_project_when_trust_granted_nothing(self, tmp_path):
        merged = self._merge(tmp_path, ["project"], {"setting_sources": []})
        assert merged["setting_sources"] == [], (
            "rules widened setting_sources past what the trust check granted"
        )

    def test_rules_keep_project_when_trust_granted_it(self, tmp_path):
        merged = self._merge(tmp_path, ["project"], {"setting_sources": ["project"]})
        assert merged["setting_sources"] == ["project"]

    def test_empty_rules_narrow_a_granted_project_to_nothing(self, tmp_path):
        merged = self._merge(tmp_path, [], {"setting_sources": ["project"]})
        assert merged["setting_sources"] == []

    def test_an_absent_grant_grants_nothing(self, tmp_path):
        merged = self._merge(tmp_path, ["project"], {"model": "claude-opus-5"})
        assert merged["setting_sources"] == [], (
            "no setting_sources key in option_kwargs must mean nothing was granted"
        )

    def test_a_none_grant_grants_nothing(self, tmp_path):
        merged = self._merge(tmp_path, ["project"], {"setting_sources": None})
        assert merged["setting_sources"] == []

    def test_the_result_follows_the_rules_file_order(self, tmp_path):
        merged = self._merge(
            tmp_path, ["project", "user"], {"setting_sources": ["user", "project"]}
        )
        assert merged["setting_sources"] == ["project", "user"]

    def test_the_input_dict_is_not_mutated(self, tmp_path):
        base = {"setting_sources": ["user"], "model": "claude-opus-5"}
        self._merge(tmp_path, ["project", "user"], base)
        assert base == {"setting_sources": ["user"], "model": "claude-opus-5"}


class TestSettingsPathResolution:
    """The settings channel is the only one that reaches a sandboxed Bash.

    Measured with the OS sandbox on: a deny rule passed through the options
    did not stop Bash, while the same rule in a settings file did. So the path in `settings` has to
    actually resolve, and it has to resolve without a machine-specific absolute
    path baked into a versioned rules file.
    """

    def test_a_relative_settings_path_resolves_against_the_rules_file(self, tmp_path):
        settings = tmp_path / "DISPATCH-SETTINGS.json"
        settings.write_text(json.dumps({"permissions": {"deny": ["Read(//x/**)"]}}))
        rules = {**MINIMAL, "settings": "DISPATCH-SETTINGS.json"}
        kw = agent_option_kwargs(load_dispatch_rules(_write(tmp_path, rules)))
        assert kw["settings"] == str(settings)
        assert Path(kw["settings"]).is_file()

    def test_a_relative_path_in_a_subdirectory_resolves(self, tmp_path):
        sub = tmp_path / "sub"
        sub.mkdir()
        settings = sub / "s.json"
        settings.write_text("{}")
        rules = {**MINIMAL, "settings": "sub/s.json"}
        kw = agent_option_kwargs(load_dispatch_rules(_write(tmp_path, rules)))
        assert kw["settings"] == str(settings)

    def test_an_absolute_settings_path_is_left_alone(self, tmp_path):
        settings = tmp_path / "abs.json"
        settings.write_text("{}")
        rules = {**MINIMAL, "settings": str(settings)}
        kw = agent_option_kwargs(load_dispatch_rules(_write(tmp_path, rules)))
        assert kw["settings"] == str(settings)

    def test_a_settings_path_that_does_not_exist_raises_at_load(self, tmp_path):
        """A named-but-absent settings file is a boundary the caller thinks it
        has and does not. It must not reach a dispatch."""
        rules = {**MINIMAL, "settings": "not-there.json"}
        with pytest.raises(DispatchRulesError, match="settings"):
            load_dispatch_rules(_write(tmp_path, rules))

    def test_null_settings_still_means_no_settings_file(self, tmp_path):
        kw = agent_option_kwargs(load_dispatch_rules(_write(tmp_path, MINIMAL)))
        assert kw["settings"] is None


class TestTheSettingsPathIsAlwaysAbsolute:
    """A relative settings path would be resolved against the DISPATCH's cwd.

    The dispatch cwd is a worktree outside this repository, so a relative path
    would not exist there - and the CLI would proceed without the one channel a
    sandboxed Bash obeys, silently letting Bash past the deny rules.
    """

    def test_a_relative_rules_path_still_yields_an_absolute_settings_path(
        self, tmp_path, monkeypatch
    ):
        settings = tmp_path / "DISPATCH-SETTINGS.json"
        settings.write_text("{}")
        _write(tmp_path, {**MINIMAL, "settings": "DISPATCH-SETTINGS.json"})
        # Load by a RELATIVE path, as a gate invoked from a repo root would.
        monkeypatch.chdir(tmp_path)
        kw = agent_option_kwargs(load_dispatch_rules("DISPATCH-RULES.json"))
        assert Path(kw["settings"]).is_absolute(), kw["settings"]
        assert Path(kw["settings"]).is_file()

    def test_the_absolute_path_survives_a_change_of_directory(self, tmp_path):
        settings = tmp_path / "DISPATCH-SETTINGS.json"
        settings.write_text("{}")
        rules_path = _write(tmp_path, {**MINIMAL, "settings": "DISPATCH-SETTINGS.json"})
        kw = agent_option_kwargs(load_dispatch_rules(rules_path))
        # A dispatch runs with cwd elsewhere; the path must still resolve.
        assert Path(kw["settings"]).is_absolute()
        assert Path(kw["settings"]).exists()


class TestAnUnsetLimitIsNotAStricterLimit:
    """0.0 is DispatchOptions' "unset" sentinel, not a budget of zero.

    On the first monitored dispatch: DispatchOptions
    defaults max_budget_usd to 0.0, min(0.0, 2.0) took the sentinel, and the CLI
    refused to start - "must be a positive number greater than 0". The canon
    ceiling was overridden by an absence.
    """

    def test_a_zero_stage_budget_takes_the_canon_budget(self, tmp_path):
        from bonfire.dispatch.dispatch_rules import apply_dispatch_rules

        merged = apply_dispatch_rules(
            {"max_budget_usd": 0.0}, load_dispatch_rules(_write(tmp_path, MINIMAL))
        )
        assert merged["max_budget_usd"] == 2.0

    def test_a_zero_stage_turn_limit_takes_the_canon_limit(self, tmp_path):
        from bonfire.dispatch.dispatch_rules import apply_dispatch_rules

        merged = apply_dispatch_rules(
            {"max_turns": 0}, load_dispatch_rules(_write(tmp_path, MINIMAL))
        )
        assert merged["max_turns"] == 12

    def test_a_negative_stage_limit_takes_the_canon_limit(self, tmp_path):
        from bonfire.dispatch.dispatch_rules import apply_dispatch_rules

        merged = apply_dispatch_rules(
            {"max_budget_usd": -1.0}, load_dispatch_rules(_write(tmp_path, MINIMAL))
        )
        assert merged["max_budget_usd"] == 2.0

    def test_a_real_stricter_budget_still_wins(self, tmp_path):
        from bonfire.dispatch.dispatch_rules import apply_dispatch_rules

        merged = apply_dispatch_rules(
            {"max_budget_usd": 0.25}, load_dispatch_rules(_write(tmp_path, MINIMAL))
        )
        assert merged["max_budget_usd"] == 0.25
