# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""The axiom block and the role block must REACH the options, or they are prose.

The stages run as one pipeline, and each agent inherits its prompt and keeps the shared
axioms. Before this module, measured: system_prompt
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
        for forbidden in ("/home/", "/Users/", "C:\\"):
            assert forbidden not in AXIOMS, f"the axioms carry an absolute path: {forbidden!r}"

    def test_it_carries_no_address_or_hosting_name(self):
        """No URL, no email address, no code host: markers of project specific material."""
        for forbidden in ("://", "@", "github.com", "gitlab", "bitbucket"):
            assert forbidden not in AXIOMS.lower(), f"the axioms carry {forbidden!r}"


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
        """prover -> verifier has no packaged template.

        A missing role block must not silently mean "no identity", and must not
        block the run either. It composes with axioms only and reports the gap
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


class TestAProjectRootGivenAsAString:
    """``compose_system_prompt`` takes ``project_root`` as a ``str``; the compiler is
    typed ``Path | None``. A project identity block must still be found, because a
    broad except below the compiler call would turn any failure into "no block".

    The prover resolves to ``verifier``, which has no packaged template, so a block
    found here can only have come from the project root.
    """

    _MARKER = "Project verifier identity, loaded from a str root."

    def _tree(self, tmp_path):
        block = tmp_path / "agents" / "verifier" / "identity_block.md"
        block.parent.mkdir(parents=True)
        block.write_text(f"# Verifier\n\n{self._MARKER}\n", encoding="utf-8")
        return str(tmp_path)

    def test_the_project_block_is_found(self, tmp_path):
        root = self._tree(tmp_path)
        assert isinstance(root, str)
        _, prov = compose_system_prompt("prover", project_root=root)
        assert prov["role_block_found"] is True, (
            f"a str project_root {root!r} with agents/verifier/identity_block.md "
            "composed with no role block"
        )

    def test_the_project_block_text_reaches_the_prompt(self, tmp_path):
        prompt, _ = compose_system_prompt("prover", project_root=self._tree(tmp_path))
        assert self._MARKER in prompt, "the project identity block's text is not in the prompt"
        assert prompt.index(AXIOMS.strip()) < prompt.index(self._MARKER)


class TestItReachesTheRealOptionsClass:
    def test_the_composed_prompt_is_accepted_as_a_system_prompt(self):
        from claude_agent_sdk import ClaudeAgentOptions

        prompt, _ = compose_system_prompt("warrior")
        opts = ClaudeAgentOptions(system_prompt=prompt)
        assert opts.system_prompt == prompt
        assert AXIOMS.strip() in opts.system_prompt
