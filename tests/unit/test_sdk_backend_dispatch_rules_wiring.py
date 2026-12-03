# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""The rules must reach the options a dispatch is handed, or they are prose."""

from __future__ import annotations

import json

import pytest

from bonfire.dispatch.sdk_backend import (
    DISPATCH_RULES_ENV,
    _apply_rules_from_env,
)

RULES: dict = {
    "version": 1,
    "sandbox": {"enabled": True, "allowUnsandboxedCommands": False},
    "disallowed_tools": ["Bash(rm:*)"],
    "hard_stops": {"max_turns": 9, "max_budget_usd": 1.5},
    "settings": None,
    "setting_sources": [],
}


@pytest.fixture
def rules_file(tmp_path):
    p = tmp_path / "DISPATCH-RULES.json"
    p.write_text(json.dumps(RULES))
    return p


class TestWhenTheEnvVarIsSet:
    def test_the_rules_reach_the_kwargs(self, rules_file, monkeypatch):
        monkeypatch.setenv(DISPATCH_RULES_ENV, str(rules_file))
        out = _apply_rules_from_env({"max_turns": 100, "model": "m"})
        assert out["disallowed_tools"] == ["Bash(rm:*)"]
        assert out["sandbox"]["enabled"] is True
        assert out["max_turns"] == 9
        assert out["model"] == "m"

    def test_a_bad_rules_file_raises_rather_than_dispatching_unbounded(
        self, tmp_path, monkeypatch
    ):
        bad = tmp_path / "bad.json"
        bad.write_text("{nope")
        monkeypatch.setenv(DISPATCH_RULES_ENV, str(bad))
        from bonfire.dispatch.dispatch_rules import DispatchRulesError

        with pytest.raises(DispatchRulesError):
            _apply_rules_from_env({})

    def test_an_absent_rules_file_raises(self, tmp_path, monkeypatch):
        monkeypatch.setenv(DISPATCH_RULES_ENV, str(tmp_path / "gone.json"))
        from bonfire.dispatch.dispatch_rules import DispatchRulesError

        with pytest.raises(DispatchRulesError):
            _apply_rules_from_env({})


class TestWhenTheEnvVarIsUnset:
    def test_the_kwargs_pass_through_unchanged(self, monkeypatch):
        monkeypatch.delenv(DISPATCH_RULES_ENV, raising=False)
        out = _apply_rules_from_env({"max_turns": 100})
        assert out == {"max_turns": 100}

    def test_the_absence_is_logged_loudly(self, monkeypatch, caplog):
        monkeypatch.delenv(DISPATCH_RULES_ENV, raising=False)
        with caplog.at_level("WARNING"):
            _apply_rules_from_env({})
        assert any(DISPATCH_RULES_ENV in r.getMessage() for r in caplog.records)


class TestTheSystemPromptReachesTheOptions:
    """A block that is composed and not passed is the defect being fixed."""

    def test_a_dispatchable_role_gets_the_axioms(self):
        from bonfire.dispatch.axioms import AXIOMS
        from bonfire.dispatch.sdk_backend import _system_prompt_for_role

        prompt, prov = _system_prompt_for_role("knight")
        assert prompt is not None
        assert AXIOMS.strip() in prompt
        assert prov["role_block_found"] is True

    def test_a_role_without_a_template_still_gets_the_axioms(self):
        from bonfire.dispatch.axioms import AXIOMS
        from bonfire.dispatch.sdk_backend import _system_prompt_for_role

        prompt, prov = _system_prompt_for_role("prover")
        assert AXIOMS.strip() in prompt
        assert prov["role_block_found"] is False

    def test_an_empty_role_gets_no_system_prompt_and_does_not_raise(self):
        """Existing callers pass no role. They must keep working unchanged."""
        from bonfire.dispatch.sdk_backend import _system_prompt_for_role

        prompt, prov = _system_prompt_for_role("")
        assert prompt is None
        assert prov["role_block_found"] is False

    def test_an_unknown_role_gets_no_system_prompt_and_does_not_raise(self):
        from bonfire.dispatch.sdk_backend import _system_prompt_for_role

        prompt, _ = _system_prompt_for_role("gardener")
        assert prompt is None
