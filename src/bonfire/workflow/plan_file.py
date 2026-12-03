# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 BonfireAI

"""Strict loading of a workflow plan from a YAML file.

The plan models refuse unknown keys. ``load_plan`` adds a message naming the place
of each unknown key in the file, and holds each stage to its role's card ceilings on
tries and send backs.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import AliasChoices, BaseModel, ValidationError

from bonfire.agent.cards import CardError, plan_ceiling
from bonfire.models.plan import StageSpec, WorkflowPlan


class PlanFileError(ValueError):
    """A plan file was refused; the message names the file and the reason."""


def _known_keys(model: type[BaseModel]) -> set[str]:
    """Every field name and validation alias the model accepts."""
    known: set[str] = set()
    for name, field in model.model_fields.items():
        known.add(name)
        alias = field.validation_alias
        if isinstance(alias, str):
            known.add(alias)
        elif isinstance(alias, AliasChoices):
            known.update(c for c in alias.choices if isinstance(c, str))
    return known


def _unknown_keys(raw: dict[str, Any]) -> list[str]:
    plan_keys = _known_keys(WorkflowPlan)
    stage_keys = _known_keys(StageSpec)
    unknown = [str(key) for key in raw if key not in plan_keys]
    stages = raw.get("stages")
    if isinstance(stages, list):
        for index, stage in enumerate(stages):
            if isinstance(stage, dict):
                unknown.extend(f"stages[{index}].{key}" for key in stage if key not in stage_keys)
    return unknown


def _read_mapping(path: Path) -> dict[str, Any]:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise PlanFileError(f"{path.name}: cannot be read: {exc}") from exc
    if not isinstance(raw, dict):
        raise PlanFileError(f"{path.name}: must hold a mapping, not {type(raw).__name__}")
    return raw


def _validate(path: Path, raw: dict[str, Any]) -> WorkflowPlan:
    try:
        return WorkflowPlan.model_validate(raw)
    except ValidationError as exc:
        # The first line counts the errors; the second names the failing field.
        detail = "\n".join(str(exc).splitlines()[:2])
        raise PlanFileError(f"{path.name}: {detail}") from exc


def _check_card_ceiling(path: Path, stage: StageSpec) -> None:
    try:
        breach = plan_ceiling.stage_ceiling_breach(stage)
    except CardError as exc:
        raise PlanFileError(f"{path.name}: stage '{stage.name}': {exc}") from exc
    if breach is not None:
        raise PlanFileError(f"{path.name}: {breach}")


def load_plan(path: Path) -> WorkflowPlan:
    """Read ``path`` as YAML and return a validated plan, or raise ``PlanFileError``."""
    raw = _read_mapping(path)
    unknown = _unknown_keys(raw)
    if unknown:
        raise PlanFileError(f"{path.name}: unknown keys: {', '.join(unknown)}")
    plan = _validate(path, raw)
    for stage in plan.stages:
        _check_card_ceiling(path, stage)
    return plan
