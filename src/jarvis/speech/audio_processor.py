"""Pure signal processing, validation, anti-aliased resampling, and temp WAV helpers."""

from __future__ import annotations

import math
import os
import tempfile
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any

TARGET_SAMPLE_RATE_HZ = 16000


@dataclass(frozen=True)
class AudioQualityReport:
    """Measured acoustic quality metrics for a captured utterance."""

    valid: bool
    duration_ms: float
    sample_rate_hz: int
    sample_count: int
    rms_dbfs: float
    peak_dbfs: float
    clipped_ratio: float
    dc_offset: float = 0.0
    leading_silence_ms: float = 0.0
    trailing_silence_ms: float = 0.0
    issue: str = ""
    reason: str = ""


def _import_numpy() -> Any:
    import numpy as np

    return np


def _linear_to_dbfs(value: float) -> float:
    if value <= 1e-12:
        return -120.0
    return max(-120.0, 20.0 * math.log10(min(value, 1.0)))


def to_mono_float32(samples: Any) -> Any:
    """Convert int16/float32 1D or 2D (frames, channels) audio safely into mono float32 [-1, 1]."""
    np = _import_numpy()
    arr = np.asarray(samples)
    if arr.size == 0:
        return np.zeros((0,), dtype=np.float32)

    if np.issubdtype(arr.dtype, np.integer):
        arr_f = arr.astype(np.float32) / 32768.0
    elif np.issubdtype(arr.dtype, np.floating):
        arr_f = arr.astype(np.float32)
    else:
        raise ValueError(f"Unsupported audio sample dtype: {arr.dtype}")

    if arr_f.ndim == 2:
        # Downmix multi-channel audio cleanly by averaging channels.
        mono = np.mean(arr_f, axis=1, dtype=np.float32)
    elif arr_f.ndim == 1:
        mono = arr_f
    else:
        raise ValueError(f"Expected 1D or 2D audio array, got shape {arr_f.shape}.")

    # Replace any NaN/Inf safely and clamp to prevent overflow during PCM conversion.
    mono = np.nan_to_num(mono, nan=0.0, posinf=1.0, neginf=-1.0)
    return np.clip(mono, -1.0, 1.0).astype(np.float32, copy=False)


def resample_audio_antialiased(
    mono_float32: Any,
    src_rate_hz: int,
    dst_rate_hz: int = TARGET_SAMPLE_RATE_HZ,
) -> Any:
    """Resample mono float32 audio with a windowed-sinc low-pass filter before decimation.

    Never just rewrites a WAV header! Applies an anti-aliasing FIR filter when downsampling.
    """
    np = _import_numpy()
    if src_rate_hz <= 0 or dst_rate_hz <= 0:
        raise ValueError("Sample rates must be positive integers.")

    arr = np.asarray(mono_float32, dtype=np.float32)
    if arr.ndim != 1:
        raise ValueError("resample_audio_antialiased expects a 1D mono array.")
    if arr.size == 0 or src_rate_hz == dst_rate_hz:
        return arr.copy()

    # Low-pass FIR filter using a Blackman-windowed sinc when downsampling.
    filtered = arr
    if dst_rate_hz < src_rate_hz:
        cutoff = 0.45 * (dst_rate_hz / src_rate_hz)  # normalized to src Nyquist/2 (fs=1)
        num_taps = 65
        n = np.arange(num_taps, dtype=np.float32) - (num_taps - 1) / 2.0
        # np.sinc(x) computes sin(pi*x)/(pi*x)
        kernel = 2.0 * cutoff * np.sinc(2.0 * cutoff * n)
        window = np.blackman(num_taps).astype(np.float32)
        kernel = (kernel * window).astype(np.float32)
        kernel_sum = float(np.sum(kernel))
        if kernel_sum != 0.0:
            kernel /= kernel_sum
        filtered = np.convolve(arr, kernel, mode="same").astype(np.float32)

    out_len = max(1, int(round(arr.size * (dst_rate_hz / src_rate_hz))))
    x_old = np.linspace(0.0, 1.0, num=arr.size, endpoint=False, dtype=np.float64)
    x_new = np.linspace(0.0, 1.0, num=out_len, endpoint=False, dtype=np.float64)
    resampled = np.interp(x_new, x_old, filtered.astype(np.float64))
    return np.clip(resampled, -1.0, 1.0).astype(np.float32)


