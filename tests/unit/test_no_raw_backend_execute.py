# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""Audit: no rogue ``backend.execute()`` outside the helper and the runner.

Moved whole from ``test_wave_11_handler_dispatch_helper.py`` to keep that file
under its line budget; the test is unchanged.
"""

from __future__ import annotations


class TestNoRawBackendExecuteOutsideAllowedSites:
    """Grep audit: the only ``backend.execute(`` call sites in
    ``src/bonfire/`` must be inside the helper module
    (``dispatch/handler_runner.py``) or the runner
    (``dispatch/runner.py``). Any other site is the bus-parity bug we
    just closed re-opening.
    """

    def test_grep_reports_only_allowed_call_sites(self) -> None:
        from pathlib import Path

        src_root = Path(__file__).resolve().parents[2] / "src" / "bonfire"
        assert src_root.is_dir(), f"src tree not found at {src_root}"

        allowed = {
            "dispatch/runner.py",
            "dispatch/handler_runner.py",
        }

        offenders: list[str] = []
        for py in src_root.rglob("*.py"):
            text = py.read_text()
            if "backend.execute(" not in text:
                continue
            rel = py.relative_to(src_root).as_posix()
            if rel in allowed:
                continue
            offenders.append(rel)

        assert offenders == [], (
            f"Found raw `backend.execute(` outside the helper / runner: "
            f"{offenders}. All handler dispatches must route through "
            f"`bonfire.dispatch.handler_runner.run_handler_dispatch`."
        )
