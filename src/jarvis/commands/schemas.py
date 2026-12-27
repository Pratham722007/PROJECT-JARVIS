"""Structured schema for routing decisions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from jarvis.core.types import CommandIntent, RoutingSource


@dataclass(frozen=True)
class RoutingDecision:
    """Validated structured output produced by the command router."""

    intent: CommandIntent
    target: str | None = None
    source: RoutingSource = RoutingSource.DETERMINISTIC
    requires_confirmation: bool = False
    execution_allowed: bool = False
    mode: str = "simulation"
    message: str = ""
    latency_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "intent": self.intent.value,
            "target": self.target,
            "source": self.source.value,
            "requires_confirmation": self.requires_confirmation,
            "execution_allowed": self.execution_allowed,
            "mode": self.mode,
        }
        if self.message:
            payload["message"] = self.message
        return payload
