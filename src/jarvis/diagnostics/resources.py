"""RAM, CPU, disk monitoring and separated Phase 1.5 resource policies.

Internal comparisons use exact bytes (1 MiB = 1,048,576 bytes; 1 GiB = 1,073,741,824 bytes).
Config keys ending in `*_mb` are binary MiB for backward compatibility with Phase 1.
"""

from __future__ import annotations

import shutil
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jarvis.core.config import PerformanceConfig
from jarvis.core.exceptions import ConcurrencyLimitError, InsufficientMemoryError
from jarvis.core.types import MemorySnapshot, MemoryStatus

try:
    import psutil
except ImportError:  # pragma: no cover - fallback if psutil is unavailable
    psutil = None  # type: ignore[assignment]

BYTES_PER_MIB = 1024 * 1024
BYTES_PER_GIB = 1024**3
DEFAULT_MAX_SNAPSHOT_AGE_S = 5.0


@dataclass(frozen=True)
class MemoryDecision:
    """Typed decision returned by the separated Phase 1.5 resource policy."""

    allowed: bool
    action: str
    reason: str
    available_bytes: int
    threshold_bytes: int
    status: MemoryStatus
    is_warm_compatible: bool = False


def classify_memory_bytes(
    available_bytes: int,
    *,
    monitor_bytes: int = 5120 * BYTES_PER_MIB,
    warning_bytes: int = 4096 * BYTES_PER_MIB,
    critical_bytes: int = 2048 * BYTES_PER_MIB,
) -> MemoryStatus:
    """Classify available RAM using exact byte comparisons."""
    if available_bytes < critical_bytes:
        return MemoryStatus.CRITICAL
    if available_bytes < warning_bytes:
        return MemoryStatus.WARNING
    if available_bytes < monitor_bytes:
        return MemoryStatus.MONITOR
    return MemoryStatus.NORMAL


def classify_memory(
    available_mb: float,
    *,
    monitor_mb: int = 5120,
    warning_mb: int = 4096,
    critical_mb: int = 2048,
) -> MemoryStatus:
    """Backward-compatible MiB wrapper around `classify_memory_bytes`."""
    return classify_memory_bytes(
        int(available_mb * BYTES_PER_MIB),
        monitor_bytes=monitor_mb * BYTES_PER_MIB,
        warning_bytes=warning_mb * BYTES_PER_MIB,
        critical_bytes=critical_mb * BYTES_PER_MIB,
    )


def get_memory_snapshot(
    performance_config: PerformanceConfig | None = None,
) -> MemorySnapshot:
    """Read current system RAM usage via psutil with monotonic timestamp."""
    cfg = performance_config or PerformanceConfig()
    now = time.monotonic()
    if psutil is None:
        return MemorySnapshot(
            total_bytes=0,
            available_bytes=0,
            used_percent=0.0,
            status=MemoryStatus.UNKNOWN,
            captured_monotonic=now,
        )

    vm = psutil.virtual_memory()
    available_bytes = int(vm.available)
    status = classify_memory_bytes(
        available_bytes,
        monitor_bytes=cfg.memory_monitor_mb * BYTES_PER_MIB,
        warning_bytes=cfg.memory_warning_mb * BYTES_PER_MIB,
        critical_bytes=cfg.memory_critical_mb * BYTES_PER_MIB,
    )
    return MemorySnapshot(
        total_bytes=int(vm.total),
        available_bytes=available_bytes,
        used_percent=float(vm.percent),
        status=status,
        captured_monotonic=now,
    )


def get_cpu_percent(interval: float | None = 0.0) -> float | None:
    """Return instantaneous CPU utilization percentage when psutil is available."""
    if psutil is None:
        return None
    try:
        return float(psutil.cpu_percent(interval=interval))
    except OSError:
        return None


