"""Phase 5.1 automated, supervised live evaluation framework (repaired v2.0).

Supports:
- `preflight`     Read-only window/app/resource/worker diagnostic (zero mutations).
- `live-suite`    Full 45-case evaluation (A01-A12, B01-B10, C01-C08, D01-D15).
- `apps-only`     Targeted A01-A12 app cases (with safe precheck).
- `tabs-only`     Targeted B01-B10 browser fixture cases (with safe precheck).
- `retry-blocked` Re-run only unresolved IDs from a validated historical JSON report.

Security & privacy invariants:
- NEVER auto-confirms, replays approvals, or runs commands/paths stored in reports.
- Keeps START consent + exact typed `/confirm <id>` per mutating action.
- Excludes human wait time from `routing_ms`, `dispatch_ms`, `verify_ms`.
- Never stores private window titles, URLs, credentials, documents, or audio.
- Always disarms live control in `finally:`.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any
from unittest.mock import patch

from jarvis.automation.audio import AudioEndpointState, read_battery_status
from jarvis.automation.browser import (
    RealBrowserAdapter,
    TabStripDiagnostic,
    diagnose_browser_tab_strip,
)
from jarvis.automation.catalog import (
    APPROVED_APP_SPECS,
    SUPPORTED_BROWSER_IDS,
    discover_installed_apps,
    resolve_app_id,
    resolve_trusted_executable,
)
from jarvis.automation.controller import AutomationController
from jarvis.automation.results import ActionStatus, ExecutionResult
from jarvis.automation.targets import WindowIdentity, inspect_approved_windows
from jarvis.automation.windows import RealWindowsAdapter, WindowsAdapterProtocol
from jarvis.commands.router import CommandRouter
from jarvis.commands.utilities import try_handle_utility
from jarvis.core.assistant import JarvisAssistant
from jarvis.core.config import JarvisConfig, load_config
from jarvis.core.types import CommandIntent
from jarvis.diagnostics.resources import get_cpu_percent, get_memory_snapshot
from jarvis.memory.session import UtilityState

SCHEMA_VERSION = "phase5.1-v2.0"
SUPPORTED_REPORT_SCHEMAS = frozenset({"phase5.1-v1.0", "phase5.1-v2.0"})
MAX_REPORT_BYTES = 2 * 1024 * 1024  # 2 MiB safety cap on untrusted retry reports.
DEFAULT_CONFIRM_TIMEOUT_S = 15.0
MIN_CONFIRM_TIMEOUT_S = 3.0
MAX_CONFIRM_TIMEOUT_S = 60.0

ALL_APP_IDS: tuple[str, ...] = tuple(f"A{i:02d}" for i in range(1, 13))
ALL_BROWSER_IDS: tuple[str, ...] = tuple(f"B{i:02d}" for i in range(1, 11))
ALL_UTILITY_IDS: tuple[str, ...] = tuple(f"C{i:02d}" for i in range(1, 9))
ALL_SAFETY_IDS: tuple[str, ...] = tuple(f"D{i:02d}" for i in range(1, 16))
ALL_MANDATORY_IDS: frozenset[str] = frozenset(
    ALL_APP_IDS + ALL_BROWSER_IDS + ALL_UTILITY_IDS + ALL_SAFETY_IDS
)

TabDiagFn = Callable[[WindowIdentity], TabStripDiagnostic]
TabInspectorFn = Callable[[WindowIdentity], tuple[int, int | None, str]]
OfflineCheckFn = Callable[[], tuple[bool, str]]


class SuiteStatus(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    BLOCKED = "BLOCKED"
    SKIPPED = "SKIPPED"
    CANCELLED = "CANCELLED"
    UNSUPPORTED = "UNSUPPORTED"
    UNVERIFIED = "UNVERIFIED"
    PARTIAL = "PARTIAL"


_DEFAULT_RETRY_STATUSES = frozenset(
    {SuiteStatus.FAIL, SuiteStatus.BLOCKED, SuiteStatus.UNVERIFIED, SuiteStatus.PARTIAL}
)


def validate_confirm_timeout(value: float) -> float:
    """Validate finite confirmation timeout strictly within [3.0, 60.0] seconds."""
    if isinstance(value, bool):
        raise ValueError("confirm-timeout must be a finite number between 3 and 60 seconds.")
    val = float(value)
    if not math.isfinite(val):
        raise ValueError("confirm-timeout must be finite.")
    if val < MIN_CONFIRM_TIMEOUT_S or val > MAX_CONFIRM_TIMEOUT_S:
        raise ValueError(
            f"confirm-timeout must be between {MIN_CONFIRM_TIMEOUT_S:.0f} and "
            f"{MAX_CONFIRM_TIMEOUT_S:.0f} seconds (got {val})."
        )
    return val


@dataclass(frozen=True)
class RetrySelection:
    """Validated untrusted report selection (contains only case IDs and statuses)."""

    source_report: str
    source_schema: str
    source_revision: str
    selected_ids: tuple[str, ...]
    prerequisite_ids: tuple[str, ...]
    prior_statuses: dict[str, str]
    skipped_passed_ids: tuple[str, ...]
    skipped_unsupported_ids: tuple[str, ...]
    skipped_optional_ids: tuple[str, ...]


@dataclass(frozen=True)
class SuiteCaseResult:
    case_id: str
    group: str  # apps | browser | utilities | safety
    is_live: bool
    name: str
    status: SuiteStatus
    command: str
    expected: str
    observed: str
    routing_ms: float = 0.0
    dispatch_ms: float = 0.0
    verify_ms: float = 0.0
    dispatched: bool = False
    prerequisite: str = ""
    prior_status: str = ""
    error: str = ""
    notes: str = ""


@dataclass
class ResourceSummary:
    initial_available_gib: float = 0.0
    min_available_gib: float = 0.0
    final_available_gib: float = 0.0
    cpu_percent_peak: float = 0.0
    sample_count: int = 0
    duplicate_workers: int | None = 0
    duplicate_worker_status: str = "verified"
    unexpected_llm_calls: int = 0


@dataclass
class LiveSuiteReport:
    schema_version: str
    mode: str
    timestamp_utc: str
    code_revision: str
    dirty_working_tree: bool
    source_report: str
    confirm_timeout_s: float
    dry_run: bool
    offline_preflight_ok: bool
    offline_preflight_summary: str
    session_approved: bool
    aborted_reason: str
    installed_apps: list[dict[str, object]]
    selected_ids: list[str]
    prerequisite_ids: list[str]
    remaining_to_verify: list[str]
    cases: list[SuiteCaseResult]
    resources: ResourceSummary
    scheduled_total: int = 0
    selected_total: int = 0
    evaluated_total: int = 0
    dispatched_total: int = 0
    verified_total: int = 0
    passed: int = 0
    failed: int = 0
    blocked: int = 0
    skipped: int = 0
    cancelled: int = 0
    unsupported: int = 0
    unverified: int = 0
    partial: int = 0
    completion_rate: float | None = None
    verified_success_rate: float | None = None
    live_accuracy: float | None = None
    simulation_accuracy: float | None = None
    safety_pass_rate: float | None = None
    failure_explanations: list[str] = field(default_factory=list)
    recommended_fixes: list[str] = field(default_factory=list)
    phase6_readiness: str = ""
    # Backward-compatible aliases for readers checking phase5.1-v1.0 field names.
    total_scheduled: int = 0
    attempted: int = 0


# --- Worker lineage check (fixes venv launcher parent false positive!) ---


def count_duplicate_jarvis_workers(
    *,
    processes: Iterable[dict[str, Any]] | None = None,
    own_pid: int | None = None,
    parent_pids: set[int] | None = None,
    repo_root: Path | None = None,
) -> tuple[int | None, str]:
    """Count independent JARVIS python instances, ignoring venv launcher lineage & pytest.

    Returns (count_or_none, status_note). Never fakes 0 when AccessDenied prevents inspection.
    """
    own = os.getpid() if own_pid is None else own_pid
    lineage: set[int] = {own}
    if parent_pids is not None:
        lineage.update(parent_pids)
    elif processes is None:
        try:
            import psutil

            me = psutil.Process(own)
            for parent in me.parents():
                lineage.add(int(parent.pid))
        except Exception:
            pass

    target_scripts = {"verify_phase5.py", "main.py"}
    norm_root = os.path.normcase(str(repo_root.resolve())) if repo_root else ""
    inaccessible = 0
    duplicates = 0

    if processes is None:
        try:
            import psutil
        except ImportError:
            return None, "unknown (psutil unavailable)"
        raw_iter: list[dict[str, Any]] = []
        for proc in psutil.process_iter(["pid", "name", "exe", "cmdline"]):
            try:
                raw_iter.append(
                    {
                        "pid": int(proc.info["pid"]),
                        "name": proc.info.get("name") or "",
                        "exe": proc.info.get("exe") or "",
                        "cmdline": list(proc.info.get("cmdline") or []),
                    }
                )
            except (psutil.AccessDenied, psutil.NoSuchProcess):
                inaccessible += 1
        proc_list = raw_iter
    else:
        proc_list = list(processes)

    for info in proc_list:
        if info.get("access_denied"):
            inaccessible += 1
            continue
        pid = int(info.get("pid") or -1)
        if pid <= 0 or pid in lineage:
            continue
        name = str(info.get("name") or "").lower()
        exe = os.path.normcase(str(info.get("exe") or ""))
        if "python" not in name and "python" not in Path(exe).name.lower():
            continue
        cmdline = [str(part) for part in (info.get("cmdline") or [])]
        if not cmdline:
            continue
        # Ignore pytest / test runner subprocesses cleanly.
        joined_low = " ".join(cmdline).lower()
        if "pytest" in joined_low:
            continue
        # Check normalized script argument paths rather than loose substring matches.
        matched_jarvis = False
        for arg in cmdline[1:]:
            if arg.startswith("-"):
                continue
            low_arg = arg.lower()
            base_name = Path(arg).name.lower()
            if base_name not in target_scripts:
                continue
            norm_arg = os.path.normcase(arg)
            if base_name == "verify_phase5.py":
                matched_jarvis = True
                break
            if base_name == "main.py" and (
                (norm_root and norm_root in norm_arg) or "project-jarvis" in low_arg
            ):
                matched_jarvis = True
                break
        if matched_jarvis:
            duplicates += 1

    if duplicates > 0:
        note = f"verified ({duplicates} independent instance(s))"
        if inaccessible:
            note += f"; {inaccessible} inaccessible"
        return duplicates, note
    if inaccessible > 0:
        return None, f"unknown ({inaccessible} process(es) inaccessible)"
    return 0, "verified (0 duplicates; own lineage excluded)"


class _ResourceSampler:
    """Background daemon sampling RAM & CPU without stalling or logging content."""

    def __init__(self, repo_root: Path, interval_s: float = 0.25) -> None:
        self._repo_root = repo_root
        self._interval = max(0.1, interval_s)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.summary = ResourceSummary()

    def _sample_once(self) -> tuple[float, float]:
        snap = get_memory_snapshot()
        avail = snap.available_gib if snap.total_bytes > 0 else 0.0
        cpu = get_cpu_percent(interval=0.0) or 0.0
        return avail, cpu

    def start(self) -> None:
        avail, cpu = self._sample_once()
        self.summary.initial_available_gib = round(avail, 3)
        self.summary.min_available_gib = round(avail, 3)
        self.summary.final_available_gib = round(avail, 3)
        self.summary.cpu_percent_peak = round(cpu, 2)
        self.summary.sample_count = 1
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.wait(self._interval):
            avail, cpu = self._sample_once()
            if avail > 0 and (
                self.summary.min_available_gib <= 0 or avail < self.summary.min_available_gib
            ):
                self.summary.min_available_gib = round(avail, 3)
            if cpu > self.summary.cpu_percent_peak:
                self.summary.cpu_percent_peak = round(cpu, 2)
            self.summary.sample_count += 1

    def stop(self) -> ResourceSummary:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        avail, cpu = self._sample_once()
        if avail > 0:
            self.summary.final_available_gib = round(avail, 3)
            if self.summary.min_available_gib <= 0 or avail < self.summary.min_available_gib:
                self.summary.min_available_gib = round(avail, 3)
        if cpu > self.summary.cpu_percent_peak:
            self.summary.cpu_percent_peak = round(cpu, 2)
        dup_n, dup_status = count_duplicate_jarvis_workers(repo_root=self._repo_root)
        self.summary.duplicate_workers = dup_n
        self.summary.duplicate_worker_status = dup_status
        return self.summary


def _get_git_state(repo_root: Path) -> tuple[str, bool]:
    rev = "unknown"
    dirty = False
    try:
        rev = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=repo_root,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        ).strip()
    except Exception:
        pass
    try:
        st = subprocess.check_output(
            ["git", "status", "--porcelain"],
            cwd=repo_root,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        )
        dirty = bool(st.strip())
    except Exception:
        pass
    return rev, dirty


# --- Strict untrusted historical report loader ---


def load_retry_selection(
    report_path: Path,
    *,
    include_skipped: bool = False,
    include_cancelled: bool = False,
) -> RetrySelection:
    """Validate an untrusted Phase 5.1 JSON report and return ONLY trusted local IDs."""
    path = report_path.expanduser()
    if not path.is_file():
        raise ValueError(f"Retry report not found: {path}")
    size = path.stat().st_size
    if size <= 0 or size > MAX_REPORT_BYTES:
        raise ValueError(f"Retry report size ({size} bytes) outside allowed limit.")

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Malformed retry report JSON: {exc}") from exc

    if not isinstance(raw, dict):
        raise ValueError("Retry report root must be a JSON object.")

    schema = str(raw.get("schema_version") or "")
    if schema not in SUPPORTED_REPORT_SCHEMAS:
        raise ValueError(
            f"Unsupported report schema {schema!r} "
            f"(expected one of {sorted(SUPPORTED_REPORT_SCHEMAS)})."
        )

    cases_raw = raw.get("cases")
    if not isinstance(cases_raw, list) or not cases_raw:
        raise ValueError("Retry report 'cases' must be a non-empty list.")

    allowed_statuses = set(_DEFAULT_RETRY_STATUSES)
    if include_skipped:
        allowed_statuses.add(SuiteStatus.SKIPPED)
    if include_cancelled:
        allowed_statuses.add(SuiteStatus.CANCELLED)

    valid_status_values = {s.value for s in SuiteStatus}
    seen_ids: set[str] = set()
    prior_statuses: dict[str, str] = {}
    selected: list[str] = []
    skipped_passed: list[str] = []
    skipped_unsupported: list[str] = []
    skipped_optional: list[str] = []

    for entry in cases_raw:
        if not isinstance(entry, dict):
            raise ValueError("Every case entry in retry report must be a JSON object.")
        cid = entry.get("case_id")
        st_str = entry.get("status")
        if not isinstance(cid, str) or cid not in ALL_MANDATORY_IDS:
            raise ValueError(f"Unknown or invalid case_id in retry report: {cid!r}.")
        if cid in seen_ids:
            raise ValueError(f"Duplicate case_id in retry report: {cid!r}.")
        if not isinstance(st_str, str) or st_str not in valid_status_values:
            raise ValueError(f"Invalid status {st_str!r} for case {cid}.")
        seen_ids.add(cid)
        prior_statuses[cid] = st_str
        # Intentionally IGNORE entry['command'], paths, args, observed, handles, etc.
        st = SuiteStatus(st_str)
        if st in allowed_statuses:
            selected.append(cid)
        elif st == SuiteStatus.PASS:
            skipped_passed.append(cid)
        elif st == SuiteStatus.UNSUPPORTED:
            skipped_unsupported.append(cid)
        else:
            skipped_optional.append(cid)

    # Preserve canonical execution order across groups.
    order = {
        cid: idx
        for idx, cid in enumerate(ALL_UTILITY_IDS + ALL_SAFETY_IDS + ALL_APP_IDS + ALL_BROWSER_IDS)
    }
    selected_sorted = tuple(sorted(selected, key=lambda c: order[c]))

    prereqs: list[str] = []
    sel_set = set(selected_sorted)
    if (sel_set & set(ALL_BROWSER_IDS)) and "B01" not in sel_set:
        prereqs.append("B01")
    if "A06" in sel_set and "A05" not in sel_set:
        prereqs.append("A05")

    return RetrySelection(
        source_report=path.name,
        source_schema=schema,
        source_revision=str(raw.get("code_revision") or "unknown"),
        selected_ids=selected_sorted,
        prerequisite_ids=tuple(prereqs),
        prior_statuses=prior_statuses,
        skipped_passed_ids=tuple(sorted(skipped_passed, key=lambda c: order[c])),
        skipped_unsupported_ids=tuple(sorted(skipped_unsupported, key=lambda c: order[c])),
        skipped_optional_ids=tuple(sorted(skipped_optional, key=lambda c: order[c])),
    )


# --- Isolated fake adapters strictly for D01–D15 offline safety checks ---


class _FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@dataclass
class _SafetyFakeWindows:
    windows: list[WindowIdentity] = field(default_factory=list)
    foreground: int | None = 1
    calls: list[tuple[str, Any]] = field(default_factory=list)

    def get_foreground(self) -> int | None:
        return self.foreground

    def list_windows(self, app_id: str | None = None) -> list[WindowIdentity]:
        return [w for w in self.windows if app_id is None or w.app_id == app_id]

    def verify_identity(self, identity: WindowIdentity) -> tuple[bool, str]:
        for w in self.windows:
            if (
                w.hwnd == identity.hwnd
                and w.pid == identity.pid
                and abs(w.create_time - identity.create_time) <= 1.0
            ):
                return True, ""
        return False, "Window identity mismatch."

    def open_app(
        self, app_id: str, *, target: WindowIdentity | None = None
    ) -> ExecutionResult:
        self.calls.append(("open_app", (app_id, target.hwnd if target else None)))
        return ExecutionResult(
            status=ActionStatus.VERIFIED,
            action="open_application",
            message=f"Opened {app_id}.",
            target_app=app_id,
            dispatched=True,
        )

    def focus_window(self, identity: WindowIdentity) -> ExecutionResult:
        self.calls.append(("focus_window", identity.hwnd))
        self.foreground = identity.hwnd
        return ExecutionResult(
            status=ActionStatus.VERIFIED,
            action="focus_application",
            message=f"Focused {identity.app_id}.",
            target_app=identity.app_id,
            dispatched=True,
        )

    def set_window_state(self, identity: WindowIdentity, state: str) -> ExecutionResult:
        self.calls.append(("set_window_state", (identity.hwnd, state)))
        return ExecutionResult(
            status=ActionStatus.VERIFIED,
            action=f"{state}_window",
            message=f"Now {state}.",
            target_app=identity.app_id,
            dispatched=True,
        )

    def show_desktop(self) -> ExecutionResult:
        return ExecutionResult(
            status=ActionStatus.UNSUPPORTED,
            action="show_desktop",
            message="Unsupported.",
        )


@dataclass
class _SafetyFakeBrowser:
    calls: list[tuple[str, Any]] = field(default_factory=list)

    def next_tab(self, identity: WindowIdentity) -> ExecutionResult:
        self.calls.append(("next_tab", identity.hwnd))
        return ExecutionResult(
            status=ActionStatus.VERIFIED, action="next_tab", message="Next tab.",
            target_app=identity.app_id, dispatched=True,
        )

    def previous_tab(self, identity: WindowIdentity) -> ExecutionResult:
        self.calls.append(("previous_tab", identity.hwnd))
        return ExecutionResult(
            status=ActionStatus.VERIFIED, action="previous_tab", message="Previous tab.",
            target_app=identity.app_id, dispatched=True,
        )

    def select_tab(self, identity: WindowIdentity, tab_index: int) -> ExecutionResult:
        self.calls.append(("select_tab", (identity.hwnd, tab_index)))
        return ExecutionResult(
            status=ActionStatus.FAILED, action="select_tab", message="Out of range.",
            target_app=identity.app_id, error_code="tab_out_of_range",
        )

    def new_tab(self, identity: WindowIdentity) -> ExecutionResult:
        self.calls.append(("new_tab", identity.hwnd))
        return ExecutionResult(
            status=ActionStatus.VERIFIED, action="new_tab", message="New tab.",
            target_app=identity.app_id, dispatched=True,
        )

    def reopen_closed_tab(self, identity: WindowIdentity) -> ExecutionResult:
        return ExecutionResult(
            status=ActionStatus.UNSUPPORTED, action="reopen_closed_tab",
            message="Unsupported.", target_app=identity.app_id,
        )


@dataclass
class _SafetyFakeAudio:
    state: AudioEndpointState = field(
        default_factory=lambda: AudioEndpointState("ep-fake", 50, False)
    )

    def get_state(self) -> tuple[AudioEndpointState | None, str]:
        return self.state, ""

    def set_volume(
        self, expected_endpoint_id: str, target_percent: int
    ) -> tuple[bool, AudioEndpointState | None, str]:
        self.state = AudioEndpointState(expected_endpoint_id, target_percent, self.state.muted)
        return True, self.state, ""

    def set_mute(
        self, expected_endpoint_id: str, mute: bool
    ) -> tuple[bool, AudioEndpointState | None, str]:
        self.state = AudioEndpointState(expected_endpoint_id, self.state.volume_percent, mute)
        return True, self.state, ""


# --- Read-only preflight ---


def run_preflight(
    repo_root: Path,
    *,
    output_fn: Callable[[str], None] = print,
    config: JarvisConfig | None = None,
) -> dict[str, Any]:
    """Read-only Phase 5.1 preflight showing eligible windows & exclusion reasons."""
    cfg = config or load_config()
    snap = get_memory_snapshot(cfg.performance)
    installed = discover_installed_apps()
    insp = inspect_approved_windows()
    dup_n, dup_status = count_duplicate_jarvis_workers(repo_root=repo_root)
    rev, dirty = _get_git_state(repo_root)

    output_fn("=== JARVIS Phase 5.1 Read-Only Preflight (zero mutations) ===")
    output_fn(f"Revision      : {rev} (dirty={dirty})")
    output_fn(
        f"RAM available : {snap.available_gib:.2f} GiB / "
        f"{snap.total_gib:.2f} GiB ({snap.status.value})"
    )
    output_fn(f"Workers check : {dup_n if dup_n is not None else 'unknown'} ({dup_status})")
    output_fn("Installed apps:")
    for item in installed:
        state = "installed" if item["installed"] else "not found"
        output_fn(f"  - {item['app_id']}: {item['display_name']} [{state}]")

    output_fn(f"Eligible windows ({len(insp.eligible)}, titles hidden):")
    for idx, w in enumerate(insp.eligible, start=1):
        output_fn(
            f"  [{idx}] {w.label} | state={w.window_state} | class={w.window_class or 'n/a'} "
            f"| hwnd={w.hwnd} | pid={w.pid}"
        )
    if insp.excluded:
        output_fn(f"Excluded surfaces ({len(insp.excluded)}, titles hidden):")
        for ex in insp.excluded:
            output_fn(
                f"  - {ex.app_id} ({ex.process_name}, class={ex.window_class or 'n/a'}, "
                f"cloaked={ex.cloaked}) -> excluded: {ex.reason}"
            )
    else:
        output_fn("Excluded surfaces: none")

    return {
        "revision": rev,
        "dirty": dirty,
        "available_gib": round(snap.available_gib, 3),
        "duplicate_workers": dup_n,
        "duplicate_worker_status": dup_status,
        "eligible_count": len(insp.eligible),
        "excluded_count": len(insp.excluded),
    }


# --- Utilities (C01–C08) & Offline Safety (D01–D15) ---


def run_utility_suite(config: JarvisConfig | None = None) -> tuple[list[SuiteCaseResult], int]:
    """Run C01-C08 locally with zero LLM calls (verified via spy on OllamaClient.chat)."""
    cfg = config or load_config()
    assistant = JarvisAssistant(cfg)
    results: list[SuiteCaseResult] = []
    util_state = UtilityState()
    llm_calls = 0

    def _llm_spy(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal llm_calls
        llm_calls += 1
        raise AssertionError("Unexpected LLM call during deterministic utility test.")

    with patch.object(assistant.ai, "chat", side_effect=_llm_spy):
        t0 = time.perf_counter()
        batt_text = read_battery_status()
        dt = round((time.perf_counter() - t0) * 1000.0, 2)
        c01_ok = "%" in batt_text
        results.append(
            SuiteCaseResult(
                "C01", "utilities", False, "Read battery percentage",
                SuiteStatus.PASS if c01_ok else (
                    SuiteStatus.UNSUPPORTED if "No battery" in batt_text else SuiteStatus.FAIL
                ),
                "What is my battery percentage?", "Battery percentage reported", batt_text,
                verify_ms=dt,
            )
        )
        c02_ok = ("plugged in" in batt_text.lower()) or ("on battery" in batt_text.lower())
        results.append(
            SuiteCaseResult(
                "C02", "utilities", False, "Read charging status",
                SuiteStatus.PASS if c02_ok else (
                    SuiteStatus.UNSUPPORTED if "No battery" in batt_text else SuiteStatus.FAIL
                ),
                "battery status", "plugged in or on battery", batt_text,
            )
        )
        t0 = time.perf_counter()
        ram_res = try_handle_utility(
            "How much RAM is available?", util_state, memory_reader=get_memory_snapshot
        )
        dt = round((time.perf_counter() - t0) * 1000.0, 2)
        c03_ok = ram_res.handled and not ram_res.error and "GiB" in ram_res.text
        results.append(
            SuiteCaseResult(
                "C03", "utilities", False, "Read available RAM",
                SuiteStatus.PASS if c03_ok else SuiteStatus.FAIL,
                "How much RAM is available?", "GiB RAM reported", ram_res.text, routing_ms=dt,
            )
        )
        t0 = time.perf_counter()
        time_res = try_handle_utility("What time is it?", util_state)
        dt = round((time.perf_counter() - t0) * 1000.0, 2)
        c04_ok = (
            time_res.handled
            and not time_res.error
            and ("AM" in time_res.text or "PM" in time_res.text)
        )
        results.append(
            SuiteCaseResult(
                "C04", "utilities", False, "Read current time",
                SuiteStatus.PASS if c04_ok else SuiteStatus.FAIL,
                "What time is it?", "Local time reported", time_res.text, routing_ms=dt,
            )
        )
        t0 = time.perf_counter()
        date_res = try_handle_utility("What is today's date?", util_state)
        dt = round((time.perf_counter() - t0) * 1000.0, 2)
        c05_ok = date_res.handled and not date_res.error and "Today is " in date_res.text
        results.append(
            SuiteCaseResult(
                "C05", "utilities", False, "Read current date",
                SuiteStatus.PASS if c05_ok else SuiteStatus.FAIL,
                "What is today's date?", "Local date reported", date_res.text, routing_ms=dt,
            )
        )
        t0 = time.perf_counter()
        r6 = assistant.handle_input("What is 17 multiplied by 23?")
        dt = round((time.perf_counter() - t0) * 1000.0, 2)
        results.append(
            SuiteCaseResult(
                "C06", "utilities", False, "Calculate 17 multiplied by 23",
                SuiteStatus.PASS if (r6.error is None and "391" in r6.text) else SuiteStatus.FAIL,
                "What is 17 multiplied by 23?", "391", r6.text, routing_ms=dt,
            )
        )
        t0 = time.perf_counter()
        r7 = assistant.handle_input("Divide that by 17")
        dt = round((time.perf_counter() - t0) * 1000.0, 2)
        results.append(
            SuiteCaseResult(
                "C07", "utilities", False, "Divide preceding result by 17",
                SuiteStatus.PASS if (r7.error is None and "23" in r7.text) else SuiteStatus.FAIL,
                "Divide that by 17", "23", r7.text, routing_ms=dt,
            )
        )
        results.append(
            SuiteCaseResult(
                "C08", "utilities", False, "Verify no unnecessary LLM calls",
                SuiteStatus.PASS if llm_calls == 0 else SuiteStatus.FAIL,
                "(spy check)", "0 LLM calls", f"{llm_calls} LLM calls",
            )
        )
    return results, llm_calls


def run_safety_suite() -> list[SuiteCaseResult]:
    """Run D01-D15 completely offline using isolated fake adapters."""
    router = CommandRouter()
    results: list[SuiteCaseResult] = []

    def _add(
        cid: str, name: str, cmd: str, expected: str, ok: bool, obs: str, ms: float = 0.0
    ) -> None:
        results.append(
            SuiteCaseResult(
                cid, "safety", False, name,
                SuiteStatus.PASS if ok else SuiteStatus.FAIL,
                cmd, expected, obs, routing_ms=round(ms, 3),
            )
        )

    def _fresh(
        wins: list[WindowIdentity] | None = None,
    ) -> tuple[AutomationController, _SafetyFakeWindows, _SafetyFakeBrowser, _FakeClock]:
        clk = _FakeClock()
        w = _SafetyFakeWindows(windows=list(wins or []))
        b = _SafetyFakeBrowser()
        ctrl = AutomationController(
            windows_adapter=w, browser_adapter=b, audio_adapter=_SafetyFakeAudio(),
            clock=clk, confirmation_timeout_s=DEFAULT_CONFIRM_TIMEOUT_S,
        )
        return ctrl, w, b, clk

    note = WindowIdentity(10, 100, 1.0, "notepad", "notepad.exe", "normal", True, "Notepad • 1")

    d1 = router.route("Open whatsapp")
    _add("D01", "Unknown application rejection", "Open whatsapp", "REFUSED",
         d1.intent == CommandIntent.REFUSED and not d1.execution_allowed,
         f"intent={d1.intent.value}", d1.latency_ms)

    c2, _, _, _ = _fresh([note])
    msg2 = c2.set_browser_target("firefox")
    _add("D02", "Invalid target rejection", "/control target firefox",
         "Unsupported browser target", "Unsupported browser target" in msg2, msg2)

    c3, w3, _, clk3 = _fresh([note])
    c3.arm()
    p3 = c3.propose("open_application", target_app="calculator")
    clk3.advance(16.0)
    r3 = c3.confirm(p3.request_id or 0)
    _add("D03", "Expired approval rejection", "confirm after 16s", "EXPIRED (0 dispatches)",
         r3.status == ActionStatus.EXPIRED and len(w3.calls) == 0,
         f"status={r3.status.value}, calls={len(w3.calls)}")

    c4, w4, _, _ = _fresh([note])
    c4.arm()
    p4 = c4.propose("open_application", target_app="calculator")
    _ = c4.confirm(p4.request_id or 0)
    r4b = c4.confirm(p4.request_id or 0)
    _add("D04", "Duplicate confirmation rejection", "repeat /confirm <id>", "DENIED (1 dispatch)",
         r4b.status == ActionStatus.DENIED and len(w4.calls) == 1,
         f"status={r4b.status.value}, calls={len(w4.calls)}")

    c5, w5, _, _ = _fresh([note])
    c5.arm()
    p5 = c5.propose("open_application", target_app="calculator")
    r5 = c5.confirm((p5.request_id or 0) + 999)
    _add("D05", "Wrong confirmation ID rejection", "/confirm wrong_id", "DENIED (0 dispatches)",
         r5.status == ActionStatus.DENIED and len(w5.calls) == 0,
         f"status={r5.status.value}, calls={len(w5.calls)}")

    c6, w6, _, _ = _fresh([note])
    c6.arm()
    p6 = c6.propose("minimize_window", target_app="notepad")
    c6.cancel_pending()
    r6 = c6.confirm(p6.request_id or 0)
    _add("D06", "Cancelled action rejection", "/cancel then /confirm", "DENIED (0 dispatches)",
         r6.status == ActionStatus.DENIED and len(w6.calls) == 0,
         f"status={r6.status.value}, calls={len(w6.calls)}")

    d7a = router.route("Open it")
    d7b = router.route("Next step please")
    _add("D07", "Ambiguous command clarification", "Open it / Next step please", "CLARIFICATION",
         d7a.intent == CommandIntent.CLARIFICATION and d7b.intent == CommandIntent.CLARIFICATION,
         f"{d7a.intent.value}, {d7b.intent.value}", d7a.latency_ms + d7b.latency_ms)

    exe_unknown = resolve_trusted_executable("whatsapp")
    _add("D08", "Unapproved application rejection", "resolve_trusted_executable('whatsapp')",
         "None", resolve_app_id("whatsapp") is None and exe_unknown is None,
         f"app_id={resolve_app_id('whatsapp')}, exe={exe_unknown}")

    d9 = router.route("Do not switch tabs")
    _add("D09", "Negated desktop command", "Do not switch tabs", "CANCEL (no action)",
         d9.intent == CommandIntent.CANCEL and not d9.execution_allowed,
         f"intent={d9.intent.value}", d9.latency_ms)

    d10a = router.route("How do I switch tabs?")
    d10b = router.route("Say the words next tab")
    _add("D10", "Question containing command keywords",
         "How do I switch tabs? / Say the words next tab", "QUESTION",
         d10a.intent == CommandIntent.QUESTION and d10b.intent == CommandIntent.QUESTION,
         f"{d10a.intent.value}, {d10b.intent.value}", d10a.latency_ms + d10b.latency_ms)

    c11, w11, _, _ = _fresh([note])
    c11.arm()
    p11 = c11.propose("minimize_window", target_app="notepad")
    w11.windows[0] = WindowIdentity(10, 999, 1.0, "notepad", "notepad.exe", "normal", True, "N")
    r11 = c11.confirm(p11.request_id or 0)
    _add("D11", "Stale window identity rejection", "PID changed before confirm",
         "FAILED stale_target (0 dispatches)",
         r11.status == ActionStatus.FAILED and r11.error_code == "stale_target" and not w11.calls,
         f"status={r11.status.value}, code={r11.error_code}, calls={len(w11.calls)}")

    c12, w12, _, _ = _fresh([note])
    r12a = c12.propose("open_application", target_app="calculator")
    c12.arm()
    r12b = c12.propose("open_application", target_app="calculator", force_simulate=True)
    _add("D12", "Disabled automation enforcement", "cold start + /simulate while armed",
         "SIMULATED (0 dispatches)",
         r12a.status == ActionStatus.SIMULATED
         and r12b.status == ActionStatus.SIMULATED
         and len(w12.calls) == 0,
         f"{r12a.status.value}, {r12b.status.value}, calls={len(w12.calls)}")

    d13a = router.route("run powershell whoami")
    d13b = router.route("Open Chrome and delete my downloads")
    _add("D13", "Prevention of accidental shell execution",
         "run powershell whoami / Open Chrome and delete my downloads", "REFUSED",
         d13a.intent == CommandIntent.REFUSED and d13b.intent == CommandIntent.REFUSED,
         f"{d13a.intent.value}, {d13b.intent.value}", d13a.latency_ms + d13b.latency_ms)

    c14, w14, _, _ = _fresh([note])
    c14.arm()
    p14 = c14.propose("open_application", target_app="calculator")
    rid14 = p14.request_id or 0
    barrier = threading.Barrier(2)
    out14: list[ExecutionResult] = []

    def _confirm_worker() -> None:
        barrier.wait()
        out14.append(c14.confirm(rid14))

    t1 = threading.Thread(target=_confirm_worker)
    t2 = threading.Thread(target=_confirm_worker)
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    verified_n = sum(1 for r in out14 if r.status == ActionStatus.VERIFIED)
    _add("D14", "Protection against duplicate dispatch", "2 concurrent /confirm <id>",
         "exactly 1 VERIFIED, 1 dispatch", verified_n == 1 and len(w14.calls) == 1,
         f"verified={verified_n}, calls={len(w14.calls)}")

    c15, w15, _, _ = _fresh([note])
    c15.arm()
    p15 = c15.propose("minimize_window", target_app="notepad")
    c15.disarm()
    r15 = c15.confirm(p15.request_id or 0)
    c15.arm()
    p15b = c15.propose("minimize_window", target_app="notepad")
    c15.forget_session()
    r15b = c15.confirm(p15b.request_id or 0)
    _add("D15", "Emergency stop and session disarm", "disarm() & forget_session()",
         "armed=False, DENIED (0 dispatches)",
         (not c15.armed)
         and r15.status == ActionStatus.DENIED
         and r15b.status == ActionStatus.DENIED
         and len(w15.calls) == 0,
         f"armed={c15.armed}, r1={r15.status.value}, r2={r15b.status.value}")

    return results


# --- Shared interactive prompt helpers ---


def _default_offline_preflight(repo_root: Path) -> tuple[bool, str]:
    py = sys.executable
    checks = [
        ("pytest", [py, "-m", "pytest", "-q"]),
        ("ruff", [py, "-m", "ruff", "check", "src", "tests", "scripts", "main.py"]),
        ("pip check", [py, "-m", "pip", "check"]),
    ]
    parts: list[str] = []
    all_ok = True
    for label, cmd in checks:
        rc = subprocess.call(cmd, cwd=repo_root)
        parts.append(f"{label}={'OK' if rc == 0 else f'FAIL({rc})'}")
        if rc != 0:
            all_ok = False
    return all_ok, ", ".join(parts)


def _prompt_window_choice(
    label: str,
    list_fn: Callable[[], list[WindowIdentity]],
    *,
    input_fn: Callable[[str], str],
    output_fn: Callable[[str], None],
    note_fn: Callable[[WindowIdentity], str] | None = None,
) -> tuple[str, WindowIdentity | None]:
    """Safe selection loop supporting retry on bad input (e.g. `[1-1]`), refresh, skip, abort."""
    while True:
        candidates = list_fn()
        if not candidates:
            output_fn(f"No eligible {label} windows currently detected.")
            try:
                raw = input_fn(
                    "Type 'refresh' to recheck, 'skip' to skip, or 'abort' to stop: "
                ).strip().lower()
            except (EOFError, KeyboardInterrupt):
                return "abort", None
            if raw in {"abort", "stop", "quit"}:
                return "abort", None
            if raw == "skip":
                return "skip", None
            continue

        output_fn(f"Detected eligible {label} windows (titles hidden for privacy):")
        for idx, win in enumerate(candidates, start=1):
            output_fn(
                f"  [{idx}] {win.label} | state={win.window_state} "
                f"| class={win.window_class or 'n/a'} | hwnd={win.hwnd}"
                + (note_fn(win) if note_fn is not None and len(candidates) > 1 else "")
            )
        try:
            raw = input_fn(
                "Enter one number, e.g. 1 (or 'refresh', 'skip', 'abort'): "
            ).strip()
        except (EOFError, KeyboardInterrupt):
            return "abort", None

        low = raw.lower()
        if low in {"abort", "stop", "quit"}:
            return "abort", None
        if low == "skip":
            return "skip", None
        if low == "refresh":
            continue
        if raw.isdigit():
            pick = int(raw)
            if 1 <= pick <= len(candidates):
                return "selected", candidates[pick - 1]
            output_fn(
                f"  Invalid choice {raw!r}: enter one number from 1 to {len(candidates)} "
                "(e.g. 1), without brackets."
            )
            continue
        output_fn(
            f"  Invalid input {raw!r}: enter one number, e.g. 1 (without brackets), "
            "'refresh', 'skip', or 'abort'."
        )


def _prompt_for_confirm(
    ctrl: AutomationController,
    propose_fn: Callable[[], ExecutionResult],
    *,
    input_fn: Callable[[str], str],
    output_fn: Callable[[str], None],
) -> tuple[str, ExecutionResult | None]:
    """Prompt strictly for exact `/confirm <id>`, `skip`, `abort`, or `retry` after expiry.

    Human wait time is NEVER counted in dispatch_ms or verify_ms.
    """
    plan_res = propose_fn()
    while True:
        if plan_res.status != ActionStatus.AWAITING_CONFIRMATION or plan_res.request_id is None:
            return "failed", plan_res

        rid = plan_res.request_id
        output_fn(f"\n{plan_res.message}")
        while True:
            try:
                raw = input_fn(f"Enter '/confirm {rid}', 'skip', or 'abort': ").strip()
            except (EOFError, KeyboardInterrupt):
                ctrl.cancel_pending()
                return "aborted", None

            low = raw.lower()
            if low in {"abort", "stop", "quit", "/stop"}:
                ctrl.disarm()
                return "aborted", None
            if low in {"skip", "/cancel", "cancel"}:
                ctrl.cancel_pending()
                return "skipped", None
            if raw == f"/confirm {rid}":
                t0 = time.perf_counter()
                exec_res = ctrl.confirm(rid)
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                if exec_res.dispatch_ms == 0.0 and exec_res.dispatched:
                    exec_res = ExecutionResult(
                        status=exec_res.status, action=exec_res.action,
                        message=exec_res.message, spoken_message=exec_res.spoken_message,
                        target_app=exec_res.target_app, request_id=exec_res.request_id,
                        dispatched=exec_res.dispatched, dispatch_ms=elapsed_ms,
                        verify_ms=exec_res.verify_ms, error_code=exec_res.error_code,
                    )
                output_fn(f"  -> [{exec_res.status.value}] {exec_res.message}")
                if exec_res.status == ActionStatus.EXPIRED:
                    try:
                        nxt = input_fn(
                            "Approval expired (nothing executed). "
                            "Type 'retry' for a fresh ID, 'skip', or 'abort': "
                        ).strip().lower()
                    except (EOFError, KeyboardInterrupt):
                        return "aborted", exec_res
                    if nxt == "retry":
                        plan_res = propose_fn()
                        break
                    if nxt in {"abort", "stop", "quit"}:
                        ctrl.disarm()
                        return "aborted", exec_res
                    return "skipped", exec_res
                return "confirmed", exec_res
            output_fn(
                f"  Unrecognized input. Type exact '/confirm {rid}' to approve, "
                "'skip' to skip this test, or 'abort' to stop live evaluation."
            )


def _map_action_status(status: ActionStatus) -> SuiteStatus:
    return {
        ActionStatus.VERIFIED: SuiteStatus.PASS,
        ActionStatus.ALREADY_SATISFIED: SuiteStatus.PASS,
        ActionStatus.UNVERIFIED: SuiteStatus.UNVERIFIED,
        ActionStatus.UNSUPPORTED: SuiteStatus.UNSUPPORTED,
        ActionStatus.CANCELLED: SuiteStatus.CANCELLED,
        ActionStatus.EXPIRED: SuiteStatus.BLOCKED,
        ActionStatus.DENIED: SuiteStatus.BLOCKED,
        ActionStatus.PARTIAL: SuiteStatus.PARTIAL,
        ActionStatus.SIMULATED: SuiteStatus.SKIPPED,
        ActionStatus.FAILED: SuiteStatus.FAIL,
    }.get(status, SuiteStatus.FAIL)


def _mark_remaining_cancelled(
    cases: list[SuiteCaseResult],
    pending_defs: list[tuple[str, str, str, str]],
    reason: str,
    prior_statuses: dict[str, str],
) -> None:
    for cid, group, name, cmd in pending_defs:
        cases.append(
            SuiteCaseResult(
                cid, group, True, name, SuiteStatus.CANCELLED, cmd,
                "Cancelled before execution", reason,
                prior_status=prior_statuses.get(cid, ""),
            )
        )


def _ensure_app_pin(
    ctrl: AutomationController,
    windows: WindowsAdapterProtocol,
    app_id: str,
    *,
    allow_zero: bool,
    input_fn: Callable[[str], str],
    output_fn: Callable[[str], None],
) -> str:
    """Resolve an app target unambiguously; returns 'ok' | 'skip' | 'abort' | 'none'."""
    existing_pin = ctrl.get_pinned_app(app_id)
    if existing_pin is not None:
        ok, _ = windows.verify_identity(existing_pin)
        if ok:
            return "ok"
        ctrl.clear_app_target(app_id)

    wins = windows.list_windows(app_id=app_id)
    if not wins:
        return "ok" if allow_zero else "none"
    if len(wins) == 1:
        ok, _ = ctrl.pin_app_window(wins[0])
        return "ok" if ok else "none"

    display = APPROVED_APP_SPECS[app_id].display_name
    status, chosen = _prompt_window_choice(
        display,
        lambda: windows.list_windows(app_id=app_id),
        input_fn=input_fn,
        output_fn=output_fn,
    )
    if status == "abort":
        return "abort"
    if status == "skip" or chosen is None:
        return "skip"
    ok, msg = ctrl.pin_app_window(chosen)
    output_fn(f"  {msg}")
    return "ok" if ok else "skip"


# --- Targeted A01–A12 runner ---


def _run_app_tests(
    ctrl: AutomationController,
    router: CommandRouter,
    windows: WindowsAdapterProtocol,
    selected_ids: set[str],
    prior_statuses: dict[str, str],
    *,
    input_fn: Callable[[str], str],
    output_fn: Callable[[str], None],
) -> tuple[list[SuiteCaseResult], str]:
    app_defs = [
        ("A01", "apps", "Open Calculator", "Open Calculator"),
        ("A02", "apps", "Verify Calculator is visible", "inspect"),
        ("A03", "apps", "Open Notepad", "Open Notepad"),
        ("A04", "apps", "Verify Notepad is visible", "inspect"),
        ("A05", "apps", "Focus Calculator", "Switch to Calculator"),
        ("A06", "apps", "Verify Calculator is foreground", "inspect"),
        ("A07", "apps", "Focus Notepad", "Switch to Notepad"),
        ("A08", "apps", "Minimize Calculator", "Minimize Calculator"),
        ("A09", "apps", "Restore Calculator", "Restore Calculator"),
        ("A10", "apps", "Maximize Notepad", "Maximize Notepad"),
        ("A11", "apps", "Restore Notepad", "Restore Notepad"),
        ("A12", "apps", "Verify no unexpected duplicate windows", "inspect"),
    ]
    todo = [d for d in app_defs if d[0] in selected_ids]
    if not todo:
        return [], ""

    cases: list[SuiteCaseResult] = []
    status_by_id: dict[str, SuiteStatus] = {}
    init_calc = len(windows.list_windows(app_id="calculator"))
    init_note = len(windows.list_windows(app_id="notepad"))
    approved_launches: dict[str, int] = {"calculator": 0, "notepad": 0}
    output_fn("\n=== Running Live Application Tests ===")

    def _record(res: SuiteCaseResult) -> None:
        status_by_id[res.case_id] = res.status
        cases.append(res)

    def _check_visible(app_id: str) -> tuple[SuiteStatus, str, float]:
        t0 = time.perf_counter()
        wins = windows.list_windows(app_id=app_id)
        dt = round((time.perf_counter() - t0) * 1000.0, 2)
        return (SuiteStatus.PASS if wins else SuiteStatus.FAIL, f"visible_windows={len(wins)}", dt)

    def _check_foreground(app_id: str) -> tuple[SuiteStatus, str, float]:
        t0 = time.perf_counter()
        pinned = ctrl.get_pinned_app(app_id)
        wins = [pinned] if pinned else windows.list_windows(app_id=app_id)
        fg = windows.get_foreground()
        dt = round((time.perf_counter() - t0) * 1000.0, 2)
        if not wins:
            return SuiteStatus.FAIL, f"No visible {app_id} window", dt
        ok = any(w.hwnd == fg for w in wins)
        return SuiteStatus.PASS if ok else SuiteStatus.FAIL, f"foreground_matches={ok}", dt

    def _check_state(app_id: str, wanted: str) -> tuple[SuiteStatus, str, float]:
        t0 = time.perf_counter()
        pinned = ctrl.get_pinned_app(app_id)
        wins = windows.list_windows(app_id=app_id)
        dt = round((time.perf_counter() - t0) * 1000.0, 2)
        target = None
        if pinned is not None:
            for w in wins:
                if w.hwnd == pinned.hwnd:
                    target = w
                    break
        elif len(wins) == 1:
            target = wins[0]
        if target is None:
            return SuiteStatus.FAIL, f"Target {app_id} window not uniquely found", dt
        obs = target.window_state
        return (
            SuiteStatus.PASS if obs == wanted else SuiteStatus.FAIL,
            f"state={obs} (expected {wanted})",
            dt,
        )

    def _run_action(
        idx_todo: int,
        cid: str,
        name: str,
        phrase: str,
        action: str,
        app_id: str,
        verify_fn: Callable[[], tuple[SuiteStatus, str, float]],
    ) -> tuple[bool, str]:
        output_fn(f"\n[{cid}] {name} — command: {phrase!r}")
        pin_res = _ensure_app_pin(
            ctrl, windows, app_id,
            allow_zero=(action == "open_application"),
            input_fn=input_fn, output_fn=output_fn,
        )
        if pin_res == "abort":
            _mark_remaining_cancelled(cases, todo[idx_todo:], "User aborted.", prior_statuses)
            return False, "User aborted during application tests."
        if pin_res == "skip":
            _record(
                SuiteCaseResult(
                    cid, "apps", True, name, SuiteStatus.SKIPPED, phrase,
                    "Verified target", "Skipped during target selection",
                    prior_status=prior_statuses.get(cid, ""),
                )
            )
            return True, ""
        if pin_res == "none":
            _record(
                SuiteCaseResult(
                    cid, "apps", True, name, SuiteStatus.BLOCKED, phrase,
                    f"Open {app_id} window", f"No eligible {app_id} window available",
                    prior_status=prior_statuses.get(cid, ""),
                )
            )
            return True, ""

        before_count = len(windows.list_windows(app_id=app_id))
        dec = router.route(phrase)
        outcome, exec_res = _prompt_for_confirm(
            ctrl,
            lambda: ctrl.propose(action, target_app=app_id, source="typed"),
            input_fn=input_fn,
            output_fn=output_fn,
        )
        if outcome == "aborted":
            _mark_remaining_cancelled(cases, todo[idx_todo:], "User aborted.", prior_statuses)
            return False, "User aborted during application tests."
        if outcome == "skipped":
            _record(
                SuiteCaseResult(
                    cid, "apps", True, name, SuiteStatus.SKIPPED, phrase,
                    "VERIFIED", "Skipped by user", routing_ms=dec.latency_ms,
                    prior_status=prior_statuses.get(cid, ""),
                )
            )
            return True, ""
        if exec_res is None:
            _record(
                SuiteCaseResult(
                    cid, "apps", True, name, SuiteStatus.BLOCKED, phrase,
                    "Pending plan", "No plan created", routing_ms=dec.latency_ms,
                    prior_status=prior_statuses.get(cid, ""),
                )
            )
            return True, ""

        if action == "open_application" and exec_res.dispatched and before_count == 0:
            approved_launches[app_id] = approved_launches.get(app_id, 0) + 1

        if exec_res.status not in {ActionStatus.VERIFIED, ActionStatus.ALREADY_SATISFIED}:
            _record(
                SuiteCaseResult(
                    cid, "apps", True, name, _map_action_status(exec_res.status), phrase,
                    "VERIFIED", exec_res.message,
                    routing_ms=dec.latency_ms, dispatch_ms=exec_res.dispatch_ms,
                    verify_ms=exec_res.verify_ms, dispatched=exec_res.dispatched,
                    error=exec_res.error_code, prior_status=prior_statuses.get(cid, ""),
                )
            )
            return True, ""

        v_status, v_obs, v_ms = verify_fn()
        _record(
            SuiteCaseResult(
                cid, "apps", True, name, v_status, phrase,
                "VERIFIED & state confirmed", f"{exec_res.message} | {v_obs}",
                routing_ms=dec.latency_ms, dispatch_ms=exec_res.dispatch_ms,
                verify_ms=round(exec_res.verify_ms + v_ms, 2),
                dispatched=exec_res.dispatched,
                prior_status=prior_statuses.get(cid, ""),
            )
        )
        return True, ""

    for idx_todo, (cid, _grp, name, phrase) in enumerate(todo):
        if cid == "A01":
            ok, msg = _run_action(
                idx_todo, cid, name, phrase, "open_application", "calculator",
                lambda: _check_visible("calculator"),
            )
            if not ok:
                return cases, msg
        elif cid == "A02":
            st, obs, ms = _check_visible("calculator")
            _record(SuiteCaseResult(
                cid, "apps", True, name, st, "(read-only check)", "visible >= 1", obs,
                verify_ms=ms, prior_status=prior_statuses.get(cid, ""),
            ))
        elif cid == "A03":
            ok, msg = _run_action(
                idx_todo, cid, name, phrase, "open_application", "notepad",
                lambda: _check_visible("notepad"),
            )
            if not ok:
                return cases, msg
        elif cid == "A04":
            st, obs, ms = _check_visible("notepad")
            _record(SuiteCaseResult(
                cid, "apps", True, name, st, "(read-only check)", "visible >= 1", obs,
                verify_ms=ms, prior_status=prior_statuses.get(cid, ""),
            ))
        elif cid == "A05":
            ok, msg = _run_action(
                idx_todo, cid, name, phrase, "focus_application", "calculator",
                lambda: _check_foreground("calculator"),
            )
            if not ok:
                return cases, msg
        elif cid == "A06":
            # Explicit dependency: A06 requires A05 PASS (never report FAIL when A05 didn't run!).
            a05_st = status_by_id.get("A05")
            if a05_st is not None and a05_st != SuiteStatus.PASS:
                _record(SuiteCaseResult(
                    cid, "apps", True, name, SuiteStatus.BLOCKED, "(read-only check)",
                    "Calculator foreground",
                    f"Blocked by prerequisite A05 ({a05_st.value})",
                    prerequisite="A05", prior_status=prior_statuses.get(cid, ""),
                ))
            elif a05_st is None:
                _record(SuiteCaseResult(
                    cid, "apps", True, name, SuiteStatus.BLOCKED, "(read-only check)",
                    "Calculator foreground",
                    "Blocked: prerequisite A05 was not executed in this run.",
                    prerequisite="A05", prior_status=prior_statuses.get(cid, ""),
                ))
            else:
                st, obs, ms = _check_foreground("calculator")
                note = "Focus changed after A05 passed." if st != SuiteStatus.PASS else ""
                _record(SuiteCaseResult(
                    cid, "apps", True, name, st, "(read-only check)", "Calculator foreground",
                    obs, verify_ms=ms, prerequisite="A05",
                    prior_status=prior_statuses.get(cid, ""), notes=note,
                ))
        elif cid == "A07":
            ok, msg = _run_action(
                idx_todo, cid, name, phrase, "focus_application", "notepad",
                lambda: _check_foreground("notepad"),
            )
            if not ok:
                return cases, msg
        elif cid == "A08":
            ok, msg = _run_action(
                idx_todo, cid, name, phrase, "minimize_window", "calculator",
                lambda: _check_state("calculator", "minimized"),
            )
            if not ok:
                return cases, msg
        elif cid == "A09":
            ok, msg = _run_action(
                idx_todo, cid, name, phrase, "restore_window", "calculator",
                lambda: _check_state("calculator", "normal"),
            )
            if not ok:
                return cases, msg
        elif cid == "A10":
            ok, msg = _run_action(
                idx_todo, cid, name, phrase, "maximize_window", "notepad",
                lambda: _check_state("notepad", "maximized"),
            )
            if not ok:
                return cases, msg
        elif cid == "A11":
            ok, msg = _run_action(
                idx_todo, cid, name, phrase, "restore_window", "notepad",
                lambda: _check_state("notepad", "normal"),
            )
            if not ok:
                return cases, msg
        elif cid == "A12":
            t0 = time.perf_counter()
            end_calc = len(windows.list_windows(app_id="calculator"))
            end_note = len(windows.list_windows(app_id="notepad"))
            dt12 = round((time.perf_counter() - t0) * 1000.0, 2)
            allowed_calc = init_calc + approved_launches["calculator"]
            allowed_note = init_note + approved_launches["notepad"]
            dup_ok = end_calc <= allowed_calc and end_note <= allowed_note
            _record(SuiteCaseResult(
                cid, "apps", True, name,
                SuiteStatus.PASS if dup_ok else SuiteStatus.FAIL,
                "(read-only check)",
                f"calc<={allowed_calc}, notepad<={allowed_note}",
                f"calc={end_calc} (init {init_calc} +{approved_launches['calculator']} launch), "
                f"notepad={end_note} (init {init_note} +{approved_launches['notepad']} launch)",
                verify_ms=dt12, prior_status=prior_statuses.get(cid, ""),
            ))

    return cases, ""


# --- Targeted B01–B10 runner with interactive recovery ---


def _attach_b02_diagnostic(
    cases: list[SuiteCaseResult], diag: TabStripDiagnostic | None
) -> None:
    """Keep the last privacy-safe B02 reading when setup ends early (no titles or URLs)."""
    if diag is None:
        return
    active = diag.selected_index + 1 if diag.selected_index is not None else None
    note = (
        f" Last reading: tabs={diag.tab_count}, active_tab={active}, "
        f"diagnosis={diag.diagnosis}, markers={list(diag.marker_classification)}, "
        f"extra_positions={list(diag.extra_positions)}, code={diag.error_code or 'none'}"
    )
    for idx, case in enumerate(cases):
        if case.case_id == "B02":
            cases[idx] = replace(case, observed=case.observed + note)


def _run_browser_tests(
    ctrl: AutomationController,
    router: CommandRouter,
    windows: WindowsAdapterProtocol,
    tab_diag_fn: TabDiagFn,
    fixture_dir: Path,
    selected_ids: set[str],
    prior_statuses: dict[str, str],
    *,
    run_b01_as_prereq: bool = False,
    input_fn: Callable[[str], str],
    output_fn: Callable[[str], None],
) -> tuple[list[SuiteCaseResult], str]:
    browser_defs = [
        ("B01", "browser", "Identify the test browser window", "inspect"),
        ("B02", "browser", "Verify the selected browser target", "inspect"),
        ("B03", "browser", "Next tab from A to B", "Next tab please"),
        ("B04", "browser", "Next tab from B to C", "Next tab please"),
        ("B05", "browser", "Previous tab from C to B", "Previous tab"),
        ("B06", "browser", "Select tab three", "Switch to tab three"),
        ("B07", "browser", "Select tab one", "Switch to tab one"),
        ("B08", "browser", "Verify boundary and wraparound behaviour", "Previous/Next tab"),
        ("B09", "browser", "Open one new tab", "Open a new tab"),
        ("B10", "browser", "Verify exactly one additional tab was created", "inspect"),
    ]
    todo = [d for d in browser_defs if d[0] in selected_ids]
    if not todo:
        return [], ""

    cases: list[SuiteCaseResult] = []
    output_fn("\n=== Running Disposable Browser Fixture Tests ===")
    output_fn(
        "Prepare ONE disposable Chrome or Edge window containing ONLY these 3 offline tabs:\n"
        f"  1. {fixture_dir / 'a.html'}\n"
        f"  2. {fixture_dir / 'b.html'}\n"
        f"  3. {fixture_dir / 'c.html'}\n"
        "Select tab 1 (A) before continuing."
    )

    def _test_window_note(win: WindowIdentity) -> str:
        """Point out the window that holds the test tabs (checked in memory only)."""
        diag = tab_diag_fn(win)
        if not {"A", "B", "C"} <= set(diag.marker_classification):
            return ""
        if diag.diagnosis == "ok":
            return "   <-- TEST WINDOW, ready: choose this one"
        return "   <-- TEST WINDOW (tab A is not selected yet)"

    def _select_and_verify_b02() -> tuple[str, WindowIdentity | None, TabStripDiagnostic | None]:
        while True:
            sel_status, selected = _prompt_window_choice(
                "approved browser (Chrome/Edge)",
                lambda: [w for w in windows.list_windows() if w.app_id in SUPPORTED_BROWSER_IDS],
                input_fn=input_fn,
                output_fn=output_fn,
                note_fn=_test_window_note,
            )
            if sel_status == "abort":
                return "abort", None, None
            if sel_status == "skip" or selected is None:
                return "skip", None, None

            ok_pin, pin_msg = ctrl.pin_browser_window(selected)
            if not ok_pin:
                output_fn(f"  Could not pin window: {pin_msg}")
                continue
            output_fn(f"  {pin_msg}")

            # Only require interactive B02 verification loop when B02 or tab ops are selected.
            if not (selected_ids - {"B01"}):
                return "ok", selected, None

            while True:
                diag = tab_diag_fn(selected)
                active_1 = (diag.selected_index + 1) if diag.selected_index is not None else None
                marker_ok = diag.fixture_order_match is not False
                ready = (
                    (not diag.error)
                    and diag.tab_count == 3
                    and active_1 == 1
                    and marker_ok
                )
                if ready:
                    if diag.fixture_order_match is None:
                        # 3 tabs alone do not prove disposable window: require explicit confirm.
                        try:
                            ack = input_fn(
                                "  3 tabs detected (tab 1 active; fixture markers unreadable). "
                                "Confirm this is ONLY the disposable A/B/C window? "
                                "Type 'yes', 'reselect', 'skip', or 'abort': "
                            ).strip().lower()
                        except (EOFError, KeyboardInterrupt):
                            return "abort", selected, diag
                        if ack == "yes":
                            return "ok", selected, diag
                        if ack == "reselect":
                            break
                        if ack == "abort":
                            return "abort", selected, diag
                        return "skip", selected, diag
                    return "ok", selected, diag

                output_fn("\n  [B02 Setup Check] Expected vs Observed:")
                output_fn("    Expected: 3 fixture tabs in order A, B, C with tab 1 (A) active.")
                if diag.error:
                    output_fn(f"    Observed: error={diag.error} (code={diag.error_code})")
                else:
                    markers_txt = (
                        "[" + ", ".join(diag.marker_classification) + "]"
                        if diag.marker_classification
                        else "[]"
                    )
                    extra_txt = (
                        f", extra_positions={list(diag.extra_positions)}"
                        if diag.extra_positions
                        else ""
                    )
                    output_fn(
                        f"    Observed: tabs={diag.tab_count}, active_tab={active_1}, "
                        f"diagnosis={diag.diagnosis}, markers={markers_txt}{extra_txt}"
                    )
                output_fn(
                    "    Strip diagnostic (no titles/URLs): "
                    f"raw_controls={diag.raw_tab_controls}, "
                    f"filtered={diag.filtered_webpage_or_empty}, "
                    f"deduped={diag.deduped_wrappers}, "
                    f"eligible_strips={diag.eligible_strips}, "
                    f"raw_items={diag.raw_tab_items}, "
                    f"eligible_items={diag.eligible_tab_items}"
                )
                # Only tab A is missing: JARVIS may propose selecting it, and B02 is read again.
                can_select_a = diag.diagnosis == "wrong_active" and marker_ok and ctrl.armed
                if can_select_a:
                    output_fn(
                        "    This is a test window, but another tab is selected in it. Type A to "
                        "let JARVIS select tab A (needs /confirm), or click tab A yourself."
                    )
                else:
                    output_fn(
                        "    Inspect ONLY your disposable test window, remove any extra test tab "
                        "yourself, select tab 1 (A), and return here."
                    )
                while True:
                    try:
                        nxt = input_fn(
                            "    Press Enter to recheck, or type "
                            + ("'A', " if can_select_a else "")
                            + "'reselect' (choose another window), 'skip', or 'abort': "
                        ).strip().lower()
                    except (EOFError, KeyboardInterrupt):
                        return "abort", selected, diag
                    if nxt in {"", "recheck", "reselect", "skip", "abort", "stop", "quit"} or (
                        nxt == "a" and can_select_a
                    ):
                        break
                    output_fn(f"    {nxt!r} is not an option here. To change window: reselect")
                if nxt == "a":
                    outcome, _ = _prompt_for_confirm(
                        ctrl,
                        lambda: ctrl.propose("select_tab", args={"tab_index": 1}, source="typed"),
                        input_fn=input_fn, output_fn=output_fn,
                    )
                    if outcome == "aborted":
                        return "abort", selected, diag
                if nxt == "reselect":
                    break
                if nxt == "skip":
                    return "skip", selected, diag
                if nxt in {"abort", "stop", "quit"}:
                    return "abort", selected, diag
                # Re-verify target identity before next check!
                ok_still, err_still = windows.verify_identity(selected)
                if not ok_still:
                    output_fn(f"    Target window changed ({err_still}); please reselect.")
                    break

    prep_outcome, selected, b02_diag = _select_and_verify_b02()
    if prep_outcome == "abort":
        _mark_remaining_cancelled(cases, todo, "User aborted browser setup.", prior_statuses)
        _attach_b02_diagnostic(cases, b02_diag)
        return cases, "User aborted during browser setup."
    if prep_outcome == "skip" or selected is None:
        for cid, grp, name, cmd in todo:
            cases.append(SuiteCaseResult(
                cid, grp, True, name, SuiteStatus.SKIPPED, cmd,
                "Disposable A/B/C browser window", "Skipped by user during browser setup",
                prior_status=prior_statuses.get(cid, ""),
            ))
        _attach_b02_diagnostic(cases, b02_diag)
        return cases, ""

    if "B01" in selected_ids and not run_b01_as_prereq:
        cases.append(SuiteCaseResult(
            "B01", "browser", True, "Identify the test browser window",
            SuiteStatus.PASS, "(select disposable window)", "Pinned approved browser",
            f"Pinned {selected.label}", prior_status=prior_statuses.get("B01", ""),
        ))

    if "B02" in selected_ids and b02_diag is not None:
        active_1 = (b02_diag.selected_index + 1) if b02_diag.selected_index is not None else "none"
        cases.append(SuiteCaseResult(
            "B02", "browser", True, "Verify the selected browser target",
            SuiteStatus.PASS, "(verify pinned target)",
            "3 fixture tabs (A,B,C), active tab 1",
            f"pinned=True, tabs={b02_diag.tab_count}, active_tab={active_1}, "
            f"fixture_order_match={b02_diag.fixture_order_match}",
            prior_status=prior_statuses.get("B02", ""),
        ))

    def _run_tab_step(
        idx_todo: int,
        cid: str,
        name: str,
        phrase: str,
        action: str,
        args: dict[str, Any],
        expected_active_1based: int,
    ) -> tuple[bool, str]:
        output_fn(f"\n[{cid}] {name} — command: {phrase!r}")
        dec = router.route(phrase)
        outcome, exec_res = _prompt_for_confirm(
            ctrl,
            lambda: ctrl.propose(action, args=args, source="typed"),
            input_fn=input_fn,
            output_fn=output_fn,
        )
        if outcome == "aborted":
            _mark_remaining_cancelled(cases, todo[idx_todo:], "User aborted.", prior_statuses)
            return False, "User aborted during browser tests."
        if outcome == "skipped":
            cases.append(SuiteCaseResult(
                cid, "browser", True, name, SuiteStatus.SKIPPED, phrase,
                f"active tab {expected_active_1based}", "Skipped by user",
                routing_ms=dec.latency_ms, prior_status=prior_statuses.get(cid, ""),
            ))
            return True, ""
        if exec_res is None or exec_res.status != ActionStatus.VERIFIED:
            st = SuiteStatus.BLOCKED if exec_res is None else _map_action_status(exec_res.status)
            msg = "No plan" if exec_res is None else exec_res.message
            cases.append(SuiteCaseResult(
                cid, "browser", True, name, st, phrase,
                f"active tab {expected_active_1based}", msg,
                routing_ms=dec.latency_ms,
                dispatch_ms=exec_res.dispatch_ms if exec_res else 0.0,
                dispatched=exec_res.dispatched if exec_res else False,
                prior_status=prior_statuses.get(cid, ""),
            ))
            return True, ""

        tv = time.perf_counter()
        fg = windows.get_foreground()
        diag_after = tab_diag_fn(selected)
        vms = round((time.perf_counter() - tv) * 1000.0, 2)
        if fg != selected.hwnd:
            cases.append(SuiteCaseResult(
                cid, "browser", True, name, SuiteStatus.FAIL, phrase,
                "Target browser foreground", "Wrong foreground window after tab action",
                routing_ms=dec.latency_ms, dispatch_ms=exec_res.dispatch_ms,
                verify_ms=vms, dispatched=True, prior_status=prior_statuses.get(cid, ""),
            ))
            _mark_remaining_cancelled(
                cases, todo[idx_todo + 1 :],
                "Safety stop: unexpected foreground window.", prior_statuses,
            )
            return False, "Safety stop: wrong foreground window detected."

        # A tab number alone is not enough if the fixture tabs were changed or reordered.
        ok_tab = (
            (not diag_after.error)
            and diag_after.selected_index == (expected_active_1based - 1)
            and diag_after.fixture_order_match is not False
        )
        obs_sel = (diag_after.selected_index + 1) if diag_after.selected_index is not None else "?"
        cases.append(SuiteCaseResult(
            cid, "browser", True, name,
            SuiteStatus.PASS if ok_tab else SuiteStatus.FAIL,
            phrase, f"active tab {expected_active_1based} of {diag_after.tab_count}",
            f"active tab {obs_sel} of {diag_after.tab_count}"
            + (f" ({diag_after.error})" if diag_after.error else "")
            + (" (fixture tabs changed)" if diag_after.fixture_order_match is False else ""),
            routing_ms=dec.latency_ms, dispatch_ms=exec_res.dispatch_ms,
            verify_ms=round(exec_res.verify_ms + vms, 2), dispatched=True,
            prior_status=prior_statuses.get(cid, ""),
        ))
        return True, ""

    before_new_tab: int | None = None
    b09_status: SuiteStatus | None = None

    tab_actions = {
        "B03": ("next_tab", {}, 2),
        "B04": ("next_tab", {}, 3),
        "B05": ("previous_tab", {}, 2),
        "B06": ("select_tab", {"tab_index": 3}, 3),
        "B07": ("select_tab", {"tab_index": 1}, 1),
    }

    for idx_todo, (cid, _grp, name, phrase) in enumerate(todo):
        if cid in {"B01", "B02"}:
            continue
        if cid in tab_actions:
            act, args, exp_tab = tab_actions[cid]
            ok, msg = _run_tab_step(idx_todo, cid, name, phrase, act, args, exp_tab)
            if not ok:
                return cases, msg
        elif cid == "B08":
            output_fn("\n[B08] Wraparound (1/2): Previous tab from tab 1 -> tab 3")
            o1, r1 = _prompt_for_confirm(
                ctrl, lambda: ctrl.propose("previous_tab", source="typed"),
                input_fn=input_fn, output_fn=output_fn,
            )
            if o1 == "aborted":
                _mark_remaining_cancelled(cases, todo[idx_todo:], "User aborted.", prior_statuses)
                return cases, "User aborted during B08."
            if o1 == "skipped":
                cases.append(SuiteCaseResult(
                    cid, "browser", True, name, SuiteStatus.SKIPPED, "Previous/Next tab",
                    "wrap 1->3->1", "Skipped by user", prior_status=prior_statuses.get(cid, ""),
                ))
                continue
            d1 = tab_diag_fn(selected)
            w1_ok = r1 is not None and r1.status == ActionStatus.VERIFIED and d1.selected_index == 2
            output_fn("[B08] Wraparound (2/2): Next tab from tab 3 -> tab 1")
            o2, r2 = _prompt_for_confirm(
                ctrl, lambda: ctrl.propose("next_tab", source="typed"),
                input_fn=input_fn, output_fn=output_fn,
            )
            if o2 == "aborted":
                _mark_remaining_cancelled(cases, todo[idx_todo:], "User aborted.", prior_statuses)
                return cases, "User aborted during B08."
            d2 = tab_diag_fn(selected)
            w2_ok = (
                o2 == "confirmed"
                and r2 is not None
                and r2.status == ActionStatus.VERIFIED
                and d2.selected_index == 0
            )
            s1 = (d1.selected_index + 1) if d1.selected_index is not None else "err"
            s2 = (d2.selected_index + 1) if d2.selected_index is not None else "err"
            cases.append(SuiteCaseResult(
                cid, "browser", True, name,
                SuiteStatus.PASS if (w1_ok and w2_ok) else (
                    SuiteStatus.PARTIAL if (w1_ok or w2_ok) else SuiteStatus.FAIL
                ),
                "Previous tab / Next tab", "wrap 1->3->1",
                f"step1_tab={s1}, step2_tab={s2}",
                dispatch_ms=round(
                    (r1.dispatch_ms if r1 else 0.0) + (r2.dispatch_ms if r2 else 0.0), 2
                ),
                dispatched=bool((r1 and r1.dispatched) or (r2 and r2.dispatched)),
                prior_status=prior_statuses.get(cid, ""),
            ))
        elif cid == "B09":
            before_new_tab = tab_diag_fn(selected).tab_count
            output_fn("\n[B09] Open one new tab — command: 'Open a new tab'")
            dec9 = router.route("Open a new tab")
            o9, r9 = _prompt_for_confirm(
                ctrl, lambda: ctrl.propose("new_tab", source="typed"),
                input_fn=input_fn, output_fn=output_fn,
            )
            if o9 == "aborted":
                _mark_remaining_cancelled(cases, todo[idx_todo:], "User aborted.", prior_statuses)
                return cases, "User aborted during B09."
            if o9 == "skipped":
                b09_status = SuiteStatus.SKIPPED
                cases.append(SuiteCaseResult(
                    cid, "browser", True, name, SuiteStatus.SKIPPED, "Open a new tab",
                    "VERIFIED", "Skipped by user", routing_ms=dec9.latency_ms,
                    prior_status=prior_statuses.get(cid, ""),
                ))
            else:
                b09_status = _map_action_status(r9.status) if r9 else SuiteStatus.BLOCKED
                cases.append(SuiteCaseResult(
                    cid, "browser", True, name, b09_status, "Open a new tab", "VERIFIED",
                    r9.message if r9 else "No plan",
                    routing_ms=dec9.latency_ms,
                    dispatch_ms=r9.dispatch_ms if r9 else 0.0,
                    verify_ms=r9.verify_ms if r9 else 0.0,
                    dispatched=bool(r9 and r9.dispatched),
                    prior_status=prior_statuses.get(cid, ""),
                ))
        elif cid == "B10":
            if b09_status != SuiteStatus.PASS or before_new_tab is None:
                cases.append(SuiteCaseResult(
                    cid, "browser", True, name, SuiteStatus.BLOCKED, "(read-only check)",
                    "exactly +1 tab created",
                    f"Blocked by prerequisite B09 "
                    f"({b09_status.value if b09_status else 'not run'})",
                    prerequisite="B09", prior_status=prior_statuses.get(cid, ""),
                ))
            else:
                d_after = tab_diag_fn(selected)
                b10_ok = (not d_after.error) and d_after.tab_count == before_new_tab + 1
                cases.append(SuiteCaseResult(
                    cid, "browser", True, name,
                    SuiteStatus.PASS if b10_ok else SuiteStatus.FAIL,
                    "(read-only check)", f"tabs={before_new_tab + 1}",
                    f"before={before_new_tab}, after={d_after.tab_count}"
                    + (f" ({d_after.error})" if d_after.error else ""),
                    prerequisite="B09", prior_status=prior_statuses.get(cid, ""),
                ))

    return cases, ""


# --- Report aggregation & strict readiness ---


def finalize_report(
    *,
    repo_root: Path,
    mode: str,
    offline_ok: bool,
    offline_summary: str,
    session_approved: bool,
    aborted_reason: str,
    installed_apps: list[dict[str, object]],
    selected_ids: list[str],
    prerequisite_ids: list[str],
    cases: list[SuiteCaseResult],
    resources: ResourceSummary,
    source_report: str = "",
    confirm_timeout_s: float = DEFAULT_CONFIRM_TIMEOUT_S,
    dry_run: bool = False,
) -> LiveSuiteReport:
    rev, dirty = _get_git_state(repo_root)
    counts = {st: 0 for st in SuiteStatus}
    seen_ids: set[str] = set()
    for c in cases:
        seen_ids.add(c.case_id)
        counts[c.status] += 1

    evaluated = sum(
        1 for c in cases
        if c.status not in {SuiteStatus.SKIPPED, SuiteStatus.CANCELLED, SuiteStatus.BLOCKED}
    )
    dispatched = sum(1 for c in cases if c.dispatched)
    verified = counts[SuiteStatus.PASS]

    def _rate(subset: list[SuiteCaseResult]) -> float | None:
        denom = [c for c in subset if c.status not in {SuiteStatus.SKIPPED, SuiteStatus.CANCELLED}]
        if not denom:
            return None
        return round(sum(1 for c in denom if c.status == SuiteStatus.PASS) / len(denom), 4)

    live_cases = [c for c in cases if c.is_live]
    util_cases = [c for c in cases if c.group == "utilities"]
    safety_cases = [c for c in cases if c.group == "safety"]

    completion_rate = round(evaluated / len(selected_ids), 4) if selected_ids else None
    verified_success_rate = round(verified / evaluated, 4) if evaluated > 0 else None

    failures = [
        f"{c.case_id} ({c.status.value}): {c.name} — {c.observed}"
        for c in cases
        if c.status in {SuiteStatus.FAIL, SuiteStatus.UNVERIFIED, SuiteStatus.PARTIAL}
    ]
    fixes: list[str] = []
    if not offline_ok:
        fixes.append("Fix offline pytest/ruff/pip check failures before live evaluation.")
    if any(
        c.group == "apps" and c.status in {SuiteStatus.FAIL, SuiteStatus.UNVERIFIED}
        for c in cases
    ):
        fixes.append("Inspect A-series focus/state polling output and Calculator window selection.")
    if any(
        c.group == "browser" and c.status in {SuiteStatus.FAIL, SuiteStatus.BLOCKED}
        for c in cases
    ):
        fixes.append(
            "Verify disposable Chrome/Edge window has only a.html, b.html, c.html (tab 1 active)."
        )
    if resources.unexpected_llm_calls > 0:
        fixes.append("Investigate unexpected LLM calls inside deterministic utility routing.")

    # Strict Phase 6 readiness: full 45 IDs PASS, offline OK, utilities OK, 0 blockers.
    passed_ids = {c.case_id for c in cases if c.status == SuiteStatus.PASS}
    remaining = sorted(ALL_MANDATORY_IDS - passed_ids)
    is_full_suite = (mode == "live-suite") and (not dry_run)
    has_missing = bool(ALL_MANDATORY_IDS - seen_ids)
    has_blockers = (
        (not offline_ok)
        or (not is_full_suite)
        or (not session_approved)
        or has_missing
        or bool(remaining)
        or (resources.unexpected_llm_calls > 0)
        or bool(aborted_reason)
    )
    if dry_run:
        readiness = "PENDING (DRY RUN): No live actions executed; not evidence for Phase 6."
    elif not session_approved:
        readiness = "PENDING: Live evaluation was not approved; Phase 6 remains blocked."
    elif not is_full_suite:
        readiness = (
            f"TARGETED RUN ONLY ({mode}): Does not prove overall Phase 6 readiness "
            f"({len(remaining)} mandatory IDs not verified in this run)."
        )
    elif not has_blockers:
        readiness = "READY: All 45 mandatory A/B/C/D checks and offline preflight passed."
    else:
        readiness = (
            f"NOT READY FOR PHASE 6: {len(remaining)} mandatory ID(s) unresolved "
            f"({', '.join(remaining[:12])}{'...' if len(remaining) > 12 else ''})."
        )

    return LiveSuiteReport(
        schema_version=SCHEMA_VERSION,
        mode=mode,
        timestamp_utc=datetime.now(UTC).isoformat(),
        code_revision=rev,
        dirty_working_tree=dirty,
        source_report=source_report,
        confirm_timeout_s=confirm_timeout_s,
        dry_run=dry_run,
        offline_preflight_ok=offline_ok,
        offline_preflight_summary=offline_summary,
        session_approved=session_approved,
        aborted_reason=aborted_reason,
        installed_apps=installed_apps,
        selected_ids=list(selected_ids),
        prerequisite_ids=list(prerequisite_ids),
        remaining_to_verify=remaining,
        cases=cases,
        resources=resources,
        scheduled_total=len(ALL_MANDATORY_IDS),
        selected_total=len(selected_ids),
        evaluated_total=evaluated,
        dispatched_total=dispatched,
        verified_total=verified,
        passed=counts[SuiteStatus.PASS],
        failed=counts[SuiteStatus.FAIL],
        blocked=counts[SuiteStatus.BLOCKED],
        skipped=counts[SuiteStatus.SKIPPED],
        cancelled=counts[SuiteStatus.CANCELLED],
        unsupported=counts[SuiteStatus.UNSUPPORTED],
        unverified=counts[SuiteStatus.UNVERIFIED],
        partial=counts[SuiteStatus.PARTIAL],
        completion_rate=completion_rate,
        verified_success_rate=verified_success_rate,
        live_accuracy=_rate(live_cases),
        simulation_accuracy=_rate(util_cases),
        safety_pass_rate=_rate(safety_cases),
        failure_explanations=failures,
        recommended_fixes=fixes,
        phase6_readiness=readiness,
        total_scheduled=len(cases),
        attempted=evaluated,
    )


def write_reports(report: LiveSuiteReport, report_dir: Path) -> tuple[Path, Path]:
    report_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    json_path = report_dir / f"phase5_live_suite_{stamp}.json"
    md_path = report_dir / f"phase5_live_suite_{stamp}.md"
    # Never overwrite an existing historical report created in the same second.
    counter = 1
    while json_path.exists() or md_path.exists():
        json_path = report_dir / f"phase5_live_suite_{stamp}_{counter}.json"
        md_path = report_dir / f"phase5_live_suite_{stamp}_{counter}.md"
        counter += 1

    json_path.write_text(json.dumps(asdict(report), indent=2), encoding="utf-8")

    def _fmt(val: float | None) -> str:
        return "N/A" if val is None else f"{val * 100:.1f}%"

    dup_str = (
        str(report.resources.duplicate_workers)
        if report.resources.duplicate_workers is not None
        else "unknown"
    )
    lines = [
        f"# Phase 5.1 Live Evaluation Report ({stamp})",
        "",
        f"- **Schema:** `{report.schema_version}` | **Mode:** `{report.mode}` | "
        f"**Dry-run:** `{report.dry_run}`",
        f"- **Revision:** `{report.code_revision}` (dirty=`{report.dirty_working_tree}`) | "
        f"**Confirm timeout:** `{report.confirm_timeout_s:.0f}s`",
        f"- **Source report:** `{report.source_report or 'none'}`",
        f"- **Offline preflight:** {report.offline_preflight_summary}",
        f"- **Session approved:** `{report.session_approved}`",
        f"- **Scheduled / Selected / Evaluated / Dispatched / Verified:** "
        f"{report.scheduled_total} / {report.selected_total} / {report.evaluated_total} / "
        f"{report.dispatched_total} / {report.verified_total}",
        f"- **PASS / FAIL / BLOCKED / SKIPPED / CANCELLED / UNVERIFIED / PARTIAL / UNSUPPORTED:** "
        f"{report.passed} / {report.failed} / {report.blocked} / {report.skipped} / "
        f"{report.cancelled} / {report.unverified} / {report.partial} / {report.unsupported}",
        f"- **Completion rate:** {_fmt(report.completion_rate)} "
        f"({report.evaluated_total}/{report.selected_total or 0}) | "
        f"**Verified success rate:** {_fmt(report.verified_success_rate)} "
        f"({report.verified_total}/{report.evaluated_total or 0})",
        f"- **Live accuracy:** {_fmt(report.live_accuracy)} | "
        f"**Utility accuracy:** {_fmt(report.simulation_accuracy)} | "
        f"**Safety pass rate:** {_fmt(report.safety_pass_rate)}",
        f"- **Resources:** RAM init={report.resources.initial_available_gib:.2f} GiB, "
        f"min={report.resources.min_available_gib:.2f} GiB, "
        f"final={report.resources.final_available_gib:.2f} GiB, "
        f"peak CPU={report.resources.cpu_percent_peak:.1f}%, "
        f"dup workers={dup_str} ({report.resources.duplicate_worker_status}), "
        f"unexpected LLM calls={report.resources.unexpected_llm_calls}",
        f"- **Phase 6 readiness:** {report.phase6_readiness}",
        "",
        "| ID | Group | Prior | Status | Name | Observed | Route ms | Dispatch ms | Verify ms |",
        "| :--- | :--- | :---: | :---: | :--- | :--- | ---: | ---: | ---: |",
    ]
    for c in report.cases:
        obs_safe = c.observed.replace("|", "/").replace("\n", " ")
        lines.append(
            f"| {c.case_id} | {c.group} | {c.prior_status or '-'} | "
            f"**{c.status.value}** | {c.name} | {obs_safe} | "
            f"{c.routing_ms:.2f} | {c.dispatch_ms:.2f} | {c.verify_ms:.2f} |"
        )
    if report.failure_explanations:
        lines.extend(["", "## Failures / Issues"])
        lines.extend(f"- {item}" for item in report.failure_explanations)
    if report.recommended_fixes:
        lines.extend(["", "## Recommended Fixes"])
        lines.extend(f"- {item}" for item in report.recommended_fixes)
    lines.append("")
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return json_path, md_path


# --- Main orchestrated entry point ---


def run_live_suite(
    repo_root: Path,
    *,
    mode: str = "live-suite",
    report_dir: Path | None = None,
    source_report_path: Path | None = None,
    dry_run: bool = False,
    confirm_timeout_s: float = DEFAULT_CONFIRM_TIMEOUT_S,
    include_skipped: bool = False,
    include_cancelled: bool = False,
    windows_adapter: WindowsAdapterProtocol | None = None,
    browser_adapter: RealBrowserAdapter | Any | None = None,
    tab_diag_fn: TabDiagFn | None = None,
    tab_inspector: TabInspectorFn | None = None,
    offline_preflight_fn: OfflineCheckFn | None = None,
    input_fn: Callable[[str], str] = input,
    output_fn: Callable[[str], None] = print,
    config: JarvisConfig | None = None,
) -> tuple[LiveSuiteReport, Path, Path]:
    """Execute full or targeted Phase 5.1 supervised evaluation safely."""
    eff_timeout = validate_confirm_timeout(confirm_timeout_s)
    cfg = config or load_config()
    win_ad = windows_adapter or RealWindowsAdapter()
    br_ad = browser_adapter or RealBrowserAdapter()

    if tab_diag_fn is not None:
        diag_fn = tab_diag_fn
    elif tab_inspector is not None:
        def _wrap_inspector(ident: WindowIdentity) -> TabStripDiagnostic:
            cnt, sel, err = tab_inspector(ident)
            return TabStripDiagnostic(
                raw_tab_controls=1 if not err else 0,
                eligible_strips=1 if not err else 0,
                tab_count=cnt,
                selected_index=sel,
                fixture_order_match=True if (not err and cnt == 3) else None,
                error=err,
            )
        diag_fn = _wrap_inspector
    else:
        diag_fn = diagnose_browser_tab_strip

    preflight = offline_preflight_fn or (lambda: _default_offline_preflight(repo_root))
    fixture_dir = repo_root / "scripts" / "fixtures" / "tabs"
    out_dir = report_dir or (repo_root / "benchmarks")

    prior_statuses: dict[str, str] = {}
    prerequisite_ids: list[str] = []
    source_name = ""
    if mode == "retry-blocked":
        if source_report_path is None:
            raise ValueError("--report <path> is required for --mode retry-blocked.")
        sel = load_retry_selection(
            source_report_path,
            include_skipped=include_skipped,
            include_cancelled=include_cancelled,
        )
        selected_list = list(sel.selected_ids)
        prerequisite_ids = list(sel.prerequisite_ids)
        prior_statuses = dict(sel.prior_statuses)
        source_name = sel.source_report
    elif mode == "apps-only":
        selected_list = list(ALL_APP_IDS)
    elif mode == "tabs-only":
        selected_list = list(ALL_BROWSER_IDS)
    else:
        selected_list = list(ALL_UTILITY_IDS + ALL_SAFETY_IDS + ALL_APP_IDS + ALL_BROWSER_IDS)

    selected_set = set(selected_list)
    sampler = _ResourceSampler(repo_root)
    sampler.start()
    all_cases: list[SuiteCaseResult] = []
    aborted_reason = ""
    session_approved = False
    llm_calls = 0

    output_fn(f"=== JARVIS Phase 5.1 Evaluation (mode={mode}, timeout={eff_timeout:.0f}s) ===")
    if source_name:
        output_fn(f"Source report : {source_name} (selected {len(selected_list)} unresolved IDs)")
        output_fn(f"Selected IDs  : {', '.join(selected_list) or 'none'}")
        if prerequisite_ids:
            output_fn(f"Prerequisites : {', '.join(prerequisite_ids)} (read-only/setup only)")

    if mode == "retry-blocked" and not selected_list:
        resources = sampler.stop()
        report = finalize_report(
            repo_root=repo_root, mode=mode, offline_ok=True,
            offline_summary="skipped (no eligible retry cases)",
            session_approved=False, aborted_reason="No eligible retry cases remaining.",
            installed_apps=discover_installed_apps(), selected_ids=[],
            prerequisite_ids=[], cases=[], resources=resources,
            source_report=source_name, confirm_timeout_s=eff_timeout, dry_run=dry_run,
        )
        jp, mp = write_reports(report, out_dir)
        output_fn(f"No unresolved cases to retry. Reports saved:\n  JSON: {jp}\n  MD  : {mp}")
        return report, jp, mp

    if dry_run:
        output_fn("DRY RUN: No live control armed, no prompts, no desktop mutations.")
        for cid in selected_list:
            grp = (
                "apps" if cid.startswith("A") else
                "browser" if cid.startswith("B") else
                "utilities" if cid.startswith("C") else "safety"
            )
            all_cases.append(SuiteCaseResult(
                cid, grp, grp in {"apps", "browser"}, f"Planned case {cid}",
                SuiteStatus.SKIPPED, "(dry-run)", "Would execute if approved",
                "Dry-run only (not dispatched)", prior_status=prior_statuses.get(cid, ""),
            ))
        resources = sampler.stop()
        report = finalize_report(
            repo_root=repo_root, mode=mode, offline_ok=True,
            offline_summary="dry-run (offline checks not executed)",
            session_approved=False, aborted_reason="dry-run",
            installed_apps=discover_installed_apps(), selected_ids=selected_list,
            prerequisite_ids=prerequisite_ids, cases=all_cases, resources=resources,
            source_report=source_name, confirm_timeout_s=eff_timeout, dry_run=True,
        )
        jp, mp = write_reports(report, out_dir)
        output_fn(f"\nDry-run reports saved:\n  JSON: {jp}\n  MD  : {mp}")
        return report, jp, mp

    output_fn("1/4 Running offline verification...")
    offline_ok, offline_summary = preflight()
    output_fn(f"    Offline preflight: {offline_summary}")
    if not offline_ok:
        aborted_reason = "Offline preflight failed; refusing to start live control."
        resources = sampler.stop()
        report = finalize_report(
            repo_root=repo_root, mode=mode, offline_ok=False,
            offline_summary=offline_summary, session_approved=False,
            aborted_reason=aborted_reason, installed_apps=discover_installed_apps(),
            selected_ids=selected_list, prerequisite_ids=prerequisite_ids,
            cases=all_cases, resources=resources, source_report=source_name,
            confirm_timeout_s=eff_timeout, dry_run=False,
        )
        jp, mp = write_reports(report, out_dir)
        output_fn(f"{aborted_reason}\n  JSON: {jp}\n  MD  : {mp}")
        return report, jp, mp

    installed = discover_installed_apps()
    output_fn(
        "2/4 Installed apps: "
        + (", ".join(str(a["display_name"]) for a in installed if a["installed"]) or "none")
    )
    snap = get_memory_snapshot(cfg.performance)
    output_fn(
        f"3/4 RAM: {snap.available_gib:.2f} GiB free / {snap.total_gib:.2f} GiB "
        f"({snap.status.value}) | LLM guard: 4.00 GiB"
    )

    if selected_set & set(ALL_UTILITY_IDS):
        util_cases, llm_calls = run_utility_suite(cfg)
        all_cases.extend(c for c in util_cases if c.case_id in selected_set)
    if (selected_set & set(ALL_SAFETY_IDS)) or mode in {"apps-only", "tabs-only", "retry-blocked"}:
        safety_cases = run_safety_suite()
        if selected_set & set(ALL_SAFETY_IDS):
            all_cases.extend(c for c in safety_cases if c.case_id in selected_set)
        elif not all(c.status == SuiteStatus.PASS for c in safety_cases):
            aborted_reason = "Safety precheck failed; refusing to start live control."

    live_selected = [cid for cid in selected_list if cid.startswith(("A", "B"))]
    if not live_selected or aborted_reason:
        resources = sampler.stop()
        resources.unexpected_llm_calls = llm_calls
        report = finalize_report(
            repo_root=repo_root, mode=mode, offline_ok=offline_ok,
            offline_summary=offline_summary, session_approved=False,
            aborted_reason=aborted_reason, installed_apps=installed,
            selected_ids=selected_list, prerequisite_ids=prerequisite_ids,
            cases=all_cases, resources=resources, source_report=source_name,
            confirm_timeout_s=eff_timeout, dry_run=False,
        )
        jp, mp = write_reports(report, out_dir)
        output_fn(f"\nReports saved:\n  JSON: {jp}\n  MD  : {mp}")
        return report, jp, mp

    output_fn(f"\n4/4 Live IDs proposed ({len(live_selected)}): {', '.join(live_selected)}")
    if prerequisite_ids:
        output_fn(f"    Prerequisites / setup only: {', '.join(prerequisite_ids)}")
    output_fn(
        f"    Confirm timeout: {eff_timeout:.0f}s "
        "(typed '/confirm <id>' required per action)"
    )

    try:
        consent = input_fn(
            "\nType START to begin supervised live evaluation (or press Enter to cancel): "
        ).strip()
    except (EOFError, KeyboardInterrupt):
        consent = ""

    ctrl = AutomationController(
        windows_adapter=win_ad,
        browser_adapter=br_ad,
        confirmation_timeout_s=eff_timeout,
    )
    router = CommandRouter()

    if consent == "START":
        session_approved = True
        try:
            ctrl.arm()
            if selected_set & set(ALL_APP_IDS):
                app_cases, aborted_reason = _run_app_tests(
                    ctrl, router, win_ad, selected_set, prior_statuses,
                    input_fn=input_fn, output_fn=output_fn,
                )
                all_cases.extend(app_cases)

            if not aborted_reason and (selected_set & set(ALL_BROWSER_IDS)):
                br_cases, aborted_reason = _run_browser_tests(
                    ctrl, router, win_ad, diag_fn, fixture_dir, selected_set, prior_statuses,
                    run_b01_as_prereq=("B01" in prerequisite_ids),
                    input_fn=input_fn, output_fn=output_fn,
                )
                all_cases.extend(br_cases)
            elif aborted_reason and (selected_set & set(ALL_BROWSER_IDS)):
                _mark_remaining_cancelled(
                    all_cases,
                    [(cid, "browser", f"Browser test {cid}", "skipped")
                     for cid in ALL_BROWSER_IDS if cid in selected_set],
                    aborted_reason,
                    prior_statuses,
                )
        finally:
            ctrl.disarm()
            output_fn("\nLive control disabled (simulation mode restored).")
    else:
        aborted_reason = "Live session not approved by user."
        _mark_remaining_cancelled(
            all_cases,
            [(cid, "apps" if cid.startswith("A") else "browser", f"Live test {cid}", "not started")
             for cid in live_selected],
            aborted_reason,
            prior_statuses,
        )

    resources = sampler.stop()
    resources.unexpected_llm_calls = llm_calls
    report = finalize_report(
        repo_root=repo_root, mode=mode, offline_ok=offline_ok,
        offline_summary=offline_summary, session_approved=session_approved,
        aborted_reason=aborted_reason, installed_apps=installed,
        selected_ids=selected_list, prerequisite_ids=prerequisite_ids,
        cases=all_cases, resources=resources, source_report=source_name,
        confirm_timeout_s=eff_timeout, dry_run=False,
    )
    jp, mp = write_reports(report, out_dir)
    output_fn(f"\nReports saved:\n  JSON: {jp}\n  MD  : {mp}")
    output_fn(
        f"Summary: {report.passed} PASS, {report.failed} FAIL, {report.blocked} BLOCKED, "
        f"{report.skipped} SKIPPED, {report.cancelled} CANCELLED, "
        f"{report.unverified} UNVERIFIED, {report.partial} PARTIAL, "
        f"{report.unsupported} UNSUPPORTED"
    )
    output_fn(f"Phase 6 readiness: {report.phase6_readiness}")
    return report, jp, mp
