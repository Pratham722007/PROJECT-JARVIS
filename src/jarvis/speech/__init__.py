"""Phase 2 push-to-talk local speech recognition subsystem.

All heavy/optional audio dependencies (`sounddevice`, `numpy`) are imported lazily
inside the functions that need them so typed text mode always starts cleanly even
when audio packages are absent.
"""

from jarvis.speech.transcriber import (
    VALID_LANGUAGES,
    EngineStatus,
    Transcriber,
    TranscriptionResult,
    VoiceState,
)

__all__ = [
    "EngineStatus",
    "Transcriber",
    "TranscriptionResult",
    "VALID_LANGUAGES",
    "VoiceState",
]
