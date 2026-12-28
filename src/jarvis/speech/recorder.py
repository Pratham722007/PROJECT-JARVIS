"""Bounded, cancellable single-stream audio capture with guaranteed resource cleanup."""

from __future__ import annotations

import queue
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from jarvis.speech.audio_processor import (
    TARGET_SAMPLE_RATE_HZ,
    float32_to_pcm16_bytes,
    resample_audio_antialiased,
    to_mono_float32,
)


@dataclass(frozen=True)
class RecordingResult:
    """Completed (or cancelled/timed-out) audio capture result with monotonic timings."""

    pcm16_bytes: bytes
    mono_float32: Any
    sample_rate_hz: int
    duration_ms: float
    overflow_count: int = 0
    timed_out: bool = False
    cancelled: bool = False
    error: str | None = None
    explicit_start_mono: float = 0.0
    stream_start_mono: float = 0.0
    first_frame_mono: float | None = None
    cue_shown_mono: float | None = None
    stop_mono: float = 0.0
    last_sample_mono: float | None = None


def _default_stream_factory(
    *,
    device_index: int | None,
    sample_rate_hz: int,
    channels: int,
    callback: Callable[[Any, int, Any, Any], None],
) -> Any:
    import sounddevice as sd

    return sd.InputStream(
        device=device_index,
        samplerate=sample_rate_hz,
        channels=channels,
        dtype="float32",
        callback=callback,
    )


