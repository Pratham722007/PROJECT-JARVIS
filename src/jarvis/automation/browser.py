"""Target-specific Chromium browser tab inspection and operations via UI Automation.

Privacy & safety invariants:
- Inspects browser chrome (`TabItem` controls) ONLY — never reads page content,
  URLs, cookies, history, or attaches a debugging port.
- Never mistakes webpage tab widgets for the top-level browser tab strip.
- Never sends a second shortcut when verification is uncertain.
"""

from __future__ import annotations

import time
from typing import Any, Protocol

from jarvis.automation.catalog import APPROVED_APP_SPECS, SUPPORTED_BROWSER_IDS
from jarvis.automation.results import ActionStatus, ExecutionResult
from jarvis.automation.targets import WindowIdentity, verify_window_identity


class BrowserAdapterProtocol(Protocol):
    def next_tab(self, identity: WindowIdentity) -> ExecutionResult: ...
    def previous_tab(self, identity: WindowIdentity) -> ExecutionResult: ...
    def select_tab(self, identity: WindowIdentity, tab_index: int) -> ExecutionResult: ...
    def new_tab(self, identity: WindowIdentity) -> ExecutionResult: ...
    def reopen_closed_tab(self, identity: WindowIdentity) -> ExecutionResult: ...


def _inspect_browser_tabs_uia(hwnd: int) -> tuple[list[Any], int | None, str]:
    """Locate the browser window's top-level TabItem list via pywinauto UIA backend."""
    try:
        from pywinauto import Application
    except ImportError as exc:
        return [], None, f"pywinauto is not installed: {exc}"

    try:
        app = Application(backend="uia").connect(handle=hwnd)
        win = app.window(handle=hwnd)
        # Prefer the first TabControl in the browser frame (top tab strip).
        tab_controls = win.descendants(control_type="Tab")
        if not tab_controls:
            return [], None, "Browser tab strip could not be located via UI Automation."
        tabs = tab_controls[0].children(control_type="TabItem")
        if not tabs:
            return [], None, "Browser tab strip reported zero accessible tabs."

        selected_idx: int | None = None
        for idx, item in enumerate(tabs):
            try:
                if item.is_selected():
                    selected_idx = idx
                    break
            except Exception:
                continue
        return tabs, selected_idx, ""
    except Exception as exc:
        return [], None, f"UI Automation inspection failed: {exc}"