def get_disk_usage(path: Path) -> dict[str, float]:
    """Return total, used, and free GiB for the drive containing `path`."""
    target = path if path.exists() else path.anchor or Path.cwd()
    usage = shutil.disk_usage(target)
    return {
        "total_gib": round(usage.total / BYTES_PER_GIB, 2),
        "used_gib": round(usage.used / BYTES_PER_GIB, 2),
        "free_gib": round(usage.free / BYTES_PER_GIB, 2),
    }


def can_run_lightweight() -> MemoryDecision:
    """CLI startup, help, status, and deterministic routing need no LLM."""
    return MemoryDecision(
        allowed=True,
        action="lightweight_command",
        reason="Lightweight operations require no LLM or speech model.",
        available_bytes=0,
        threshold_bytes=0,
        status=MemoryStatus.NORMAL,
    )


def can_capture_audio(
    snapshot: MemorySnapshot | None = None,
    *,
    performance_config: PerformanceConfig | None = None,
) -> MemoryDecision:
    """Check independent RAM headroom for bounded mono audio capture."""
    cfg = performance_config or PerformanceConfig()
    snap = snapshot if snapshot is not None else get_memory_snapshot(cfg)
    threshold_bytes = cfg.audio_capture_min_available_mb * BYTES_PER_MIB

    if not cfg.monitor_resources:
        return MemoryDecision(
            allowed=True,
            action="audio_capture",
            reason="Resource monitoring disabled.",
            available_bytes=snap.available_bytes,
            threshold_bytes=threshold_bytes,
            status=snap.status,
        )
    if snap.status == MemoryStatus.UNKNOWN:
        return MemoryDecision(
            allowed=False,
            action="audio_capture",
            reason="Cannot verify available RAM for audio capture (psutil unavailable).",
            available_bytes=0,
            threshold_bytes=threshold_bytes,
            status=snap.status,
        )
    if snap.available_bytes < threshold_bytes:
        return MemoryDecision(
            allowed=False,
            action="audio_capture",
            reason=(
                f"Low RAM ({snap.available_gib:.2f} GiB free < "
                f"{threshold_bytes / BYTES_PER_MIB:.0f} MiB audio reserve). "
                "Typed commands and simulation still work."
            ),
            available_bytes=snap.available_bytes,
            threshold_bytes=threshold_bytes,
            status=snap.status,
        )
    return MemoryDecision(
        allowed=True,
        action="audio_capture",
        reason="Sufficient RAM for bounded audio capture.",
        available_bytes=snap.available_bytes,
        threshold_bytes=threshold_bytes,
        status=snap.status,
    )


def can_load_speech_engine(
    snapshot: MemorySnapshot | None = None,
    *,
    performance_config: PerformanceConfig | None = None,
) -> MemoryDecision:
    """Independent RAM check for whisper.cpp Base (separate from 4.00 GiB LLM guard)."""
    cfg = performance_config or PerformanceConfig()
    snap = snapshot if snapshot is not None else get_memory_snapshot(cfg)
    threshold_bytes = cfg.speech_min_available_mb * BYTES_PER_MIB

    if not cfg.monitor_resources:
        return MemoryDecision(
            allowed=True,
            action="speech_transcription",
            reason="Resource monitoring disabled.",
            available_bytes=snap.available_bytes,
            threshold_bytes=threshold_bytes,
            status=snap.status,
        )
    if snap.status == MemoryStatus.UNKNOWN:
        return MemoryDecision(
            allowed=False,
            action="speech_transcription",
            reason="Cannot verify available RAM for speech transcription (psutil unavailable).",
            available_bytes=0,
            threshold_bytes=threshold_bytes,
            status=snap.status,
        )
    if snap.available_bytes < threshold_bytes:
        return MemoryDecision(
            allowed=False,
            action="speech_transcription",
            reason=(
                f"Low RAM ({snap.available_gib:.2f} GiB free < "
                f"{threshold_bytes / BYTES_PER_MIB:.0f} MiB speech threshold). "
                "Speech transcription skipped; typed input and simulation still work."
            ),
            available_bytes=snap.available_bytes,
            threshold_bytes=threshold_bytes,
            status=snap.status,
        )
    return MemoryDecision(
        allowed=True,
        action="speech_transcription",
        reason="Sufficient RAM for local speech transcription.",
        available_bytes=snap.available_bytes,
        threshold_bytes=threshold_bytes,
        status=snap.status,
    )


