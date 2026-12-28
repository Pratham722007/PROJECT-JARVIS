"""Structured status codes, immutable action plans, and privacy-safe execution results."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class ActionStatus(StrEnum):
    """Explicit lifecycle and verification outcomes for Phase 5 desktop actions."""

    SIMULATED = "SIMULATED"
    AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"
    DENIED = "DENIED"
    UNSUPPORTED = "UNSUPPORTED"
    ALREADY_SATISFIED = "ALREADY_SATISFIED"
    VERIFIED = "VERIFIED"
    PARTIAL = "PARTIAL"
    UNVERIFIED = "UNVERIFIED"
    FAILED = "FAILED"


@dataclass(frozen=True)
class ActionPlan:
    """Single immutable plan bound to a short-lived typed `/confirm <id>` request."""

    request_id: int
    action: str
    target_app: str | None = None
    target_hwnd: int | None = None
    target_pid: int | None = None
    target_create_time: float | None = None
    endpoint_id: str | None = None
    args: dict[str, Any] = field(default_factory=dict)
    source: str = "typed"
    expected_foreground_hwnd: int | None = None
    session_generation: int = 0
    created_at_mono: float = 0.0
    expires_at_mono: float = 0.0
    preview_text: str = ""
    side_effects: tuple[str, ...] = ()


@dataclass(frozen=True)
class ExecutionResult:
    """Content-free structured result rendered identically for text and Piper TTS."""

    status: ActionStatus
    action: str
    message: str
    spoken_message: str = ""
    target_app: str | None = None
    request_id: int | None = None
    dispatched: bool = False
    dispatch_ms: float = 0.0
    verify_ms: float = 0.0
    error_code: str = ""

    @property
    def speech_text(self) -> str:
        return self.spoken_message or self.message
