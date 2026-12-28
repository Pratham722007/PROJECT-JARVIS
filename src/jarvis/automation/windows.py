"""Narrow Windows app launch, focus, and window-state adapter with bounded polling.

Guarantees:
- Performs at most ONE focus or state-change call per confirmation (zero blind retries).
- Polls read-only postconditions on a monotonic deadline (50 ms interval, up to 1.5 s).
- Never arbitrarily picks `existing[0]` when multiple genuine windows exist.
- Distinguishes 'launched', 'activated existing', 'already satisfied', and 'unverified'.
"""

from __future__ import annotations

import subprocess
import sys
import time
from collections.abc import Callable
from typing import Any, Protocol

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
    """Policy-controlled Win32 adapter using trusted executable resolution and polling."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
        poll_interval_s: float = 0.05,
        verify_timeout_s: float = 1.5,
        launch_timeout_s: float = 5.0,
    ) -> None:
        self._clock = clock
        self._sleeper = sleeper
        self._poll_interval_s = max(0.01, float(poll_interval_s))
        self._verify_timeout_s = max(0.05, float(verify_timeout_s))
        self._launch_timeout_s = max(0.2, float(launch_timeout_s))

    def get_foreground(self) -> int | None:
        return get_foreground_hwnd()

    def list_windows(self, app_id: str | None = None) -> list[WindowIdentity]:
        return enumerate_approved_windows(app_id=app_id)

    def verify_identity(self, identity: WindowIdentity) -> tuple[bool, str]:
        return verify_window_identity(identity)

    def _poll_condition(
        self,
        check_fn: Callable[[], bool],
        *,
        timeout_s: float,
        cancel_event: Callable[[], bool] | None = None,
    ) -> tuple[bool, float]:
        t0 = self._clock()
        deadline = t0 + timeout_s
        while True:
            if cancel_event is not None and cancel_event():
                return False, round((self._clock() - t0) * 1000.0, 2)
            if check_fn():
                return True, round((self._clock() - t0) * 1000.0, 2)
            remaining = deadline - self._clock()
            if remaining <= 0:
                return False, round((self._clock() - t0) * 1000.0, 2)
            self._sleeper(min(self._poll_interval_s, remaining))

    def open_app(
        self,
        app_id: str,
        *,
        target: WindowIdentity | None = None,
    ) -> ExecutionResult:
        t0 = self._clock()
        spec = APPROVED_APP_SPECS.get(app_id)
        if spec is None:
            return ExecutionResult(
                status=ActionStatus.DENIED,
                action="open_application",
                message=f"Application '{app_id}' is not on the approved allowlist.",
                error_code="unapproved_app",
            )

        # If caller bound an exact target window, activate only that target (never existing[0]).
        if target is not None:
            res = self.focus_window(target)
            if res.status == ActionStatus.VERIFIED:
                return ExecutionResult(
                    status=ActionStatus.VERIFIED,
                    action="open_application",
                    message=f"Activated existing {spec.display_name} window.",
                    target_app=app_id,
                    dispatched=res.dispatched,
                    dispatch_ms=res.dispatch_ms,
                    verify_ms=res.verify_ms,
                )
            if res.status == ActionStatus.UNVERIFIED:
                return ExecutionResult(
                    status=ActionStatus.UNVERIFIED,
                    action="open_application",
                    message=(
                        f"{spec.display_name} is visible, but focus could not be verified "
                        "within the polling window. No retry was sent."
                    ),
                    target_app=app_id,
                    dispatched=res.dispatched,
                    dispatch_ms=res.dispatch_ms,
                    verify_ms=res.verify_ms,
                )
            return res

        existing = self.list_windows(app_id=app_id)
        if len(existing) == 1:
            return self.open_app(app_id, target=existing[0])
        if len(existing) > 1:
            return ExecutionResult(
                status=ActionStatus.DENIED,
                action="open_application",
                message=(
                    f"Multiple eligible {spec.display_name} windows found ({len(existing)}). "
                    "Select a specific target window first; no window was chosen automatically."
                ),
                target_app=app_id,
                error_code="ambiguous_target",
            )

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

        dispatch_ms = round((self._clock() - t0) * 1000.0, 2)
        appeared, verify_ms = self._poll_condition(
            lambda: len(self.list_windows(app_id=app_id)) > 0,
            timeout_s=self._launch_timeout_s,
        )
        if appeared:
            return ExecutionResult(
                status=ActionStatus.VERIFIED,
                action="open_application",
                message=f"Launched {spec.display_name}.",
                target_app=app_id,
                dispatched=True,
                dispatch_ms=dispatch_ms,
                verify_ms=verify_ms,
            )

        return ExecutionResult(
            status=ActionStatus.UNVERIFIED,
            action="open_application",
            message=(
                f"Launched {spec.display_name}, but couldn't verify its window appeared "
                f"within {self._launch_timeout_s:.1f}s. No retry was sent."
            ),
            target_app=app_id,
            dispatched=True,
            dispatch_ms=dispatch_ms,
            verify_ms=verify_ms,
        )

    def _issue_focus_once(self, hwnd: int, *, user32: Any = None, kernel32: Any = None) -> None:
        """Make one focus request, with no keystrokes and no change to Windows settings.

        Windows ignores such requests from a program that is not in front, which is always the
        case for a program inside a terminal. Joining the front window's input queue for the
        duration of this one call is the usual way to be allowed to hand focus over.
        """
        import ctypes

        user32 = user32 or ctypes.windll.user32
        kernel32 = kernel32 or ctypes.windll.kernel32
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        own_thread = kernel32.GetCurrentThreadId()
        front = user32.GetForegroundWindow()
        front_thread = user32.GetWindowThreadProcessId(front, None) if front else 0
        joined = bool(
            front_thread
            and front_thread != own_thread
            and user32.AttachThreadInput(own_thread, front_thread, True)
        )
        try:
            user32.SetForegroundWindow(hwnd)
        finally:
            if joined:
                user32.AttachThreadInput(own_thread, front_thread, False)

    def focus_window(
        self,
        identity: WindowIdentity,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> ExecutionResult:
        if sys.platform != "win32":
            return ExecutionResult(
                status=ActionStatus.UNSUPPORTED,
                action="focus_application",
                message="Window focusing requires Windows.",
                target_app=identity.app_id,
            )

        ok, reason = self.verify_identity(identity)
        if not ok:
            return ExecutionResult(
                status=ActionStatus.FAILED,
                action="focus_application",
                message=f"Target window changed before dispatch: {reason}",
                target_app=identity.app_id,
                error_code="stale_target",
            )

        display = APPROVED_APP_SPECS[identity.app_id].display_name
        # If already foreground & unminimized, avoid redundant focus calls.
        if (
            self.get_foreground() == identity.hwnd
            and get_window_state(identity.hwnd) != "minimized"
        ):
            return ExecutionResult(
                status=ActionStatus.ALREADY_SATISFIED,
                action="focus_application",
                message=f"{display} is already in the foreground.",
                target_app=identity.app_id,
            )

        t0 = self._clock()
        self._issue_focus_once(identity.hwnd)
        dispatch_ms = round((self._clock() - t0) * 1000.0, 2)

        identity_lost = False

        def _check_fg() -> bool:
            nonlocal identity_lost
            ok_now, _ = self.verify_identity(identity)
            if not ok_now:
                identity_lost = True
                return True  # Stop polling immediately on identity loss!
            return self.get_foreground() == identity.hwnd

        matched, verify_ms = self._poll_condition(
            _check_fg,
            timeout_s=self._verify_timeout_s,
            cancel_event=cancel_check,
        )
        if identity_lost:
            return ExecutionResult(
                status=ActionStatus.FAILED,
                action="focus_application",
                message=f"Target window disappeared or changed while focusing {display}.",
                target_app=identity.app_id,
                dispatched=True,
                dispatch_ms=dispatch_ms,
                verify_ms=verify_ms,
                error_code="stale_target",
            )
        if matched:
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
                f"Requested focus for {display} (visible), but Windows kept another window "
                f"active after {self._verify_timeout_s:.1f}s polling. No retry was sent."
            ),
            target_app=identity.app_id,
            dispatched=True,
            dispatch_ms=dispatch_ms,
            verify_ms=verify_ms,
        )

    def _issue_show_window(self, hwnd: int, sw_cmd: int) -> None:
        import ctypes

        ctypes.windll.user32.ShowWindow(hwnd, sw_cmd)

    def set_window_state(
        self,
        identity: WindowIdentity,
        state: str,
        *,
        cancel_check: Callable[[], bool] | None = None,
    ) -> ExecutionResult:
        if sys.platform != "win32":
            return ExecutionResult(
                status=ActionStatus.UNSUPPORTED,
                action=f"{state}_window",
                message="Window state changes require Windows.",
                target_app=identity.app_id,
            )

        ok, reason = self.verify_identity(identity)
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

        t0 = self._clock()
        self._issue_show_window(identity.hwnd, sw_cmd)
        dispatch_ms = round((self._clock() - t0) * 1000.0, 2)

        identity_lost = False
        last_observed = current

        def _check_state() -> bool:
            nonlocal identity_lost, last_observed
            ok_now, _ = self.verify_identity(identity)
            if not ok_now:
                identity_lost = True
                return True
            last_observed = get_window_state(identity.hwnd)
            return last_observed == state

        matched, verify_ms = self._poll_condition(
            _check_state,
            timeout_s=self._verify_timeout_s,
            cancel_event=cancel_check,
        )
        if identity_lost:
            return ExecutionResult(
                status=ActionStatus.FAILED,
                action=f"{state}_window",
                message=f"Target window disappeared or changed during {state}.",
                target_app=identity.app_id,
                dispatched=True,
                dispatch_ms=dispatch_ms,
                verify_ms=verify_ms,
                error_code="stale_target",
            )
        if matched:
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
            message=(
                f"Sent {state} to {display}, observed '{last_observed}' after "
                f"{self._verify_timeout_s:.1f}s polling. No retry was sent."
            ),
            target_app=identity.app_id,
            dispatched=True,
            dispatch_ms=dispatch_ms,
            verify_ms=verify_ms,
        )

    def show_desktop(self) -> ExecutionResult:
        return ExecutionResult(
            status=ActionStatus.UNSUPPORTED,
            action="show_desktop",
            message=(
                "Show desktop is simulation-only because one-way state verification is not "
                "reliably observable without toggling user windows."
            ),
        )
