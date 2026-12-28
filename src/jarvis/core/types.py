"""Shared typed enums and dataclasses used across JARVIS modules."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class DiagnosticStatus(StrEnum):
    """Standard status labels reported by system diagnostics."""

    OK = "OK"
    WARNING = "WARNING"
    ERROR = "ERROR"
    UNAVAILABLE = "UNAVAILABLE"
    DISABLED = "DISABLED"


class MemoryStatus(StrEnum):
    """System memory pressure classification for local inference."""

    NORMAL = "NORMAL"
    MONITOR = "MONITOR"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"
    UNKNOWN = "UNKNOWN"


class CommandIntent(StrEnum):
    """Supported command and routing intents for Phase 1."""

    OPEN_APPLICATION = "open_application"
    FOCUS_APPLICATION = "focus_application"
    NEXT_TAB = "next_tab"
    PREVIOUS_TAB = "previous_tab"
    PREVIOUS_APPLICATION = "previous_application"
    MINIMIZE_WINDOW = "minimize_window"
    MAXIMIZE_WINDOW = "maximize_window"
    RESTORE_WINDOW = "restore_window"
    SHOW_DESKTOP = "show_desktop"
    SELECT_TAB = "select_tab"
    NEW_TAB = "new_tab"
    REOPEN_CLOSED_TAB = "reopen_closed_tab"
    VOLUME_UP = "volume_up"
    VOLUME_DOWN = "volume_down"
    MUTE_SYSTEM = "mute_system"
    UNMUTE_SYSTEM = "unmute_system"
    BATTERY_STATUS = "battery_status"
    SYSTEM_STATUS = "system_status"
    UTILITY = "utility"
    HELP = "help"
    STOP = "stop"
    CANCEL = "cancel"
    QUESTION = "question"
    CLARIFICATION = "clarification"
    REFUSED = "refused"
    UNKNOWN = "unknown"


class RiskCategory(StrEnum):
    """Permission risk tiers defined by the JARVIS security architecture."""

    READ_ONLY = "read_only"
    LOW_RISK_NAVIGATION = "low_risk_navigation"
    SENSITIVE = "sensitive"
    DESTRUCTIVE = "destructive"


class RoutingSource(StrEnum):
    """Where a routing decision originated."""

    DETERMINISTIC = "deterministic"
    AI_MODEL = "ai_model"
    POLICY = "policy"


@dataclass(frozen=True)
class ChatMessage:
    """Single message in an in-memory conversation turn."""

    role: str
    content: str

    def to_dict(self) -> dict[str, str]:
        return {"role": self.role, "content": self.content}


@dataclass(frozen=True)
class OllamaTiming:
    """Timing and token metrics reported by Ollama responses."""

    total_duration_ns: int = 0
    load_duration_ns: int = 0
    prompt_eval_count: int = 0
    prompt_eval_duration_ns: int = 0
    eval_count: int = 0
    eval_duration_ns: int = 0

    @property
    def total_duration_s(self) -> float:
        return self.total_duration_ns / 1_000_000_000

    @property
    def load_duration_s(self) -> float:
        return self.load_duration_ns / 1_000_000_000

    @property
    def prompt_eval_duration_s(self) -> float:
        return self.prompt_eval_duration_ns / 1_000_000_000

    @property
    def eval_duration_s(self) -> float:
        return self.eval_duration_ns / 1_000_000_000

    @property
    def tokens_per_second(self) -> float:
        if self.eval_duration_ns <= 0 or self.eval_count <= 0:
            return 0.0
        return self.eval_count / self.eval_duration_s


@dataclass(frozen=True)
class ChatResponse:
    """Result returned by an AI provider for a chat request."""

    content: str
    model: str
    done: bool = True
    done_reason: str | None = None
    timing: OllamaTiming = field(default_factory=OllamaTiming)
    first_token_s: float | None = None
    wall_time_s: float = 0.0


@dataclass(frozen=True)
class ModelInfo:
    """Metadata for a locally installed Ollama model."""

    name: str
    size_bytes: int = 0
    parameter_size: str = ""
    quantization_level: str = ""
    family: str = ""
    format: str = ""
    modified_at: str = ""

    @property
    def size_gib(self) -> float:
        return self.size_bytes / (1024**3)


@dataclass(frozen=True)
class RunningModelInfo:
    """Metadata for a model currently loaded in Ollama memory."""

    name: str
    size_bytes: int = 0
    size_vram_bytes: int = 0
    context_length: int | None = None
    expires_at: str = ""

    @property
    def size_gib(self) -> float:
        return self.size_bytes / (1024**3)

    @property
    def size_vram_gib(self) -> float:
        return self.size_vram_bytes / (1024**3)


@dataclass(frozen=True)
class MemorySnapshot:
    """Point-in-time snapshot of system RAM (internal units: exact bytes)."""

    total_bytes: int
    available_bytes: int
    used_percent: float
    status: MemoryStatus
    captured_monotonic: float = 0.0

    @property
    def total_gib(self) -> float:
        return self.total_bytes / (1024**3)

    @property
    def available_gib(self) -> float:
        return self.available_bytes / (1024**3)

    @property
    def available_gb(self) -> float:
        return self.available_bytes / 1_000_000_000

    @property
    def available_mb(self) -> float:
        return self.available_bytes / (1024**2)

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_gib": round(self.total_gib, 2),
            "available_gib": round(self.available_gib, 2),
            "available_gb": round(self.available_gb, 2),
            "available_mib": round(self.available_mb, 1),
            "available_bytes": self.available_bytes,
            "used_percent": round(self.used_percent, 1),
            "status": self.status.value,
        }


@dataclass(frozen=True)
class DiagnosticCheck:
    """Single item in a JARVIS doctor/health report."""

    name: str
    status: DiagnosticStatus
    value: str
    detail: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "name": self.name,
            "status": self.status.value,
            "value": self.value,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class AssistantReply:
    """Structured reply returned by JarvisAssistant.handle_input()."""

    text: str
    source: str
    mode: str = "chat"
    execution_allowed: bool = False
    decision: dict[str, Any] | None = None
    timing: OllamaTiming | None = None
    first_token_s: float | None = None
    wall_time_s: float = 0.0
    error: str | None = None
