"""Bounded, abortable local speaker playback (app-only gain; never alters Windows volume)."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from jarvis.speech.audio_processor import (
    float32_to_pcm16_bytes,
    pcm16_bytes_to_float32,
    resample_audio_antialiased,
)
from jarvis.speech.tts.base import AudioClip


def _resolve_output_device(selected: str | int = "default") -> tuple[int | None, float | None, str]:
    import sounddevice as sd

    if selected in ("default", "", None):
        try:
            dev = sd.query_devices(kind="output")
            if isinstance(dev, dict):
                return (
                    int(dev.get("index")),
                    float(dev.get("default_samplerate") or 0.0),
                    "",
                )
        except Exception:
            pass
        try:
            pair = sd.default.device
            idx = pair[1]
            if isinstance(idx, int) and idx >= 0:
                return idx, None, ""
        except Exception:
            pass
        return None, None, "No default Windows output device is configured."

    try:
        devs = [dict(d) for d in sd.query_devices()]
    except Exception as exc:
        return None, None, f"Audio backend error querying outputs: {exc}"

    sel_str = str(selected).strip().lower()
    matches = []
    for idx, d in enumerate(devs):
        if int(d.get("max_output_channels") or 0) <= 0:
            continue
        if (sel_str.isdigit() and idx == int(sel_str)) or (
            not sel_str.isdigit() and sel_str in str(d.get("name") or "").lower()
        ):
            matches.append((idx, float(d.get("default_samplerate") or 0.0)))
    if len(matches) == 1:
        return matches[0][0], matches[0][1], ""
    if len(matches) > 1:
        return None, None, f"Ambiguous output device selector {selected!r}."
    return None, None, f"Output device {selected!r} is unavailable or input-only."


class AudioPlayer:
    """Plays in-memory AudioClip buffers on one stream with immediate abort support."""

    def __init__(
        self,
        *,
        output_device: str | int = "default",
        stream_factory: Callable[..., Any] | None = None,
    ) -> None:
        self.output_device = output_device
        self._stream_factory = stream_factory
        self._abort_event = threading.Event()
        self._lock = threading.Lock()
        self._active_stream: Any = None
        self.last_play_end_mono: float = 0.0

    def abort(self) -> None:
        """Immediately stop active playback and close the output stream."""
        self._abort_event.set()
        with self._lock:
            stream = self._active_stream
        if stream is not None:
            try:
                stream.abort()
            except Exception:
                try:
                    stream.stop()
                except Exception:
                    pass

    def play_clip(
        self,
        clip: AudioClip,
        *,
        gain: float = 0.45,
        should_abort: Callable[[], bool] | None = None,
    ) -> tuple[bool, float, str]:
        """Play PCM16 AudioClip with app-only gain. Returns (completed, write_time_s, error)."""
        if not clip.pcm16_bytes:
            return True, 0.0, ""

        import numpy as np

        self._abort_event.clear()
        eff_gain = max(0.0, min(1.0, float(gain)))
        samples = pcm16_bytes_to_float32(clip.pcm16_bytes)
        # Apply conservative application-level gain with clipping guard.
        samples = np.clip(samples * eff_gain, -0.99, 0.99).astype(np.float32)

        dev_idx: int | None = None
        play_rate = int(clip.sample_rate_hz)

        if self._stream_factory is None:
            import sounddevice as sd

            dev_idx, native_sr, dev_err = _resolve_output_device(self.output_device)
            if dev_err:
                return False, 0.0, dev_err
            try:
                sd.check_output_settings(
                    device=dev_idx, channels=1, dtype="float32", samplerate=play_rate
                )
            except Exception:
                fallback_sr = int(round(native_sr)) if native_sr and native_sr >= 8000 else 48000
                samples = resample_audio_antialiased(samples, play_rate, fallback_sr)
                play_rate = fallback_sr

        pcm_ready = np.frombuffer(float32_to_pcm16_bytes(samples), dtype="<i2")
        chunk_frames = max(256, int(play_rate * 0.05))  # 50 ms responsive chunks
        stream: Any = None
        t_first_write = 0.0

        try:
            if self._stream_factory is not None:
                stream = self._stream_factory(
                    device=dev_idx, samplerate=play_rate, channels=1, dtype="int16"
                )
            else:
                import sounddevice as sd

                stream = sd.RawOutputStream(
                    device=dev_idx, samplerate=play_rate, channels=1, dtype="int16"
                )
            with self._lock:
                self._active_stream = stream
            stream.start()
            t_first_write = time.perf_counter()

            pos = 0
            total = int(pcm_ready.size)
            while pos < total:
                if self._abort_event.is_set() or (should_abort and should_abort()):
                    try:
                        stream.abort()
                    except Exception:
                        pass
                    return False, t_first_write, ""
                end = min(total, pos + chunk_frames)
                stream.write(pcm_ready[pos:end].tobytes())
                pos = end
            return True, t_first_write, ""
        except Exception as exc:
            return False, t_first_write, f"Speaker playback error: {exc}"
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
                if self._active_stream is stream:
                    self._active_stream = None
            self.last_play_end_mono = time.monotonic()
