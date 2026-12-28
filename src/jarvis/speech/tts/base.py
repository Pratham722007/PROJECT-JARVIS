"""Typed contracts, state enum, and pinned target voice profile for Phase 4 TTS."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import StrEnum


class TTSState(StrEnum):
    """Explicit lifecycle state for speech output."""

    IDLE = "IDLE"
    SYNTHESIZING = "SYNTHESIZING"
    PLAYING = "PLAYING"
    CANCELLING = "CANCELLING"
    UNAVAILABLE = "UNAVAILABLE"


@dataclass(frozen=True)
class TTSProfile:
    """Pinned local voice metadata (model license kept separate from runtime license)."""

    profile_id: str
    display_name: str
    publisher: str
    repo_url: str
    revision: str
    onnx_filename: str
    config_filename: str
    expected_onnx_size: int
    published_onnx_sha256: str
    expected_sample_rate_hz: int
    espeak_voice: str
    model_license: str
    runtime_license: str
    notes: str = ""


# Pinned target British English Piper voice requested by the user (non-commercial fan tribute).
JARVIS_GB_HIGH_PROFILE = TTSProfile(
    profile_id="jarvis_gb_high",
    display_name="British English JARVIS-style (Piper High)",
    publisher="vishalrao8",
    repo_url="https://huggingface.co/vishalrao8/piper-jarvis-high",
    revision="1a5b9a7f2608f68d54599df24a89307d44f42145",
    onnx_filename="en_GB-jarvis-high.onnx",
    config_filename="en_GB-jarvis-high.onnx.json",
    expected_onnx_size=63516687,
    published_onnx_sha256="6cc4ace257f80b04e222ee669f7cd8285e3edbee3c31d40ae7a75f2b8a2a970a",
    expected_sample_rate_hz=22050,
    espeak_voice="en-gb-x-rp",
    model_license="MIT (publisher-labeled independent, non-commercial fan tribute)",
    runtime_license="GPL-3.0-or-later (piper-tts); MIT (onnxruntime, pathvalidate)",
    notes="Personal local assistant use only. Not an official film asset or endorsement.",
)


@dataclass(frozen=True)
class AudioClip:
    """In-memory synthesized audio buffer with explicit format metadata."""

    pcm16_bytes: bytes
    sample_rate_hz: int
    channels: int = 1
    sample_width: int = 2
    duration_s: float = 0.0
    synthesis_s: float = 0.0
    backend: str = ""
    profile_id: str = ""


@dataclass(frozen=True)
class TTSStatus:
    """Read-only readiness report distinguishing installed, validated, and synthesized."""

    profile_id: str
    backend_name: str
    runtime_installed: bool
    model_present: bool
    config_present: bool
    hash_verified: bool
    ready: bool
    sample_rate_hz: int | None = None
    espeak_voice: str = ""
    loaded: bool = False
    fallback_reason: str = ""
    detail: str = ""


class TTSProvider(ABC):
    """Replaceable contract for offline local text-to-speech backends."""

    @abstractmethod
    def get_status(self) -> TTSStatus:
        """Inspect runtime and model readiness without downloading or playing audio."""

    @abstractmethod
    def synthesize(
        self,
        text: str,
        *,
        speed: float = 1.0,
    ) -> AudioClip:
        """Synthesize speech-friendly text to in-memory PCM16 bytes (never plays audio)."""

    @abstractmethod
    def cancel(self) -> None:
        """Signal any active synthesis work to abort promptly."""

    def release(self) -> None:
        """Release resident native voice resources if loaded."""
        return None
