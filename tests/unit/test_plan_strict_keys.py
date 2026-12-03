# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""The plan models refuse a stage or plan that is missing a required field or
carries an unknown key, and an unknown key is named, so a misspelled dial
cannot pass unseen.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from bonfire.models.plan import StageSpec, WorkflowPlan, WorkflowType


def test_missing_required_fields():
    with pytest.raises(ValidationError):
        StageSpec(name="build")  # type: ignore[call-arg]


def test_unknown_key_is_refused_naming_it():
    with pytest.raises(ValidationError, match="on_gate_fail"):
        StageSpec(  # type: ignore[call-arg]
            name="build", agent_name="knight", on_gate_fail="fixer"
        )


def test_plan_unknown_key_is_refused_naming_it():
    with pytest.raises(ValidationError, match="budjet_usd"):
        WorkflowPlan(  # type: ignore[call-arg]
            name="p",
            workflow_type=WorkflowType.STANDARD,
            stages=[StageSpec(name="build", agent_name="knight")],
            budjet_usd=5,
        )
