"""Tests for diagnostics, memory policy thresholds, and concurrency guards."""

from __future__ import annotations

import pytest

from jarvis.core.config import load_config
from jarvis.core.exceptions import ConcurrencyLimitError, InsufficientMemoryError
from jarvis.core.types import DiagnosticStatus, MemorySnapshot, MemoryStatus
from jarvis.diagnostics.health_check import format_report_text, run_diagnostics
from jarvis.diagnostics.resources import (
    InferenceGuard,
    classify_memory,
    evaluate_model_load_safety,
)


def test_classify_memory_thresholds() -> None:
    assert classify_memory(6000) == MemoryStatus.NORMAL
    assert classify_memory(4500) == MemoryStatus.MONITOR
    assert classify_memory(3000) == MemoryStatus.WARNING
    assert classify_memory(1500) == MemoryStatus.CRITICAL


def test_cold_load_blocked_when_low_or_critical_ram() -> None:
    critical = MemorySnapshot(
        total_bytes=16 * 1024**3,
        available_bytes=1024 * 1024**2,
        used_percent=93.0,
        status=MemoryStatus.CRITICAL,
    )
    allowed, msg = evaluate_model_load_safety(critical, model_already_loaded=False)
    assert allowed is False
    assert msg is not None and "critical" in msg.lower()

    warning = MemorySnapshot(
        total_bytes=16 * 1024**3,
        available_bytes=3000 * 1024**2,
        used_percent=81.0,
        status=MemoryStatus.WARNING,
    )
    allowed_warn, _ = evaluate_model_load_safety(warning, model_already_loaded=False)
    assert allowed_warn is False

    # Already-loaded model stays usable with a warning even at critical RAM.
    allowed_warm, msg_warm = evaluate_model_load_safety(critical, model_already_loaded=True)
    assert allowed_warm is True
    assert msg_warm is not None


def test_inference_guard_enforces_single_request_and_memory() -> None:
    guard = InferenceGuard()
    normal = MemorySnapshot(
        total_bytes=16 * 1024**3,
        available_bytes=8 * 1024**3,
        used_percent=50.0,
        status=MemoryStatus.NORMAL,
    )
    critical = MemorySnapshot(
        total_bytes=16 * 1024**3,
        available_bytes=1024 * 1024**2,
        used_percent=93.0,
        status=MemoryStatus.CRITICAL,
    )

    guard.acquire(model_already_loaded=False, snapshot=normal)
    with pytest.raises(ConcurrencyLimitError):
        guard.acquire(model_already_loaded=False, snapshot=normal)
    guard.release()

    with pytest.raises(InsufficientMemoryError):
        guard.acquire(model_already_loaded=False, snapshot=critical)


class _OfflineFakeProvider:
    def is_available(self) -> bool:
        return False

    def get_version(self) -> str:
        from jarvis.core.exceptions import OllamaUnavailableError

        raise OllamaUnavailableError("offline")


def test_diagnostics_works_gracefully_when_ollama_offline() -> None:
    cfg = load_config(env={})
    checks = run_diagnostics(cfg, ai_provider=_OfflineFakeProvider())  # type: ignore[arg-type]
    text = format_report_text(checks)
    assert "[UNAVAILABLE]" in text
    assert "[DISABLED]" in text
    statuses = {c.name: c.status for c in checks}
    assert statuses["Ollama server"] == DiagnosticStatus.UNAVAILABLE
    assert statuses["Desktop automation"] == DiagnosticStatus.DISABLED