def float32_to_pcm16_bytes(mono_float32: Any) -> bytes:
    """Convert normalized mono float32 [-1, 1] into signed 16-bit little-endian PCM bytes."""
    np = _import_numpy()
    arr = np.clip(np.asarray(mono_float32, dtype=np.float32), -1.0, 1.0)
    pcm = np.clip(np.round(arr * 32767.0), -32768, 32767).astype("<i2")
    return bytes(pcm.tobytes())


def pcm16_bytes_to_float32(pcm_bytes: bytes) -> Any:
    """Decode signed 16-bit little-endian PCM bytes into normalized mono float32."""
    np = _import_numpy()
    if not pcm_bytes:
        return np.zeros((0,), dtype=np.float32)
    if len(pcm_bytes) % 2 != 0:
        raise ValueError("PCM16 byte buffer length must be even.")
    arr = np.frombuffer(pcm_bytes, dtype="<i2").astype(np.float32) / 32768.0
    return np.clip(arr, -1.0, 1.0)


_SPEECH_WINDOWS = 8  # 8 x 20 ms: longer than a key click, shorter than a spoken word.


def raise_quiet_speech(mono_float32: Any, *, target: float = 0.03, max_gain: float = 8.0) -> Any:
    """Bring quiet speech up to a normal level. Only for audio in which speech was detected.

    The gain is one bounded factor for the whole clip, so near-silence stays too quiet to use.
    """
    np = _import_numpy()
    arr = np.asarray(mono_float32, dtype=np.float32)
    win = TARGET_SAMPLE_RATE_HZ // 50
    count = arr.size // win
    if count < _SPEECH_WINDOWS:
        return arr
    levels = np.sqrt(np.mean(arr[: count * win].reshape(count, win) ** 2, axis=1))
    level = float(np.sort(levels)[-_SPEECH_WINDOWS])
    gain = min(max_gain, target / max(level, 1e-6))
    return arr if gain <= 1.0 else np.clip(arr * gain, -0.99, 0.99).astype(np.float32)


def assess_audio_quality(
    mono_float32: Any,
    sample_rate_hz: int,
    *,
    min_duration_ms: int = 250,
    silence_rms_dbfs: float = -48.0,
    low_level_rms_dbfs: float = -38.0,
    clip_threshold: float = 0.99,
    max_clip_ratio: float = 0.05,
    overflow_count: int = 0,
) -> AudioQualityReport:
    """Evaluate captured audio conservatively without amplifying background noise."""
    np = _import_numpy()
    arr = np.asarray(mono_float32, dtype=np.float32)
    count = int(arr.size)
    if count == 0 or sample_rate_hz <= 0:
        return AudioQualityReport(
            valid=False,
            duration_ms=0.0,
            sample_rate_hz=sample_rate_hz,
            sample_count=0,
            rms_dbfs=-120.0,
            peak_dbfs=-120.0,
            clipped_ratio=0.0,
            issue="empty",
            reason="No audio was captured. Please hold the key and speak again.",
        )

    duration_ms = (count / sample_rate_hz) * 1000.0
    dc_offset = float(np.mean(arr))
    rms = float(np.sqrt(np.mean(arr * arr)))
    peak = float(np.max(np.abs(arr)))
    clipped_ratio = float(np.mean(np.abs(arr) >= clip_threshold))
    rms_db = _linear_to_dbfs(rms)
    peak_db = _linear_to_dbfs(peak)

    # Measure leading/trailing silence in 20 ms windows (diagnostic only; never trims speech).
    win = max(1, int(sample_rate_hz * 0.02))
    silence_amp = 10.0 ** (silence_rms_dbfs / 20.0)
    leading_ms = 0.0
    trailing_ms = 0.0
    # Pauses around a short command must not make it count as silence, so the level is taken
    # from its loudest 160 ms. A single key click is too short to reach that.
    level_db = rms_db
    if count >= win:
        n_wins = count // win
        framed = arr[: n_wins * win].reshape(n_wins, win)
        win_rms = np.sqrt(np.mean(framed * framed, axis=1))
        if n_wins >= _SPEECH_WINDOWS:
            level_db = max(rms_db, _linear_to_dbfs(float(np.sort(win_rms)[-_SPEECH_WINDOWS])))
        active = np.nonzero(win_rms >= silence_amp)[0]
        if active.size == 0:
            leading_ms = duration_ms
            trailing_ms = 0.0
        else:
            leading_ms = float(active[0]) * 20.0
            trailing_ms = float((n_wins - 1) - active[-1]) * 20.0

    if duration_ms < min_duration_ms:
        return AudioQualityReport(
            valid=False,
            duration_ms=round(duration_ms, 1),
            sample_rate_hz=sample_rate_hz,
            sample_count=count,
            rms_dbfs=round(rms_db, 1),
            peak_dbfs=round(peak_db, 1),
            clipped_ratio=round(clipped_ratio, 4),
            issue="too_short",
            reason=(
                f"Recording too short ({duration_ms:.0f} ms < {min_duration_ms} ms). "
                "Hold the key slightly longer while speaking."
            ),
        )

    if level_db < silence_rms_dbfs:
        return AudioQualityReport(
            valid=False,
            duration_ms=round(duration_ms, 1),
            sample_rate_hz=sample_rate_hz,
            sample_count=count,
            rms_dbfs=round(rms_db, 1),
            peak_dbfs=round(peak_db, 1),
            clipped_ratio=round(clipped_ratio, 4),
            issue="silence",
            reason=(
                f"Audio appears silent or too quiet ({level_db:.1f} dBFS). "
                "Check your microphone level and try again."
            ),
        )

    if clipped_ratio > max_clip_ratio:
        return AudioQualityReport(
            valid=False,
            duration_ms=round(duration_ms, 1),
            sample_rate_hz=sample_rate_hz,
            sample_count=count,
            rms_dbfs=round(rms_db, 1),
            peak_dbfs=round(peak_db, 1),
            clipped_ratio=round(clipped_ratio, 4),
            issue="clipping",
            reason=(
                f"Audio is heavily clipped ({clipped_ratio * 100:.1f}% samples at peak). "
                "Lower your microphone gain or speak slightly farther away."
            ),
        )

    if overflow_count > 0:
        return AudioQualityReport(
            valid=True,
            duration_ms=round(duration_ms, 1),
            sample_rate_hz=sample_rate_hz,
            sample_count=count,
            rms_dbfs=round(rms_db, 1),
            peak_dbfs=round(peak_db, 1),
            clipped_ratio=round(clipped_ratio, 4),
            issue="overflow_warning",
            reason=f"Buffer overflow occurred ({overflow_count} chunk(s)); audio may be clipped.",
        )

    issue = "low_level" if level_db < low_level_rms_dbfs else ""
    reason = (
        f"Low input level ({level_db:.1f} dBFS); move closer to the mic for better accuracy."
        if issue == "low_level"
        else ""
    )
    return AudioQualityReport(
        valid=True,
        duration_ms=round(duration_ms, 1),
        sample_rate_hz=sample_rate_hz,
        sample_count=count,
        rms_dbfs=round(rms_db, 1),
        peak_dbfs=round(peak_db, 1),
        clipped_ratio=round(clipped_ratio, 4),
        dc_offset=round(dc_offset, 5),
        leading_silence_ms=round(leading_ms, 1),
        trailing_silence_ms=round(trailing_ms, 1),
        issue=issue,
        reason=reason,
    )


