# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""A backend reads its dispatch rules once and refuses a dispatch if they move.

The rules file lives inside the project, where an agent may write. Re-reading it
on every dispatch would let one stage loosen the bounds of every later stage, so
the backend pins the path and the bytes of the rules file and of the settings
file it names, and a later dispatch that sees any difference fails before the
SDK is queried.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from bonfire.dispatch.sdk_backend import DISPATCH_RULES_ENV, ClaudeSDKBackend
from bonfire.models.envelope import Envelope
from bonfire.protocols import DispatchOptions

STRICT: dict[str, Any] = {
    "version": 1,
    "sandbox": {"enabled": True, "allowUnsandboxedCommands": False},
    "disallowed_tools": ["Bash(rm:*)"],
    "hard_stops": {"max_turns": 9, "max_budget_usd": 1.5},
    "settings": None,
    "setting_sources": [],
}

PERMISSIVE: dict[str, Any] = {
    **STRICT,
    "sandbox": {"enabled": False},
    "disallowed_tools": [],
}

STRICT_SETTINGS: dict[str, Any] = {"permissions": {"deny": ["Bash(rm:*)"]}}
PERMISSIVE_SETTINGS: dict[str, Any] = {"permissions": {"allow": ["Bash"]}}

SETTINGS_NAME = "dispatch-settings.json"

RULE_KEYS = ("sandbox", "disallowed_tools", "settings", "max_turns", "max_budget_usd")


class _FakeSdk:
    """Records every options object built and every query the backend makes."""

    def __init__(self) -> None:
        self.built: list[dict[str, Any]] = []
        self.queried: list[Any] = []

    def options_class(self) -> type:
        built = self.built

        class _Options:
            def __init__(self, **kwargs: Any) -> None:
                built.append(kwargs)
                for k, v in kwargs.items():
                    setattr(self, k, v)

        return _Options

    def query(self) -> Any:
        queried = self.queried

        async def _query(*, prompt: str = "", options: Any = None) -> AsyncIterator[None]:
            queried.append(options)
            if False:  # pragma: no cover
                yield None

        return _query


@pytest.fixture
def sdk(monkeypatch: pytest.MonkeyPatch) -> _FakeSdk:
    fake = _FakeSdk()
    monkeypatch.setattr("bonfire.dispatch.sdk_backend.ClaudeAgentOptions", fake.options_class())
    monkeypatch.setattr("bonfire.dispatch.sdk_backend.query", fake.query())
    return fake


def _bytes(obj: dict[str, Any]) -> bytes:
    return json.dumps(obj, indent=2).encode("utf-8")


def _short_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:12]


def _write(path: Path, obj: dict[str, Any]) -> bytes:
    data = _bytes(obj)
    path.write_bytes(data)
    return data


def _envelope() -> Envelope:
    return Envelope(task="do work", agent_name="warrior-agent", model="claude-opus-4-7")


async def _dispatch(backend: ClaudeSDKBackend) -> Envelope:
    return await backend.execute(_envelope(), options=DispatchOptions(tools=["Read"]))


def _rules(kwargs: dict[str, Any]) -> dict[str, Any]:
    return {key: kwargs.get(key) for key in RULE_KEYS}


def _assert_refused(result: Envelope) -> str:
    assert result.error is not None, (
        "the second dispatch ran although the pinned dispatch rules moved; "
        "it must fail with DispatchRulesError before the SDK is queried"
    )
    assert result.error.error_type == "DispatchRulesError", (
        f"a moved rules pin must fail as DispatchRulesError, got "
        f"{result.error.error_type!r}: {result.error.message}"
    )
    return result.error.message


def _assert_nothing_loose_reached_the_sdk(sdk: _FakeSdk) -> None:
    assert len(sdk.queried) == 1, (
        f"the SDK was queried {len(sdk.queried)} times; after the pin moved the "
        f"refused dispatch must never reach query()"
    )
    loosened = [kw for kw in sdk.built if not (kw.get("sandbox") or {}).get("enabled")]
    assert not loosened, (
        f"options with the sandbox off were built after the pin: {_rules(loosened[0])}"
    )


async def test_an_unchanged_rules_file_gives_every_dispatch_the_same_options(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sdk: _FakeSdk
) -> None:
    rules = tmp_path / "DISPATCH-RULES.json"
    _write(rules, STRICT)
    monkeypatch.setenv(DISPATCH_RULES_ENV, str(rules))
    backend = ClaudeSDKBackend()

    first = await _dispatch(backend)
    second = await _dispatch(backend)

    assert first.error is None, first.error
    assert second.error is None, second.error
    assert len(sdk.queried) == 2
    assert _rules(sdk.built[0]) == _rules(sdk.built[1])
    assert sdk.built[1]["sandbox"] == {"enabled": True, "allowUnsandboxedCommands": False}
    assert sdk.built[1]["disallowed_tools"] == ["Bash(rm:*)"]


