"""One shared microphone stream, cut into 16 kHz mono frames for wake detection and capture."""

from __future__ import annotations

import queue
import time
from collections.abc import Callable
from typing import Any

from jarvis.core.logging_config import get_logger
from jarvis.speech.audio_processor import to_mono_float32
from jarvis.speech.microphone import check_capture_format, resolve_input_device
from jarvis.speech.recorder import _default_stream_factory
from jarvis.speech.wake import FRAME_SAMPLES, SAMPLE_RATE_HZ

logger = get_logger("speech.stream")

MAX_QUEUED_CHUNKS = 200


class MicrophoneError(RuntimeError):
    """The microphone cannot be used right now; the message is safe to show."""


class StreamResampler:
    """Continuous low-pass and resample, without clicks where chunks join."""

    _TAPS = 65

    def __init__(self, source_hz: int, target_hz: int = SAMPLE_RATE_HZ) -> None:
        import numpy as np

        self.step = source_hz / target_hz
        self._kernel: Any = None
        if source_hz > target_hz:
            cutoff = 0.45 * target_hz / source_hz
            n = np.arange(self._TAPS) - (self._TAPS - 1) / 2.0
            kernel = 2.0 * cutoff * np.sinc(2.0 * cutoff * n) * np.blackman(self._TAPS)
            self._kernel = (kernel / kernel.sum()).astype(np.float32)
        self._history = np.zeros(self._TAPS - 1, dtype=np.float32)
        self._left = np.zeros(0, dtype=np.float32)
        self._position = 0.0

    def feed(self, chunk: Any) -> Any:
        import numpy as np

        if self.step == 1.0:
            return chunk
        if self._kernel is not None:
            joined = np.concatenate((self._history, chunk))
            self._history = joined[-(self._TAPS - 1):]
            chunk = np.convolve(joined, self._kernel, mode="valid")
        data = np.concatenate((self._left, chunk)).astype(np.float32)
        count = int(np.floor((data.size - 1 - self._position) / self.step)) + 1
        if count <= 0:
            self._left = data
            return np.zeros(0, dtype=np.float32)
        points = self._position + np.arange(count) * self.step
        out = np.interp(points, np.arange(data.size), data).astype(np.float32)
        following = self._position + count * self.step
        used = min(int(following), data.size)
        self._left = data[used:]
        self._position = following - used
        return out


class MicrophoneStream:
    """Opens the chosen microphone once. The callback only copies audio into a bounded queue."""

    def __init__(
        self,
        device: str | int = "default",
        *,
        stream_factory: Callable[..., Any] | None = None,
        resolve_fn: Callable[..., Any] = resolve_input_device,
        format_fn: Callable[..., Any] = check_capture_format,
        clock: Callable[[], float] = time.monotonic,
        stall_seconds: float = 3.0,
    ) -> None:
        self.device = device
        self._factory = stream_factory or _default_stream_factory
        self._resolve = resolve_fn
        self._format = format_fn
        self._clock = clock
        self._stall_seconds = stall_seconds
        self._queue: queue.Queue[Any] = queue.Queue(maxsize=MAX_QUEUED_CHUNKS)
        self._stream: Any = None
        self.device_name = ""
        self.overflows = 0
        self.dropped_chunks = 0

    @property
    def is_open(self) -> bool:
        return self._stream is not None

    def open(self) -> None:
        """Start capture, or raise MicrophoneError with a plain reason."""
        import numpy as np

        if self._stream is not None:
            return
        info, problem = self._resolve(self.device)
        if info is None:
            raise MicrophoneError(problem or "No microphone is available.")
        fmt = self._format(
            info.index, preferred_rate_hz=SAMPLE_RATE_HZ, fallback_rate_hz=info.default_sample_rate
        )
        if not fmt.valid:
            raise MicrophoneError(fmt.detail)
        self._drain()
        self._resampler = StreamResampler(fmt.sample_rate_hz)
        self._pending = np.zeros(0, dtype=np.float32)
        self._last_audio = self._clock()

        def _callback(indata: Any, _frames: int, _time: Any, status: Any) -> None:
            if status and getattr(status, "input_overflow", False):
                self.overflows += 1
            try:
                self._queue.put_nowait(np.copy(indata))
            except queue.Full:
                self.dropped_chunks += 1

        stream = None
        try:
            stream = self._factory(
                device_index=info.index, sample_rate_hz=fmt.sample_rate_hz,
                channels=fmt.channels, callback=_callback,
            )
            stream.start()
        except Exception as exc:
            if stream is not None:
                self._shut(stream)
            raise MicrophoneError(f"The microphone could not be opened: {exc}") from exc
        self._stream = stream
        self.device_name = info.name

    def read_frame(self, timeout_s: float = 0.2) -> Any | None:
        """Return the next 80 ms frame, or None if it is not ready yet."""
        import numpy as np

        if self._stream is None:
            return None
        while self._pending.size < FRAME_SAMPLES:
            try:
                chunk = self._queue.get(timeout=timeout_s)
            except queue.Empty:
                if self._clock() - self._last_audio > self._stall_seconds:
                    self.close()
                    raise MicrophoneError("The microphone stopped sending audio.") from None
                return None
            self._last_audio = self._clock()
            self._pending = np.concatenate(
                (self._pending, self._resampler.feed(to_mono_float32(chunk)))
            )
        frame, self._pending = self._pending[:FRAME_SAMPLES], self._pending[FRAME_SAMPLES:]
        return frame

    def close(self) -> None:
        """Stop capture and release the device. Buffered audio is dropped."""
        stream, self._stream = self._stream, None
        if stream is not None:
            self._shut(stream)
        self._drain()

    @staticmethod
    def _shut(stream: Any) -> None:
        for step in ("stop", "close"):
            try:
                getattr(stream, step)()
            except Exception as exc:
                logger.info("Microphone %s failed: %s", step, type(exc).__name__)

    def _drain(self) -> None:
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                return


def refresh_audio_devices() -> None:
    """Make PortAudio notice a plugged-in or changed microphone (no stream may be open)."""
    try:
        import sounddevice as sd

        sd._terminate()
        sd._initialize()
    except Exception as exc:
        logger.info("Audio device refresh failed: %s", type(exc).__name__)
