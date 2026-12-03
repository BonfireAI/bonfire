# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""Composition hands the one wrapped backend to the engine and every handler.

Moved whole from ``test_card_ceiling_everywhere.py`` to keep that file under its
line budget. The last assertion calls ``wrap_backend`` directly, which is all that
file's ``_wrap`` helper did.
"""

from __future__ import annotations

from pathlib import Path

from bonfire.events.bus import EventBus


def test_composition_hands_one_wrapped_backend_to_the_engine_and_the_handlers(
    tmp_path: Path,
) -> None:
    from bonfire.dispatch.card_ceiling import CardCeilingBackend, wrap_backend
    from bonfire.engine.composition import build_default_engine
    from bonfire.workflow.standard import debug

    engine = build_default_engine(debug(), project_root=tmp_path)
    assert isinstance(engine._backend, CardCeilingBackend), "the engine's backend is unwrapped"
    holders = {n: h for n, h in engine._handlers.items() if hasattr(h, "_backend")}
    assert {"wizard", "sage_correction_bounce"} <= set(holders), f"holders: {sorted(holders)}"
    strays = sorted(n for n, h in holders.items() if h._backend is not engine._backend)
    assert strays == [], f"handlers holding another backend: {strays}"
    assert wrap_backend(engine._backend, bus=EventBus()) is engine._backend