class AudioRecorder:
    """Captures bounded mono audio from a single microphone stream.

    Callback strictly enqueues a copy and records overflow flags — zero inference,
    zero file I/O, and zero blocking calls inside the audio callback.
    """

    def __init__(
        self,
        *,
        target_sample_rate_hz: int = TARGET_SAMPLE_RATE_HZ,
        max_duration_seconds: float = 15.0,
        stream_factory: Callable[..., Any] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.target_sample_rate_hz = target_sample_rate_hz
        self.max_duration_seconds = float(max_duration_seconds)
        self._stream_factory = stream_factory or _default_stream_factory
        self._clock = clock
        self._lock = threading.Lock()
        self._active = False
        self._cancel_event = threading.Event()
        self._stop_event = threading.Event()

    @property
    def is_recording(self) -> bool:
        with self._lock:
            return self._active

    def stop(self) -> None:
        """Finish current capture normally."""
        self._stop_event.set()

    def cancel(self) -> None:
        """Abort current capture and discard buffered audio."""
        self._cancel_event.set()
        self._stop_event.set()

    def record_until_stopped(
        self,
        *,
        device_index: int | None = None,
        capture_sample_rate_hz: int | None = None,
        channels: int = 1,
        stop_event: threading.Event | None = None,
        cancel_event: threading.Event | None = None,
        max_duration_seconds: float | None = None,
        on_ready_cue: Callable[[], None] | None = None,
    ) -> RecordingResult:
        """Open one input stream, buffer BEFORE firing `on_ready_cue`, and close cleanly."""
        import numpy as np

        explicit_start_mono = self._clock()
        stream_start_mono = 0.0
        first_frame_mono: float | None = None
        cue_shown_mono: float | None = None
        last_sample_mono: float | None = None
        cue_fired = False

        with self._lock:
            if self._active:
                return RecordingResult(
                    pcm16_bytes=b"",
                    mono_float32=np.zeros((0,), dtype=np.float32),
                    sample_rate_hz=self.target_sample_rate_hz,
                    duration_ms=0.0,
                    error="A recording is already in progress.",
                )
            self._active = True
            self._stop_event.clear()
            self._cancel_event.clear()

        effective_rate = int(capture_sample_rate_hz or self.target_sample_rate_hz)
        effective_max_s = float(
            max_duration_seconds if max_duration_seconds is not None else self.max_duration_seconds
        )
        max_samples = max(1, int(effective_rate * effective_max_s))
        chunk_queue: queue.Queue[Any] = queue.Queue(maxsize=256)
        overflow_count = 0
        total_samples = 0
        chunks: list[Any] = []
        stream: Any = None
        timed_out = False
        cancelled = False
        error: str | None = None
        start_time = self._clock()

        def _callback(indata: Any, frames: int, time_info: Any, status: Any) -> None:
            nonlocal overflow_count
            _ = frames, time_info
            if status:
                if getattr(status, "input_overflow", False):
                    overflow_count += 1
            try:
                chunk_queue.put_nowait(np.copy(indata))
            except queue.Full:
                overflow_count += 1

        try:
            stream = self._stream_factory(
                device_index=device_index,
                sample_rate_hz=effective_rate,
                channels=channels,
                callback=_callback,
            )
            stream.start()
            stream_start_mono = self._clock()

            while True:
                if self._cancel_event.is_set() or (cancel_event and cancel_event.is_set()):
                    cancelled = True
                    break
                if self._stop_event.is_set() or (stop_event and stop_event.is_set()):
                    break
                if (self._clock() - start_time) >= effective_max_s:
                    timed_out = True
                    break

                try:
                    chunk = chunk_queue.get(timeout=0.05)
                except queue.Empty:
                    continue

                frame_time = self._clock()
                if first_frame_mono is None:
                    first_frame_mono = frame_time
                    # Only signal "Listening" AFTER the first valid captured frame arrives.
                    if on_ready_cue is not None and not cue_fired:
                        cue_fired = True
                        on_ready_cue()
                        cue_shown_mono = self._clock()
                last_sample_mono = frame_time

                if total_samples + int(chunk.shape[0]) > max_samples:
                    remaining = max_samples - total_samples
                    if remaining > 0:
                        chunks.append(chunk[:remaining])
                        total_samples += remaining
                    timed_out = True
                    break
                chunks.append(chunk)
                total_samples += int(chunk.shape[0])

            # Drain any already-queued chunks on normal stop (not on cancel).
            if not cancelled and not timed_out:
                while total_samples < max_samples:
                    try:
                        chunk = chunk_queue.get_nowait()
                    except queue.Empty:
                        break
                    remaining = max_samples - total_samples
                    if int(chunk.shape[0]) > remaining:
                        chunks.append(chunk[:remaining])
                        total_samples += remaining
                        timed_out = True
                        break
                    chunks.append(chunk)
                    total_samples += int(chunk.shape[0])
        except Exception as exc:
            error = f"Microphone capture failed: {exc}"
        finally:
            if stream is not None:
                try:
                    stream.stop()
                except Exception:
                    pass
                try:
                    stream.close()
                except Exception:
                    pass
            with self._lock:
                self._active = False

        stop_mono = self._clock()
        if cancelled or error is not None or not chunks:
            return RecordingResult(
                pcm16_bytes=b"",
                mono_float32=np.zeros((0,), dtype=np.float32),
                sample_rate_hz=self.target_sample_rate_hz,
                duration_ms=0.0,
                overflow_count=overflow_count,
                timed_out=timed_out,
                cancelled=cancelled,
                error=error,
                explicit_start_mono=explicit_start_mono,
                stream_start_mono=stream_start_mono,
                first_frame_mono=first_frame_mono,
                cue_shown_mono=cue_shown_mono,
                stop_mono=stop_mono,
                last_sample_mono=last_sample_mono,
            )

        raw = np.concatenate(chunks, axis=0)
        mono = to_mono_float32(raw)
        if effective_rate != self.target_sample_rate_hz:
            mono = resample_audio_antialiased(mono, effective_rate, self.target_sample_rate_hz)

        duration_ms = (mono.size / self.target_sample_rate_hz) * 1000.0
        pcm_bytes = float32_to_pcm16_bytes(mono)
        return RecordingResult(
            pcm16_bytes=pcm_bytes,
            mono_float32=mono,
            sample_rate_hz=self.target_sample_rate_hz,
            duration_ms=round(duration_ms, 1),
            overflow_count=overflow_count,
            timed_out=timed_out,
            cancelled=False,
            error=None,
            explicit_start_mono=explicit_start_mono,
            stream_start_mono=stream_start_mono,
            first_frame_mono=first_frame_mono,
            cue_shown_mono=cue_shown_mono,
            stop_mono=stop_mono,
            last_sample_mono=last_sample_mono,
        )
