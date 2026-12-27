"""Permission models and risk categorization for JARVIS actions."""

from __future__ import annotations

from dataclasses import dataclass

from jarvis.core.types import CommandIntent, RiskCategory


@dataclass(frozen=True)
class PermissionRule:
    """Policy rule governing a single CommandIntent."""

    intent: CommandIntent
    risk: RiskCategory
    requires_confirmation: bool
    simulation_supported: bool
    description: str


@dataclass(frozen=True)
class PermissionDecision:
    """Outcome of evaluating an action request against SecurityPolicy."""

    allowed_to_simulate: bool
    execution_allowed: bool
    requires_confirmation: bool
    risk: RiskCategory
    reason: str
