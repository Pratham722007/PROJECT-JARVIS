"""Offline synthetic signal-processing and AudioRecorder tests (no real mic)."""

from __future__ import annotations

import threading
import time
from typing import Any

import numpy as np
import pytest

from jarvis.speech.audio_processor import (
    assess_audio_quality,
    float32_to_pcm16_bytes,
    pcm16_bytes_to_float32,
    resample_audio_antialiased,
    to_mono_float32,
)
from jarvis.speech.recorder import AudioRecorder


@pytest.mark.parametrize("src_rate", [44100, 48000])
def test_stereo_downmix_and_antialiased_resample_preserves_tone_and_duration(
    src_rate: int,
) -> None:
    duration_s = 0.5
    freq_hz = 440.0
    t = np.linspace(0.0, duration_s, int(src_rate * duration_s), endpoint=False, dtype=np.float32)
    tone = 0.4 * np.sin(2.0 * np.pi * freq_hz * t)
    stereo = np.stack([tone, tone], axis=1)

    mono = to_mono_float32(stereo)
    out = resample_audio_antialiased(mono, src_rate, 16000)

    assert out.ndim == 1
    assert abs(out.size - int(16000 * duration_s)) <= 2

    # Check dominant FFT frequency stays near 440 Hz after resampling.
    spectrum = np.abs(np.fft.rfft(out))
    freqs = np.fft.rfftfreq(out.size, d=1.0 / 16000.0)
    peak_freq = float(freqs[int(np.argmax(spectrum))])
    assert abs(peak_freq - freq_hz) < 5.0


def test_pcm_boundary_clamping_and_roundtrip() -> None:
    raw = np.array([-2.5, -1.0, 0.0, 0.5, 1.0, 2.5], dtype=np.float32)
    mono = to_mono_float32(raw)
    pcm = float32_to_pcm16_bytes(mono)
    decoded = pcm16_bytes_to_float32(pcm)
    assert decoded.shape == (6,)
    assert float(np.min(decoded)) >= -1.0
    assert float(np.max(decoded)) <= 1.0


def test_audio_quality_checks_silence_short_low_clipping_and_overflow() -> None:
    silent = np.zeros(8000, dtype=np.float32)
    assert assess_audio_quality(silent, 16000).issue == "silence"

    short = 0.3 * np.ones(1600, dtype=np.float32)
    assert assess_audio_quality(short, 16000, min_duration_ms=250).issue == "too_short"

    clipped = np.ones(8000, dtype=np.float32)
    assert assess_audio_quality(clipped, 16000).issue == "clipping"

    t = np.linspace(0.0, 0.5, 8000, endpoint=False, dtype=np.float32)
    low = 0.008 * np.sin(2.0 * np.pi * 440.0 * t)
    q_low = assess_audio_quality(low, 16000)
    assert q_low.valid is True
    assert q_low.issue == "low_level"

    good = 0.3 * np.sin(2.0 * np.pi * 440.0 * t)
    assert assess_audio_quality(good, 16000).valid is True
    assert assess_audio_quality(good, 16000, overflow_count=2).issue == "overflow_warning"


class _FakeStream:
    def __init__(self, callback: Any, *, rate: int, emit_chunks: int = 3) -> None:
        self.callback = callback
        self.rate = rate
        self.emit_chunks = emit_chunks
        self.stopped = False
        self.closed = False
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        def _push() -> None:
            for _ in range(self.emit_chunks):
                chunk = (0.3 * np.ones((int(self.rate * 0.2), 1), dtype=np.float32))
                self.callback(chunk, chunk.shape[0], None, None)
                time.sleep(0.02)

        self._thread = threading.Thread(target=_push, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self.stopped = True
        if self._thread is not None:
            self._thread.join(timeout=1.0)

    def close(self) -> None:
        self.closed = True


def test_recorder_capture_cancel_and_cleanup() -> None:
    created: list[_FakeStream] = []

    def _factory(**kwargs: Any) -> _FakeStream:
        s = _FakeStream(kwargs["callback"], rate=kwargs["sample_rate_hz"])
        created.append(s)
        return s

    rec = AudioRecorder(
        target_sample_rate_hz=16000, max_duration_seconds=2.0, stream_factory=_factory
    )
    stop_ev = threading.Event()
    threading.Timer(0.15, stop_ev.set).start()
    res = rec.record_until_stopped(capture_sample_rate_hz=16000, stop_event=stop_ev)
    assert res.error is None
    assert res.cancelled is False
    assert res.duration_ms >= 200.0
    assert created[0].stopped and created[0].closed
    assert rec.is_recording is False

    # Cancellation discards buffered audio and closes stream.
    cancel_ev = threading.Event()
    cancel_ev.set()
    res_c = rec.record_until_stopped(capture_sample_rate_hz=16000, cancel_event=cancel_ev)
    assert res_c.cancelled is True
    assert res_c.pcm16_bytes == b""
    assert created[1].stopped and created[1].closed


def test_recorder_handles_stream_failure() -> None:
    def _broken_factory(**_: Any) -> Any:
        raise RuntimeError("device disconnected")

    rec = AudioRecorder(stream_factory=_broken_factory)
    res = rec.record_until_stopped()
    assert res.error is not None and "disconnected" in res.error
    assert rec.is_recording is False


def test_pauses_around_a_short_command_do_not_make_it_silence() -> None:
    rate = 16000
    noise = np.random.default_rng(1).normal(0, 0.0004, rate * 8).astype(np.float32)  # ~-68 dBFS
    t = np.arange(int(rate * 0.8)) / rate
    spoken = noise.copy()
    spoken[rate * 3 : rate * 3 + t.size] += (0.012 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    report = assess_audio_quality(spoken, rate)
    assert report.rms_dbfs < -48.0  # The old whole-recording average called this silence.
    assert report.valid and report.issue == "low_level"

    clicked = noise.copy()
    clicked[rate : rate + 640] += 0.05  # A 40 ms key click is still not speech.
    assert assess_audio_quality(noise, rate).issue == "silence"
    assert assess_audio_quality(clicked, rate).issue == "silence"
