"""Narrow Windows app launch, focus, and window-state adapter with postcondition checks."""

from __future__ import annotations

import subprocess
import sys
import time
from typing import Protocol

from jarvis.automation.catalog import APPROVED_APP_SPECS, resolve_trusted_executable
from jarvis.automation.results import ActionStatus, ExecutionResult
from jarvis.automation.targets import (
    WindowIdentity,
    enumerate_approved_windows,
    get_foreground_hwnd,
    get_window_state,
    verify_window_identity,
)


class WindowsAdapterProtocol(Protocol):
    """Interface enabling pure offline fake adapters in pytest."""

    def get_foreground(self) -> int | None: ...
    def list_windows(self, app_id: str | None = None) -> list[WindowIdentity]: ...
    def verify_identity(self, identity: WindowIdentity) -> tuple[bool, str]: ...
    def open_app(self, app_id: str) -> ExecutionResult: ...
    def focus_window(self, identity: WindowIdentity) -> ExecutionResult: ...
    def set_window_state(self, identity: WindowIdentity, state: str) -> ExecutionResult: ...
    def show_desktop(self) -> ExecutionResult: ...


class RealWindowsAdapter:
    """Policy-controlled Win32 adapter using trusted executable resolution and readback."""

    def get_foreground(self) -> int | None:
        return get_foreground_hwnd()

    def list_windows(self, app_id: str | None = None) -> list[WindowIdentity]:
        return enumerate_approved_windows(app_id=app_id)

    def verify_identity(self, identity: WindowIdentity) -> tuple[bool, str]:
        return verify_window_identity(identity)

    def open_app(self, app_id: str) -> ExecutionResult:
        t0 = time.perf_counter()
        spec = APPROVED_APP_SPECS.get(app_id)
        if spec is None:
            return ExecutionResult(
                status=ActionStatus.DENIED,
                action="open_application",
                message=f"Application '{app_id}' is not on the approved allowlist.",
                error_code="unapproved_app",
            )

        existing = self.list_windows(app_id=app_id)
        if existing:
            return self.focus_window(existing[0])

        exe = resolve_trusted_executable(app_id)
        if exe is None:
            return ExecutionResult(
                status=ActionStatus.UNSUPPORTED,
                action="open_application",
                message=f"{spec.display_name} could not be resolved to a trusted local path.",
                target_app=app_id,
                error_code="not_installed",
            )

        try:
            subprocess.Popen(
                [str(exe)],
                shell=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            return ExecutionResult(
                status=ActionStatus.FAILED,
                action="open_application",
                message=f"Failed to launch {spec.display_name}: {exc}",
                target_app=app_id,
                dispatched=True,
                error_code="launch_failed",
            )

        dispatch_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        t_v = time.perf_counter()
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            wins = self.list_windows(app_id=app_id)
            if wins:
                verify_ms = round((time.perf_counter() - t_v) * 1000.0, 2)
                return ExecutionResult(
                    status=ActionStatus.VERIFIED,
                    action="open_application",
                    message=f"Opened {spec.display_name}.",
                    target_app=app_id,
                    dispatched=True,
                    dispatch_ms=dispatch_ms,
                    verify_ms=verify_ms,
                )
            time.sleep(0.15)

        return ExecutionResult(
            status=ActionStatus.UNVERIFIED,
            action="open_application",
            message=(
                f"Launched {spec.display_name}, but couldn't verify its window appeared "
                "within 5 seconds. No retry was sent."
            ),
            target_app=app_id,
            dispatched=True,
            dispatch_ms=dispatch_ms,
            verify_ms=round((time.perf_counter() - t_v) * 1000.0, 2),
        )

    def focus_window(self, identity: WindowIdentity) -> ExecutionResult:
        if sys.platform != "win32":
            return ExecutionResult(
                status=ActionStatus.UNSUPPORTED,
                action="focus_application",
                message="Window focusing requires Windows.",
                target_app=identity.app_id,
            )
        import ctypes

        ok, reason = verify_window_identity(identity)
        if not ok:
            return ExecutionResult(
                status=ActionStatus.FAILED,
                action="focus_application",
                message=f"Target window changed before dispatch: {reason}",
                target_app=identity.app_id,
                error_code="stale_target",
            )

        user32 = ctypes.windll.user32
        t0 = time.perf_counter()
        if user32.IsIconic(identity.hwnd):
            user32.ShowWindow(identity.hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(identity.hwnd)
        dispatch_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        t_v = time.perf_counter()
        time.sleep(0.08)
        fg = get_foreground_hwnd()
        verify_ms = round((time.perf_counter() - t_v) * 1000.0, 2)
        display = APPROVED_APP_SPECS[identity.app_id].display_name
        if fg == identity.hwnd:
            return ExecutionResult(
                status=ActionStatus.VERIFIED,
                action="focus_application",
                message=f"Brought {display} to the front.",
                target_app=identity.app_id,
                dispatched=True,
                dispatch_ms=dispatch_ms,
                verify_ms=verify_ms,
            )
        return ExecutionResult(
            status=ActionStatus.UNVERIFIED,
            action="focus_application",
            message=(
                f"Requested focus for {display}, but Windows kept another window active. "
                "No retry was sent."
            ),
            target_app=identity.app_id,
            dispatched=True,
            dispatch_ms=dispatch_ms,
            verify_ms=verify_ms,
        )

    def set_window_state(self, identity: WindowIdentity, state: str) -> ExecutionResult:
        if sys.platform != "win32":
            return ExecutionResult(
                status=ActionStatus.UNSUPPORTED,
                action=f"{state}_window",
                message="Window state changes require Windows.",
                target_app=identity.app_id,
            )
        import ctypes

        ok, reason = verify_window_identity(identity)
        if not ok:
            return ExecutionResult(
                status=ActionStatus.FAILED,
                action=f"{state}_window",
                message=f"Target window changed: {reason}",
                target_app=identity.app_id,
                error_code="stale_target",
            )

        current = get_window_state(identity.hwnd)
        display = APPROVED_APP_SPECS[identity.app_id].display_name
        if current == state:
            return ExecutionResult(
                status=ActionStatus.ALREADY_SATISFIED,
                action=f"{state}_window",
                message=f"{display} is already {state}. No change made.",
                target_app=identity.app_id,
            )

        sw_map = {"minimized": 6, "maximized": 3, "normal": 9}
        sw_cmd = sw_map.get(state)
        if sw_cmd is None:
            return ExecutionResult(
                status=ActionStatus.UNSUPPORTED,
                action=f"{state}_window",
                message=f"Unsupported window state: {state!r}.",
                target_app=identity.app_id,
            )

        t0 = time.perf_counter()
        ctypes.windll.user32.ShowWindow(identity.hwnd, sw_cmd)
        dispatch_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        t_v = time.perf_counter()
        time.sleep(0.08)
        observed = get_window_state(identity.hwnd)
        verify_ms = round((time.perf_counter() - t_v) * 1000.0, 2)

        if observed == state:
            return ExecutionResult(
                status=ActionStatus.VERIFIED,
                action=f"{state}_window",
                message=f"{display} is now {state}.",
                target_app=identity.app_id,
                dispatched=True,
                dispatch_ms=dispatch_ms,
                verify_ms=verify_ms,
            )
        return ExecutionResult(
            status=ActionStatus.UNVERIFIED,
            action=f"{state}_window",
            message=f"Sent {state} to {display}, but observed state was '{observed}'.",
            target_app=identity.app_id,
            dispatched=True,
            dispatch_ms=dispatch_ms,
            verify_ms=verify_ms,
        )

    def show_desktop(self) -> ExecutionResult:
        # Honest conservative behavior: Windows toggle behavior cannot be reliably verified.
        return ExecutionResult(
            status=ActionStatus.UNSUPPORTED,
            action="show_desktop",
            message=(
                "Show desktop is simulation-only because one-way state verification is not "
                "reliably observable without toggling user windows."
            ),
        )