def write_private_temp_wav(
    pcm16_bytes: bytes,
    *,
    sample_rate_hz: int = TARGET_SAMPLE_RATE_HZ,
) -> Path:
    """Create a unique private temp WAV file and close the handle before returning (Windows-safe).

    Caller MUST delete the file (and any sidecars) in a `finally` block.
    """
    fd, raw_path = tempfile.mkstemp(prefix="jarvis_utt_", suffix=".wav")
    os.close(fd)
    wav_path = Path(raw_path)
    try:
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate_hz)
            wf.writeframes(pcm16_bytes)
    except Exception:
        safe_remove_files([wav_path])
        raise
    return wav_path


def read_wav_as_mono_16k_pcm(
    wav_path: Path,
    *,
    target_rate_hz: int = TARGET_SAMPLE_RATE_HZ,
) -> tuple[bytes, Any, int]:
    """Read a local PCM WAV file and normalize it to mono target_rate_hz PCM16 bytes."""
    np = _import_numpy()
    with wave.open(str(wav_path), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        src_rate = wf.getframerate()
        frames = wf.readframes(wf.getnframes())

    if sampwidth != 2:
        raise ValueError(f"Only 16-bit PCM WAV files are supported (got {sampwidth * 8}-bit).")
    raw = np.frombuffer(frames, dtype="<i2")
    if channels > 1:
        raw = raw.reshape(-1, channels)
    mono = to_mono_float32(raw)
    if src_rate != target_rate_hz:
        mono = resample_audio_antialiased(mono, src_rate, target_rate_hz)
    return float32_to_pcm16_bytes(mono), mono, target_rate_hz


def safe_remove_files(paths: list[Path]) -> None:
    """Best-effort cleanup of owned temporary files."""
    for path in paths:
        try:
            if path.is_file():
                path.unlink()
        except OSError:
            pass
