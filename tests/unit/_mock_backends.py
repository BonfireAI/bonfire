# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""Fake dispatch backends, shared by the pipeline tests."""

from __future__ import annotations

from bonfire.models.envelope import Envelope, ErrorDetail
from bonfire.protocols import DispatchOptions
from tests.unit._card_report_sections import _EVERY_CARD_SECTION as _SECTIONS


class _MockBackend:
    """Default-OK backend with full call capture."""

    def __init__(self, *, fail_agents: set[str] | None = None) -> None:
        self.fail_agents = fail_agents or set()
        self.calls: list[tuple[Envelope, DispatchOptions]] = []

    async def execute(self, envelope: Envelope, *, options: DispatchOptions) -> Envelope:
        self.calls.append((envelope, options))
        if envelope.agent_name in self.fail_agents:
            return envelope.with_error(
                ErrorDetail(error_type="agent", message=f"{envelope.agent_name} failed")
            )
        return envelope.with_result(f"{envelope.agent_name} done{_SECTIONS}", cost_usd=0.01)

    async def health_check(self) -> bool:
        return True
