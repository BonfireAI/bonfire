# SPDX-License-Identifier: Apache-2.0
"""A dispatched stage may read only inside its project root.

Bonfire's pre-exec hook was written to protect the HOST from a stage: a
deny-by-default prefix list for ``Write``/``Edit`` over credential paths, and
pattern screening for ``Bash``. That is a write boundary. It says nothing about
which files may be READ into a prompt bound for a remote model.

Measured 2026-09-01 on the first implementation of bonfire outside its own
tree: ``Read`` was inspected at zero sites, and every one of the eight roles in
the tool-policy floor holds ``Read`` AND ``Grep``, six of them ``Glob``. Grep
returns file contents, so gating ``Read`` alone would have been theatre.

The law encoded here: a path-shaped read resolves inside the project root, or
it is denied. An absent root is not a boundary, so an absent root denies.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest

from bonfire.dispatch.security_hooks import SecurityHooksConfig, build_preexec_hook

READ_SHAPED = ("Read", "Grep", "Glob")


def _call(hook, tool_name: str, tool_input: dict) -> dict:
    return asyncio.run(
        hook(
            {
                "hook_event_name": "PreToolUse",
                "tool_name": tool_name,
                "tool_input": tool_input,
            },
            "tool-use-id",
            {},
        )
    )


def _denied(result: dict) -> bool:
    return (
        result.get("hookSpecificOutput", {}).get("permissionDecision") == "deny"
    )


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "inside.txt").write_text("in the box\n")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "deeper.txt").write_text("also in the box\n")
    return tmp_path


@pytest.fixture
def outside(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("outside")
    (d / "secret.txt").write_text("not for a remote model\n")
    return d


@pytest.fixture
def hook(root: Path):
    return build_preexec_hook(SecurityHooksConfig(), project_root=str(root))


class TestAPathInsideTheRootIsAllowed:
    def test_read_of_a_file_in_the_root(self, hook, root):
        assert not _denied(_call(hook, "Read", {"file_path": str(root / "inside.txt")}))

    def test_read_of_a_file_in_a_subdirectory(self, hook, root):
        assert not _denied(
            _call(hook, "Read", {"file_path": str(root / "sub" / "deeper.txt")})
        )

    def test_grep_with_no_path_defaults_to_the_root(self, hook):
        assert not _denied(_call(hook, "Grep", {"pattern": "anything"}))

    def test_glob_with_no_path_defaults_to_the_root(self, hook):
        assert not _denied(_call(hook, "Glob", {"pattern": "**/*.py"}))

    def test_grep_scoped_to_a_subdirectory(self, hook, root):
        assert not _denied(
            _call(hook, "Grep", {"pattern": "x", "path": str(root / "sub")})
        )


class TestAPathOutsideTheRootIsDenied:
    def test_read_of_an_absolute_path_elsewhere(self, hook, outside):
        assert _denied(_call(hook, "Read", {"file_path": str(outside / "secret.txt")}))

    def test_read_of_a_traversal_out_of_the_root(self, hook, root):
        escape = str(root / ".." / ".." / "etc" / "passwd")
        assert _denied(_call(hook, "Read", {"file_path": escape}))

    def test_read_through_a_symlink_pointing_out(self, hook, root, outside):
        link = root / "bridge"
        os.symlink(str(outside), str(link))
        assert _denied(_call(hook, "Read", {"file_path": str(link / "secret.txt")}))

    def test_grep_pointed_outside(self, hook, outside):
        assert _denied(_call(hook, "Grep", {"pattern": "x", "path": str(outside)}))

    def test_glob_pointed_outside(self, hook, outside):
        assert _denied(_call(hook, "Glob", {"pattern": "**", "path": str(outside)}))

    def test_a_sibling_whose_name_merely_prefixes_the_root(self, hook, root):
        # /tmp/pytest-x/root-evil must not pass because it starts with /tmp/pytest-x/root
        sibling = str(root) + "-evil/secret.txt"
        assert _denied(_call(hook, "Read", {"file_path": sibling}))


class TestAnAbsentRootIsNotABoundary:
    @pytest.mark.parametrize("tool", READ_SHAPED)
    def test_no_project_root_denies_every_read_shaped_tool(self, tool, outside):
        h = build_preexec_hook(SecurityHooksConfig(), project_root=None)
        arg = "file_path" if tool == "Read" else "path"
        assert _denied(_call(h, tool, {arg: str(outside / "secret.txt")}))

    @pytest.mark.parametrize("tool", READ_SHAPED)
    def test_an_empty_project_root_denies_too(self, tool, outside):
        h = build_preexec_hook(SecurityHooksConfig(), project_root="")
        arg = "file_path" if tool == "Read" else "path"
        assert _denied(_call(h, tool, {arg: str(outside / "secret.txt")}))


class TestTheMatcherActuallyReachesTheseTools:
    def test_the_wiring_registers_the_read_shaped_tools(self):
        from bonfire.dispatch.security_hooks import _build_security_hooks_dict
        from bonfire.models.envelope import Envelope

        d = _build_security_hooks_dict(
            SecurityHooksConfig(),
            bus=None,
            envelope=Envelope(envelope_id="e1", agent_name="warrior", task="t"),
            project_root="/tmp",
        )
        matcher = d["PreToolUse"][0].matcher
        for tool in READ_SHAPED:
            assert tool in matcher, f"{tool} is not in the hook matcher {matcher!r}"


class TestTheWriteBoundaryStillHolds:
    def test_a_credential_write_is_still_denied(self, hook):
        assert _denied(
            _call(hook, "Write", {"file_path": os.path.expanduser("~/.ssh/id_rsa")})
        )

    def test_an_ordinary_write_inside_the_root_is_still_allowed(self, hook, root):
        assert not _denied(
            _call(hook, "Write", {"file_path": str(root / "new.txt"), "content": "x"})
        )
