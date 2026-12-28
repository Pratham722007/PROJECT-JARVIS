"""Eligible top-level window discovery and safe HWND/PID/creation-time identity checks."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass

from jarvis.automation.catalog import APPROVED_APP_SPECS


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


def get_own_process_pids() -> set[int]:
    """Return JARVIS PID and parent shell PID so JARVIS never targets itself."""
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


def enumerate_approved_windows(
    *,
    app_id: str | None = None,
    exclude_pids: set[int] | None = None,
) -> list[WindowIdentity]:
    """List visible top-level windows matching approved apps without storing private titles."""
    if sys.platform != "win32":
        return []

    import ctypes
    from ctypes import wintypes

    import psutil

    user32 = ctypes.windll.user32
    excluded = exclude_pids if exclude_pids is not None else get_own_process_pids()
    found: list[WindowIdentity] = []
    counts: dict[str, int] = {}

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        pid_c = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_c))
        pid = int(pid_c.value)
        if pid <= 0 or pid in excluded:
            return True

        # Read window title strictly in memory only to distinguish ApplicationFrameHost apps.
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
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

        counts[matched_app] = counts.get(matched_app, 0) + 1
        display = APPROVED_APP_SPECS[matched_app].display_name
        found.append(
            WindowIdentity(
                hwnd=int(hwnd),
                pid=pid,
                create_time=ctime,
                app_id=matched_app,
                process_name=pname,
                window_state=get_window_state(int(hwnd)),
                is_visible=True,
                label=f"{display} • Window {counts[matched_app]}",
            )
        )
        return True

    user32.EnumWindows(WNDENUMPROC(_callback), 0)
    return found


def verify_window_identity(identity: WindowIdentity) -> tuple[bool, str]:
    """Recheck HWND validity, PID, and process creation time to prevent handle reuse."""
    if sys.platform != "win32":
        return False, "Window verification requires Windows."

    import ctypes
    from ctypes import wintypes

    import psutil

    user32 = ctypes.windll.user32
    if not user32.IsWindow(identity.hwnd) or not user32.IsWindowVisible(identity.hwnd):
        return False, "Target window is no longer open or visible."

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
