"""Local Piper ONNX TTS backend targeting the pinned `jarvis_gb_high` voice profile.

Never downloads models, never runs remote code, and strictly validates ONNX SHA-256
plus paired JSON metadata before loading.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
import wave
from io import BytesIO
from pathlib import Path
from typing import Any

from jarvis.core.logging_config import get_logger
from jarvis.speech.tts.base import (
    JARVIS_GB_HIGH_PROFILE,
    AudioClip,
    TTSProfile,
    TTSProvider,
    TTSStatus,
)

logger = get_logger("speech.tts.piper")

_HTML_OR_POINTER_PREFIXES = (
    b"<!DOCTYPE",
    b"<html",
    b"version https://git-lfs.github.com/spec",
    b"version https://xethub",
)


def is_piper_installed() -> bool:
    """Return True if `piper-tts` can be imported without loading any voice model."""
    import importlib.util

    return (
        importlib.util.find_spec("piper_tts") is not None
        or importlib.util.find_spec("piper") is not None
    )


def compute_sha256(path: Path) -> str:
    """Compute SHA-256 hex digest of a local file in bounded chunks."""
    hasher = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            hasher.update(chunk)
    return hasher.hexdigest().lower()


def validate_piper_pair(
    model_path: Path,
    config_path: Path,
    profile: TTSProfile = JARVIS_GB_HIGH_PROFILE,
    *,
    verify_hash: bool = True,
) -> tuple[bool, bool, dict[str, Any], str]:
    """Validate ONNX weights + paired JSON config strictly (fail closed on mismatch).

    Returns (hash_verified, metadata_valid, parsed_config, detail).
    """
    if not model_path.is_file():
        return False, False, {}, f"ONNX model not found at: {model_path}"
    if not config_path.is_file():
        return False, False, {}, f"Paired voice config JSON not found at: {config_path}"

    try:
        size = model_path.stat().st_size
        with model_path.open("rb") as fh:
            head = fh.read(64)
    except OSError as exc:
        return False, False, {}, f"Unable to read model file: {exc}"

    if any(head.startswith(p) for p in _HTML_OR_POINTER_PREFIXES):
        return (
            False,
            False,
            {},
            "Model file looks like an HTML page or Git LFS/Xet pointer instead of ONNX weights.",
        )

    if size < 1024 * 1024:
        return False, False, {}, f"ONNX model file is suspiciously small ({size} bytes)."

    try:
        cfg_data = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return False, False, {}, f"Invalid voice config JSON: {exc}"

    if not isinstance(cfg_data, dict):
        return False, False, {}, "Voice config JSON must be an object."

    audio_meta = cfg_data.get("audio")
    if not isinstance(audio_meta, dict) or not isinstance(audio_meta.get("sample_rate"), int):
        return False, False, {}, "Voice config JSON is missing audio.sample_rate."

    hash_ok = False
    if verify_hash and profile.published_onnx_sha256:
        actual_sha = compute_sha256(model_path)
        if actual_sha != profile.published_onnx_sha256.lower():
            return (
                False,
                False,
                cfg_data,
                (
                    f"ONNX SHA-256 mismatch! Expected {profile.published_onnx_sha256}, "
                    f"got {actual_sha}. Failing closed."
                ),
            )
        hash_ok = True

    return hash_ok, True, cfg_data, "ONNX model and config validated."


class PiperTTSBackend(TTSProvider):
    """Lazy, reusable local Piper ONNX CPU synthesis backend."""

    def __init__(
        self,
        *,
        model_path: Path,
        config_path: Path,
        profile: TTSProfile = JARVIS_GB_HIGH_PROFILE,
        voice_loader: Any = None,
    ) -> None:
        self.model_path = model_path
        self.config_path = config_path
        self.profile = profile
        self._voice_loader = voice_loader
        self._voice: Any = None
        self._cfg_data: dict[str, Any] = {}
        self._lock = threading.Lock()
        self._cancelled = threading.Event()
        self._last_used_mono: float = 0.0
        self._hash_verified: bool | None = None

    @property
    def is_loaded(self) -> bool:
        with self._lock:
            return self._voice is not None

    @property
    def last_used_monotonic(self) -> float:
        with self._lock:
            return self._last_used_mono

    def get_status(self) -> TTSStatus:
        rt_ok = self._voice_loader is not None or is_piper_installed()
        model_ok = self.model_path.is_file()
        cfg_ok = self.config_path.is_file()

        if not model_ok or not cfg_ok:
            missing = []
            if not model_ok:
                missing.append(self.profile.onnx_filename)
            if not cfg_ok:
                missing.append(self.profile.config_filename)
            return TTSStatus(
                profile_id=self.profile.profile_id,
                backend_name="piper",
                runtime_installed=rt_ok,
                model_present=model_ok,
                config_present=cfg_ok,
                hash_verified=False,
                ready=False,
                sample_rate_hz=self.profile.expected_sample_rate_hz,
                espeak_voice=self.profile.espeak_voice,
                loaded=self.is_loaded,
                fallback_reason="model_missing",
                detail=(
                    f"Missing local voice asset(s): {', '.join(missing)}. "
                    "Text-only mode remains usable. See docs/phase_4_report.md for approved setup."
                ),
            )

        verify_now = self._hash_verified is None
        hash_ok, meta_ok, cfg_data, detail = validate_piper_pair(
            self.model_path,
            self.config_path,
            self.profile,
            verify_hash=verify_now,
        )
        if verify_now:
            self._hash_verified = hash_ok
        else:
            hash_ok = bool(self._hash_verified)

        sr = None
        espeak_v = ""
        if meta_ok:
            sr = int(cfg_data["audio"]["sample_rate"])
            espeak_meta = cfg_data.get("espeak")
            if isinstance(espeak_meta, dict):
                espeak_v = str(espeak_meta.get("voice") or "")

        if not rt_ok:
            return TTSStatus(
                profile_id=self.profile.profile_id,
                backend_name="piper",
                runtime_installed=False,
                model_present=model_ok,
                config_present=cfg_ok,
                hash_verified=hash_ok,
                ready=False,
                sample_rate_hz=sr,
                espeak_voice=espeak_v,
                loaded=self.is_loaded,
                fallback_reason="runtime_missing",
                detail="piper-tts is not installed in .venv. Model files are present.",
            )

        ready = rt_ok and model_ok and cfg_ok and meta_ok and hash_ok
        return TTSStatus(
            profile_id=self.profile.profile_id,
            backend_name="piper",
            runtime_installed=rt_ok,
            model_present=model_ok,
            config_present=cfg_ok,
            hash_verified=hash_ok,
            ready=ready,
            sample_rate_hz=sr,
            espeak_voice=espeak_v,
            loaded=self.is_loaded,
            fallback_reason="" if ready else "validation_failed",
            detail=detail if ready else detail,
        )

    def _ensure_loaded(self) -> Any:
        with self._lock:
            if self._voice is not None:
                return self._voice

        hash_ok, meta_ok, cfg_data, detail = validate_piper_pair(
            self.model_path, self.config_path, self.profile, verify_hash=True
        )
        self._hash_verified = hash_ok
        if not (hash_ok and meta_ok):
            raise RuntimeError(f"Piper voice validation failed: {detail}")

        if self._voice_loader is not None:
            voice = self._voice_loader(self.model_path, self.config_path)
        else:
            from piper import PiperVoice

            voice = PiperVoice.load(
                str(self.model_path),
                config_path=str(self.config_path),
                use_cuda=False,
            )

        with self._lock:
            self._voice = voice
            self._cfg_data = cfg_data
            self._last_used_mono = time.monotonic()
        return voice

    def synthesize(self, text: str, *, speed: float = 1.0) -> AudioClip:
        """Synthesize text directly to in-memory PCM16 bytes (CPU only, no disk writes)."""
        self._cancelled.clear()
        clean = text.strip()
        if not clean:
            return AudioClip(
                pcm16_bytes=b"",
                sample_rate_hz=self.profile.expected_sample_rate_hz,
                backend="piper",
                profile_id=self.profile.profile_id,
            )

        t0 = time.perf_counter()
        voice = self._ensure_loaded()
        if self._cancelled.is_set():
            return AudioClip(
                pcm16_bytes=b"",
                sample_rate_hz=self.profile.expected_sample_rate_hz,
                backend="piper",
                profile_id=self.profile.profile_id,
            )

        # Preserve model's native length_scale at speed=1.0.
        native_scale = 1.0
        inf = self._cfg_data.get("inference")
        if isinstance(inf, dict) and isinstance(inf.get("length_scale"), (int, float)):
            native_scale = float(inf["length_scale"])
        eff_speed = max(0.5, min(2.0, float(speed)))
        eff_length_scale = native_scale / eff_speed

        pcm_bytes = b""
        sample_rate = int(
            self._cfg_data.get("audio", {}).get("sample_rate")
            or self.profile.expected_sample_rate_hz
        )

        # Support piper-tts 1.3+/1.9+ synthesize() returning AudioChunk iterable AND
        # synthesize_wav() writing to a BytesIO stream.
        if hasattr(voice, "synthesize_wav"):
            buf = BytesIO()
            with wave.open(buf, "wb") as wf:
                try:
                    from piper.config import SynthesisConfig

                    scfg = SynthesisConfig(length_scale=eff_length_scale)
                    voice.synthesize_wav(clean, wf, syn_config=scfg)
                except Exception:
                    voice.synthesize_wav(clean, wf)
            buf.seek(0)
            with wave.open(buf, "rb") as rf:
                sample_rate = rf.getframerate()
                pcm_bytes = rf.readframes(rf.getnframes())
        elif hasattr(voice, "synthesize"):
            chunks = []
            for item in voice.synthesize(clean):
                if self._cancelled.is_set():
                    break
                if hasattr(item, "audio_int16_bytes"):
                    chunks.append(bytes(item.audio_int16_bytes))
                    if hasattr(item, "sample_rate"):
                        sample_rate = int(item.sample_rate)
                elif isinstance(item, (bytes, bytearray)):
                    chunks.append(bytes(item))
            pcm_bytes = b"".join(chunks)
        else:
            raise RuntimeError("Loaded Piper voice object has no supported synthesize method.")

        if self._cancelled.is_set():
            pcm_bytes = b""

        synth_s = round(time.perf_counter() - t0, 3)
        duration_s = round((len(pcm_bytes) / 2) / max(1, sample_rate), 3)
        with self._lock:
            self._last_used_mono = time.monotonic()

        return AudioClip(
            pcm16_bytes=pcm_bytes,
            sample_rate_hz=sample_rate,
            channels=1,
            sample_width=2,
            duration_s=duration_s,
            synthesis_s=synth_s,
            backend="piper",
            profile_id=self.profile.profile_id,
        )

    def cancel(self) -> None:
        self._cancelled.set()

    def release(self) -> None:
        with self._lock:
            self._voice = None
            self._cfg_data = {}
            self._last_used_mono = 0.0
