# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""The axiom block and the role block must REACH the options, or they are prose.

The owner ruled 2026-09-01 that the cadre runs as one pipeline and that agents inherit
their prompts and keep their axioms. Before that ruling, measured: system_prompt
was never set anywhere in src/, the prompt compiler was assigned and never read,
and role differentiation was the tool list alone.
"""

from __future__ import annotations

import pytest

from bonfire.dispatch.axioms import (
    AXIOMS,
    AXIOMS_SHA256,
    DISPATCHABLE_ROLES,
    compose_system_prompt,
)


class TestTheAxiomBlockItself:
    def test_it_is_not_empty(self):
        assert len(AXIOMS.strip()) > 200

    def test_its_sha_matches_its_content(self):
        import hashlib

        assert AXIOMS_SHA256 == hashlib.sha256(AXIOMS.encode()).hexdigest()

    def test_it_carries_no_path(self):
        """Principles, no material. A system prompt is sent on every stage."""
        assert "/home/" not in AXIOMS
        assert "dealer" not in AXIOMS.lower()
        assert "wp-content" not in AXIOMS.lower()

    def test_it_carries_no_repository_or_product_name(self):
        for forbidden in ("ai-poc", "dap-core", "oceanwp", "manage-", "bitbucket"):
            assert forbidden not in AXIOMS.lower(), forbidden


class TestComposition:
    def test_every_dispatchable_role_composes_a_prompt(self):
        for role in DISPATCHABLE_ROLES:
            prompt, prov = compose_system_prompt(role)
            assert AXIOMS.strip() in prompt, role
            assert prov["role"] == role

    def test_the_axioms_are_byte_identical_across_roles(self):
        blocks = {compose_system_prompt(r)[1]["axioms_sha256"] for r in DISPATCHABLE_ROLES}
        assert blocks == {AXIOMS_SHA256}

    def test_a_role_with_a_template_reports_one(self):
        _, prov = compose_system_prompt("knight")
        assert prov["generic_role"] == "tester"
        assert prov["role_block_found"] is True

    def test_a_role_without_a_template_still_composes_and_says_so(self):
        """prover -> verifier has no packaged template. Measured 2026-09-01.

        A missing role block must not silently mean "no identity", and must not
        block the rung either. It composes with axioms only and reports the gap
        so a gate can count it.
        """
        prompt, prov = compose_system_prompt("prover")
        assert AXIOMS.strip() in prompt
        assert prov["generic_role"] == "verifier"
        assert prov["role_block_found"] is False

    def test_an_unknown_role_raises_rather_than_composing_a_bare_prompt(self):
        with pytest.raises(ValueError, match="not a dispatchable role"):
            compose_system_prompt("gardener")

    def test_the_role_block_follows_the_axioms(self):
        prompt, prov = compose_system_prompt("knight")
        assert prov["role_block_found"]
        assert prompt.index(AXIOMS.strip()) < prompt.index("Test Agent")


class TestItReachesTheRealOptionsClass:
    def test_the_composed_prompt_is_accepted_as_a_system_prompt(self):
        from claude_agent_sdk import ClaudeAgentOptions

        prompt, _ = compose_system_prompt("warrior")
        opts = ClaudeAgentOptions(system_prompt=prompt)
        assert opts.system_prompt == prompt
        assert AXIOMS.strip() in opts.system_prompt
