"""Explicit runtime states with checked transitions."""

from __future__ import annotations

import threading
from collections.abc import Callable
from enum import StrEnum

from jarvis.core.logging_config import get_logger

logger = get_logger("runtime.state")


class RuntimeState(StrEnum):
    STOPPED = "STOPPED"
    STARTING = "STARTING"
    STANDBY = "STANDBY"  # Waiting for "Hey JARVIS".
    WAKE_DETECTED = "WAKE_DETECTED"
    LISTENING = "LISTENING"
    TRANSCRIBING = "TRANSCRIBING"
    ROUTING = "ROUTING"
    THINKING = "THINKING"
    AWAITING_CONFIRMATION = "AWAITING_CONFIRMATION"
    EXECUTING = "EXECUTING"
    SPEAKING = "SPEAKING"
    FOLLOW_UP = "FOLLOW_UP"  # Listening without the wake phrase.
    PAUSED = "PAUSED"  # Microphone closed; "listen now" still works.
    MUTED = "MUTED"  # Microphone closed until the owner unmutes it.
    ERROR = "ERROR"  # The microphone or detector failed; retried automatically.
    SHUTTING_DOWN = "SHUTTING_DOWN"


_S = RuntimeState
_REST = {_S.STANDBY, _S.PAUSED, _S.MUTED, _S.ERROR, _S.SHUTTING_DOWN}
_HEARING = {_S.LISTENING, _S.FOLLOW_UP, _S.AWAITING_CONFIRMATION}
_TALK = {_S.SPEAKING, *_HEARING}

ALLOWED: dict[RuntimeState, set[RuntimeState]] = {
    _S.STOPPED: {_S.STARTING},
    _S.STARTING: {*_REST, _S.STOPPED},
    _S.STANDBY: {*_REST, _S.WAKE_DETECTED, _S.LISTENING, _S.EXECUTING, _S.SPEAKING},
    _S.WAKE_DETECTED: {*_REST, _S.LISTENING, _S.SPEAKING, _S.TRANSCRIBING},
    _S.LISTENING: {*_REST, _S.TRANSCRIBING, _S.EXECUTING, _S.SPEAKING},
    _S.TRANSCRIBING: {*_REST, *_TALK, _S.ROUTING, _S.WAKE_DETECTED},
    _S.ROUTING: {*_REST, *_TALK, _S.THINKING, _S.WAKE_DETECTED},
    _S.THINKING: {*_REST, *_TALK, _S.WAKE_DETECTED},
    _S.AWAITING_CONFIRMATION: {
        *_REST, _S.EXECUTING, _S.TRANSCRIBING, _S.FOLLOW_UP, _S.LISTENING, _S.SPEAKING
    },
    _S.EXECUTING: {*_REST, *_TALK},
    _S.SPEAKING: {*_REST, *_HEARING, _S.WAKE_DETECTED, _S.EXECUTING},
    _S.FOLLOW_UP: {
        *_REST, _S.TRANSCRIBING, _S.LISTENING, _S.EXECUTING, _S.AWAITING_CONFIRMATION, _S.SPEAKING
    },
    _S.PAUSED: {*_REST, _S.LISTENING, _S.EXECUTING, _S.SPEAKING},
    _S.MUTED: {*_REST, _S.EXECUTING, _S.SPEAKING},
    _S.ERROR: {*_REST, _S.EXECUTING, _S.SPEAKING},
    _S.SHUTTING_DOWN: {_S.STOPPED},
}


class StateMachine:
    """Holds one state. An invalid change is refused and logged, never half applied."""

    def __init__(self, on_change: Callable[[RuntimeState, RuntimeState], None] | None = None):
        self._lock = threading.RLock()
        self._state = RuntimeState.STOPPED
        self._on_change = on_change

    @property
    def state(self) -> RuntimeState:
        with self._lock:
            return self._state

    def move(self, new: RuntimeState) -> bool:
        with self._lock:
            old = self._state
            if new is old:
                return True
            if new not in ALLOWED[old]:
                logger.info("Refused state change %s -> %s.", old, new)
                return False
            self._state = new
        if self._on_change is not None:
            self._on_change(old, new)
        return True
