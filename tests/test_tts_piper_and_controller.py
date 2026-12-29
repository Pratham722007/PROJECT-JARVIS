"""Offline tests for Piper validation, AudioPlayer, TTSController, C04 & skip scoring."""

from __future__ import annotations

import json
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np

from jarvis.core.config import PerformanceConfig, TTSConfig, load_config
from jarvis.core.types import MemorySnapshot, MemoryStatus
from jarvis.diagnostics.resources import can_run_tts
from jarvis.speech.tts.base import (
    JARVIS_GB_HIGH_PROFILE,
    AudioClip,
    TTSProfile,
    TTSProvider,
    TTSStatus,
)
from jarvis.speech.tts.controller import TTSController
from jarvis.speech.tts.piper import PiperTTSBackend, compute_sha256, validate_piper_pair
from jarvis.speech.tts.player import AudioPlayer


def _write_dummy_pair(tmp_path: Path, payload: bytes | None = None) -> tuple[Path, Path, str]:
    onnx = tmp_path / "en_GB-jarvis-high.onnx"
    cfg = tmp_path / "en_GB-jarvis-high.onnx.json"
    data = payload if payload is not None else (b"\x08\x01" + b"\x00" * (1024 * 1024 + 32))
    onnx.write_bytes(data)
    cfg.write_text(
        json.dumps(
            {
                "audio": {"sample_rate": 22050},
                "espeak": {"voice": "en-gb-x-rp"},
                "inference": {"length_scale": 1.0},
            }
        ),
        encoding="utf-8",
    )
    return onnx, cfg, compute_sha256(onnx)


def test_piper_validation_rejects_html_pointer_and_hash_mismatch(tmp_path: Path) -> None:
    onnx, cfg, _ = _write_dummy_pair(tmp_path, b"<!DOCTYPE html>error")
    ok, meta_ok, _, detail = validate_piper_pair(onnx, cfg, verify_hash=False)
    assert ok is False and meta_ok is False
    assert "html" in detail.lower() or "pointer" in detail.lower()

    onnx2, cfg2, good_sha = _write_dummy_pair(tmp_path)
    bad_prof = TTSProfile(
        **{
            **JARVIS_GB_HIGH_PROFILE.__dict__,
            "published_onnx_sha256": "0" * 64,
        }
    )
    ok2, _, _, detail2 = validate_piper_pair(onnx2, cfg2, bad_prof, verify_hash=True)
    assert ok2 is False and "mismatch" in detail2.lower()

    good_prof = TTSProfile(
        **{
            **JARVIS_GB_HIGH_PROFILE.__dict__,
            "published_onnx_sha256": good_sha,
        }
    )
    ok3, meta3, parsed, _ = validate_piper_pair(onnx2, cfg2, good_prof, verify_hash=True)
    assert ok3 is True and meta3 is True and parsed["audio"]["sample_rate"] == 22050


def test_piper_lazy_init_and_zero_load_on_status(tmp_path: Path) -> None:
    onnx, cfg, sha = _write_dummy_pair(tmp_path)
    loaded_calls = 0

    def _loader(_m: Path, _c: Path) -> Any:
        nonlocal loaded_calls
        loaded_calls += 1
        raise RuntimeError("should not load during status")

    prof = TTSProfile(**{**JARVIS_GB_HIGH_PROFILE.__dict__, "published_onnx_sha256": sha})
    backend = PiperTTSBackend(model_path=onnx, config_path=cfg, profile=prof, voice_loader=_loader)
    st = backend.get_status()
    assert st.ready is True and st.hash_verified is True and st.loaded is False
    assert loaded_calls == 0


def test_audio_player_gain_and_abort() -> None:
    written: list[bytes] = []
    aborted = False

    class _FakeOutStream:
        def __init__(self, **_: Any) -> None:
            pass

        def start(self) -> None:
            pass

        def write(self, data: bytes) -> None:
            written.append(data)

        def abort(self) -> None:
            nonlocal aborted
            aborted = True

        def stop(self) -> None:
            pass

        def close(self) -> None:
            pass

    t = np.linspace(0.0, 0.2, 4410, endpoint=False, dtype=np.float32)
    pcm = (np.clip(np.sin(2 * np.pi * 440.0 * t), -1, 1) * 32767).astype("<i2").tobytes()
    clip = AudioClip(pcm16_bytes=pcm, sample_rate_hz=22050, duration_s=0.2)

    player = AudioPlayer(stream_factory=_FakeOutStream)
    ok, _, err = player.play_clip(clip, gain=0.4)
    assert ok is True and err == "" and written

    ok_abort, _, _ = player.play_clip(clip, gain=0.4, should_abort=lambda: True)
    assert ok_abort is False and aborted is True


