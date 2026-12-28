"""Replaceable speech-to-text interfaces, states, and result types."""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import StrEnum

VALID_LANGUAGES = frozenset({"auto", "en", "hi"})


class VoiceState(StrEnum):
    """Explicit lifecycle states for push-to-talk voice requests."""

    IDLE = "IDLE"
    LISTENING = "LISTENING"
    TRANSCRIBING = "TRANSCRIBING"
    REVIEW = "REVIEW"
    ROUTING = "ROUTING"
    ANSWERING = "ANSWERING"
    CANCELLING = "CANCELLING"


@dataclass(frozen=True)
class EngineStatus:
    """Read-only availability report for a local speech recognition engine."""

    engine_name: str
    executable_found: bool
    executable_path: str | None
    model_found: bool
    model_path: str | None
    model_size_bytes: int = 0
    ready: bool = False
    detail: str = ""


@dataclass(frozen=True)
class TranscriptionResult:
    """Structured result returned by a local transcriber (no fabricated confidence)."""

    text: str
    language: str = "auto"
    duration_s: float = 0.0
    processing_s: float = 0.0
    is_blank: bool = False
    error: str | None = None


class Transcriber(ABC):
    """Contract for replaceable offline speech-to-text backends."""

    @abstractmethod
    def get_status(self) -> EngineStatus:
        """Inspect engine binary and model availability without running inference."""

    @abstractmethod
    def transcribe_pcm(
        self,
        pcm_int16_bytes: bytes,
        *,
        sample_rate_hz: int = 16000,
        language: str = "auto",
        cancel_event: threading.Event | None = None,
    ) -> TranscriptionResult:
        """Transcribe 16 kHz mono signed 16-bit PCM bytes locally."""

    def transcribe_wav(
        self,
        wav_path: str,
        *,
        language: str = "auto",
        cancel_event: threading.Event | None = None,
    ) -> TranscriptionResult:
        """Optional helper to transcribe an approved local WAV file."""
        raise NotImplementedError("WAV file transcription is not implemented by this backend.")

    @abstractmethod
    def cancel(self) -> None:
        """Cancel any active child process or transcription work owned by this instance."""

    def release(self) -> None:
        """Release any held engine resources."""
        return None
