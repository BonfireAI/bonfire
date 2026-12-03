"""Unit-suite fixtures.

``BONFIRE_TEST_CARDS_CHECKED=1`` runs the suite as it will run the day the shipped
cards say ``hands_on.checked: true``, so that flip can be proved harmless first.
"""

from __future__ import annotations

import dataclasses
import os
import subprocess
from pathlib import Path

import pytest

from bonfire.agent.cards import Card, load_card

# Read at import: ``tests/conftest.py`` scrubs every ``BONFIRE_*`` variable before an
# engine test's body runs, so a fixture reading the environment would never see it.
CARDS_CHECKED = os.environ.get("BONFIRE_TEST_CARDS_CHECKED") == "1"


def load_card_checked(role: str, folder: Path | None = None) -> Card:
    """The shipped card, with ``hands_on.checked`` set to true."""
    card = load_card(role, folder)
    return dataclasses.replace(card, hands_on=dataclasses.replace(card.hands_on, checked=True))


@pytest.fixture(autouse=True)
def _cards_checked_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    if CARDS_CHECKED:
        monkeypatch.setattr("bonfire.engine.pipeline.load_card", load_card_checked)


def _git(repo: Path, *args: str) -> str:
    # The identity is passed per command so the test never reads or writes a global config.
    done = subprocess.run(
        (
            "git",
            "-c",
            "user.name=bonfire-test",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *args,
        ),
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


@pytest.fixture()
def bard_stage():
    """Canonical Publisher stage (file-stem: bard)."""
    from bonfire.models.plan import StageSpec

    return StageSpec(name="bard", agent_name="pr-creator", role="publisher")


@pytest.fixture
def correction_repo(tmp_path: Path) -> Path:
    """A real git repository with one commit of ``src/pkg/mod.py`` and ``tests/test_mod.py``."""
    repo = tmp_path / "repo"
    (repo / "src" / "pkg").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "src" / "pkg" / "mod.py").write_text("def f():\n    return 1\n")
    (repo / "tests" / "test_mod.py").write_text(
        "from pkg.mod import f\n\n\ndef test_f():\n    assert f() == 1\n"
    )
    _git(repo, "init", "-q")
    _git(repo, "add", "--", "src/pkg/mod.py", "tests/test_mod.py")
    _git(repo, "commit", "-q", "-m", "base")
    return repo


@pytest.fixture
def git_in():
    """Return a callable running git in a repository as the test identity."""
    return _git


@pytest.fixture
def git_head():
    """Return a callable giving the HEAD sha of a repository."""
    return lambda repo: _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def knight_edits():
    """Return a callable that changes each named file of a repository and commits nothing.

    A file that does not exist yet is created, folders included.
    """

    def edit(repo: Path, *rel_paths: str) -> None:
        for rel in rel_paths:
            path = repo / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write("# corrected\n")

    return edit