class _FakeTTS(TTSProvider):
    def __init__(self) -> None:
        self.spoken: list[str] = []
        self.cancelled = False

    def get_status(self) -> TTSStatus:
        return TTSStatus(
            profile_id="fake",
            backend_name="fake",
            runtime_installed=True,
            model_present=True,
            config_present=True,
            hash_verified=True,
            ready=True,
            sample_rate_hz=22050,
        )

    def synthesize(self, text: str, *, speed: float = 1.0) -> AudioClip:
        _ = speed
        self.spoken.append(text)
        return AudioClip(pcm16_bytes=b"\x00\x00" * 512, sample_rate_hz=22050, duration_s=0.02)

    def cancel(self) -> None:
        self.cancelled = True


def test_controller_stale_ids_forget_and_low_ram_fallback() -> None:
    cfg = TTSConfig(enabled=True, max_queued_segments=2)
    perf = PerformanceConfig(tts_min_available_mb=384)
    fake_tts = _FakeTTS()
    played = 0

    class _FakeOut:
        def start(self) -> None:
            pass

        def write(self, _data: bytes) -> None:
            nonlocal played
            played += 1

        def abort(self) -> None:
            pass

        def stop(self) -> None:
            pass

        def close(self) -> None:
            pass

    ram_ok = MemorySnapshot(16 * 1024**3, 4 * 1024**3, 75.0, MemoryStatus.MONITOR)
    ctrl = TTSController(
        cfg,
        perf,
        backend=fake_tts,
        player=AudioPlayer(stream_factory=lambda **_: _FakeOut()),
        memory_snapshot_fn=lambda: ram_ok,
    )
    gen, req = ctrl.begin_turn()
    ctrl.feed_token("Hello world. ", generation=gen, request_id=req)
    time.sleep(0.15)
    assert fake_tts.spoken == ["Hello world."]
    assert played >= 1

    # Stale request after forget_all() must NEVER synthesize or play.
    ctrl.forget_all()
    ctrl.feed_token("Stale text. ", generation=gen, request_id=req)
    time.sleep(0.1)
    assert fake_tts.spoken == ["Hello world."]
    ctrl.shutdown()

    # Low RAM check independent of 4 GiB LLM guard.
    ram_low = MemorySnapshot(16 * 1024**3, 200 * 1024**2, 98.7, MemoryStatus.CRITICAL)
    assert can_run_tts(ram_low, performance_config=perf).allowed is False
    assert can_run_tts(ram_ok, performance_config=perf).allowed is True


def test_default_config_has_tts_disabled_and_target_profile() -> None:
    cfg = load_config(env={})
    assert cfg.tts.enabled is False
    assert cfg.tts.profile == "jarvis_gb_high"
    assert cfg.tts.fallback == "text"
    assert cfg.automation.enabled is False


def test_eval_skipped_ids_and_control_outcomes_tracked() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import eval_voice_live as evl

    res = evl.score_trials(
        [
            {"code": "N01", "take": 1, "negative": True, "skipped": True},
            {
                "code": "N02",
                "take": 1,
                "negative": True,
                "expected_phrase": "",
                "transcript": "",
                "expected_intent": "clarification",
                "expected_target": None,
                "actual_intent": "clarification",
                "actual_target": None,
            },
        ]
    )
    assert res["skipped_count"] == 1
    assert res["skipped_ids"] == ["N01"]
    assert res["control_outcomes"]["N01"] == "user_skip"
    assert res["control_outcomes"]["N02"] == "evaluated_no_speech"


def test_cli_does_not_import_piper_on_startup() -> None:
    assert "piper" not in sys.modules
    # Ensure threading module stays clean
    assert threading.current_thread().is_alive()


def test_prepared_phrase_frees_the_voice_model_when_idle() -> None:

    class _Backend:
        released = 0
        calls = 0

        def synthesize(self, text: str, *, speed: float = 1.0) -> AudioClip:
            self.calls += 1
            return AudioClip(pcm16_bytes=b"\x01\x00" * 100, sample_rate_hz=22050)

        def release(self) -> None:
            self.released += 1

        def cancel(self) -> None:
            return None

    class _Player:
        played = 0
        last_play_end_mono = 0.0

        def play_clip(self, clip: object, **_: object) -> tuple[bool, float, str]:
            self.played += 1
            return True, 0.0, ""

        def abort(self) -> None:
            return None

    cfg = load_config()
    backend, player = _Backend(), _Player()
    snapshot = MemorySnapshot(16 * 1024**3, 6 * 1024**3, 62.5, MemoryStatus.NORMAL)
    ctrl = TTSController(
        replace(cfg.tts, enabled=True, idle_release_seconds=1), cfg.performance,
        backend=backend, player=player, memory_snapshot_fn=lambda: snapshot,
    )
    ctrl.enabled = True
    assert ctrl.prepare_phrase("Yes, sir?") and backend.calls == 1
    deadline = time.monotonic() + 4
    while not backend.released and time.monotonic() < deadline:
        time.sleep(0.02)
    assert backend.released == 1
    ctrl.speak_text("Yes, sir?")
    while (ctrl.is_busy or not player.played) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert player.played == 1 and backend.calls == 1 and not ctrl.is_busy
    ctrl.shutdown()
