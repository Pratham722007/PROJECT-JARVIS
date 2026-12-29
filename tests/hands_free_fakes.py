"""Scripted audio, wake, speech and voice stand-ins for the hands-free tests (no devices).

A frame's constant value says what it "contains": SILENCE, SPEECH, WAKE, or a WEAK match.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np

from jarvis.automation.controller import AutomationController
from jarvis.core.assistant import JarvisAssistant
from jarvis.core.config import load_config
from jarvis.core.types import MemorySnapshot, MemoryStatus
from jarvis.interfaces.cli import _CliSessionState
from jarvis.runtime.manager import VoiceRuntime
from jarvis.speech.audio_stream import MicrophoneError
from jarvis.speech.pipeline import VoicePipeline
from jarvis.speech.transcriber import EngineStatus, Transcriber, TranscriptionResult
from jarvis.speech.vad import FRAME_MS, VoiceActivity
from jarvis.speech.wake import (
    FRAME_SAMPLES,
    WakeWordDetector,
    WakeWordProvider,
    WakeWordStatus,
)

SILENCE, SPEECH, WEAK, WAKE = 0.0, 0.1, 0.2, 0.3
WEAK_SCORE = 0.05


def frame(kind: float) -> Any:
    return np.full(FRAME_SAMPLES, kind, dtype=np.float32)


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class ScriptedWake(WakeWordProvider):
    def __init__(self, ready: bool = True) -> None:
        self.ready = ready
        self.loaded = False

    def status(self) -> WakeWordStatus:
        return WakeWordStatus(self.ready, "scripted" if self.ready else "model is missing")

    def load(self) -> None:
        self.loaded = True

    def score(self, frame: Any) -> float:
        value = float(frame[0])
        if abs(value - WAKE) < 1e-6:
            return 1.0
        return WEAK_SCORE if abs(value - WEAK) < 1e-6 else 0.0

    def reset(self) -> None:
        return None

    def release(self) -> None:
        self.loaded = False


class ScriptedVoiceActivity(VoiceActivity):
    name = "scripted"

    def speech_probability(self, frame: Any) -> float:
        return 1.0 if float(frame[0]) > 0.05 else 0.0

    def reset(self) -> None:
        return None


class FakeStream:
    def __init__(self) -> None:
        self.device_name = "Test microphone"
        self.is_open = False
        self.overflows = self.dropped_chunks = 0
        self.opened = 0
        self.problem = ""

    def open(self) -> None:
        if self.problem:
            raise MicrophoneError(self.problem)
        if not self.is_open:
            self.opened += 1
        self.is_open = True

    def close(self) -> None:
        self.is_open = False

    def read_frame(self, timeout_s: float = 0.2) -> Any:
        if self.problem:
            self.is_open = False
            raise MicrophoneError(self.problem)
        return None


class QueuedTranscriber(Transcriber):
    """Returns the prepared transcripts in order."""

    def __init__(self) -> None:
        self.texts: list[str] = []
        self.before: Callable[[], None] | None = None
        self.calls = 0

    def get_status(self) -> EngineStatus:
        return EngineStatus("fake", True, "fake", True, "fake", True)

    def transcribe_pcm(self, pcm_int16_bytes: bytes, **_: Any) -> TranscriptionResult:
        self.calls += 1
        if self.before is not None:
            self.before()
        text = self.texts.pop(0) if self.texts else ""
        return TranscriptionResult(text=text, is_blank=not text)

    def cancel(self) -> None:
        return None


class FakeVoice:
    """Stands in for TTSController; `busy` is set by the test when speech should be audible."""

    def __init__(self) -> None:
        self.enabled = True
        self.is_busy = False
        self.said: list[str] = []
        self.stops = 0

    def prepare_phrase(self, text: str) -> bool:
        return True

    def speak_text(self, text: str) -> None:
        self.said.append(text)

    def stop_playback(self) -> None:
        self.stops += 1
        self.is_busy = False

    def begin_turn(self) -> tuple[int, int]:
        return (1, 1)

    def feed_token(self, token: str, **_: Any) -> None:
        self.said.append(token)

    def flush_turn(self, **_: Any) -> None:
        return None

    def shutdown(self) -> None:
        return None


class NoAI:
    """Fails the test if any language model call is attempted."""

    calls = 0

    def list_running_models(self) -> list[object]:
        return []

    def cancel_generation(self) -> None:
        return None

    def is_available(self) -> bool:
        return False

    def chat(self, *_: Any, **__: Any) -> Any:
        self.calls += 1
        raise AssertionError("no model call expected")

    stream_chat = chat


class Rig:
    """A whole hands-free session driven frame by frame on the test's own thread."""

    def __init__(self, windows: Any = None, *, change: Any = None, wake_ready: bool = True) -> None:
        config = load_config()
        if change is not None:
            config = change(config)
        self.clock = FakeClock()
        self.ai = NoAI()
        self.session = _CliSessionState(config, JarvisAssistant(config, ai_provider=self.ai))
        self.stt = QueuedTranscriber()
        self.voice = FakeVoice()
        self.session._tts = self.voice
        self.session._pipeline = VoicePipeline(
            config, self.session.assistant, transcriber=self.stt,
            memory_snapshot_fn=lambda: MemorySnapshot(
                16 * 1024**3, 6 * 1024**3, 62.5, MemoryStatus.NORMAL
            ),
        )
        if windows is not None:
            self.session._automation = AutomationController(
                windows_adapter=windows, clock=self.clock, confirmation_timeout_s=30.0
            )
        self.stream = FakeStream()
        self.states: list[str] = []
        self.lines: list[tuple[str, str]] = []
        self.runtime = VoiceRuntime(
            self.session, stream=self.stream, clock=self.clock,
            detector=WakeWordDetector(ScriptedWake(wake_ready), clock=self.clock),
            vad=ScriptedVoiceActivity(),
            on_state=lambda s, _d: self.states.append(s.value),
            on_text=lambda who, text: self.lines.append((who, text)),
        )

    def start(self, **kwargs: Any) -> Rig:
        ok, message = self.runtime.start(threads=False, **kwargs)
        assert ok, message
        self.work()
        return self

    def hear(self, *parts: tuple[float, int]) -> None:
        """Feed (kind, milliseconds) pairs, then run whatever work they caused."""
        for kind, ms in parts:
            for _ in range(max(1, ms // FRAME_MS)):
                self.clock.now += FRAME_MS / 1000
                self.runtime.on_frame(frame(kind))
        self.work()

    def work(self) -> None:
        while not self.runtime._jobs.empty():
            job = self.runtime._jobs.get_nowait()
            if job is not None:
                self.runtime.run_job(job)

    def ask(self, transcript: str) -> None:
        """Say one follow-up request."""
        self.stt.texts.append(transcript)
        self.hear((SILENCE, 500), (SPEECH, 800), (SILENCE, 900))

    def wake_and_ask(self, transcript: str) -> None:
        """Say "Hey JARVIS, <request>" in one breath."""
        self.stt.texts.append(transcript)
        self.hear((SPEECH, 500), (WAKE, 80), (SPEECH, 900), (SILENCE, 900))