def can_run_tts(
    snapshot: MemorySnapshot | None = None,
    *,
    performance_config: PerformanceConfig | None = None,
) -> MemoryDecision:
    """Independent RAM check for local Piper TTS (separate from 4.00 GiB LLM guard)."""
    cfg = performance_config or PerformanceConfig()
    snap = snapshot if snapshot is not None else get_memory_snapshot(cfg)
    threshold_bytes = cfg.tts_min_available_mb * BYTES_PER_MIB

    if not cfg.monitor_resources:
        return MemoryDecision(
            allowed=True,
            action="tts_synthesis",
            reason="Resource monitoring disabled.",
            available_bytes=snap.available_bytes,
            threshold_bytes=threshold_bytes,
            status=snap.status,
        )
    if snap.status == MemoryStatus.UNKNOWN:
        return MemoryDecision(
            allowed=False,
            action="tts_synthesis",
            reason="Cannot verify available RAM for TTS (psutil unavailable). Keeping text-only.",
            available_bytes=0,
            threshold_bytes=threshold_bytes,
            status=snap.status,
        )
    if snap.available_bytes < threshold_bytes:
        return MemoryDecision(
            allowed=False,
            action="tts_synthesis",
            reason=(
                f"Low RAM ({snap.available_gib:.2f} GiB free < "
                f"{threshold_bytes / BYTES_PER_MIB:.0f} MiB TTS threshold). "
                "Speech output skipped; text reply remains available."
            ),
            available_bytes=snap.available_bytes,
            threshold_bytes=threshold_bytes,
            status=snap.status,
        )
    return MemoryDecision(
        allowed=True,
        action="tts_synthesis",
        reason="Sufficient RAM for local Piper TTS synthesis.",
        available_bytes=snap.available_bytes,
        threshold_bytes=threshold_bytes,
        status=snap.status,
    )


