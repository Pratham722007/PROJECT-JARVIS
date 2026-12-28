"""Eligible top-level window discovery and safe HWND/PID/creation-time identity checks.

Filters out DWM-cloaked surfaces, inner UWP CoreWindow hosts (e.g. CalculatorApp.exe),
owned auxiliary windows, and non-root surfaces while preserving legitimate minimized
windows. Private window titles are read strictly in memory and never stored or logged.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass

from jarvis.automation.catalog import APPROVED_APP_SPECS

_DWMWA_CLOAKED = 14
_GW_OWNER = 4
_GA_ROOT = 2


@dataclass(frozen=True)
class WindowIdentity:
    """Privacy-safe handle metadata bound to a confirmed ActionPlan (no private titles)."""

    hwnd: int
    pid: int
    create_time: float
    app_id: str
    process_name: str
    window_state: str = "normal"  # normal | minimized | maximized
    is_visible: bool = True
    label: str = ""
    window_class: str = ""
    cloaked: int = 0


@dataclass(frozen=True)
class ExcludedWindow:
    """Privacy-safe diagnostic record explaining why a window surface was excluded."""

    hwnd: int
    pid: int
    app_id: str
    process_name: str
    window_class: str
    cloaked: int
    reason: str


@dataclass(frozen=True)
class WindowInspectionResult:
    """Combined eligible and excluded approved window surfaces (zero private titles)."""

    eligible: list[WindowIdentity]
    excluded: list[ExcludedWindow]


def _app_id_for_process(proc_name: str, title_lower: str) -> str | None:
    low = proc_name.lower()
    for app_id, spec in APPROVED_APP_SPECS.items():
        if low in spec.process_names:
            # Modern Windows Calculator runs hosted inside ApplicationFrameHost.exe.
            if low == "applicationframehost.exe":
                if "calculator" in title_lower:
                    return "calculator"
                continue
            return app_id
    return None


def classify_window_eligibility(
    *,
    hwnd: int,
    pid: int,
    app_id: str,
    process_name: str,
    window_class: str,
    is_visible: bool,
    has_title: bool,
    cloaked: int,
    owner_hwnd: int,
    root_hwnd: int,
    excluded_pids: set[int],
) -> str | None:
    """Return an exclusion reason code, or None if the window is a genuine user target.

    Pure helper so unit tests can cover cloaked surfaces, inner UWP CoreWindows,
    auxiliary owned windows, and legitimate minimized windows deterministically.
    """
    if pid <= 0 or pid in excluded_pids:
        return "own_process_lineage"
    if not is_visible:
        return "invisible"
    if not has_title:
        return "empty_title"
    if root_hwnd and root_hwnd != hwnd:
        return "non_root_window"
    if owner_hwnd and owner_hwnd != 0:
        return "owned_auxiliary_window"
    if cloaked > 0:
        return f"cloaked_surface_{cloaked}"
    # Hosted UWP Calculator renders inside ApplicationFrameHost.exe (ApplicationFrameWindow).
    # CalculatorApp.exe's inner Windows.UI.Core.CoreWindow is not an independent user window.
    if (
        app_id == "calculator"
        and process_name.lower() == "calculatorapp.exe"
        and window_class == "Windows.UI.Core.CoreWindow"
    ):
        return "uwp_inner_core_window"
    return None


def get_own_process_pids() -> set[int]:
    """Return JARVIS PID and parent shell/launcher PIDs so JARVIS never targets itself."""
    pids = {os.getpid()}
    try:
        import psutil

        proc = psutil.Process(os.getpid())
        for parent in proc.parents():
            pids.add(parent.pid)
    except Exception:
        pass
    return pids


def get_foreground_hwnd() -> int | None:
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        hwnd = int(ctypes.windll.user32.GetForegroundWindow())
        return hwnd if hwnd > 0 else None
    except Exception:
        return None


def get_window_state(hwnd: int) -> str:
    if sys.platform != "win32":
        return "normal"
    try:
        import ctypes

        user32 = ctypes.windll.user32
        if user32.IsIconic(hwnd):
            return "minimized"
        if user32.IsZoomed(hwnd):
            return "maximized"
        return "normal"
    except Exception:
        return "normal"


def get_window_cloaked_state(hwnd: int) -> int:
    """Return DWMWA_CLOAKED integer (0 = uncloaked, >0 = cloaked, -1 = unavailable)."""
    if sys.platform != "win32":
        return 0
    try:
        import ctypes
        from ctypes import wintypes

        val = wintypes.DWORD(0)
        hr = ctypes.windll.dwmapi.DwmGetWindowAttribute(
            hwnd, _DWMWA_CLOAKED, ctypes.byref(val), ctypes.sizeof(val)
        )
        return int(val.value) if hr == 0 else -1
    except Exception:
        return -1


def get_window_class_name(hwnd: int) -> str:
    if sys.platform != "win32":
        return ""
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(128)
        ctypes.windll.user32.GetClassNameW(hwnd, buf, 128)
        return buf.value
    except Exception:
        return ""


def inspect_approved_windows(
    *,
    app_id: str | None = None,
    exclude_pids: set[int] | None = None,
) -> WindowInspectionResult:
    """Inspect visible top-level windows, separating eligible targets from excluded surfaces."""
    if sys.platform != "win32":
        return WindowInspectionResult(eligible=[], excluded=[])

    import ctypes
    from ctypes import wintypes

    import psutil

    user32 = ctypes.windll.user32
    excluded_pid_set = exclude_pids if exclude_pids is not None else get_own_process_pids()
    eligible: list[WindowIdentity] = []
    excluded: list[ExcludedWindow] = []
    seen_hwnds: set[int] = set()
    counts: dict[str, int] = {}

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _callback(hwnd_raw: int, _lparam: int) -> bool:
        hwnd = int(hwnd_raw)
        if hwnd in seen_hwnds:
            return True
        seen_hwnds.add(hwnd)

        is_vis = bool(user32.IsWindowVisible(hwnd))
        if not is_vis:
            return True

        pid_c = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_c))
        pid = int(pid_c.value)
        if pid <= 0:
            return True

        # Read window title strictly in memory only to identify hosted Calculator frames.
        length = int(user32.GetWindowTextLengthW(hwnd))
        title_lower = ""
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title_lower = buf.value.lower()

        try:
            proc = psutil.Process(pid)
            pname = proc.name()
            ctime = float(proc.create_time())
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return True

        matched_app = _app_id_for_process(pname, title_lower)
        if matched_app is None:
            return True
        if app_id is not None and matched_app != app_id:
            return True

        win_class = get_window_class_name(hwnd)
        cloaked = get_window_cloaked_state(hwnd)
        owner = int(user32.GetWindow(hwnd, _GW_OWNER) or 0)
        root = int(user32.GetAncestor(hwnd, _GA_ROOT) or hwnd)

        reason = classify_window_eligibility(
            hwnd=hwnd,
            pid=pid,
            app_id=matched_app,
            process_name=pname,
            window_class=win_class,
            is_visible=is_vis,
            has_title=(length > 0),
            cloaked=cloaked,
            owner_hwnd=owner,
            root_hwnd=root,
            excluded_pids=excluded_pid_set,
        )
        if reason is not None:
            excluded.append(
                ExcludedWindow(
                    hwnd=hwnd,
                    pid=pid,
                    app_id=matched_app,
                    process_name=pname,
                    window_class=win_class,
                    cloaked=cloaked,
                    reason=reason,
                )
            )
            return True

        counts[matched_app] = counts.get(matched_app, 0) + 1
        display = APPROVED_APP_SPECS[matched_app].display_name
        eligible.append(
            WindowIdentity(
                hwnd=hwnd,
                pid=pid,
                create_time=ctime,
                app_id=matched_app,
                process_name=pname,
                window_state=get_window_state(hwnd),
                is_visible=True,
                label=f"{display} • Window {counts[matched_app]}",
                window_class=win_class,
                cloaked=cloaked,
            )
        )
        return True

    user32.EnumWindows(WNDENUMPROC(_callback), 0)
    return WindowInspectionResult(eligible=eligible, excluded=excluded)


def enumerate_approved_windows(
    *,
    app_id: str | None = None,
    exclude_pids: set[int] | None = None,
) -> list[WindowIdentity]:
    """List eligible visible top-level windows matching approved apps (no private titles)."""
    return inspect_approved_windows(app_id=app_id, exclude_pids=exclude_pids).eligible


def verify_window_identity(identity: WindowIdentity) -> tuple[bool, str]:
    """Recheck HWND validity, PID, process creation time, and uncloaked eligibility."""
    if sys.platform != "win32":
        return False, "Window verification requires Windows."

    import ctypes
    from ctypes import wintypes

    import psutil

    user32 = ctypes.windll.user32
    if not user32.IsWindow(identity.hwnd) or not user32.IsWindowVisible(identity.hwnd):
        return False, "Target window is no longer open or visible."

    if get_window_cloaked_state(identity.hwnd) > 0:
        return False, "Target window is currently cloaked by Windows shell."

    pid_c = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(identity.hwnd, ctypes.byref(pid_c))
    if int(pid_c.value) != identity.pid:
        return False, "Window PID changed (handle may have been reused)."

    try:
        proc = psutil.Process(identity.pid)
        if abs(float(proc.create_time()) - identity.create_time) > 1.0:
            return False, "Process creation identity changed."
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False, "Target process is no longer accessible."

    return True, ""
