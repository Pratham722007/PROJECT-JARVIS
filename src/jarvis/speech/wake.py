"""Local "Hey JARVIS" wake phrase detection (openWakeWord models on ONNX Runtime).

Runs three small CPU models directly, so the openWakeWord package (scipy, scikit-learn) is not
needed. Audio stays in short in-memory buffers. A detection only means "start listening": it
carries no text, and it can never approve or start an action.
"""

from __future__ import annotations

import hashlib
import importlib.util
import time
from abc import ABC, abstractmethod
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SAMPLE_RATE_HZ = 16000
FRAME_SAMPLES = 1280  # 80 ms, the step the wake models were trained on.
_MEL_CONTEXT = 480  # Extra samples so each step yields exactly 8 spectrogram rows.
_MEL_ROWS = 76
_MEL_BINS = 32
_EMBEDDINGS = 16
WARMUP_FRAMES = 5
RECENT_FRAMES = 125  # 10 seconds.
LISTENING_SPEEDS = (0.85, 1.0, 1.15)

# openWakeWord v0.5.1 release files. The project publishes no checksums; these were recorded from
# the approved download, so any later change to a file is refused.
MODEL_SHA256 = {
    "hey_jarvis_v0.1.onnx": "94a13cfe60075b132f6a472e7e462e8123ee70861bc3fb58434a73712ee0d2cb",
    "melspectrogram.onnx": "ba2b0e0f8b7b875369a2c89cb13360ff53bac436f2895cced9f479fa65eb176f",
    "embedding_model.onnx": "70d164290c1d095d1d4ee149bc5e00543250a7316b59f31d056cff7bd3075c1f",
    "silero_vad.onnx": "a35ebf52fd3ce5f1469b2a36158dba761bc47b973ea3382b3186ca15b1f5af28",
}
WAKE_FILES = ("hey_jarvis_v0.1.onnx", "melspectrogram.onnx", "embedding_model.onnx")


@dataclass(frozen=True)
class WakeWordStatus:
    ready: bool
    detail: str
    provider: str = "openwakeword"
    keyword: str = "Hey JARVIS"


@dataclass(frozen=True)
class WakeWordEvent:
    """The wake phrase was heard. Holds timing and a score only."""

    score: float
    at_mono: float


def verify_model_file(path: Path) -> str:
    """Return an empty string when the file is the recorded one, else a plain reason."""
    if not path.is_file():
        return f"{path.name} is missing"
    if hashlib.sha256(path.read_bytes()).hexdigest() != MODEL_SHA256.get(path.name):
        return f"{path.name} does not match its recorded checksum"
    return ""


def load_onnx(path: Path) -> Any:
    """Load a checked model on one CPU thread that sleeps, rather than spins, between frames."""
    problem = verify_model_file(path)
    if problem:
        raise RuntimeError(problem)
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 1
    opts.inter_op_num_threads = 1
    opts.enable_cpu_mem_arena = False
    opts.log_severity_level = 3
    return ort.InferenceSession(str(path), opts, providers=["CPUExecutionProvider"])


class WakeWordProvider(ABC):
    """Scores one 80 ms frame at a time. Tests use a scripted stand-in."""

    @abstractmethod
    def status(self) -> WakeWordStatus: ...

    @abstractmethod
    def load(self) -> None: ...

    @abstractmethod
    def score(self, frame: Any) -> float:
        """Score one mono float32 frame of FRAME_SAMPLES samples between 0 and 1."""

    @abstractmethod
    def reset(self) -> None: ...

    @abstractmethod
    def release(self) -> None: ...


class _Pass:
    """The running audio history of one listening speed."""

    def __init__(self, speed: float) -> None:
        import numpy as np

        self.resampler: Any = None
        if speed != 1.0:
            from jarvis.speech.audio_stream import StreamResampler  # It imports this module.

            self.resampler = StreamResampler(round(SAMPLE_RATE_HZ * speed))
        self.pending = np.zeros(0, dtype=np.float32)
        self.tail = np.zeros(_MEL_CONTEXT, dtype=np.float32)
        self.rows = np.ones((_MEL_ROWS, _MEL_BINS), dtype=np.float32)
        self.features = np.zeros((_EMBEDDINGS, 96), dtype=np.float32)
        self.seen = 0

    def frames(self, frame: Any) -> list[Any]:
        """The 80 ms frames that are complete at this speed: none, one, or rarely two."""
        import numpy as np

        if self.resampler is None:
            return [frame]
        self.pending = np.concatenate((self.pending, self.resampler.feed(frame)))
        ready = []
        while self.pending.size >= FRAME_SAMPLES:
            ready.append(self.pending[:FRAME_SAMPLES])
            self.pending = self.pending[FRAME_SAMPLES:]
        return ready


