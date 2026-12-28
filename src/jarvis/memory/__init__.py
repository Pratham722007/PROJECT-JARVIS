"""Volatile, in-memory session state and conservative context budgeting (Phase 3).

No dialogue is ever persisted to disk, logs, configs, or benchmark outputs.
"""

from jarvis.memory.context import (
    ContextBudgetReport,
    ContextOverflowError,
    estimate_tokens,
    pack_context_messages,
)
from jarvis.memory.session import Exchange, SessionMemory, UtilityState

__all__ = [
    "ContextBudgetReport",
    "ContextOverflowError",
    "Exchange",
    "SessionMemory",
    "UtilityState",
    "estimate_tokens",
    "pack_context_messages",
]