def evaluate_llm_policy(
    snapshot: MemorySnapshot,
    *,
    model_already_loaded: bool,
    context_compatible: bool = True,
    performance_config: PerformanceConfig | None = None,
) -> MemoryDecision:
    """Phase 1.5 separated LLM load policy using exact byte comparisons.

    - Warm compatible model (loaded AND same context): requires `min_warm_headroom_mb`.
    - Uncertain load or context mismatch: treated as COLD.
    - Cold load: preserves default 4.00 GiB (4096 MiB) guard until approved otherwise.
    - UNKNOWN availability: fails closed for cold loads.
    """
    cfg = performance_config or PerformanceConfig()
    cold_threshold_bytes = cfg.memory_warning_mb * BYTES_PER_MIB
    critical_bytes = cfg.memory_critical_mb * BYTES_PER_MIB
    warm_headroom_bytes = cfg.min_warm_headroom_mb * BYTES_PER_MIB
    is_warm = bool(model_already_loaded and context_compatible)

    if not cfg.monitor_resources:
        return MemoryDecision(
            allowed=True,
            action="llm_inference",
            reason="",
            available_bytes=snapshot.available_bytes,
            threshold_bytes=warm_headroom_bytes if is_warm else cold_threshold_bytes,
            status=snapshot.status,
            is_warm_compatible=is_warm,
        )

    if snapshot.status == MemoryStatus.UNKNOWN:
        return MemoryDecision(
            allowed=False,
            action="llm_cold_load" if not is_warm else "llm_warm_request",
            reason=(
                "Cannot verify available RAM (psutil unavailable). Refusing LLM load to protect "
                "system responsiveness; deterministic commands and diagnostics still work."
            ),
            available_bytes=0,
            threshold_bytes=warm_headroom_bytes if is_warm else cold_threshold_bytes,
            status=snapshot.status,
            is_warm_compatible=False,
        )

    if is_warm:
        if snapshot.available_bytes < warm_headroom_bytes:
            return MemoryDecision(
                allowed=False,
                action="llm_warm_request",
                reason=(
                    f"Low RAM ({snapshot.available_gib:.2f} GiB free < "
                    f"{warm_headroom_bytes / BYTES_PER_MIB:.0f} MiB warm headroom reserve). "
                    "Pausing generation to protect Windows responsiveness. "
                    "Deterministic commands still work."
                ),
                available_bytes=snapshot.available_bytes,
                threshold_bytes=warm_headroom_bytes,
                status=snapshot.status,
                is_warm_compatible=True,
            )
        warning = (
            f"Monitoring RAM ({snapshot.available_gib:.2f} GiB free) for warm model request."
            if snapshot.available_bytes < critical_bytes
            else ""
        )
        return MemoryDecision(
            allowed=True,
            action="llm_warm_request",
            reason=warning,
            available_bytes=snapshot.available_bytes,
            threshold_bytes=warm_headroom_bytes,
            status=snapshot.status,
            is_warm_compatible=True,
        )

    # Cold load (including uncertain load or context mismatch).
    mismatch_note = (
        " Context setting differs from loaded model (would trigger reload)."
        if model_already_loaded and not context_compatible
        else ""
    )
    if snapshot.available_bytes < critical_bytes:
        return MemoryDecision(
            allowed=False,
            action="llm_cold_load",
            reason=(
                f"Refusing cold model load: {snapshot.available_gib:.2f} GiB free "
                f"(< {critical_bytes / BYTES_PER_GIB:.2f} GiB critical threshold)."
                f"{mismatch_note} Close apps and retry; deterministic commands still work."
            ),
            available_bytes=snapshot.available_bytes,
            threshold_bytes=cold_threshold_bytes,
            status=snapshot.status,
            is_warm_compatible=False,
        )
    if snapshot.available_bytes < cold_threshold_bytes:
        return MemoryDecision(
            allowed=False,
            action="llm_cold_load",
            reason=(
                f"Only {snapshot.available_gib:.2f} GiB RAM available "
                f"(cold-load threshold: {cold_threshold_bytes / BYTES_PER_GIB:.2f} GiB / "
                f"{cold_threshold_bytes / 1_000_000_000:.2f} GB).{mismatch_note} "
                "Cold model loading paused to prevent heavy paging; "
                "deterministic commands and simulation still work."
            ),
            available_bytes=snapshot.available_bytes,
            threshold_bytes=cold_threshold_bytes,
            status=snapshot.status,
            is_warm_compatible=False,
        )
    if snapshot.available_bytes < cfg.memory_monitor_mb * BYTES_PER_MIB:
        return MemoryDecision(
            allowed=True,
            action="llm_cold_load",
            reason=f"Monitoring RAM: {snapshot.available_gib:.2f} GiB free before cold model load.",
            available_bytes=snapshot.available_bytes,
            threshold_bytes=cold_threshold_bytes,
            status=snapshot.status,
            is_warm_compatible=False,
        )
    return MemoryDecision(
        allowed=True,
        action="llm_cold_load",
        reason="",
        available_bytes=snapshot.available_bytes,
        threshold_bytes=cold_threshold_bytes,
        status=snapshot.status,
        is_warm_compatible=False,
    )


