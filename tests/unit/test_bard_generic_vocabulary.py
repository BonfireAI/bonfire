"""BardHandler generic-vocabulary discipline (D2, D3).

Moved whole from ``test_bard_handler.py`` to keep that file under its line
budget; the tests are unchanged. ``bard_stage`` comes from ``conftest.py``.
"""

from __future__ import annotations

from pathlib import Path

from bonfire.agent.roles import AgentRole
from bonfire.handlers.bard import BardHandler
from bonfire.models.plan import StageSpec
from bonfire.naming import ROLE_DISPLAY


class TestGenericVocabularyDiscipline:
    """D2: module exposes ROLE=AgentRole.PUBLISHER; D3: no gamified literals."""

    def test_module_exposes_role_constant_bound_to_publisher(self) -> None:
        """D2: ``bard.ROLE is AgentRole.PUBLISHER``."""
        import bonfire.handlers.bard as bard_mod

        assert hasattr(bard_mod, "ROLE"), (
            "bard.py must expose a module-level ROLE constant for generic-vocab "
            "discipline; display translation is the display layer's job."
        )
        assert bard_mod.ROLE is AgentRole.PUBLISHER
        assert isinstance(bard_mod.ROLE, AgentRole)

    def test_role_constant_value_is_publisher_string(self) -> None:
        """StrEnum value equality: ROLE == 'publisher'."""
        import bonfire.handlers.bard as bard_mod

        assert bard_mod.ROLE == "publisher"

    def test_handler_class_docstring_cites_generic_role(self) -> None:
        """BardHandler.__doc__ must cite 'publisher'."""
        assert BardHandler.__doc__ is not None
        assert "publisher" in BardHandler.__doc__.lower()

    def test_handler_module_docstring_cites_generic_role(self) -> None:
        import bonfire.handlers.bard as bard_mod

        assert bard_mod.__doc__ is not None
        assert "publisher" in bard_mod.__doc__.lower()

    def test_role_in_display_map_translates_to_bard(self) -> None:
        """ROLE_DISPLAY['publisher'].gamified == 'Bard'."""
        assert ROLE_DISPLAY["publisher"].gamified == "Bard"
        assert ROLE_DISPLAY["publisher"].professional == "Publish Agent"

    def test_handler_source_does_not_hardcode_gamified_display(self) -> None:
        """D3: no ``"Bard"`` string literal in code body (docstrings exempt)."""
        import bonfire.handlers.bard as bard_mod

        src = Path(bard_mod.__file__).read_text()
        lines = src.splitlines()
        offenders: list[tuple[int, str]] = []
        in_docstring = False
        for idx, line in enumerate(lines, start=1):
            stripped = line.strip()
            if stripped.startswith('"""') or stripped.endswith('"""'):
                in_docstring = not in_docstring
                continue
            if in_docstring or stripped.startswith("#"):
                continue
            if '"Bard"' in line or "'Bard'" in line:
                offenders.append((idx, line))
        assert not offenders, (
            f"BardHandler source must not hardcode the gamified display 'Bard' "
            f"in code -- use ROLE_DISPLAY[ROLE].gamified. Offenders: {offenders}"
        )

    def test_role_constant_matches_stage_spec_role_field(self, bard_stage: StageSpec) -> None:
        """Integration: stage.role == handler module ROLE."""
        import bonfire.handlers.bard as bard_mod

        assert bard_stage.role == bard_mod.ROLE
