"""Volatile, thread-safe per-session memory shared across typed and voice turns.

Never writes conversation content to disk or logs. Tracks session generation IDs
so late callbacks from cancelled or forgotten requests can never recreate stale memory.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from decimal import Decimal

# Conservative patterns to avoid keeping obvious secrets/credentials in session memory.
_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:sk-[a-zA-Z0-9]{16,}|ghp_[a-zA-Z0-9]{20,}|AIza[0-9A-Za-z\-_]{20,})\b"),
    re.compile(
        r"\b(?:password|passcode|api[_\s-]?key|secret[_\s-]?key|access[_\s-]?token)\s*[:=]\s*\S+",
        re.I,
    ),
    re.compile(r"-----BEGIN [A-Z ]+PRIVATE KEY-----"),
)


def contains_probable_secret(text: str) -> bool:
    """Return True if text appears to contain a credential or API key."""
    if not text:
        return False
    return any(pattern.search(text) for pattern in _SECRET_PATTERNS)


@dataclass(frozen=True)
class Exchange:
    """One completed (user, assistant) conversational turn."""

    user: str
    assistant: str


@dataclass(frozen=True)
class UtilityState:
    """Small typed state enabling local arithmetic and unit follow-ups without an LLM."""

    last_number: Decimal | None = None
    last_unit_category: str | None = None
    last_unit: str | None = None
    last_quantity: Decimal | None = None


class SessionMemory:
    """Volatile per-session memory with generation fencing and bounded retention."""

    def __init__(
        self,
        *,
        max_exchanges: int = 8,
        max_turn_chars: int = 4000,
    ) -> None:
        self.max_exchanges = max(0, min(int(max_exchanges), 50))
        self.max_turn_chars = max(128, min(int(max_turn_chars), 16000))
        self._lock = threading.RLock()
        self._generation = 0
        self._request_seq = 0
        self._exchanges: list[Exchange] = []
        self._utility = UtilityState()
        self._last_measured_prompt_tokens: int | None = None

    @property
    def generation(self) -> int:
        with self._lock:
            return self._generation

    @property
    def exchanges(self) -> tuple[Exchange, ...]:
        with self._lock:
            return tuple(self._exchanges)

    @property
    def utility_state(self) -> UtilityState:
        with self._lock:
            return self._utility

    @property
    def last_measured_prompt_tokens(self) -> int | None:
        with self._lock:
            return self._last_measured_prompt_tokens

    def begin_request(self) -> tuple[int, int]:
        """Issue a fresh (session_generation, request_id) fence pair."""
        with self._lock:
            self._request_seq += 1
            return self._generation, self._request_seq

    def is_generation_current(self, generation: int) -> bool:
        with self._lock:
            return self._generation == generation

    def is_request_current(self, generation: int, request_id: int) -> bool:
        with self._lock:
            return self._generation == generation and self._request_seq == request_id

    def invalidate_pending(self) -> None:
        """Invalidate any currently running request without dropping history."""
        with self._lock:
            self._request_seq += 1

    def commit_exchange(
        self,
        generation: int,
        user_text: str,
        assistant_text: str,
        *,
        measured_prompt_tokens: int | None = None,
    ) -> bool:
        """Store a completed (user, assistant) pair only if the generation is still current.

        Refuses empty text or text matching secret/credential patterns.
        """
        u = user_text.strip()
        a = assistant_text.strip()
        if not u or not a:
            return False
        if contains_probable_secret(u) or contains_probable_secret(a):
            return False

        # Cap per-turn text size conservatively so one giant response cannot crowd memory.
        if len(u) > self.max_turn_chars:
            u = u[: self.max_turn_chars]
        if len(a) > self.max_turn_chars:
            a = a[: self.max_turn_chars]

        with self._lock:
            if generation != self._generation:
                return False
            if self.max_exchanges <= 0:
                self._exchanges.clear()
                return False
            self._exchanges.append(Exchange(user=u, assistant=a))
            if len(self._exchanges) > self.max_exchanges:
                self._exchanges = self._exchanges[-self.max_exchanges :]
            if measured_prompt_tokens is not None and measured_prompt_tokens > 0:
                self._last_measured_prompt_tokens = measured_prompt_tokens
            return True

    def set_utility_number(self, generation: int, value: Decimal) -> bool:
        with self._lock:
            if generation != self._generation:
                return False
            self._utility = UtilityState(
                last_number=value,
                last_unit_category=None,
                last_unit=None,
                last_quantity=None,
            )
            return True

    def set_utility_unit(
        self,
        generation: int,
        *,
        quantity: Decimal,
        category: str,
        unit: str,
    ) -> bool:
        with self._lock:
            if generation != self._generation:
                return False
            self._utility = UtilityState(
                last_number=quantity,
                last_unit_category=category,
                last_unit=unit,
                last_quantity=quantity,
            )
            return True

    def invalidate_utility_state(self) -> None:
        """Clear numeric/unit follow-up state (on failed math or unrelated topic change)."""
        with self._lock:
            self._utility = UtilityState()

    def forget(self) -> None:
        """Drop all retained turns, utility state, and invalidate pending request IDs."""
        with self._lock:
            self._generation += 1
            self._request_seq += 1
            self._exchanges.clear()
            self._utility = UtilityState()
            self._last_measured_prompt_tokens = None

    def format_history(self) -> str:
        """Deliberate user-facing display of currently retained in-memory turns."""
        with self._lock:
            if not self._exchanges:
                return "No turns retained in this session."
            lines = [f"Retained session history ({len(self._exchanges)} exchange(s), memory only):"]
            for idx, ex in enumerate(self._exchanges, start=1):
                lines.append(f"  {idx}. You   : {ex.user}")
                lines.append(f"     JARVIS: {ex.assistant}")
            lines.append(
                "Note: /forget removes JARVIS's retained turns "
                "(does not erase terminal scrollback)."
            )
            return "\n".join(lines)