def evaluate_model_load_safety(
    snapshot: MemorySnapshot,
    *,
    model_already_loaded: bool,
    context_compatible: bool = True,
    performance_config: PerformanceConfig | None = None,
) -> tuple[bool, str | None]:
    """Backward-compatible tuple helper delegating to `evaluate_llm_policy`."""
    decision = evaluate_llm_policy(
        snapshot,
        model_already_loaded=model_already_loaded,
        context_compatible=context_compatible,
        performance_config=performance_config,
    )
    return decision.allowed, decision.reason or None


class ResourceMonitor:
    """Samples minimum available memory and peak CPU during an inference call."""

    def __init__(
        self,
        performance_config: PerformanceConfig | None = None,
        *,
        sample_interval_s: float = 0.2,
    ) -> None:
        self.performance_config = performance_config or PerformanceConfig()
        self.sample_interval_s = sample_interval_s
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self.min_available_bytes: int | None = None
        self.max_cpu_percent: float | None = None
        self.samples: int = 0

    def _sample_once(self) -> None:
        snap = get_memory_snapshot(self.performance_config)
        if snap.total_bytes > 0:
            if self.min_available_bytes is None or snap.available_bytes < self.min_available_bytes:
                self.min_available_bytes = snap.available_bytes
        cpu = get_cpu_percent(interval=None)
        if cpu is not None:
            if self.max_cpu_percent is None or cpu > self.max_cpu_percent:
                self.max_cpu_percent = cpu
        self.samples += 1

    def _loop(self) -> None:
        while not self._stop_event.wait(self.sample_interval_s):
            self._sample_once()

    def __enter__(self) -> ResourceMonitor:
        self._stop_event.clear()
        self._sample_once()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self._sample_once()

    def summary(self) -> dict[str, Any]:
        return {
            "samples": self.samples,
            "sample_interval_s": self.sample_interval_s,
            "min_available_gib": (
                round(self.min_available_bytes / BYTES_PER_GIB, 2)
                if self.min_available_bytes is not None
                else None
            ),
            "min_available_bytes": self.min_available_bytes,
            "max_cpu_percent": (
                round(self.max_cpu_percent, 1) if self.max_cpu_percent is not None else None
            ),
        }


class InferenceGuard:
    """Prevents concurrent local LLM requests and enforces the Phase 1.5 memory policy."""

    def __init__(self, performance_config: PerformanceConfig | None = None) -> None:
        self.performance_config = performance_config or PerformanceConfig()
        self._semaphore = threading.BoundedSemaphore(
            value=self.performance_config.maximum_parallel_requests
        )

    def acquire(
        self,
        *,
        model_already_loaded: bool,
        context_compatible: bool = True,
        snapshot: MemorySnapshot | None = None,
        max_snapshot_age_s: float = DEFAULT_MAX_SNAPSHOT_AGE_S,
        performance_config: PerformanceConfig | None = None,
    ) -> str | None:
        """`performance_config` holds the limits of a smaller model, for this call only."""
        acquired = self._semaphore.acquire(blocking=False)
        if not acquired:
            raise ConcurrencyLimitError(
                "Another local AI request is already running. Wait for it to finish or cancel it."
            )

        effective_snapshot = snapshot
        if effective_snapshot is None:
            effective_snapshot = get_memory_snapshot(self.performance_config)
        elif (
            effective_snapshot.captured_monotonic > 0
            and (time.monotonic() - effective_snapshot.captured_monotonic) > max_snapshot_age_s
        ):
            # Re-read stale memory snapshots right before expensive model work.
            effective_snapshot = get_memory_snapshot(self.performance_config)

        decision = evaluate_llm_policy(
            effective_snapshot,
            model_already_loaded=model_already_loaded,
            context_compatible=context_compatible,
            performance_config=performance_config or self.performance_config,
        )
        if not decision.allowed:
            self._semaphore.release()
            raise InsufficientMemoryError(
                decision.reason or "Insufficient available RAM for model load."
            )
        return decision.reason or None

    def release(self) -> None:
        try:
            self._semaphore.release()
        except ValueError:
            pass
