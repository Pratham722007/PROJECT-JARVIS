"""RAM, CPU, disk monitoring and conservative local inference guards."""

from __future__ import annotations

import shutil
import threading
from pathlib import Path
from typing import Any

from jarvis.core.config import PerformanceConfig
from jarvis.core.exceptions import ConcurrencyLimitError, InsufficientMemoryError
from jarvis.core.types import MemorySnapshot, MemoryStatus

try:
    import psutil
except ImportError:  # pragma: no cover - fallback if psutil is unavailable
    psutil = None  # type: ignore[assignment]


def classify_memory(
    available_mb: float,
    *,
    monitor_mb: int = 5120,
    warning_mb: int = 4096,
    critical_mb: int = 2048,
) -> MemoryStatus:
    """Classify available RAM using conservative Phase 1 thresholds.

    > 5 GiB   -> NORMAL
    4-5 GiB   -> MONITOR
    2-<4 GiB  -> WARNING (avoid automatic cold loading)
    < 2 GiB   -> CRITICAL (do not initiate a new model load)
    """
    if available_mb < critical_mb:
        return MemoryStatus.CRITICAL
    if available_mb < warning_mb:
        return MemoryStatus.WARNING
    if available_mb < monitor_mb:
        return MemoryStatus.MONITOR
    return MemoryStatus.NORMAL


def get_memory_snapshot(
    performance_config: PerformanceConfig | None = None,
) -> MemorySnapshot:
    """Read current system RAM usage via psutil."""
    cfg = performance_config or PerformanceConfig()
    if psutil is None:
        return MemorySnapshot(
            total_bytes=0,
            available_bytes=0,
            used_percent=0.0,
            status=MemoryStatus.UNKNOWN,
        )

    vm = psutil.virtual_memory()
    available_mb = vm.available / (1024**2)
    status = classify_memory(
        available_mb,
        monitor_mb=cfg.memory_monitor_mb,
        warning_mb=cfg.memory_warning_mb,
        critical_mb=cfg.memory_critical_mb,
    )
    return MemorySnapshot(
        total_bytes=int(vm.total),
        available_bytes=int(vm.available),
        used_percent=float(vm.percent),
        status=status,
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
        "total_gib": round(usage.total / (1024**3), 2),
        "used_gib": round(usage.used / (1024**3), 2),
        "free_gib": round(usage.free / (1024**3), 2),
    }


def evaluate_model_load_safety(
    snapshot: MemorySnapshot,
    *,
    model_already_loaded: bool,
    performance_config: PerformanceConfig | None = None,
) -> tuple[bool, str | None]:
    """Decide whether initiating a model inference call is safe given available RAM.

    Returns (allowed, warning_or_reason_message).
    """
    cfg = performance_config or PerformanceConfig()
    if not cfg.monitor_resources:
        return True, None

    if snapshot.status == MemoryStatus.UNKNOWN:
        return True, "Memory monitoring unavailable (psutil missing); proceed with caution."

    if model_already_loaded:
        if snapshot.status == MemoryStatus.CRITICAL:
            return (
                True,
                f"Low available RAM ({snapshot.available_gib:.2f} GiB), but model is already "
                "loaded. Consider closing other apps or running /unload when finished.",
            )
        return True, None

    # Cold load path: enforce strict conservative guards.
    if snapshot.status == MemoryStatus.CRITICAL:
        return (
            False,
            f"Refusing cold model load: only {snapshot.available_gib:.2f} GiB RAM available "
            f"(critical threshold: {cfg.memory_critical_mb / 1024:.2f} GiB). "
            "Close some applications and try again. Simulated commands and diagnostics still work.",
        )
    if snapshot.status == MemoryStatus.WARNING:
        return (
            False,
            f"Warning: only {snapshot.available_gib:.2f} GiB RAM available "
            f"(warning threshold: {cfg.memory_warning_mb / 1024:.2f} GiB). "
            "Automatic cold model loading is paused to prevent heavy paging. "
            "Free up RAM above 4 GiB or use deterministic commands.",
        )
    if snapshot.status == MemoryStatus.MONITOR:
        return (
            True,
            f"Monitoring RAM: {snapshot.available_gib:.2f} GiB available before model load.",
        )
    return True, None


class ResourceMonitor:
    """Samples minimum available memory and peak CPU during an inference call."""

    def __init__(
        self,
        performance_config: PerformanceConfig | None = None,
        *,
        sample_interval_s: float = 0.25,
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
            "min_available_gib": (
                round(self.min_available_bytes / (1024**3), 2)
                if self.min_available_bytes is not None
                else None
            ),
            "max_cpu_percent": (
                round(self.max_cpu_percent, 1) if self.max_cpu_percent is not None else None
            ),
        }


class InferenceGuard:
    """Prevents concurrent local LLM requests and enforces the Phase 1 memory guard."""

    def __init__(self, performance_config: PerformanceConfig | None = None) -> None:
        self.performance_config = performance_config or PerformanceConfig()
        self._semaphore = threading.BoundedSemaphore(
            value=self.performance_config.maximum_parallel_requests
        )

    def acquire(
        self,
        *,
        model_already_loaded: bool,
        snapshot: MemorySnapshot | None = None,
    ) -> str | None:
        acquired = self._semaphore.acquire(blocking=False)
        if not acquired:
            raise ConcurrencyLimitError(
                "Another local AI request is already running. Wait for it to finish or cancel it."
            )

        effective_snapshot = snapshot or get_memory_snapshot(self.performance_config)
        allowed, message = evaluate_model_load_safety(
            effective_snapshot,
            model_already_loaded=model_already_loaded,
            performance_config=self.performance_config,
        )
        if not allowed:
            self._semaphore.release()
            raise InsufficientMemoryError(message or "Insufficient available RAM for model load.")
        return message

    def release(self) -> None:
        try:
            self._semaphore.release()
        except ValueError:
            pass