class RealBrowserAdapter:
    """Supervised Chromium browser tab adapter (Chrome / Edge)."""

    def _validate_browser(self, identity: WindowIdentity) -> tuple[bool, str]:
        if identity.app_id not in SUPPORTED_BROWSER_IDS:
            return False, f"'{identity.app_id}' is not a supported browser target."
        return verify_window_identity(identity)

    def _select_by_index(
        self,
        identity: WindowIdentity,
        target_idx: int,
        *,
        action: str,
        tabs: list[Any],
    ) -> ExecutionResult:
        display = APPROVED_APP_SPECS[identity.app_id].display_name
        t0 = time.perf_counter()
        try:
            tabs[target_idx].select()
        except Exception as exc:
            return ExecutionResult(
                status=ActionStatus.FAILED,
                action=action,
                message=f"Could not select tab {target_idx + 1} in {display}: {exc}",
                target_app=identity.app_id,
                dispatched=True,
                dispatch_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            )
        dispatch_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        t_v = time.perf_counter()
        time.sleep(0.08)
        verify_tabs, selected_after, _ = _inspect_browser_tabs_uia(identity.hwnd)
        verify_ms = round((time.perf_counter() - t_v) * 1000.0, 2)
        if selected_after == target_idx and verify_tabs:
            return ExecutionResult(
                status=ActionStatus.VERIFIED,
                action=action,
                message=f"Switched to tab {target_idx + 1} of {len(verify_tabs)} in {display}.",
                target_app=identity.app_id,
                dispatched=True,
                dispatch_ms=dispatch_ms,
                verify_ms=verify_ms,
            )
        return ExecutionResult(
            status=ActionStatus.UNVERIFIED,
            action=action,
            message=(
                f"I brought {display} forward, but I couldn't verify which tab is active. "
                "I didn't send another shortcut."
            ),
            target_app=identity.app_id,
            dispatched=True,
            dispatch_ms=dispatch_ms,
            verify_ms=verify_ms,
        )

    def _adjacent_tab(self, identity: WindowIdentity, delta: int, action: str) -> ExecutionResult:
        ok, err = self._validate_browser(identity)
        if not ok:
            return ExecutionResult(
                status=ActionStatus.FAILED,
                action=action,
                message=err,
                target_app=identity.app_id,
                error_code="stale_target",
            )
        tabs, current_idx, ui_err = _inspect_browser_tabs_uia(identity.hwnd)
        if ui_err:
            return ExecutionResult(
                status=ActionStatus.UNVERIFIED,
                action=action,
                message=f"{ui_err} No shortcut was sent.",
                target_app=identity.app_id,
            )
        if len(tabs) <= 1:
            return ExecutionResult(
                status=ActionStatus.ALREADY_SATISFIED,
                action=action,
                message="Only one tab is open; no tab change made.",
                target_app=identity.app_id,
            )
        if current_idx is None:
            return ExecutionResult(
                status=ActionStatus.UNVERIFIED,
                action=action,
                message="Could not determine the active tab; no action dispatched.",
                target_app=identity.app_id,
            )
        target_idx = (current_idx + delta) % len(tabs)
        return self._select_by_index(identity, target_idx, action=action, tabs=tabs)

    def next_tab(self, identity: WindowIdentity) -> ExecutionResult:
        return self._adjacent_tab(identity, 1, "next_tab")

    def previous_tab(self, identity: WindowIdentity) -> ExecutionResult:
        return self._adjacent_tab(identity, -1, "previous_tab")

    def select_tab(self, identity: WindowIdentity, tab_index: int) -> ExecutionResult:
        ok, err = self._validate_browser(identity)
        if not ok:
            return ExecutionResult(
                status=ActionStatus.FAILED,
                action="select_tab",
                message=err,
                target_app=identity.app_id,
                error_code="stale_target",
            )
        if tab_index < 1:
            return ExecutionResult(
                status=ActionStatus.DENIED,
                action="select_tab",
                message="Tab number must be 1 or greater.",
                target_app=identity.app_id,
            )
        tabs, _, ui_err = _inspect_browser_tabs_uia(identity.hwnd)
        if ui_err:
            return ExecutionResult(
                status=ActionStatus.UNVERIFIED,
                action="select_tab",
                message=f"{ui_err} No shortcut was sent.",
                target_app=identity.app_id,
            )
        if tab_index > len(tabs):
            return ExecutionResult(
                status=ActionStatus.FAILED,
                action="select_tab",
                message=(
                    f"Tab {tab_index} does not exist (only {len(tabs)} tabs open). "
                    "No different tab was selected."
                ),
                target_app=identity.app_id,
                error_code="tab_out_of_range",
            )
        return self._select_by_index(identity, tab_index - 1, action="select_tab", tabs=tabs)

    def new_tab(self, identity: WindowIdentity) -> ExecutionResult:
        ok, err = self._validate_browser(identity)
        if not ok:
            return ExecutionResult(
                status=ActionStatus.FAILED,
                action="new_tab",
                message=err,
                target_app=identity.app_id,
                error_code="stale_target",
            )
        tabs_before, _, ui_err = _inspect_browser_tabs_uia(identity.hwnd)
        if ui_err:
            return ExecutionResult(
                status=ActionStatus.UNVERIFIED,
                action="new_tab",
                message=f"{ui_err} No shortcut was sent.",
                target_app=identity.app_id,
            )
        display = APPROVED_APP_SPECS[identity.app_id].display_name
        t0 = time.perf_counter()
        try:
            from pywinauto import Application

            win = Application(backend="uia").connect(handle=identity.hwnd).window(
                handle=identity.hwnd
            )
            btns = [
                b for b in win.descendants(control_type="Button")
                if "new tab" in (b.window_text() or "").lower()
            ]
            if not btns:
                return ExecutionResult(
                    status=ActionStatus.UNVERIFIED,
                    action="new_tab",
                    message=f"Could not find the New Tab button in {display}; no action sent.",
                    target_app=identity.app_id,
                )
            btns[0].invoke()
        except Exception as exc:
            return ExecutionResult(
                status=ActionStatus.FAILED,
                action="new_tab",
                message=f"Failed to open a new tab in {display}: {exc}",
                target_app=identity.app_id,
                dispatched=True,
                dispatch_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            )
        dispatch_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        t_v = time.perf_counter()
        time.sleep(0.18)
        tabs_after, _, _ = _inspect_browser_tabs_uia(identity.hwnd)
        verify_ms = round((time.perf_counter() - t_v) * 1000.0, 2)
        if len(tabs_after) == len(tabs_before) + 1:
            return ExecutionResult(
                status=ActionStatus.VERIFIED,
                action="new_tab",
                message=f"Opened a new tab in {display} ({len(tabs_after)} tabs open).",
                target_app=identity.app_id,
                dispatched=True,
                dispatch_ms=dispatch_ms,
                verify_ms=verify_ms,
            )
        return ExecutionResult(
            status=ActionStatus.UNVERIFIED,
            action="new_tab",
            message=(
                f"Clicked New Tab in {display}, expected {len(tabs_before) + 1} tabs "
                f"but observed {len(tabs_after)}. No retry was sent."
            ),
            target_app=identity.app_id,
            dispatched=True,
            dispatch_ms=dispatch_ms,
            verify_ms=verify_ms,
        )

    def reopen_closed_tab(self, identity: WindowIdentity) -> ExecutionResult:
        return ExecutionResult(
            status=ActionStatus.UNSUPPORTED,
            action="reopen_closed_tab",
            message=(
                "Reopen closed tab is simulation-only by default because browser history "
                "or a closed window may reappear."
            ),
            target_app=identity.app_id,
        )
