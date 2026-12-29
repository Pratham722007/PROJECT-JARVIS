"""Offline boundary tests for the Phase 1.5 separated memory policy."""

from __future__ import annotations

import time

import pytest

from jarvis.core.config import PerformanceConfig, load_config
from jarvis.core.exceptions import ConcurrencyLimitError, InsufficientMemoryError
from jarvis.core.types import MemorySnapshot, MemoryStatus
from jarvis.diagnostics.resources import (
    BYTES_PER_GIB,
    BYTES_PER_MIB,
    InferenceGuard,
    can_capture_audio,
    can_load_speech_engine,
    can_run_lightweight,
    classify_memory_bytes,
    evaluate_llm_policy,
)


def _snap(
    available_bytes: int, cfg: PerformanceConfig | None = None, age_s: float = 0.0
) -> MemorySnapshot:
    c = cfg or PerformanceConfig()
    status = classify_memory_bytes(
        available_bytes,
        monitor_bytes=c.memory_monitor_mb * BYTES_PER_MIB,
        warning_bytes=c.memory_warning_mb * BYTES_PER_MIB,
        critical_bytes=c.memory_critical_mb * BYTES_PER_MIB,
    )
    return MemorySnapshot(
        total_bytes=16 * BYTES_PER_GIB,
        available_bytes=available_bytes,
        used_percent=round((1 - available_bytes / (16 * BYTES_PER_GIB)) * 100, 1),
        status=status,
        captured_monotonic=time.monotonic() - age_s,
    )


def test_exact_byte_boundaries_for_4_gib_cutoff() -> None:
    cutoff = 4096 * BYTES_PER_MIB
    below = evaluate_llm_policy(_snap(cutoff - 1), model_already_loaded=False)
    at_cutoff = evaluate_llm_policy(_snap(cutoff), model_already_loaded=False)
    above = evaluate_llm_policy(_snap(cutoff + 1), model_already_loaded=False)

    assert below.allowed is False
    assert below.action == "llm_cold_load"
    assert at_cutoff.allowed is True
    assert above.allowed is True


def test_unknown_memory_fails_closed_for_llm_and_speech() -> None:
    unknown = MemorySnapshot(
        total_bytes=0,
        available_bytes=0,
        used_percent=0.0,
        status=MemoryStatus.UNKNOWN,
    )
    assert can_run_lightweight().allowed is True
    assert can_capture_audio(unknown).allowed is False
    assert can_load_speech_engine(unknown).allowed is False
    assert evaluate_llm_policy(unknown, model_already_loaded=False).allowed is False


def test_warm_compatible_vs_context_mismatch_and_headroom() -> None:
    # 2.5 GiB free: blocks cold load, allows warm compatible, blocks context mismatch.
    snap_2_5 = _snap(int(2.5 * BYTES_PER_GIB))
    assert evaluate_llm_policy(
        snap_2_5, model_already_loaded=True, context_compatible=True
    ).allowed is True
    mismatched = evaluate_llm_policy(
        snap_2_5, model_already_loaded=True, context_compatible=False
    )
    assert mismatched.allowed is False
    assert "Context setting differs" in mismatched.reason

    # Below warm headroom reserve (512 MiB): even a warm model is paused safely.
    snap_low = _snap(300 * BYTES_PER_MIB)
    warm_low = evaluate_llm_policy(
        snap_low, model_already_loaded=True, context_compatible=True
    )
    assert warm_low.allowed is False
    assert warm_low.is_warm_compatible is True


def test_speech_and_capture_independent_of_4_gib_llm_guard() -> None:
    # 1.5 GiB free: LLM cold load blocked, but audio capture + whisper.cpp base allowed.
    snap_1_5 = _snap(int(1.5 * BYTES_PER_GIB))
    assert can_run_lightweight().allowed is True
    assert can_capture_audio(snap_1_5).allowed is True
    assert can_load_speech_engine(snap_1_5).allowed is True
    assert evaluate_llm_policy(snap_1_5, model_already_loaded=False).allowed is False

    # 500 MiB free: capture allowed (>256 MiB), speech blocked (<768 MiB).
    snap_500 = _snap(500 * BYTES_PER_MIB)
    assert can_capture_audio(snap_500).allowed is True
    assert can_load_speech_engine(snap_500).allowed is False


def test_inference_guard_concurrency_and_stale_snapshot_reread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    guard = InferenceGuard()
    fresh_ok = _snap(6 * BYTES_PER_GIB)
    guard.acquire(model_already_loaded=False, snapshot=fresh_ok)
    with pytest.raises(ConcurrencyLimitError):
        guard.acquire(model_already_loaded=False, snapshot=fresh_ok)
    guard.release()

    # Stale snapshot claimed 6 GiB free, but fresh read shows only 1 GiB -> blocked!
    stale_ok = _snap(6 * BYTES_PER_GIB, age_s=30.0)
    monkeypatch.setattr(
        "jarvis.diagnostics.resources.get_memory_snapshot",
        lambda _cfg=None: _snap(1 * BYTES_PER_GIB),
    )
    with pytest.raises(InsufficientMemoryError):
        guard.acquire(
            model_already_loaded=False,
            snapshot=stale_ok,
            max_snapshot_age_s=5.0,
        )


def test_default_config_keeps_4_gib_and_new_speech_fields() -> None:
    cfg = load_config(env={})
    assert cfg.performance.memory_warning_mb == 4096
    assert cfg.performance.min_warm_headroom_mb == 512
    assert cfg.performance.speech_min_available_mb == 768
    assert cfg.speech.language == "en"  # Faster English model; "/language auto" still works.
    assert cfg.speech.max_recording_seconds == 15
    assert cfg.speech.min_recording_ms == 250
    assert cfg.speech.review_transcript is True
    assert cfg.speech.enabled is False