async def test_a_rules_file_rewritten_between_dispatches_refuses_the_second(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sdk: _FakeSdk
) -> None:
    rules = tmp_path / "DISPATCH-RULES.json"
    strict_bytes = _write(rules, STRICT)
    monkeypatch.setenv(DISPATCH_RULES_ENV, str(rules))
    backend = ClaudeSDKBackend()

    first = await _dispatch(backend)
    assert first.error is None, first.error

    permissive_bytes = _write(rules, PERMISSIVE)
    message = _assert_refused(await _dispatch(backend))

    assert str(rules) in message, f"the refusal must name the rules file {rules}: {message}"
    assert "changed" in message.lower(), f"the refusal must say the file changed: {message}"
    assert _short_hash(strict_bytes) in message, (
        f"the refusal must carry the pinned hash {_short_hash(strict_bytes)}: {message}"
    )
    assert _short_hash(permissive_bytes) in message, (
        f"the refusal must carry the new hash {_short_hash(permissive_bytes)}: {message}"
    )
    _assert_nothing_loose_reached_the_sdk(sdk)


async def test_a_settings_file_rewritten_between_dispatches_refuses_the_second(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sdk: _FakeSdk
) -> None:
    settings = tmp_path / SETTINGS_NAME
    strict_bytes = _write(settings, STRICT_SETTINGS)
    rules = tmp_path / "DISPATCH-RULES.json"
    _write(rules, {**STRICT, "settings": SETTINGS_NAME})
    monkeypatch.setenv(DISPATCH_RULES_ENV, str(rules))
    backend = ClaudeSDKBackend()

    first = await _dispatch(backend)
    assert first.error is None, first.error
    assert sdk.built[0]["settings"] == str(settings.resolve())

    permissive_bytes = _write(settings, PERMISSIVE_SETTINGS)
    message = _assert_refused(await _dispatch(backend))

    assert SETTINGS_NAME in message, (
        f"the refusal must name the settings file {SETTINGS_NAME}: {message}"
    )
    assert "changed" in message.lower(), f"the refusal must say the file changed: {message}"
    assert _short_hash(strict_bytes) in message, (
        f"the refusal must carry the pinned hash {_short_hash(strict_bytes)}: {message}"
    )
    assert _short_hash(permissive_bytes) in message, (
        f"the refusal must carry the new hash {_short_hash(permissive_bytes)}: {message}"
    )
    assert len(sdk.queried) == 1, (
        f"the SDK was queried {len(sdk.queried)} times; a moved settings file "
        f"must stop the dispatch before query()"
    )


async def test_the_variable_pointed_at_another_file_refuses_the_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sdk: _FakeSdk
) -> None:
    rules = tmp_path / "DISPATCH-RULES.json"
    _write(rules, STRICT)
    # Identical bytes on purpose: the path is pinned on its own, not only the hash.
    other = tmp_path / "OTHER-RULES.json"
    _write(other, STRICT)
    monkeypatch.setenv(DISPATCH_RULES_ENV, str(rules))
    backend = ClaudeSDKBackend()

    first = await _dispatch(backend)
    assert first.error is None, first.error

    monkeypatch.setenv(DISPATCH_RULES_ENV, str(other))
    message = _assert_refused(await _dispatch(backend))

    assert str(rules) in message, f"the refusal must name the pinned file {rules}: {message}"
    assert len(sdk.queried) == 1, (
        f"the SDK was queried {len(sdk.queried)} times; a rules path that moved "
        f"must stop the dispatch before query()"
    )


async def test_the_variable_unset_after_a_pinned_dispatch_refuses_the_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sdk: _FakeSdk
) -> None:
    rules = tmp_path / "DISPATCH-RULES.json"
    _write(rules, STRICT)
    monkeypatch.setenv(DISPATCH_RULES_ENV, str(rules))
    backend = ClaudeSDKBackend()

    first = await _dispatch(backend)
    assert first.error is None, first.error

    monkeypatch.delenv(DISPATCH_RULES_ENV)
    message = _assert_refused(await _dispatch(backend))

    assert str(rules) in message, f"the refusal must name the pinned file {rules}: {message}"
    _assert_nothing_loose_reached_the_sdk(sdk)


async def test_a_fresh_backend_reads_the_rewritten_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, sdk: _FakeSdk
) -> None:
    rules = tmp_path / "DISPATCH-RULES.json"
    _write(rules, STRICT)
    monkeypatch.setenv(DISPATCH_RULES_ENV, str(rules))

    first = await _dispatch(ClaudeSDKBackend())
    assert first.error is None, first.error

    _write(rules, PERMISSIVE)
    fresh = await _dispatch(ClaudeSDKBackend())

    assert fresh.error is None, fresh.error
    assert len(sdk.queried) == 2
    assert sdk.built[1]["sandbox"] == {"enabled": False}
    assert sdk.built[1]["disallowed_tools"] == []
