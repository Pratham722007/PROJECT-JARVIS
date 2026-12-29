"""Speech start/end detection on 80 ms frames, with bounded in-memory buffers only."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from jarvis.speech.wake import FRAME_SAMPLES, SAMPLE_RATE_HZ, load_onnx, verify_model_file

FRAME_MS = FRAME_SAMPLES * 1000 // SAMPLE_RATE_HZ
_KEEP_MARGIN = 0.15  # Once someone is speaking, a slightly unsure frame is not a pause.
_FAINT_VOICE = 0.1  # Least voice score for a frame that merely stands out from the background.
_LOUDER_THAN_ROOM = 1.6


def _level(frame: Any) -> float:
    import numpy as np

    return float(np.sqrt(np.mean(np.square(frame))))


class VoiceActivity(ABC):
    name = "base"

    @abstractmethod
    def speech_probability(self, frame: Any) -> float: ...

    @abstractmethod
    def reset(self) -> None: ...

    def release(self) -> None:
        self.reset()


class SileroVoiceActivity(VoiceActivity):
    """Silero VAD v4 (MIT): tells a voice from a fan, a click or steady noise."""

    name = "silero"

    def __init__(self, model_path: Path) -> None:
        self.model_path = model_path
        self._session: Any = None
        self.reset()

    def available(self) -> bool:
        return not verify_model_file(self.model_path)

    def reset(self) -> None:
        self._state: Any = None

    def release(self) -> None:
        self._session = None
        self.reset()

    def speech_probability(self, frame: Any) -> float:
        import numpy as np

        if self._session is None:
            self._session = load_onnx(self.model_path)
        if self._state is None:
            zeros = np.zeros((2, 1, 64), dtype=np.float32)
            self._state = (zeros, zeros)
        rate = np.array(SAMPLE_RATE_HZ, dtype=np.int64)
        best = 0.0
        for part in np.asarray(frame, dtype=np.float32).reshape(2, -1):  # 2 x 40 ms
            out, h, c = self._session.run(
                None, {"input": part[None, :], "sr": rate, "h": self._state[0], "c": self._state[1]}
            )
            self._state = (h, c)
            best = max(best, float(out[0][0]))
        return best


class EnergyVoiceActivity(VoiceActivity):
    """Fallback without a model: speech is clearly louder than the recent background."""

    name = "energy"

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._levels: deque[float] = deque(maxlen=60)

    def speech_probability(self, frame: Any) -> float:
        import numpy as np

        level = _level(frame)
        self._levels.append(level)
        floor = max(float(np.percentile(np.asarray(self._levels), 20)), 0.0005)
        return 1.0 if level > floor * 3.0 and level > 0.003 else 0.0


class CaptureOutcome(StrEnum):
    LISTENING = "listening"
    COMPLETE = "complete"
    NO_SPEECH = "no_speech"
    TOO_LONG = "too_long"


@dataclass(frozen=True)
class CaptureSettings:
    pre_roll_ms: int = 500
    end_silence_ms: int = 800
    min_speech_ms: int = 160
    max_command_s: float = 15.0
    speech_threshold: float = 0.5


class UtteranceCapture:
    """Collects one spoken request: pre-roll, speech, then a closing silence.

    Audio lives in RAM, is capped at `max_command_s`, and is dropped by `take()` or `cancel()`.
    """

    def __init__(self, vad: VoiceActivity, settings: CaptureSettings) -> None:
        self.vad = vad
        self.settings = settings
        self._pre: deque[Any] = deque(maxlen=max(1, settings.pre_roll_ms // FRAME_MS))
        self._frames: list[Any] = []
        self.begin(timeout_s=0.0)

    def begin(self, *, timeout_s: float, lead_in: list[Any] | None = None) -> None:
        """Start waiting for speech. `lead_in` is audio already heard, kept in full."""
        self._pre.clear()
        self._frames = list(lead_in or [])
        self._keep_all = lead_in is not None
        self._speech_ms = 0
        self._silence_ms = 0
        self._waited_ms = 0
        self._timeout_ms = timeout_s * 1000.0
        self.started = False
        self._room = max(min(map(_level, lead_in)), 0.0005) if lead_in else None
        if lead_in is not None:
            # Starting cold in the middle of a sentence would miss the next few words.
            self.vad.reset()
            for frame in lead_in:
                self.vad.speech_probability(frame)

    @property
    def speech_ms(self) -> int:
        """Speech heard since `begin` (the lead-in is not counted)."""
        return self._speech_ms

    @property
    def frames_ms(self) -> int:
        """Length of the sound collected so far."""
        return len(self._frames) * FRAME_MS

    @property
    def silence_ms(self) -> int:
        return self._silence_ms

    def _is_speech(self, frame: Any) -> bool:
        score = self.vad.speech_probability(frame)
        limit = self.settings.speech_threshold
        if score >= (limit - _KEEP_MARGIN if self.started else limit):
            return True
        # Right after the wake phrase a request is likely, so in a noisy room a faint voice
        # that is clearly louder than the background counts too.
        if self._room is None:
            return False
        level = _level(frame)
        self._room = max(min(self._room, level), 0.0005)
        return score >= _FAINT_VOICE and level > self._room * _LOUDER_THAN_ROOM

    def feed(self, frame: Any) -> CaptureOutcome:
        cfg = self.settings
        speaking = self._is_speech(frame)
        if speaking:
            self._speech_ms += FRAME_MS
            self._silence_ms = 0
        else:
            self._silence_ms += FRAME_MS
        self._waited_ms += FRAME_MS

        if self.started or self._keep_all:
            self._frames.append(frame)
        else:
            self._pre.append(frame)
        if not self.started:
            if self._speech_ms >= cfg.min_speech_ms:
                self.started = True
                self._frames.extend(self._pre)
                self._pre.clear()
            else:
                if self._silence_ms >= cfg.end_silence_ms:
                    self._speech_ms = 0  # An isolated click must not add up to speech.
                # Speech that has just begun is never cut off by the waiting limit.
                if self._waited_ms >= self._timeout_ms and not speaking:
                    self.cancel()
                    return CaptureOutcome.NO_SPEECH
                return CaptureOutcome.LISTENING
        if self._silence_ms >= cfg.end_silence_ms:
            return CaptureOutcome.COMPLETE
        if len(self._frames) * FRAME_MS >= cfg.max_command_s * 1000:
            self.cancel()
            return CaptureOutcome.TOO_LONG
        return CaptureOutcome.LISTENING

    def take(self) -> Any:
        import numpy as np

        frames, self._frames = self._frames, []
        self._pre.clear()
        return np.concatenate(frames) if frames else np.zeros(0, dtype=np.float32)

    def cancel(self) -> None:
        self._frames = []
        self._pre.clear()