class OpenWakeWordProvider(WakeWordProvider):
    """Scores the audio as spoken, a little slower and a little faster; the best match counts.

    The published model reacts poorly to some voices and accents; which speed it recognises
    differs from one call to the next.
    """

    def __init__(self, model_dir: Path, speeds: tuple[float, ...] = LISTENING_SPEEDS) -> None:
        self.model_dir = model_dir
        self._speeds = speeds
        self._mel: Any = None
        self._embed: Any = None
        self._wake: Any = None
        self._wake_input = ""
        self.reset()

    @property
    def loaded(self) -> bool:
        return self._wake is not None

    def status(self) -> WakeWordStatus:
        if importlib.util.find_spec("onnxruntime") is None:
            return WakeWordStatus(False, "onnxruntime is not installed")
        problems = [p for p in (verify_model_file(self.model_dir / n) for n in WAKE_FILES) if p]
        if problems:
            return WakeWordStatus(False, "; ".join(problems))
        return WakeWordStatus(True, "hey_jarvis v0.1 models present and checked")

    def load(self) -> None:
        if self.loaded:
            return
        wake, mel, embed = (load_onnx(self.model_dir / name) for name in WAKE_FILES)
        self._mel, self._embed, self._wake = mel, embed, wake
        self._wake_input = wake.get_inputs()[0].name
        self.reset()

    def reset(self) -> None:
        self._passes = [_Pass(speed) for speed in self._speeds]

    def score(self, frame: Any) -> float:
        if not self.loaded:
            raise RuntimeError("The wake phrase models are not loaded.")
        return max(
            (self._score(one, part) for one in self._passes for part in one.frames(frame)),
            default=0.0,
        )

    def _score(self, one: _Pass, frame: Any) -> float:
        import numpy as np

        # The models expect 16-bit sample values stored as floats.
        pcm = np.round(np.clip(frame, -1.0, 1.0) * 32767.0).astype(np.float32)
        joined = np.concatenate((one.tail, pcm))
        one.tail = joined[-_MEL_CONTEXT:]
        rows = self._mel.run(None, {"input": joined[None, :]})[0].reshape(-1, _MEL_BINS)
        one.rows = np.concatenate((one.rows, rows / 10.0 + 2.0))[-_MEL_ROWS:]
        vector = self._embed.run(None, {"input_1": one.rows[None, :, :, None]})[0]
        one.features = np.concatenate((one.features[1:], vector.reshape(1, 96)))
        one.seen += 1
        if one.seen <= WARMUP_FRAMES:
            return 0.0
        out = self._wake.run(None, {self._wake_input: one.features[None, :, :]})[0]
        return float(out.reshape(-1)[0])

    def release(self) -> None:
        self._mel = self._embed = self._wake = None
        self.reset()


class WakeWordDetector:
    """Turns scores into single events: threshold, cooldown, and one event per utterance."""

    def __init__(
        self,
        provider: WakeWordProvider,
        *,
        threshold: float = 0.5,
        cooldown_s: float = 2.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.provider = provider
        self.threshold = threshold
        self.cooldown_s = cooldown_s
        self._clock = clock
        self._last_event = float("-inf")
        self._armed = True
        self.recent: deque[float] = deque(maxlen=RECENT_FRAMES)  # Scores only, for /wake status.

    def process(self, frame: Any, *, threshold: float | None = None) -> WakeWordEvent | None:
        limit = self.threshold if threshold is None else threshold
        value = self.provider.score(frame)
        self.recent.append(value)
        if value < limit * 0.5:
            self._armed = True
        now = self._clock()
        if value < limit or not self._armed or now - self._last_event < self.cooldown_s:
            return None
        self._armed = False
        self._last_event = now
        return WakeWordEvent(round(value, 3), now)

    def reset(self) -> None:
        self.provider.reset()
        self._armed = True

    def forget_last(self) -> None:
        """The last event was not a call, so it must not delay the next one."""
        self._last_event = float("-inf")
