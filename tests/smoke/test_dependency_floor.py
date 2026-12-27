# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""Smoke: the declared Jinja2 range excludes releases with known sandbox breakouts.

``bonfire.prompt.templates`` renders inside Jinja's sandbox. GHSA-q2x7-8rv6-6q7h
and GHSA-gmj6-6f8f-6699 are fixed in 3.1.5, GHSA-cpwx-vrp4-4pq7 in 3.1.6.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

REPO_ROOT = Path(__file__).resolve().parents[2]


def _jinja_requirement() -> Requirement:
    """The single jinja2 entry in the runtime dependencies."""
    with (REPO_ROOT / "pyproject.toml").open("rb") as fh:
        declared = tomllib.load(fh)["project"]["dependencies"]
    found = [r for r in map(Requirement, declared) if canonicalize_name(r.name) == "jinja2"]
    assert len(found) == 1, f"expected exactly one jinja2 dependency, found {len(found)}: {found}"
    return found[0]


@pytest.mark.parametrize("version", ["3.0", "3.1.4", "3.1.5"])
def test_vulnerable_jinja_is_refused(version: str) -> None:
    requirement = _jinja_requirement()
    assert not requirement.specifier.contains(version), (
        f"{str(requirement)!r} accepts Jinja2 {version}, which has a known sandbox breakout"
    )


def test_first_fixed_jinja_is_accepted() -> None:
    requirement = _jinja_requirement()
    assert requirement.specifier.contains("3.1.6"), f"{str(requirement)!r} refuses Jinja2 3.1.6"
